"""Formulele pe subconturile de gradul II (Planul general de conturi): 534.2 / 534.3, 533.1 / 533.2, 713.1,
iar înregistrările existente pe 241, 242, 243, 221, 521, 531, 226, 533, 534 se mută pe subcontul lor,
cu rulajele refăcute. Doar acolo unde organizația are subcontul în plan."""

import sqlalchemy as sa
from alembic import op

revision = "ent_0026"
down_revision = "ent_0025"
branch_labels = None
depends_on = None

DEFAULT_SUB = {"242": "242.1", "243": "243.1", "221": "221.1", "521": "521.1", "531": "531.1", "226": "226.1",
               "216": "216.1", "217": "217.1"}

# regulile globale: (tipul documentului, operațiunea, partea, contul vechi) → subcontul
RULES = [
    ("payroll", "income_tax_withholding", "credit_account", "534", "534.2"),
    ("payroll", "cnam_withholding", "credit_account", "533", "533.2"),
    ("payroll", "employer_contribution", "credit_account", "533", "533.1"),
    ("payroll", "employer_contribution", "debit_account", "713", "713.1"),
    ("payroll", "salary_expense", "debit_account", "713", "713.1"),
    ("individual_payment", "income_tax_withholding", "credit_account", "534", "534.3"),
]


def _move(conn, where_sql: str, side: str, src: str, dst: str) -> None:
    """Mută partea (debit/credit) a rândurilor de pe contul src pe dst, în fiecare organizație care are dst."""
    conn.execute(sa.text(f"""
        UPDATE entry_lines e SET {side}_account_id = t.id
        FROM accounts s JOIN accounts t ON t.organization_id = s.organization_id AND t.code = :dst
        WHERE s.code = :src AND e.{side}_account_id = s.id {where_sql}"""), {"src": src, "dst": dst})


def upgrade() -> None:
    conn = op.get_bind()
    for doc_type, operation, side, old, new in RULES:
        conn.execute(sa.text(f"""UPDATE posting_rules SET {side} = :new
            WHERE document_type = :t AND operation = :o AND {side} = :old AND valid_to IS NULL"""),
                     {"new": new, "t": doc_type, "o": operation, "old": old})
    # plata contribuțiilor: CNAS pe 533.1, CNAM pe 533.2 (ca la calcul)
    rows = conn.execute(sa.text("""SELECT id FROM posting_rules WHERE document_type = 'payment_order'
        AND operation = 'tax_payment' AND debit_account = '533' AND valid_to IS NULL""")).all()
    for (rid,) in rows:
        conn.execute(sa.text("""INSERT INTO posting_rules (organization_id, document_type, operation, conditions,
            debit_account, credit_account, analytics, source_ref, valid_from, valid_to, version, changed_by, change_reason, release_id)
            SELECT organization_id, document_type, operation, '{"tax_kind": "cnam"}'::jsonb, '533.2', credit_account, analytics,
                   source_ref, valid_from, NULL, version, changed_by, 'CNAM pe subcontul 533.2', release_id
            FROM posting_rules WHERE id = :id"""), {"id": rid})
        conn.execute(sa.text("""UPDATE posting_rules SET conditions = '{"tax_kind": "cnas"}'::jsonb, debit_account = '533.1',
            change_reason = 'CNAS pe subcontul 533.1' WHERE id = :id"""), {"id": rid})
    conn.execute(sa.text("""UPDATE posting_rules SET debit_account = '534.2' WHERE document_type = 'payment_order'
        AND operation = 'tax_payment' AND debit_account = '534' AND valid_to IS NULL"""))

    # înregistrările existente — impozite și contribuții după contul corespondent / felul plății
    pay = "e.document_id IN (SELECT document_id FROM payment_orders WHERE tax_kind = '{k}')"
    for side, other in (("credit", "debit"), ("debit", "credit")):
        corr = lambda codes: (f"AND e.{other}_account_id IN (SELECT id FROM accounts WHERE code IN ({codes}) "  # noqa: E731
                              f"OR code LIKE '531.%')")
        _move(conn, corr("'531'"), side, "534", "534.2")
        _move(conn, f"AND e.{other}_account_id IN (SELECT id FROM accounts WHERE code = '544')", side, "534", "534.3")
        _move(conn, "AND " + pay.format(k="income_tax"), side, "534", "534.2")
        _move(conn, corr("'531'"), side, "533", "533.2")
        _move(conn, f"AND e.{other}_account_id IN (SELECT id FROM accounts WHERE code ~ '^(71[3678]|8)')", side, "533", "533.1")
        _move(conn, "AND " + pay.format(k="cnas"), side, "533", "533.1")
        _move(conn, "AND " + pay.format(k="cnam"), side, "533", "533.2")
    # costul vânzărilor: mărfuri / produse
    for side, other in (("debit", "credit"), ("credit", "debit")):
        _move(conn, f"AND e.{other}_account_id IN (SELECT id FROM accounts WHERE code ~ '^217(\\.|$)')", side, "711", "711.2")
        _move(conn, f"AND e.{other}_account_id IN (SELECT id FROM accounts WHERE code ~ '^216(\\.|$)')", side, "711", "711.1")
    # conturile cu subcont implicit
    for side in ("debit", "credit"):
        _move(conn, "AND e.currency IS NOT NULL AND e.currency <> 'MDL'", side, "241", "241.2")
        _move(conn, "", side, "241", "241.1")
        for src, dst in DEFAULT_SUB.items():
            _move(conn, "", side, src, dst)
    for src, dst in {**DEFAULT_SUB, "241": "241.1"}.items():
        for table in ("opening_balances", "bank_accounts"):
            conn.execute(sa.text(f"""UPDATE {table} x SET account_id = t.id
                FROM accounts s JOIN accounts t ON t.organization_id = s.organization_id AND t.code = :dst
                WHERE s.code = :src AND x.account_id = s.id"""), {"src": src, "dst": dst})

    # rulajele conturilor atinse, refăcute din înregistrări
    fam = "SELECT id FROM accounts WHERE code ~ '^(241|242|243|221|521|531|226|533|534|713|216|217|711)(\\.|$)'"
    conn.execute(sa.text(f"DELETE FROM account_turnovers WHERE account_id IN ({fam})"))
    conn.execute(sa.text(f"""
        INSERT INTO account_turnovers (organization_id, account_id, period, grant_id, currency, debit, credit,
                                       debit_currency, credit_currency)
        SELECT organization_id, account_id, period, grant_id, currency, sum(dt), sum(kt), sum(dtc), sum(ktc) FROM (
            SELECT organization_id, debit_account_id AS account_id, date_trunc('month', entry_date)::date AS period,
                   grant_id, coalesce(currency, 'MDL') AS currency, amount AS dt, 0 AS kt,
                   coalesce(currency_amount, 0) AS dtc, 0 AS ktc FROM entry_lines
            UNION ALL
            SELECT organization_id, credit_account_id, date_trunc('month', entry_date)::date, grant_id,
                   coalesce(currency, 'MDL'), 0, amount, 0, coalesce(currency_amount, 0) FROM entry_lines
        ) x WHERE account_id IN ({fam})
        GROUP BY organization_id, account_id, period, grant_id, currency"""))


def downgrade() -> None:
    pass  # mutarea pe subconturi nu se desface (soldul sintetic rămâne suma subconturilor)
