"""Formulele contabile corectate de mână pe factura primită: aceeași previzualizare și înregistrare, se păstrează la
reînregistrare, nu se mai aplică după ce rândul facturii se schimbă, conturi doar din organizație, fișa MF rămâne."""

from decimal import Decimal

from sqlalchemy import select

from app.core.enums import LineKind
from app.fixed_assets.models import FixedAsset
from app.posting.models import EntryLine
from tests.conftest import auth_headers, make_accounts, make_org, make_user
from tests.test_invoice_payment import entries, make_invoice, ong  # noqa: F401


def _setup(db, ong):  # noqa: F811
    user, org, acc, _, bl, supplier, _ = ong
    make_accounts(db, org, "713", "121.3")
    doc = make_invoice(db, org, supplier, [
        dict(description="Hârtie A4", amount=Decimal(570), line_kind=LineKind.material, budget_line_id=bl["4.2"].id),
        dict(description="Laptop", amount=Decimal(15000), line_kind=LineKind.fixed_asset, budget_line_id=bl["2.1"].id,
             put_into_use=False),
    ])  # fmt: skip
    return user, org, doc, auth_headers(user), f"/organizations/{org.id}/invoices/{doc.id}"


def test_formula_corectata_apare_la_fel_in_previzualizare_si_in_inregistrare(client, db, ong):  # noqa: F811
    user, org, doc, h, url = _setup(db, ong)
    rows = client.post(f"{url}/preview", headers=h).json()
    paper = next(r for r in rows if r["description"] == "Hârtie A4" and r["debit_account"] == "211")
    assert paper["key"] and paper["manual"] is False
    r = client.put(f"{url}/manual-entries", json={"rows": [{"key": paper["key"], "dt": "713", "text": "Rechizite"}]}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json() == {"manual": True, "applied": 1, "stale": 0}
    rows = client.post(f"{url}/preview", headers=h).json()
    fixed = next(r for r in rows if r["key"] == paper["key"])
    assert fixed["debit_account"] == "713" and fixed["manual"] and fixed["description"] == "Rechizite"
    assert not any(a.startswith("Material") for a in fixed["debit_analytics"])  # 211 → 713: fără material

    assert client.post(f"{url}/post", headers=h).status_code == 200
    posted = entries(db, doc)
    assert ("713", "521", Decimal("570.00")) in posted and ("121.3", "521", Decimal("15000.00")) in posted
    assert db.scalar(select(FixedAsset).where(FixedAsset.document_id == doc.id)) is not None  # fișa MF rămâne
    # înregistrată: nu se mai corectează; după anulare + reînregistrare corectarea rămâne
    assert client.put(f"{url}/manual-entries", json={"rows": None}, headers=h).status_code == 409
    assert client.post(f"{url}/unpost", headers=h).status_code == 204
    assert client.post(f"{url}/post", headers=h).status_code == 200
    assert ("713", "521", Decimal("570.00")) in entries(db, doc)
    line = db.scalar(select(EntryLine).where(EntryLine.document_id == doc.id, EntryLine.description == "Rechizite"))
    assert line is not None


def test_corectarea_nu_se_mai_aplica_dupa_schimbarea_randului(client, db, ong):  # noqa: F811
    user, org, doc, h, url = _setup(db, ong)
    rows = client.post(f"{url}/preview", headers=h).json()
    credit = next(r for r in rows if r["description"] == "Hârtie A4" and r["credit_account"] == "521")
    assert client.put(f"{url}/manual-entries", json={"rows": [{"key": credit["key"], "kt": "713"}]}, headers=h).status_code == 200
    assert next(r for r in client.post(f"{url}/preview", headers=h).json() if r["key"] == credit["key"])["credit_account"] == "713"
    doc_line = next(ln for ln in db.get(type(doc), doc.id) and _lines(db, doc) if ln.description == "Hârtie A4")
    doc_line.amount = Decimal(600)
    db.flush()
    assert client.get(f"{url}/manual-entries", headers=h).json()["stale"] == 1
    assert next(r for r in client.post(f"{url}/preview", headers=h).json() if r["key"] == credit["key"])["credit_account"] == "521"
    # revenire la reguli
    assert client.put(f"{url}/manual-entries", json={"rows": None}, headers=h).json()["manual"] is False


def _lines(db, doc):
    from app.documents.models import Invoice

    return db.scalar(select(Invoice).where(Invoice.document_id == doc.id)).lines


def test_conturi_doar_din_organizatie_si_mf_nedat_in_exploatare(client, db, ong):  # noqa: F811
    user, org, doc, h, url = _setup(db, ong)
    other = make_org(db, make_user(db, "altul@exemplu.md"), "AO Beta")
    make_accounts(db, other, "999")
    rows = client.post(f"{url}/preview", headers=h).json()
    paper = next(r for r in rows if r["description"] == "Hârtie A4")
    r = client.put(f"{url}/manual-entries", json={"rows": [{"key": paper["key"], "dt": "999"}]}, headers=h)
    assert r.status_code == 422 and "999" in r.json()["detail"]
    mf = next(r for r in rows if r["debit_account"] == "121.3")
    r = client.put(f"{url}/manual-entries", json={"rows": [{"key": mf["key"], "dt": "123"}]}, headers=h)
    assert r.status_code == 422 and "dat în exploatare acum" in r.json()["detail"]


def test_corectarea_dupa_inregistrare_la_orice_document(client, db, ong):  # noqa: F811
    user, org, doc, h, url = _setup(db, ong)
    assert client.post(f"{url}/post", headers=h).status_code == 200
    base = f"/organizations/{org.id}"
    rows = client.get(f"{base}/documents/{doc.id}/entries", headers=h).json()
    lines = [{"debit": "713" if r["description"] == "Hârtie A4" and r["amount"] == "570.00" and i == 0 else _code(db, r["debit_account_id"]),
              "credit": _code(db, r["credit_account_id"]), "amount": r["amount"], "description": r["description"],
              "source_id": r["id"]} for i, r in enumerate(rows)]  # fmt: skip
    lines.append({"debit": "713", "credit": "521", "amount": "10.00", "description": "Rând adăugat de mână"})
    r = client.put(f"{base}/documents/{doc.id}/entries", json={"lines": lines}, headers=h)
    assert r.status_code == 200, r.text
    out = r.json()
    assert len(out) == len(rows) + 1 and all(x["manual"] for x in out) and out[-1]["amount"] == "10.00"
    assert all(x["budget_line_id"] == y["budget_line_id"] for x, y in zip(out, rows))  # proiectul rămâne
    bad = [{**lines[0], "debit": "999999"}]
    assert client.put(f"{base}/documents/{doc.id}/entries", json={"lines": bad}, headers=h).status_code == 422
    # reînregistrat din ecranul facturii: formulele se refac după reguli
    assert client.post(f"{url}/post", headers=h).status_code == 200
    again = client.get(f"{base}/documents/{doc.id}/entries", headers=h).json()
    assert len(again) == len(rows) and not any(x["manual"] for x in again)


def _code(db, acc_id):
    from app.catalogs.models import Account

    return db.get(Account, acc_id).code
