"""Pontajul ca în 1C (Табель): completare din calendar, validare → zile lucrate în calcul; formularele tipărite."""

from tests.test_payroll import ong  # noqa: F401
from tests.test_payroll_api import api, base, contract_body, new_person  # noqa: F401


def test_pontaj_completat_validat_si_calculat(api):  # noqa: F811
    client, h, org, grants, lines, _ = api
    p = new_person(client, h, org)
    c = client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).json()
    url = f"{base(org)}/timesheets/2026/11"
    g = client.get(url, headers=h)
    assert g.status_code == 200, g.text
    g = g.json()
    assert g["exists"] is False and len(g["days"]) == 30
    row = g["rows"][0]
    assert row["contract_id"] == c["id"] and row["totals"]["worked_days"] == 21  # noiembrie 2026: 21 zile lucrătoare
    assert row["cells"][0]["c"] == "В" and row["cells"][1] == {"c": "Я", "h": "8"}  # 1 nov = duminică
    # 4,8 ore pe zi (0,6 normă) și 3 zile de boală
    cells = [dict(x) for x in row["cells"]]
    for i in (2, 3, 4):
        cells[i] = {"c": "Б", "h": None}
    for x in cells:
        if x["c"] == "Я":
            x["h"] = "4.8"
    body = {"doc_number": "1", "doc_date": "2026-11-30", "rows": [{"contract_id": c["id"], "hours_per_day": "4.8", "cells": cells}]}
    bad = {**body, "rows": [{**body["rows"][0], "cells": cells[:29]}]}
    assert client.put(url, json=bad, headers=h).status_code == 422
    wrong = [dict(x) for x in cells]
    wrong[5] = {"c": "XX", "h": None}
    assert client.put(url, json={**body, "rows": [{**body["rows"][0], "cells": wrong}]}, headers=h).status_code == 422
    saved = client.put(url, json=body, headers=h).json()
    assert saved["rows"][0]["totals"]["worked_days"] == 18 and saved["rows"][0]["totals"]["worked_hours"] == "86.4"
    v = client.post(f"{url}/validate", headers=h)
    assert v.status_code == 200 and v.json()["status"] == "validated"
    assert client.put(url, json=body, headers=h).status_code == 409  # validat: întâi se revocă
    inputs = client.get(f"{base(org)}/payroll-inputs/2026/11", headers=h).json()
    assert inputs[0]["worked_days"] == 18
    # calculul salariului pe baza pontajului: 10 000 × 18 / 21
    mc = f"{base(org)}/month-close/2026/11/steps/payroll"
    assert client.post(f"{mc}/preview", headers=h).json()["total"] == "8571.43"
    assert client.post(f"{mc}/run", headers=h).status_code == 200
    # fluturașii și fișa personală
    ps = client.get(f"{base(org)}/print/payslips/2026/11", headers=h).json()
    person = ps["people"][0]
    assert person["gross"] == "8571.43" and person["lines"][0]["worked_days"] == 18 and person["lines"][0]["worked_hours"] == "86.4"
    card = client.get(f"{base(org)}/print/personal-card/{p['id']}/2026", headers=h).json()
    assert card["employee"]["idnp"] == "2001234567890" and card["employee"]["hired"] == "2026-01-01"
    assert card["rows"][-1]["month"] == 11 and card["rows"][-1]["income"] == "8571.43"
    assert card["claims"][0]["kind"] == "Scutire personală"
    # „Completează” refac grila din calendar, păstrând orele pe zi
    assert client.post(f"{url}/unvalidate", headers=h).json()["status"] == "draft"
    fresh = client.get(f"{url}?fresh=true", headers=h).json()["rows"][0]
    assert fresh["totals"]["worked_days"] == 21 and fresh["cells"][1]["h"] == "4.8"


def test_pontaj_izolat_pe_organizatie(api, db):  # noqa: F811
    from tests.conftest import auth_headers, make_org, make_user

    client, h, org, *_ = api
    intrus = make_user(db, "intrus-ts@exemplu.md")
    make_org(db, intrus, "AO Intrus TS")
    assert client.get(f"{base(org)}/timesheets/2026/11", headers=auth_headers(intrus)).status_code == 404
