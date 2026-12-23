"""Raportul „Costul de producție”: produsele din rapoartele de producție, costul pe unitate față de prețul planificat,
structura costurilor de pe 811. Pe baza demo SRL (date inventate)."""

from decimal import Decimal

from tests.test_demo_entitati import _run


def test_cost_productie_pe_luna(client, db):
    demo = _run(client, db, "srl")
    r = demo.get("/depozit/production-cost?date_from=2026-10-01&date_to=2026-10-31")
    prod = {p["name"]: p for p in r["products"]}
    assert prod, r
    total = sum(Decimal(p["cost"]) for p in r["products"])
    assert total == Decimal(r["produced"]) == Decimal("21480.00")  # materiale 9 700 + salariu 9 500 + CNAS 2 280
    groups = {s["key"]: Decimal(s["amount"]) for s in r["structure"]}
    assert groups["materials"] == Decimal("9700.00") and groups["salary"] == Decimal("11780.00")
    assert Decimal(r["costs_811"]) == Decimal("21480.00") and Decimal(r["left_811"]) == 0
    for p in r["products"]:
        assert Decimal(p["unit_cost"]) * Decimal(p["quantity"]) - Decimal(p["cost"]) < Decimal("0.05") * Decimal(p["quantity"])
    empty = demo.get("/depozit/production-cost?date_from=2026-01-01&date_to=2026-01-31")
    assert empty["products"] == [] and "nu sunt rapoarte" in empty["notes"][0]
    bad = client.get(f"{demo.o}/depozit/production-cost?date_from=2026-10-31&date_to=2026-10-01", headers=demo.h)
    assert bad.status_code == 422
