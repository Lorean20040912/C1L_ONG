"""Stocarea externă a originalelor (Google Drive / folder local): conexiuni și legătura document → fișier.

Revision ID: drv_0001
Revises: mrg_0013
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "drv_0001"
down_revision = "mrg_0013"
branch_labels = None
depends_on = None

TABLES = ("storage_connections", "stored_files")


def upgrade() -> None:
    op.create_table(
        "storage_connections",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("root_path", sa.String()),
        sa.Column("credentials_enc", sa.Text()),
        sa.Column("owner_user_id", pg.UUID, sa.ForeignKey("users.id")),
        sa.Column("is_default", sa.Boolean(), server_default=sa.text("false")),
        sa.Column("last_sync_at", sa.DateTime(timezone=True)),
        sa.Column("auth_mode", sa.String()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("last_check_at", sa.DateTime(timezone=True)),
        sa.Column("last_check_ok", sa.Boolean()),
        sa.Column("last_check_message", sa.Text()),
        sa.CheckConstraint("provider IN ('local','google_drive')", name="ck_storage_connections_provider"),
    )
    op.create_table(
        "stored_files",
        sa.Column("id", pg.UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", pg.UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("connection_id", pg.UUID, sa.ForeignKey("storage_connections.id", ondelete="SET NULL")),
        sa.Column("document_id", pg.UUID, sa.ForeignKey("documents.id"), unique=True),
        sa.Column("bank_import_id", pg.UUID, sa.ForeignKey("bank_imports.id"), unique=True),
        sa.Column("file_name", sa.String()),
        sa.Column("mime_type", sa.String()),
        sa.Column("size_bytes", sa.Integer()),
        sa.Column("content", sa.LargeBinary()),
        sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_error", sa.Text()),
        sa.Column("remote_id", sa.String()),
        sa.Column("remote_url", sa.String()),
        sa.Column("remote_path", sa.Text()),
        sa.Column("desired_path", sa.Text()),
        sa.Column("uploaded_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.CheckConstraint("status IN ('pending','uploaded','error')", name="ck_stored_files_status"),
        sa.CheckConstraint("document_id IS NOT NULL OR bank_import_id IS NOT NULL", name="ck_stored_files_target"),
    )
    op.create_index("ix_stored_files_org_status", "stored_files", ["organization_id", "status"])
    for t in TABLES:
        for stmt in enable_rls_sql(t):
            op.execute(stmt)


def downgrade() -> None:
    for t in reversed(TABLES):
        for stmt in disable_rls_sql(t):
            op.execute(stmt)
    op.drop_index("ix_stored_files_org_status", table_name="stored_files")
    op.drop_table("stored_files")
    op.drop_table("storage_connections")
