"""Conturile de costuri de producție pentru SRL / SA: 215 „Producția în curs de execuție”, 812 „Activități auxiliare” și 821 „Costuri indirecte de
producție” (planul de conturi, Ordinul MF nr. 119/2013), lipsă în șablonul `general` — fără ele nu se pot
înregistra costurile indirecte ale secțiilor și repartizarea lor pe comenzi; regula `prod_wip` (Dt 215 — Kt 811):
producția neterminată la sfârșitul lunii, în raportul de producție.

Revision ID: ent_0003
Revises: ent_0002
Create Date: 2026-12-19
"""

from datetime import date

from alembic import op

revision = "ent_0003"
down_revision = "ent_0002"
branch_labels = None
depends_on = None

ADD = [{"code": "215", "name": "Producția în curs de execuție", "kind": "active"},
       {"code": "812", "name": "Activități auxiliare", "kind": "active"},
       {"code": "821", "name": "Costuri indirecte de producție", "kind": "active"}]  # fmt: skip
NGO = "'ngo_association', 'ngo_foundation', 'ngo_other'"
TEMPLATE_DATE = date(2026, 12, 19)
WHY = "Raport de producție: producția în curs de execuție la sfârșitul lunii"


def upgrade() -> None:
    import json
    import uuid

    import sqlalchemy as sa

    conn = op.get_bind()
    row = conn.execute(sa.text("SELECT version, accounts FROM coa_templates WHERE code = 'general' ORDER BY version DESC LIMIT 1")).first()
    version, accounts = (row[0], list(row[1])) if row else (0, [])
    have = {a["code"] for a in accounts}
    accounts += [a for a in ADD if a["code"] not in have]
    conn.execute(
        sa.text("INSERT INTO coa_templates (id, code, version, valid_from, accounts) VALUES (:id, 'general', :v, :vf, CAST(:a AS jsonb))"),
        {"id": uuid.uuid4(), "v": version + 1, "vf": TEMPLATE_DATE, "a": json.dumps(accounts, ensure_ascii=False)},
    )
    for a in ADD:
        conn.execute(
            sa.text(
                "INSERT INTO accounts (id, organization_id, code, name, account_kind) "
                "SELECT gen_random_uuid(), o.id, CAST(:code AS varchar), :name, CAST(:kind AS account_kind) FROM organizations o "
                f"WHERE o.accounting_method = 'double_entry' AND CAST(o.entity_type AS text) NOT IN ({NGO}) "
                "AND NOT EXISTS (SELECT 1 FROM accounts x WHERE x.organization_id = o.id AND x.code = CAST(:code AS varchar))"
            ),
            a,
        )
    conn.execute(
        sa.text(
            "INSERT INTO posting_rules (id, organization_id, document_type, operation, conditions, debit_account, "
            "credit_account, analytics, source_ref, valid_from, version, change_reason) "
            "VALUES (:id, NULL, 'dep_doc', 'prod_wip', NULL, '215', '811', CAST('{}' AS jsonb), 'OMF 119/2013; SNC „Stocuri”', "
            ":vf, 1, :why)"
        ),
        {"id": uuid.uuid4(), "vf": date(2015, 1, 1), "why": WHY},
    )


def downgrade() -> None:
    import sqlalchemy as sa

    op.get_bind().execute(sa.text("DELETE FROM posting_rules WHERE organization_id IS NULL AND change_reason = :w"), {"w": WHY})
    op.get_bind().execute(sa.text("DELETE FROM coa_templates WHERE code = 'general' AND valid_from = :vf"), {"vf": TEMPLATE_DATE})
