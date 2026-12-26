"""Subconturile din planul complet se scriu ca în 1C, cu punct (112.1, nu 1121); tipul conturilor 332/333/335/343
(pasive) și 912–925 (bifuncționale) ca în 1C. Repară bazele în care ent_0006 a rulat cu codurile de 4 cifre:
contul de 4 cifre se redenumește în forma cu punct; dacă forma cu punct există deja, cel de 4 cifre se șterge
(când nu e folosit) sau rămâne neschimbat.

Revision ID: ent_0007
Revises: ent_0006
Create Date: 2026-12-20
"""

from datetime import date

from alembic import op

revision = "ent_0007"
down_revision = "ent_0006"
branch_labels = None
depends_on = None

TEMPLATE_DATE = date(2026, 12, 21)


def upgrade() -> None:
    import json
    import uuid

    import sqlalchemy as sa

    from app.catalogs.coa_119 import NOMENCLATOR, app_code, entries, kind_of

    conn = op.get_bind()
    four = {c: app_code(c) for c, _ in NOMENCLATOR if len(c) == 4}
    kinds = {app_code(c): kind_of(c) for c, _ in NOMENCLATOR}
    full = entries()
    # șabloanele: versiune nouă doar dacă cea curentă are coduri de 4 cifre sau tipuri diferite
    for tpl in ("general", "ngo"):
        row = conn.execute(sa.text("SELECT version, accounts FROM coa_templates WHERE code = :c ORDER BY version DESC LIMIT 1"),
                           {"c": tpl}).first()  # fmt: skip
        if row is None:
            continue
        accounts = [a for a in row[1] if a["code"] not in four and not (tpl == "ngo" and a["code"] == "331")]  # ONG: 336
        changed = len(accounts) != len(row[1])
        have = {a["code"] for a in accounts}
        for a in full:
            if a["code"] not in have and not (tpl == "ngo" and a["code"] == "331"):
                accounts.append(a)
                changed = True
        for a in accounts:
            if a["code"] in {"332", "333", "335", "343"} or a["code"][:3] in {str(c) for c in range(912, 926)}:
                if a.get("kind") != kinds.get(a["code"], a.get("kind")):
                    a["kind"] = kinds[a["code"]]
                    changed = True
        if not changed:
            continue
        accounts.sort(key=lambda a: a["code"])
        conn.execute(
            sa.text("INSERT INTO coa_templates (id, code, version, valid_from, accounts) VALUES (:id, :c, :v, :vf, CAST(:a AS jsonb))"),
            {"id": uuid.uuid4(), "c": tpl, "v": row[0] + 1, "vf": TEMPLATE_DATE, "a": json.dumps(accounts, ensure_ascii=False)},
        )
    for org, code, acc_id in conn.execute(
        sa.text("SELECT organization_id, code, id FROM accounts WHERE code = ANY(:codes)"), {"codes": list(four)}
    ).all():
        dotted = four[code]
        exists = conn.scalar(sa.text("SELECT id FROM accounts WHERE organization_id = :o AND code = :c"), {"o": org, "c": dotted})
        if exists is None:
            conn.execute(sa.text("UPDATE accounts SET code = :c WHERE id = :id"), {"c": dotted, "id": acc_id})
            continue
        sp = conn.begin_nested()
        try:
            conn.execute(sa.text("UPDATE accounts SET parent_id = :p WHERE parent_id = :id"), {"p": exists, "id": acc_id})
            conn.execute(sa.text("DELETE FROM accounts WHERE id = :id"), {"id": acc_id})
            sp.commit()
        except sa.exc.DBAPIError:
            sp.rollback()
    for code in ["332", "333", "335", "343", *(str(c) for c in range(912, 926))]:
        conn.execute(sa.text("UPDATE accounts SET account_kind = CAST(:k AS account_kind) WHERE code = :c"),
                     {"k": kinds[code], "c": code})  # fmt: skip


def downgrade() -> None:
    import sqlalchemy as sa

    op.get_bind().execute(sa.text("DELETE FROM coa_templates WHERE valid_from = :vf AND code IN ('general', 'ngo')"),
                          {"vf": TEMPLATE_DATE})  # fmt: skip
