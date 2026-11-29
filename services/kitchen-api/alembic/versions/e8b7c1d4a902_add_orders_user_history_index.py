"""Add index for user order history.

Revision ID: e8b7c1d4a902
Revises: d4f0a7b9c211
"""

from collections.abc import Sequence

from alembic import op

revision: str = "e8b7c1d4a902"
down_revision: str | Sequence[str] | None = "d4f0a7b9c211"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX ix_orders_user_created_id "
        "ON orders (user_id, created_at DESC, id DESC)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX ix_orders_user_created_id")
