"""Salariile lunii pas cu pas: starea pașilor, „fă plățile” (net, impozit, CNAS, CNAM) o singură dată, IBAN-ul
Trezoreriei pe impozit. Date inventate."""

from decimal import Decimal

from tests.test_iban import TREZ_CAS, TREZ_IV, mf
from tests.test_payroll import ong  # noqa: F401
from tests.test_payroll_api import IDNP, api, base, contract_body, new_person  # noqa: F401


def test_salariile_lunii_pas_cu_pas(api):  # noqa: F811
    client, h, org, grants, lines, bank = api
    url = f"{base(org)}/payroll-month/2026/11"
    empty = client.get(url, headers=h).json()
    assert not empty["calculated"] and empty["steps"][2]["done"] is False
    mf(client, h, org)
    p = new_person(client, h, org)
    assert client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).status_code == 201
    assert client.post(f"{base(org)}/month-close/2026/11/steps/payroll/run", headers=h).status_code == 200
    flow = client.get(url, headers=h).json()
    steps = {s["key"]: s for s in flow["steps"]}
    assert flow["employees"] == 1 and steps["calc"]["done"] and not steps["pay"]["done"]
    assert flow["ipc21_deadline"] == "2027-01-25"  # plătit în decembrie → IPC21 pe decembrie, până la 25.01
    due = {x["tax_kind"]: Decimal(x["due"]) for x in flow["payments"]}
    assert due["net_salary"] == Decimal(flow["totals"]["net"]) and due["income_tax"] == Decimal(flow["totals"]["income_tax"])
    r = client.post(f"{url}/pay", headers=h, json={"bank_account_id": str(bank.id), "doc_date": "2026-12-05"})
    assert r.status_code == 200, r.text
    body = r.json()
    made = {c["tax_kind"]: c for c in body["created"]}
    assert made["income_tax"]["beneficiary_iban"] == TREZ_IV and made["cnas"]["beneficiary_iban"] == TREZ_CAS
    assert made["net_salary"]["beneficiary_iban"] is None
    assert sum(Decimal(c["amount"]) for c in body["created"]) == sum(due.values())
    assert {s["key"]: s["done"] for s in body["flow"]["steps"]}["pay"] is True
    again = client.post(f"{url}/pay", headers=h, json={"bank_account_id": str(bank.id), "doc_date": "2026-12-05"}).json()
    assert again["created"] == [] and again["errors"] == {}
    assert client.post(f"{url}/pay", headers=h, json={"bank_account_id": str(bank.id), "doc_date": "2026-12-05", "kinds": ["x"]}).status_code == 422


def test_ordinele_pe_sursa_fiecare_grant_din_contul_lui(api):  # noqa: F811
    client, h, org, grants, lines, bank = api
    url = f"{base(org)}/payroll-month/2026/11"
    mf(client, h, org)
    a = new_person(client, h, org)
    b = new_person(client, h, org, name="Rusu Maria", idnp="2099000000017", cpas="456")
    assert client.post(f"{base(org)}/contracts", json=contract_body(a["id"], grants, lines), headers=h).status_code == 201
    own = contract_body(b["id"], grants, lines, number="CIM-2", gross_amount="5000",
                        funding=[{"grant_id": str(grants["own"].id), "budget_line_id": str(lines["own"].id),
                                  "share_percent": "100", "valid_from": "2026-01-01"}])
    assert client.post(f"{base(org)}/contracts", json=own, headers=h).status_code == 201, "contract fără grant"
    run = client.post(f"{base(org)}/month-close/2026/11/steps/payroll/run", headers=h)
    assert run.status_code == 200, run.text
    transit = "MD17AG000000022510000017"
    sor = client.post(f"{url}/pay", headers=h, json={"bank_account_id": str(bank.id), "doc_date": "2026-12-05",
                                                    "grant_id": str(grants["sor"].id), "salary_iban": transit}).json()  # fmt: skip
    assert sor["errors"] == {} and len(sor["created"]) == 4
    assert {c["tax_kind"]: c for c in sor["created"]}["net_salary"]["beneficiary_iban"] == transit
    mine = client.post(f"{url}/pay", headers=h, json={"bank_account_id": str(bank.id), "doc_date": "2026-12-05",
                                                     "grant_id": str(grants["own"].id)}).json()  # fmt: skip
    assert mine["errors"] == {} and len(mine["created"]) == 4
    # contul de tranzit se ia din plata precedentă a salariilor
    assert {c["tax_kind"]: c for c in mine["created"]}["net_salary"]["beneficiary_iban"] == transit
    assert all(Decimal(c["amount"]) < Decimal(s["amount"]) for c, s in zip(
        sorted(mine["created"], key=lambda c: c["tax_kind"]), sorted(sor["created"], key=lambda c: c["tax_kind"])))  # fmt: skip
    assert all(Decimal(p["left"]) == 0 for p in mine["flow"]["payments"])
    both = client.post(f"{url}/pay", headers=h, json={"bank_account_id": str(bank.id), "doc_date": "2026-12-05",
                                                     "grant_id": str(grants["own"].id), "own_activity": True})  # fmt: skip
    assert both.status_code == 422


def test_scutirea_o_data_pe_luna_platii(api):  # noqa: F811
    """Noiembrie plătit în decembrie, decembrie plătit tot în decembrie: scutirea lunii de plată s-a dat la noiembrie,
    deci decembrie se impozitează fără scutire; ianuarie plătit în februarie își primește din nou scutirea."""
    client, h, org, grants, lines, bank = api
    mf(client, h, org)
    p = new_person(client, h, org)
    assert client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).status_code == 201
    for m in range(1, 12):
        assert client.post(f"{base(org)}/month-close/2026/{m}/steps/payroll/run", headers=h).status_code == 200
    nov = client.get(f"{base(org)}/payroll/2026/11", headers=h).json()["entries"][0]
    # decembrie, plătit pe 29.12 (noiembrie — implicit în luna următoare, tot în decembrie)
    r = client.put(f"{base(org)}/payroll/2026/12/paid-on", json={"paid_on": "2026-12-29"}, headers=h)
    assert r.status_code == 200 and r.json()["paid_on"] == "2026-12-29"
    assert client.post(f"{base(org)}/month-close/2026/12/steps/payroll/run", headers=h).status_code == 200
    dec = client.get(f"{base(org)}/payroll/2026/12", headers=h).json()["entries"][0]
    gross, cnam = Decimal(dec["gross"]), Decimal(dec["cnam_employee"])
    assert Decimal(dec["income_tax"]) == ((gross - cnam) * Decimal("0.12")).quantize(Decimal("0.01"))
    assert Decimal(dec["income_tax"]) > Decimal(nov["income_tax"]) and "exemption_paid_month" in dec["calc_details"]
    # fără data plății (= ianuarie) decembrie primește scutirea
    assert client.put(f"{base(org)}/payroll/2026/12/paid-on", json={"paid_on": None}, headers=h).status_code == 200
    assert client.post(f"{base(org)}/month-close/2026/12/steps/payroll/run", headers=h).status_code == 200
    dec2 = client.get(f"{base(org)}/payroll/2026/12", headers=h).json()["entries"][0]
    assert Decimal(dec2["income_tax"]) == Decimal(nov["income_tax"])
    assert client.put(f"{base(org)}/payroll/2026/12/paid-on", json={"paid_on": "2026-11-30"}, headers=h).status_code == 422


def test_ordinele_cer_recalcul_cand_luna_platii_e_ocupata(api):  # noqa: F811
    client, h, org, grants, lines, bank = api
    mf(client, h, org)
    p = new_person(client, h, org)
    assert client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).status_code == 201
    for m in (11, 12):
        assert client.post(f"{base(org)}/month-close/2026/{m}/steps/payroll/run", headers=h).status_code == 200
    url = f"{base(org)}/payroll-month/2026/12/pay"
    r = client.post(url, headers=h, json={"bank_account_id": str(bank.id), "doc_date": "2026-12-29"})
    assert r.status_code == 409 and "Recalculați" in r.json()["detail"]
    assert client.get(f"{base(org)}/payroll/2026/12", headers=h).json()["paid_on"] == "2026-12-29"
    assert client.post(f"{base(org)}/month-close/2026/12/steps/payroll/run", headers=h).status_code == 200
    ok = client.post(url, headers=h, json={"bank_account_id": str(bank.id), "doc_date": "2026-12-29"})
    assert ok.status_code == 200 and ok.json()["errors"] == {}


def test_prestatorul_din_act_pe_contul_lui(api):  # noqa: F811
    """Contractul civil: suma lunii din act (total cu CAS → brut / 1,24), fără act = fără plată; la ordine salariul
    net al CIM-urilor merge pe contul de tranzit, iar prestatorul primește ordin separat pe contul lui."""
    client, h, org, grants, lines, bank = api
    mf(client, h, org)
    a = new_person(client, h, org)
    b = new_person(client, h, org, name="Rusu Maria", idnp="2099000000017", cpas="456")
    assert client.post(f"{base(org)}/contracts", json=contract_body(a["id"], grants, lines), headers=h).status_code == 201
    pl = contract_body(b["id"], grants, lines, type="civil", is_main_job=False, number="PL-1", gross_amount="4000",
                       amount_basis="total", exemptions=[])  # fmt: skip
    r = client.post(f"{base(org)}/contracts", json=pl, headers=h)
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    act = client.put(f"{base(org)}/payroll-inputs/2026/11/{cid}", json={"act_amount": "3350"}, headers=h)
    assert act.status_code == 200 and Decimal(act.json()["act_amount"]) == Decimal("3350")
    assert client.put(f"{base(org)}/payroll-inputs/2026/11/{r.json()['id']}", json={"worked_days": 3}, headers=h).status_code == 422
    assert client.post(f"{base(org)}/month-close/2026/11/steps/payroll/run", headers=h).status_code == 200
    rows = {e["person_name"]: e for e in client.get(f"{base(org)}/payroll/2026/11", headers=h).json()["entries"]}
    assert Decimal(rows["Rusu Maria"]["gross"]) == Decimal("2701.61") and Decimal(rows["Rusu Maria"]["cnas_employer"]) == Decimal("648.39")
    cp = client.post(f"{base(org)}/l2/counterparties/quick", json={"name": "Rusu Maria", "idno": "2099000000017"}, headers=h).json()
    iban = "MD92AG000000022510000025"
    assert client.post(f"{base(org)}/l2/counterparties/{cp['id']}/bank-accounts", json={"iban": iban}, headers=h).status_code == 201
    paid = client.post(f"{base(org)}/payroll-month/2026/11/pay", headers=h, json={"bank_account_id": str(bank.id),
                       "doc_date": "2026-12-05", "kinds": ["net_salary"], "salary_iban": "MD17AG000000022510000017"}).json()  # fmt: skip
    assert paid["errors"] == {}, paid["errors"]
    by = {c.get("beneficiary_iban"): c for c in paid["created"]}
    assert Decimal(by[iban]["amount"]) == Decimal(rows["Rusu Maria"]["net"])
    assert Decimal(by["MD17AG000000022510000017"]["amount"]) == Decimal(rows["Popescu Ion"]["net"])
    # fără act în decembrie (0) — prestatorul nu se calculează
    assert client.put(f"{base(org)}/payroll-inputs/2026/12/{cid}", json={"act_amount": "0"}, headers=h).status_code == 200
    assert client.post(f"{base(org)}/month-close/2026/12/steps/payroll/run", headers=h).status_code == 200
    names = {e["person_name"] for e in client.get(f"{base(org)}/payroll/2026/12", headers=h).json()["entries"]}
    assert names == {"Popescu Ion"}


def test_iban_trezoreriei_invatat_din_platile_vechi(api):  # noqa: F811
    """Trezoreria cu conturi fără impozit precizat (ca din 1C): CNAS / CNAM merg pe IBAN-ul pe care s-au plătit
    până acum (după destinația ruptă în rânduri de bancă), nu pe contul principal al impozitului."""
    client, h, org, grants, lines, bank = api
    cas, cam, iv = "MD98TRGAAB12110001000000", "MD84TRGAAC12210001000000", "MD18TRGAAA11111003000000"
    cp = client.post(f"{base(org)}/l2/counterparties/quick", json={"name": "MF - Trezoreria de Stat", "idno": "1006601000037"},
                     headers=h).json()  # fmt: skip
    for iban in (iv, cas, cam):
        assert client.post(f"{base(org)}/l2/counterparties/{cp['id']}/bank-accounts", json={"iban": iban}, headers=h).status_code == 201
    old = {cas: "/P/10/M//1099000000001/AO TEST//Contributii d e asigurari sociale de stat",
           cam: "/P/10/M//1099000000001/AO TEST//Prime de asig urare obligatorie de asistenta medi cala"}
    for i, (iban, purpose) in enumerate(old.items()):
        r = client.post(f"{base(org)}/payment-orders", json={"doc_number": f"9{i}", "doc_date": "2026-10-05", "amount": "10",
                        "bank_account_id": str(bank.id), "counterparty_id": cp["id"], "beneficiary_iban": iban, "purpose": purpose,
                        "lines": [{"grant_id": str(grants["own"].id), "amount": "10"}]}, headers=h)  # fmt: skip
        assert r.status_code == 201, r.text
    p = new_person(client, h, org)
    assert client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).status_code == 201
    assert client.post(f"{base(org)}/month-close/2026/11/steps/payroll/run", headers=h).status_code == 200
    r = client.post(f"{base(org)}/payroll-month/2026/11/pay", headers=h,
                    json={"bank_account_id": str(bank.id), "doc_date": "2026-12-05", "kinds": ["income_tax", "cnas", "cnam"]})
    assert r.status_code == 200 and r.json()["errors"] == {}, r.text
    made = {c["tax_kind"]: c["beneficiary_iban"] for c in r.json()["created"]}
    assert made == {"income_tax": iv, "cnas": cas, "cnam": cam}


def test_lista_proiect_salarial_din_ordin_dupa_sablonul_maib(api, db):  # noqa: F811
    """Ordinul salariului net → fișierul pentru „Cerere plată salarii” (MAIB): Nume, Prenume, IDNP, IBAN, Suma Salariu."""
    import io
    import tempfile

    from dbfread import DBF
    from openpyxl import load_workbook

    from app.l5.models import PersonAccount, SalaryProject

    client, h, org, grants, lines, bank = api
    p = new_person(client, h, org, name="Ștefănescu Ana Maria")
    assert client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).status_code == 201
    assert client.post(f"{base(org)}/month-close/2026/11/steps/payroll/run", headers=h).status_code == 200
    paid = client.post(f"{base(org)}/payroll-month/2026/11/pay", headers=h, json={"bank_account_id": str(bank.id),
                       "doc_date": "2026-12-05", "kinds": ["net_salary"], "salary_iban": "MD17AG000000022510000017"}).json()  # fmt: skip
    doc = paid["created"][0]
    url = f"{base(org)}/payroll-month/2026/11/salary-file/{doc['document_id']}"
    miss = client.get(url, headers=h)
    assert miss.status_code == 422 and "Ștefănescu Ana Maria" in miss.json()["detail"]
    proj = SalaryProject(organization_id=org.id, name="MAIB salarii", bank_account_id=bank.id)
    db.add(proj)
    db.flush()
    db.add(PersonAccount(organization_id=org.id, project_id=proj.id, person_id=p["id"], iban="MD92AG000000022510000025"))
    db.commit()
    csv = client.get(url + "?fmt=csv", headers=h)
    assert csv.status_code == 200, csv.text
    amount = Decimal(doc["amount"])
    assert csv.content.decode("cp1251") == f"Nume,Prenume,IDNP,IBAN,Suma Salariu\r\nStefanescu,Ana Maria,{IDNP},MD92AG000000022510000025,{amount:.2f}\r\n"
    txt = client.get(url + "?fmt=txt", headers=h).content.decode("cp1251")
    assert txt.startswith("Nume^Prenume^IDNP^IBAN^Suma_Salariu\r\nStefanescu^Ana Maria^")
    with tempfile.NamedTemporaryFile(suffix=".dbf") as fh:
        fh.write(client.get(url + "?fmt=dbf", headers=h).content)
        fh.flush()
        table = DBF(fh.name, encoding="cp1251")
        assert table.field_names == ["NUME", "PRENUME", "IDNP", "IBAN", "SUMA_SALAR"]
        (row,) = list(table)
    assert row["NUME"] == "Stefanescu" and row["IDNP"] == IDNP and Decimal(str(row["SUMA_SALAR"])) == amount
    ws = load_workbook(io.BytesIO(client.get(url + "?fmt=xlsx", headers=h).content)).active
    assert [c.value for c in ws[1]] == ["Nume", "Prenume", "IDNP", "IBAN", "Suma Salariu"] and ws["C2"].value == IDNP


def test_tipul_contractului_se_indreapta_cat_luna_e_deschisa(api):  # noqa: F811
    """Un prestator adus greșit drept CIM se trece la contract civil cât timp lunile calculate aici sunt deschise;
    după închiderea lunii tipul nu se mai schimbă."""
    client, h, org, grants, lines, bank = api
    p = new_person(client, h, org)
    body = contract_body(p["id"], grants, lines)
    cid = client.post(f"{base(org)}/contracts", json=body, headers=h).json()["id"]
    assert client.post(f"{base(org)}/month-close/2026/11/steps/payroll/run", headers=h).status_code == 200
    fix = {**body, "type": "civil", "is_main_job": False, "cumul_kind": None, "exemptions": []}
    r = client.put(f"{base(org)}/contracts/{cid}", json=fix, headers=h)
    assert r.status_code == 200 and r.json()["type"] == "civil", r.text


def test_ipc21_pe_luna_indreptarii_catre_plata(api):  # noqa: F811
    """Ca în 1C: Tabelul 1 din IPC21 ia îndreptarea către plată, în luna datei ei. Noiembrie plătit pe 09.12 și
    decembrie plătit pe 29.12 → impozitul ambelor în IPC21 pe decembrie, nimic pe noiembrie. Tabelul 2 (CNAS) ține
    contribuțiile lunii calculate: câte un rând în fiecare lună. Ordinul dintr-o altă lună decât data plății din
    calcul cere recalcul."""
    client, h, org, grants, lines, bank = api
    mf(client, h, org)
    p = new_person(client, h, org)
    assert client.post(f"{base(org)}/contracts", json=contract_body(p["id"], grants, lines), headers=h).status_code == 201
    for m in (11, 12):
        assert client.post(f"{base(org)}/month-close/2026/{m}/steps/payroll/run", headers=h).status_code == 200
    pay = {"bank_account_id": str(bank.id), "kinds": ["net_salary"]}
    nov = client.post(f"{base(org)}/payroll-month/2026/11/pay", headers=h, json={**pay, "doc_date": "2026-12-09"})
    assert nov.status_code == 200 and nov.json()["errors"] == {}, nov.text
    assert client.get(f"{base(org)}/payroll/2026/11", headers=h).json()["entries"][0]["paid_on"] == "2026-12-09"
    # decembrie: data plății pusă la 29.12, dar ordinul făcut pe 05.01 → altă lună: se cere recalculul
    assert client.put(f"{base(org)}/payroll/2026/12/paid-on", json={"paid_on": "2026-12-29"}, headers=h).status_code == 200
    assert client.post(f"{base(org)}/month-close/2026/12/steps/payroll/run", headers=h).status_code == 200
    late = client.post(f"{base(org)}/payroll-month/2026/12/pay", headers=h, json={**pay, "doc_date": "2027-01-05"})
    assert late.status_code == 409 and "recalculați" in late.json()["detail"]
    assert client.put(f"{base(org)}/payroll/2026/12/paid-on", json={"paid_on": "2026-12-29"}, headers=h).status_code == 200
    assert client.post(f"{base(org)}/month-close/2026/12/steps/payroll/run", headers=h).status_code == 200
    dec = client.post(f"{base(org)}/payroll-month/2026/12/pay", headers=h, json={**pay, "doc_date": "2026-12-29"})
    assert dec.status_code == 200 and dec.json()["errors"] == {}, dec.text
    tax = sum(Decimal(client.get(f"{base(org)}/payroll/2026/{m}", headers=h).json()["entries"][0]["income_tax"]) for m in (11, 12))
    ipc_dec = client.get(f"{base(org)}/reports/ipc21/2026/12", headers=h).json()
    ipc_nov = client.get(f"{base(org)}/reports/ipc21/2026/11", headers=h).json()
    assert Decimal(ipc_dec["total"]["c5"]) == tax and len(ipc_dec["nominal"]) == 1
    assert Decimal(ipc_nov["total"]["c5"]) == 0 and len(ipc_nov["nominal"]) == 1
