"""files_recycle_path

Revision ID: e7b1c9d2f4a6
Revises: c3e91a4b7d55
Create Date: 2026-11-01 12:00:00.000000

给 ``files`` 加 ``recycle_path``：软删时记录实体在回收站里的相对路径。

**为什么需要**：``Storage.to_recycle()`` 会把实体改名成
``<project_id>/<时间戳>-<文件名>``，而 ``files.server_path`` 指向的是
内容寻址的原路径（``sha[:2]/sha[2:4]/<sha><ext>``）。没有这一列，恢复时
无从知道回收站里哪个文件是它 —— 只能扫目录猜文件名，遇到同名/多次删除就不可靠。

**NULL 的含义**：存量软删行（本迁移之前删掉的）没有记录，恢复接口会退化为
「按内容寻址路径探测实体是否存在」，探测不到就明确报 409 让用户重传，不猜。

**为什么不存绝对路径**：和 ``server_path`` 一样，换机/迁目录不能失效。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7b1c9d2f4a6"
down_revision: str | None = "c3e91a4b7d55"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("files", sa.Column("recycle_path", sa.String(length=512), nullable=True))


def downgrade() -> None:
    op.drop_column("files", "recycle_path")
