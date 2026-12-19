"""备份脚本的轮转逻辑（mysqldump 依赖外部程序，只测纯函数部分）。"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from app.db.models import utcnow
from app.scripts.backup import STAMP_FMT, rotate


def test_rotate_removes_only_expired(tmp_path: Path) -> None:
    old = tmp_path / (utcnow() - timedelta(days=30)).strftime(STAMP_FMT)
    fresh = tmp_path / utcnow().strftime(STAMP_FMT)
    partial = tmp_path / f".partial-{fresh.name}"
    unrelated = tmp_path / "notes"
    for d in (old, fresh, partial, unrelated):
        d.mkdir()

    removed = rotate(tmp_path, keep_days=14)

    assert removed == [old]
    assert not old.exists()
    assert fresh.exists(), "保留期内的备份不能被删"
    assert partial.exists(), "写了一半的备份不能被轮转当成有效备份"
    assert unrelated.exists(), "非时间戳目录不归轮转管"


def test_rotate_disabled_with_zero_days(tmp_path: Path) -> None:
    old = tmp_path / (utcnow() - timedelta(days=365)).strftime(STAMP_FMT)
    old.mkdir()
    assert rotate(tmp_path, keep_days=0) == []
    assert old.exists()
