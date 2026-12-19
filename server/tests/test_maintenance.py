"""回收站清理（``purge_recycle`` 之前没有调用点）。

口径：实体看文件 mtime，数据库看 ``deleted_at``，上传会话看 ``updated_at``；
超过 ``recycle_retention_days`` 的一并清掉，未超期的一律不动。
"""

from __future__ import annotations

import os
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from app.db.models import File, Project, UploadSession, utcnow
from app.maintenance import count_expired, purge_expired
from app.storage.local import get_storage
from sqlalchemy import select


def _days_ago(n: int) -> datetime:
    return utcnow() - timedelta(days=n)


def _project(db, pid: str = "p1") -> Project:
    p = Project(id=pid, name="测试", type="graph")
    db.add(p)
    db.flush()
    return p


def _file(db, fid: str, *, deleted_at: datetime | None = None) -> File:
    f = File(
        id=fid,
        project_id="p1",
        orig_name="a.txt",
        server_path=f"ab/{fid}.txt",
        size=3,
        sha256=fid * 2,
        parse_channel="text",
        deleted_at=deleted_at,
    )
    db.add(f)
    db.flush()
    return f


def _recycle_file(name: str, *, age_days: int) -> Path:
    """在回收站里放一个文件，并把 mtime 推到 age_days 天前。"""
    p = get_storage().recycle / "p1" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"abc")
    ts = _days_ago(age_days).replace(tzinfo=None).timestamp()
    os.utime(p, (ts, ts))
    return p


def _clear_recycle() -> None:
    """测试库的回收站目录是共享的（var_test），先清干净才能断言精确个数。"""
    recycle = get_storage().recycle
    if recycle.exists():
        shutil.rmtree(recycle)
    recycle.mkdir(parents=True, exist_ok=True)


def test_purges_only_expired(client, db_session) -> None:
    _clear_recycle()
    _project(db_session)
    old_row = _file(db_session, "f" * 32, deleted_at=_days_ago(10))
    fresh_row = _file(db_session, "g" * 32, deleted_at=_days_ago(1))
    alive = _file(db_session, "h" * 32)

    old_entity = _recycle_file("old.txt", age_days=10)
    fresh_entity = _recycle_file("fresh.txt", age_days=1)

    pending = UploadSession(
        id="s" * 32,
        project_id="p1",
        orig_name="a.txt",
        size=3,
        sha256="0" * 64,
        chunk_size=5,
        total_chunks=1,
        status="pending",
        updated_at=_days_ago(9),
    )
    done = UploadSession(
        id="t" * 32,
        project_id="p1",
        orig_name="a.txt",
        size=3,
        sha256="1" * 64,
        chunk_size=5,
        total_chunks=1,
        status="complete",
        updated_at=_days_ago(9),
    )
    db_session.add_all([pending, done])
    db_session.commit()
    get_storage().session_dir(pending.id)

    preview = count_expired(db_session, keep_days=7)
    assert (preview.recycled_files, preview.file_rows, preview.upload_sessions) == (1, 1, 1)

    result = purge_expired(db_session, keep_days=7)
    assert (result.recycled_files, result.file_rows, result.upload_sessions) == (1, 1, 1)

    assert not old_entity.exists()
    assert fresh_entity.exists()

    ids = {f.id for f in db_session.scalars(select(File)).all()}
    assert old_row.id not in ids
    assert {fresh_row.id, alive.id} <= ids

    assert db_session.get(UploadSession, pending.id) is None
    assert db_session.get(UploadSession, done.id) is not None
    assert not (get_storage().tmp / pending.id).exists()


def test_purges_expired_project_and_moves_orphan_entities(client, db_session) -> None:
    """项目行硬删 + 历史孤儿补搬：改 ``delete_project`` 之前删掉的项目，
    文件实体根本没进回收站，purge 时必须先补搬再删行，否则留磁盘孤儿。"""
    _clear_recycle()
    p = Project(id="p9", name="旧项目", type="graph", deleted_at=_days_ago(10))
    db_session.add(p)
    db_session.flush()
    orphan = File(
        id="z" * 32,
        project_id="p9",
        orig_name="a.txt",
        server_path="zz/zz/z.txt",
        size=3,
        sha256="z" * 64,
        parse_channel="text",
    )
    db_session.add(orphan)
    db_session.commit()

    st = get_storage()
    entity = st.abs_path(orphan.server_path)
    entity.parent.mkdir(parents=True, exist_ok=True)
    entity.write_bytes(b"abc")

    preview = count_expired(db_session, keep_days=7)
    assert preview.projects == 1

    result = purge_expired(db_session, keep_days=7)
    assert result.projects == 1
    assert db_session.get(Project, "p9") is None
    assert db_session.get(File, orphan.id) is None
    assert not entity.exists(), "孤儿实体必须先搬进回收站再删行"
    assert list((st.recycle / "p9").glob("*")), "实体应落在回收站目录里"


def test_purges_expired_project_with_graph_rows(client, db_session) -> None:
    """项目里真有图谱数据时也不能炸：``nodes`` 同时被两条外键路径牵连
    （projects→nodes 是 CASCADE，projects→categories→nodes 是 SET NULL），
    直接删项目行会报 1452，必须先删节点。"""
    _clear_recycle()
    from app.db.models import CardQuote, Category, Edge, Node

    p = Project(id="p7", name="图谱旧项目", type="graph", deleted_at=_days_ago(10))
    db_session.add(p)
    db_session.flush()
    f = File(
        id="y" * 32,
        project_id="p7",
        orig_name="a.pdf",
        server_path="yy/yy/a.pdf",
        size=3,
        sha256="y" * 64,
        parse_channel="text",
    )
    cat = Category(id="c7", project_id="p7", name="分类", sort_order=0)
    n1 = Node(id="n7a", project_id="p7", category_id="c7", name="甲", weight=1)
    n2 = Node(id="n7b", project_id="p7", category_id="c7", name="乙", weight=1)
    db_session.add_all([f, cat])
    db_session.flush()
    db_session.add_all([n1, n2])
    db_session.flush()
    db_session.add(Edge(id="e7", project_id="p7", from_node="n7a", to_node="n7b"))
    db_session.add(CardQuote(id="q7", node_id="n7a", quote_text="引文", file_id="y" * 32))
    db_session.commit()

    result = purge_expired(db_session, keep_days=7)
    assert result.projects == 1
    assert db_session.get(Project, "p7") is None
    assert db_session.get(Category, "c7") is None
    assert db_session.get(Node, "n7a") is None
    assert db_session.get(Edge, "e7") is None
    assert db_session.get(CardQuote, "q7") is None


def test_keeps_everything_within_retention(client, db_session) -> None:
    _clear_recycle()
    _project(db_session)
    keep = _file(db_session, "k" * 32, deleted_at=_days_ago(1))
    entity = _recycle_file("keep.txt", age_days=1)

    result = purge_expired(db_session, keep_days=7)
    assert result.total == 0
    assert entity.exists()
    assert db_session.get(File, keep.id) is not None
