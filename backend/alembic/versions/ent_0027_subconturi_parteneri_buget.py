"""Subconturile care depind de date: partenerii din străinătate pe 221.2 / 521.2, plățile către buget pe subcontul
datoriei după destinația plății (534.2, 534.4, 533.1, 533.2 …), comisioanele bancare pe 713.5. Rulajele refăcute."""

import sqlalchemy as sa
from alembic import op

revision = "ent_0027"
down_revision = "ent_0026"
branch_labels = None
depends_on = None

FAMILIES = "^(221|521|533|534|713)(\\.|$)"


def _target(conn, org, code):
    return conn.execute(sa.text("SELECT id FROM accounts WHERE organization_id = :o AND code = :c"),
                        {"o": org, "c": code}).scalar()


def upgrade() -> None:
    from app.catalogs.subaccounts import tax_subaccount

    conn = op.get_bind()
    # 1. parteneri nerezidenți / din altă țară: 221.1 → 221.2, 521.1 → 521.2
    for side in ("debit", "credit"):
        for src, dst in (("221.1", "221.2"), ("521.1", "521.2")):
            conn.execute(sa.text(f"""
                UPDATE entry_lines e SET {side}_account_id = t.id
                FROM accounts s JOIN accounts t ON t.organization_id = s.organization_id AND t.code = :dst
                WHERE s.code = :src AND e.{side}_account_id = s.id AND EXISTS (
                    SELECT 1 FROM entry_line_analytics a JOIN counterparties c ON c.id = a.ref_id
                    WHERE a.entry_line_id = e.id AND a.entry_date = e.entry_date AND a.subconto_type = 'counterparty'
                      AND (c.is_resident IS FALSE OR (coalesce(trim(c.country), '') <> ''
                           AND upper(trim(c.country)) NOT IN ('MD', 'MDA', 'MOLDOVA', 'REPUBLICA MOLDOVA'))))"""),
                {"src": src, "dst": dst})
    # 2. plăți către buget / contribuții de pe contul sintetic, după destinația plății
    rows = conn.execute(sa.text("""
        SELECT e.id, e.entry_date, e.organization_id, a.code,
               coalesce(td.operation, po.operation), coalesce(td.purpose, po.purpose)
        FROM entry_lines e JOIN accounts a ON a.id = e.debit_account_id
        LEFT JOIN treasury_docs td ON td.document_id = e.document_id
        LEFT JOIN payment_orders po ON po.document_id = e.document_id
        WHERE a.code IN ('533', '534') AND coalesce(td.operation, po.operation) IN ('budget', 'social')""")).all()
    for line_id, day, org, code, operation, purpose in rows:
        sub = tax_subaccount(purpose, operation)
        if sub and sub.startswith(code) and (acc := _target(conn, org, sub)):
            conn.execute(sa.text("UPDATE entry_lines SET debit_account_id = :a WHERE id = :i AND entry_date = :d"),
                         {"a": acc, "i": line_id, "d": day})
    # 3. comisioane bancare pe 713.5 „servicii cu destinație administrativă” (doar cele lăsate pe 713)
    conn.execute(sa.text("""
        UPDATE entry_lines e SET debit_account_id = t.id
        FROM accounts s JOIN accounts t ON t.organization_id = s.organization_id AND t.code = '713.5'
        WHERE s.code = '713' AND e.debit_account_id = s.id AND e.document_id IN (
            SELECT document_id FROM treasury_docs WHERE operation = 'bank_fee'
            UNION SELECT document_id FROM payment_orders WHERE operation = 'bank_fee')"""))

    # 4. subconturile conturilor în valută (243 → 243.1) și casa în valută 241.2 sunt conturi în valută
    conn.execute(sa.text("""
        UPDATE accounts c SET is_currency = TRUE FROM accounts p
        WHERE p.organization_id = c.organization_id AND p.is_currency IS TRUE AND c.code LIKE p.code || '.%'
          AND c.is_currency IS NOT TRUE"""))
    conn.execute(sa.text("UPDATE accounts SET is_currency = TRUE WHERE code = '241.2' AND is_currency IS NOT TRUE"))

    fam = f"SELECT id FROM accounts WHERE code ~ '{FAMILIES}'"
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
    pass
