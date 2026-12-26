"""UNIF25 (declarația unificată ÎI/GȚ): Tabelul 1 din registrul-jurnal, formulele din Modul de completare
(Ordinul SFS nr.300/2025) și refuzul pentru alte forme juridice."""

from decimal import Decimal

from tests.test_demo_entitati import _run


def _rows(d: dict) -> dict[str, Decimal]:
    return {r["code"]: Decimal(r["value"]) for r in d["table1"]}


def test_unif25_ii_formule(client, db):
    demo = _run(client, db, "ii")
    fee = next(e for e in demo.get("/simple-ledger?date_from=2026-10-01&date_to=2026-10-31")["entries"]
               if e["kind"] == "expense" and e["amount"] == "30.00")  # fmt: skip
    demo.put(f"/simple-ledger/auto/{fee['id']}", {"category": "Cheltuieli personale", "is_deductible": False})
    d = demo.get("/reports/unif25/2026?r050=500&r180=100")
    t = _rows(d)
    assert d["header"]["category"] == "A" and Decimal(d["rate"]) == 12
    assert t["0101"] == Decimal("5600.00") and t["0102"] == Decimal("3030.00") and t["010"] == Decimal("2570.00")
    assert t["030"] == Decimal("-30.00") and t["040"] == Decimal("2600.00")  # nedeductibilele micșorează cheltuielile
    assert t["050"] == Decimal("130.00")  # donațiile, plafonate la 5%
    assert t["060"] == Decimal("5.20")  # 0,2%
    assert t["070"] == Decimal("2464.80") and t["090"] == t["070"] and t["100"] == 0
    assert t["120"] == Decimal("295.78") and t["150"] == t["120"]
    assert t["190"] == Decimal("195.78") and t["200"] == 0
    assert d["annex1"]["code"] == "1201" and len(d["table7"]) == 18
    assert any("5%" in w for w in d["warnings"])


def test_unif25_gt_cota_7(client, db):
    demo = _run(client, db, "gt")
    d = demo.get("/reports/unif25/2026?r080=999999&r180=6000")
    t = _rows(d)
    assert d["header"]["category"] == "B" and d["annex1"]["code"] == "1202"
    assert t["080"] == t["070"] and t["090"] == 0  # pierderile reportate, cel mult rd.070
    assert t["120"] == 0 and t["200"] == Decimal("6000.00")


def test_unif25_doar_ii_gt(client, db):
    demo = _run(client, db, "srl")
    r = demo.c.get(f"{demo.o}/reports/unif25/2026", headers=demo.h)
    assert r.status_code == 422
