"""Planul de conturi complet (Ordinul MF nr. 119/2013 cu modificările ulterioare): toate conturile sintetice din
clasele 1–9 și subconturile de gradul II (4 cifre), legate de contul-părinte. Se adaugă în șabloanele `general` și
`ngo` (versiune nouă) și la organizațiile existente cu partidă dublă — doar conturile lipsă; conturile existente
(și subconturile proprii, de ex. 234.4) rămân neschimbate. Contul-părinte rămâne utilizabil în înregistrări.

Revision ID: ent_0006
Revises: ent_0005
Create Date: 2026-12-20
"""

from datetime import date

from alembic import op

revision = "ent_0006"
down_revision = "ent_0005"
branch_labels = None
depends_on = None

TEMPLATE_DATE = date(2026, 12, 20)


def upgrade() -> None:
    import json
    import uuid

    import sqlalchemy as sa

    from app.catalogs.coa_119 import NOMENCLATOR, kind_of, parent_code

    conn = op.get_bind()
    full = [{"code": c, "name": n, "kind": kind_of(c), **({"parent": parent_code(c)} if parent_code(c) else {})}
            for c, n in NOMENCLATOR]  # fmt: skip
    for tpl in ("general", "ngo"):
        row = conn.execute(sa.text("SELECT version, accounts FROM coa_templates WHERE code = :c ORDER BY version DESC LIMIT 1"),
                           {"c": tpl}).first()  # fmt: skip
        if row is None:
            continue
        accounts = list(row[1])
        have = {a["code"] for a in accounts}
        accounts += [a for a in full if a["code"] not in have]
        accounts.sort(key=lambda a: a["code"])
        conn.execute(
            sa.text("INSERT INTO coa_templates (id, code, version, valid_from, accounts) VALUES (:id, :c, :v, :vf, CAST(:a AS jsonb))"),
            {"id": uuid.uuid4(), "c": tpl, "v": row[0] + 1, "vf": TEMPLATE_DATE, "a": json.dumps(accounts, ensure_ascii=False)},
        )
    orgs = [r[0] for r in conn.execute(sa.text("SELECT id FROM organizations WHERE accounting_method = 'double_entry'"))]
    for org in orgs:
        existing = dict(conn.execute(sa.text("SELECT code, id FROM accounts WHERE organization_id = :o"), {"o": org}).all())
        for a in full:  # sinteticele înaintea subconturilor (lista e în ordinea codurilor)
            if a["code"] in existing:
                continue
            new_id = uuid.uuid4()
            conn.execute(
                sa.text("INSERT INTO accounts (id, organization_id, code, name, account_kind, parent_id, is_group) "
                        "VALUES (:id, :o, :code, :name, CAST(:kind AS account_kind), :p, false)"),
                {"id": new_id, "o": org, "code": a["code"], "name": a["name"], "kind": a["kind"],
                 "p": existing.get(a.get("parent")) if a.get("parent") else None},
            )  # fmt: skip
            existing[a["code"]] = new_id


def downgrade() -> None:
    import sqlalchemy as sa

    op.get_bind().execute(sa.text("DELETE FROM coa_templates WHERE valid_from = :vf AND code IN ('general', 'ngo')"),
                          {"vf": TEMPLATE_DATE})  # fmt: skip
