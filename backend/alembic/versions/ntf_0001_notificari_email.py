"""Notificări pe e-mail: preferințe per utilizator și jurnalul trimiterilor.

Revision ID: ntf_0001
Revises: mrg_0013
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "ntf_0001"
down_revision = "mrg_0013"
branch_labels = None
depends_on = None

_UUID_DEFAULT = sa.text("gen_random_uuid()")
_TABLES = ("notification_preferences", "notification_log")


def upgrade() -> None:
    op.create_table(
        "notification_preferences",
        sa.Column("id", postgresql.UUID(), server_default=_UUID_DEFAULT, nullable=False),
        sa.Column("organization_id", postgresql.UUID(), nullable=False),
        sa.Column("user_id", postgresql.UUID(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("days_before", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("daily_digest", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("notify_tasks", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("notify_calendar", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("notify_assignment", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "user_id"),
    )
    op.create_table(
        "notification_log",
        sa.Column("id", postgresql.UUID(), server_default=_UUID_DEFAULT, nullable=False),
        sa.Column("organization_id", postgresql.UUID(), nullable=False),
        sa.Column("user_id", postgresql.UUID(), nullable=True),
        sa.Column("recipient", sa.String(), nullable=False),
        sa.Column("event_key", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", postgresql.TIMESTAMP(), server_default=sa.text("now()"), nullable=False),
        sa.Column("sent_at", postgresql.TIMESTAMP(), nullable=True),
        sa.Column("next_attempt_at", postgresql.TIMESTAMP(), nullable=True),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "recipient", "event_key"),
    )
    op.create_index("ix_notification_log_status_next", "notification_log", ["status", "next_attempt_at"])
    op.create_index("ix_notification_log_org_created", "notification_log", ["organization_id", "created_at"])
    for table in _TABLES:
        for stmt in enable_rls_sql(table):
            op.execute(stmt)


def downgrade() -> None:
    for table in _TABLES:
        for stmt in disable_rls_sql(table):
            op.execute(stmt)
    op.drop_index("ix_notification_log_org_created", table_name="notification_log")
    op.drop_index("ix_notification_log_status_next", table_name="notification_log")
    op.drop_table("notification_log")
    op.drop_table("notification_preferences")
