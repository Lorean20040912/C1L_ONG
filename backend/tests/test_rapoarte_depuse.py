"""Rapoartele deja depuse, citite din formularul finanțatorului completat; tabelul de avansuri și angajamente;
raportul următor pe foile goale ale formularului (alese după coloanele perioadei din sinteză); previzualizarea
calculată ca în Excel. Formularul e inventat, dar are formele celor reale: celule unite pe rândurile de impozite,
sume-formulă, sumă negativă, rânduri-șablon `zz.ll.aaaa`, bloc pentru mai multe linii, date scrise ca text."""

import base64
import io
from datetime import datetime
from decimal import Decimal

import openpyxl

from app.donor_reports.export import NA, _evaluator
from app.donor_reports.prior import guess_line, read_reports
from tests.test_payroll import ong  # noqa: F401
from tests.test_payroll_api import api, base  # noqa: F401

SUM = "Raport financiar"


def form_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    s = wb.active
    s.title = SUM
    s["A8"], s["D8"] = "Nr. și data prezentării raportului:", "Raport nr.1 din 12.05.2026"
    s["A9"], s["D9"] = "Beneficiar:", "AO Exemplu"
    s["H16"] = "Perioada raportată: 1.02.2026 - 30.04.2026\n(Tranșa #1)"
    s.merge_cells("H16:K16")
    s["L16"] = "Perioada raportată: 1.05.2026 - 31.08.2026\n(Tranșa #2)"
    s.merge_cells("L16:Q16")
    s["H17"], s["J17"] = "Acordat (transfer #1)", "Raport de cheltuieli #1 (din transfer #1)"
    s["L17"], s["N17"], s["P17"] = "Acordat (transfer #2)", "Raport de cheltuieli #2 (din transfer #1)", "Raport de cheltuieli #3 (din transfer #2)"
    for r, code, name in ((20, "1", "COSTURI DE PERSONAL"), (21, "1.1.1.", "Coordonator"), (22, "1.2.1.", "Contabil"),
                          (23, "7", "Cheltuieli administrative"), (24, "7.1.1.", "Chirie"), (25, "7.1.2. – 7.1.4.", "Cheltuieli oficiu")):  # fmt: skip
        s.cell(r, 1, code)
        s.cell(r, 2, name)
    for col in "JKNOPQ":
        s[f"{col}20"] = f"=SUM({col}21:{col}22)"
        s[f"{col}23"] = f"=SUM({col}24:{col}25)"
        s[f"{col}26"] = f"={col}20+{col}23"
    s["B26"] = "TOTAL:"
    s["H45"], s["I45"], s["L45"], s["M45"] = "Curs", 20, "Curs", 20
    d = wb.create_sheet("#1Raport (transfer 1)")
    d["A4"], d["D4"] = f"='{SUM}'!A8", "Raport nr.1 din 12.05.2026"
    d["A9"], d["D9"] = "Raportul de cheltuieli:", "#1"
    d["A10"], d["D10"] = "Perioada de raportare:", f"='{SUM}'!H16"
    d["A12"], d["D12"] = "Transferul:", "#1"
    d["A13"], d["D13"] = "Cursul tranșei primite de la Fundație", f"='{SUM}'!I45"
    d["A15"] = "Linia de buget"
    for c, t in zip("BCDEFGHI", ("Data\nefectuării plăţii", "Nr. Doc. de plată", "Denumirea, nr. şi data documentului",
                                 "Vînzătorul de mărfuri / servicii", "Descrierea mărfurilor", "MDL", "EUR", "=D13"), strict=True):  # fmt: skip
        d[f"{c}16"] = t
    d.append([])
    d["A18"], d["A19"] = f"='{SUM}'!A20", f"='{SUM}'!A21"
    rows = [("1.1.1.1.", datetime(2026, 4, 6), "P-1", "CIM nr. 1", "Testescu Ion", "Salariu martie", 1000),
            ("1.1.1.2.", datetime(2026, 4, 6), "P-2", "Borderou nr.1", "Trezoreria", "12% impozit pe venit", 120),
            ("1.1.1.3.", datetime(2026, 4, 6), "P-3", None, None, "Corectare impozit", -15.5),
            ("1.1.1.4.", "zz.ll.aaaa", "xx", "Contract individual de muncă", "N.P.", "Salariu Funcția luna ll.aaaa", None)]  # fmt: skip
    for i, row in enumerate(rows, start=20):
        for c, v in enumerate(row, start=1):
            d.cell(i, c, v)
        d.cell(i, 8, f"=G{i}/I{i}")
        d.cell(i, 9, "=$I$16")
    d.merge_cells("D21:D22")
    d.merge_cells("E21:E22")
    d["A24"], d["E24"], d["G24"], d["H24"], d["I24"] = "SUBTOTAL", "=A19", "=SUM(G20:G23)", "=SUM(H20:H23)", "=G24/H24"
    d["A25"], d["G25"], d["H25"] = "SUBTOTAL PENTRU", "=G24", "=H24"
    d["A26"], d["A27"] = f"='{SUM}'!A23", f"='{SUM}'!A25"
    for i, row in ((28, ("7.1.2.", "3/17/2026", "", "Extras de cont", "Banca", "Comision bancar martie", "=2+3")),
                   (29, ("7.1.2.", datetime(2026, 4, 18), "P-9", "Factura T-1", "Operator", "Abonament telefon aprilie", 50))):  # fmt: skip
        for c, v in enumerate(row, start=1):
            d.cell(i, c, v)
        d.cell(i, 8, f"=G{i}/I{i}")
        d.cell(i, 9, "=$I$16")
    d["A30"], d["E30"], d["G30"], d["H30"], d["I30"] = "SUBTOTAL", "=A27", "=SUM(G28:G29)", "=SUM(H28:H29)", "=IFERROR(G30/H30,$I$16)"
    d["A31"], d["G31"], d["H31"] = "SUBTOTAL PENTRU", "=G30", "=H30"
    d["E32"], d["G32"], d["H32"] = "TOTAL Raport", "=G25+G31", "=H25+H31"
    d["A35"] = "Tabel de avansuri acordate și angajamente"
    d["A36"] = "Codul liniei de buget"
    adv = [(37, ("7.1.2. – 7.1.4.", "3/17/2026", "P-9", "Factura T-1", "Operator", 0, 80, 50)),
           (38, ("Total PLĂȚI-CHELTUIELI nerecunoscute", None, None, "x")),
           (39, ("7.1.1.", datetime(2026, 4, 2), "P-12", "Avans chirie", "Proprietar", 0, 300, 100)),
           (40, ("Total AVANSURI ACORDATE", None, None, "x", "x")),
           (41, ("1.1.1.5.", "x", "x", "Salariu mai", "Testescu Ion", 0, 0, 200)),
           (42, ("Total ANGAJAMENTE (datorii)", None, None, "x", "x"))]  # fmt: skip
    for i, row in adv:
        for c, v in enumerate(row, start=1):
            d.cell(i, c, v)
        if not str(row[0]).startswith("Total"):
            d.cell(i, 9, f"=F{i}+G{i}-H{i}")
    for i, (a, b) in ((38, (37, 37)), (40, (39, 39)), (42, (41, 41))):
        for c in "FGHI":
            d[f"{c}{i}"] = f"=SUM({c}{a}:{c}{b})"
    d["A45"], d["C45"] = "Administrator", "Testescu Ion"
    t1 = "'#1Raport (transfer 1)'"
    s["J21"], s["K21"], s["J25"], s["K25"] = f"={t1}!G24", f"={t1}!H24", f"={t1}!G30", f"={t1}!H30"  # sinteza legată de foaie
    wb.create_sheet("#2Raport (transfer 1)")  # foi goale, ca în formularele reale
    wb.create_sheet("#3Raport (transfer 2)")
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


NAMES = {"1.1.1": "Coordonator", "1.2.1": "Contabil", "7.1.1": "Chirie", "7.1.2": "Comisioane bancare",
         "7.1.3": "Comunicații (telefon)", "7.1.4": "Consumabile"}  # fmt: skip


def test_citirea_raportului_depus():
    reps = read_reports(form_xlsx(), NAMES)
    assert [r["number"] for r in reps] == [1]
    r = reps[0]
    assert (r["period_start"], r["period_end"], r["report_date"]) == ("2026-02-01", "2026-04-30", "2026-05-12")
    rows = r["rows"]
    assert len(rows) == 5  # rândul-șablon zz.ll.aaaa nu e plată
    assert [x["amount_mdl"] for x in rows] == ["1000.00", "120.00", "-15.50", "5.00", "50.00"]
    assert rows[2]["docs_text"] == "Borderou nr.1" and rows[2]["payee"] == "Trezoreria"  # din celula unită
    assert {f["field"] for f in rows[2]["flags"]} == {"amount_mdl"}
    assert rows[3]["pay_date"] == "2026-03-17" and rows[3]["code"] == "7.1.2"  # dată-text, comision → comisioane
    assert rows[4]["code"] == "7.1.3" and rows[4]["flags"]  # telefon → comunicații, de verificat
    assert all(x["rate"] == "20" and x["tranche_no"] == 1 for x in rows)
    assert r["sheets"][0]["total_mdl"] == "1159.50" and not r["notes"]
    adv = r["advances"]
    assert [a["section"] for a in adv] == ["unrecognized", "advance", "commitment"]
    assert adv[0]["pay_date"] == "2026-03-17" and adv[0]["paid"] == "80.00" and adv[1]["recognized"] == "100.00"
    assert adv[2]["pay_doc"] is None and adv[2]["recognized"] == "200.00" and adv[2]["tranche_no"] == 1


def test_linia_ghicita_si_codul_din_descriere():
    names = {"2.3.1": "Pliante", "2.3.2": "Afiș", "2.3.4": "Kit de joacă"}
    assert guess_line(["2.3.1", "2.3.2", "2.3.4"], "Kit de joacă (2.3.4): cuburi", names) == ("2.3.4", True)
    assert guess_line(["2.3.1", "2.3.2", "2.3.4"], "Afiș color A2", names) == ("2.3.2", False)
    assert guess_line(["1.1.1"], "orice", names) == ("1.1.1", True)


def test_calculul_formulelor_ca_in_excel():
    wb = openpyxl.load_workbook(io.BytesIO(form_xlsx()))
    calc = _evaluator(wb)
    d = wb["#1Raport (transfer 1)"]
    assert calc(d, d["G24"].value) == 1104.5 and calc(d, d["H20"].value) == 50
    assert calc(d, d["G32"].value) == 1159.5 and calc(d, d["I30"].value) == 20
    assert calc(d, "=IFERROR(1/0,7)") == 7 and calc(d, '=IF(ABS(G24-1104.5)<0.005,"OK","EROARE")') == "OK"
    assert calc(d, "=Z99+1") == 1 and calc(d, "=NOSUCH(1)") is NA and calc(d, "='Lipsă'!A1") is NA


def _budget(client, h, url):
    lines = [("1", "Costuri de personal", "category", "0"), ("1.1.1", "Coordonator", "line", "3000"), ("1.2.1", "Contabil", "line", "1000"),
             ("7", "Administrative", "category", "0"), ("7.1.1", "Chirie", "line", "500"), ("7.1.2", "Comisioane bancare", "line", "50"),
             ("7.1.3", "Comunicații (telefon)", "line", "100"), ("7.1.4", "Consumabile", "line", "200")]  # fmt: skip
    r = client.post(f"{url}/budget/apply", json={"new_grant": {"code": "DEP-1", "title": "Proiect depus", "currency": "EUR", "start": "2026-02-01",
                                                               "end": "2026-12-31"},
                                                 "lines": [{"code": c, "name": n, "kind": k, "donor": d} for c, n, k, d in lines]}, headers=h)  # fmt: skip
    assert r.status_code == 200, r.text
    gid = r.json()["grant_id"]
    for amount in ("100", "1000"):
        client.post(f"{url}/grants/{gid}/tranches", json={"amount": amount, "exchange_rate": "20", "received": True}, headers=h)
    return gid


def test_preluare_raport_depus_si_raportul_urmator_pe_foile_goale(api, db):  # noqa: F811
    client, h, org, *_ = api
    url = f"{base(org)}/donor"
    gid = _budget(client, h, url)
    raw = base64.b64encode(form_xlsx()).decode()
    file = {"file_name": "formular.xlsx", "content_base64": raw}
    p = client.post(f"{url}/grants/{gid}/reports/import/parse", json=file, headers=h)
    assert p.status_code == 200, p.text
    rep = p.json()["reports"][0]
    assert all(x["budget_line_id"] for x in rep["rows"])
    body = {"file": file, "reports": [{**{k: rep[k] for k in ("number", "period_start", "period_end", "report_date", "advances")},
                                       "rows": [{k: x[k] for k in ("budget_line_id", "pay_date", "pay_doc", "docs_text", "payee", "description",
                                                                   "amount_mdl", "rate", "tranche_no")} for x in rep["rows"]]}]}  # fmt: skip
    a = client.post(f"{url}/grants/{gid}/reports/import/apply", json=body, headers=h)
    assert a.status_code == 200, a.text
    rid1 = a.json()["reports"][0]["id"]
    assert client.post(f"{url}/grants/{gid}/reports/import/apply", json=body, headers=h).status_code == 409  # există deja
    v1 = client.get(f"{url}/reports/{rid1}", headers=h).json()
    assert v1["imported"] and v1["money"]["spent_mdl"] == "1159.50" and v1["money"]["spent_eur"] == "57.98"
    assert {s["code"]: s["this_mdl"] for s in v1["summary"]}["1"] == "1104.50"
    assert client.post(f"{url}/reports/{rid1}/regenerate", headers=h).json()["stats"]["imported"]  # nu se reface din contabilitate
    assert [x["closing"] for x in v1["advances"]] == ["30.00", "200.00", "-200.00"]
    # exportul în formularul depus: aceleași cifre, nimic dublat
    out = openpyxl.load_workbook(io.BytesIO(client.get(f"{url}/reports/{rid1}/export", headers=h).content))
    calc = _evaluator(out)
    d = out["#1Raport (transfer 1)"]
    tot = next(r for r in range(1, d.max_row + 1) if d.cell(r, 5).value == "TOTAL Raport")
    assert round(calc(d, d.cell(tot, 7).value), 2) == 1159.5
    # raportul nr. 2: foile #2 (transfer 1) și #3 (transfer 2) erau goale
    r2 = client.post(f"{url}/grants/{gid}/reports", json={"period_start": "2026-05-01", "period_end": "2026-08-31", "report_date": "2026-09-07"}, headers=h)
    assert r2.status_code == 200, r2.text
    v2 = r2.json()
    rid2 = v2["report"]["id"]
    assert v2["report"]["template_name"] == "formular.xlsx"
    by = {s["code"]: s["id"] for s in v2["summary"]}
    for lid, day, amount in ((by["7.1.1"], "2026-06-10", "900"), (by["7.1.3"], "2026-06-20", "100")):
        client.post(f"{url}/reports/{rid2}/rows", json={"budget_line_id": lid, "pay_date": day, "pay_doc": "T", "payee": "Furnizor",
                                                        "description": "Plată test", "amount_mdl": amount}, headers=h)  # fmt: skip
    v2 = client.post(f"{url}/reports/{rid2}/regenerate", headers=h).json()
    tr = {x["code"]: (x["tranche_no"], x["flags"]) for x in v2["rows"]}
    assert tr["7.1.1"][0] == 1 and "840.50" in tr["7.1.1"][1][0]["msg"]  # restul tranșei 1 nu acoperă plata
    assert tr["7.1.3"][0] == 2
    adv = client.get(f"{url}/reports/{rid2}/advances", headers=h).json()
    assert [x["opening"] for x in adv["carry"]] == ["30.00", "200.00", "-200.00"]
    carry = adv["carry"]  # fără transfer: soldurile preluate merg pe prima foaie a raportului, o singură dată
    carry[2]["paid"] = "200"  # salariul din mai plătit în iunie
    assert client.put(f"{url}/reports/{rid2}/advances", json={"advances": carry}, headers=h).status_code == 200
    ex = client.get(f"{url}/reports/{rid2}/export", headers=h)
    notes = client.get(f"{url}/reports/{rid2}/export-notes", headers=h).json()["notes"]
    assert any("#2Raport" in x and "goală" in x for x in notes) and any("#3Raport" in x for x in notes)
    wb = openpyxl.load_workbook(io.BytesIO(ex.content))
    calc = _evaluator(wb)
    s = wb[SUM]
    assert calc(s, s["N24"].value) == 900 and calc(s, s["P25"].value) == 100 and calc(s, s["J20"].value) == 1104.5
    assert s["D8"].value == "Raport nr.2 din 07.09.2026"
    d2 = wb["#2Raport (transfer 1)"]
    assert d2["D9"].value == "#2" and calc(d2, d2["D10"].value).startswith("Perioada raportată: 1.05.2026")
    tot = next(r for r in range(1, d2.max_row + 1) if d2.cell(r, 5).value == "TOTAL Raport")
    assert calc(d2, d2.cell(tot, 7).value) == 900 and calc(d2, d2.cell(tot, 8).value) == 45
    head = next(r for r in range(1, d2.max_row + 1) if str(d2.cell(r, 1).value or "").startswith("Tabel de avansuri"))
    totals = [r for r in range(head, d2.max_row + 1) if str(d2.cell(r, 1).value or "").startswith("Total")]
    assert [calc(d2, d2.cell(r, 9).value) for r in totals] == [30, 200, 0]
    d3 = wb["#3Raport (transfer 2)"]
    head = next(r for r in range(1, d3.max_row + 1) if str(d3.cell(r, 1).value or "").startswith("Tabel de avansuri"))
    totals = [r for r in range(head, d3.max_row + 1) if str(d3.cell(r, 1).value or "").startswith("Total")]
    assert [calc(d3, d3.cell(r, 9).value) for r in totals] == [0, 0, 0]  # nimic dublat pe foaia transferului 2
    assert wb["#1Raport (transfer 1)"]["D9"].value == "#1"  # foaia raportului depus rămâne
    # previzualizarea: toate coloanele sintezei, cifrele calculate
    pv = client.get(f"{url}/reports/{rid2}/preview", headers=h).json()
    names = [x["name"] for x in pv["sheets"]]
    assert names[0] == SUM and "#2Raport (transfer 1)" in names and "#3Raport (transfer 2)" in names
    grid = pv["sheets"][0]["rows"]
    assert grid[23][13]["v"] == 900 and grid[24][15]["v"] == 100
    assert Decimal(client.get(f"{url}/reports/{rid2}", headers=h).json()["money"]["spent_before_mdl"]) == Decimal("1159.50")


def test_executia_bugetului_in_valuta_se_compara_in_lei(api, db):  # noqa: F811
    from app.grants.budget import execution, mdl_rate

    client, h, org, *_ = api
    gid = _budget(client, h, f"{base(org)}/donor")
    import uuid

    assert mdl_rate(db, uuid.UUID(gid)) == Decimal("20.0000")
    rows = {r.code: r for r in execution(db, org.id, uuid.UUID(gid))}
    assert rows["1.1.1"].planned == Decimal("60000.00")  # 3000 EUR × 20 — cheltuielile sunt în lei


def test_lista_de_cheltuieli_in_engleza_se_citeste_ca_raport():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "ListOfExpenses"
    ws["A1"] = "List of expenses"
    ws["A3"], ws["C3"] = "Reporting period", "1 martie 2026 - 31 mai 2026"
    ws.append([])
    ws.append(["S.No", "Date of payment", "Payment proof", "Description", "Budget line", "Amount in local currency"])
    ws.append([1, "02.04.2026", "Ordin de plată nr. 7 din 02.04.2026", "Chirie aprilie", "7,2 Chirie", 1000])
    ws.append([2, "03.04.2026", "FF000001, 12", "Pixuri", "2.4 Consumabile", 55.5])
    ws.append([None, None, None, "Total", None, 1055.5])
    buf = io.BytesIO()
    wb.save(buf)
    (rep,) = read_reports(buf.getvalue(), {})
    assert (rep["period_start"], rep["period_end"]) == ("2026-03-01", "2026-05-31")
    assert [(r["pay_date"], r["pay_doc"], r["code"], r["amount_mdl"]) for r in rep["rows"]] == [
        ("2026-04-02", "7", "7.2", "1000.00"), ("2026-04-03", "12", "2.4", "55.50")]  # fmt: skip
