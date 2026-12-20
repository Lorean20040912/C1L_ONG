"""Caz practic real, introdus prin API: calculația costului pe comenzi (Studia Universitatis Moldaviae, 2016,
nr. 2(92), p. 214–219, „metoda pe comenzi”). Cifrele sunt cele din articol; contribuțiile sunt cele din exemplu.

- Comanda 101 (secția prelucrări mecanice): 5 000 de piese fabricate (materiale 500 000, salarii 204 000,
  contribuții 46 920 + 9 180, costuri indirecte 145 000) → 905 100 lei, 181,02 lei / piesă (Dt 211 — Kt 811);
- Comanda 208: 500 buc. produsul A (4 piese + 3 semifabricate × 120 lei pe bucată, salarii 317 000 …) → 1 049 638,46;
- Comanda 209: 1 000 buc. produsul B (3 piese + 2 semifabricate) → 1 708 586,54.
Fiecare comandă e o subdiviziune (loc de cost) în secția ei: costurile indirecte ale secției (821) se repartizează
automat pe comenzi după salariile directe, iar raportul de producție ia doar costurile de pe 811 ale comenzii lui."""

from decimal import Decimal

from app.demo_entitati import SPECS, EntityDemo
from tests.conftest import make_user


def _tb(demo: EntityDemo) -> dict:
    tb = demo.get("/reports/trial-balance?date_from=2026-10-01&date_to=2026-10-31")
    assert tb["totals"]["closing_debit"] == tb["totals"]["closing_credit"]
    return {r["code"]: r for r in tb["rows"]}


def _report(demo: EntityDemo, day: str, dept: str, lines: list[dict]) -> dict:
    rp = demo.post("/depozit/docs", {"kind": "prod_report", "doc_date": day, "department_id": dept, "lines": lines})
    demo.post(f"/depozit/docs/{rp['id']}/post")
    return demo.get(f"/depozit/docs/{rp['id']}")


def test_calculatia_pe_comenzi_caz_usm(client, db):
    make_user(db, "comenzi@exemplu.md", "Parola-demo-123")
    demo = EntityDemo(client, "comenzi@exemplu.md", "Parola-demo-123", SPECS["srl"], verbose=False)
    demo.organization()
    demo.partners()
    dept = {"S1": demo.post("/departments", {"name": "Secția prelucrări mecanice"})["id"],
            "S2": demo.post("/departments", {"name": "Secția montaj"})["id"]}
    for k, parent in (("101", "S1"), ("208", "S2"), ("209", "S2")):  # comenzile, în secțiile lor
        dept[k] = demo.post("/departments", {"name": f"Comanda {k}", "parent_id": dept[parent]})["id"]
    item = {code: demo.post("/stocks/items", {"code": code, "name": name, "unit": "buc", "account_id": demo.acc(acc)})["id"]
            for code, name, acc in (("MAT", "Metal laminat", "211"), ("PIESA", "Piesă fabricată (comanda 101)", "211"),
                                    ("SEMI", "Semifabricat cumpărat", "211"), ("A", "Produsul A", "216"),
                                    ("B", "Produsul B", "216"))}  # fmt: skip
    demo.ids["items"] = item
    demo.purchase("M1", "2026-10-02", "pal", [("Metal laminat", "500000", "material", None, 10000, "MAT"),
                                              ("Semifabricate, 120 lei / buc.", "420000", "material", None, 3500, "SEMI")])  # fmt: skip
    # costurile indirecte ale secțiilor (821), fiecare pe secția ei
    demo.post("/manual-operations", {"doc_date": "2026-10-05", "number": "CI-1", "note": "Costuri indirecte de producție", "lines": [
        {"debit": "821", "credit": "521", "amount": "145000", "description": "Secția prelucrări", "department_id": dept["S1"]},
        {"debit": "821", "credit": "521", "amount": "292000", "description": "Secția montaj", "department_id": dept["S2"]}]})  # fmt: skip

    def costs(number: str, d: str, salary: str, cas: str, cam: str) -> None:
        demo.post("/manual-operations", {"doc_date": "2026-10-10", "number": number, "note": f"Costurile comenzii {d}", "lines": [
            {"debit": "811", "credit": "531", "amount": salary, "description": "Salarii calculate", "department_id": dept[d]},
            {"debit": "811", "credit": "533", "amount": cas, "description": "Contribuții de asigurări sociale", "department_id": dept[d]},
            {"debit": "811", "credit": "533", "amount": cam, "description": "Prime de asigurare medicală", "department_id": dept[d]}]})  # fmt: skip

    costs("C101", "101", "204000", "46920", "9180")
    costs("C208", "208", "317000", "72910", "14265")
    costs("C209", "209", "578000", "132940", "26010")

    # repartizarea automată a costurilor indirecte ale fiecărei secții pe comenzile ei, după salariile directe
    def allocate(section: str, orders: list[str]) -> dict:
        ri = demo.post("/depozit/docs", {"kind": "overhead", "doc_date": "2026-10-12", "department_id": dept[section],
                                         "params": {"base": "salary"},
                                         "lines": [{"extra": {"department_id": dept[o]}} for o in orders]})  # fmt: skip
        demo.post(f"/depozit/docs/{ri['id']}/post")
        return demo.get(f"/depozit/docs/{ri['id']}")

    assert [Decimal(ln["amount"]) for ln in allocate("S1", ["101"])["lines"]] == [Decimal("145000.00")]
    montaj = allocate("S2", ["208", "209"])  # coeficientul 292 000 / 895 000 = 0,3262 (tabelul 2 din articol)
    assert [Decimal(ln["amount"]) for ln in montaj["lines"]] == [Decimal("103423.46"), Decimal("188576.54")]
    assert montaj["lines"][0]["extra"]["coefficient"].startswith("0.32625")
    r = client.post(f"{demo.o}/depozit/docs/{montaj['id']}/unpost", headers=demo.h)  # anulat și reînregistrat: aceleași sume
    assert r.status_code == 200
    demo.post(f"/depozit/docs/{montaj['id']}/post")
    again = client.post(f"{demo.o}/depozit/docs", headers=demo.h, json={
        "kind": "overhead", "doc_date": "2026-10-12", "department_id": dept["S2"], "params": {"base": "salary"},
        "lines": [{"extra": {"department_id": dept["208"]}}]}).json()  # fmt: skip
    r = client.post(f"{demo.o}/depozit/docs/{again['id']}/post", headers=demo.h)
    assert r.status_code == 422 and "nu este sold" in r.text  # repartizat o dată, nu de două ori
    for d_from, err in (("2026-10-13", "după data actului"), ("2026-10-11", "Baza de repartizare e zero")):
        x = client.post(f"{demo.o}/depozit/docs", headers=demo.h, json={
            "kind": "overhead", "doc_date": "2026-10-12", "department_id": dept["S1"],
            "params": {"base": "salary", "date_from": d_from, "amount": "100"},
            "lines": [{"extra": {"department_id": dept["101"]}}]}).json()  # fmt: skip
        r = client.post(f"{demo.o}/depozit/docs/{x['id']}/post", headers=demo.h)
        assert r.status_code == 422 and err in r.text, r.text  # perioada bazei: salariile sunt din 10.10

    r101 = _report(demo, "2026-10-15", dept["101"], [
        {"stock_item_id": item["PIESA"], "quantity": "5000", "extra": {"role": "output"}},
        {"stock_item_id": item["MAT"], "quantity": "10000", "extra": {"role": "material"}}])  # fmt: skip
    assert Decimal(r101["lines"][0]["amount"]) == Decimal("905100.00")  # 181,02 lei / piesă
    r208 = _report(demo, "2026-10-20", dept["208"], [
        {"stock_item_id": item["A"], "quantity": "500", "extra": {"role": "output"}},
        {"stock_item_id": item["PIESA"], "quantity": "2000", "extra": {"role": "material"}},
        {"stock_item_id": item["SEMI"], "quantity": "1500", "extra": {"role": "material"}}])  # fmt: skip
    assert [Decimal(ln["amount"]) for ln in r208["lines"]] == [Decimal("1049638.46"), Decimal("362040.00"), Decimal("180000.00")]
    r209 = _report(demo, "2026-10-20", dept["209"], [
        {"stock_item_id": item["B"], "quantity": "1000", "extra": {"role": "output"}},
        {"stock_item_id": item["PIESA"], "quantity": "3000", "extra": {"role": "material"}},
        {"stock_item_id": item["SEMI"], "quantity": "2000", "extra": {"role": "material"}}])  # fmt: skip
    assert [Decimal(ln["amount"]) for ln in r209["lines"]] == [Decimal("1708586.54"), Decimal("543060.00"), Decimal("240000.00")]

    demo.sale("2026-10-28", "client", [("Produsul A", "buc", "100", "3000", "A")])
    rows = _tb(demo)
    assert Decimal(rows["811"]["closing_debit"] or 0) == 0 and Decimal(rows["811"]["closing_credit"] or 0) == 0
    assert Decimal(rows["821"]["closing_debit"] or 0) == 0
    assert Decimal(rows["711"]["turnover_debit"]) == Decimal("209927.69")  # 100 / 500 × 1 049 638,46
    assert Decimal(rows["216"]["closing_debit"]) == Decimal("2548297.31")  # 400 A + 1 000 B


def test_ghid_mf_productie_in_curs(client, db):
    """Ghidul metodologic al MF (anexa la Ordinul nr. 28 din 6.03.2015), op. 39–45, 60, 73, 110–111: costurile
    activității de bază pe 811, serviciile prestate decontate pe 711, producția în curs 6 017,40 rămâne pe 215,
    produsele 464 328,11 pe 216 — calculate automat de raportul de producție."""
    make_user(db, "ghid@exemplu.md", "Parola-demo-123")
    demo = EntityDemo(client, "ghid@exemplu.md", "Parola-demo-123", SPECS["srl"], verbose=False)
    demo.organization()
    demo.partners()
    demo.manual("2026-10-10", "G1", "Stocuri inițiale (pentru exemplu)", [("211", "311", "426540.41", "Materiale"),
                                                                        ("217", "311", "760.83", "Mărfuri")])  # fmt: skip
    demo.manual("2026-10-31", "G2", "Costurile activității de bază", [
        ("811", "211", "426540.41", "Op. 39: materiale consumate"),
        ("811", "217", "760.83", "Op. 40: mărfuri consumate"),
        ("811", "521", "13789.00", "Op. 41: energie electrică"),
        ("811", "531", "18198.09", "Op. 43: salariile muncitorilor"),
        ("811", "533", "4185.56", "Op. 44: contribuții de asigurări sociale"),
        ("811", "534", "727.92", "Op. 45: prime de asigurare medicală"),
        ("821", "521", "16143.70", "Costuri indirecte de producție"),
        ("711", "811", "10000.00", "Op. 73: costul serviciilor prestate")])  # fmt: skip
    # op. 60: costurile indirecte repartizate automat; baza dată pe rânduri (ore-mașină): 120 + 30 ore
    a1 = demo.post("/departments", {"name": "Linia 1"})["id"]
    a2 = demo.post("/departments", {"name": "Linia 2"})["id"]
    ri = demo.post("/depozit/docs", {"kind": "overhead", "doc_date": "2026-10-31", "params": {"base": "manual"}, "lines": [
        {"quantity": "120", "extra": {"department_id": a1}}, {"quantity": "30", "extra": {"department_id": a2}}]})  # fmt: skip
    demo.post(f"/depozit/docs/{ri['id']}/post")
    ri = demo.get(f"/depozit/docs/{ri['id']}")
    assert [Decimal(ln["amount"]) for ln in ri["lines"]] == [Decimal("12914.96"), Decimal("3228.74")]  # 16 143,70 × 4/5, 1/5
    prod = demo.post("/stocks/items", {"code": "PROD", "name": "Produse", "unit": "buc", "account_id": demo.acc("216")})
    r = _report(demo, "2026-10-31", None, [
        {"stock_item_id": prod["id"], "quantity": "1000", "extra": {"role": "output"}},
        {"amount": "6017.40", "account_id": demo.acc("215"), "extra": {"role": "wip"}}])  # fmt: skip
    assert Decimal(r["lines"][0]["amount"]) == Decimal("464328.11")  # op. 111
    rows = _tb(demo)
    assert Decimal(rows["215"]["closing_debit"]) == Decimal("6017.40")  # op. 110
    assert not Decimal(rows["811"]["closing_debit"] or 0) and not Decimal(rows["811"]["closing_credit"] or 0)
