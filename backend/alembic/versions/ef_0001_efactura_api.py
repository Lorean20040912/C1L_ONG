"""e-Factura API: utilizatorul API al organizației (parola criptată) și starea sincronizării zilnice.

Revision ID: ef_0001
Revises: ap_0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "ef_0001"
down_revision = "ap_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "efactura_api_settings",
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), primary_key=True),
        sa.Column("username", sa.String(), nullable=False),
        sa.Column("password_enc", sa.Text(), nullable=False),
        sa.Column("url", sa.String(), server_default=sa.text("'https://api-test.fisc.md/Service.svc'"), nullable=False),
        sa.Column("auto_sync", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_sync_at", pg.TIMESTAMP()),
        sa.Column("last_status", sa.String()),
        sa.Column("last_error", sa.Text()),
        sa.Column("synced_until", sa.Date()),
    )
    for stmt in enable_rls_sql("efactura_api_settings"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in disable_rls_sql("efactura_api_settings"):
        op.execute(stmt)
    op.drop_table("efactura_api_settings")
