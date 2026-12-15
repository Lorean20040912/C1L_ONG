"""Pontajul ca în 1C și modelul FMT: grafice de lucru, rânduri pe proiecte, jumătăți de lună, validare → calcul;
acordul adițional de cumul intern cu scutirile mutate; formularele tipărite."""

import copy
import re
from decimal import Decimal

from tests.test_payroll import ong  # noqa: F401
from tests.test_payroll_api import api, base, contract_body, new_person  # noqa: F401


def _new(client, h, org, **q):
    qs = "&".join(f"{k}={v}" for k, v in {"year": 2026, "month": 11, **q}.items())
    r = client.get(f"{base(org)}/timesheets/new?{qs}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _body(t):
    t = copy.deepcopy(t)
    keys = ("year", "month", "period_kind", "period_from", "period_to", "grant_id", "doc_number", "doc_date", "approver_name", "approver_position", "comment")
    return {**{k: t[k] for k in keys}, "rows": [{k: r[k] for k in ("contract_id", "grant_id", "budget_line_id", "description", "share", "cells")} for r in t["rows"]]}


def test_grafic_pontaj_pe_proiecte_validare_si_calcul(api):  # noqa: F811
    client, h, org, grants, lines, _ = api
    # graficul: 24 de ore pe săptămână, distribuite singur pe 5 zile → 4,8 ore pe zi
    sch = client.post(f"{base(org)}/work-schedules", json={"name": "0,6 normă", "mode": "weekly", "week_hours": "24", "days_per_week": 5}, headers=h)
    assert sch.status_code == 201, sch.text
    assert sch.json()["week"][0]["hours"] == "4.80" and sch.json()["week"][5]["hours"] == "0.00"
    month = client.get(f"{base(org)}/work-schedules/{sch.json()['id']}/month/2026/11", headers=h).json()
    assert month["work_days"] == 21 and month["work_hours"] == "100.80"
    p = new_person(client, h, org, "Cojocaru Ina")
    body = contract_body(p["id"], grants, lines, position="Director de proiect", schedule_id=sch.json()["id"])
    body["funding"] = [
        {"grant_id": str(grants["sor"].id), "budget_line_id": str(lines["sal"].id), "share_percent": "50", "valid_from": "2026-01-01"},
        {"grant_id": str(grants["own"].id), "budget_line_id": None, "share_percent": "50", "valid_from": "2026-01-01"},
    ]
    c = client.post(f"{base(org)}/contracts", json=body, headers=h)
    assert c.status_code == 201, c.text
    c = c.json()
    assert c["schedule_id"] == sch.json()["id"] and c["position"] == "Director de proiect"
    t = _new(client, h, org)
    assert len(t["rows"]) == 2  # câte un rând pe proiect
    r0 = t["rows"][0]
    assert r0["description"].startswith("Proiect 1 - ") and "Director de proiect / nivel de implicare 30%" in r0["description"]
    assert r0["norm_hours"] == "168" and r0["norm_days"] == 21  # normă întreagă: 21 zile × 8 ore
    assert r0["cells"][0] == {"c": "", "h": None} and r0["cells"][1] == {"c": "", "h": "2.4"}  # 1 nov = duminică; 4,8 × 50%
    assert r0["totals"]["worked_hours"] == "50.4" and r0["totals"]["worked_days"] == 21
    # proiectul din antet: doar rândurile acelui proiect
    only = _new(client, h, org, grant_id=str(grants["sor"].id))
    assert len(only["rows"]) == 1 and only["rows"][0]["grant_id"] == str(grants["sor"].id)
    # prima jumătate a lunii: zilele 16–30 rămân goale
    half = _new(client, h, org, period_kind="first_half")
    assert half["period_to"] == "2026-11-15" and all(x == {"c": "", "h": None} for x in half["rows"][0]["cells"][15:])
    # concediu medical 3–5 noiembrie pe ambele rânduri
    b = _body(t)
    for row in b["rows"]:
        for i in (2, 3, 4):
            row["cells"][i] = {"c": "Cm", "h": None}
    bad = _body(t)
    bad["rows"][0]["cells"][5] = {"c": "XX", "h": None}
    assert client.post(f"{base(org)}/timesheets", json=bad, headers=h).status_code == 422
    too_many = _body(t)
    too_many["rows"][0]["cells"][5] = {"c": "", "h": "20"}
    too_many["rows"][1]["cells"][5] = {"c": "", "h": "10"}
    assert "peste 24" in client.post(f"{base(org)}/timesheets", json=too_many, headers=h).text
    saved = client.post(f"{base(org)}/timesheets", json=b, headers=h)
    assert saved.status_code == 201, saved.text
    ts = saved.json()
    assert ts["doc_number"] == "1" and ts["rows"][0]["totals"]["worked_days"] == 18
    assert ts["rows"][0]["totals"]["by_code"] == {"Cm": 3}
    v = client.post(f"{base(org)}/timesheets/{ts['id']}/validate", headers=h)
    assert v.status_code == 200 and v.json()["status"] == "validated"
    assert client.put(f"{base(org)}/timesheets/{ts['id']}", json=b, headers=h).status_code == 409
    assert client.get(f"{base(org)}/payroll-inputs/2026/11", headers=h).json()[0]["worked_days"] == 18
    listed = client.get(f"{base(org)}/timesheets?year=2026&month=11", headers=h).json()
    assert listed[0]["status"] == "validated" and listed[0]["hours"] == "86.4"
    mc = f"{base(org)}/month-close/2026/11/steps/payroll"
    assert client.post(f"{mc}/preview", headers=h).json()["total"] == "8571.43"  # 10 000 × 18 / 21
    assert client.post(f"{mc}/run", headers=h).status_code == 200
    slips = client.get(f"{base(org)}/print/payslips/2026/11", headers=h).json()
    assert slips["people"][0]["lines"][0]["worked_days"] == 18 and slips["people"][0]["lines"][0]["worked_hours"] == "86.4"
    card = client.get(f"{base(org)}/print/personal-card/{p['id']}/2026", headers=h).json()
    assert card["rows"][-1]["income"] == "8571.43" and card["claims"][0]["kind"] == "Scutire personală"
    # Word: time sheet-ul (o pagină pe angajat) și borderoul de calcul
    import io

    from docx import Document

    w = client.get(f"{base(org)}/print/docx/timesheet/{ts['id']}", headers=h)
    assert w.status_code == 200 and w.headers["content-type"].startswith("application/vnd.openxmlformats"), w.text
    doc = Document(io.BytesIO(w.content))
    cells = [c.text for t in doc.tables for row in t.rows for c in row.cells]
    assert "Cojocaru Ina" in cells and "Total per zi" in cells and "Cm" in cells and "86.40" in cells and "TIME SHEET" in cells
    w = client.get(f"{base(org)}/print/docx/borderou-calcul/2026/11", headers=h)
    doc = Document(io.BytesIO(w.content))
    text = [p.text for p in doc.paragraphs] + [c.text for t in doc.tables for row in t.rows for c in row.cells]
    assert any(x.startswith("BORDEROU DE CALCUL nr.") for x in text) and "TOTAL:" in text and "Cojocaru Ina" in " ".join(text)
    for path, needle in (("payslips", "Net de plată"), ("statement", "Semnătura")):
        w = client.get(f"{base(org)}/print/docx/{path}/2026/11", headers=h)
        assert w.status_code == 200, w.text
        doc = Document(io.BytesIO(w.content))
        text = " ".join([p.text for p in doc.paragraphs] + [c.text for t in doc.tables for row in t.rows for c in row.cells])
        assert needle in text and "Cojocaru Ina" in text and "8.571,43" in text
    import openpyxl

    w = client.get(f"{base(org)}/print/xlsx/statement/2026/11", headers=h)
    assert w.status_code == 200 and w.headers["content-type"].endswith("spreadsheetml.sheet"), w.text
    ws = openpyxl.load_workbook(io.BytesIO(w.content)).active
    assert ws["A4"].value.startswith("STAT DE PLATĂ") and ws["B8"].value == "Cojocaru Ina" and ws["D8"].value == 8571.43
    assert ws["B9"].value == "Total" and ws["D9"].value == "=SUM(D8:D8)"
    w = client.get(f"{base(org)}/print/xlsx/borderou-calcul/2026/11?nr=7", headers=h)
    ws = openpyxl.load_workbook(io.BytesIO(w.content)).active
    assert ws["A5"].value.startswith("BORDEROU DE CALCUL nr.7") and ws["B10"].value == "Cojocaru Ina" and ws["B11"].value == "TOTAL:"

    def book(url):
        w = client.get(f"{base(org)}/print/xlsx/{url}", headers=h)
        assert w.status_code == 200, w.text
        assert re.fullmatch(r'attachment; filename="[A-Za-z0-9.-]+\.xlsx"', w.headers["content-disposition"])
        return openpyxl.load_workbook(io.BytesIO(w.content))

    ws = book(f"timesheet-summary/{ts['id']}").active
    vals = [c for row in ws.iter_rows(values_only=True) for c in row]
    assert "TABEL DE EVIDENȚĂ A TIMPULUI DE LUCRU" in vals and "Cojocaru Ina" in vals and "Cm" in vals and 2.4 in vals
    assert any(isinstance(v, str) and v.startswith("=SUM(") for v in vals)
    wb = book(f"timesheet/{ts['id']}")
    assert wb.sheetnames == ["Cojocaru Ina"]
    vals = [c for row in wb.active.iter_rows(values_only=True) for c in row]
    assert "TIME SHEET" in vals and "Total per zi" in vals and 168.0 in vals
    wb = book("personal-card/2026")
    vals = [c for row in wb.active.iter_rows(values_only=True) for c in row]
    assert wb.sheetnames == ["Cojocaru Ina"] and 8571.43 in vals and "7.10 Impozitul reținut (+/−)" in vals
    assert client.get(f"{base(org)}/print/xlsx/personal-card/2025", headers=h).status_code == 404
    # rapoartele de salarii în Excel; la analiza calculelor și „Tabel în formă de șah”
    for rep in ("statement", "contributions", "cost-by-project", "leave-balance", "hired-dismissed", "sick-register", "exemptions", "accruals", "labor-cost", "unpaid", "borderou-calcul"):
        w = client.get(f"{base(org)}/l5/reports/{rep}/2026/11.xlsx", headers=h)
        assert w.status_code == 200 and w.content[:2] == b"PK", (rep, w.text)
    wb = openpyxl.load_workbook(io.BytesIO(client.get(f"{base(org)}/l5/reports/accruals/2026/11.xlsx", headers=h).content))
    assert wb.sheetnames == ["Calcule și rețineri", "Tabel în formă de șah"]
    vals = [c for row in wb["Tabel în formă de șah"].iter_rows(values_only=True) for c in row]
    assert "Cojocaru Ina" in vals and "Impozit pe venit" in vals and "Total calculat" in vals
    assert client.get(f"{base(org)}/l5/reports/nimic/2026/11.xlsx", headers=h).status_code == 404
    assert client.get(f"{base(org)}/l5/reports/statement/2026/11", headers=h).status_code == 200  # ruta JSON rămâne

    def words(url):
        w = client.get(f"{base(org)}/print/docx/{url}", headers=h)
        assert w.status_code == 200, w.text
        doc = Document(io.BytesIO(w.content))
        return " ".join([p.text for p in doc.paragraphs] + [c.text for t in doc.tables for row in t.rows for c in row.cells])

    for url in (f"personal-card/2026?person_id={p['id']}", "personal-card/2026"):
        text = words(url)
        assert "FIȘA PERSONALĂ" in text and "Cojocaru Ina" in text and "8.571,43" in text and "Scutire personală" in text
    text = words(f"timesheet-summary/{ts['id']}")
    assert "TABEL DE EVIDENȚĂ A TIMPULUI DE LUCRU" in text and "Cojocaru Ina" in text and "43.20" in text and "Cm — 3" in text
    text = words(f"schedule/{sch.json()['id']}/2026/11")
    assert "GRAFICUL DE LUCRU „0,6 normă”" in text and "4.80" in text
    assert client.get(f"{base(org)}/print/docx/personal-card/2025", headers=h).status_code == 404
    # revocarea validării: calculul revine la toate zilele graficului
    client.post(f"{mc}/revert", headers=h)
    assert client.post(f"{base(org)}/timesheets/{ts['id']}/unvalidate", headers=h).json()["status"] == "draft"
    assert client.get(f"{base(org)}/payroll-inputs/2026/11", headers=h).json()[0]["worked_days"] is None
    assert client.get(f"{base(org)}/timesheets/{ts['id']}?fresh=true", headers=h).json()["rows"][0]["totals"]["worked_days"] == 21
    assert client.delete(f"{base(org)}/timesheets/{ts['id']}", headers=h).status_code == 204


def test_grafic_cu_3_zile_plateste_intreg(api):  # noqa: F811
    client, h, org, grants, lines, _ = api
    sch = client.post(f"{base(org)}/work-schedules", json={"name": "L-Mi-V", "mode": "manual", "day_hours": ["8", "0", "8", "0", "8", "0", "0"]}, headers=h).json()
    assert sch["week_total"] == "24.00"
    p = new_person(client, h, org)
    client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines, schedule_id=sch["id"]), headers=h)
    inputs = client.get(f"{base(org)}/payroll-inputs/2026/11", headers=h).json()
    assert inputs[0]["working_days"] == 13  # luni, miercuri, vineri din noiembrie 2026
    assert client.post(f"{base(org)}/month-close/2026/11/steps/payroll/preview", headers=h).json()["total"] == "10000.00"


def test_acord_aditional_cumul_intern_cu_scutirea_mutata(api):  # noqa: F811
    client, h, org, grants, lines, _ = api
    p = new_person(client, h, org)
    main = client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines, gross_amount="5000"), headers=h).json()
    extra = contract_body(p["id"], grants, lines, number="AA-1", is_main_job=False, cumul_kind="intern", gross_amount="3000",
                          parent_contract_id=main["id"], exemptions=[])  # fmt: skip
    mc = f"{base(org)}/month-close/2026/11/steps/payroll"
    r = client.post(f"{base(org)}/contracts", json=extra, headers=h)
    assert r.status_code == 201, r.text
    add = r.json()
    assert add["parent_contract_id"] == main["id"]
    assert client.post(f"{mc}/run", headers=h).status_code == 200
    before = {e["contract_id"]: Decimal(e["income_tax"]) for e in client.get(f"{base(org)}/payroll/2026/11", headers=h).json()["entries"]}
    client.post(f"{mc}/revert", headers=h)
    # scutirea se mută pe acordul adițional: totalul impozitului nu se schimbă, doar împărțirea pe contracte
    r = client.put(f"{base(org)}/contracts/{add['id']}", json={**extra, "exemption_carrier": True}, headers=h)
    assert r.status_code == 200 and r.json()["exemption_carrier"] is True, r.text
    assert client.post(f"{mc}/run", headers=h).status_code == 200
    after = {e["contract_id"]: Decimal(e["income_tax"]) for e in client.get(f"{base(org)}/payroll/2026/11", headers=h).json()["entries"]}
    assert sum(after.values()) == sum(before.values())
    assert after[main["id"]] > before[main["id"]] and after[add["id"]] < before[add["id"]]
    # scutirea nu se mută pe contractul de bază sau pe cumul extern
    wrong = client.put(f"{base(org)}/contracts/{main['id']}", json={**contract_body(p["id"], grants, lines, gross_amount="5000"), "exemption_carrier": True}, headers=h)
    assert wrong.status_code == 422


def test_pontaj_izolat_pe_organizatie(api, db):  # noqa: F811
    from tests.conftest import auth_headers, make_org, make_user

    client, h, org, *_ = api
    intrus = make_user(db, "intrus-ts@exemplu.md")
    make_org(db, intrus, "AO Intrus TS")
    assert client.get(f"{base(org)}/timesheets/new?year=2026&month=11", headers=auth_headers(intrus)).status_code == 404
    assert client.get(f"{base(org)}/work-schedules", headers=auth_headers(intrus)).status_code == 404


def test_concediul_inregistrat_apare_in_pontaj_si_nu_se_plateste_dublu(api):  # noqa: F811
    client, h, org, grants, lines, _ = api
    p = new_person(client, h, org)
    c = client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h)
    assert c.status_code == 201, c.text
    ab = client.post(f"{base(org)}/l5/absences", json={"kind": "vacation", "contract_id": c.json()["id"], "start_date": "2026-11-16",
                                                     "end_date": "2026-11-20", "number": "1-c"}, headers=h)
    assert ab.status_code in (200, 201), ab.text
    t = _new(client, h, org)
    cells = t["rows"][0]["cells"]
    assert [x["c"] for x in cells[15:20]] == ["C"] * 5 and all(x["h"] is None for x in cells[15:20])
    assert t["rows"][0]["totals"]["worked_days"] == 16
    ts = client.post(f"{base(org)}/timesheets", json=_body(t), headers=h)
    assert ts.status_code == 201, ts.text
    assert client.post(f"{base(org)}/timesheets/{ts.json()['id']}/validate", headers=h).status_code == 200
    inputs = client.get(f"{base(org)}/payroll-inputs/2026/11", headers=h).json()
    assert inputs[0]["worked_days"] == 16


def test_concediu_dupa_pontajul_validat_nu_se_plateste_dublu(api):  # noqa: F811
    client, h, org, grants, lines, _ = api
    p = new_person(client, h, org)
    c = client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).json()
    ts = client.post(f"{base(org)}/timesheets", json=_body(_new(client, h, org)), headers=h).json()
    assert client.post(f"{base(org)}/timesheets/{ts['id']}/validate", headers=h).status_code == 200
    ab = client.post(f"{base(org)}/l5/absences", json={"kind": "vacation", "contract_id": c["id"], "start_date": "2026-11-16",
                                                     "end_date": "2026-11-20", "number": "2-c"}, headers=h)
    assert ab.status_code in (200, 201), ab.text
    pv = client.post(f"{base(org)}/month-close/2026/11/steps/payroll/preview", headers=h).json()
    assert any("refaceți pontajul" in w for w in pv["warnings"])
    vacation = Decimal(ab.json()["amount"])
    assert Decimal(pv["total"]) == (Decimal(10000) * 16 / 21).quantize(Decimal("0.01")) + vacation
