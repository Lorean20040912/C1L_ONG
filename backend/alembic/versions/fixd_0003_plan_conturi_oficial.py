"""Planul de conturi aliniat cu planul oficial (Ordinul MF nr. 119/2013) pentru conturile ONG.

Fără a distruge conturile cu mișcări (înregistrările trimit la `account_id`, codul e doar etichetă):
- contul rezultatului perioadei: 336 „Excedent net (deficit net) al perioadei de gestiune”; contul 331
  „Rezultatul exercițiului” creat de `fix_0001` se re-etichetează 336 (aceeași înregistrare de cont, aceleași mișcări)
  acolo unde 336 nu există încă; regulile de închidere și setarea `closing_account` urmează;
- fondurile (3411–3414 în notația oficială; aici 341.1–341.4): Aporturi inițiale, Fond de active imobilizate,
  Fond de autofinanțare, Alte fonduri;
- 617 / 717 „Alte venituri” / „Alte cheltuieli” (a se vedea nota din DEZVOLTARE.md), 731 „Cheltuieli privind impozitul pe venit”;
- 221 / 225 / 226 se adaugă șablonului ONG; denumirile se schimbă doar acolo unde contul are încă denumirea veche
  din șablon (o denumire aleasă de utilizator nu se atinge).
Șabloanele `ngo` și `general` primesc o versiune nouă.

Revision ID: fixd_0003
Revises: fixd_0002
Create Date: 2026-11-30
"""

import json
import uuid
from datetime import date

import sqlalchemy as sa
from alembic import op

revision = "fixd_0003"
down_revision = "fixd_0002"
branch_labels = None
depends_on = None

TEMPLATE_DATE = date(2026, 11, 30)
RESULT_OLD = "Rezultatul exercițiului (venituri și cheltuieli închise)"
RESULT_NEW = "Excedent net (deficit net) al perioadei de gestiune"

# cod → (denumirile vechi acceptate, denumirea oficială)
RENAMES = {
    "341.1": (("Contribuții inițiale ale fondatorilor",), "Aporturi inițiale"),
    "341.2": (("Fonduri de active imobilizate",), "Fond de active imobilizate"),
    "341.3": (("Fonduri de autofinanțare",), "Fond de autofinanțare"),
    "617": (("Venituri ale organizației",), "Alte venituri"),
    "717": (("Cheltuieli ale organizației",), "Alte cheltuieli"),
}
# conturi adăugate șabloanelor (cod, denumire, tip) dacă lipsesc
ADD = {
    "ngo": [
        ("221", "Creanțe comerciale pe termen scurt", "active"),
        ("225", "Creanțe ale bugetului", "active"),
        ("226", "Creanțe ale personalului", "active"),
        ("731", "Cheltuieli privind impozitul pe venit", "active"),
    ],
    "general": [
        ("221", "Creanțe comerciale pe termen scurt", "active"),
        ("731", "Cheltuieli privind impozitul pe venit", "active"),
    ],
}


def _new_accounts(code: str, accounts: list[dict]) -> list[dict]:
    out = []
    for a in accounts:
        a = dict(a)
        if a["code"] in RENAMES and a["name"] in RENAMES[a["code"]][0]:
            a["name"] = RENAMES[a["code"]][1]
        if code == "ngo" and a["code"] == "331" and a["name"] == RESULT_OLD:
            a = {"code": "336", "name": RESULT_NEW, "kind": "active_passive"}
        out.append(a)
    have = {a["code"] for a in out}
    out += [{"code": c, "name": n, "kind": k} for c, n, k in ADD.get(code, []) if c not in have]
    return out


def upgrade() -> None:
    conn = op.get_bind()
    for code in ("ngo", "general"):
        row = conn.execute(
            sa.text("SELECT version, accounts FROM coa_templates WHERE code = :c ORDER BY version DESC LIMIT 1"), {"c": code}
        ).first()
        if row is None:
            continue
        conn.execute(
            sa.text(
                "INSERT INTO coa_templates (id, code, version, valid_from, accounts) VALUES (:id, :c, :v, :vf, CAST(:a AS jsonb))"
            ),
            {"id": uuid.uuid4(), "c": code, "v": row.version + 1, "vf": TEMPLATE_DATE, "a": json.dumps(_new_accounts(code, row.accounts))},
        )

    # conturile organizațiilor: doar denumirea veche din șablon → denumirea oficială
    for acc_code, (old_names, new_name) in RENAMES.items():
        for old in old_names:
            conn.execute(
                sa.text("UPDATE accounts SET name = :new WHERE code = :code AND name = :old"),
                {"code": acc_code, "old": old, "new": new_name},
            )
    # 331 creat de fix_0001 → 336 (același cont, aceleași mișcări), unde 336 nu există deja
    conn.execute(
        sa.text(
            "UPDATE accounts a SET code = '336', name = :new WHERE a.code = '331' AND a.name = :old "
            "AND NOT EXISTS (SELECT 1 FROM accounts b WHERE b.organization_id = a.organization_id AND b.code = '336')"
        ),
        {"old": RESULT_OLD, "new": RESULT_NEW},
    )
    # contul de rezultat ales în politica contabilă și regulile standard de închidere
    conn.execute(
        sa.text(
            "UPDATE accounting_policies p SET settings = jsonb_set(p.settings, '{closing_account}', '\"336\"') "
            "WHERE p.settings ->> 'closing_account' = '331' AND EXISTS "
            "(SELECT 1 FROM accounts a WHERE a.organization_id = p.organization_id AND a.code = '336')"
        )
    )
    conn.execute(sa.text("UPDATE posting_rules SET credit_account = '336' WHERE operation = 'close_income' AND credit_account = '331' AND organization_id IS NULL"))
    conn.execute(sa.text("UPDATE posting_rules SET debit_account = '336' WHERE operation = 'close_expense' AND debit_account = '331' AND organization_id IS NULL"))


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(sa.text("DELETE FROM coa_templates WHERE code IN ('ngo', 'general') AND valid_from = :vf AND version > 2"), {"vf": TEMPLATE_DATE})
    conn.execute(sa.text("UPDATE posting_rules SET credit_account = '331' WHERE operation = 'close_income' AND credit_account = '336' AND organization_id IS NULL"))
    conn.execute(sa.text("UPDATE posting_rules SET debit_account = '331' WHERE operation = 'close_expense' AND debit_account = '336' AND organization_id IS NULL"))
    conn.execute(sa.text("UPDATE accounts SET code = '331', name = :old WHERE code = '336' AND name = :new"), {"old": RESULT_OLD, "new": RESULT_NEW})
    for acc_code, (old_names, new_name) in RENAMES.items():
        conn.execute(sa.text("UPDATE accounts SET name = :old WHERE code = :code AND name = :new"), {"code": acc_code, "old": old_names[0], "new": new_name})
