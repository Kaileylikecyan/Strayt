"""手动清一次回收站（给 Windows 计划任务 / cron 用）。

服务端启动时也会清一次，之后每 24 小时一次（``app.maintenance``）。这个脚本是给
「服务不常开、但想每天清」的场景准备的：

    uv run python -m app.scripts.purge_recycle
    uv run python -m app.scripts.purge_recycle --keep-days 3
    uv run python -m app.scripts.purge_recycle --dry-run

清的是：回收站里超期的实体文件、``deleted_at`` 超期的 files 行（连带 jobs/pieces）、
``deleted_at`` 超期的项目（连同其下所有业务行）、超期未完成的分块上传会话。
"""

from __future__ import annotations

import argparse
import sys

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.maintenance import count_expired, purge_expired


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="清理 Strayt 回收站与废弃上传会话")
    ap.add_argument("--keep-days", type=int, default=None, help="保留天数，默认取配置")
    ap.add_argument("--dry-run", action="store_true", help="只统计，不删除")
    args = ap.parse_args(argv)

    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")

    settings = get_settings()
    days = settings.recycle_retention_days if args.keep_days is None else args.keep_days
    if days < 0:
        print("保留天数不能为负。", file=sys.stderr)
        return 2

    with SessionLocal() as db:
        if args.dry_run:
            r = count_expired(db, keep_days=days)
            print(
                f"（dry-run，保留 {days} 天）将清理："
                f"实体 {r.recycled_files}、文件行 {r.file_rows}、会话 {r.upload_sessions}、"
                f"项目 {r.projects}"
            )
            return 0
        result = purge_expired(db, keep_days=days)

    print(
        f"清理完成（保留 {days} 天）："
        f"实体 {result.recycled_files}、文件行 {result.file_rows}、"
        f"上传会话 {result.upload_sessions}、项目 {result.projects}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
