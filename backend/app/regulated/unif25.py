"""UNIF25 — Declarația unificată a ÎI și GȚ (Ordinul SFS nr. 300 din 05.06.2025, în vigoare din perioada 2025).

Se depune anual, de ÎI / GȚ fără TVA și cu cel mult 5 salariați (în medie pe an). Aici se completează:

  Tabelul nr.1  impozitul pe venit:
      0101 venituri, 0102 cheltuieli   ← registrul-jurnal de venituri și cheltuieli (partida simplă) al anului;
                                         cheltuielile nedeductibile intră în 0102 și se ajustează în 030
      010 = 0101 − 0102; 040 = 010 + 020 − 030
      050 donații: suma declarată, cel mult 040 × 5% (art.36 CF); 060 = 040 × 0,2% (art.24 alin.(10) CF)
      0701 scutirile fondatorilor: cel mult rezultatul pozitiv 040 − 050 − 060
      070 = max(040 − 050 − 060 − 0701, 0); 100 = pierderea (fără semn)
      080 pierderi reportate, cel mult 070; 0901 = 070 − 080; 090 = 0901 − 0902
      120 = 090 × cota (art.15 CF: lit.a) 12% ÎI, lit.c) 7% GȚ) — anexa 1, rândul 1201 / 1202
      150 = 120 − 130; 170 = max(150 − 160, 0); 190 = 150 − 160 − 180 (pozitiv); 200 = 160 + 180 − 150 (pozitiv)
  Tabelul nr.3  plățile salariale ale anului, pe angajați (statele de plată calculate)
  Tabelul nr.7  taxele locale (documentele „Taxe locale” ale anului) și impozitele pe proprietate
                (impozitul funciar 14, impozitul pe bunurile imobiliare 15 — din obiectele impozabile)

Sumele introduse de contabil (ajustările 020 / 030, donațiile, scutirile, pierderile reportate, facilitățile,
trecerile în cont, plățile în rate) vin ca parametri; nu se ghicesc din contabilitate.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import crypto
from app.core.enums import EntityType
from app.localtax import service as lt
from app.localtax.models import LocalFeeDoc
from app.localtax.tl13 import ROWS as TL13_ROWS
from app.payroll.calc import rate_in_force
from app.payroll.models import Contract, PayrollEntry, PayrollPeriod, Person
from app.posting.engine import PostingError
from app.simple_ledger.router import build_journal
from app.workspaces.models import Organization

ZERO = Decimal(0)
CENT = Decimal("0.01")

INPUTS = {  # rândurile completate de contabil
    "020": "Ajustarea veniturilor (anexa 6)",
    "030": "Ajustarea cheltuielilor (anexa 7)",
    "050": "Donații și sponsorizări efectuate (înainte de plafonul de 5%)",
    "0701": "Scutirile fondatorilor (anexa 2)",
    "080": "Pierderi fiscale reportate din anii precedenți",
    "0902": "Venit scutit de impozitare (anexa 8)",
    "130": "Facilități din impozitul calculat (anexa 9)",
    "160": "Treceri în cont conform art.82 CF",
    "180": "Impozit achitat în rate în cursul anului (art.84 CF)",
}

TABLE1 = [  # cod, denumire (forma UNIF25, Tabelul nr.1), nivel, rând calculat
    ("010", "Profitul (pierderi) obținut în perioada gestionară până la impozitare (rd.0101 − rd.0102)", 0, True),
    ("0101", "Suma totală a veniturilor (clasa „Venituri”)", 1, False),
    ("0102", "Suma totală a cheltuielilor (clasa „Cheltuieli”)", 1, False),
    ("020", "Ajustarea veniturilor conform legislației fiscale (anexa 6)", 0, False),
    ("030", "Ajustarea cheltuielilor conform legislației fiscale (anexa 7)", 0, False),
    ("040", "Venitul (pierderi) obținut în perioada fiscală, cu ajustări (rd.010 + rd.020 − rd.030)", 0, True),
    ("050", "Donații în scopuri filantropice și sponsorizări, în limitele stabilite (rd.040 × 5%)", 0, False),
    ("060", "Cheltuieli neconfirmate documentar, în limitele stabilite (rd.040 × 0,2%)", 0, True),
    ("0701", "Suma scutirilor acordate fondatorilor (anexa 2)", 0, False),
    ("070", "Venitul impozabil fără pierderile anilor precedenți (rd.040 − rd.050 − rd.060 − rd.0701)", 0, True),
    ("080", "Pierderi fiscale reportate, permise spre deducere în perioada curentă", 0, False),
    ("0901", "Venitul impozabil până la aplicarea facilităților fiscale (rd.070 − rd.080)", 0, True),
    ("0902", "Suma venitului scutit de impozitare (anexa 8)", 0, False),
    ("090", "Suma venitului impozabil (rd.0901 − rd.0902)", 0, True),
    ("100", "Suma pierderilor fiscale (rezultatul negativ al rd.070, fără semn)", 0, True),
    ("120", "Suma impozitului pe venit (anexa 1)", 0, True),
    ("130", "Facilități acordate din suma calculată a impozitului (anexa 9)", 0, False),
    ("150", "Impozitul pe venit în perioada fiscală curentă, exceptând facilitățile (rd.120 − rd.130)", 0, True),
    ("160", "Trecerile în cont a impozitului conform art.82 CF", 0, False),
    ("170", "Impozitul pasibil reflectării în „Contul curent al contribuabilului” (rd.150 − rd.160)", 0, True),
    ("180", "Impozitul achitat pe parcursul perioadei fiscale (în rate, art.84 CF)", 0, False),
    ("190", "Total impozitul pe venit spre plată (rd.150 − rd.160 − rd.180)", 0, True),
    ("200", "Suma plății în plus a impozitului pe venit (rd.160 + rd.180 − rd.150)", 0, True),
]

# Tabelul nr.7: rândurile 1–13 (taxele locale, clasificația bugetară) — ordinea formularului
TABLE7_FEES = [
    ("1", "114412"), ("2", "142211"), ("3", "114414"), ("4", "114423"), ("5", "114418"), ("6", "114411"),
    ("7", "114421"), ("8", "114422"), ("9", "114413"), ("10", "114416"), ("11", "114415"), ("12", "114611"),
    ("13", "114633"),
]  # fmt: skip
FEE_NAMES = {k: n for _, _, k, n, _ in TL13_ROWS} | {
    "114611": "Taxa pentru apă",
    "114633": "Taxa pentru folosirea drumurilor de către autovehiculele înmatriculate în Republica Moldova",
}
PROPERTY_ROWS = [
    ("14a", "Impozitul funciar: terenuri cu destinație agricolă, altele decât pășuni și fânețe; terenuri ocupate de obiecte acvatice (113161)"),
    ("14b", "Impozitul funciar: terenuri cu destinație neagricolă, neevaluate de organele cadastrale, conform valorii estimate (113161)"),
    ("14c", "Impozitul funciar: terenuri destinate pășunilor și fânețelor (113161)"),
    ("15a", "Impozitul pe bunurile imobiliare impozitate după valoarea estimată (113230)"),
    ("15b", "Impozitul pe bunurile imobiliare impozitate după valoarea contabilă (113210)"),
]


def _q(v: Decimal) -> Decimal:
    return v.quantize(CENT, ROUND_HALF_UP)


@dataclass
class Unif25:
    year: int
    header: dict
    table1: dict[str, Decimal]
    rate: Decimal
    table3: list[dict] = field(default_factory=list)
    table7: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class Unif25Error(Exception):
    pass


def build(db: Session, organization_id: uuid.UUID, year: int, inputs: dict[str, Decimal] | None = None) -> Unif25:
    org = db.get(Organization, organization_id)
    if org.entity_type not in (EntityType.ii, EntityType.gt):
        raise Unif25Error("Declarația unificată UNIF25 se depune de întreprinderile individuale și gospodăriile țărănești")
    inputs = {k: _q(Decimal(v)) for k, v in (inputs or {}).items() if k in INPUTS and v not in (None, "")}
    start, end = date(year, 1, 1), date(year, 12, 31)
    gt = org.entity_type == EntityType.gt
    try:
        rate = rate_in_force(db, "GT_INCOME_TAX" if gt else "INCOME_TAX", None, end).value
    except PostingError:
        rate = Decimal(7 if gt else 12)
    header = {"category": "B" if gt else "A", "year": str(year), "idno": org.idno, "name": org.name,
              "cuatm": org.cuatm, "caem": org.caem}  # fmt: skip
    j = build_journal(db, organization_id, start, end)
    t: dict[str, Decimal] = {"0101": _q(j.income), "0102": _q(j.expense)}
    out = Unif25(year, header, t, rate)
    nondeductible = _q(j.expense - j.deductible_expense)
    t["010"] = t["0101"] - t["0102"]
    t["020"] = inputs.get("020", ZERO)
    t["030"] = inputs.get("030", -nondeductible)  # micșorarea cheltuielilor cu cele nedeductibile din registru
    t["040"] = t["010"] + t["020"] - t["030"]
    pos = max(t["040"], ZERO)
    t["050"] = min(inputs.get("050", ZERO), _q(pos * Decimal("0.05")))
    t["060"] = _q(pos * Decimal("0.002"))
    t["0701"] = min(inputs.get("0701", ZERO), max(t["040"] - t["050"] - t["060"], ZERO))
    raw070 = t["040"] - t["050"] - t["060"] - t["0701"]
    t["070"] = max(raw070, ZERO)
    t["100"] = max(-raw070, ZERO)
    t["080"] = min(inputs.get("080", ZERO), t["070"])
    t["0901"] = t["070"] - t["080"]
    t["0902"] = min(inputs.get("0902", ZERO), t["0901"])
    t["090"] = t["0901"] - t["0902"]
    t["120"] = _q(t["090"] * rate / 100)
    t["130"] = min(inputs.get("130", ZERO), t["120"])
    t["150"] = t["120"] - t["130"]
    t["160"] = inputs.get("160", ZERO)
    t["170"] = max(t["150"] - t["160"], ZERO)
    t["180"] = inputs.get("180", ZERO)
    t["190"] = max(t["150"] - t["160"] - t["180"], ZERO)
    t["200"] = max(t["160"] + t["180"] - t["150"], ZERO)
    if nondeductible and "030" not in inputs:
        out.warnings.append(f"Cheltuielile nedeductibile din registru ({nondeductible}) sunt scăzute în rd.030")
    if inputs.get("050", ZERO) > t["050"]:
        out.warnings.append(f"Donațiile depășesc plafonul de 5%: se deduc doar {t['050']}")

    # Tabelul nr.3 — salariile anului, pe angajat
    per: dict[uuid.UUID, dict] = {}
    rows = db.execute(
        select(PayrollEntry, Person)
        .join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
        .join(Contract, Contract.id == PayrollEntry.contract_id)
        .join(Person, Person.id == Contract.person_id)
        .where(PayrollPeriod.organization_id == organization_id, PayrollPeriod.year == year)
        .order_by(Person.full_name)
    ).all()
    for e, p in rows:
        r = per.setdefault((p.id, e.income_code), {
            "idnp": crypto.decrypt(p.idnp_enc), "name": p.full_name, "income_code": e.income_code, "income": ZERO,
            "personal": ZERO, "dependents": ZERO, "cnam": ZERO, "tax": ZERO,
        })  # fmt: skip
        r["income"] += e.gross or ZERO
        r["personal"] += e.personal_exemption or ZERO
        r["dependents"] += e.dependents_exemption or ZERO
        r["cnam"] += e.cnam_employee or ZERO
        r["tax"] += e.income_tax or ZERO
    for n, r in enumerate(per.values(), 1):
        out.table3.append({"no": n, **{k: (str(v) if isinstance(v, Decimal) else v) for k, v in r.items()},
                           "exemptions": str(r["personal"] + r["dependents"])})  # fmt: skip

    # Tabelul nr.7 — taxele locale din documentele anului și impozitele pe proprietate
    by_class = {k: c for _, c, k, _, _ in TL13_ROWS}
    fees: dict[str, list[Decimal]] = {}
    for doc in db.scalars(select(LocalFeeDoc).where(LocalFeeDoc.organization_id == organization_id, LocalFeeDoc.year == year)):
        for ln in doc.lines or []:
            klass = next((k for k, c in by_class.items() if c == ln.get("code")), None)
            if klass is None:
                continue
            qty, r = Decimal(str(ln.get("qty") or 0)), Decimal(str(ln.get("rate") or 0))
            fac = Decimal(str(ln.get("facilities") or 0))  # total, include și facilitățile locale
            acc = fees.setdefault(klass, [ZERO, ZERO, ZERO])
            acc[0] = max(acc[0], qty)  # baza (numărul/suprafața) nu se adună pe semestre
            acc[1] += _q(qty * r)
            acc[2] += fac
    for no, klass in TABLE7_FEES:
        base, calc, fac = fees.get(klass, [ZERO, ZERO, ZERO])
        out.table7.append({"no": no, "code": klass, "name": f"{FEE_NAMES.get(klass, '')} ({klass})", "base": str(base),
                           "calculated": str(calc), "facilities": str(fac), "payable": str(max(calc - fac, ZERO))})  # fmt: skip
    prop: dict[str, list[Decimal]] = {}
    for ln in lt.calc_year(db, organization_id, year):
        o = ln.obj
        key = ("14a" if gt else "14b") if o.kind == "land" else "15a"
        acc = prop.setdefault(key, [ZERO, ZERO, ZERO])
        acc[0] += o.taxable_value or ZERO
        acc[1] += ln.tax
    for key, name in PROPERTY_ROWS:
        base, calc, fac = prop.get(key, [ZERO, ZERO, ZERO])
        out.table7.append({"no": key, "code": "113161" if key.startswith("14") else ("113230" if key == "15a" else "113210"),
                           "name": name, "base": str(_q(base)), "calculated": str(_q(calc)), "facilities": str(fac),
                           "payable": str(_q(max(calc - fac, ZERO)))})  # fmt: skip
    return out


def as_json(u: Unif25) -> dict:
    t = u.table1
    return {
        "year": u.year, "header": u.header, "rate": str(u.rate), "inputs": INPUTS,
        "table1": [{"code": c, "label": lbl, "indent": ind, "calculated": calc, "input": c in INPUTS, "value": str(t[c])}
                   for c, lbl, ind, calc in TABLE1],
        "annex1": {"code": "1202" if u.header["category"] == "B" else "1201", "base": str(t["090"]), "rate": str(u.rate), "tax": str(t["120"])},
        "table3": u.table3, "table7": u.table7,
        "table7_total": str(sum((Decimal(r["payable"]) for r in u.table7), ZERO)),
        "warnings": u.warnings,
    }  # fmt: skip
