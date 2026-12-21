"""Baze demonstrative pentru celelalte tipuri de entități: `python -m app.demo_entitati [srl srl_tva ii gt]`.

Ca baza ONG (`app.demo_ong`), totul trece prin API-ul aplicației, pe octombrie – noiembrie 2026:
- **srl** — SRL neplătitor de TVA (atelier de mobilă): materiale, chirie, vânzări fără TVA, un angajat;
- **srl_tva** — SRL plătitor de TVA (comerț cu ridicata): mărfuri cumpărate cu TVA 20%, vânzări cu TVA 20%,
  registrul TVA și TVA12, un angajat;
- **ii** — întreprindere individuală, partidă simplă (reparații): piese, servicii, încasări în numerar și pe cont;
  registrul-jurnal de venituri și cheltuieli se formează din încasări și plăți;
- **gt** — gospodărie țărănească, partidă simplă: îngrășăminte, vânzarea merelor și a prunelor.

Fiecare: organizația din expert (planul de conturi, funcționalitățile după tip), contrapartide cu IBAN,
documentele lunilor, salariile cu plata la trezorerie (unde sunt angajați), închiderea lunilor și verificarea
tuturor rapoartelor fără erori de server. Datele sunt fictive (IDNO-uri 1099…, verificate să nu fie în registrul
public), corecte ca format. A doua rulare nu dublează: organizația cu același IDNO există deja → se oprește.

    python -m app.demo_entitati                 # toate patru, utilizatorul din DEMO_EMAIL / DEMO_PASSWORD
    python -m app.demo_entitati srl_tva gt --email a@b.md --password ...
"""

import argparse
import calendar
import os
import re
import sys
from dataclasses import dataclass, field, replace

from fastapi.testclient import TestClient

from app.demo_ong import TREASURY, TREASURY_ACCOUNTS, YEAR, Demo, DemoError, _control, iban, idno


@dataclass(frozen=True)
class Partner:
    name: str
    code: str
    iban: str
    address: str
    vat_code: str | None = None


@dataclass(frozen=True)
class Spec:
    key: str
    title: str  # denumirea organizației
    entity_type: str
    vat: bool
    org_idno: str
    caem: str
    director: tuple[str, str]  # nume, funcția (aprobă pontajul)
    address: str
    cuatm: str
    activities: tuple[str, ...]
    partners: dict[str, Partner]
    employees: tuple[tuple[str, ...], ...] = ()  # nume, IDNP (bază), CPAS, funcția, salariul[, contul de cheltuieli]
    tax_regime: str | None = None
    opening_bank: str = "20000"  # soldul inițial al contului bancar la 30.09
    notes: list[str] = field(default_factory=list)


def _p(name: str, base: str, bank: str, address: str, vat: str | None = None) -> Partner:
    return Partner(name, idno("1099" + base), iban(bank, "0000000225" + base), address, vat)


SPECS: dict[str, Spec] = {
    "srl": Spec(
        "srl", "„Atelier Mobilă Nouă” SRL", "srl", False, idno("109963000001"), "31.09", ("Rusu Mihai", "Administrator"),
        "MD-2068, mun. Chișinău, str. Industrială 14", "0100", ("production", "services"),
        {"pal": _p("„Lemn-Plac Import” SRL", "70000101", "AG", "mun. Chișinău, str. Uzinelor 8"),
         "rent": _p("„Hala Industrială Nord” SRL", "70000202", "ML", "mun. Chișinău, str. Industrială 10"),
         "client": _p("„Cafenea La Fântână” SRL", "70000303", "VI", "or. Orhei, str. Vasile Lupu 21")},
        (("Ceban Ion", "209900005551", "005678901", "Tâmplar", "9500", "811"),),  # salariul de producție pe 811
        opening_bank="30000",
    ),  # fmt: skip
    "srl_tva": Spec(
        "srl_tva", "„Agro-Distribuție Nord” SRL", "srl", True, idno("109963000002"), "46.39", ("Bejan Aurel", "Director"),
        "MD-3100, mun. Bălți, str. Ștefan cel Mare 120", "0300", ("wholesale",),
        {"supplier": _p("„Conserve Prut” SRL", "70000404", "AG", "or. Ungheni, str. Fabricii 2", "0400404"),
         "rent": _p("„Depozit Logistic Bălți” SRL", "70000505", "MO", "mun. Bălți, str. Decebal 140", "0500505"),
         "shop": _p("„Market Familia” SRL", "70000606", "EX", "or. Fălești, str. Independenței 5", "0600606"),
         "shop2": _p("„Magazin Mixt Râșcani” SRL", "70000707", "VI", "or. Râșcani, str. Alexandru cel Bun 9", "0700707")},
        (("Sârbu Natalia", "209900006662", "006789012", "Manager vânzări", "12500"),),
        opening_bank="60000",
    ),  # fmt: skip
    "ii": Spec(
        "ii", "Întreprinderea Individuală „Service Electro Vlad”", "ii", False, idno("109963000003"), "95.22",
        ("Vlad Sergiu", "Titular"), "MD-6801, or. Ialoveni, str. Alexandru cel Bun 40", "5501", ("services",),
        {"parts": _p("„Piese Electro Depozit” SRL", "70000808", "AG", "mun. Chișinău, str. Calea Basarabiei 18"),
         "client": _p("„Pensiunea Valea Codrilor” SRL", "70000909", "ML", "s. Costești, r. Ialoveni")},
    ),  # fmt: skip
    "gt": Spec(
        "gt", "Gospodăria Țărănească „Livada Bunicului”", "gt", False, idno("109963000004"), "01.24",
        ("Moraru Petru", "Conducătorul gospodăriei"), "MD-3549, s. Pelivan, r. Orhei", "6401", ("agriculture",),
        {"agro": _p("„Agro-Chim Centru” SRL", "70001010", "AG", "or. Orhei, str. Eliberării 3"),
         "buyer": _p("„Fructe de Moldova Export” SRL", "70001111", "MO", "mun. Chișinău, str. Petricani 21"),
         "buyer2": _p("„Piața Agricolă Orhei” SRL", "70001212", "VI", "or. Orhei, str. Mitropolit Varlaam 1")},
    ),  # fmt: skip
}


class EntityDemo(Demo):
    def __init__(self, client: TestClient, email: str, password: str, spec: Spec, verbose: bool = True):
        super().__init__(client, email, password, spec.org_idno, verbose)
        self.spec = spec
        self.approver = spec.director
        self.ids.update({"persons": {}, "contracts": {}})

    # ───────── organizația, contrapartidele, personalul ─────────

    def organization(self) -> None:
        s = self.spec
        for ws in self.get("/workspaces"):
            for org in ws["organizations"]:
                if org.get("idno") == s.org_idno:
                    raise DemoError(f"Organizația cu IDNO {s.org_idno} există deja („{org['name']}”) — baza demo e deja creată.")
        self.ensure_fictitious([s.org_idno])
        r = self.post("/workspaces/wizard", {
            "name": f"Demo {s.key.upper()}", "organization_name": s.title, "idno": s.org_idno, "entity_type": s.entity_type,
            "vat_payer": s.vat, "vat_payer_from": f"{YEAR}-01-01" if s.vat else None, "has_employees": bool(s.employees),
            "activities": list(s.activities), "start_date": f"{YEAR}-10-01",
        })  # fmt: skip
        org = r["workspace"]["organizations"][0]
        self.o = f"/organizations/{org['id']}"
        self.ids["org"] = org["id"]
        self.ids["accounts"] = {a["code"]: a["id"] for a in self.get("/accounts")}
        info = self.get("/info")
        info.update({"cuatm": s.cuatm, "caem": s.caem, "director_name": s.director[0], "legal_address": s.address,
                     "registration_date": "2018-05-21", "registration_authority": "Agenția Servicii Publice"})  # fmt: skip
        if s.vat:
            info["vat_code"] = "0300063"
        self.put("/info", {k: v for k, v in info.items() if k != "legal_forms"})
        bank = self.post("/bank-accounts", {"iban": iban("AG", "0000000225" + s.org_idno[4:12]), "currency": "MDL",
                                            "account_id": self.acc("242")})  # fmt: skip
        self.ids["bank"] = bank["id"]
        # soldul inițial al băncii la începutul lucrului în program (30.09): fără el contul 242 ar intra pe minus
        # la primele plăți; contrapartida e rezultatul anilor precedenți (la partida simplă — 351)
        equity = "351" if s.entity_type in ("ii", "gt") else "332"
        self.put("/opening-balance-entry?post=true", {"balance_date": f"{YEAR}-09-30", "rows": [
            {"account_id": self.acc("242"), "debit": s.opening_bank, "subconto": {"bank_account_id": bank["id"]}},
            {"account_id": self.acc(equity), "credit": s.opening_bank}]})  # fmt: skip
        method = "partidă simplă" if s.entity_type in ("ii", "gt") else "partidă dublă"
        self.log(f"✓ {s.title} (IDNO {s.org_idno}, {method}{', plătitor TVA' if s.vat else ''}), "
                 f"{r['accounts_created']} conturi, {', '.join(r['features'])}")  # fmt: skip

    def partners(self) -> None:
        s = self.spec
        self.ensure_fictitious([p.code for p in s.partners.values()])
        cps = {}
        for key, p in s.partners.items():
            cp = self.post("/counterparties", {"name": p.name, "idno": p.code, "address": p.address, "vat_code": p.vat_code})
            self.post(f"/l2/counterparties/{cp['id']}/bank-accounts", {"iban": p.iban})
            cps[key] = cp["id"]
        if s.employees:
            mf = self.post("/counterparties", {"name": TREASURY[0], "idno": TREASURY[1],
                                               "address": "mun. Chișinău, str. Constantin Tănase 7"})  # fmt: skip
            for acc_iban, purpose, kind in TREASURY_ACCOUNTS:
                self.post(f"/l2/counterparties/{mf['id']}/bank-accounts", {"iban": acc_iban, "purpose": purpose, "tax_kind": kind})
            cps["mf"] = mf["id"]
        self.ids["cp"] = cps
        self.log(f"✓ {len(cps)} contrapartide cu IBAN")

    def staff(self) -> None:
        if not self.spec.employees:
            return
        sch = self.post("/work-schedules", {"name": "Normă întreagă 40 ore", "mode": "weekly", "week_hours": "40", "days_per_week": 5})
        self.ids["schedule"] = sch["id"]
        start = f"{YEAR}-10-01"
        for n, (name, idnp, cpas, position, gross, *expense) in enumerate(self.spec.employees, 1):
            p = self.post("/persons", {"full_name": name, "idnp": _control(idnp), "cpas": cpas})
            self.post("/l5/hr-orders", {"kind": "hire", "order_date": start, "person_id": p["id"], "number": f"{n}-p",
                                        "position": position, "gross_amount": gross})  # fmt: skip
            c = next(x for x in self.get("/contracts") if x["person_id"] == p["id"])
            body = {k: v for k, v in c.items() if k not in ("id", "person_name")}
            body.update({"number": f"CIM-{n:02d}/{YEAR}", "schedule_id": sch["id"], "funding": [],
                         "exemptions": [{"kind": "personal", "valid_from": start}]})  # fmt: skip
            c = self.put(f"/contracts/{c['id']}", body)
            self.ids["persons"][name], self.ids["contracts"][name] = p["id"], c["id"]
            if expense:  # parametrii de contabilizare a salariului: salariul și CNAS pe contul ales (ex. 811 producție)
                self.put("/l5/accounting-params", {"scope": "person", "ref_key": p["id"], "valid_from": start,
                                                   "expense_account": expense[0], "note": f"{position}: cost de producție"})  # fmt: skip
        sp = self.post("/l5/salary-projects", {"name": "Carduri salariale", "bank_account_id": self.ids["bank"],
                                               "agreement_number": "SP-7/2026", "agreement_date": "2026-09-25",
                                               "commission_percent": "0.5", "file_format": "csv"})  # fmt: skip
        for i, pid in enumerate(self.ids["persons"].values(), 1):
            self.put("/l5/person-accounts", {"project_id": sp["id"], "person_id": pid, "opened_on": f"{YEAR}-10-01",
                                             "iban": iban("AG", f"0000000225179{i + 50:05d}"), "card_number": f"4140 •••• •••• 20{i:02d}"})  # fmt: skip
        self.ids["salary_project"] = sp["id"]
        self.log(f"✓ angajări: {', '.join(e[0] for e in self.spec.employees)} (ordin, CIM, grafic, card salarial)")

    # ───────── documentele ─────────

    def purchase(self, number: str, day: str, partner: str, lines: list[tuple]) -> str:
        """Factura furnizorului: rânduri (descriere, suma cu TVA inclusă, felul, cota TVA sau None, cantitate[, articolul de stoc])."""
        body = {"doc_number": number, "series": "EAA", "doc_date": day, "counterparty_id": self.ids["cp"][partner], "lines": [
            {"description": d, "amount": a, "line_kind": k, "vat_rate": v, "quantity": q, "put_into_use": k == "fixed_asset",
             "stock_item_id": self.ids.get("items", {}).get(item[0]) if item else None}
            for d, a, k, v, q, *item in lines]}  # fmt: skip
        doc = self.post("/invoices", body)
        self.post(f"/invoices/{doc['document_id']}/post")
        return doc["document_id"]

    def sale(self, day: str, partner: str, lines: list[tuple], series: str = "AA") -> str:
        """Factura emisă: rânduri (descriere, unitatea, cantitatea, prețul fără TVA[, articolul de stoc])."""
        rate = "20" if self.spec.vat else "0"
        sale = self.post("/sales/invoices", {"series": series, "doc_date": day, "counterparty_id": self.ids["cp"][partner], "lines": [
            {"description": d, "unit": u, "quantity": q, "unit_price": p, "vat_rate": rate,
             "vat_regime": "taxable" if self.spec.vat else "exempt", "revenue_type": "economic",
             "stock_item_id": self.ids.get("items", {}).get(item[0]) if item else None} for d, u, q, p, *item in lines]})  # fmt: skip
        self.post(f"/sales/invoices/{sale['document_id']}/post")
        return sale["document_id"]

    def manual(self, day: str, number: str, note: str, lines: list[tuple[str, str, str, str]]) -> None:
        self.post("/manual-operations", {"doc_date": day, "number": number, "note": note, "basis": "Notă de contabilitate",
                                         "lines": [{"debit": dt, "credit": kt, "amount": a, "description": t} for dt, kt, a, t in lines]})  # fmt: skip

    def receive(self, day: str, partner: str, amount: str, purpose: str, cash: bool = False) -> None:
        kind = "cash_receipt" if cash else "bank_receipt"
        self.treasury(kind, "customer", day, amount, purpose, counterparty_id=self.ids["cp"][partner])

    def fee(self, day: str, amount: str) -> None:
        self.treasury("bank_payment", "bank_fee", day, amount, f"Comisioane bancare, {day[5:7]}.{YEAR}", account_id=self.acc("713"))

    def month(self, m: int) -> None:
        getattr(self, f"m_{self.spec.key}")(m)
        if self.spec.employees:
            self.payroll(m)
        else:  # fără angajați: pasul salariilor se execută gol (închiderea conturilor îl cere)
            self.post(f"/month-close/{YEAR}/{m}/steps/payroll/run")
        if after := getattr(self, f"m_{self.spec.key}_after_payroll", None):
            after(m)
        self.close_month(m)

    def m_srl(self, m: int) -> None:
        d = lambda day: f"{YEAR}-{m:02d}-{day:02d}"  # noqa: E731
        if m == 10:  # nomenclatorul: materialele (211) și produsul finit (216)
            self.ids["items"] = {code: self.post("/stocks/items", {"code": code, "name": name, "unit": unit,
                                                                   "account_id": self.acc(acc)})["id"]
                                 for code, name, unit, acc in (("PAL18", "PAL melaminat 18 mm, stejar", "foaie", "211"),
                                                               ("CANT2", "Cant ABS 2 mm, rolă 100 m", "rolă", "211"),
                                                               ("MASA120", "Masă din stejar 120×80", "buc", "216"))}  # fmt: skip
        inv = self.purchase(f"10{m}11", d(3), "pal", [("PAL melaminat 18 mm, 2800×2070, stejar", "8400", "material", None, 12, "PAL18"),
                                                      ("Cant ABS 2 mm, rolă 100 m", "1300", "material", None, 4, "CANT2")])  # fmt: skip
        rent = self.purchase(f"20{m}22", d(1), "rent", [(f"Chiria atelierului, {m:02d}.{YEAR} (120 m²)", "9000", "service", None, 1)])
        self.pay(f"{m}01", d(6), "rent", "9000", f"Chiria atelierului pe {m:02d}.{YEAR}, factura EAA 20{m}22", rent)
        self.pay(f"{m}02", d(8), "pal", "9700", f"Achitarea materialelor, factura EAA 10{m}11", inv)
        self.fee(d(28), "45")
        self.log(f"✓ {m:02d}.{YEAR}: materiale și chirie (fără TVA), comisioane")

    def m_srl_after_payroll(self, m: int) -> None:
        """La sfârșitul lunii, după salarii: raportul de producție (materialele + salariul tâmplarului de pe 811),
        apoi vânzarea meselor (costul trece singur pe 711) și încasarea."""
        last = f"{YEAR}-{m:02d}-{calendar.monthrange(YEAR, m)[1]:02d}"
        # raportul de producție: consumul la cost mediu, mesele la costul efectiv (fără sume introduse)
        items = self.ids["items"]
        rp = self.post("/depozit/docs", {"kind": "prod_report", "doc_date": last, "note": "Mese din stejar 120×80", "lines": [
            {"stock_item_id": items["MASA120"], "quantity": "6", "extra": {"role": "output"}},
            {"stock_item_id": items["PAL18"], "quantity": "12", "extra": {"role": "material"}},
            {"stock_item_id": items["CANT2"], "quantity": "4", "extra": {"role": "material"}}]})  # fmt: skip
        self.post(f"/depozit/docs/{rp['id']}/post")
        self.sale(last, "client", [("Mobilier la comandă: mese din stejar 120×80", "buc", "6", "5200", "MASA120"),
                                    ("Montaj și livrare", "serv.", "1", "1800")])  # fmt: skip
        self.receive(last, "client", "33000", "Plata pentru mobilier conform facturii AA")
        self.log(f"✓ {m:02d}.{YEAR}: raport de producție (materiale + salariul tâmplarului), 6 mese vândute 33 000 lei, încasat")

    def m_srl_tva(self, m: int) -> None:
        d = lambda day: f"{YEAR}-{m:02d}-{day:02d}"  # noqa: E731
        if m == 10:  # capitalul social vărsat de asociat (Dt 242 — Kt 311); nomenclatorul mărfurilor (cont 217)
            self.ids["items"] = {code: self.post("/stocks/items", {"code": code, "name": name, "unit": "bax",
                                                                   "account_id": self.acc("217")})["id"]
                                 for code, name in (("MAZ400", "Mazăre verde conservată 400 g (bax 12 buc)"),
                                                    ("POR340", "Porumb dulce conservat 340 g (bax 12 buc)"))}  # fmt: skip
            self.treasury("bank_receipt", "other", d(1), "50000", "Vărsarea capitalului social conform deciziei asociatului unic",
                          account_id=self.acc("311"))  # fmt: skip
        goods = self.purchase(f"30{m}33", d(2), "supplier", [("Mazăre verde conservată 400 g (bax 12 buc)", "36000", "goods", "20", 300, "MAZ400"),
                                                             ("Porumb dulce conservat 340 g (bax 12 buc)", "24000", "goods", "20", 200, "POR340")])  # fmt: skip
        rent = self.purchase(f"40{m}44", d(1), "rent", [(f"Chiria depozitului, {m:02d}.{YEAR}", "14400", "service", "20", 1)])
        self.pay(f"{m}01", d(5), "rent", "14400", f"Chiria depozitului pe {m:02d}.{YEAR} (inclusiv TVA 2 400 lei)", rent)
        self.pay(f"{m}02", d(9), "supplier", "60000", f"Achitarea mărfurilor, factura EAA 30{m}33 (inclusiv TVA 10 000 lei)", goods)
        self.sale(d(15), "shop", [("Mazăre verde conservată 400 g (bax 12 buc)", "bax", "180", "190", "MAZ400"),
                                  ("Porumb dulce conservat 340 g (bax 12 buc)", "bax", "100", "165", "POR340")])  # fmt: skip
        self.sale(d(22), "shop2", [("Mazăre verde conservată 400 g (bax 12 buc)", "bax", "60", "195", "MAZ400")])
        self.receive(d(25), "shop", "60840", "Plata mărfurilor conform facturii AA")
        self.receive(d(29), "shop2", "14040", "Plata mărfurilor conform facturii AA")
        # costul mărfurilor vândute (Dt 711 — Kt 217) se înregistrează automat la vânzare, la costul mediu ponderat
        self.fee(d(30), "60")
        self.log(f"✓ {m:02d}.{YEAR}: mărfuri cu TVA 20% (deductibilă), vânzări cu TVA, încasări; comisioane")

    def m_ii(self, m: int) -> None:
        d = lambda day: f"{YEAR}-{m:02d}-{day:02d}"  # noqa: E731
        parts = self.purchase(f"50{m}55", d(4), "parts", [("Rezistențe pentru mașini de spălat", "1800", "material", None, 6),
                                                          ("Termostate și senzori", "1200", "material", None, 10)])  # fmt: skip
        self.pay(f"{m}01", d(7), "parts", "3000", f"Achitarea pieselor, factura EAA 50{m}55", parts)
        self.sale(d(18), "client", [("Reparația mașinilor de spălat industriale", "serv.", "3", "1500"),
                                    ("Deplasarea specialistului", "serv.", "1", "500")])  # fmt: skip
        self.receive(d(24), "client", "5000", "Plata reparațiilor conform facturii AA")
        self.sale(d(26), "client", [("Diagnosticarea frigiderului din bucătărie", "serv.", "1", "600")], series="AB")
        self.receive(d(26), "client", "600", "Plata în numerar pentru diagnosticare", cash=True)
        self.fee(d(30), "30")
        self.log(f"✓ {m:02d}.{YEAR}: piese plătite 3 000 lei, servicii 5 600 lei încasate (cont și numerar)")

    def m_gt(self, m: int) -> None:
        d = lambda day: f"{YEAR}-{m:02d}-{day:02d}"  # noqa: E731
        if m == 10:  # membrii (fictivi) și recolta
            for name, base, role, share in (("Moraru Petru", "209900007771", "head", "50"),
                                            ("Moraru Elena", "209900007772", "member", "30"),
                                            ("Moraru Andrei", "209900007773", "member", "20")):  # fmt: skip
                self.post("/gt/members", {"full_name": name, "idnp": _control(base), "role": role, "share_percent": share,
                                          "joined_on": "2018-05-21"})  # fmt: skip
            for day, crop, plot, area, qty in ((5, "Mere Golden Delicious", "Livada nr. 1", "2.5", "8400"),
                                               (7, "Mere Idared", "Livada nr. 2", "1.8", "5300"),
                                               (9, "Prune Stanley (uscate)", "Livada nr. 3", "0.6", "650")):  # fmt: skip
                self.post("/gt/harvests", {"harvest_date": d(day), "crop": crop, "plot": plot, "area_ha": area, "quantity": qty})
            agro = self.purchase("6010", d(2), "agro", [("Îngrășământ complex NPK 16-16-16, sac 50 kg", "7200", "material", None, 12),
                                                        ("Ladițe din plastic pentru fructe, 20 kg", "2400", "material", None, 80)])  # fmt: skip
            self.pay("1001", d(3), "agro", "9600", "Achitarea îngrășămintelor și ladițelor, factura EAA 6010", agro)
            self.sale(d(10), "buyer", [("Mere soiul Golden Delicious, calibru 70+", "kg", "8000", "6.50"),
                                       ("Mere soiul Idared, calibru 65+", "kg", "5000", "5.80")])  # fmt: skip
            self.receive(d(17), "buyer", "81000", "Plata pentru mere conform facturii AA")
        else:
            self.sale(d(5), "buyer2", [("Prune uscate, soiul Stanley", "kg", "600", "28")])
            self.receive(d(12), "buyer2", "16800", "Plata pentru prune uscate conform facturii AA")
        self.fee(d(30), "25")
        self.log(f"✓ {m:02d}.{YEAR}: {'îngrășăminte și ladițe, mere vândute și încasate' if m == 10 else 'prune uscate vândute și încasate'}")

    def report_ids(self) -> dict[str, str]:
        zero = "00000000-0000-0000-0000-000000000000"  # fără proiecte / angajați: rutele răspund „nu există”, nu 5xx
        person = next(iter(self.ids["persons"].values()), zero)
        contract = next(iter(self.ids["contracts"].values()), zero)
        return {"{grant_id}": zero, "{person_id}": person, "{schedule_id}": self.ids.get("schedule", zero), "{contract_id}": contract}

    def run(self, months: tuple[int, ...] = (10, 11)) -> None:
        self.organization()
        self.partners()
        self.staff()
        for m in months:
            self.month(m)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("kinds", nargs="*", help="srl, srl_tva, ii, gt (implicit toate)")
    p.add_argument("--idno", help="alt IDNO fictiv pentru organizație (doar cu un singur tip)")
    p.add_argument("--email", default=os.environ.get("DEMO_EMAIL"))
    p.add_argument("--password", default=os.environ.get("DEMO_PASSWORD"))
    p.add_argument("--no-reports", action="store_true")
    a = p.parse_args()
    if not a.email or not a.password:
        sys.exit("Indicați --email și --password (sau DEMO_EMAIL / DEMO_PASSWORD în .env).")
    if unknown := set(a.kinds) - set(SPECS):
        sys.exit(f"Tipuri necunoscute: {', '.join(sorted(unknown))} (srl, srl_tva, ii, gt)")
    if a.idno and (len(a.kinds) != 1 or not re.fullmatch(r"\d{13}", a.idno)):
        sys.exit("--idno (13 cifre) se dă împreună cu un singur tip")
    from app.main import app

    failed = False
    with TestClient(app) as client:
        for key in a.kinds or list(SPECS):
            spec = replace(SPECS[key], org_idno=a.idno) if a.idno else SPECS[key]
            demo = EntityDemo(client, a.email, a.password, spec)
            try:
                demo.run()
            except DemoError as e:
                print(f"✗ {SPECS[key].title}: {e}")
                failed = True
                continue
            for path, code, text in [] if a.no_reports else demo.reports():
                print(f"  ✗ {code} {path}: {text}")
                failed = True
    print("\nGata. Intrați în aplicație și alegeți organizația din „Bazele mele”.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
