"""Contract de prestări servicii → act → plată cu impozitul reținut (cod PL, IPC21 rândul 31) și conversia
contractului civil calculat ca salariu pe calea „plată pentru servicii” (previzualizare, apoi aplicare)."""

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.core.enums import ContractType
from app.documents.models import Document, PaymentOrder, PaymentOrderLine
from app.payroll.models import (
    Contract,
    IndividualPayment,
    PayrollEntry,
    PayrollInput,
    PayrollPeriod,
)
from tests.conftest import auth_headers
from tests.test_payroll import (  # noqa: F401 — fixture-ul comun
    contract,
    ong,
    person,
    pick,
)


def base(org) -> str:
    return f"/organizations/{org.id}"


def pl_row(client, h, org, y, m):
    report = client.get(f"{base(org)}/reports/ipc21/{y}/{m}", headers=h).json()
    return next(x for x in report["table1"] if x["code"] == "PL")


def test_contract_nou_cu_alegerea_caii_act_si_plata(client, db, ong):  # noqa: F811
    user, org, acc, grants, lines, bank = ong
    h = auth_headers(user)
    p = person(db, org, "Prestator Fictiv", "2099000000017")
    body = {"person_id": str(p.id), "number": "PS-1", "start_date": "2026-10-01", "amount": "3000",
            "budget_line_id": str(lines["chirie"].id)}  # fmt: skip
    assert client.post(f"{base(org)}/service-contracts", json=body, headers=h).status_code == 422  # calea e obligatorie
    r = client.post(f"{base(org)}/service-contracts", json={**body, "mode": "services"}, headers=h)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["mode"] == "services" and c["services_from"] == "2026-10-01"
    act = {"doc_number": "ACT-10", "act_date": "2026-10-31", "amount": "3000", "payment_date": "2026-11-05"}
    r = client.post(f"{base(org)}/service-contracts/{c['contract_id']}/acts", json=act, headers=h)
    assert r.status_code == 201, r.text
    a = r.json()["acts"][0]
    assert (a["gross"], a["income_tax"], a["net"], a["is_posted"]) == ("3000.00", "0.00", "3000.00", True)  # titular de patentă
    assert Decimal(pl_row(client, h, org, 2026, 10)["c4"] or 0) == 0  # nu intră în IPC21
    # salariile lunii nu mai iau contractul (chiar dacă i s-ar pune o sumă de act)
    pick(db, db.get(Contract, c["contract_id"]), amount="3000", months=[(2026, 10)])
    prev = client.post(f"{base(org)}/month-close/2026/10/steps/payroll/preview", headers=h).json()
    assert Decimal(prev["total"]) == 0
    # plata sumei nete: Bancă → „Plată către persoană fizică” (Dt 544 — Kt 242)
    doc = {"kind": "bank_payment", "operation": "individual_payment", "doc_date": "2026-11-05", "amount": "2640", "bank_account_id": str(bank.id),
           "person_id": str(p.id), "purpose": "Plata serviciilor ACT-10"}  # fmt: skip
    r = client.post(f"{base(org)}/treasury/docs", json=doc, headers=h)
    assert r.status_code == 201, r.text
    prev = client.post(f"{base(org)}/treasury/docs/{r.json()['document_id']}/preview", headers=h).json()
    assert [(x["debit_account"], x["credit_account"], x["amount"]) for x in prev] == [("544", "242", "2640.00")]


def test_conversia_salariu_in_plata_pentru_servicii(client, db, ong):  # noqa: F811
    user, org, acc, grants, lines, bank = ong
    h = auth_headers(user)
    p = person(db, org, "Prestator Doi", "2099000000025")
    c = contract(db, p, kind=ContractType.civil, gross="2000", main=False, funding=[(grants["sor"], lines["chirie"], "100")],
                 start=date(2026, 9, 1))  # fmt: skip
    assert client.post(f"{base(org)}/month-close/2026/9/steps/payroll/run", headers=h).status_code == 200
    assert client.post(f"{base(org)}/month-close/2026/10/steps/payroll/run", headers=h).status_code == 200
    entry = db.scalar(select(PayrollEntry).join(PayrollPeriod).where(PayrollEntry.contract_id == c.id, PayrollPeriod.month == 10))
    assert entry is not None and entry.cnas_employer > 0
    before = pl_row(client, h, org, 2026, 11)  # salariul lunii 10 e declarat în luna plății (11)
    assert before["c4"] == "2000.00"
    # septembrie: calculat și deja în ordinul de plată → blocat
    sept = db.scalar(select(PayrollEntry).join(PayrollPeriod).where(PayrollEntry.contract_id == c.id, PayrollPeriod.month == 9))
    d = Document(organization_id=org.id, doc_number="OP-9", doc_date=date(2026, 10, 5), total_amount=sept.net)
    db.add(d)
    db.flush()
    po = PaymentOrder(document_id=d.id, direction="outgoing")
    db.add(po)
    db.flush()
    db.add(PaymentOrderLine(payment_order_id=po.id, person_id=p.id, payroll_entry_id=sept.id, amount=sept.net))
    db.flush()

    url = f"{base(org)}/service-contracts/{c.id}/convert"
    period = {"date_from": "2026-09-01", "date_to": "2026-11-30"}
    r = client.post(f"{url}/preview", json=period, headers=h)
    assert r.status_code == 200, r.text
    rows = {x["month"]: x for x in r.json()["rows"]}
    assert rows[9]["status"] == "blocked" and "ordinul" in rows[9]["reason"]
    assert rows[10]["status"] == "convert" and rows[10]["recalc_payroll"]
    assert Decimal(rows[10]["before_cnas"]) == entry.cnas_employer and rows[10]["after_income_tax"] == "0"
    assert (rows[10]["before_ipc21_month"], rows[10]["after_ipc21_month"]) == ("11.2026", "10.2026")
    assert rows[11]["status"] == "convert" and not rows[11]["recalc_payroll"]
    # previzualizarea nu schimbă nimic
    assert db.scalar(select(IndividualPayment.id).where(IndividualPayment.contract_id == c.id)) is None

    r = client.post(url, json=period, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["applied"] and len(r.json()["created"]) == 2
    db.expire_all()
    assert db.scalar(select(PayrollEntry.id).join(PayrollPeriod).where(PayrollEntry.contract_id == c.id, PayrollPeriod.month == 10)) is None
    assert db.scalar(select(PayrollEntry.id).where(PayrollEntry.id == sept.id)) is not None  # septembrie rămâne
    inp = db.scalar(select(PayrollInput).where(PayrollInput.contract_id == c.id, PayrollInput.month == 10))
    assert inp.act_amount == 0
    # IPC21: suma lunii 10 o singură dată (acum în luna 10), nu și în luna 11 ca salariu;
    # în luna 10 e și salariul lui septembrie (blocat, plătit în octombrie)
    # titularul de patentă nu intră în IPC21: în luna 10 rămâne doar salariul lui septembrie (plătit în octombrie)
    assert pl_row(client, h, org, 2026, 10)["c4"] == "2000.00"
    assert Decimal(pl_row(client, h, org, 2026, 11)["c4"] or 0) == 0
    # a doua aplicare nu dublează
    assert client.post(url, json=period, headers=h).status_code == 422
    # din octombrie pe plată pentru servicii; septembrie (blocat, dinainte) rămâne pe salarii
    assert db.get(Contract, c.id).services_from == date(2026, 10, 1)
    assert client.post(f"{base(org)}/month-close/2026/9/steps/payroll/preview", headers=h).json()["total"] == "2000.00"


def test_conversia_fixeaza_calea_si_izolare(client, db, ong):  # noqa: F811
    user, org, acc, grants, lines, bank = ong
    h = auth_headers(user)
    p = person(db, org, "Prestator Trei", "2099000000033")
    c = contract(db, p, kind=ContractType.civil, gross="1000", main=False, funding=[(grants["sor"], lines["chirie"], "100")],
                 start=date(2026, 11, 1))  # fmt: skip
    r = client.post(f"{base(org)}/service-contracts/{c.id}/convert", json={"date_from": "2026-11-01", "date_to": "2026-12-31"}, headers=h)
    assert r.status_code == 200, r.text
    assert db.get(Contract, c.id).services_from == date(2026, 11, 1)
    listed = client.get(f"{base(org)}/service-contracts", headers=h).json()
    mine = next(x for x in listed if x["contract_id"] == str(c.id))
    assert mine["mode"] == "services" and len(mine["acts"]) == 2
    # înapoi pe salarii nu se poate cât timp are acte plătite ca servicii
    assert client.put(f"{base(org)}/service-contracts/{c.id}/mode", json={"mode": "payroll"}, headers=h).status_code == 409
    from app.core.enums import UserRole
    from tests.conftest import make_org, make_user

    other = make_user(db, "alt.prestari@exemplu.md")
    make_org(db, other, "AO Alta Prestari", role=UserRole.chief_accountant)
    assert client.post(f"{base(org)}/service-contracts/{c.id}/convert/preview", json={"date_from": "2026-11-01", "date_to": "2026-11-30"},
                       headers=auth_headers(other)).status_code == 404  # fmt: skip


def test_patenta_valabila_la_data_actului(client, db, ong):  # noqa: F811
    user, org, _acc, _grants, lines, _bank = ong
    h = auth_headers(user)
    p = person(db, org, "Titular Patenta Fictiv", "2099000000025")
    body = {"person_id": str(p.id), "number": "PS-2", "start_date": "2026-03-01", "amount": "1000",
            "budget_line_id": str(lines["chirie"].id), "mode": "services"}  # fmt: skip
    c = client.post(f"{base(org)}/service-contracts", json=body, headers=h).json()
    assert any("numărul patentei" in w for w in c["warnings"])
    url = f"{base(org)}/service-contracts/{c['contract_id']}"
    r = client.put(f"{url}/patent", json={"patent_number": "AB 000001", "patent_valid_to": "2026-03-07"}, headers=h)
    assert r.status_code == 200 and r.json()["warnings"] == [] and r.json()["patent_valid_to"] == "2026-03-07"
    act = {"doc_number": "ACT-3", "act_date": "2026-03-31", "amount": "1000", "payment_date": "2026-04-03"}
    r = client.post(f"{url}/acts", json=act, headers=h)
    assert r.status_code == 422 and "a expirat" in r.json()["detail"]
    # patenta reînnoită acoperă actul
    client.put(f"{url}/patent", json={"patent_number": "AB 000002", "patent_valid_to": "2026-07-07"}, headers=h)
    r = client.post(f"{url}/acts", json=act, headers=h)
    assert r.status_code == 201, r.text
    assert r.json()["acts"][0]["income_tax"] == "0.00" and r.json()["warnings"] == []


def test_originalul_contractului(client, db, ong):  # noqa: F811
    user, org, _acc, grants, lines, _bank = ong
    h = auth_headers(user)
    p = person(db, org, "Angajat Original Fictiv", "2099000000033")
    c = contract(db, p, funding=[(grants["sor"], lines["chirie"], "100")])
    r = client.post(f"{base(org)}/contracts/{c.id}/document", headers=h)
    assert r.status_code == 200, r.text
    doc_id = r.json()["document_id"]
    assert doc_id and client.post(f"{base(org)}/contracts/{c.id}/document", headers=h).json()["document_id"] == doc_id
    doc = db.get(Document, doc_id)
    assert doc.type.value == "contract" and doc.is_posted is not True
    # documentul „Contract” (doar originalul) nu apare ca „document neînregistrat” la închiderea lunii
    from app.month_close.steps import checks

    res = checks(db, org.id, doc.doc_date.year, doc.doc_date.month)
    assert not [e for e in res.errors if "neînregistrat" in e]

    # actele de recepție ale contractului: legate de contract, listate, nici ele „neînregistrate”
    r = client.post(f"{base(org)}/contracts/{c.id}/documents", headers=h,
                    json={"doc_number": "ACT 1", "doc_date": str(doc.doc_date), "total_amount": "1500"})  # fmt: skip
    assert r.status_code == 201, r.text
    acts = client.get(f"{base(org)}/contracts/{c.id}/documents", headers=h).json()
    assert [(a["doc_number"], a["type"], a["total_amount"]) for a in acts] == [("ACT 1", "act", "1500.00")]
    res = checks(db, org.id, doc.doc_date.year, doc.doc_date.month)
    assert not [e for e in res.errors if "neînregistrat" in e]
