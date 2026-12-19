"""运行期维护：回收站清理。

``recycle_retention_days`` 之前只躺在配置里，``Storage.purge_recycle()`` 也写好了，
但**没有任何调用点** —— 回收站只进不出，磁盘会一直涨。这里把四件清理串起来：

1. 磁盘：回收站里超过保留期的实体文件；
2. 数据库：``deleted_at`` 超期的 ``files`` 行（外键 CASCADE 连带 jobs / pieces / 引文）；
3. 临时区：超期未完成的分块上传会话与残留分片；
4. 项目：``deleted_at`` 超期的项目行。删行前先把项目内还活着的文件实体搬进回收站
   （``delete_project`` 之后才加搬文件的逻辑，历史项目没搬过），再硬删项目行。

调用点：应用启动时清一次（``app.main.lifespan``），之后每 24 小时一次；也可以手动跑
``uv run python -m app.scripts.purge_recycle``（适合挂 Windows 计划任务）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import File, Node, Project, UploadSession, utcnow
from app.storage.local import get_storage

logger = logging.getLogger(__name__)

#: 后台清理间隔（秒）。24 小时。
MAINTENANCE_INTERVAL_SECONDS = 24 * 60 * 60


@dataclass(frozen=True)
class PurgeResult:
    recycled_files: int = 0
    file_rows: int = 0
    upload_sessions: int = 0
    projects: int = 0

    @property
    def total(self) -> int:
        return self.recycled_files + self.file_rows + self.upload_sessions + self.projects


def count_expired(db: Session, *, keep_days: int | None = None) -> PurgeResult:
    """只统计不删除（``--dry-run`` 用），口径必须与 :func:`purge_expired` 一致。"""
    settings = get_settings()
    days = settings.recycle_retention_days if keep_days is None else keep_days
    cutoff = utcnow() - timedelta(days=days)
    cutoff_ts = cutoff.replace(tzinfo=UTC).timestamp()
    storage = get_storage()

    recycled = sum(
        1 for p in storage.recycle.rglob("*") if p.is_file() and p.stat().st_mtime < cutoff_ts
    )
    file_rows = db.scalar(
        select(func.count())
        .select_from(File)
        .where(File.deleted_at.is_not(None), File.deleted_at < cutoff)
    )
    sessions = db.scalar(
        select(func.count())
        .select_from(UploadSession)
        .where(UploadSession.status != "complete", UploadSession.updated_at < cutoff)
    )
    projects = db.scalar(
        select(func.count())
        .select_from(Project)
        .where(Project.deleted_at.is_not(None), Project.deleted_at < cutoff)
    )
    return PurgeResult(recycled, int(file_rows or 0), int(sessions or 0), int(projects or 0))


def purge_expired(db: Session, *, keep_days: int | None = None) -> PurgeResult:
    """清掉超过保留期的回收站实体、软删文件行、废弃上传会话与回收站里的项目。

    ``keep_days`` 不传就用 ``settings.recycle_retention_days``。
    """
    settings = get_settings()
    days = settings.recycle_retention_days if keep_days is None else keep_days
    cutoff = utcnow() - timedelta(days=days)
    storage = get_storage()

    recycled = storage.purge_recycle(days)

    file_rows = list(
        db.scalars(select(File).where(File.deleted_at.is_not(None), File.deleted_at < cutoff))
    )
    for row in file_rows:
        db.delete(row)

    stale_sessions = list(
        db.scalars(
            select(UploadSession).where(
                UploadSession.status != "complete",
                UploadSession.updated_at < cutoff,
            )
        )
    )
    for s in stale_sessions:
        storage.drop_session(s.id)
        db.delete(s)

    # 项目：先给「本迁移之前删除、文件还没搬」的历史项目补搬实体，再硬删项目行
    # （ORM cascade 会连带 files/pieces/jobs/图谱表）。
    expired_projects = list(
        db.scalars(
            select(Project).where(Project.deleted_at.is_not(None), Project.deleted_at < cutoff)
        )
    )
    for p in expired_projects:
        for f in db.scalars(select(File).where(File.project_id == p.id, File.deleted_at.is_(None))):
            f.recycle_path = storage.to_recycle(f.server_path, p.id)
            f.deleted_at = utcnow()
        # **必须先删节点再删项目**：``nodes`` 同时挂在两条外键路径上 ——
        # ``projects → nodes`` 是 CASCADE，``projects → categories → nodes`` 是 SET NULL，
        # 一次删项目时 InnoDB 两条路径打架，实测直接报
        # ``1452 foreign key constraint fails (nodes_ibfk_2)``，整个清理事务回滚。
        # 节点先按项目删掉，``categories`` 的 SET NULL 就没有作用对象了。
        db.execute(delete(Node).where(Node.project_id == p.id))
        db.delete(p)

    db.commit()
    result = PurgeResult(recycled, len(file_rows), len(stale_sessions), len(expired_projects))
    if result.total:
        logger.info(
            "回收站清理：实体 %d、文件行 %d、上传会话 %d、项目 %d（保留 %d 天）",
            result.recycled_files,
            result.file_rows,
            result.upload_sessions,
            result.projects,
            days,
        )
    return result


def purge_safely(keep_days: int | None = None) -> PurgeResult:
    """给后台任务用：自己开会话，失败只记日志，绝不把服务拖挂。"""
    from app.db.session import SessionLocal

    try:
        with SessionLocal() as db:
            return purge_expired(db, keep_days=keep_days)
    except Exception:
        logger.exception("回收站清理失败")
        return PurgeResult()
