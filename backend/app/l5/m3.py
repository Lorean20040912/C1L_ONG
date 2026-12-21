"""Raportul statistic anual M3 „Câștigurile salariale și costul forței de muncă” (BNS, Ordinul nr.135 din 01.12.2025).

Cap. I  — efectivul la 31.12 (inclusiv contractele suspendate, fără cumularzii externi), numărul mediu (col.2 = col.3 + col.5),
          în timp complet / parțial / parțial în echivalent timp complet, timpul lucrat și timpul plătit nelucrat (mii ore-om,
          inclusiv cumularzii externi); rândul „Femei” pentru coloanele 1, 2, 6, 7.
Cap. II — sumele brute (mii lei): col.1 = col.2 + col.4 + col.5; col.3 premiile neregulate (din col.2); col.6 CNAM; col.7 impozitul.
          Indemnizațiile de boală plătite de angajator și ajutorul material nu intră aici (Cap. V rd.3).
Cap. III — rd.4: persoanele cu contracte de drept civil (servicii) și sumele lor.
Cap. V  — alte cheltuieli cu forța de muncă: rd.1 = rd.2 + rd.3 + rd.4 + rd.5.

Numărul mediu ca în precizările BNS: pe fiecare zi calendaristică salariații cu contract valabil, fără zilele de concediu fără
plată / medical; timpul parțial proporțional cu norma (contractul `work_rate`); anual = Σ lunar / 12.
Unitatea are o singură activitate (CAEM-ul organizației): rândul „Activitatea principală” = „Total unitate”.
"""

import calendar
import uuid
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.enums import ContractType
from app.documents.models import Document
from app.l5.models import Absence, AbsenceMonth
from app.payroll.models import Contract, IndividualPayment, PayrollEntry, PayrollPeriod, Person
from app.workspaces.models import Organization

HOURS = 8
Z = Decimal(0)
K = Decimal(1000)
SUSPENDED = ("unpaid", "sick")  # zilele care nu intră în efectivul zilnic
UNWORKED = ("vacation", "idle")  # timp plătit nelucrat


def _r(v, q: str = "0.1") -> Decimal:
    return Decimal(v).quantize(Decimal(q), ROUND_HALF_UP)


def _cim(db: Session, org: uuid.UUID, a: date, b: date) -> list[Contract]:
    return list(db.scalars(select(Contract).join(Person, Person.id == Contract.person_id).where(
        Person.organization_id == org, Contract.type == ContractType.cim, Contract.start_date <= b,
        (Contract.end_date.is_(None)) | (Contract.end_date >= a))))  # fmt: skip


def suspended_days(db: Session, org: uuid.UUID, a: date, b: date) -> dict[uuid.UUID, set[date]]:
    """Zilele de concediu fără plată / medical, pe contract (nu intră în numărul mediu; contract suspendat)."""
    out: dict[uuid.UUID, set[date]] = {}
    for cid, s, e in db.execute(select(Absence.contract_id, Absence.start_date, Absence.end_date).where(
            Absence.organization_id == org, Absence.kind.in_(SUSPENDED), Absence.start_date <= b, Absence.end_date >= a)):  # fmt: skip
        d = max(s, a)
        while d <= min(e, b):
            out.setdefault(cid, set()).add(d)
            d += timedelta(days=1)
    return out


def rate(c: Contract) -> Decimal:
    return min(Decimal(c.work_rate or 1), Decimal(1))


def monthly_avg(contracts: list[Contract], susp: dict[uuid.UUID, set[date]], year: int, month: int, fte: bool = True) -> Decimal:
    """Numărul mediu al lunii: Σ efectivele zilnice / zilele calendaristice; o persoană cu mai multe contracte = cel mult 1."""
    days = calendar.monthrange(year, month)[1]
    total = Z
    for n in range(1, days + 1):
        d = date(year, month, n)
        per: dict[uuid.UUID, Decimal] = {}
        for c in contracts:
            if c.start_date <= d and (c.end_date is None or c.end_date >= d) and d not in susp.get(c.id, ()):
                per[c.person_id] = min(per.get(c.person_id, Z) + (rate(c) if fte else Decimal(1)), Decimal(1))
        total += sum(per.values(), Z)
    return total / days


def build(db: Session, org: uuid.UUID, year: int, training: Decimal = Z, other_costs: Decimal = Z, inputs: dict | None = None) -> dict:
    inputs = {k: Decimal(str(v)) for k, v in (inputs or {}).items() if v not in (None, "")}
    a, b = date(year, 1, 1), date(year, 12, 31)
    o = db.get(Organization, org)
    allc = _cim(db, org, a, b)
    own = [c for c in allc if c.cumul_kind != "extern"]
    genders = dict(db.execute(select(Person.id, Person.gender).where(Person.organization_id == org)).all())
    women = {pid for pid, g in genders.items() if g == "F"}
    susp = suspended_days(db, org, a, b)
    full = [c for c in own if rate(c) >= 1]
    part = [c for c in own if rate(c) < 1]

    def avg(cs: list[Contract], fte: bool = True) -> Decimal:
        return sum((monthly_avg(cs, susp, year, m, fte) for m in range(1, 13)), Z) / 12

    def cap1(sel) -> dict:
        o_ = [c for c in own if sel(c)]
        f_, p_ = [c for c in full if sel(c)], [c for c in part if sel(c)]
        c3, c4, c5 = avg(f_), avg(p_, fte=False), avg(p_)
        return {"c1": len({c.person_id for c in o_ if c.start_date <= b and (c.end_date is None or c.end_date >= b)}),
                "c2": _r(c3) + _r(c5), "c3": _r(c3), "c4": _r(c4), "c5": _r(c5)}  # fmt: skip

    entries = db.execute(select(PayrollEntry, Contract).join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
                         .join(Contract, Contract.id == PayrollEntry.contract_id)
                         .where(PayrollPeriod.organization_id == org, PayrollPeriod.year == year)).all()  # fmt: skip
    ab = db.execute(select(Absence.kind, Absence.contract_id, AbsenceMonth.working_days, AbsenceMonth.extra_gross)
                    .join(Absence, Absence.id == AbsenceMonth.absence_id)
                    .where(Absence.organization_id == org, AbsenceMonth.year == year)).all()  # fmt: skip
    by_id = {c.id: c for c in allc}

    def hours_and_money(sel) -> dict:
        h = {"c6": Z, "c7": Z, "c8": Z, "c9": Z}
        m = {"gross": Z, "unworked": Z, "bonus": Z, "excluded": Z, "cnam": Z, "tax": Z, "cnas": Z, "sick": Z, "aid": Z}
        for e, c in entries:
            if c.type != ContractType.cim or not sel(c):
                continue
            worked = int(((e.calc_details or {}).get("working_days") or {}).get("worked") or 0)
            h["c6" if rate(c) >= 1 else "c7"] += Decimal(worked * HOURS) * rate(c)
            m["gross"] += Decimal(e.gross)
            m["cnam"] += Decimal(e.cnam_employee or 0)
            m["tax"] += Decimal(e.income_tax or 0)
            m["cnas"] += Decimal(e.cnas_employer or 0)
        for kind, cid, days, extra in ab:
            c = by_id.get(cid)
            if c is None or not sel(c):
                continue
            if kind in UNWORKED:
                h["c8" if rate(c) >= 1 else "c9"] += Decimal((days or 0) * HOURS) * rate(c)
                m["unworked"] += Decimal(extra or 0)
            elif kind == "bonus":
                m["bonus"] += Decimal(extra or 0)
            elif kind == "sick":
                m["sick"] += Decimal(extra or 0)
            elif kind == "material_aid":
                m["aid"] += Decimal(extra or 0)
        return {"h": h, "m": m}

    def cap2(m: dict) -> dict:
        total = m["gross"] - m["sick"] - m["aid"]  # boala plătită de angajator și ajutorul material → Cap. V rd.3
        return {"c1": _r(total / K), "c2": _r((total - m["unworked"]) / K), "c3": _r(m["bonus"] / K), "c4": _r(m["unworked"] / K),
                "c5": _r(inputs.get("in_kind", Z) / K), "c6": _r(m["cnam"] / K), "c7": _r(m["tax"] / K)}  # fmt: skip

    def block(sel) -> dict:
        hm = hours_and_money(sel)
        return {"cap1": {**cap1(sel), **{k: _r(v / K) for k, v in hm["h"].items()}}, "cap2": cap2(hm["m"]), "m": hm["m"]}

    tot = block(lambda c: True)
    fem = block(lambda c: c.person_id in women)
    for k in ("c3", "c4", "c5", "c8", "c9"):
        fem["cap1"][k] = None  # „X” în formular
    for k in ("c2", "c3", "c4", "c5"):
        fem["cap2"][k] = None

    # Cap. III rd.4 — contracte de drept civil (servicii prestate unității)
    civil: dict[uuid.UUID, Decimal] = {}
    for e, c in entries:
        if c.type == ContractType.civil:
            civil[c.person_id] = civil.get(c.person_id, Z) + Decimal(e.gross)
    for pid, g in db.execute(select(IndividualPayment.person_id, IndividualPayment.gross).join(Document, Document.id == IndividualPayment.document_id)
                             .where(Document.organization_id == org, IndividualPayment.income_code == "PL",
                                    IndividualPayment.accrual_date.between(a, b))):  # fmt: skip
        civil[pid] = civil.get(pid, Z) + Decimal(g)
    cap3 = [
        {"row": "1", "name": "Ucenici", "c1": 0, "c2": 0, "c3": _r(Z)},
        {"row": "2", "name": "Persoane detașate în străinătate", "c1": 0, "c2": 0, "c3": _r(Z)},
        {"row": "3", "name": "Membrii consiliilor de administrație, membrii consiliilor municipale/raionale și locale", "c1": 0, "c2": 0, "c3": _r(Z)},
        {"row": "4", "name": "Persoane care au executat lucrări/prestat servicii unității în baza contractelor de drept civil",
         "c1": len(civil), "c2": len([p for p in civil if p in women]), "c3": _r(sum(civil.values(), Z) / K)},
    ]  # fmt: skip

    m = tot["m"]
    r = {"2": m["cnas"], "3.1": m["sick"] + inputs.get("dismissal", Z), "3.1.1": m["sick"], "3.2": m["aid"] + inputs.get("other_social", Z),
         "4": training + inputs.get("training", Z)}  # fmt: skip
    r6_10 = {k: inputs.get(f"r{k}", Z) for k in ("6", "7", "8", "9", "10")}
    r5 = max(other_costs + inputs.get("other", Z), sum(r6_10.values(), Z))
    r3 = r["3.1"] + r["3.2"]
    cap5_vals = {"1": r["2"] + r3 + r["4"] + r5, "2": r["2"], "3": r3, "3.1": r["3.1"], "3.1.1": r["3.1.1"], "3.2": r["3.2"], "4": r["4"], "5": r5,
                 **r6_10, "11": inputs.get("r11", Z)}  # fmt: skip
    names = {
        "1": "Total cheltuieli (rd.2+rd.3+rd.4+rd.5)", "2": "Contribuții de asigurări sociale de stat obligatorii",
        "3": "Prestații sociale plătite direct de angajator (rd.3 = rd.3.1+rd.3.2)", "3.1": "Plăți în caz de boală, concediere și situații similare",
        "3.1.1": "din care: pentru incapacitate temporară de muncă", "3.2": "Alte prestații sociale (de exemplu: studii, ajutorul material acordat salariaților cu ocazia unor evenimente familiale)",
        "4": "Cheltuieli pentru formarea profesională a salariaților", "5": "Alte cheltuieli cu forța de muncă, total (rd.5≥rd.6+rd.7+rd.8+rd.9+rd.10)",
        "6": "din care: Cheltuieli pentru echipamentul individual de protecție", "7": "Cheltuieli cu angajarea de personal",
        "8": "Cheltuieli cu alimentație specială/de protecție", "9": "Cheltuieli pentru examenele medicale",
        "10": "Cheltuieli pentru materiale igienico-sanitare de protecție",
        "11": "Transferuri de la bugetul de stat către angajator pentru stimularea ocupării forței de muncă (subvenții)",
    }  # fmt: skip
    cap5 = [{"row": k, "name": names[k], "value": str(_r(v / K))} for k, v in cap5_vals.items()]
    js = lambda d: {k: (None if v is None else str(v)) for k, v in d.items()}  # noqa: E731
    act = [{"row": "0", "name": "Total unitate", "caem": "0000"}, {"row": "1", "name": "Activitatea: principală", "caem": o.caem or ""}]
    return {
        "year": year,
        "activities": act,
        "cap1": {"total": js(tot["cap1"]), "women": js(fem["cap1"])},
        "cap2": {"total": js(tot["cap2"]), "women": js(fem["cap2"])},
        "cap3": [{**x, "c3": str(x["c3"])} for x in cap3],
        "cap5": cap5,
        "women_known": all(genders.get(c.person_id) for c in own),
    }
