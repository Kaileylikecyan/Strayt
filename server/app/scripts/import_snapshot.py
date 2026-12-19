"""导入 JSON 全量快照（``GET /export/snapshot`` 的产物），用于换机/灾难恢复。

用法::

    uv run python -m app.scripts.import_snapshot snapshot.json --dry-run
    uv run python -m app.scripts.import_snapshot snapshot.json --force

设计取舍：

- **非空库必须 ``--force``**：导入是整库覆盖语义（先清业务行再灌），
  没有合并逻辑 —— 按 ``id`` 合并会让「快照里已删、库里还在」的记录留下来，
  恢复出来的库和快照对不上，比不恢复更危险。
- **口令哈希不动**：快照按 ADR-0009 剔除了 Argon2id 哈希，导入既不覆盖也不删除
  本机现有的口令；换机后如果新库还没设口令，用 ``set_password`` 补一次。
- **Key 密文依赖 ``STRAYT_SECRET_KEY``**：``api_keys.secret_enc`` 是 Fernet 密文，
  换机导入必须一并带走 ``server/.env``，否则 Key 解不开（只能重新录入）。
- **磁盘实体不在 JSON 里**：快照只含 ``server_path``。原始文件要从备份目录
  ``server/var/backup/<时间戳>/storage/`` 拷回 ``server/var/storage/``，否则
  出处回看/重跑加工会报文件不存在。两份备份要成对使用。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.deps import PASSWORD_HASH_KEY
from app.db.models import (
    ApiKey,
    CardQuote,
    Category,
    CategoryRule,
    Checkin,
    Edge,
    File,
    Flashcard,
    Goal,
    ModelProfile,
    Node,
    Pair,
    Piece,
    Plan,
    Project,
    Setting,
)
from app.db.session import SessionLocal

EXPORT_VERSION = "1"

#: 插入顺序 = 父表先、子表后；删除时反过来。
TABLE_ORDER: list[tuple[str, type]] = [
    ("projects", Project),
    ("files", File),
    ("pieces", Piece),
    ("pairs", Pair),
    ("goals", Goal),
    ("plans", Plan),
    ("checkins", Checkin),
    ("categories", Category),
    ("nodes", Node),
    ("edges", Edge),
    ("card_quotes", CardQuote),
    ("flashcards", Flashcard),
    ("category_rules", CategoryRule),
    ("api_keys", ApiKey),
    ("model_profiles", ModelProfile),
    ("settings", Setting),
]

#: 不含口令哈希的 settings 行才算「有数据」。
_NON_BUSINESS_SETTINGS = Setting.k != PASSWORD_HASH_KEY


def _coerce(model: type, row: dict[str, Any]) -> dict[str, Any]:
    """把 JSON 里的 ISO 字符串转回 Date/DateTime，并拒绝未知字段。

    未知字段通常意味着快照来自更新版本；静默丢弃会做出一个「少了几列」的库，
    比直接报错更难排查。
    """
    columns = {c.name: c for c in model.__table__.columns}
    unknown = set(row) - set(columns)
    if unknown:
        raise ValueError(f"{model.__tablename__}: 快照含未知字段 {sorted(unknown)}")

    out = dict(row)
    for name, value in list(out.items()):
        if value is None or not isinstance(value, str):
            continue
        col_type = columns[name].type
        if isinstance(col_type, sa.DateTime):
            out[name] = datetime.fromisoformat(value)
        elif isinstance(col_type, sa.Date):
            out[name] = date.fromisoformat(value)
    return out


def _count_rows(db: Session) -> int:
    total = 0
    for name, model in TABLE_ORDER:
        stmt = select(func.count()).select_from(model)
        if name == "settings":
            stmt = stmt.where(_NON_BUSINESS_SETTINGS)
        total += int(db.scalar(stmt) or 0)
    return total


def _clear(db: Session) -> None:
    """按子表先行的顺序清空业务数据；保留本机口令哈希。"""
    for name, model in reversed(TABLE_ORDER):
        if name == "settings":
            db.execute(delete(Setting).where(_NON_BUSINESS_SETTINGS))
        else:
            db.execute(delete(model))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="导入 Strayt JSON 全量快照")
    ap.add_argument("snapshot", type=Path, help="export/snapshot 下载的 JSON 文件")
    ap.add_argument("--force", action="store_true", help="非空库也覆盖（先清业务行）")
    ap.add_argument("--dry-run", action="store_true", help="只校验与统计，不写库")
    args = ap.parse_args(argv)

    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")

    try:
        snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"读不了快照：{exc}", file=sys.stderr)
        return 2

    if snapshot.get("export_version") != EXPORT_VERSION:
        print(
            f"快照版本不支持：{snapshot.get('export_version')!r}（本脚本只认 {EXPORT_VERSION!r}）",
            file=sys.stderr,
        )
        return 2

    prepared: dict[str, list[dict[str, Any]]] = {}
    try:
        for name, model in TABLE_ORDER:
            rows = snapshot.get(name, [])
            if not isinstance(rows, list):
                raise ValueError(f"{name}: 期望数组，实得 {type(rows).__name__}")
            prepared[name] = [_coerce(model, row) for row in rows]
    except (ValueError, TypeError) as exc:
        print(f"快照结构不对：{exc}", file=sys.stderr)
        return 2

    counts = {name: len(rows) for name, rows in prepared.items()}
    summary = "、".join(f"{k} {v}" for k, v in counts.items() if v)

    with SessionLocal() as db:
        existing = _count_rows(db)
        if args.dry_run:
            print(f"（dry-run）快照：{summary or '空'}")
            print(f"目标库现有业务行：{existing}；导入会{'覆盖' if existing else '写入'}整库。")
            return 0

        if existing and not args.force:
            print(
                f"目标库已有 {existing} 行业务数据。导入是整库覆盖语义，确认要覆盖请加 --force。",
                file=sys.stderr,
            )
            return 1

        try:
            _clear(db)
            db.flush()
            for name, model in TABLE_ORDER:
                rows = prepared[name]
                if rows:
                    db.execute(model.__table__.insert(), rows)
            db.commit()
        except SQLAlchemyError as exc:
            db.rollback()
            print(f"导入失败，已回滚：{exc}", file=sys.stderr)
            return 1

    print(f"导入完成：{summary or '空快照'}")
    print("提醒：原始文件实体不在 JSON 里，需从备份的 storage/ 目录拷回。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
