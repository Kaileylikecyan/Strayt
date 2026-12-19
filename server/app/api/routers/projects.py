"""项目 CRUD（文档 F4）。

规则：
- ``type`` 创建后**不可改**。改类型等于换一种加工管线，历史数据无法复用，
  所以这里刻意不提供 update 入口，改名可以，改类型不行。
- 删除是软删（``deleted_at``）进回收站，保留 N 天；文件同步移入回收站目录。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.schemas import GoalIn, GoalOut, ProjectCreate, ProjectOut, ProjectProfileIn
from app.core.deps import get_db
from app.core.errors import ErrorCode, conflict, not_found
from app.db.models import File, Goal, Job, ModelProfile, Project, new_id, utcnow
from app.storage.local import get_storage

router = APIRouter(prefix="/projects", tags=["项目"])


def load_project(db: Session, project_id: str, *, allow_deleted: bool = False) -> Project:
    p = db.get(Project, project_id)
    if p is None or (p.deleted_at is not None and not allow_deleted):
        raise not_found("项目", project_id)
    return p


@router.get("", response_model=list[ProjectOut], summary="项目列表")
def list_projects(
    db: Session = Depends(get_db),
    include_deleted: bool = Query(False, description="回收站视图：只列已删项目"),
    type: str | None = Query(None, pattern="^(graph|recite)$"),
) -> list[Project]:
    stmt = select(Project)
    if include_deleted:
        stmt = stmt.where(Project.deleted_at.is_not(None))
    else:
        stmt = stmt.where(Project.deleted_at.is_(None))
    if type:
        stmt = stmt.where(Project.type == type)
    return list(db.scalars(stmt.order_by(Project.created_at.desc())))


@router.post("", response_model=ProjectOut, status_code=201, summary="新建项目")
def create_project(body: ProjectCreate, db: Session = Depends(get_db)) -> Project:
    name = body.name.strip()
    if _name_taken(db, name):
        raise conflict(ErrorCode.CONFLICT, f"已有同名项目：{name}")
    p = Project(name=name, type=body.type)
    if body.api_profile_id:
        _require_profile(db, body.api_profile_id)
        p.api_profile_json = {"model_profile_id": body.api_profile_id}
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


@router.get("/{project_id}", response_model=ProjectOut, summary="项目详情")
def get_project(project_id: str, db: Session = Depends(get_db)) -> Project:
    return load_project(db, project_id)


def _name_taken(db: Session, name: str, *, exclude: str | None = None) -> bool:
    """同名活项目是否已存在。

    刻意不在 DB 上建唯一索引：项目是软删的，唯一索引会让「删掉 A 再建同名 A」
    直接失败。单用户场景下应用层查重足够，竞态（两个请求同时建同名）可接受，
    这里只保证正常操作路径不产生同名。
    """
    stmt = select(Project.id).where(Project.name == name, Project.deleted_at.is_(None))
    if exclude:
        stmt = stmt.where(Project.id != exclude)
    return db.scalar(stmt) is not None


def _require_profile(db: Session, profile_id: str) -> ModelProfile:
    profile = db.get(ModelProfile, profile_id)
    if profile is None:
        raise not_found("模型档案", profile_id)
    return profile


@router.put(
    "/{project_id}/model-profile",
    response_model=ProjectOut,
    summary="绑定/换绑模型档案（传 null 解绑）",
)
def bind_model_profile(
    project_id: str, body: ProjectProfileIn, db: Session = Depends(get_db)
) -> Project:
    """图谱抽取按项目取 LLM 档案；创建项目时可绑，之后用这个入口改。

    早期只有「创建时带上 api_profile_id」一条路，项目一旦建好就没地方绑定，
    建任务时只会报「项目未绑定模型档案」，用户无从下手。
    """
    p = load_project(db, project_id)
    if body.api_profile_id:
        _require_profile(db, body.api_profile_id)
        p.api_profile_json = {"model_profile_id": body.api_profile_id}
    else:
        p.api_profile_json = None
    p.updated_at = utcnow()
    db.commit()
    db.refresh(p)
    return p


@router.patch("/{project_id}", response_model=ProjectOut, summary="改名（类型不可改）")
def rename_project(project_id: str, name: str, db: Session = Depends(get_db)) -> Project:
    p = load_project(db, project_id)
    new_name = name.strip()
    if _name_taken(db, new_name, exclude=project_id):
        raise conflict(ErrorCode.CONFLICT, f"已有同名项目：{new_name}")
    p.name = new_name
    db.commit()
    db.refresh(p)
    return p


@router.delete("/{project_id}", status_code=204, summary="软删进回收站")
def delete_project(project_id: str, db: Session = Depends(get_db)) -> None:
    p = load_project(db, project_id)
    active = db.scalar(
        select(Job.id).where(Job.project_id == project_id, Job.status.in_(("queued", "running")))
    )
    if active:
        raise conflict(ErrorCode.JOB_NOT_RUNNABLE, "该项目有正在跑的加工任务，请先取消再删除")

    # 项目里的资料一起进回收站：只软删项目行的话，实体还留在 storage，
    # 等项目行被清理后就变成磁盘孤儿（恢复也无从谈起）。
    st = get_storage()
    for f in db.scalars(
        select(File).where(File.project_id == project_id, File.deleted_at.is_(None))
    ):
        f.recycle_path = st.to_recycle(f.server_path, project_id)
        f.deleted_at = utcnow()

    p.deleted_at = utcnow()
    db.commit()


@router.post("/{project_id}/restore", response_model=ProjectOut, summary="从回收站恢复")
def restore_project(project_id: str, db: Session = Depends(get_db)) -> Project:
    p = load_project(db, project_id, allow_deleted=True)
    if p.deleted_at is not None:
        st = get_storage()
        for f in db.scalars(
            select(File).where(File.project_id == project_id, File.deleted_at.is_not(None))
        ):
            if f.recycle_path and st.from_recycle(f.recycle_path, f.server_path):
                f.deleted_at = None
                f.recycle_path = None
            elif st.abs_path(f.server_path).exists():
                # 历史行没记路径 / 实体本来就在：直接复活
                f.deleted_at = None
                f.recycle_path = None
        p.deleted_at = None
    db.commit()
    db.refresh(p)
    return p


# --------------------------------------------------------------------------
# 考试目标（F22 一期最小集）
# --------------------------------------------------------------------------
@router.get("/{project_id}/goal", response_model=GoalOut, summary="考试目标")
def get_goal(project_id: str, db: Session = Depends(get_db)) -> Goal:
    load_project(db, project_id)
    goal = db.scalar(select(Goal).where(Goal.project_id == project_id))
    if goal is None:
        goal = Goal(id=new_id(), project_id=project_id, exam_date=utcnow().date())
        db.add(goal)
        db.commit()
        db.refresh(goal)
    return goal


@router.put("/{project_id}/goal", response_model=GoalOut, summary="设置考试目标")
def put_goal(project_id: str, body: GoalIn, db: Session = Depends(get_db)) -> Goal:
    load_project(db, project_id)
    goal = db.scalar(select(Goal).where(Goal.project_id == project_id))
    if goal is None:
        goal = Goal(id=new_id(), project_id=project_id, exam_date=body.exam_date)
        db.add(goal)
    else:
        goal.exam_date = body.exam_date
    db.commit()
    db.refresh(goal)
    return goal
