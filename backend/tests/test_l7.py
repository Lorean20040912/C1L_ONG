"""Lotul L7: rapoarte standard cu setări, decriptare, variante, TVA, obligații, panou, PDF."""

from datetime import UTC, date, datetime
from decimal import Decimal

from app.catalogs.models import Counterparty
from app.core.enums import DocumentStatus, DocumentType, EntityType, SubcontoType
from app.documents.models import Document, Invoice, InvoiceLine
from app.posting.engine import AnalyticsInput, LineInput, post_document
from tests.conftest import auth_headers, make_accounts, make_org, make_user


def _setup(db, email="l7@exemplu.md"):
    user = make_user(db, email)
    org = make_org(db, user, "AO L7")
    return user, org, auth_headers(user)


def _post(db, org, user, acc, d, a, b, s, number="OM", **kw):
    analytics = kw.pop("analytics", [])
    doc = Document(organization_id=org.id, type=DocumentType.other, doc_number=number, doc_date=d)
    db.add(doc)
    db.flush()
    line = LineInput(debit_account_id=acc[a].id, credit_account_id=acc[b].id, amount=Decimal(s), analytics=analytics, **kw)
    post_document(db, organization_id=org.id, document_id=doc.id, lines=[line], user_id=user.id)
    return doc


def _cp(db, org, name="SRL Client", idno="1002600000009"):
    cp = Counterparty(organization_id=org.id, name=name, idno=idno)
    db.add(cp)
    db.flush()
    return cp


def _get(client, org, h, path, **params):
    return client.get(f"/organizations/{org.id}/rpt/{path}", params=params, headers=h)


P = {"date_from": "2026-01-01", "date_to": "2026-12-31"}


def test_osv_grupare_decriptare_si_control(client, db):
    user, org, h = _setup(db)
    acc = make_accounts(db, org, "211", "211.1", "521", "713")
    _post(db, org, user, acc, date(2026, 1, 10), "211", "521", "700")
    _post(db, org, user, acc, date(2026, 2, 10), "211.1", "521", "300")
    r = _get(client, org, h, "osv", **P, group="full")
    assert r.status_code == 200
    body = r.json()
    codes = [row["cells"]["code"] for row in body["rows"]]
    assert codes == ["211", "211.1", "521"]
    assert all(c["ok"] for c in body["checks"])
    assert body["rows"][0]["drill"]["kind"] == "account-card"
    # grupare pe cont sintetic: 211 + 211.1 într-un rând, drill spre raport detaliat
    g = _get(client, org, h, "osv", **P, group="3").json()
    row = next(x for x in g["rows"] if x["cells"]["code"] == "211")
    assert Decimal(row["cells"]["td"]) == 1000 and row["drill"]["kind"] == "report"
    assert _get(client, org, h, "osv", **P, group="1").json()["rows"][0]["cells"]["code"] == "2"
    assert _get(client, org, h, "osv", **P, group="9").status_code == 422
    assert _get(client, org, h, "osv", **P, indicator="currency").status_code == 422  # valuta lipsește


def test_osv_valuta(client, db):
    user, org, h = _setup(db)
    acc = make_accounts(db, org, "243", "537")
    _post(db, org, user, acc, date(2026, 3, 1), "243", "537", "1980", currency="EUR", currency_amount=Decimal("100"))
    r = _get(client, org, h, "osv", **P, currency="EUR", indicator="currency").json()
    row = next(x for x in r["rows"] if x["cells"]["code"] == "243")
    assert Decimal(row["cells"]["td"]) == 100
    lei = _get(client, org, h, "osv", **P, currency="EUR").json()
    assert Decimal(next(x for x in lei["rows"] if x["cells"]["code"] == "243")["cells"]["td"]) == 1980


def test_analitica_si_extras_pe_subconto(client, db):
    user, org, h = _setup(db)
    acc = make_accounts(db, org, "221", "713", "242")
    cp1, cp2 = _cp(db, org, "SRL Alfa", "1002600000001"), _cp(db, org, "SRL Beta", "1002600000002")
    an = lambda cp: [AnalyticsInput("D", SubcontoType.counterparty, cp.id)]  # noqa: E731
    _post(db, org, user, acc, date(2026, 1, 5), "221", "713", "500", number="V-1", analytics=an(cp1))
    _post(db, org, user, acc, date(2026, 2, 5), "221", "713", "200", number="V-2", analytics=an(cp2))
    d = _post(db, org, user, acc, date(2026, 3, 5), "242", "221", "300", number="I-1",
              analytics=[AnalyticsInput("K", SubcontoType.counterparty, cp1.id)])  # fmt: skip
    r = _get(client, org, h, "osv-analytics", **P, account_id=str(acc["221"].id), subconto_type="counterparty").json()
    names = {x["cells"]["subconto"]: x for x in r["rows"] if x["level"] == 1}
    alfa = next(v for k, v in names.items() if "Alfa" in k)
    assert Decimal(alfa["cells"]["td"]) == 500 and Decimal(alfa["cells"]["tc"]) == 300 and Decimal(alfa["cells"]["cd"]) == 200
    assert alfa["drill"]["code"] == "subconto-statement"
    # extras pe subconto (prin drill): sold curent și document
    s = _get(client, org, h, "subconto-statement", **alfa["drill"]["params"]).json()
    moves = [x for x in s["rows"] if x["drill"]]
    assert len(moves) == 2 and moves[0]["drill"]["kind"] == "document"
    assert Decimal(moves[-1]["cells"]["balance"]) == 200
    assert moves[-1]["drill"]["document_id"] == str(d.id)
    # căutare după denumire
    by_name = _get(client, org, h, "subconto-statement", **P, subconto_type="counterparty", q="Beta").json()
    assert Decimal(by_name["totals"]["debit"]) == 200
    assert _get(client, org, h, "subconto-statement", **P, subconto_type="counterparty").status_code == 422
    assert _get(client, org, h, "subconto-statement", **P, subconto_type="nu").status_code == 422


def test_jurnal_ordin_si_jurnal_documente(client, db):
    user, org, h = _setup(db)
    acc = make_accounts(db, org, "242", "521", "713")
    _post(db, org, user, acc, date(2026, 1, 10), "242", "713", "1000", number="A")
    _post(db, org, user, acc, date(2026, 2, 10), "521", "242", "400", number="B")
    j = _get(client, org, h, "journal-order", **P, account_id=str(acc["242"].id)).json()
    totals = {r["cells"]["dir"]: Decimal(r["cells"]["total"]) for r in j["rows"] if r["subtotal"]}
    assert totals == {"Total Dt": 1000, "Total Kt": 400}
    assert _get(client, org, h, "journal-order", **P).status_code == 422
    assert _get(client, org, h, "journal-order", date_from="2020-01-01", date_to="2026-12-31", account_id=str(acc["242"].id)).status_code == 422
    dj = _get(client, org, h, "document-journal", **P).json()
    assert [r["cells"]["number"] for r in dj["rows"]] == ["A", "B"] and Decimal(dj["totals"]["entries"]) == 1400
    assert dj["rows"][0]["drill"]["kind"] == "document"
    assert len(_get(client, org, h, "document-journal", **P, q="B").json()["rows"]) == 1
    assert _get(client, org, h, "document-journal", **P, doc_type="zzz").status_code == 422


def test_cartea_achizitii_decont_si_exporturi(client, db):
    user, org, h = _setup(db)
    cp = _cp(db, org, "SRL Furnizor", "1002600000005")
    doc = Document(organization_id=org.id, type=DocumentType.invoice, doc_number="F-1", doc_date=date(2026, 3, 10), counterparty_id=cp.id, status=DocumentStatus.validated)
    db.add(doc)
    db.flush()
    inv = Invoice(document_id=doc.id)
    db.add(inv)
    db.flush()
    db.add(InvoiceLine(invoice_id=inv.id, description="x", amount=Decimal("1000"), vat_rate=Decimal("20"), position=0))
    db.flush()
    pur = _get(client, org, h, "vat-purchases", **P).json()
    assert Decimal(pur["totals"]["vat"]) == 200 and pur["rows"][0]["drill"]["document_id"] == str(doc.id)
    assert _get(client, org, h, "vat-sales", **P).json()["rows"] == []
    ret = _get(client, org, h, "vat-return", **P).json()
    assert any("recupera" in r["cells"]["item"] for r in ret["rows"])
    for code in ("osv", "vat-purchases", "vat-return", "vat", "document-journal"):
        x = client.get(f"/organizations/{org.id}/rpt/{code}.xlsx", params=P, headers=h)
        p = client.get(f"/organizations/{org.id}/rpt/{code}.pdf", params=P, headers=h)
        assert x.status_code == 200 and x.content[:2] == b"PK", code
        assert p.status_code == 200 and p.content[:4] == b"%PDF", code
    assert _get(client, org, h, "nu-exista").status_code == 404


def test_fisa_analiza_cartea_mare_ca_tabele(client, db):
    user, org, h = _setup(db)
    acc = make_accounts(db, org, "242", "713")
    _post(db, org, user, acc, date(2026, 1, 10), "242", "713", "900")
    q = {**P, "account_id": str(acc["242"].id)}
    card = _get(client, org, h, "account-card", **q).json()
    assert Decimal(card["totals"]["debit"]) == 900 and card["rows"][1]["drill"]["kind"] == "document"
    assert Decimal(_get(client, org, h, "account-analysis", **q).json()["totals"]["debit"]) == 900
    assert Decimal(_get(client, org, h, "general-ledger", **P).json()["totals"]["debit"]) == 900
    for code in ("account-card", "account-analysis", "general-ledger"):
        assert client.get(f"/organizations/{org.id}/rpt/{code}.pdf", params=q, headers=h).content[:4] == b"%PDF"


def test_contributii(client, db):
    user, org, h = _setup(db)
    r = _get(client, org, h, "contributions", year="2026")
    assert r.status_code == 200 and r.json()["rows"] == []
    assert _get(client, org, h, "contributions", year="abc").status_code == 422


def test_variante_per_utilizator(client, db):
    user, org, h = _setup(db)
    other = make_user(db, "alt@exemplu.md")
    from app.auth.models import OrganizationMember
    from app.core.enums import UserRole

    db.add(OrganizationMember(organization_id=org.id, user_id=other.id, role=UserRole.accountant))
    db.flush()
    h2 = auth_headers(other)
    url = f"/organizations/{org.id}/saved-report-variants"
    body = {"report_code": "osv", "name": "Anual 3 cifre", "params": {"group": "3"}, "is_default": True}
    assert client.put(url, json=body, headers=h).status_code == 200
    body["params"] = {"group": "2"}
    v = client.put(url, json=body, headers=h).json()  # același nume → înlocuit
    assert v["params"] == {"group": "2"}
    assert len(client.get(url, params={"report_code": "osv"}, headers=h).json()) == 1
    assert client.get(url, headers=h2).json() == []  # per utilizator
    assert client.delete(f"{url}/{v['id']}", headers=h2).status_code == 404
    assert client.delete(f"{url}/{v['id']}", headers=h).status_code == 204
    assert client.put(url, json={**body, "name": "  "}, headers=h).status_code == 422


def test_obligatii_si_marcaj(client, db):
    from datetime import datetime, timezone

    user, org, h = _setup(db)
    org.created_at = datetime(2025, 1, 1, tzinfo=timezone.utc)  # baza lucrează în program din 2025
    db.flush()
    base = f"/organizations/{org.id}/accountant"
    r = client.get(f"{base}/obligations", params={"date_from": "2026-01-01", "date_to": "2026-12-31"}, headers=h)
    assert r.status_code == 200
    assert not any(i["code"] in ("IPC21", "IRM19") for i in r.json())  # fără salariați — fără IPC21 / IRM19
    from app.models import OrganizationFeature

    db.add(OrganizationFeature(organization_id=org.id, feature_code="payroll", enabled_from=date(2025, 1, 1)))
    db.flush()
    r = client.get(f"{base}/obligations", params={"date_from": "2026-01-01", "date_to": "2026-12-31"}, headers=h)
    items = r.json()
    ipc = [i for i in items if i["code"] == "IPC21"]
    assert len(ipc) == 12 and ipc[0]["due_date"] == "2026-01-25" and ipc[0]["period_from"] == "2025-12-01"
    assert all(i["status"] in ("overdue", "due_soon", "upcoming", "done") for i in items)
    con = [i for i in items if i["code"] == "5-CON"]
    assert len(con) == 4 and con[1]["due_date"] == "2026-04-25" and con[1]["period_from"] == "2026-01-01"
    assert any(i["code"] == "TVA12" for i in items) is False  # neplătitor de TVA
    ong = client.get(f"{base}/obligations", params={"date_from": "2027-01-01", "date_to": "2027-12-31"}, headers=h).json()
    assert any(i["code"] == "ONG17" and i["due_date"] == "2027-03-25" for i in ong)
    m = {"code": "IPC21", "period_from": "2026-02-01", "note": "depus"}
    assert client.post(f"{base}/obligations/mark", json=m, headers=h).status_code == 200
    again = client.get(f"{base}/obligations", params={"date_from": "2026-01-01", "date_to": "2026-12-31"}, headers=h).json()
    assert next(i for i in again if i["key"] == "IPC21:2026-02-01")["status"] == "done"
    client.post(f"{base}/obligations/mark", json={**m, "done": False}, headers=h)
    assert next(i for i in client.get(f"{base}/obligations", params={"date_from": "2026-01-01", "date_to": "2026-12-31"}, headers=h).json() if i["key"] == "IPC21:2026-02-01")["status"] != "done"
    assert client.post(f"{base}/obligations/mark", json={**m, "code": "X"}, headers=h).status_code == 422


def test_panou_conducator(client, db):
    user, org, h = _setup(db)
    acc = make_accounts(db, org, "242", "617", "425", "537", "221", "351")
    _post(db, org, user, acc, date(2026, 1, 10), "242", "617", "1000")
    _post(db, org, user, acc, date(2026, 1, 31), "617", "351", "1000")  # închiderea lunii nu anulează venitul
    _post(db, org, user, acc, date(2026, 2, 10), "242", "425", "5000")
    _post(db, org, user, acc, date(2026, 2, 12), "537", "242", "800")
    r = client.get(f"/organizations/{org.id}/dashboard", params={"date_to": "2026-06-30"}, headers=h)
    assert r.status_code == 200
    d = r.json()
    assert Decimal(d["money_total_mdl"]) == 5200
    assert Decimal(d["income"]) == 1000 and d["series"][0]["month"] == "2026-01-01" and Decimal(d["taxes"]) == 0
    assert Decimal(d["money"][0]["balance"]) == 5200 and d["money"][0]["drill"]["kind"] == "account-card"
    assert Decimal(d["targets"][0]["spent"]) == 800 and Decimal(d["targets"][0]["received"]) == 5000


def test_previzualizare_si_pdf_raport_reglementat(client, db):
    user, org, h = _setup(db)
    r = client.post(f"/organizations/{org.id}/reports/tax-reports", json={"code": "ONG17", "period_from": "2026-01-01"}, headers=h)
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    pv = client.get(f"/organizations/{org.id}/reports/tax-reports/{rid}/preview", headers=h).json()
    assert pv["code"].startswith("tax-report:ONG17") and any("amprent" in c["label"] for c in pv["checks"]) and pv["notes"]
    pdf = client.get(f"/organizations/{org.id}/reports/tax-reports/{rid}/export.pdf", headers=h)
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    for code, params in (("rsf2", {"year": "2026"}), ("ipc21", {"year": "2026", "month": "3"})):
        assert client.get(f"/organizations/{org.id}/rpt/{code}.pdf", params=params, headers=h).content[:4] == b"%PDF", code
    assert _get(client, org, h, "rsf2", year="1").status_code == 422


def test_izolare_intre_organizatii(client, db):
    user, org, h = _setup(db)
    _u2, org2, h2 = _setup(db, "alta@exemplu.md")
    acc2 = make_accounts(db, org2, "242")
    assert _get(client, org, h2, "osv", **P).status_code == 404  # nu ești membru
    assert _get(client, org, h, "journal-order", **P, account_id=str(acc2["242"].id)).status_code == 404  # contul altei organizații
    assert _get(client, org, h, "osv", **P, grant_id="00000000-0000-0000-0000-000000000001").status_code == 404
    r = client.post(f"/organizations/{org2.id}/reports/tax-reports", json={"code": "ONG17", "period_from": "2026-01-01"}, headers=h2)
    rid = r.json()["id"]
    assert client.get(f"/organizations/{org.id}/reports/tax-reports/{rid}/preview", headers=h).status_code == 404


def test_obligatii_dupa_forma_juridica(client, db):
    from app.models import OrganizationFeature

    user = make_user(db, "ii-obl@exemplu.md")
    org = make_org(db, user, "ÎI Obl")
    org.created_at = datetime(2025, 1, 1, tzinfo=UTC)  # baza ținută de anul trecut: perioadele lui au obligații
    org.entity_type = EntityType.ii
    db.add(OrganizationFeature(organization_id=org.id, feature_code="single_entry", enabled_from=date(2025, 1, 1)))
    db.flush()
    h = auth_headers(user)
    items = client.get(f"/organizations/{org.id}/accountant/obligations", params={"date_from": "2027-01-01", "date_to": "2027-12-31"}, headers=h).json()
    codes = {i["code"] for i in items}
    assert "UNIF25" in codes and "RSF2" not in codes and "ONG17" not in codes and "IPC21" not in codes


def test_xlsx_titlu_cu_caractere_interzise_in_foaie():
    """Titlul raportului poate conține „/” (ex. CNAS/CNAM): foaia Excel se generează totuși."""
    import io

    from openpyxl import load_workbook

    from app.l7.tabular import Col, Table, to_xlsx

    t = Table(code="x", title="Contribuții CNAS/CNAM: [test]?", columns=[Col(key="a", label="A")])
    wb = load_workbook(io.BytesIO(to_xlsx(t)))
    assert "/" not in wb.active.title and len(wb.active.title) <= 31


def test_baza_noua_fara_restante_dinainte_de_creare(client, db):
    """O bază creată azi, fără documente, nu are termene pentru perioadele încheiate înainte de creare."""
    from app.models import OrganizationFeature

    user, org, h = _setup(db)
    db.add(OrganizationFeature(organization_id=org.id, feature_code="payroll", enabled_from=date(2025, 1, 1)))
    db.flush()
    created = org.created_at.date()
    items = client.get(f"/organizations/{org.id}/accountant/obligations", params={"date_from": "2026-01-01", "date_to": "2027-12-31"},
                       headers=h).json()  # fmt: skip
    assert items and all(date.fromisoformat(i["period_to"]) >= created for i in items if i["kind"] != "task")
