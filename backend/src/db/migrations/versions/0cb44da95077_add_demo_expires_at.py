"""add demo_expires_at to users and workspaces

Revision ID: 0cb44da95077
Revises: 0ebd683a090e
Create Date: 2026-12-12 22:14:14.932204
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0cb44da95077"
down_revision: str | None = "0ebd683a090e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Sandbox da demo pública (ADR-078). Nulo em toda linha existente: só contas e
# workspaces criados por `POST /demo/sessions` recebem valor. O autogenerate também
# propôs recriar `ix_issues_title_description_fts`, falso positivo conhecido da
# comparação de índices por expressão — removido daqui.


def upgrade() -> None:
    op.add_column("users", sa.Column("demo_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "workspaces", sa.Column("demo_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(
        "ix_workspaces_demo_expires_at",
        "workspaces",
        ["demo_expires_at"],
        unique=False,
        postgresql_where=sa.text("demo_expires_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_workspaces_demo_expires_at",
        table_name="workspaces",
        postgresql_where=sa.text("demo_expires_at IS NOT NULL"),
    )
    op.drop_column("workspaces", "demo_expires_at")
    op.drop_column("users", "demo_expires_at")
