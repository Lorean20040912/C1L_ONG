"""SRL, ÎI și GȚ lucrează cu aceleași documente ca ONG-ul (docs/13 §4).

- șablonul `general` (SRL / SA) primește conturile de venituri și cheltuieli ale planului oficial (Ordinul MF
  nr. 119/2013) folosite de documente: 612, 621–623, 714, 721–723, 216, 811 (versiunea 4);
- șablonul `ii_single_entry` (ÎI, GȚ) primește conturile tehnice ale documentelor (casa, banca, decontări,
  venituri, cheltuieli), fără capital social: utilizatorul vede registrul-jurnal de venituri și cheltuieli,
  care se formează din încasările și plățile documentelor; conturile rămân în spate (versiunea 2);
- organizațiile existente primesc conturile lipsă (fără a le atinge pe cele existente);
- regulile pentru entitățile comerciale (`entity = commercial`, `funding = commercial`): vânzarea pe 611
  (venituri din vânzări) / 612, factura primită fără proiect pe 713, TVA deductibilă din factura primită
  (Dt 534.4 — Kt 521), mărfurile pe 217; rezultatul lunii se închide pe 351 „Rezultatul financiar total”.

Revision ID: ent_0001
Revises: reg_0001
Create Date: 2026-12-15
"""

import json
import uuid
from datetime import date

import sqlalchemy as sa
from alembic import op

revision = "ent_0001"
down_revision = "reg_0001"
branch_labels = None
depends_on = None

TEMPLATE_DATE = date(2026, 12, 15)
REASON = "SRL / ÎI / GȚ: venituri din vânzări (611) și cheltuieli fără proiect (713) — planul oficial 119/2013"
A, P = "active", "passive"
GENERAL_ADD = [
    ("216", "Produse", A),
    ("351", "Rezultatul financiar total", "active_passive"),
    ("612", "Alte venituri din activitatea operațională", P),
    ("621", "Venituri din operațiuni cu active imobilizate", P),
    ("622", "Venituri din operațiuni de finanțare", P),
    ("623", "Alte venituri", P),
    ("714", "Alte cheltuieli din activitatea operațională", A),
    ("721", "Cheltuieli privind operațiunile cu active imobilizate", A),
    ("722", "Cheltuieli privind operațiunile de finanțare", A),
    ("723", "Alte cheltuieli", A),
    ("811", "Activități de bază", A),
]
NO_SINGLE_ENTRY = {"311", "333"}  # capitalul social nu există la ÎI / GȚ
NGO = ("ngo_association", "ngo_foundation", "ngo_other")
# (tip document, operațiune, condiții, Dt, Kt, regula după care se copiază analitica)
RULES = [
    ("sales_invoice", "revenue", {"revenue_type": "economic", "entity": "commercial"}, "221", "611", {"revenue_type": "economic"}),
    ("sales_invoice", "revenue", {"revenue_type": "organization", "entity": "commercial"}, "221", "612", {"revenue_type": "organization"}),
    ("sales_invoice", "revenue_storno", {"revenue_type": "economic", "entity": "commercial"}, "611", "221", {"revenue_type": "economic"}),
    ("sales_invoice", "revenue_storno", {"revenue_type": "organization", "entity": "commercial"}, "612", "221", {"revenue_type": "organization"}),
    ("invoice", "expense", {"funding": "commercial"}, "713", "521", None),
    ("invoice", "vat_deductible", None, "534.4", "521", None),
    ("invoice", "stock_receipt", {"line_kind": "goods", "funding": "commercial"}, "217", "521", None),
]  # fmt: skip


def _latest(conn, code: str) -> tuple[int, list[dict]]:
    row = conn.execute(
        sa.text("SELECT version, accounts FROM coa_templates WHERE code = :c ORDER BY version DESC LIMIT 1"), {"c": code}
    ).first()
    return (row[0], list(row[1])) if row else (0, [])


def _save(conn, code: str, version: int, accounts: list[dict]) -> None:
    conn.execute(
        sa.text("INSERT INTO coa_templates (id, code, version, valid_from, accounts) VALUES (:id, :c, :v, :vf, CAST(:a AS jsonb))"),
        {"id": uuid.uuid4(), "c": code, "v": version, "vf": TEMPLATE_DATE, "a": json.dumps(accounts, ensure_ascii=False)},
    )


def _add_missing(conn, where: str, accounts: list[dict]) -> None:
    for a in accounts:
        conn.execute(
            sa.text(
                "INSERT INTO accounts (id, organization_id, code, name, account_kind) "
                f"SELECT gen_random_uuid(), o.id, CAST(:code AS varchar), :name, CAST(:kind AS account_kind) FROM organizations o "
                f"WHERE {where} AND NOT EXISTS (SELECT 1 FROM accounts x WHERE x.organization_id = o.id "
                "AND x.code = CAST(:code AS varchar))"
            ),
            {"code": a["code"], "name": a["name"], "kind": a["kind"]},
        )


def upgrade() -> None:
    conn = op.get_bind()
    version, general = _latest(conn, "general")
    have = {a["code"] for a in general}
    general += [{"code": c, "name": n, "kind": k} for c, n, k in GENERAL_ADD if c not in have]
    _save(conn, "general", version + 1, general)
    single = [a for a in general if a["code"] not in NO_SINGLE_ENTRY]
    version, _ = _latest(conn, "ii_single_entry")
    _save(conn, "ii_single_entry", version + 1, single)

    ngo = ", ".join(f"'{t}'" for t in NGO)
    _add_missing(conn, f"o.accounting_method = 'double_entry' AND CAST(o.entity_type AS text) NOT IN ({ngo})",
                 [{"code": c, "name": n, "kind": k} for c, n, k in GENERAL_ADD])  # fmt: skip
    _add_missing(conn, "o.accounting_method = 'single_entry'", single)

    for doc_type, operation, cond, dt, kt, like in RULES:
        analytics = conn.execute(
            sa.text(
                "SELECT analytics FROM posting_rules WHERE organization_id IS NULL AND release_id IS NULL "
                "AND document_type = :dt AND operation = :op AND conditions = CAST(:c AS jsonb) LIMIT 1"
            ),
            {"dt": doc_type, "op": operation, "c": json.dumps(like)},
        ).scalar() if like else {}  # fmt: skip
        conn.execute(
            sa.text(
                "INSERT INTO posting_rules (id, organization_id, document_type, operation, conditions, debit_account, "
                "credit_account, analytics, source_ref, valid_from, version, change_reason) "
                "VALUES (:id, NULL, :dt, :op, CAST(:cond AS jsonb), :d, :k, CAST(:an AS jsonb), "
                "'Ordinul MF 119/2013; docs/13 §4', :vf, 1, :why)"
            ),
            {"id": uuid.uuid4(), "dt": doc_type, "op": operation, "cond": json.dumps(cond) if cond else None, "d": dt, "k": kt,
             "an": json.dumps(analytics or {}), "vf": date(2015, 1, 1), "why": REASON},
        )  # fmt: skip


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(sa.text("DELETE FROM posting_rules WHERE organization_id IS NULL AND change_reason = :r"), {"r": REASON})
    conn.execute(
        sa.text("DELETE FROM coa_templates WHERE code IN ('general', 'ii_single_entry') AND valid_from = :vf"),
        {"vf": TEMPLATE_DATE},
    )
