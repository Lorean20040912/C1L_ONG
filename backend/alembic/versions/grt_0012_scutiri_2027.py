"""Scutirile la impozitul pe venit din 2027 (Legea nr. 247 din 22.10.2026, MO nr. 543-544 din 31.10.2026).

Scutirea personală 40 020 lei, scutirea personală majorată 46 680 lei, scutirea pentru persoana întreținută
11 040 lei, toate de la 2027-01-01. Rândurile de până acum primesc `valid_to` 2026-12-31. Celelalte scutiri
(soț/soție, întreținută cu dizabilități, plafoanele) rămân cum sunt până la alt act.

Revision ID: grt_0012
Revises: grt_0011
Create Date: 2027-01-01
"""

import sqlalchemy as sa
from alembic import op

revision = "grt_0012"
down_revision = "grt_0011"
branch_labels = None
depends_on = None

FROM, PREV_END = "2027-01-01", "2026-12-31"
BASIS = "Codul fiscal art. 33–35 în redacția Legii nr. 247 din 22.10.2026 (MO nr. 543-544 din 31.10.2026), din 2027"
NEW = {"PERSONAL_EXEMPTION_YEAR": 40020, "MAJOR_PERSONAL_EXEMPTION_YEAR": 46680, "DEPENDENT_EXEMPTION_YEAR": 11040}


def upgrade() -> None:
    conn = op.get_bind()
    for code, value in NEW.items():
        conn.execute(sa.text("DELETE FROM tax_rates WHERE code = :c AND applies_to = 'cim' AND valid_from >= :f"), {"c": code, "f": FROM})
        conn.execute(sa.text("UPDATE tax_rates SET valid_to = :e WHERE code = :c AND applies_to = 'cim' AND valid_from < :f "
                             "AND (valid_to IS NULL OR valid_to >= :f)"), {"c": code, "f": FROM, "e": PREV_END})
        conn.execute(sa.text("INSERT INTO tax_rates (id, code, applies_to, value, is_percent, valid_from, legal_basis) "
                             "VALUES (gen_random_uuid(), :c, 'cim', :v, false, :f, :b)"), {"c": code, "v": value, "f": FROM, "b": BASIS})


def downgrade() -> None:
    conn = op.get_bind()
    for code in NEW:
        conn.execute(sa.text("DELETE FROM tax_rates WHERE code = :c AND applies_to = 'cim' AND valid_from = :f"), {"c": code, "f": FROM})
        conn.execute(sa.text("UPDATE tax_rates SET valid_to = NULL WHERE code = :c AND applies_to = 'cim' AND valid_to = :e"),
                     {"c": code, "e": PREV_END})
