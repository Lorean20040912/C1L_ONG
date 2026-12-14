"""Baza demo a ONG-ului (app/demo_ong.py) se creează cap-coadă prin API: angajări, facturi, plăți, salarii,
închiderea lunilor fără erori, balanța echilibrată și 616 = 716 pe proiect."""

from decimal import Decimal

from app.demo_ong import ORG_IDNO, Demo
from tests.conftest import make_user


def test_baza_demo_ong_cap_coada(client, db):
    make_user(db, "demo-ong@exemplu.md", "Parola-demo-123")
    demo = Demo(
        client, "demo-ong@exemplu.md", "Parola-demo-123", ORG_IDNO, verbose=False
    )
    demo.run()
    tb = demo.get("/reports/trial-balance?date_from=2026-10-01&date_to=2026-12-31")
    assert tb["totals"]["closing_debit"] == tb["totals"]["closing_credit"]
    rows = {r["code"]: r for r in tb["rows"]}
    assert (
        Decimal(rows["242"]["closing_debit"] or 0) > 0
        and Decimal(rows["242"]["closing_credit"] or 0) == 0
    )
    assert Decimal(rows["124"]["closing_credit"]) == Decimal(
        "616.67"
    )  # amortizarea laptopului, noiembrie
    ctl = demo.get("/stocks/control-616-716?date_from=2026-10-01&date_to=2026-11-30")
    assert ctl["ok"] and Decimal(ctl["expense"]) > 0
    sheet = demo.get("/payroll/2026/11")
    munteanu = next(
        e for e in sheet["entries"] if e["person_name"] == "Munteanu Victor"
    )
    assert (
        munteanu["calc_details"]["working_days"]["worked"] == 16
    )  # 5 zile de concediu scoase din pontaj
    assert not [(p, c) for p, c, _ in demo.reports()]
