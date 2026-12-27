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


def _form_report(client, h, url):
    """Formularul finanțatorului (inventat): raportul 1 preluat din fișier, raportul 2 în lucru cu două plăți."""
    import base64

    from tests.test_rapoarte_depuse import form_xlsx

    gid = _budget(client, h, url)
    file = {"file_name": "formular.xlsx", "content_base64": base64.b64encode(form_xlsx()).decode()}
    rep = client.post(f"{url}/grants/{gid}/reports/import/parse", json=file, headers=h).json()["reports"][0]
    body = {"file": file, "reports": [{**{k: rep[k] for k in ("number", "period_start", "period_end", "report_date", "advances")},
                                       "rows": [{k: x[k] for k in ("budget_line_id", "pay_date", "pay_doc", "docs_text", "payee", "description",
                                                                   "amount_mdl", "rate", "tranche_no")} for x in rep["rows"]]}]}  # fmt: skip
    assert client.post(f"{url}/grants/{gid}/reports/import/apply", json=body, headers=h).status_code == 200
    v = client.post(f"{url}/grants/{gid}/reports", json={"period_start": "2026-05-01", "period_end": "2026-08-31", "report_date": "2026-09-07"},
                    headers=h).json()  # fmt: skip
    rid = v["report"]["id"]
    by = {s["code"]: s["id"] for s in v["summary"]}
    for desc, day, amount in (("Chirie A", "2026-06-10", "300"), ("Chirie B", "2026-06-20", "200")):
        client.post(f"{url}/reports/{rid}/rows", json={"budget_line_id": by["7.1.1"], "pay_date": day, "pay_doc": "T", "payee": "Furnizor",
                                                        "description": desc, "amount_mdl": amount}, headers=h)  # fmt: skip
    client.post(f"{url}/reports/{rid}/regenerate", headers=h)
    return gid, rid, by


def _rows_by_desc(client, h, url, rid):
    return {x["description"]: x for x in client.get(f"{url}/reports/{rid}", headers=h).json()["rows"] if not x["excluded"]}


def _cell_of(p, sid):
    return _find(p["sheets"], lambda x: x.get("s") == sid)


def test_foaia_in_formularul_finantatorului(api, db):  # noqa: F811
    client, h, org, *_ = api
    url = f"{base(org)}/donor"
    gid, rid, by = _form_report(client, h, url)
    rows = _rows_by_desc(client, h, url, rid)
    a, b = rows["Chirie A"], rows["Chirie B"]
    p = client.get(f"{url}/reports/{rid}/preview", headers=h).json()
    # data plății A mutată după B (rândul ei se mută în foaie), apoi „Anulează”: se întoarce plata A, nu ce e acum pe rândul acela
    name, r, c, _ = _cell_of(p, f"row:{a['id']}:pay_date")
    res = client.put(f"{url}/reports/{rid}/cells", json={"edits": [{"sheet": name, "r": r, "c": c, "v": "25.06.2026",
                                                                     "s": f"row:{a['id']}:pay_date"}]}, headers=h).json()  # fmt: skip
    assert _cell_of(res, f"row:{a['id']}:pay_date")[1] != r  # rândul plății s-a mutat
    client.put(f"{url}/reports/{rid}/cells", json={"restore": res["undo"]}, headers=h)
    rows = _rows_by_desc(client, h, url, rid)
    assert rows["Chirie A"]["pay_date"] == "2026-06-10" and rows["Chirie B"]["pay_date"] == "2026-06-20"

    # cursul scris în foaie, „Anulează”: plata urmează din nou tranșa (și când i se schimbă cursul)
    p = client.get(f"{url}/reports/{rid}/preview", headers=h).json()
    name, r, c, _ = _cell_of(p, f"row:{a['id']}:rate")
    res = client.put(f"{url}/reports/{rid}/cells", json={"edits": [{"sheet": name, "r": r, "c": c, "v": "19,5", "s": f"row:{a['id']}:rate"}]},
                     headers=h).json()  # fmt: skip
    assert _rows_by_desc(client, h, url, rid)["Chirie A"]["rate"] == "19.5000"
    client.put(f"{url}/reports/{rid}/cells", json={"restore": res["undo"]}, headers=h)
    ra = _rows_by_desc(client, h, url, rid)["Chirie A"]
    assert ra["rate_mode"] is None and ra["rate"] == "20.0000"
    t1 = client.get(f"{url}/grants/{gid}/tranches", headers=h).json()["tranches"][0]["id"]
    client.put(f"{url}/tranches/{t1}", json={"exchange_rate": "21"}, headers=h)
    assert _rows_by_desc(client, h, url, rid)["Chirie A"]["rate"] == "21.0000"

    # corectura pe celula EUR a plății B rămâne pe plata B când se adaugă o plată mai devreme
    p = client.get(f"{url}/reports/{rid}/preview", headers=h).json()
    name, r, c, _ = _cell_of(p, f"row:{b['id']}:amount_mdl")
    eur_c = c + 1
    client.put(f"{url}/reports/{rid}/cells", json={"edits": [{"sheet": name, "r": r, "c": eur_c, "v": "9,99"}]}, headers=h)
    client.post(f"{url}/reports/{rid}/rows", json={"budget_line_id": by["7.1.1"], "pay_date": "2026-05-05", "pay_doc": "T0", "payee": "Furnizor",
                                                    "description": "Chirie 0", "amount_mdl": "100"}, headers=h)  # fmt: skip
    p = client.get(f"{url}/reports/{rid}/preview", headers=h).json()
    name2, r2, c2, _ = _cell_of(p, f"row:{b['id']}:amount_mdl")
    assert r2 == r + 1
    sh = p["sheets"][[s["name"] for s in p["sheets"]].index(name2)]
    assert sh["rows"][r2 - 1][eur_c - 1]["v"] == 9.99 and sh["rows"][r2 - 1][eur_c - 1]["o"]
    assert not (sh["rows"][r - 1][eur_c - 1] or {}).get("o")

    # raportul trimis: o corectură deblocată nu recalculează celelalte plăți
    client.patch(f"{url}/reports/{rid}", json={"status": "sent"}, headers=h)
    before = {k: v["rate"] for k, v in _rows_by_desc(client, h, url, rid).items()}
    name, r, c, _ = _cell_of(p, f"row:{a['id']}:amount_mdl")
    client.put(f"{url}/reports/{rid}/cells", json={"edits": [{"sheet": name, "r": r, "c": c, "v": "350", "s": f"row:{a['id']}:amount_mdl"}],
                                                   "unlock": True}, headers=h)  # fmt: skip
    after = _rows_by_desc(client, h, url, rid)
    assert after["Chirie A"]["amount_mdl"] == "350.00" and {k: v["rate"] for k, v in after.items()} == before


def test_google_dupa_plata_noua(api, db, monkeypatch):  # noqa: F811
    from app.storage import service as st
    from app.storage.fake import InMemoryStorage
    from app.storage.models import StorageConnection

    client, h, org, *_ = api
    url = f"{base(org)}/donor"
    gid, rid, by = _form_report(client, h, url)
    mem = InMemoryStorage()
    monkeypatch.setattr(st, "_factory_override", lambda conn: mem)
    db.add(StorageConnection(organization_id=org.id, provider="google_drive", name="Drive", auth_mode="oauth", is_active=True))
    db.flush()
    gs = client.post(f"{url}/reports/{rid}/gsheet", json={}, headers=h).json()
    b = _rows_by_desc(client, h, url, rid)["Chirie B"]
    p = client.get(f"{url}/reports/{rid}/preview", headers=h).json()
    name, r, c, _ = _cell_of(p, f"row:{b['id']}:amount_mdl")
    # în Google: suma plății B și o notă sub ea; între timp în program se adaugă o plată mai devreme
    wb = openpyxl.load_workbook(io.BytesIO(mem.files[gs["id"]][1]))
    wb[name].cell(r, c).value = 222
    wb[name].cell(r, c + 4).value = "notă"
    out = io.BytesIO()
    wb.save(out)
    mem.files[gs["id"]] = (mem.files[gs["id"]][0], out.getvalue())
    client.post(f"{url}/reports/{rid}/rows", json={"budget_line_id": by["7.1.1"], "pay_date": "2026-05-05", "pay_doc": "T0", "payee": "Furnizor",
                                                    "description": "Chirie 0", "amount_mdl": "100"}, headers=h)  # fmt: skip
    ch = client.get(f"{url}/reports/{rid}/gsheet/changes", headers=h).json()
    assert not ch["shifted"] and {x["kind"] for x in ch["changes"]} == {"plata", "corectura"}
    edits = [{k: x[k] for k in ("sheet", "r", "c", "s", "anchor")} | {"v": x["after"]} for x in ch["changes"]]
    client.post(f"{url}/reports/{rid}/gsheet/apply", json={"edits": edits}, headers=h)
    rows = _rows_by_desc(client, h, url, rid)
    assert rows["Chirie B"]["amount_mdl"] == "222.00" and rows["Chirie 0"]["amount_mdl"] == "100.00" and rows["Chirie A"]["amount_mdl"] == "300.00"
    p = client.get(f"{url}/reports/{rid}/preview", headers=h).json()
    name2, r2, c2, _ = _cell_of(p, f"row:{b['id']}:amount_mdl")
    assert p["sheets"][[s["name"] for s in p["sheets"]].index(name2)]["rows"][r2 - 1][c2 + 3]["v"] == "notă"
    assert client.get(f"{url}/reports/{rid}/gsheet/changes", headers=h).json()["changes"] == []
    # în Google s-a inserat un rând: foaia nu se compară (totul ar părea schimbat)
    wb = openpyxl.load_workbook(io.BytesIO(mem.files[gs["id"]][1]))
    wb[name2].insert_rows(3, 1)
    out = io.BytesIO()
    wb.save(out)
    mem.files[gs["id"]] = (mem.files[gs["id"]][0], out.getvalue())
    assert name2 in client.get(f"{url}/reports/{rid}/gsheet/changes", headers=h).json()["shifted"]


def test_greseli_de_formula_in_formular():
    from app.donor_reports.sheet import form_checks

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "#1Raport"
    for r in range(5, 10):
        ws.cell(r, 7).value, ws.cell(r, 8).value = 10, 1
    ws["G10"], ws["H10"] = "=SUM(G5:G8)", "=SUM(H5:H9)"  # H adună un rând în plus
    ws["F12"], ws["G12"] = "=SUM(F5:F9)", "=SUM(G5:G9)"  # la fel: în regulă
    for r in (20, 21, 22):
        ws.cell(r, 9).value = f"=F{r}+G{r}-H{r}"
    ws["I21"] = 55  # sold scris de mână între formule
    ws["A30"], ws["B30"] = "='#2'!G5", "='#2'!H5"
    notes = form_checks(wb)
    assert any("G10 și H10" in n and "5,8" in n for n in notes) and any("I21" in n for n in notes)
    assert len(notes) == 2


def test_acelasi_document_la_doua_plati(api, db):  # noqa: F811
    client, h, org, *_ = api
    url = f"{base(org)}/donor"
    gid = _budget(client, h, url)
    rep = client.post(f"{url}/grants/{gid}/reports", json={"period_start": "2026-02-01", "period_end": "2026-04-30"}, headers=h).json()
    rid = rep["report"]["id"]
    by = {s["code"]: s["id"] for s in rep["summary"]}
    for day, doc in (("2026-02-10", "Factura ABC 1234567 din 01.02.2026"), ("2026-03-10", "Factura nr. ABC1234567"), ("2026-03-11", "Contract 5")):
        client.post(f"{url}/reports/{rid}/rows", json={"budget_line_id": by["7.1.4"], "pay_date": day, "docs_text": doc, "description": doc,
                                                        "amount_mdl": "10"}, headers=h)  # fmt: skip
    rows = {x["docs_text"]: x for x in client.get(f"{url}/reports/{rid}", headers=h).json()["rows"]}
    assert any(f["field"] == "dup" and "10.03.2026" in f["msg"] for f in rows["Factura ABC 1234567 din 01.02.2026"]["flags"])
    assert any(f["field"] == "dup" for f in rows["Factura nr. ABC1234567"]["flags"])
    assert not any(f["field"] == "dup" for f in rows["Contract 5"]["flags"])
