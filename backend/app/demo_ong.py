"""Bază demonstrativă completă pentru un ONG din Moldova: `python -m app.demo_ong`.

Creează, prin API-ul aplicației (aceleași căi ca din interfață), o asociație obștească cu activitatea
din octombrie – noiembrie 2026 (și începutul lui decembrie):
- conturi bancare (maib MDL și EUR), casa, politica contabilă;
- un proiect finanțat de donator (în EUR, cu linii de buget) și sursele proprii (cotizații);
- furnizori cu IBAN-uri, Ministerul Finanțelor — Trezoreria cu IBAN pe fiecare impozit;
- angajări prin ordin (3 CIM, un contract civil), graficul de muncă, pontajul, concediul de odihnă;
- tranșa în EUR, conversia, cotizațiile în numerar, facturile de la furnizori (chirie, internet,
  laptop — mijloc fix, rechizite, instruire), plata lor, avansul și decontul de avans, comisioanele băncii;
- salariile lunare, plata cumulată a impozitelor la trezorerie, plata salariilor pe card;
- serviciile prestate (activitate economică) și încasarea lor; închiderea lunilor;
- la final — verificarea tuturor rapoartelor (fiecare GET al organizației) fără erori.

Datele sunt fictive (denumiri, IDNO / IDNP, IBAN-uri), dar corecte ca format (cifre de control); IDNO-urile încep
cu 1099 (anul de atribuire 2099 — nefolosit de ASP) și se verifică să nu fie în registrul public.
Rulat a doua oară, nu dublează: organizația cu același IDNO există deja → se oprește.

    python -m app.demo_ong                       # utilizatorul din DEMO_EMAIL / DEMO_PASSWORD
    python -m app.demo_ong --email a@b.md --password ...  --idno 1099620000021
"""

import argparse
import os
import re
import sys

from fastapi.testclient import TestClient

from app.core import iban as ib

ORG_NAME = "Asociația Obștească „Comunitatea Activă”"
YEAR = 2026


# ───────────────────────── coduri cu cifră de control ─────────────────────────


def _control(digits12: str) -> str:
    """IDNO / IDNP din Moldova: ponderile 7, 3, 1 pe primele 12 cifre, suma mod 10."""
    weights = (7, 3, 1) * 4
    return digits12 + str(
        sum(int(d) * w for d, w in zip(digits12, weights, strict=True)) % 10
    )


def idno(base: str) -> str:
    return _control(base[:12])


def iban(bank: str, rest: str) -> str:
    body = f"{bank}{rest}"
    check = 98 - ib._mod97(f"MD00{body}")
    return f"MD{check:02d}{body}"


ORG_IDNO = idno("109962000001")

# furnizori, clienți, donator (fictivi)
PARTNERS = {
    "rent": (
        "„Imobil Centru Grup” SRL",
        idno("109960001231"),
        iban("AG", "000000022510001234"),
        "mun. Chișinău, str. Alexandru cel Bun 51",
    ),
    "net": (
        "„Net Conect Plus” SRL",
        idno("109960004562"),
        iban("ML", "000000022510004562"),
        "mun. Chișinău, bd. Dacia 23",
    ),
    "office": (
        "„Papetăria Modernă” SRL",
        idno("109960007893"),
        iban("VI", "000000022510007893"),
        "mun. Chișinău, str. Ismail 88",
    ),
    "tech": (
        "„Tehno Expert Sistem” SRL",
        idno("109960003214"),
        iban("MO", "000000022510003214"),
        "mun. Chișinău, str. Calea Ieșilor 10",
    ),
    "training": (
        "„Codru Conferințe” SRL",
        idno("109960006547"),
        iban("FT", "000000022510006547"),
        "or. Ialoveni, str. Alexandru cel Bun 3",
    ),
    "client": (
        "„Agro Vest Consult” SRL",
        idno("109960009871"),
        iban("EX", "000000022510009871"),
        "or. Ungheni, str. Națională 12",
    ),
    "donor": (
        "Fundația „Orizont Comunitar”",
        idno("109960002589"),
        iban("AG", "000000022510002589"),
        "mun. Chișinău, str. Bănulescu-Bodoni 57",
    ),
}
TREASURY = ("Ministerul Finanțelor — Trezoreria de Stat", idno("109960100001"))
TREASURY_ACCOUNTS = [  # IBAN trezorerial pe fiecare obligație (fictive, structura reală TRPA / TRPC)
    (
        iban("TR", "PAAA142310D00442AA"),
        "Impozit pe venit din salariu — Trezoreria Centru",
        "income_tax",
    ),
    (
        iban("TR", "PCCC518430B01231AA"),
        "Contribuții de asigurări sociale (CNAS)",
        "cnas",
    ),
    (iban("TR", "PDDD122210A12112AA"), "Prime de asigurare medicală (CNAM)", "cnam"),
]

EMPLOYEES = [  # nume, IDNP (bază), CPAS, funcția, salariul, data angajării, finanțarea (proiect %, proprii %)
    (
        "Ciobanu Elena",
        "200300001111",
        "001234567",
        "Director executiv",
        "16000",
        "2026-10-01",
        (50, 50),
    ),
    (
        "Munteanu Victor",
        "200100002222",
        "002345678",
        "Contabil-șef",
        "12000",
        "2026-10-01",
        (70, 30),
    ),
    (
        "Rotaru Diana",
        "200500003333",
        "003456789",
        "Coordonator de proiect",
        "11000",
        "2026-11-01",
        (100, 0),
    ),
]
TRAINER = (
    "Lungu Andrei",
    "199800004444",
    "004567890",
    "Formator (contract civil)",
    "6000",
    "2026-11-10",
)

RATES = {"2026-10-01": "19.4520", "2026-10-02": "19.4810", "2026-10-03": "19.4810", "2026-10-31": "19.5230",
         "2026-11-03": "19.5370", "2026-11-30": "19.6110", "2026-12-01": "19.6020"}  # fmt: skip


class DemoError(RuntimeError):
    pass


class Demo:
    def __init__(
        self,
        client: TestClient,
        email: str,
        password: str,
        org_idno: str,
        verbose: bool = True,
    ):
        self.c = client
        self.verbose = verbose
        r = client.post("/auth/login", json={"email": email, "password": password})
        if r.status_code != 200:
            raise DemoError(
                f"Autentificarea {email} a eșuat ({r.status_code}): {r.text[:200]}"
            )
        self.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        self.idno = org_idno
        self.o = ""
        self.ids: dict = {}
        self.approver = ("Ciobanu Elena", "Director executiv")  # cine aprobă pontajul

    # ───────── utilitare ─────────

    def log(self, text: str) -> None:
        if self.verbose:
            print(text, flush=True)

    def call(self, method: str, path: str, body=None, ok=(200, 201, 204)):
        url = path if path.startswith(("/workspaces", "/auth")) else f"{self.o}{path}"
        r = self.c.request(method, url, json=body, headers=self.h)
        if r.status_code not in ok:
            raise DemoError(f"{method} {path} → {r.status_code}: {r.text[:600]}")
        if r.status_code == 204 or not r.content:
            return None
        return r.json() if "json" in r.headers.get("content-type", "") else r.content

    get = lambda self, p: self.call("GET", p)
    post = lambda self, p, b=None: self.call("POST", p, b)
    put = lambda self, p, b=None: self.call("PUT", p, b)

    def ensure_fictitious(self, codes: list[str]) -> None:
        """Datele demo sunt fictive: niciun IDNO nu trebuie să fie al unei firme reale din registrul public încărcat."""
        for code in codes:
            r = self.c.get(f"/registry/idno/{code}", headers=self.h)
            if r.status_code == 200:
                raise DemoError(f"IDNO {code} aparține unei unități reale („{r.json()['name']}”) — alegeți alt IDNO fictiv")

    def acc(self, code: str) -> str:
        return self.ids["accounts"][code]

    # ───────── 1. organizația ─────────

    def organization(self) -> None:
        for ws in self.get("/workspaces"):
            for org in ws["organizations"]:
                if org.get("idno") == self.idno:
                    raise DemoError(
                        f"Organizația cu IDNO {self.idno} există deja („{org['name']}”) — baza demo e deja creată."
                    )
        self.ensure_fictitious([self.idno])
        r = self.post("/workspaces/wizard", {
            "name": "Demo ONG", "organization_name": ORG_NAME, "idno": self.idno, "entity_type": "ngo_association",
            "has_employees": True, "start_date": "2026-10-01", "activities": [],
        })  # fmt: skip
        org = r["workspace"]["organizations"][0]
        self.o = f"/organizations/{org['id']}"
        self.ids["org"] = org["id"]
        self.ids["accounts"] = {a["code"]: a["id"] for a in self.get("/accounts")}
        self.log(
            f"✓ organizația „{ORG_NAME}” (IDNO {self.idno}), {r['accounts_created']} conturi"
        )
        info = self.get("/info")
        info.update({"short_name": "AO „Comunitatea Activă”", "ngo_category": "A", "cuatm": "0100", "caem": "94.99", "director_name": "Ciobanu Elena",
                     "chief_accountant_name": "Munteanu Victor", "legal_address": "MD-2012, mun. Chișinău, str. Alexandru cel Bun 51, of. 12",
                     "phone": "+373 22 000 101", "email": "office@comunitatea-activa.example", "registration_date": "2019-03-14",
                     "registration_number": "8754", "registration_authority": "Agenția Servicii Publice"})  # fmt: skip
        self.put("/info", {k: v for k, v in info.items() if k != "legal_forms"})
        self.post("/accounting-policies", {"valid_from": "2026-01-01", "grant_receivable_account_id": self.acc("234.4"),
                                           "grant_recognition": "on_receipt"})  # fmt: skip
        for d, rate in RATES.items():
            self.put(
                "/exchange-rates", {"currency": "EUR", "rate_date": d, "rate": rate}
            )
        mdl = self.post(
            "/bank-accounts",
            {
                "iban": iban("AG", "000000022518420001"),
                "currency": "MDL",
                "account_id": self.acc("242"),
            },
        )
        eur = self.post(
            "/bank-accounts",
            {
                "iban": iban("AG", "000000022518420978"),
                "currency": "EUR",
                "account_id": self.acc("243"),
            },
        )
        self.ids["bank"], self.ids["bank_eur"] = mdl["id"], eur["id"]
        self.log(
            f"✓ conturi bancare: {mdl['iban']} (MDL, {mdl['bank_name']}), {eur['iban']} (EUR)"
        )

    # ───────── 2. proiecte și buget ─────────

    def grants(self) -> None:
        g = self.post("/grants", {"code": "PRO-2026-01", "title": "Implicarea tinerilor în dezvoltarea comunității",
                                  "funding_type": "grant", "currency": "EUR", "total_amount": "30000",
                                  "start_date": "2026-10-01", "end_date": "2027-09-30"})  # fmt: skip
        own = self.post("/grants", {"code": "COT-2026", "title": "Surse proprii: cotizații și activitate economică",
                                    "funding_type": "cotizații", "currency": "MDL", "total_amount": "120000",
                                    "start_date": "2026-01-01", "end_date": "2026-12-31"})  # fmt: skip
        self.ids["grant"], self.ids["own"] = g["id"], own["id"]
        lines = {}
        for code, name, amount in [("1.1", "Salarii personal proiect", "250000"), ("1.2", "Contribuții sociale CNAS (24%)", "60000"),
                                   ("2.1", "Chiria oficiului", "108000"), ("2.2", "Comunicații și internet", "9000"),
                                   ("3.1", "Instruiri și ateliere", "60000"), ("4.1", "Echipament (laptopuri)", "45000"),
                                   ("4.2", "Rechizite de birou", "8000"), ("5.1", "Deplasări în țară", "15000"),
                                   ("6.1", "Servicii bancare", "1500")]:  # fmt: skip
            lines[code] = self.post(
                f"/grants/{g['id']}/budget-lines",
                {"code": code, "name": name, "planned_amount": amount},
            )["id"]
        # contribuția CNAS a angajatorului pe linia ei (1.2), pentru toate contractele proiectului
        self.put(f"/grants/{g['id']}", {**{k: v for k, v in g.items() if k != "id"}, "cnas_budget_line_id": lines["1.2"]})
        for code, name, amount in [("A1", "Salarii administrative", "60000"), ("A2", "Cheltuieli administrative", "30000"),
                                   ("A3", "Servicii bancare", "1000")]:  # fmt: skip
            lines[code] = self.post(
                f"/grants/{own['id']}/budget-lines",
                {"code": code, "name": name, "planned_amount": amount},
            )["id"]
        self.ids["lines"] = lines
        self.log(
            "✓ proiectul PRO-2026-01 (30 000 EUR, 9 linii de buget, CNAS pe 1.2) și sursele proprii COT-2026"
        )

    # ───────── 3. contrapartide ─────────

    def partners(self) -> None:
        self.ensure_fictitious([v[1] for v in PARTNERS.values()] + [TREASURY[1]])
        cps = {}
        for key, (name, code, acc_iban, address) in PARTNERS.items():
            cp = self.post(
                "/counterparties", {"name": name, "idno": code, "address": address}
            )
            self.post(
                f"/l2/counterparties/{cp['id']}/bank-accounts", {"iban": acc_iban}
            )
            cps[key] = cp["id"]
        mf = self.post(
            "/counterparties",
            {
                "name": TREASURY[0],
                "idno": TREASURY[1],
                "address": "mun. Chișinău, str. Constantin Tănase 7",
            },
        )
        for acc_iban, purpose, kind in TREASURY_ACCOUNTS:
            self.post(
                f"/l2/counterparties/{mf['id']}/bank-accounts",
                {"iban": acc_iban, "purpose": purpose, "tax_kind": kind},
            )
        cps["mf"] = mf["id"]
        self.ids["cp"] = cps
        self.log(
            f"✓ {len(cps)} contrapartide; Trezoreria cu {len(TREASURY_ACCOUNTS)} IBAN-uri (IV, CNAS, CNAM)"
        )

    # ───────── 4. personal: grafic, angajări, contracte ─────────

    def staff(self) -> None:
        sch = self.post(
            "/work-schedules",
            {
                "name": "Normă întreagă 40 ore",
                "mode": "weekly",
                "week_hours": "40",
                "days_per_week": 5,
            },
        )
        dept = self.post("/departments", {"name": "Aparatul administrativ"})
        proj = self.post("/departments", {"name": "Echipa proiectului"})
        self.ids["persons"], self.ids["contracts"] = {}, {}
        for n, (
            name,
            idnp,
            cpas,
            position,
            gross,
            start,
            (pct_proj, pct_own),
        ) in enumerate(EMPLOYEES, 1):
            p = self.post(
                "/persons", {"full_name": name, "idnp": _control(idnp), "cpas": cpas}
            )
            funding = []
            if pct_proj:
                funding.append({"grant_id": self.ids["grant"], "budget_line_id": self.ids["lines"]["1.1"],
                                "share_percent": str(pct_proj), "valid_from": start})  # fmt: skip
            if pct_own:
                funding.append({"grant_id": self.ids["own"], "budget_line_id": self.ids["lines"]["A1"],
                                "share_percent": str(pct_own), "valid_from": start})  # fmt: skip
            dep = (proj if pct_proj == 100 else dept)["id"]
            # angajarea prin ordin creează contractul; apoi contractul se completează (finanțare, grafic, scutiri)
            self.post("/l5/hr-orders", {"kind": "hire", "order_date": start, "person_id": p["id"], "number": f"{n}-p",
                                        "position": position, "gross_amount": gross, "department_id": dep})  # fmt: skip
            c = next(x for x in self.get("/contracts") if x["person_id"] == p["id"])
            body = {k: v for k, v in c.items() if k not in ("id", "person_name")}
            body.update({"number": f"CIM-{n:02d}/2026", "schedule_id": sch["id"], "funding": funding,
                         "exemptions": [{"kind": "personal", "valid_from": start}]})  # fmt: skip
            c = self.put(f"/contracts/{c['id']}", body)
            self.ids["persons"][name], self.ids["contracts"][name] = p["id"], c["id"]
        name, idnp, cpas, position, gross, start = TRAINER
        p = self.post(
            "/persons", {"full_name": name, "idnp": _control(idnp), "cpas": cpas}
        )
        c = self.post("/contracts", {
            "person_id": p["id"], "type": "civil", "is_main_job": False, "number": "CC-01/2026", "start_date": start,
            "end_date": "2026-11-30", "gross_amount": gross, "position": position,
            "funding": [{"grant_id": self.ids["grant"], "budget_line_id": self.ids["lines"]["3.1"],
                         "cnas_budget_line_id": self.ids["lines"]["3.1"], "share_percent": "100", "valid_from": start}],
        })  # fmt: skip
        self.ids["persons"][name], self.ids["contracts"][name] = p["id"], c["id"]
        self.ids["schedule"] = sch["id"]
        # proiectul salarial (cardurile de salariu la maib) și contul de card al fiecărui angajat
        sp = self.post("/l5/salary-projects", {"name": "Carduri salariale maib", "bank_account_id": self.ids["bank"],
                                               "agreement_number": "SP-118/2026", "agreement_date": "2026-09-25",
                                               "commission_percent": "0.5", "file_format": "csv"})  # fmt: skip
        for i, (person, pid) in enumerate(self.ids["persons"].items(), 1):
            self.put("/l5/person-accounts", {"project_id": sp["id"], "person_id": pid, "opened_on": "2026-10-01",
                                             "iban": iban("AG", f"0000000225179{i:05d}"), "card_number": f"4140 •••• •••• 10{i:02d}"})  # fmt: skip
        self.ids["salary_project"] = sp["id"]
        self.log(
            f"✓ angajări: {', '.join(e[0] for e in EMPLOYEES)} (CIM, ordine de angajare); {name} — contract civil"
        )

    # ───────── 5. bancă și casă ─────────

    def treasury(
        self, kind: str, operation: str, day: str, amount: str, purpose: str, **extra
    ) -> str:
        body = {
            "kind": kind,
            "operation": operation,
            "doc_date": day,
            "amount": amount,
            "purpose": purpose,
            **extra,
        }
        if kind.startswith("bank") and "bank_account_id" not in extra:
            body["bank_account_id"] = self.ids["bank"]
        doc = self.post("/treasury/docs", body)
        self.post(f"/treasury/docs/{doc['document_id']}/post")
        return doc["document_id"]

    def invoice(self, number: str, day: str, partner: str, lines: list[tuple]) -> str:
        """Factura furnizorului: rânduri (descriere, suma, felul, linia de buget, cantitate)."""
        body = {"doc_number": number, "series": "EAA", "doc_date": day, "counterparty_id": self.ids["cp"][partner], "lines": [
            {"description": d, "amount": a, "line_kind": k, "budget_line_id": self.ids["lines"][b], "quantity": q,
             "put_into_use": k == "fixed_asset"} for d, a, k, b, q in lines]}  # fmt: skip
        doc = self.post("/invoices", body)
        self.post(f"/invoices/{doc['document_id']}/post")
        return doc["document_id"]

    def pay(
        self,
        number: str,
        day: str,
        partner: str,
        amount: str,
        purpose: str,
        invoice: str | None = None,
    ) -> str:
        po = self.post("/payment-orders", {"doc_number": number, "doc_date": day, "amount": amount, "purpose": purpose,
                                           "bank_account_id": self.ids["bank"], "counterparty_id": self.ids["cp"][partner],
                                           "invoice_document_id": invoice})  # fmt: skip
        self.post(f"/payment-orders/{po['document_id']}/post")
        return po["document_id"]

    def october(self) -> None:
        g, own, L = self.ids["grant"], self.ids["own"], self.ids["lines"]
        self.treasury("bank_receipt", "tranche", "2026-10-02", "12000", "Tranșa I conform acordului de grant nr. OC-14/2026",
                      bank_account_id=self.ids["bank_eur"], currency="EUR", exchange_rate=RATES["2026-10-02"], grant_id=g,
                      counterparty_id=self.ids["cp"]["donor"])  # fmt: skip
        self.treasury("bank_transfer", "conversion", "2026-10-03", "6000", "Vânzarea a 6 000 EUR pentru cheltuielile proiectului",
                      bank_account_id=self.ids["bank_eur"], bank_account_to_id=self.ids["bank"], currency="EUR",
                      exchange_rate=RATES["2026-10-03"], amount_to="116400", exchange_rate_to="1", grant_id=self.ids["grant"],
                      account_id=self.acc("717"))  # cursul băncii 19.40 față de BNM — diferența la 717  # fmt: skip
        # cotizațiile: calcularea pe membri (Dt 234 Kt 617, operație manuală) și încasarea în casă (Dt 241 Kt 234)
        self.post("/manual-operations", {"doc_date": "2026-10-01", "number": "OM-1", "note": "Calcularea cotizațiilor de membru pe 2026",
                                          "basis": "Decizia Adunării generale nr. 2 din 15.01.2026 (cotizația anuală 200 lei)",
                                          "lines": [{"debit": "234", "credit": "617", "amount": "4200", "grant_id": own,
                                                     "description": "Cotizații 2026: 21 membri × 200 lei"}]})  # fmt: skip
        self.treasury(
            "cash_receipt",
            "membership",
            "2026-10-05",
            "4200",
            "Cotizații de membru pe anul 2026 (21 membri × 200 lei)",
            grant_id=own,
        )
        self.treasury(
            "cash_payment",
            "to_bank",
            "2026-10-06",
            "4000",
            "Depunerea cotizațiilor în cont",
            bank_account_id=self.ids["bank"],
        )
        inv = {
            "rent": self.invoice(
                "1001845",
                "2026-10-01",
                "rent",
                [
                    (
                        "Chiria oficiului, octombrie 2026 (45 m²)",
                        "10800",
                        "service",
                        "2.1",
                        1,
                    )
                ],
            ),
            "net": self.invoice(
                "2210377",
                "2026-10-05",
                "net",
                [
                    (
                        "Internet 100 Mbps și telefonie fixă, octombrie",
                        "720",
                        "service",
                        "2.2",
                        1,
                    )
                ],
            ),
            "tech": self.invoice(
                "0045712",
                "2026-10-08",
                "tech",
                [
                    (
                        "Laptop Lenovo ThinkPad E14, i5, 16 GB, 512 GB SSD",
                        "22200",
                        "fixed_asset",
                        "4.1",
                        1,
                    )
                ],
            ),
            "office": self.invoice(
                "3302291",
                "2026-10-09",
                "office",
                [
                    (
                        "Hârtie A4 (20 top), pixuri, dosare, bibliorafturi",
                        "2460",
                        "material",
                        "4.2",
                        1,
                    )
                ],
            ),
        }
        self.ids["inv_oct"] = inv
        for fa in self.get(
            "/fixed-assets"
        ):  # laptopul: 3 ani, grupa „Calculatoare”, nr. de inventar
            self.call("PATCH", f"/fixed-assets/{fa['id']}", {"useful_life_months": 36, "residual_value": "0",
                                                            "inventory_no": "MF-0001", "asset_group": "Calculatoare și tehnică de birou"})  # fmt: skip
        # rechizitele: suma e pe 211 din factură; casarea în noiembrie
        item = self.post("/stocks/items", {"code": "RB-01", "name": "Rechizite de birou (set: hârtie, pixuri, dosare)",
                                           "unit": "set", "account_id": self.acc("211")})  # fmt: skip
        self.ids["item"] = item["id"]
        self.pay(
            "101",
            "2026-10-07",
            "rent",
            "10800",
            "Plata facturii EAA 1001845 din 01.10.2026, chiria octombrie 2026, TVA 1800.00",
            inv["rent"],
        )
        self.pay(
            "102",
            "2026-10-09",
            "net",
            "720",
            "Plata facturii EAA 2210377 din 05.10.2026, internet octombrie, TVA 120.00",
            inv["net"],
        )
        self.pay(
            "103",
            "2026-10-12",
            "tech",
            "22200",
            "Plata facturii EAA 0045712 din 08.10.2026, laptop pentru proiect, TVA 3700.00",
            inv["tech"],
        )
        self.pay(
            "104",
            "2026-10-13",
            "office",
            "2460",
            "Plata facturii EAA 3302291 din 09.10.2026, rechizite, TVA 410.00",
            inv["office"],
        )
        # deplasare: avans în numerar și decontul de avans
        elena = self.ids["persons"]["Ciobanu Elena"]
        self.treasury("cash_payment", "advance_issue", "2026-10-14", "200", "Avans pentru deplasare la Cahul (atelier cu tinerii)",
                      person_id=elena, account_id=self.acc("226"))  # fmt: skip
        self.treasury(
            "cash_receipt",
            "from_bank",
            "2026-10-14",
            "1500",
            "Ridicare numerar pentru deplasări",
            bank_account_id=self.ids["bank"],
        )
        self.treasury("cash_payment", "advance_issue", "2026-10-14", "1300", "Avans pentru deplasare — transport și cazare",
                      person_id=elena, account_id=self.acc("226"))  # fmt: skip
        ar = self.post("/treasury/docs", {"kind": "advance_report", "doc_date": "2026-10-17", "person_id": elena, "account_id": self.acc("226"),
                                          "purpose": "Decont de avans: deplasare la Cahul 15–16.10.2026", "lines": [
            {"description": "Bilete autocar Chișinău – Cahul – Chișinău", "amount": "380", "line_kind": "service", "budget_line_id": L["5.1"]},
            {"description": "Cazare hotel, 1 noapte", "amount": "750", "line_kind": "service", "budget_line_id": L["5.1"]},
            {"description": "Diurnă 2 zile", "amount": "250", "line_kind": "service", "budget_line_id": L["5.1"]}]})  # fmt: skip
        self.post(f"/treasury/docs/{ar['document_id']}/post")
        self.treasury("cash_receipt", "advance_return", "2026-10-17", "120", "Restituirea avansului neutilizat",
                      person_id=elena, account_id=self.acc("226"))  # fmt: skip
        self.treasury(
            "bank_payment",
            "bank_fee",
            "2026-10-31",
            "85",
            "Comisioane bancare, octombrie 2026",
            account_id=self.acc("716"),
            grant_id=g,
            budget_line_id=self.ids["lines"]["6.1"],
        )
        self.log(
            "✓ octombrie: tranșa 12 000 EUR, conversia, cotizațiile, 4 facturi plătite (laptop — mijloc fix), avans și decont, comisioane"
        )
        self.payroll(10)
        self.close_month(10)

    def november(self) -> None:
        g = self.ids["grant"]
        inv = {
            "rent": self.invoice(
                "1001902",
                "2026-11-02",
                "rent",
                [
                    (
                        "Chiria oficiului, noiembrie 2026 (45 m²)",
                        "10800",
                        "service",
                        "2.1",
                        1,
                    )
                ],
            ),
            "net": self.invoice(
                "2210590",
                "2026-11-05",
                "net",
                [
                    (
                        "Internet 100 Mbps și telefonie fixă, noiembrie",
                        "720",
                        "service",
                        "2.2",
                        1,
                    )
                ],
            ),
            "training": self.invoice(
                "0000318",
                "2026-11-21",
                "training",
                [
                    (
                        "Închirierea sălii de conferințe, 2 zile (20–21.11.2026)",
                        "7200",
                        "service",
                        "3.1",
                        2,
                    ),
                    (
                        "Pauze de cafea și prânz, 25 participanți × 2 zile",
                        "15000",
                        "service",
                        "3.1",
                        50,
                    ),
                ],
            ),
        }
        self.ids["inv_training"] = inv["training"]
        self.treasury("bank_transfer", "conversion", "2026-11-03", "4000", "Vânzarea a 4 000 EUR pentru cheltuielile proiectului",
                      bank_account_id=self.ids["bank_eur"], bank_account_to_id=self.ids["bank"], currency="EUR",
                      exchange_rate=RATES["2026-11-03"], amount_to="77800", exchange_rate_to="1", grant_id=self.ids["grant"],
                      account_id=self.acc("717"))  # cursul băncii 19.45  # fmt: skip
        self.pay(
            "105",
            "2026-11-06",
            "rent",
            "10800",
            "Plata facturii EAA 1001902 din 02.11.2026, chiria noiembrie 2026, TVA 1800.00",
            inv["rent"],
        )
        self.pay(
            "106",
            "2026-11-09",
            "net",
            "720",
            "Plata facturii EAA 2210590 din 05.11.2026, internet noiembrie, TVA 120.00",
            inv["net"],
        )
        self.pay(
            "107",
            "2026-11-24",
            "training",
            "11100",
            "Avans 50% pentru factura EAA 0000318 din 21.11.2026, atelierul de instruire",
            inv["training"],
        )
        # darea în folosință a rechizitelor (12 seturi din 20) — casarea pe cheltuielile proiectului
        wo = self.post("/stocks/docs", {"kind": "writeoff", "doc_date": "2026-11-30", "doc_number": "BC-1", "grant_id": g,
                                        "note": "Rechizite date în folosință echipei proiectului și participanților la atelier",
                                        "lines": [{"stock_item_id": self.ids["item"], "quantity": "12", "amount": "1476"}]})  # fmt: skip
        self.post(f"/stocks/docs/{wo['id']}/post")
        # concediu de odihnă — Munteanu Victor, 5 zile lucrătoare
        self.post("/l5/absences", {"kind": "vacation", "contract_id": self.ids["contracts"]["Munteanu Victor"],
                                   "start_date": "2026-11-16", "end_date": "2026-11-20", "number": "15-c"})  # fmt: skip
        # activitate economică: servicii de consultanță prestate unui client
        sale = self.post("/sales/invoices", {"series": "AA", "doc_date": "2026-11-25", "counterparty_id": self.ids["cp"]["client"],
                                             "currency": "MDL", "notes": "Contract de prestări servicii nr. 7 din 01.11.2026", "lines": [
            {"description": "Servicii de instruire: managementul proiectelor comunitare, 12 ore", "unit": "oră", "quantity": "12",
             "unit_price": "750", "vat_rate": "0", "vat_regime": "exempt", "revenue_type": "economic", "grant_id": self.ids["own"]}]})  # fmt: skip
        self.post(f"/sales/invoices/{sale['document_id']}/post")
        self.treasury("bank_receipt", "customer", "2026-11-28", "9000", "Plata pentru servicii de instruire conform facturii AA",
                      counterparty_id=self.ids["cp"]["client"])  # fmt: skip
        self.treasury(
            "bank_payment",
            "bank_fee",
            "2026-11-30",
            "92",
            "Comisioane bancare, noiembrie 2026",
            account_id=self.acc("716"),
            grant_id=g,
            budget_line_id=self.ids["lines"]["6.1"],
        )
        self.log(
            "✓ noiembrie: 3 facturi, plăți (inclusiv avans 50%), concediu de odihnă, servicii prestate și încasate"
        )
        self.payroll(11)
        self.close_month(11)

    def december(self) -> None:
        self.treasury("bank_receipt", "tranche", "2026-12-01", "9000", "Tranșa II conform acordului de grant nr. OC-14/2026",
                      bank_account_id=self.ids["bank_eur"], currency="EUR", exchange_rate=RATES["2026-12-01"], grant_id=self.ids["grant"],
                      counterparty_id=self.ids["cp"]["donor"])  # fmt: skip
        self.pay(
            "108",
            "2026-12-02",
            "training",
            "11100",
            "Achitarea finală a facturii EAA 0000318 din 21.11.2026",
            self.ids.get("inv_training"),
        )
        self.log("✓ decembrie: tranșa II (9 000 EUR), achitarea finală a instruirii")

    # ───────── 6. salarii ─────────

    def payroll(self, month: int) -> None:
        period = f"{YEAR}-{month:02d}"
        new = self.get(f"/timesheets/new?year={YEAR}&month={month}")
        keys = ("year", "month", "period_kind", "period_from", "period_to", "grant_id", "doc_number", "doc_date",
                "approver_name", "approver_position", "comment")  # fmt: skip
        body = {
            **{k: new[k] for k in keys if k in new},
            "approver_name": self.approver[0],
            "approver_position": self.approver[1],
            "rows": [
                {
                    k: r[k]
                    for k in (
                        "contract_id",
                        "grant_id",
                        "budget_line_id",
                        "description",
                        "share",
                        "cells",
                    )
                }
                for r in new["rows"]
            ],
        }
        if body["rows"]:
            ts = self.post("/timesheets", body)
            self.post(f"/timesheets/{ts['id']}/validate")
        run = self.post(f"/month-close/{YEAR}/{month}/steps/payroll/run")
        step = next(s for s in run["steps"] if s["step"] == "payroll")
        if step["status"] != "done":
            raise DemoError(f"Salariile {period}: {step}")
        sheet = self.get(f"/payroll/{YEAR}/{month}")
        t = sheet["totals"]
        # plata cumulată a impozitelor la trezorerie (IBAN-ul se alege după impozit) și salariile pe card
        nr = 200 + month * 10
        for i, kind in enumerate(("income_tax", "cnas", "cnam")):
            gp = self.post(f"/payroll/{YEAR}/{month}/grouped-payments", {
                "tax_kind": kind, "bank_account_id": self.ids["bank"], "doc_number": str(nr + i), "doc_date": f"{YEAR}-{month + 1:02d}-05"
                if month < 12 else f"{YEAR}-12-28", "counterparty_id": self.ids["cp"]["mf"]})  # fmt: skip
            self.post(f"/payment-orders/{gp['document_id']}/post")
        ps = self.post("/l5/pay-sheets", {"kind": "bank", "year": YEAR, "month": month, "sheet_date": f"{YEAR}-{month + 1:02d}-05",
                                          "number": f"BS-{month}", "project_id": self.ids["salary_project"]})  # fmt: skip
        self.post(f"/l5/pay-sheets/{ps['id']}/issue")
        self.post(
            f"/l5/pay-sheets/{ps['id']}/pay", {"pay_date": f"{YEAR}-{month + 1:02d}-05"}
        )
        self.log(
            f"✓ salarii {period}: brut {t.get('gross')}, net {t.get('net')}, IV {t.get('income_tax')}; plăți la trezorerie și pe card"
        )

    # ───────── 7. închiderea lunii ─────────

    def close_month(self, month: int) -> None:
        """Pașii închiderii în ordine: amortizarea, apoi ceilalți; repartizarea comună — nu (nu sunt cheltuieli comune)."""
        self.post(f"/month-close/{YEAR}/{month}/depreciation/run")
        done, problems = [], []
        for step in self.get(f"/month-close/{YEAR}/{month}")["steps"]:
            name = step["step"]
            if (
                name in ("depreciation", "payroll", "grant_allocation")
                or step["status"] == "done"
            ):
                continue
            r = self.post(f"/month-close/{YEAR}/{month}/steps/{name}/run")
            s = next(x for x in r["steps"] if x["step"] == name)
            done.append(name)
            if s["status"] not in ("done", "not_needed"):
                problems.append(f"{name}: {s['status']} {s.get('issues')}")
        if problems:
            raise DemoError(f"Închiderea {month:02d}.{YEAR}: " + "; ".join(problems))
        self.log(
            f"✓ închiderea lunii {month:02d}.{YEAR}: amortizarea și {len(done)} pași, verificările fără erori"
        )

    # ───────── 8. rapoartele ─────────

    def report_ids(self) -> dict[str, str]:
        return {"{grant_id}": self.ids["grant"], "{person_id}": self.ids["persons"]["Ciobanu Elena"],
                "{schedule_id}": self.ids["schedule"], "{contract_id}": self.ids["contracts"]["Ciobanu Elena"]}  # fmt: skip

    def reports(self) -> list[tuple[str, int, str]]:
        """Fiecare GET al organizației (cu anul, luna, trimestrul înlocuite) — fără 5xx; lista erorilor."""
        from app.main import app

        subst = {
            "{year}": str(YEAR),
            "{month}": "11",
            "{quarter}": "4",
            "{fmt}": "xlsx",
        }
        ids = self.report_ids()
        errors, count = [], 0
        for route in app.routes:
            path = getattr(route, "path", "")
            if "GET" not in getattr(route, "methods", set()) or not path.startswith(
                "/organizations/{organization_id}"
            ):
                continue
            rest = path.replace("/organizations/{organization_id}", "")
            for k, v in {**subst, **ids}.items():
                rest = rest.replace(k, v)
            if "{" in rest or "/bnm" in rest or "google" in rest:
                continue
            q = "?year=2026&month=11&date_from=2026-10-01&date_to=2026-11-30&period_from=2026-10-01&period_to=2026-11-30&on=2026-11-30"
            r = self.c.get(f"{self.o}{rest}{q}", headers=self.h)
            count += 1
            if r.status_code >= 500:
                errors.append((rest, r.status_code, r.text[:200]))
        self.log(
            f"✓ rapoarte și liste: {count} verificate, {len(errors)} cu erori de server"
        )
        return errors

    def run(self) -> None:
        self.organization()
        self.grants()
        self.partners()
        self.staff()
        self.october()
        self.november()
        self.december()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--email", default=os.environ.get("DEMO_EMAIL"))
    p.add_argument("--password", default=os.environ.get("DEMO_PASSWORD"))
    p.add_argument("--idno", default=ORG_IDNO)
    p.add_argument("--no-reports", action="store_true")
    a = p.parse_args()
    if not a.email or not a.password:
        sys.exit(
            "Indicați --email și --password (sau DEMO_EMAIL / DEMO_PASSWORD în .env)."
        )
    if not re.fullmatch(r"\d{13}", a.idno):
        sys.exit("IDNO are 13 cifre")
    from app.main import app

    with TestClient(app) as client:
        demo = Demo(client, a.email, a.password, a.idno)
        try:
            demo.run()
        except DemoError as e:
            sys.exit(f"✗ {e}")
        errors = [] if a.no_reports else demo.reports()
    for path, code, text in errors:
        print(f"  ✗ {code} {path}: {text}")
    print(f"\nGata. Intrați în aplicație și alegeți organizația „{ORG_NAME}”.")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
