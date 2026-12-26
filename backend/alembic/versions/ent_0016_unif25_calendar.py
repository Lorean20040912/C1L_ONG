"""Calendarul termenelor: UNIF25 (ÎI, GȚ) — declarația unificată, până la 25 martie a anului următor.

Revision ID: ent_0016
Revises: ent_0015
Create Date: 2026-12-21
"""

from alembic import op

revision = "ent_0016"
down_revision = "ent_0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO calendar_event_types (code, name, kind, periodicity, due_day, due_month_offset, link_title, is_active) "
        "VALUES ('UNIF25', 'Declarația unificată UNIF25 (ÎI, GȚ)', 'file', 'year', 25, 3, 'UNIF25', true)"
    )


def downgrade() -> None:
    op.execute("DELETE FROM calendar_events WHERE type_code = 'UNIF25'")
    op.execute("DELETE FROM calendar_event_types WHERE organization_id IS NULL AND code = 'UNIF25'")
