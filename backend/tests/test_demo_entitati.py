"""Bazele demo SRL, SRL plătitor de TVA, ÎI și GȚ (app/demo_entitati.py) prin API, pe octombrie 2026:
vânzări pe 611, TVA deductibilă din facturile primite, registrul-jurnal al partidei simple din încasări și plăți,
închiderea lunii fără pașii ONG și rapoartele fără erori de server."""

from decimal import Decimal

from app.demo_entitati import SPECS, EntityDemo
from tests.conftest import make_user


def _run(client, db, key: str) -> EntityDemo:
    make_user(db, f"demo-{key}@exemplu.md", "Parola-demo-123")
    demo = EntityDemo(client, f"demo-{key}@exemplu.md", "Parola-demo-123", SPECS[key], verbose=False)
    demo.run(months=(10,))
    return demo


def _tb(demo: EntityDemo) -> dict:
    tb = demo.get("/reports/trial-balance?date_from=2026-10-01&date_to=2026-10-31")
    assert tb["totals"]["closing_debit"] == tb["totals"]["closing_credit"]
    return {r["code"]: r for r in tb["rows"]}


def _closed(demo: EntityDemo) -> None:
    steps = {s["step"]: s for s in demo.get("/month-close/2026/10")["steps"]}
    assert steps["account_closing"]["status"] == "done" and steps["checks"]["status"] == "done"
    assert steps["nko_closing_537"]["not_applicable"] and steps["grant_allocation"]["not_applicable"]


def test_srl_fara_tva(client, db):
    demo = _run(client, db, "srl")
    rows = _tb(demo)
    assert Decimal(rows["611"]["turnover_credit"]) == Decimal("33000.00")  # venituri din vânzări, fără TVA
    assert "534.4" not in rows
    assert Decimal(rows["611"]["closing_credit"] or 0) == 0  # închis pe 351
    assert Decimal(rows["351"]["closing_credit"]) == Decimal("2475.00")  # 33 000 − 9 700 − 9 000 − 9 500 − 2 280 − 45
    _closed(demo)
    assert not [(p, c) for p, c, _ in demo.reports()]


def test_srl_platitor_tva(client, db):
    demo = _run(client, db, "srl_tva")
    rows = _tb(demo)
    assert Decimal(rows["611"]["turnover_credit"]) == Decimal("62400.00")
    assert Decimal(rows["217"]["closing_debit"]) == Decimal("16000.00")  # 50 000 fără TVA − costul vândut 34 000
    vat = demo.get("/vat/settlement/2026/10")
    assert Decimal(vat["collected"]) == Decimal("12480.00") and Decimal(vat["deductible"]) == Decimal("12400.00")
    tva12 = {r["code"]: r for r in demo.get("/reports/tva12/preview?year=2026&month=10")["rows"]}
    assert Decimal(tva12["row2t"]["vat"]) == Decimal("12480.00")
    r = client.get(f"{demo.o}/reports/tva12.xml?year=2026&month=10", headers=demo.h)
    assert r.status_code == 200
    _closed(demo)


def test_ii_partida_simpla(client, db):
    demo = _run(client, db, "ii")
    journal = demo.get("/simple-ledger?date_from=2026-10-01&date_to=2026-10-31")
    assert Decimal(journal["income"]) == Decimal("5600.00")  # încasările pe cont și în numerar
    assert Decimal(journal["expense"]) == Decimal("3030.00")  # piesele plătite + comisionul
    assert all(e["auto"] for e in journal["entries"])
    _closed(demo)


def test_gt_partida_simpla(client, db):
    demo = _run(client, db, "gt")
    journal = demo.get("/simple-ledger?date_from=2026-10-01&date_to=2026-10-31")
    assert Decimal(journal["income"]) == Decimal("81000.00")
    assert Decimal(journal["result"]) == Decimal("71375.00")  # 81 000 − 9 600 − 25
    _closed(demo)


def test_ii_inchiderea_fara_pasii_ong_si_rand_manual(client, db):
    """Utilizatorul nu execută pașii ONG („nu se aplică”): închiderea conturilor merge; un rând manual legat de
    documentul de încasare îl înlocuiește pe cel automat (nu se dublează)."""
    make_user(db, "demo-ii2@exemplu.md", "Parola-demo-123")
    demo = EntityDemo(client, "demo-ii2@exemplu.md", "Parola-demo-123", SPECS["ii"], verbose=False)
    demo.organization()
    demo.partners()
    demo.m_ii(10)
    for path in ("depreciation/run", "steps/payroll/run", "steps/fx_difference/run", "steps/account_closing/run", "steps/checks/run"):
        demo.post(f"/month-close/2026/10/{path}")
    steps = {s["step"]: s for s in demo.get("/month-close/2026/10")["steps"]}
    assert steps["account_closing"]["status"] == "done" and steps["special_purpose_income"]["not_applicable"]
    journal = demo.get("/simple-ledger?date_from=2026-10-01&date_to=2026-10-31")
    cash = next(e for e in journal["entries"] if e["kind"] == "income" and e["amount"] == "600.00")
    demo.post("/simple-ledger/entries", {"document_id": cash["document_id"], "entry_date": "2026-10-26", "kind": "income",
                                         "category": "Servicii de diagnosticare", "amount": "600"})  # fmt: skip
    again = demo.get("/simple-ledger?date_from=2026-10-01&date_to=2026-10-31")
    assert Decimal(again["income"]) == Decimal("5600.00")
