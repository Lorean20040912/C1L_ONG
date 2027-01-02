"""Rapoarte către finanțator: bugetul din Excel cu verificări, raportul din plăți (salariu + impozite pe linia din
finanțarea contractului), modificările de mână păstrate la regenerare, cursul tranșelor FIFO, exportul în
formularul finanțatorului (cu rânduri inserate și formule mutate), mapele confirmative. Date inventate."""

import base64
import io
import zipfile
from decimal import Decimal

import openpyxl

from app.donor_reports.budget_parse import codes_in, norm_code, parse_budget
from app.donor_reports.models import DonorReportRow
from app.donor_reports.service import assign_rates
from tests.test_iban import mf
from tests.test_payroll import ong  # noqa: F401
from tests.test_payroll_api import api, base, contract_body, new_person  # noqa: F401


def budget_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Denumirea proiectului:", None, None, "Proiect demonstrativ de test"])
    ws.append(["Durata proiectului:", None, None, "01.01.2026-31.12.2026 (12 luni)"])
    ws.append(["Buget detaliat, EUR"])
    ws.append(["#", "Categoria de buget", None, "Specificări", "Unitate de măsură", "Nr. de unități", "Cost Unitate",
               "Solicitat de la Fundație", "Contribuția solicitantului", "Donator X", "Total buget", "Justificarea",
               "01.01.2026-30.06.2026", "01.07.2026-31.12.2026"])  # fmt: skip
    ws.append(["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L"])
    ws.append(["1.", "Costuri de personal", None, "CIM"])
    ws.append(["1.1.", "1.1.1.", "Coordonator (Test)", "spec", "lună", 12, 500, 6000, None, None, 6000, "j", 3000, 3000])
    ws.append([None, "1.2.1.", "Contabil (Test)", "spec", "lună", 12, 300, 3000, None, 600, 3600, "j", 1500, 1000])  # perioade ≠
    ws.append(["Subtotal categoria 1.", None, None, None, None, None, None, 9000, 0, 600, 9600])
    ws.append(["3.", "Experți"])
    ws.append([3.4, "3.4.1.", "Specialist media", "spec", "lună", 10, 80, 900, None, None, 900, "j", 400, 500])  # 10×80 ≠ 900
    ws.append(["Subtotal categoria 3.", None, None, None, None, None, None, 900, 0, 0, 999])  # subtotal greșit
    ws.append(["5.", "Renovare"])
    ws.append([None, "5.1.2..", "Mobilier", "spec", "set", 1, 2000, 2000, None, None, 2000, "j", 0, 2000])
    ws.append(["BUGETUL TOTAL AL PROIECTULUI", None, None, None, None, None, None, 11900, 0, 600, 12500, None, 4900, 6500])
    ws.append(["Semnătura", "x"])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_coduri_si_intervale():
    assert norm_code(3.4) == "3.4" and norm_code("5.1.2..") == "5.1.2" and norm_code("1.1.1.") == "1.1.1"
    assert norm_code("Director") is None
    assert codes_in("4.7.1. - 4.7.4.") == ["4.7.1", "4.7.2", "4.7.3", "4.7.4"]
    assert codes_in("7.1.2. – 7.1.4.   7.3.1.   7.3.2.") == ["7.1.2", "7.1.3", "7.1.4", "7.3.1", "7.3.2"]
    assert codes_in("4.1.1.           4.3.1.") == ["4.1.1", "4.3.1"]


def test_bugetul_din_excel_cu_rosu_unde_nu_e_sigur():
    d = parse_budget(budget_xlsx(), "buget.xlsx")
    assert d["meta"]["currency"] == "EUR" and d["meta"]["start"] == "2026-01-01" and d["meta"]["title"] == "Proiect demonstrativ de test"
    assert [p["start"] for p in d["periods"]] == ["2026-01-01", "2026-07-01"]
    lines = {x["code"]: x for x in d["lines"]}
    assert lines["1"]["kind"] == "category" and lines["1.1.1"]["kind"] == "line" and lines["5.1.2"]["name"] == "Mobilier"
    assert "3.4.1" in lines and lines["1.2.1"]["other"] == "600.00" and lines["1.2.1"]["total"] == "3600.00"
    assert not lines["1.1.1"]["flags"]
    assert {f["field"] for f in lines["1.2.1"]["flags"]} == {"periods"}
    assert {f["field"] for f in lines["3.4.1"]["flags"]} == {"unit_cost"}
    assert d["totals"]["donor"] == "11900.00"
    bad = [c for c in d["checks"] if not c["ok"]]
    assert len(bad) == 1 and "999" in bad[0]["msg"]


def test_buget_in_proiect_si_raport_din_plati(api, db):  # noqa: F811
    client, h, org, grants, lines, bank = api
    url = f"{base(org)}/donor"
    raw = base64.b64encode(budget_xlsx()).decode()
    parsed = client.post(f"{url}/budget/parse", json={"file_name": "buget.xlsx", "content_base64": raw}, headers=h).json()
    body = {"new_grant": {"code": "DEMO-1", "title": "Proiect demonstrativ", "currency": "EUR", "start": "2026-01-01", "end": "2026-12-31"},
            "periods": parsed["periods"],
            "lines": [{**{k: x.get(k) for k in ("code", "name", "kind", "unit", "spec")}, "qty": x.get("qty"), "unit_cost": x.get("unit_cost"),
                       "donor": x.get("donor") or "0", "own": x.get("own") or "0", "other": x.get("other") or "0",
                       "periods": x.get("periods") or []} for x in parsed["lines"]]}  # fmt: skip
    r = client.post(f"{url}/budget/apply", json=body, headers=h)
    assert r.status_code == 200, r.text
    gid = r.json()["grant_id"]
    assert r.json()["total"] == "11900.00" and r.json()["created"] == len(parsed["lines"])
    ov = {g["id"]: g for g in client.get(f"{url}/grants", headers=h).json()}[gid]
    assert ov["lines"] == len(parsed["lines"]) and len(ov["tranches"]) == 2 and Decimal(ov["tranches"][0]["amount"]) == Decimal("4900")
    again = client.post(f"{url}/budget/apply", json={**body, "new_grant": None, "grant_id": gid}, headers=h).json()
    assert again["created"] == 0 and again["updated"] == len(parsed["lines"])
    # linia plătită doar din contribuția proprie: implicit nu intră; cu „tot bugetul” intră, cu suma ei
    own_only = {"code": "9", "name": "Contribuție proprie", "kind": "category", "donor": "0", "own": "0", "other": "0", "periods": []}
    own_line = {"code": "9.1.1", "name": "Voluntari", "kind": "line", "donor": "0", "own": "250", "other": "0", "periods": []}
    extra = {**body, "lines": [*body["lines"], own_only, own_line]}
    donor_only = client.post(f"{url}/budget/apply", json={**extra, "new_grant": {**body["new_grant"], "code": "DEMO-2"}}, headers=h).json()
    assert donor_only["created"] == len(parsed["lines"]) and donor_only["total"] == "11900.00"
    everything = client.post(f"{url}/budget/apply", json={**extra, "scope": "all", "new_grant": {**body["new_grant"], "code": "DEMO-3"}},
                             headers=h).json()  # fmt: skip
    assert everything["created"] == len(parsed["lines"]) + 2
    own_total = sum(Decimal(x.get("own") or 0) + Decimal(x.get("other") or 0) for x in parsed["lines"] if x["kind"] == "line")
    assert Decimal(everything["total"]) == Decimal("11900.00") + own_total + 250

    # raport din salariul plătit pe proiectul existent (linia din finanțarea contractului)
    mf(client, h, org)
    p = new_person(client, h, org, name="Testescu Ana")
    assert client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).status_code == 201
    assert client.post(f"{base(org)}/month-close/2026/11/steps/payroll/run", headers=h).status_code == 200
    pay = client.post(f"{base(org)}/payroll-month/2026/11/pay", headers=h, json={"bank_account_id": str(bank.id), "doc_date": "2026-12-05"})
    assert pay.status_code == 200, pay.text
    paid = sum(Decimal(c["amount"]) for c in pay.json()["created"])
    sor = str(grants["sor"].id)
    # raportul pe noiembrie: salariul calculat și plătit abia pe 05.12 → datorie (angajament) la sfârșitul perioadei
    nov = client.post(f"{url}/grants/{sor}/reports", json={"period_start": "2026-11-01", "period_end": "2026-11-30"}, headers=h).json()
    sug = client.get(f"{url}/reports/{nov['report']['id']}/advances", headers=h).json()["suggest"]
    assert sug and all(x["section"] == "commitment" for x in sug)
    assert sum(Decimal(x["recognized"]) for x in sug) == paid and all(Decimal(x["paid"]) == 0 for x in sug)
    empty = client.get(f"{url}/reports/{nov['report']['id']}/export", headers=h)
    assert empty.status_code == 200  # raport fără plăți: se descarcă
    assert client.delete(f"{url}/reports/{nov['report']['id']}", headers=h).status_code in (200, 204)
    rep = client.post(f"{url}/grants/{sor}/reports", json={"period_start": "2026-12-01", "period_end": "2026-12-31"}, headers=h)
    assert rep.status_code == 200, rep.text
    v = rep.json()
    rows = [x for x in v["rows"] if not x["excluded"]]
    assert {x["kind"] for x in rows} == {"salary", "income_tax", "cnas", "cnam"}
    assert all(x["budget_line_id"] == str(lines["sal"].id) for x in rows)
    assert sum(Decimal(x["amount_mdl"]) for x in rows) == paid
    sal = next(x for x in rows if x["kind"] == "salary")
    assert "Testescu Ana" in sal["description"] and "CIM-1" in (sal["docs_text"] or "")
    line_sum = next(s for s in v["summary"] if s["id"] == str(lines["sal"].id))
    assert Decimal(line_sum["this_mdl"]) == paid
    # modificarea de mână rămâne după regenerare; rândul scos rămâne scos
    rid = sal["id"]
    v = client.patch(f"{url}/rows", json={"ids": [rid], "changes": {"description": "Salariu coordonator, noiembrie 2026"}}, headers=h).json()
    other = next(x for x in v["rows"] if x["kind"] == "cnam")
    client.delete(f"{url}/rows/{other['id']}", headers=h)
    v = client.post(f"{url}/reports/{v['report']['id']}/regenerate", headers=h).json()
    got = {x["id"]: x for x in v["rows"]}
    assert got[rid]["description"] == "Salariu coordonator, noiembrie 2026" and got[rid]["edited"]
    assert got[other["id"]]["excluded"]
    # rând de mână fără linie → semnalat la verificare
    v = client.post(f"{url}/reports/{v['report']['id']}/rows", json={"amount_mdl": "10", "description": "comision"}, headers=h).json()
    assert v["check"]["no_line"] == 1
    # exportul fără formular și mapele
    rid_rep = v["report"]["id"]
    x = client.get(f"{url}/reports/{rid_rep}/export", headers=h)
    assert x.status_code == 200 and openpyxl.load_workbook(io.BytesIO(x.content)).sheetnames[0] == "Raport financiar"
    f = client.get(f"{url}/reports/{rid_rep}/folders", headers=h).json()
    paths = {"/".join(i["path"]) for i in f["items"]}
    assert "0. Documente adiționale" in paths and any("Testescu" in (i["name"] or "") or "PLATA SALARIULUI" in (i["name"] or "") for i in f["items"])
    z = client.get(f"{url}/reports/{rid_rep}/archive.zip", headers=h)
    assert z.status_code == 200 and any(n.endswith(".xlsx") for n in zipfile.ZipFile(io.BytesIO(z.content)).namelist())
    zf = zipfile.ZipFile(io.BytesIO(z.content))
    copy = [n for n in zf.namelist() if "copie din program" in n]
    assert copy and zf.read(copy[0])[:4] == b"%PDF"  # ordinul fără original: copia din program, dar tot „lipsă”
    lips = next(n for n in zf.namelist() if n.endswith("LIPSESC.txt"))
    assert copy[0].split("/")[-1] in zf.read(lips).decode()


def test_cursul_transelor_fifo_imparte_plata_de_la_granita():
    tr = [{"number": 1, "amount_mdl": "1000", "rate": "20"}, {"number": 2, "amount_mdl": "1000", "rate": "19.5"}]
    rows = [DonorReportRow(amount_mdl=Decimal("700"), edited=False, excluded=False, flags=[], source_key="a"),
            DonorReportRow(amount_mdl=Decimal("500"), edited=False, excluded=False, flags=[], source_key="b")]  # fmt: skip
    out = assign_rates(rows, tr, Decimal("100"), "EUR")
    assert [(r.amount_mdl, r.tranche_no, r.rate) for r in out] == [
        (Decimal("700"), 1, Decimal("20")), (Decimal("200.00"), 1, Decimal("20")), (Decimal("300"), 2, Decimal("19.5"))]
    assert out[2].source_key == "b:rest"


def template_xlsx(slots: int = 2) -> bytes:
    wb = openpyxl.Workbook()
    s = wb.active
    s.title = "Sinteza"
    s.append(["Nr.", "Linia", "Buget", "Raport\nde cheltuieli #1", None])
    s.append(["1", "Personal"])
    s.append(["1.1.1.", "Coordonator", 6000])
    s.append(["9", "Altele"])
    d = wb.create_sheet("#1Raport (transfer 1)")
    d.append(["Raport despre cheltuieli"])
    d.append(["Raportul de cheltuieli:", None, None, "x"])
    d.append(["Cursul tranșei:", None, None, "=Sinteza!E10"])
    d.append(["Linia de buget", "Plata", None, "Documente", None, None, "Suma"])
    d.append([None, "Data", "Nr. Doc.", "Denumirea", "Vînzătorul", "Descrierea", "MDL", "EUR", "=D3"])
    d.append(["A", "B", "C", "D", "E", "F", "G", "H", "I"])
    d.append(["=Sinteza!A2", "=Sinteza!B2"])
    d.append(["=Sinteza!A3", "=Sinteza!B3"])
    first = d.max_row + 1
    for k in range(slots):
        d.append([f"1.1.1.{k + 1}.", "zz.ll.aaaa", "xx", None, "N.P.", "Salariu", None])
        d.cell(d.max_row, 8).value = f"=G{d.max_row}/I{d.max_row}"
        d.cell(d.max_row, 9).value = "=$I$5"
    last = d.max_row
    d.append(["SUBTOTAL", None, None, None, "=A8", None, f"=SUM(G{first}:G{last})", f"=SUM(H{first}:H{last})"])
    d.append([None, None, None, None, "TOTAL", None, f"=G{last + 1}"])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_formularul_finantatorului_se_completeaza_si_creste():
    from app.donor_reports.export import fill_template

    rows = [{"id": str(i), "code": "1.1.1", "pay_date": f"2026-02-0{i + 1}", "pay_doc": str(10 + i), "docs_text": "Borderou",
             "payee": "Testescu", "description": f"Salariu {i}", "amount_mdl": "100.00", "rate": "20", "amount_eur": "5.00",
             "tranche_no": 1, "excluded": False} for i in range(4)]  # fmt: skip
    view = {"report": {"number": 1, "report_date": "2026-03-10", "period_start": "2026-01-01"}, "rows": rows,
            "summary": [{"code": "1.1.1", "is_group": False}]}  # fmt: skip
    out, notes = fill_template(template_xlsx(2), view)
    wb = openpyxl.load_workbook(io.BytesIO(out))
    d = wb["#1Raport (transfer 1)"]
    vals = [d.cell(r, 7).value for r in range(9, 13)]
    assert vals == [100, 100, 100, 100]
    assert d.cell(13, 1).value == "SUBTOTAL" and d.cell(13, 7).value == "=SUM(G9:G12)"
    assert d.cell(14, 7).value == "=G13" and d.cell(12, 8).value == "=G12/I12"
    assert d["D2"].value == "#1" and wb["Sinteza"]["E10"].value == 20
    assert wb["Sinteza"]["D3"].value == "='#1Raport (transfer 1)'!G13" and wb["Sinteza"]["E3"].value == "='#1Raport (transfer 1)'!H13"
    assert d.cell(9, 1).value == "1.1.1.1." and d.cell(12, 1).value == "1.1.1.4."
    assert not notes
    # previzualizarea calculează formulele: subtotalul, EUR, legătura din sinteză
    from app.donor_reports.export import preview

    sheets = {x["name"]: x["rows"] for x in preview(out, view)}
    det = sheets["#1Raport (transfer 1)"]
    assert det[12][6]["v"] == 400 and det[12][6]["f"] and det[11][7]["v"] == 5
    assert sheets["Sinteza"][2][3]["v"] == 400 and sheets["Sinteza"][2][4]["v"] == 20


def test_doua_luni_de_salariu_mape_pe_luni_arhiva_si_atasare(api, db, monkeypatch):  # noqa: F811
    from app.storage import service as st
    from app.storage.fake import InMemoryStorage
    from app.storage.models import StorageConnection

    client, h, org, grants, lines, bank = api
    url = f"{base(org)}/donor"
    mem = InMemoryStorage()
    paid_months: list = []
    monkeypatch.setattr(st, "_factory_override", lambda conn: mem)
    monkeypatch.setattr(st, "dispatcher", lambda sid: None)
    monkeypatch.setattr(st, "payroll_dispatcher", lambda o, y, m: paid_months.append((y, m)))
    db.add(StorageConnection(organization_id=org.id, provider="local", name="Arhiva", is_active=True, is_default=True))
    db.flush()
    mf(client, h, org)
    p = new_person(client, h, org, name="Testescu Ion")
    assert client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).status_code == 201
    for m, day in ((10, "2026-11-05"), (11, "2026-12-05")):
        assert client.post(f"{base(org)}/month-close/2026/{m}/steps/payroll/run", headers=h).status_code == 200
        r = client.post(f"{base(org)}/payroll-month/2026/{m}/pay", headers=h, json={"bank_account_id": str(bank.id), "doc_date": day})
        assert r.status_code == 200, r.text
    assert paid_months == [(2026, 10), (2026, 11)]  # la plata salariului borderoul pleacă în arhivă
    r = client.post(f"{base(org)}/storage/archive-payroll", headers=h, json={"year": 2026, "month": 11})
    assert r.status_code == 200, r.text
    assert "/Salarii/2026-11/Borderou de calcul 11.2026.pdf" in r.json()["path"]
    assert any(data.startswith(b"%PDF") for _, data in mem.files.values())

    sor = str(grants["sor"].id)
    v = client.post(f"{url}/grants/{sor}/reports", json={"period_start": "2026-11-01", "period_end": "2026-12-31"}, headers=h).json()
    f = client.get(f"{url}/reports/{v['report']['id']}/folders", headers=h).json()
    paths = {"/".join(i["path"]) for i in f["items"]}
    assert any(x.endswith("10 octombrie 2026") for x in paths) and any(x.endswith("11 noiembrie 2026") for x in paths)  # luna salariului, nu a plății
    bord = {i["name"]: "/".join(i["path"]) for i in f["items"] if (i["name"] or "").startswith("Borderou")}
    assert bord["Borderou de calcul 10.2026.pdf"].endswith("10 octombrie 2026")
    assert bord["Borderou de calcul 11.2026.pdf"].endswith("11 noiembrie 2026") and len(bord) == 2
    miss = [i for i in f["items"] if i["missing"]]
    assert miss and all(i.get("row_id") for i in miss)  # fiecare lipsă se poate atașa pe loc
    rid = miss[0]["row_id"]
    pdf = base64.b64encode(b"%PDF-1.4 ordin semnat").decode()
    client.post(f"{url}/reports/{v['report']['id']}/files", headers=h, json={"file_name": "ordin.pdf", "content_base64": pdf, "row_id": rid})
    f2 = client.get(f"{url}/reports/{v['report']['id']}/folders", headers=h).json()
    assert not any(i["missing"] and i.get("row_id") == rid for i in f2["items"])  # roșul dispare după atașare
    assert f2["missing"] < f["missing"]
