"""Foaia raportului editată ca în Google Sheets: celula unei plăți schimbă plata; altă celulă rămâne corectură de mână, pusă
peste fișier la fiecare completare (previzualizare, descărcare), și se poate întoarce la cum o face programul. Date inventate."""

import io

import openpyxl

from app.donor_reports.sheet import parse
from tests.test_payroll import ong  # noqa: F401
from tests.test_payroll_api import api, base  # noqa: F401
from tests.test_rapoarte_depuse import _budget


def _find(sheets, pred):
    for s in sheets:
        for r, line in enumerate(s["rows"], start=1):
            for c, x in enumerate(line, start=1):
                if x and pred(x):
                    return s["name"], r, c, x
    raise AssertionError("celula nu e în foaie")


def test_parse_ca_in_foaie():
    assert parse("1 234,56") == 1234.56 and parse("1.234,5") == 1234.5 and parse("12") == 12
    assert parse("05.11.2026").day == 5 and parse("=A1+1") == "=A1+1" and parse("") is None
    assert parse("1.1.1.") == "1.1.1." and parse("Raport nr.2") == "Raport nr.2"


def test_foaia_editabila(api, db):  # noqa: F811
    client, h, org, *_ = api
    url = f"{base(org)}/donor"
    gid = _budget(client, h, url)
    rep = client.post(f"{url}/grants/{gid}/reports", json={"period_start": "2026-02-01", "period_end": "2026-04-30"}, headers=h).json()
    rid = rep["report"]["id"]
    by = {s["code"]: s["id"] for s in rep["summary"]}
    client.post(f"{url}/reports/{rid}/rows", json={"budget_line_id": by["7.1.1"], "pay_date": "2026-02-10", "description": "Hârtie",
                                                    "amount_mdl": "1500", "payee": "SRL Exemplu"}, headers=h)  # fmt: skip
    p = client.get(f"{url}/reports/{rid}/preview", headers=h).json()
    assert p["locked"] is False
    # celula cu suma plății: vine din plată
    name, r, c, x = _find(p["sheets"], lambda x: x.get("s", "").endswith(":amount_mdl"))
    assert x["s"].startswith("row:")
    p = client.put(f"{url}/reports/{rid}/cells", json={"edits": [{"sheet": name, "r": r, "c": c, "v": "1 600,50"}]}, headers=h).json()
    row = next(x for x in client.get(f"{url}/reports/{rid}", headers=h).json()["rows"] if x["description"] == "Hârtie")
    assert row["amount_mdl"] == "1600.50" and row["edited"]
    # textul greșit într-o celulă de sumă e refuzat, cu adresa celulei
    bad = client.put(f"{url}/reports/{rid}/cells", json={"edits": [{"sheet": name, "r": r, "c": c, "v": "abc"}]}, headers=h)
    assert bad.status_code == 422 and name in bad.json()["detail"]

    # o celulă de text fără legătură cu plățile: corectură de mână, rămâne la descărcare
    name2, r2, c2, x2 = _find(p["sheets"], lambda x: isinstance(x.get("v"), str) and x["v"].startswith("Proiectul"))
    p = client.put(f"{url}/reports/{rid}/cells", json={"edits": [{"sheet": name2, "r": r2, "c": c2, "v": "Proiectul: corectat"}]},
                   headers=h).json()  # fmt: skip
    cell = p["sheets"][[s["name"] for s in p["sheets"]].index(name2)]["rows"][r2 - 1][c2 - 1]
    assert cell["v"] == "Proiectul: corectat" and cell["o"]
    wb = openpyxl.load_workbook(io.BytesIO(client.get(f"{url}/reports/{rid}/export", headers=h).content))
    assert wb[name2].cell(r2, c2).value == "Proiectul: corectat"
    # o plată nouă mută rândurile — corectura rămâne pe rândul ei
    client.post(f"{url}/reports/{rid}/rows", json={"budget_line_id": by["7.1.1"], "pay_date": "2026-02-11", "description": "Pixuri",
                                                    "amount_mdl": "50"}, headers=h)  # fmt: skip
    p = client.get(f"{url}/reports/{rid}/preview", headers=h).json()
    assert _find(p["sheets"], lambda x: x.get("v") == "Proiectul: corectat")[3]["o"]
    # înapoi cum o face programul
    name3, r3, c3, _ = _find(p["sheets"], lambda x: x.get("v") == "Proiectul: corectat")
    p = client.put(f"{url}/reports/{rid}/cells", json={"edits": [{"sheet": name3, "r": r3, "c": c3, "revert": True}]}, headers=h).json()
    assert _find(p["sheets"], lambda x: isinstance(x.get("v"), str) and x["v"].startswith("Proiectul"))[3]["v"] != "Proiectul: corectat"

    # raportul trimis nu se schimbă din foaie decât deblocat
    client.patch(f"{url}/reports/{rid}", json={"status": "sent"}, headers=h)
    e = {"edits": [{"sheet": name, "r": r, "c": c, "v": "1700"}]}
    assert client.put(f"{url}/reports/{rid}/cells", json=e, headers=h).status_code == 409
    assert client.put(f"{url}/reports/{rid}/cells", json={**e, "unlock": True}, headers=h).status_code == 200


def test_foaia_google(api, db, monkeypatch):  # noqa: F811
    from app.storage import service as st
    from app.storage.fake import InMemoryStorage
    from app.storage.models import StorageConnection

    client, h, org, *_ = api
    url = f"{base(org)}/donor"
    gid = _budget(client, h, url)
    rep = client.post(f"{url}/grants/{gid}/reports", json={"period_start": "2026-02-01", "period_end": "2026-04-30"}, headers=h).json()
    rid = rep["report"]["id"]
    by = {s["code"]: s["id"] for s in rep["summary"]}
    client.post(f"{url}/reports/{rid}/rows", json={"budget_line_id": by["7.1.1"], "pay_date": "2026-02-10", "description": "Hârtie",
                                                    "amount_mdl": "1500"}, headers=h)  # fmt: skip
    assert client.post(f"{url}/reports/{rid}/gsheet", json={}, headers=h).status_code == 409  # fără Drive legat
    mem = InMemoryStorage()
    monkeypatch.setattr(st, "_factory_override", lambda conn: mem)
    db.add(StorageConnection(organization_id=org.id, provider="google_drive", name="Drive", auth_mode="oauth", is_active=True))
    db.flush()
    gs = client.post(f"{url}/reports/{rid}/gsheet", json={}, headers=h).json()
    assert gs["url"].endswith("/edit") and mem.calls == ["to_sheet"]
    assert client.post(f"{url}/reports/{rid}/gsheet", json={}, headers=h).json()["id"] == gs["id"]  # aceeași foaie
    assert client.get(f"{url}/reports/{rid}/gsheet/changes", headers=h).json()["changes"] == []
    # cineva schimbă în Google suma plății și un text
    p = client.get(f"{url}/reports/{rid}/preview", headers=h).json()
    name, r, c, _ = _find(p["sheets"], lambda x: x.get("s", "").endswith(":amount_mdl"))
    name2, r2, c2, _ = _find(p["sheets"], lambda x: isinstance(x.get("v"), str) and x["v"].startswith("Proiectul"))
    wb = openpyxl.load_workbook(io.BytesIO(mem.files[gs["id"]][1]))
    wb[name].cell(r, c).value = 1700
    wb[name2].cell(r2, c2).value = "Proiectul: din Google"
    out = io.BytesIO()
    wb.save(out)
    mem.files[gs["id"]] = (mem.files[gs["id"]][0], out.getvalue())
    ch = client.get(f"{url}/reports/{rid}/gsheet/changes", headers=h).json()["changes"]
    assert {(x["kind"], x["after"]) for x in ch} == {("plata", "1700"), ("corectura", "Proiectul: din Google")}
    client.post(f"{url}/reports/{rid}/gsheet/apply", json={"edits": [{"sheet": x["sheet"], "r": x["r"], "c": x["c"], "v": x["after"]} for x in ch]},
                headers=h)  # fmt: skip
    assert mem.calls == ["to_sheet", "replace_sheet"]
    assert client.get(f"{url}/reports/{rid}/gsheet/changes", headers=h).json()["changes"] == []
    row = next(x for x in client.get(f"{url}/reports/{rid}", headers=h).json()["rows"] if x["description"] == "Hârtie")
    assert row["amount_mdl"] == "1700.00"
