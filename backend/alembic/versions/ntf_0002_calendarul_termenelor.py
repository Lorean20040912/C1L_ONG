"""Calendarul termenelor: tipuri de evenimente, evenimente, abonări pe eveniment, zile nelucrătoare (2026–2027).

Unește și head-urile `ntf_0001` și `tva12_0001`.

Revision ID: ntf_0002
Revises: ntf_0001, tva12_0001
Create Date: 2026-12-04
"""

from datetime import date, timedelta

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.core.rls import disable_rls_sql, enable_rls_sql

revision = "ntf_0002"
down_revision = ("ntf_0001", "tva12_0001")
branch_labels = None
depends_on = None

_UUID_DEFAULT = sa.text("gen_random_uuid()")
_TABLES = ("calendar_event_types", "calendar_events", "calendar_event_subscriptions", "holidays")

# (cod, denumire, tip, periodicitate, formular, ziua, luni după perioadă, cumulativ, ecran, activ)
_TYPES = [
    ("TVA12", "Declarația TVA12", "file", "month", None, 25, 1, False, "TVA12", True),
    ("IPC21", "Declarația IPC21", "file", "month", "IPC21", 25, 1, False, "IPC21", True),
    ("ONG17", "Darea de seamă ONG17", "file", "year", "ONG17", 25, 3, False, "ONG17", True),
    ("5-CON", "Darea de seamă 5-CON", "file", "quarter", "5-CON", 25, 1, False, "5-CON", True),
    ("RSF2", "Raportul financiar RSF2", "file", "year", None, 31, 3, False, "RSF2", True),
    ("PLATA_IMPOZIT_VENIT", "Plata impozitului pe venit din salarii", "pay", "month", None, 25, 1, True, "Ordine de plată", True),
    ("PLATA_CNAS", "Plata contribuțiilor de asigurări sociale (BASS)", "pay", "month", None, 25, 1, True, "Ordine de plată", True),
    ("PLATA_CNAM", "Plata primelor de asigurare medicală (CNAM)", "pay", "month", None, 25, 1, True, "Ordine de plată", True),
    # inactive implicit: termenele nu sunt confirmate cu contabilul-șef
    ("SALARIU", "Plata salariilor", "salary", "month", None, 5, 1, False, "Ordine de plată", False),
    ("VERIFICARE_LUNA", "Verificările contabile ale lunii", "check", "month", None, 10, 1, False, "Verificări", False),
]

# Paștele ortodox (duminica) — Paștele Blajinilor este lunea următoare unei săptămâni
_EASTER = {2026: date(2026, 4, 12), 2027: date(2027, 5, 2)}
# art. 111 alin. (1) Codul muncii; ziua Ocrotirii Copilului (1 iunie) — de confirmat
_FIXED = [
    (1, 1, "Anul Nou"), (1, 7, "Crăciunul pe stil vechi"), (1, 8, "Crăciunul pe stil vechi (a doua zi)"),
    (3, 8, "Ziua internațională a femeii"), (5, 1, "Ziua Muncii"), (5, 9, "Ziua Victoriei și a Europei"),
    (6, 1, "Ziua Ocrotirii Copilului"), (8, 27, "Ziua Independenței"), (8, 31, "Limba noastră"),
    (12, 25, "Crăciunul pe stil nou"),
]  # fmt: skip


def _holidays() -> list[tuple[date, str]]:
    rows = [(date(y, m, d), name) for y in _EASTER for m, d, name in _FIXED]
    for e in _EASTER.values():
        rows += [(e, "Paștele (ziua întâi)"), (e + timedelta(1), "Paștele (ziua a doua)"), (e + timedelta(8), "Paștele Blajinilor")]
    return sorted(rows)


def upgrade() -> None:
    op.create_table(
        "calendar_event_types",
        sa.Column("id", postgresql.UUID(), server_default=_UUID_DEFAULT, nullable=False),
        sa.Column("organization_id", postgresql.UUID(), nullable=True),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("periodicity", sa.String(), nullable=False),
        sa.Column("form_code", sa.String(), nullable=True),
        sa.Column("due_day", sa.Integer(), server_default=sa.text("25"), nullable=False),
        sa.Column("due_month_offset", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("cumulative", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("link_title", sa.String(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "code"),
    )
    op.create_table(
        "calendar_events",
        sa.Column("id", postgresql.UUID(), server_default=_UUID_DEFAULT, nullable=False),
        sa.Column("organization_id", postgresql.UUID(), nullable=False),
        sa.Column("type_code", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("periodicity", sa.String(), nullable=False),
        sa.Column("period_from", sa.Date(), nullable=False),
        sa.Column("period_to", sa.Date(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("cumulative", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("form_code", sa.String(), nullable=True),
        sa.Column("link_title", sa.String(), nullable=True),
        sa.Column("calendar_id", postgresql.UUID(), nullable=True),
        sa.Column("done_at", postgresql.TIMESTAMP(), nullable=True),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.ForeignKeyConstraint(["calendar_id"], ["reporting_calendar.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "type_code", "period_from"),
    )
    op.create_index("ix_calendar_events_org_due", "calendar_events", ["organization_id", "due_date"])
    op.create_table(
        "calendar_event_subscriptions",
        sa.Column("id", postgresql.UUID(), server_default=_UUID_DEFAULT, nullable=False),
        sa.Column("organization_id", postgresql.UUID(), nullable=False),
        sa.Column("user_id", postgresql.UUID(), nullable=False),
        sa.Column("event_id", postgresql.UUID(), nullable=False),
        sa.Column("days_before", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("created_at", postgresql.TIMESTAMP(), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["event_id"], ["calendar_events.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", "user_id"),
    )
    op.create_table(
        "holidays",
        sa.Column("id", postgresql.UUID(), server_default=_UUID_DEFAULT, nullable=False),
        sa.Column("organization_id", postgresql.UUID(), nullable=True),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("is_working", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "day"),
    )
    for table in _TABLES:
        for stmt in enable_rls_sql(table):
            op.execute(stmt)

    types = sa.table(
        "calendar_event_types",
        *(sa.column(c) for c in ("code", "name", "kind", "periodicity", "form_code", "due_day", "due_month_offset", "cumulative", "link_title", "is_active")),
    )
    op.bulk_insert(
        types,
        [
            dict(code=c, name=n, kind=k, periodicity=p, form_code=f, due_day=d, due_month_offset=o, cumulative=cu, link_title=lt, is_active=a)
            for c, n, k, p, f, d, o, cu, lt, a in _TYPES
        ],
    )
    hol = sa.table("holidays", sa.column("day", sa.Date()), sa.column("name"))
    op.bulk_insert(hol, [dict(day=d, name=n) for d, n in _holidays()])


def downgrade() -> None:
    for table in _TABLES:
        for stmt in disable_rls_sql(table):
            op.execute(stmt)
    op.drop_table("holidays")
    op.drop_table("calendar_event_subscriptions")
    op.drop_index("ix_calendar_events_org_due", table_name="calendar_events")
    op.drop_table("calendar_events")
    op.drop_table("calendar_event_types")
