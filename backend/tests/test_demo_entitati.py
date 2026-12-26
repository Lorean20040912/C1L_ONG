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
    # raportul de producție: materialele 9 700 + salariul tâmplarului 9 500 + CNAS 2 280 (pe 811) = 21 480
    assert Decimal(rows["216"]["turnover_debit"]) == Decimal("21480.00")
    assert Decimal(rows["711"]["turnover_debit"]) == Decimal("21480.00") and not Decimal(rows["216"]["closing_debit"] or 0)
    _closed(demo)
    assert not [(p, c) for p, c, _ in demo.reports()]


def test_srl_platitor_tva(client, db):
    demo = _run(client, db, "srl_tva")
    rows = _tb(demo)
    assert Decimal(rows["611"]["turnover_credit"]) == Decimal("62400.00")
    assert Decimal(rows["217"]["closing_debit"]) == Decimal("16000.00")  # 50 000 fără TVA − costul vândut 34 000
    assert Decimal(rows["711"]["turnover_debit"]) == Decimal("34000.00")  # automat la vânzare (cost mediu 100 lei / bax)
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


def test_cost_automat_stornare_si_stoc_insuficient(client, db):
    """Nota de stornare readuce marfa în stoc la costul vânzării; vânzarea peste stoc e refuzată."""
    demo = _run(client, db, "srl_tva")
    sale = demo.get("/sales/invoices")
    first = next(s for s in sale if s["kind"] == "invoice" and s["doc_date"] == "2026-10-15")
    note = demo.post(f"/sales/invoices/{first['document_id']}/credit-note", {"doc_date": "2026-10-31"})
    demo.post(f"/sales/invoices/{note['document_id']}/post")
    rows = _tb(demo)
    assert Decimal(rows["217"]["closing_debit"]) == Decimal("44000.00")  # 16 000 + 180 + 100 baxuri × 100 lei
    too_much = demo.post("/sales/invoices", {"series": "AC", "doc_date": "2026-10-31", "counterparty_id": demo.ids["cp"]["shop"],
                                             "lines": [{"description": "Porumb", "unit": "bax", "quantity": "1000", "unit_price": "150",
                                                        "vat_rate": "20", "vat_regime": "taxable", "revenue_type": "economic",
                                                        "stock_item_id": demo.ids["items"]["POR340"]}]})  # fmt: skip
    r = client.post(f"{demo.o}/sales/invoices/{too_much['document_id']}/post", headers=demo.h)
    assert r.status_code == 422 and "Stoc insuficient" in r.text


def test_furnizor_platitor_tva_fara_cod(client, db):
    """Furnizorul marcat plătitor de TVA (fără cod TVA în listă) poate emite factură cu TVA; nemarcat — nu."""
    demo = _run(client, db, "srl_tva")
    marked = demo.post("/counterparties", {"name": "„Furnizor Nou Înregistrat” SRL", "vat_payer": True})
    plain = demo.post("/counterparties", {"name": "„Furnizor Mic” SRL"})
    body = {"doc_number": "N1", "doc_date": "2026-10-20", "lines": [{"description": "Ambalaje", "amount": "1200",
                                                                    "line_kind": "service", "vat_rate": "20", "quantity": 1}]}  # fmt: skip
    assert client.post(f"{demo.o}/invoices", json={**body, "counterparty_id": marked["id"]}, headers=demo.h).status_code == 201
    r = client.post(f"{demo.o}/invoices", json={**body, "doc_number": "N2", "counterparty_id": plain["id"]}, headers=demo.h)
    assert r.status_code == 422 and "plătitor de TVA" in r.text


def test_ii_rand_automat_nedeductibil(client, db):
    demo = _run(client, db, "ii")
    journal = demo.get("/simple-ledger?date_from=2026-10-01&date_to=2026-10-31")
    fee = next(e for e in journal["entries"] if e["kind"] == "expense" and e["amount"] == "30.00")
    row = demo.put(f"/simple-ledger/auto/{fee['id']}", {"category": "Cheltuieli personale", "is_deductible": False})
    assert row["category"] == "Cheltuieli personale" and row["is_deductible"] is False
    again = demo.get("/simple-ledger?date_from=2026-10-01&date_to=2026-10-31")
    assert Decimal(again["deductible_expense"]) == Decimal("3000.00") and Decimal(again["result"]) == Decimal("2600.00")


def test_gt_membri_recolta_repartizare(client, db):
    demo = _run(client, db, "gt")
    members = demo.get("/gt/members")
    assert Decimal(members["active_share"]) == 100 and members["warning"] is None
    crops = {c["crop"]: c for c in demo.get("/gt/harvests?year=2026")["by_crop"]}
    assert Decimal(crops["Mere Golden Delicious"]["yield_per_ha"]) == Decimal("3360.00")
    dist = demo.get("/gt/distribution?year=2026")
    assert Decimal(dist["taxable_income"]) == Decimal("71375.00") and Decimal(dist["tax_rate"]) == 7
    assert Decimal(dist["income_tax"]) == Decimal("4996.25") and Decimal(dist["net_income"]) == Decimal("66378.75")
    amounts = [Decimal(s["amount"]) for s in dist["shares"]]
    assert amounts == [Decimal("33189.38"), Decimal("13275.75"), Decimal("19913.62")]
    assert dist["shares"][0]["full_name"] == "Moraru Petru"


def test_productie_cost_automat_cu_cheltuieli_811(client, db):
    """Al doilea raport: chiria atelierului pe 811 intră în cost; două produse după cantitate × prețul planificat."""
    demo = _run(client, db, "srl")
    items = demo.ids["items"]
    shelf = demo.post("/stocks/items", {"code": "RAFT", "name": "Raft din stejar", "unit": "buc", "account_id": demo.acc("216")})
    demo.purchase("9901", "2026-10-25", "pal", [("PAL melaminat 18 mm", "1400", "material", None, 2, "PAL18")])
    demo.manual("2026-10-25", "CH-1", "Energia atelierului", [("811", "521", "600", "Energie electrică pentru producție")])
    rp = demo.post("/depozit/docs", {"kind": "prod_report", "doc_date": "2026-10-26", "lines": [
        {"stock_item_id": items["MASA120"], "quantity": "1", "price": "1000", "extra": {"role": "output"}},
        {"stock_item_id": shelf["id"], "quantity": "2", "price": "500", "extra": {"role": "output"}},
        {"stock_item_id": items["PAL18"], "quantity": "2", "extra": {"role": "material"}}]})  # fmt: skip
    preview = client.post(f"{demo.o}/depozit/docs/{rp['id']}/preview", headers=demo.h).json()
    out = sorted(Decimal(str(p["amount"])) for p in preview if p["debit_account"].split(".")[0] == "216")
    assert out == [Decimal("1000.00"), Decimal("1000.00")]  # 1 400 + 600 = 2 000, câte jumătate
    demo.post(f"/depozit/docs/{rp['id']}/post")
    doc = demo.get(f"/depozit/docs/{rp['id']}")
    assert Decimal(doc["lines"][2]["amount"]) == Decimal("1400.00") and doc["lines"][0]["extra"]["auto_cost"]
    too_much = demo.post("/depozit/docs", {"kind": "prod_report", "doc_date": "2026-10-27", "lines": [
        {"stock_item_id": shelf["id"], "quantity": "1", "extra": {"role": "output"}},
        {"stock_item_id": items["CANT2"], "quantity": "50", "extra": {"role": "material"}}]})  # fmt: skip
    r = client.post(f"{demo.o}/depozit/docs/{too_much['id']}/post", headers=demo.h)
    assert r.status_code == 422 and "Stoc insuficient" in r.text


def test_banca_nu_intra_pe_minus_si_soldul_initial_nu_e_venit(client, db):
    """Soldul inițial al băncii (30.09) acoperă plățile; la partida simplă el nu apare ca venit în registru."""
    from sqlalchemy import select
    from sqlalchemy.orm import aliased

    from app.catalogs.models import Account
    from app.posting.models import EntryLine

    for key in ("srl_tva", "ii"):
        demo = _run(client, db, key)
        org = demo.ids["org"]
        dt, kt = aliased(Account), aliased(Account)
        rows = db.execute(
            select(EntryLine.amount, dt.code, kt.code).join(dt, dt.id == EntryLine.debit_account_id)
            .join(kt, kt.id == EntryLine.credit_account_id)
            .where(EntryLine.organization_id == org).order_by(EntryLine.entry_date, EntryLine.id)
        ).all()  # fmt: skip
        bal, low = Decimal(0), Decimal(0)
        for amount, d, k in rows:
            bal += amount if d == "242" else -amount if k == "242" else 0
            low = min(low, bal)
        assert low >= 0, (key, low)
    journal = demo.get("/simple-ledger")  # fără filtru de dată: include și 30.09
    assert Decimal(journal["income"]) == Decimal("5600.00")  # fără soldul inițial de 20 000
