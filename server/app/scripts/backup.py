"""数据库 + 原始文件的整包备份（``backup_dir`` 之前只有配置、没有脚本）。

    uv run python -m app.scripts.backup
    uv run python -m app.scripts.backup --keep-days 30
    uv run python -m app.scripts.backup --no-storage      # 只备份数据库

产物是 ``<data_dir>/backup/<时间戳>/``：

- ``db.sql``          ``mysqldump`` 全库（结构 + 数据，utf8mb4，单事务一致性快照）
- ``storage/``        原始资料文件（与 ``db.sql`` 里的相对路径一一对应）
- ``manifest.json``   时间、行数、字节数、schema 版本，便于核对与事后排查

备份先写到 ``.partial-<时间戳>``，成功后整体改名，避免中途失败留下半个备份被
轮转逻辑当成有效备份。完成后按 ``--keep-days``（默认 ``backup_retention_days``）删除旧目录。

**为什么不用 ``/export/snapshot``**：那是给用户看的业务 JSON 快照，没有磁盘文件，
也没有恢复路径；这里要的是能直接还原的物理备份。

``mysqldump`` 的查找顺序：``--mysqldump`` → ``STRAYT_MYSQLDUMP`` 环境变量 → ``PATH``
→ 本机常见安装位置（免安装 ZIP 的 MySQL 不在 PATH 里，见 AGENTS.md §1）。
密码走 ``MYSQL_PWD`` 环境变量，不出现在命令行/进程列表里。
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.db.models import File, Project, utcnow
from app.db.session import SessionLocal

STAMP_FMT = "%Y%m%d-%H%M%S"

#: 本机常见位置（免安装 ZIP / 官方安装包）。只是兜底，优先看环境变量和 PATH。
_CANDIDATE_GLOBS = (
    r"D:\strayt-mysql\*\bin\mysqldump.exe",
    r"C:\Program Files\MySQL\MySQL Server *\bin\mysqldump.exe",
    r"C:\Program Files\MySQL\*\bin\mysqldump.exe",
    r"C:\Program Files (x86)\MySQL\*\bin\mysqldump.exe",
)


def resolve_mysqldump(explicit: str | None = None) -> Path:
    """找到 mysqldump.exe；找不到就抛错并给出可操作的提示。"""
    if explicit:
        p = Path(explicit)
        if not p.exists():
            raise FileNotFoundError(f"--mysqldump 指向的文件不存在：{p}")
        return p

    env = os.environ.get("STRAYT_MYSQLDUMP")
    if env:
        p = Path(env)
        if not p.exists():
            raise FileNotFoundError(f"STRAYT_MYSQLDUMP 指向的文件不存在：{p}")
        return p

    found = shutil.which("mysqldump")
    if found:
        return Path(found)

    for pattern in _CANDIDATE_GLOBS:
        hits = sorted(glob.glob(pattern))
        if hits:
            return Path(hits[-1])
    raise FileNotFoundError(
        "找不到 mysqldump.exe。免安装 MySQL 不在 PATH 里，请设置环境变量：\n"
        r'  $env:STRAYT_MYSQLDUMP = "D:\strayt-mysql\mysql-8.0.28-winx64\bin\mysqldump.exe"'
    )


def dump_database(url: str, out_file: Path, exe: Path) -> None:
    """调 mysqldump 导出全库。用 ``--result-file`` 而不是 shell 重定向，避免编码问题。"""
    u = make_url(url)
    if not u.database:
        raise ValueError("连接串里没有库名，无法备份")
    cmd = [
        str(exe),
        f"--host={u.host or '127.0.0.1'}",
        f"--port={u.port or 3306}",
        f"--user={u.username or 'root'}",
        "--single-transaction",
        "--quick",
        "--default-character-set=utf8mb4",
        "--no-tablespaces",
        "--databases",
        u.database,
        f"--result-file={out_file}",
    ]
    env = dict(os.environ)
    if u.password:
        env["MYSQL_PWD"] = u.password  # 不走命令行，避免进进程列表
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"mysqldump 失败（exit={proc.returncode}）：{proc.stderr.strip()}")


def _tree_size(root: Path) -> tuple[int, int]:
    files = 0
    total = 0
    for p in root.rglob("*"):
        if p.is_file():
            files += 1
            total += p.stat().st_size
    return files, total


def rotate(backup_root: Path, keep_days: int) -> list[Path]:
    """删掉超过保留期的备份目录（只看时间戳命名的目录，忽略 ``.partial-``）。"""
    if keep_days <= 0:
        return []
    cutoff = utcnow() - timedelta(days=keep_days)
    removed: list[Path] = []
    if not backup_root.exists():
        return removed
    for d in backup_root.iterdir():
        if not d.is_dir() or d.name.startswith("."):
            continue
        try:
            stamp = datetime.strptime(d.name, STAMP_FMT)
        except ValueError:
            continue
        if stamp < cutoff:
            shutil.rmtree(d, ignore_errors=True)
            removed.append(d)
    return removed


def run_backup(
    *,
    mysqldump: str | None = None,
    keep_days: int | None = None,
    with_storage: bool = True,
) -> Path:
    settings = get_settings()
    settings.ensure_dirs()
    root = settings.backup_dir
    stamp = utcnow().strftime(STAMP_FMT)
    final = root / stamp
    staging = root / f".partial-{stamp}"
    if final.exists():
        raise FileExistsError(f"同一秒内重复备份：{final}")

    staging.mkdir(parents=True, exist_ok=False)
    try:
        exe = resolve_mysqldump(mysqldump)
        db_file = staging / "db.sql"
        dump_database(settings.db_url, db_file, exe)

        storage_files = storage_bytes = 0
        if with_storage:
            dest = staging / "storage"
            shutil.copytree(settings.storage_dir, dest, dirs_exist_ok=True)
            storage_files, storage_bytes = _tree_size(dest)

        with SessionLocal() as db:
            project_count = db.scalar(select(func.count()).select_from(Project)) or 0
            file_count = db.scalar(select(func.count()).select_from(File)) or 0

        manifest = {
            "created_at": utcnow().isoformat(timespec="seconds"),
            "app": settings.app_name,
            "schema_version": settings.snapshot_schema_version,
            "database": {
                "name": make_url(settings.db_url).database,
                "dump_bytes": db_file.stat().st_size,
                "projects": project_count,
                "files": file_count,
            },
            "storage": {"included": with_storage, "files": storage_files, "bytes": storage_bytes},
        }
        (staging / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        staging.rename(final)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    days = settings.backup_retention_days if keep_days is None else keep_days
    removed = rotate(root, days)
    for d in removed:
        print(f"已删除过期备份：{d.name}")
    return final


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="备份 Strayt 数据库与原始资料")
    ap.add_argument("--mysqldump", default=None, help="mysqldump.exe 路径（默认自动查找）")
    ap.add_argument("--keep-days", type=int, default=None, help="备份保留天数，默认取配置")
    ap.add_argument("--no-storage", action="store_true", help="只备份数据库，不复制原始文件")
    args = ap.parse_args(argv)

    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")

    try:
        dest = run_backup(
            mysqldump=args.mysqldump,
            keep_days=args.keep_days,
            with_storage=not args.no_storage,
        )
    except Exception as exc:
        print(f"备份失败：{exc}", file=sys.stderr)
        return 1

    manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
    print(f"备份完成：{dest}")
    print(
        f"  数据库 {manifest['database']['dump_bytes']} 字节"
        f"（项目 {manifest['database']['projects']} / 文件 {manifest['database']['files']}）"
    )
    if manifest["storage"]["included"]:
        print(f"  原始文件 {manifest['storage']['files']} 个 / {manifest['storage']['bytes']} 字节")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
