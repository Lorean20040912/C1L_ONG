"""Calendarul: termene pe regim fiscal (general / IMM 4% / rezident IT Park), termene care se mută înapoi
(situațiile financiare, MITP) și perioada semestrială; tipurile noi (IU17, taxa MITP, TL13, IALS21, SIMM24 …).

Revision ID: cal_0001
Revises: ef_0001
"""

import sqlalchemy as sa
from alembic import op

revision = "cal_0001"
down_revision = "ef_0001"
branch_labels = None
depends_on = None

# (cod, denumire, tip, periodicitate, ziua, luni după perioadă, regimuri, înapoi, ecran, activ)
_TYPES = [
    ("IU17", "Declarația și plata impozitului unic IT Park (IU17)", "file", "month", 25, 1, "it_park", False, "IT Park", True),
    ("TAXA_MITP", "Taxa lunară de rezident MITP (pentru luna curentă)", "pay", "month", 20, 1, "it_park", True, None, True),
    ("PROGNOZA_MITP", "Prognoza veniturilor pe anul următor (mitp.md)", "file", "year", 31, 12, "it_park", True, None, True),
    ("RAPORT_MITP", "Raportul semestrial MITP (mitp.md)", "file", "half", 25, 1, "it_park", True, None, True),
    ("VERIFICARE_MITP", "Verificarea anuală a rezidentului IT Park (auditor independent)", "check", "year", 30, 4, "it_park", True, None, True),
    ("PLATA_IMM4", "Plata impozitului IMM 4% pe trimestru", "pay", "quarter", 25, 1, "imm4", False, "Ordine de plată", True),
    ("SIMM24", "Declarația anuală IMM 4% (SIMM24)", "file", "year", 25, 3, "imm4", False, None, True),
    ("TL13", "Taxele locale, pe semestru (TL13)", "file", "half", 25, 1, "general,imm4", False, "Taxe locale", True),
    ("BIJ17", "Impozitul pe bunurile imobiliare (BIJ17)", "file", "year", 25, 9, "general,imm4", False, None, True),
    ("IALS21", "Nota anuală despre salarii și alte plăți (IALS21)", "file", "year", 25, 1, None, False, None, True),
    ("INR14", "Plăți către nerezidenți (INR14)", "file", "year", 25, 1, None, False, None, False),
    ("NOTA_VENIT", "Nota de venit pentru fiecare angajat", "file", "year", 1, 3, None, False, None, True),
    ("EI7_EI8", "Export și import de servicii (EI-7 / EI-8, BNS)", "file", "quarter", 25, 1, None, False, None, False),
    ("SITUATII_FIN", "Situațiile financiare anuale (BNS)", "file", "year", 30, 5, None, True, None, True),
]


def upgrade() -> None:
    op.add_column("calendar_event_types", sa.Column("regimes", sa.String()))
    op.add_column("calendar_event_types", sa.Column("shift_back", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("calendar_events", sa.Column("shift_back", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    types = sa.table("calendar_event_types", *(sa.column(c) for c in (
        "code", "name", "kind", "periodicity", "due_day", "due_month_offset", "regimes", "shift_back", "link_title", "is_active")))  # fmt: skip
    op.bulk_insert(types, [
        dict(code=c, name=n, kind=k, periodicity=p, due_day=d, due_month_offset=o, regimes=r, shift_back=b, link_title=lt, is_active=a)
        for c, n, k, p, d, o, r, b, lt, a in _TYPES
    ])  # fmt: skip
    # IPC21 / TVA12 / plățile salariale: nu se aplică rezidenților IT Park doar pentru plăți (IPC21 se depune în continuare)
    op.execute("UPDATE calendar_event_types SET regimes = 'general,imm4' "
               "WHERE organization_id IS NULL AND code IN ('PLATA_IMPOZIT_VENIT', 'PLATA_CNAS', 'PLATA_CNAM')")


def downgrade() -> None:
    codes = ", ".join(f"'{t[0]}'" for t in _TYPES)
    op.execute(f"DELETE FROM calendar_events WHERE type_code IN ({codes})")
    op.execute(f"DELETE FROM calendar_event_types WHERE organization_id IS NULL AND code IN ({codes})")
    op.drop_column("calendar_events", "shift_back")
    op.drop_column("calendar_event_types", "shift_back")
    op.drop_column("calendar_event_types", "regimes")
