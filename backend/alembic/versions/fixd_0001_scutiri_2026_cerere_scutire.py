"""Scutirile 2026 (CF art. 33–35) și cererea de scutire cu soț/soție și persoane întreținute.

- `tax_rates`: scutirea majorată 34 620 lei (art. 33 alin. 2), persoană întreținută cu dizabilități
  severe/accentuate/congenitale 21 780 lei (art. 35), scutirea pentru soț/soție 21 780 lei (art. 34 alin. 2),
  plafonul venitului anual pentru scutirile personale 360 000 lei, venitul maxim al persoanei întreținute
  12 400 lei/an — toate valabile de la 2026-01-01; rândurile 2025 (30 000 / 30 000) primesc `valid_to` 2025-12-31.
- `exemption_claims`: `spouse_has_exemption` (soțul/soția beneficiază de scutire personală → nu se acordă) și
  `dependent_income` (venitul anual declarat al persoanei întreținute, fără alocațiile de stat pentru dizabilități).

Revision ID: fixd_0001
Revises: mrg_0010
Create Date: 2026-11-30
"""

import uuid
from datetime import date

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "fixd_0001"
down_revision = "mrg_0010"
branch_labels = None
depends_on = None

FROM = date(2026, 1, 1)
# (code, value, legal_basis) — toate pentru CIM, valabile de la 2026-01-01
NEW_RATES = [
    ("MAJOR_PERSONAL_EXEMPTION_YEAR", "34620", "Codul fiscal art. 33 alin.(2) — scutirea personală majorată anuală, 2026"),
    (
        "DISABLED_DEPENDENT_EXEMPTION_YEAR",
        "21780",
        "Codul fiscal art. 35 — persoană întreținută cu dizabilități severe, accentuate sau congenitale, 2026",
    ),
    ("SPOUSE_EXEMPTION_YEAR", "21780", "Codul fiscal art. 34 alin.(2) — scutirea suplimentară pentru soț/soție, 2026"),
    (
        "EXEMPTION_INCOME_CEILING",
        "360000",
        "Codul fiscal art. 33 — scutirile personale se pierd dacă venitul anual impozabil atinge 360 000 lei",
    ),
    (
        "DEPENDENT_INCOME_CEILING",
        "12400",
        "Codul fiscal art. 35 — venitul anual maxim al persoanei întreținute (fără alocațiile de stat pentru dizabilități)",
    ),
]
CLOSED = ("MAJOR_PERSONAL_EXEMPTION_YEAR", "DISABLED_DEPENDENT_EXEMPTION_YEAR")

tax_rates = sa.table(
    "tax_rates",
    sa.column("id", sa.UUID),
    sa.column("code", sa.String),
    sa.column("applies_to", postgresql.ENUM("cim", "civil", name="contract_type", create_type=False)),
    sa.column("value", sa.Numeric),
    sa.column("is_percent", sa.Boolean),
    sa.column("valid_from", sa.Date),
    sa.column("legal_basis", sa.String),
)


def upgrade() -> None:
    for code in CLOSED:
        op.execute(
            sa.text(
                "UPDATE tax_rates SET valid_to = :to_date WHERE code = :code AND applies_to = 'cim' "
                "AND valid_from < :vf AND valid_to IS NULL"
            ).bindparams(to_date=date(2025, 12, 31), code=code, vf=FROM)
        )
    op.bulk_insert(
        tax_rates,
        [
            {
                "id": uuid.uuid4(), "code": code, "applies_to": "cim", "value": value,
                "is_percent": False, "valid_from": FROM, "legal_basis": basis,
            }
            for code, value, basis in NEW_RATES
        ],
    )  # fmt: skip
    op.add_column("exemption_claims", sa.Column("spouse_has_exemption", sa.Boolean(), server_default=sa.text("false"), nullable=True))
    op.add_column("exemption_claims", sa.Column("dependent_income", sa.Numeric(15, 2), nullable=True))


def downgrade() -> None:
    op.drop_column("exemption_claims", "dependent_income")
    op.drop_column("exemption_claims", "spouse_has_exemption")
    op.execute(
        sa.text("DELETE FROM tax_rates WHERE valid_from = :vf AND code = ANY(:codes)").bindparams(
            vf=FROM, codes=[c for c, _, _ in NEW_RATES]
        )
    )
    op.execute(
        sa.text("UPDATE tax_rates SET valid_to = NULL WHERE code = ANY(:codes) AND valid_to = :to_date").bindparams(
            codes=list(CLOSED), to_date=date(2025, 12, 31)
        )
    )
