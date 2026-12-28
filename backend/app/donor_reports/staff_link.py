"""Rapoartele depuse arată pe ce linie a proiectului a fost plătit fiecare angajat: rândul cu salariul (beneficiarul e
persoana) și, la aceeași dată și pe aceeași linie, impozitul, CNAM și CNAS (beneficiarul e Trezoreria). Brutul lunii
de pe linie (salariul net + impozitul + CNAM, fără CNAS-ul angajatorului) se caută printre salariile calculate ale
persoanei: contractul cu exact acest brut în luna respectivă e cel plătit din proiect. Finanțarea contractului trece
pe linia proiectului din prima lună găsită (CNAS-ul pe aceeași linie, cum e în raport), ca lunile următoare să se
calculeze pe proiect. Folosit la importul rapoartelor deja depuse (ex. angajările ținute în 1C pe alt proiect)."""

import re
import unicodedata
import uuid
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.donor_reports.models import DonorReportRow
from app.grants.models import BudgetLine, Grant
from app.payroll.models import Contract, ContractFunding, PayrollEntry, PayrollPeriod, Person

CENT = Decimal("0.01")
TOLERANCE = Decimal("0.05")  # rotunjirile raportului (12 579,99 față de 12 580,00)
TREASURY = re.compile(r"trez|min\.?\s*f|fisc|cnas|cnam", re.I)
CNAS = re.compile(r"24\s*%|asigur[aă]ri\s+sociale", re.I)
MONTH = re.compile(r"\b(0?[1-9]|1[0-2])\.(20\d\d)\b")
MONTHS = ("ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie",
          "noiembrie", "decembrie")  # fmt: skip


def _words(s: str | None) -> set[str]:
    return {w for w in re.split(r"[^a-z]+", _plain(s)) if len(w) > 1}


def _plain(s: str | None) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", (s or "").lower()) if not unicodedata.combining(c))


def _month(text: str | None, paid: date) -> date:
    """Luna salariului: din text („luna 04.2026”, „martie 2026”), altfel luna dinaintea plății."""
    t = _plain(text)
    m = MONTH.search(t)
    if m:
        return date(int(m.group(2)), int(m.group(1)), 1)
    for i, name in enumerate(MONTHS, 1):
        y = re.search(rf"\b{name}\W{{0,3}}(20\d\d)\b", t)
        if y:
            return date(int(y.group(1)), i, 1)
    prev = paid.replace(day=1) - timedelta(days=1)
    return prev.replace(day=1)


def link_staff(db: Session, org_id: uuid.UUID, grant: Grant, rows: list[DonorReportRow]) -> list[dict]:
    persons = list(db.scalars(select(Person).where(Person.organization_id == org_id)))
    # (linia, data plății) → rândurile: salariul cu persoana și reținerile plătite odată cu el
    groups: dict[tuple, list[DonorReportRow]] = defaultdict(list)
    for r in rows:
        if r.budget_line_id and r.pay_date and r.amount_mdl:
            groups[(r.budget_line_id, r.pay_date)].append(r)
    found: dict[tuple, date] = {}  # (contract, linie) → prima lună
    for (line_id, paid), items in groups.items():
        people = [r for r in items if r.payee and not TREASURY.search(r.payee)]
        if len(people) != 1:
            continue  # pe linie, la aceeași dată, mai multe persoane: nu se poate împărți sigur
        words = _words(people[0].payee)
        who = [p for p in persons if words and words <= _words(p.full_name)]
        if not who:
            continue  # aceeași persoană poate fi de două ori în catalog (ex. adusă din 1C cu și fără IDNP)
        month = _month(people[0].description, paid)
        gross = sum((r.amount_mdl for r in items if not CNAS.search(r.description or "")), Decimal(0)).quantize(CENT)
        hit = db.execute(
            select(PayrollEntry.contract_id)
            .join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
            .join(Contract, Contract.id == PayrollEntry.contract_id)
            .where(Contract.person_id.in_([p.id for p in who]), PayrollPeriod.year == month.year,
                   PayrollPeriod.month == month.month, PayrollEntry.gross.between(gross - TOLERANCE, gross + TOLERANCE))
        ).scalars().all()  # fmt: skip
        if len(hit) == 1:
            key = (hit[0], line_id)
            found[key] = min(found.get(key, month), month)
    out = []
    by_contract: dict[uuid.UUID, list[tuple[uuid.UUID, date]]] = defaultdict(list)
    for (contract_id, line_id), month in found.items():
        by_contract[contract_id].append((line_id, month))
    for contract_id, lines in by_contract.items():
        if len(lines) != 1:
            continue  # contractul pe mai multe linii: rămâne cum e, se vede în listă
        line_id, start = lines[0]
        c = db.get(Contract, contract_id)
        if any(f.grant_id == grant.id and f.budget_line_id == line_id and f.valid_to is None for f in c.funding):
            continue
        for f in list(c.funding):
            if f.valid_from >= start:
                c.funding.remove(f)
            elif f.valid_to is None or f.valid_to >= start:
                f.valid_to = start - timedelta(days=1)
        c.funding.append(ContractFunding(grant_id=grant.id, budget_line_id=line_id, cnas_budget_line_id=line_id,
                                         share_percent=Decimal(100), valid_from=start))  # fmt: skip
        line = db.get(BudgetLine, line_id)
        out.append({"contract_id": str(c.id), "person": c.person.full_name, "line": line.code if line else None,
                    "from": start.isoformat()})  # fmt: skip
    db.flush()
    return out
