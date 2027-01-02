"""Scutirile la impozitul pe venit 2024–2025 după datele SFS („Date informative privind scutirile la impozitul pe venit”).

2024: personală 27 000, majorată 31 500, soț/soție 19 800, întreținută 9 000, întreținută majoră 19 800.
2025 (neschimbate în 2026): 29 700, 34 620, 21 780, 9 900, 21 780. Plafonul venitului persoanei întreținute: 11 280 (2024),
12 400 (din 2025); plafonul pentru scutirea personală 360 000 lei.

Revision ID: ent_0024
Revises: ent_0023
Create Date: 2026-12-24 00:20:00
"""

import sqlalchemy as sa
from alembic import op

revision = "ent_0024"
down_revision = "ent_0023"
branch_labels = None
depends_on = None

SRC24 = "https://dataset.gov.md/dataset/38ec2750-8671-4faa-833d-3041baae0a18/resource/481047a9-0971-4047-bd1e-a9032294d703/download/anul-2024.pdf"
SRC25 = "https://dataset.gov.md/dataset/38ec2750-8671-4faa-833d-3041baae0a18/resource/b4253069-0688-4eab-9c11-e7ed5c5147b1/download/anul-2025.pdf"
BASIS = "Codul fiscal art. 33–35; SFS, date informative privind scutirile la impozitul pe venit, anul "
Y24, Y25 = ("2024-01-01", "2024-12-31"), ("2025-01-01", None)
TIMELINE = {
    "PERSONAL_EXEMPTION_YEAR": [(Y24, 27000), (Y25, 29700)],
    "MAJOR_PERSONAL_EXEMPTION_YEAR": [(Y24, 31500), (Y25, 34620)],
    "SPOUSE_EXEMPTION_YEAR": [(Y24, 19800), (Y25, 21780)],
    "DEPENDENT_EXEMPTION_YEAR": [(Y24, 9000), (Y25, 9900)],
    "DISABLED_DEPENDENT_EXEMPTION_YEAR": [(Y24, 19800), (Y25, 21780)],
    "DEPENDENT_INCOME_CEILING": [(Y24, 11280), (Y25, 12400)],
    "EXEMPTION_INCOME_CEILING": [(("2024-01-01", None), 360000)],
}


def upgrade() -> None:
    conn = op.get_bind()
    codes = list(TIMELINE)
    conn.execute(sa.text("DELETE FROM tax_rates WHERE code = ANY(:c) AND applies_to = 'cim' AND valid_from >= '2024-01-01' "
                         "AND legal_update_id IS NULL").bindparams(c=codes))
    conn.execute(sa.text("UPDATE tax_rates SET valid_to = '2023-12-31' WHERE code = ANY(:c) AND applies_to = 'cim' "
                         "AND valid_from < '2024-01-01' AND (valid_to IS NULL OR valid_to >= '2024-01-01')").bindparams(c=codes))
    for code, periods in TIMELINE.items():
        for (start, end), value in periods:
            year = start[:4]
            conn.execute(
                sa.text("INSERT INTO tax_rates (code, applies_to, value, is_percent, valid_from, valid_to, legal_basis, source_url) "
                        "VALUES (:code, 'cim', :v, false, :f, :t, :b, :u)"),
                {"code": code, "v": value, "f": start, "t": end, "b": BASIS + year, "u": SRC24 if year == "2024" else SRC25},
            )


def downgrade() -> None:
    pass
