"""Calculul salariului pe contract (ToR M3, F3.2–F3.3) — pasul „payroll” al închiderii lunii.

Pentru fiecare contract activ în lună:

- **CIM**: salariul lunar proporțional cu zilele lucrătoare (luni–vineri) din
  perioada contractului; contribuția CNAS a angajatorului, prima CNAM reținută,
  impozitul pe venit cu scutirile din `exemption_claims` — **doar la locul de
  muncă de bază**; codul IPC21 `SAL`;
- **contract civil**: onorariul lunar întreg, aceleași reținerea CNAM și
  contribuția CNAS, impozitul reținut la sursă **fără nicio scutire**; codul `PL`.

**Impozitul pe venit din salariu e cumulativ anual**, ca la fisc (doar CIM de bază, cod SAL):
pentru luna M, baza cumulată = Σ(brut − CNAM) din lunile 1..M, scutirile se aplică tot cumulat
(anuala / 12 pentru fiecare lună în care cererea e activă), impozitul cumulat = 12% ×
max(0, baza cumulată − scutiri cumulate), iar impozitul de reținut în lună = impozit cumulat −
impozit reținut în lunile anterioare (≥ 0, în afară de recalcularea explicită cu `allow_refund`).
Scutirea personală / majorată se pierde dacă venitul anual (brut − CNAM, cumulat) atinge plafonul
`EXEMPTION_INCOME_CEILING`. **Cumul intern** (același angajator, a doua funcție): veniturile se adună în
baza cumulată, scutirile rămân o singură dată la contractul de bază — impozitul cumulului intern =
impozit cumulat pe (bază + intern) − impozit cumulat pe bază singură (`internal_cumul_tax`). **Cumul extern**
(alt angajator: scutirea se aplică acolo) și contractul civil (cod PL): fără scutiri, fără bază cumulată —
impozitul e 12% × (brut − CNAM), lună de lună.
Lunile anterioare se iau din rezultatele înghețate (`payroll_entries`), iar cele necalculate se
calculează din contracte; recalcularea unei luni refă și lunile următoare (`month_close.service`).
Toate cotele vin
din `tax_rates`, valabile la ultima zi a lunii; ce cotă s-a folosit rămâne în
`calc_details`. Sumele se repartizează pe granturi după `contract_funding`
(cotele valabile în lună trebuie să dea 100%); diferența de rotunjire merge la
ultima cotă, ca suma părților să fie exact totalul.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.enums import ContractType, SubcontoType
from app.documents.posting import funding_of
from app.grants.models import BudgetLine, Grant
from app.month_close.depreciation import month_bounds
from app.payroll.models import Contract, PayrollEntry, PayrollInput, PayrollPeriod, Person
from app.posting.engine import AnalyticsInput, PostingError
from app.posting.rules import GeneratedLine, OperationInput, build_lines
from app.taxes.models import TaxRate

CENT = Decimal("0.01")
HUNDRED = Decimal(100)
DOCUMENT_TYPE = "payroll"

INCOME_CODES = {ContractType.cim: "SAL", ContractType.civil: "PL"}
INSURED_CATEGORY = {ContractType.cim: "angajat", ContractType.civil: "prestator"}
# componentele care se repartizează pe granturi
AMOUNTS = ("gross", "cnas", "cnam", "income_tax", "net")
EXEMPTION_KINDS = {
    "personal": "PERSONAL_EXEMPTION_YEAR",
    "major_personal": "MAJOR_PERSONAL_EXEMPTION_YEAR",
    "spouse": "SPOUSE_EXEMPTION_YEAR",
    "dependents": "DEPENDENT_EXEMPTION_YEAR",
    "disabled_dependents": "DISABLED_DEPENDENT_EXEMPTION_YEAR",
}
CEILING_CODE = "EXEMPTION_INCOME_CEILING"  # plafonul venitului anual pentru scutirile personale (art. 33)
DEPENDENT_INCOME_CODE = "DEPENDENT_INCOME_CEILING"  # venitul maxim al persoanei întreținute (art. 35)


CUMUL_BAZA, CUMUL_INTERN, CUMUL_EXTERN = "baza", "intern", "extern"
CUMUL_KINDS = (CUMUL_BAZA, CUMUL_INTERN, CUMUL_EXTERN)


def money(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def rate_in_force(db: Session, code: str, contract_type: ContractType | None, on_date: date) -> TaxRate:
    """Cota valabilă la dată; cota specifică tipului de contract are prioritate față de cea comună."""
    candidates = db.scalars(
        select(TaxRate)
        .where(
            TaxRate.code == code,
            TaxRate.valid_from <= on_date,
            or_(TaxRate.valid_to.is_(None), TaxRate.valid_to >= on_date),
            or_(TaxRate.applies_to.is_(None), TaxRate.applies_to == contract_type)
            if contract_type
            else TaxRate.applies_to.is_(None),
        )
        .order_by(TaxRate.valid_from.desc())
    ).all()
    if not candidates:
        raise PostingError(f"Lipsește cota {code} valabilă la {on_date:%d.%m.%Y}")
    candidates.sort(key=lambda r: (r.applies_to is not None, r.valid_from), reverse=True)
    return candidates[0]


def _percent(amount: Decimal, rate: TaxRate) -> Decimal:
    return money(amount * rate.value / HUNDRED) if rate.is_percent is not False else money(rate.value)


from app.core.holidays import working_days  # noqa: E402,F401  (zile lucrătoare fără sărbătorile legale)


def split(amount: Decimal, shares: list[Decimal]) -> list[Decimal]:
    """Împarte suma după cote (procente); ultima parte ia restul rotunjirii."""
    total_share = sum(shares, Decimal(0))
    parts = [money(amount * s / total_share) for s in shares[:-1]]
    return [*parts, amount - sum(parts, Decimal(0))]


def _active(valid_from: date, valid_to: date | None, start: date, end: date) -> bool:
    return valid_from <= end and (valid_to is None or valid_to >= start)


# ───────────────────────── impozitul cumulativ anual ─────────────────────────


@dataclass
class YtdState:
    """Starea cumulată de la începutul anului, înainte de luna curentă."""

    gross: Decimal = Decimal(0)
    cnam: Decimal = Decimal(0)
    personal: Decimal = Decimal(0)  # scutirea personală / majorată cumulată (înainte de plafon)
    spouse: Decimal = Decimal(0)
    dependents: Decimal = Decimal(0)
    withheld: Decimal = Decimal(0)  # impozitul deja reținut


@dataclass
class YtdResult:
    base: Decimal  # brut − CNAM, cumulat (inclusiv luna curentă)
    personal: Decimal  # scutirile aplicate (cumulat) — după plafon
    spouse: Decimal
    dependents: Decimal
    taxable: Decimal  # baza impozabilă cumulată după scutiri
    cumulated_tax: Decimal
    withheld_before: Decimal
    to_withhold: Decimal
    ceiling_exceeded: bool
    state: YtdState  # starea după luna curentă (pentru lanțul lunilor următoare)


def ytd_step(
    prev: YtdState,
    *,
    gross: Decimal,
    cnam: Decimal,
    personal: Decimal,
    spouse: Decimal,
    dependents: Decimal,
    tax_rate: TaxRate,
    ceiling: Decimal | None = None,
    allow_refund: bool = False,
    withheld_this_month: Decimal | None = None,
) -> YtdResult:
    """Un pas al impozitului cumulativ; `personal`/`spouse`/`dependents` = scutirile LUNII.

    `withheld_this_month` — impozitul realmente reținut în lună (lună înghețată), care intră în
    starea următoare în locul celui calculat.
    """
    state = YtdState(
        gross=prev.gross + gross,
        cnam=prev.cnam + cnam,
        personal=prev.personal + personal,
        spouse=prev.spouse + spouse,
        dependents=prev.dependents + dependents,
        withheld=prev.withheld,
    )
    base = state.gross - state.cnam
    exceeded = ceiling is not None and base >= ceiling
    applied_personal = Decimal(0) if exceeded else state.personal
    taxable = max(Decimal(0), base - applied_personal - state.spouse - state.dependents)
    cumulated = _percent(taxable, tax_rate)
    due = cumulated - prev.withheld
    if due < 0 and not allow_refund:
        due = Decimal(0)
    result = YtdResult(
        base=base,
        personal=applied_personal,
        spouse=state.spouse,
        dependents=state.dependents,
        taxable=taxable,
        cumulated_tax=cumulated,
        withheld_before=prev.withheld,
        to_withhold=due,
        ceiling_exceeded=exceeded,
        state=state,
    )
    state.withheld = prev.withheld + (due if withheld_this_month is None else withheld_this_month)
    return result


def _claim_amounts(db: Session, contract: Contract, start: date, end: date, details: dict | None) -> dict[str, Decimal]:
    """Scutirile LUNII (anuala / 12) din cererile active; contractul trebuie să fie CIM de bază."""
    out = {"personal": Decimal(0), "spouse": Decimal(0), "dependents": Decimal(0)}
    if not exemption_allowed(contract):
        return out
    year_rates: dict[str, Decimal] = {}

    def monthly(kind: str) -> Decimal:
        code = EXEMPTION_KINDS[kind]
        if code not in year_rates:
            r = rate_in_force(db, code, contract.type, end)
            year_rates[code] = money(r.value / 12)
            if details is not None:
                details["rates"][code] = {"id": str(r.id), "value": str(r.value), "legal_basis": r.legal_basis}
        return year_rates[code]

    try:
        dep_ceiling = rate_in_force(db, DEPENDENT_INCOME_CODE, contract.type, end).value
    except PostingError:
        dep_ceiling = None
    for claim in contract.exemptions:
        if claim.kind not in EXEMPTION_KINDS or not _active(claim.valid_from, claim.valid_to, start, end):
            continue
        if claim.kind == "spouse" and getattr(claim, "spouse_has_exemption", False):
            if details is not None:
                details.setdefault("exemption_warnings", []).append(
                    "soțul/soția beneficiază de scutire personală — scutirea pentru soț/soție nu se acordă"
                )
            continue
        if claim.kind in ("dependents", "disabled_dependents", "spouse") and dep_ceiling is not None:
            declared = getattr(claim, "dependent_income", None)
            if declared is not None and declared > dep_ceiling:
                if details is not None:
                    details.setdefault("exemption_warnings", []).append(
                        f"veniturile persoanei întreținute ({declared}) depășesc {dep_ceiling} lei/an — scutirea nu se acordă"
                    )
                continue
        amount = monthly(claim.kind)
        if claim.kind in ("personal", "major_personal"):
            out["personal"] = max(out["personal"], amount)  # scutirea majorată înlocuiește scutirea personală
        elif claim.kind == "spouse":
            out["spouse"] += amount
        else:
            out["dependents"] += amount * (claim.dependents_count or 0)
        if details is not None:
            details.setdefault("exemptions", []).append(
                {"kind": claim.kind, "count": claim.dependents_count, "amount": str(amount)}
            )
    return out


def _gross_cim(db: Session, contract: Contract, year: int, month: int) -> Decimal | None:
    """Brutul CIM al lunii (None dacă contractul nu e activ), fără repartizarea pe granturi."""
    month_no = month
    start, end = month_bounds(year, month)
    if not _active(contract.start_date, contract.end_date, start, end):
        return None
    period_start = max(start, contract.start_date)
    period_end = min(end, contract.end_date) if contract.end_date else end
    entry_input = db.scalar(
        select(PayrollInput).where(
            PayrollInput.contract_id == contract.id, PayrollInput.year == year, PayrollInput.month == month
        )
    )
    from app.payroll.schedule import schedule_days

    month_days = schedule_days(db, _full_period(contract), start, end)
    worked = schedule_days(db, contract, period_start, period_end)
    from app.l5.payhooks import month_adjust, monthly_base

    adjust = month_adjust(db, contract.id, year, month)
    if entry_input is not None and entry_input.worked_days is not None and entry_input.worked_days <= worked:
        worked = entry_input.worked_days
    elif adjust.working_days_off:
        worked = max(0, worked - adjust.working_days_off)
    try:
        base_amount, _ = monthly_base(db, db.scalar(select(Person.organization_id).where(Person.id == contract.person_id)), contract, end)
    except PostingError:
        base_amount = contract.gross_amount
    gross = money(base_amount * worked / month_days) if month_days else Decimal(0)
    return money(gross + adjust.extra_gross)


def pay_month(db: Session, organization_id: uuid.UUID, year: int, month: int) -> tuple[int, int]:
    """Luna în care se plătește salariul lunii: data plății din statul de plată; gol = luna următoare."""
    paid = db.scalar(select(PayrollPeriod.paid_on).where(
        PayrollPeriod.organization_id == organization_id, PayrollPeriod.year == year, PayrollPeriod.month == month))  # fmt: skip
    if paid is not None:
        return paid.year, paid.month
    return (year + 1, 1) if month == 12 else (year, month + 1)


def exemption_spent(db: Session, person_id: uuid.UUID, year: int, month: int) -> tuple[int, int] | None:
    """Scutirile se acordă o dată pe luna plății (impozitul se calculează la data achitării): dacă salariul unei luni
    anterioare a persoanei se plătește în aceeași lună, scutirile lunii de plată s-au dat deja → luna aceea."""
    org_id = db.scalar(select(Person.organization_id).where(Person.id == person_id))
    target = pay_month(db, org_id, year, month)
    prev = [(year, k) for k in range(month - 1, 0, -1)] + [(year - 1, 12)]
    for y, k in prev:
        if pay_month(db, org_id, y, k) != target:
            continue
        start, end = month_bounds(y, k)
        had = db.scalar(
            select(func.count(PayrollEntry.id))
            .join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
            .join(Contract, Contract.id == PayrollEntry.contract_id)
            .where(PayrollPeriod.organization_id == org_id, PayrollPeriod.year == y, PayrollPeriod.month == k,
                   Contract.person_id == person_id, Contract.type == ContractType.cim, PayrollEntry.income_code == "SAL")
        ) or db.scalar(
            select(func.count(Contract.id)).where(
                Contract.person_id == person_id, Contract.type == ContractType.cim, Contract.is_main_job.is_(True),
                Contract.start_date <= end, or_(Contract.end_date.is_(None), Contract.end_date >= start))
        )  # fmt: skip
        if had:
            return y, k
    return None


def act_gross(db: Session, contract: Contract, amount: Decimal, on_date: date) -> Decimal:
    """Brutul din suma actului: ca suma contractului — brut sau total cu CAS (brut = total / 1,24, la ban)."""
    if (contract.amount_basis or "gross") != "total":
        return money(amount)
    from app.payroll.salary_calc import gross_from_total

    from app.posting.rules import policy_in_force

    org_id = contract.person.organization_id
    pct = Decimal(0) if it_park_resident(db, org_id, on_date) else Decimal(rate_in_force(db, "CNAS_EMPLOYER", contract.type, on_date).value)
    gross = gross_from_total(Decimal(amount), pct)
    policy = policy_in_force(db, org_id, on_date)
    if ((policy.settings or {}) if policy else {}).get("total_gross_rounding") == "lei":  # ca la suma din contract
        gross = gross.to_integral_value(rounding=ROUND_DOWN)
    return gross


def ytd_before(
    db: Session, contract: Contract, year: int, month: int, tax_rate: TaxRate, details: dict | None = None,
    no_exemptions: bool = False,
) -> YtdState:
    """Starea cumulată pe lunile 1..month-1 la locurile de muncă de bază ale persoanei.

    Lunile calculate (payroll_entries) se iau ca atare; cele necalculate se calculează din contracte.
    """
    mains = list(
        db.scalars(
            select(Contract)
            .where(Contract.person_id == contract.person_id, Contract.type == ContractType.cim, Contract.is_main_job.is_(True))
            .options(selectinload(Contract.exemptions))
            .order_by(Contract.start_date)
        )
    )
    if contract.id not in {c.id for c in mains}:
        mains.append(contract)
    stored = {
        (e.contract_id, p.month): e
        for e, p in db.execute(
            select(PayrollEntry, PayrollPeriod)
            .join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
            .where(
                PayrollPeriod.organization_id == db.scalar(select(Person.organization_id).where(Person.id == contract.person_id)),
                PayrollPeriod.year == year,
                PayrollPeriod.month < month,
                PayrollEntry.contract_id.in_([c.id for c in mains]),
                PayrollEntry.income_code == "SAL",
            )
        )
    }
    # lunile aduse din 1C: 1C a calculat impozitul pe persoană (scutirea la un singur loc), iar importul l-a împărțit
    # între contracte proporțional cu brutul — uneori pe alt contract decât cel de bază. Pentru aceste luni starea
    # cumulată se ia din cifrele 1C ale persoanei: venitul și CNAM-ul locului cu scutire și scutirea acordată de 1C.
    onec: dict[int, list[Decimal]] = {}
    main_ids = {c.id for c in mains}
    for e, p in db.execute(
        select(PayrollEntry, PayrollPeriod)
        .join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
        .join(Contract, Contract.id == PayrollEntry.contract_id)
        .where(
            PayrollPeriod.organization_id == db.scalar(select(Person.organization_id).where(Person.id == contract.person_id)),
            PayrollPeriod.year == year,
            PayrollPeriod.month < month,
            Contract.person_id == contract.person_id,
            PayrollEntry.income_code == "SAL",
        )
    ):
        if (e.calc_details or {}).get("source") != "1C":
            continue
        g, cn, tax = e.gross, e.cnam_employee or Decimal(0), e.income_tax or Decimal(0)
        ex, dep = e.personal_exemption or Decimal(0), e.dependents_exemption or Decimal(0)
        row = onec.setdefault(p.month, [Decimal(0)] * 5)  # brut, CNAM, scutire personală, întreținuți, impozit
        if e.contract_id in main_ids or ex or dep:
            row[0] += g
            row[1] += cn
            row[2] += ex
            row[3] += dep
            row[4] += tax
        else:
            row[4] += tax - _percent(max(Decimal(0), g - cn), tax_rate)
    state = YtdState()
    for m in range(1, month):
        start, end = month_bounds(year, m)
        if m in onec:
            # luna adusă din 1C e încheiată: ce s-a reținut atunci rămâne (greșelile vechi nu se „repară” în
            # lunile calculate aici), deci starea cumulată se socotește achitată întocmai
            g, cn, ex, dep, _tax = onec[m]
            step = ytd_step(state, gross=g, cnam=cn, personal=ex, spouse=Decimal(0), dependents=dep, tax_rate=tax_rate,
                            ceiling=_ceiling(db, end))  # fmt: skip
            state = step.state
            state.withheld = step.cumulated_tax
            continue
        gross = cnam = Decimal(0)
        personal = spouse = dependents = Decimal(0)
        withheld: Decimal | None = None
        spent = exemption_spent(db, contract.person_id, year, m) is not None
        for c in mains:
            entry = stored.get((c.id, m))
            if entry is not None:
                gross += entry.gross
                cnam += entry.cnam_employee or Decimal(0)
                withheld = (withheld or Decimal(0)) + (entry.income_tax or Decimal(0))
        for c in mains:
            if stored.get((c.id, m)) is None:
                g = _gross_cim(db, c, year, m)
                if g is None:
                    continue
                gross += g
                cnam += _percent(g, rate_in_force(db, "CNAM_EMPLOYEE", ContractType.cim, end))
            if not no_exemptions and not spent and _active(c.start_date, c.end_date, start, end):
                amounts = _claim_amounts(db, c, start, end, None)
                personal, spouse, dependents = (
                    max(personal, amounts["personal"]), spouse + amounts["spouse"], dependents + amounts["dependents"]
                )
        if gross == 0 and withheld is None and personal == spouse == dependents == 0:
            continue
        step = ytd_step(
            state,
            gross=gross, cnam=cnam, personal=personal, spouse=spouse, dependents=dependents,
            tax_rate=tax_rate, ceiling=_ceiling(db, end), withheld_this_month=withheld,
        )  # fmt: skip
        state = step.state
    return state


def internal_cumul_tax(
    db: Session, contract: Contract, year: int, month: int, tax_rate: TaxRate, allow_refund: bool = False
) -> tuple[Decimal, Decimal, dict]:
    """Impozitul CIM-ului de cumul intern (același angajator): (impozit de reținut, baza impozabilă a lunii, detalii).

    Veniturile cumulului intern se adună la cele ale locului de bază în baza cumulată; scutirile se aplică o
    singură dată, la contractul de bază (primele consumă scutirea). Impozitul cumulului intern = impozitul cumulat
    pe (bază + cumuluri interne) − impozitul cumulat pe bază singură, în diferență față de luna precedentă.
    """
    person_id = contract.person_id
    contracts = list(
        db.scalars(
            select(Contract)
            .where(Contract.person_id == person_id, Contract.type == ContractType.cim)
            .options(selectinload(Contract.exemptions))
            .order_by(Contract.start_date)
        )
    )
    if contract.id not in {c.id for c in contracts}:
        contracts.append(contract)
    mains = [c for c in contracts if exemption_allowed(c)]
    internals = [c for c in contracts if c.cumul_kind == CUMUL_INTERN]
    org_id = db.scalar(select(Person.organization_id).where(Person.id == person_id))
    stored = {
        (e.contract_id, p.month): e
        for e, p in db.execute(
            select(PayrollEntry, PayrollPeriod)
            .join(PayrollPeriod, PayrollPeriod.id == PayrollEntry.period_id)
            .where(
                PayrollPeriod.organization_id == org_id,
                PayrollPeriod.year == year,
                PayrollPeriod.month < month,
                PayrollEntry.contract_id.in_([c.id for c in contracts]),
                PayrollEntry.income_code == "SAL",
            )
        )
    }

    spent_months = {m for m in range(1, month + 1) if exemption_spent(db, person_id, year, m) is not None}

    def figures(group: list[Contract], m: int, start: date, end: date) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal]:
        gross = cnam = personal = spouse = dependents = Decimal(0)
        for c in group:
            entry = stored.get((c.id, m)) if m < month else None
            if entry is not None:
                gross += entry.gross
                cnam += entry.cnam_employee or Decimal(0)
            else:
                g = _gross_cim(db, c, year, m)
                if g is None:
                    continue
                gross += g
                cnam += _percent(g, rate_in_force(db, "CNAM_EMPLOYEE", ContractType.cim, end))
            if exemption_allowed(c) and m not in spent_months and _active(c.start_date, c.end_date, start, end):
                amounts = _claim_amounts(db, c, start, end, None)
                personal, spouse, dependents = (
                    max(personal, amounts["personal"]), spouse + amounts["spouse"], dependents + amounts["dependents"]
                )
        return gross, cnam, personal, spouse, dependents

    # straturile impozitului cumulat: locul de bază, apoi cumulurile interne (cel care poartă scutirile — ultimul).
    # Impozitul unui contract = impozitul cumulat cu stratul lui − impozitul cumulat fără el; totalul persoanei
    # nu se schimbă, doar se împarte între contracte (și deci între proiectele care le finanțează).
    carrier = next((c for c in internals if c.exemption_carrier), None)
    layers: list[list[Contract]] = [mains] + [[c] for c in internals if c is not carrier] + ([[carrier]] if carrier else [])
    k = next(i for i, layer in enumerate(layers) if any(c.id == contract.id for c in layer))
    states = [YtdState() for _ in layers]
    steps: list = [None] * len(layers)
    prev_diff = diff = taxable_diff = prev_taxable_diff = Decimal(0)
    for m in range(1, month + 1):
        start, end = month_bounds(year, m)
        ceiling = _ceiling(db, end)
        figs = [figures(layer, m, start, end) for layer in layers]
        _g, _c, pm, sm, dm = figs[0]
        g = c_ = Decimal(0)
        for i, (gi, ci, *_x) in enumerate(figs):
            g, c_ = g + gi, c_ + ci
            with_ex = carrier is None or i == len(layers) - 1
            steps[i] = ytd_step(
                states[i], gross=g, cnam=c_, personal=pm if with_ex else Decimal(0), spouse=sm if with_ex else Decimal(0),
                dependents=dm if with_ex else Decimal(0), tax_rate=tax_rate, ceiling=ceiling, allow_refund=True,
            )  # fmt: skip
            states[i] = steps[i].state
        prev_diff, prev_taxable_diff = diff, taxable_diff
        diff = steps[k].cumulated_tax - steps[k - 1].cumulated_tax
        taxable_diff = steps[k].taxable - steps[k - 1].taxable
    step_all, step_main = steps[k], steps[k - 1]
    due = diff - prev_diff
    if due < 0 and not allow_refund:
        due = Decimal(0)
    details = {
        "internal": {
            "base_cumulated": str(step_all.base),
            "tax_on_base_only": str(step_main.cumulated_tax),
            "tax_on_base_and_internal": str(step_all.cumulated_tax),
            "cumulated_internal_tax": str(diff),
            "withheld_before": str(prev_diff),
            "to_withhold": str(due),
        }
    }
    return due, max(Decimal(0), taxable_diff - prev_taxable_diff), details


def _ceiling(db: Session, on_date: date) -> Decimal | None:
    try:
        return rate_in_force(db, CEILING_CODE, ContractType.cim, on_date).value
    except PostingError:
        return None  # plafon nedefinit pentru perioadă: scutirea nu se pierde


@dataclass
class FundingPart:
    grant: Grant | None  # None = activitatea proprie a unei organizații care nu e ONG (fără granturi)
    budget_line_id: uuid.UUID | None
    share: Decimal
    amounts: dict[str, Decimal] = field(default_factory=dict)
    cnas_line_id: uuid.UUID | None = None  # linia contribuției CNAS, dacă e alta decât a salariului


@dataclass
class ContractCalc:
    contract: Contract
    person: Person
    income_code: str
    period_start: date
    period_end: date
    gross: Decimal
    cnas: Decimal
    cnas_tariff: Decimal
    cnam: Decimal
    personal_exemption: Decimal
    dependents_exemption: Decimal  # soț/soție + persoane întreținute (cumulat)
    taxable: Decimal
    income_tax: Decimal
    net: Decimal
    details: dict
    parts: list[FundingPart] = field(default_factory=list)
    error: str | None = None
    sick_benefit: Decimal = Decimal(0)  # plătită de CNAS: doar se raportează (IPC21 c10), nu intră în brut
    # parametri de contabilizare L5 (9.2): contul de cheltuială ales, articolul de cheltuieli, linia bugetară
    expense_account_id: uuid.UUID | None = None
    cost_item_id: uuid.UUID | None = None
    param_budget_line_id: uuid.UUID | None = None
    param_line_grant_id: uuid.UUID | None = None
    # plata concediului din rezerva 538 (1C РезервОтпусков.СписатьРасходыПоОплатеОтпускаЗаСчетОценочныхОбязательств)
    reserve_amount: Decimal = Decimal(0)
    reserve_cnas: Decimal = Decimal(0)
    reserve_account_id: uuid.UUID | None = None
    reserve_contrib_account_id: uuid.UUID | None = None


RESERVE_LABEL = "Concediu din rezervă"


def apply_vacation_reserve(db: Session, organization_id: uuid.UUID, year: int, month: int, calcs: list[ContractCalc]) -> None:
    """Ca în 1C (РезервОтпусков.СписатьРасходыПоОплатеОтпускаЗаСчетОценочныхОбязательств), dacă în Setări e bifat
    `vacation_from_reserve`: suma concediilor și a compensațiilor lunii se trece pe rezerva 538.1.1 cât acoperă soldul
    acumulat, contribuțiile aferente pe 538.1.2; dacă soldul ajunge — integral, altfel proporțional
    (coeficientul = Мин(sold / sumă, 1), separat pentru sumă și pentru contribuții), restul rămâne pe cheltuieli.
    Rezerva e la nivel de organizație (varianta 1C fără „rezervă pe angajați”)."""
    from sqlalchemy import func

    from app.catalogs.models import Account
    from app.l5.models import Absence, AbsenceMonth
    from app.posting.models import EntryLine
    from app.posting.rules import policy_in_force

    start, end = month_bounds(year, month)
    policy = policy_in_force(db, organization_id, end)
    if not (policy and (policy.settings or {}).get("vacation_from_reserve")):
        return
    vac: dict[uuid.UUID, Decimal] = {}
    for cid, amount in db.execute(
        select(Absence.contract_id, func.sum(AbsenceMonth.extra_gross)).join(Absence, Absence.id == AbsenceMonth.absence_id)
        .where(Absence.organization_id == organization_id, Absence.kind.in_(("vacation", "compensation")),
               AbsenceMonth.year == year, AbsenceMonth.month == month).group_by(Absence.contract_id)
    ):
        vac[cid] = Decimal(amount or 0)
    items = [(c, min(vac.get(c.contract.id, Decimal(0)), c.gross)) for c in calcs if not c.error and vac.get(c.contract.id)]
    if not items:
        return
    codes = {a.code: a.id for a in db.scalars(select(Account).where(Account.organization_id == organization_id, Account.is_group.is_not(True)))}

    def resolve(code: str) -> uuid.UUID | None:
        while code not in codes and "." in code:
            code = code.rsplit(".", 1)[0]
        return codes.get(code)

    def balance(acc: uuid.UUID | None) -> Decimal:
        if acc is None:
            return Decimal(0)
        base = select(func.coalesce(func.sum(EntryLine.amount), 0)).where(EntryLine.organization_id == organization_id, EntryLine.entry_date <= end)
        from app.catalogs.subaccounts import family_of

        ids = family_of(db, acc)
        k = db.scalar(base.where(EntryLine.credit_account_id.in_(ids)))
        # fără folosirea rezervei din calculul acestei luni (la recalcul liniile vechi sunt încă înregistrate)
        d = db.scalar(base.where(EntryLine.debit_account_id.in_(ids), ~((EntryLine.entry_date >= start) & EntryLine.description.like(f"{RESERVE_LABEL}%"))))
        return Decimal(k) - Decimal(d)

    acc1, acc2 = resolve("538.1.1"), resolve("538.1.2")
    total = sum((v for _, v in items), Decimal(0))
    total_cnas = sum((money(c.cnas * v / c.gross) for c, v in items if c.gross), Decimal(0))
    b1 = max(balance(acc1), Decimal(0))
    if acc2 == acc1:  # planul fără subconturi: un singur cont 538 pentru sumă și contribuții
        k1 = k2 = min(b1 / (total + total_cnas), Decimal(1)) if total + total_cnas else Decimal(0)
    else:
        b2 = max(balance(acc2), Decimal(0))
        k1 = min(b1 / total, Decimal(1)) if total else Decimal(0)
        k2 = min(b2 / total_cnas, Decimal(1)) if total_cnas else Decimal(0)
    for c, v in items:
        c.reserve_account_id, c.reserve_contrib_account_id = acc1, acc2
        c.reserve_amount = money(v * k1)
        c.reserve_cnas = money(c.cnas * v / c.gross * k2) if c.gross else Decimal(0)
        if c.reserve_amount or c.reserve_cnas:
            c.details["vacation_reserve"] = {"vacation": str(v), "from_reserve": str(c.reserve_amount), "cnas_from_reserve": str(c.reserve_cnas),
                                             "coef_amount": str(k1.quantize(Decimal("0.0001"))), "coef_cnas": str(k2.quantize(Decimal("0.0001")))}


def calculate_contract(
    db: Session, contract: Contract, year: int, month: int, allow_refund: bool = False
) -> ContractCalc | None:
    """Calculul unui contract pentru lună; None dacă contractul nu e activ în lună."""
    start, end = month_bounds(year, month)
    if not _active(contract.start_date, contract.end_date, start, end):
        return None
    if contract.type != ContractType.cim and contract.services_from is not None and start >= contract.services_from.replace(day=1):
        return None  # plătit ca „plată pentru servicii” (documentul „Plată către persoană fizică”), nu prin salarii
    period_start = max(start, contract.start_date)
    period_end = min(end, contract.end_date) if contract.end_date else end
    ctype = contract.type
    details: dict = {"rates": {}}
    if ctype == ContractType.cim:
        details["cumul_kind"] = cumul_kind_of(ctype, contract.is_main_job, contract.cumul_kind)

    def rate(code: str) -> TaxRate:
        r = rate_in_force(db, code, ctype, end)
        details["rates"][code] = {"id": str(r.id), "value": str(r.value), "legal_basis": r.legal_basis}
        return r

    entry_input = db.scalar(
        select(PayrollInput).where(
            PayrollInput.contract_id == contract.id, PayrollInput.year == year, PayrollInput.month == month
        )
    )
    act = entry_input.act_amount if entry_input is not None and ctype != ContractType.cim else None
    if ctype != ContractType.cim and (act is None or act <= 0):
        return None  # prestatorul se plătește doar în lunile în care e ales, cu suma din actul lunii
    sick_benefit = money(entry_input.sick_benefit) if entry_input and entry_input.sick_benefit else Decimal(0)
    if sick_benefit:
        details["sick_benefit"] = str(sick_benefit)
    from app.l5.payhooks import month_adjust, monthly_base

    base_amount, fx = monthly_base(db, contract.person.organization_id, contract, end)
    if fx:
        details["salary_fx"] = fx
    adjust = month_adjust(db, contract.id, year, month)
    if adjust.cnas_benefit:
        sick_benefit = money(sick_benefit + adjust.cnas_benefit)
        details["sick_benefit"] = str(sick_benefit)
    if adjust.extra_gross:
        details["absence_extra_gross"] = str(adjust.extra_gross)
    if ctype == ContractType.cim:
        from app.payroll.schedule import schedule_days

        # zilele graficului de lucru (fără grafic: zilele lucrătoare luni–vineri, fără sărbători)
        month_days = schedule_days(db, _full_period(contract), start, end)
        worked = schedule_days(db, contract, period_start, period_end)
        if entry_input is None or entry_input.worked_days is None:
            worked = max(0, worked - adjust.working_days_off)  # concediu / boală / fără plată: zile scoase din pontaj
            if adjust.working_days_off:
                details["absence_days_off"] = adjust.working_days_off
        if entry_input is not None and entry_input.worked_days is not None:
            available = max(0, worked - adjust.working_days_off)  # zilele de concediu / boală nu pot fi și lucrate
            if entry_input.worked_days > worked:  # contractul s-a scurtat după pontaj: se limitează, cu avertisment
                details["timesheet_warning"] = (
                    f"pontaj de {entry_input.worked_days} zile, perioada contractului are {worked}; s-au luat {available}"
                )
                worked = available
            elif entry_input.worked_days > available:  # absența s-a înregistrat după validarea pontajului
                details["timesheet_warning"] = (
                    f"pontaj de {entry_input.worked_days} zile lucrate, dar {adjust.working_days_off} zile sunt concediu / "
                    f"boală / absență înregistrate; s-au luat {available} — refaceți pontajul"
                )
                worked = available
            else:
                worked = entry_input.worked_days
            details["timesheet"] = True
        details["working_days"] = {"month": month_days, "worked": worked}
        gross = money(base_amount * worked / month_days) if month_days else Decimal(0)
        if getattr(contract, "fixed_salary", False) and adjust.vacation_gross and month_days:
            # salariu fix după buget: concediul se plătește din salariul zilelor lucrate + concediu, ca totalul
            # lunii să rămână cel din contract (zilele fără plată / boală scad salariul ca de obicei)
            paid_days = worked + adjust.vacation_days
            fixed = money(base_amount * paid_days / month_days)
            salary_part = max(Decimal(0), fixed - adjust.vacation_gross)
            details["fixed_salary"] = {"month_salary": str(fixed), "vacation": str(adjust.vacation_gross),
                                       "worked_part": str(salary_part), "proportional_worked_part": str(gross)}  # fmt: skip
            gross = salary_part
        gross = money(gross + adjust.extra_gross)
    else:
        if act is not None:
            base_amount = act_gross(db, contract, act, end)
            details["act_amount"] = {"amount": str(act), "basis": contract.amount_basis or "gross", "gross": str(base_amount)}
        gross = money(base_amount + adjust.extra_gross)

    cnas_rate = rate("CNAS_EMPLOYER")
    cnas = _percent(gross, cnas_rate)
    cnam = _percent(gross, rate("CNAM_EMPLOYEE"))

    personal = spouse = dependents = Decimal(0)
    income_rate = rate("INCOME_TAX")
    if exemption_allowed(contract):
        carrier = exemption_carrier_of(db, contract.person_id, start, end)
        monthly = _claim_amounts(db, contract, start, end, details)
        spent = exemption_spent(db, contract.person_id, year, month)
        if spent is not None and any(monthly.values()):
            monthly = {k: Decimal(0) for k in monthly}
            py, pm = pay_month(db, contract.person.organization_id, year, month)
            details["exemption_paid_month"] = (
                f"fără scutiri: salariul lunii {spent[1]:02d}.{spent[0]} se plătește tot în {pm:02d}.{py}, "
                "iar scutirile lunii de plată s-au acordat la el"
            )
        if carrier is not None:  # scutirile se aplică la acordul de cumul intern ales
            monthly = {k: Decimal(0) for k in monthly}
            details["exemptions_moved_to"] = carrier.number or str(carrier.id)
        state = ytd_before(db, contract, year, month, income_rate, no_exemptions=carrier is not None)
        step = ytd_step(
            state,
            gross=gross, cnam=cnam, personal=monthly["personal"], spouse=monthly["spouse"],
            dependents=monthly["dependents"], tax_rate=income_rate, ceiling=_ceiling(db, end),
            allow_refund=allow_refund,
        )  # fmt: skip
        personal, spouse, dependents = step.personal, step.spouse, step.dependents
        taxable, income_tax = step.taxable, step.to_withhold
        # scutirea acordată în luna aceasta (câmpurile entry-ului țin suma cumulată de la începutul anului)
        details["exemption_month"] = str(sum(monthly.values(), Decimal(0)) if not step.ceiling_exceeded else Decimal(0))
        details["cumulative"] = {
            "gross": str(step.state.gross),
            "cnam": str(step.state.cnam),
            "base": str(step.base),
            "personal_exemption": str(personal),
            "spouse_exemption": str(spouse),
            "dependents_exemption": str(dependents),
            "taxable": str(taxable),
            "cumulated_tax": str(step.cumulated_tax),
            "withheld_before": str(step.withheld_before),
            "to_withhold": str(income_tax),
            "ceiling_exceeded": step.ceiling_exceeded,
        }
        if step.ceiling_exceeded:
            details["exemption_warnings"] = [
                *details.get("exemption_warnings", []),
                "venitul anual a atins plafonul — scutirile personale se pierd (impozitul cumulat se recalculează)",
            ]
    elif ctype == ContractType.cim and contract.cumul_kind == CUMUL_INTERN:
        # cumul intern: scutirile s-au aplicat la contractul de bază; veniturile se adună în baza cumulativă
        income_tax, taxable, extra = internal_cumul_tax(db, contract, year, month, income_rate, allow_refund)
        details.update(extra)
    else:
        # cumul extern (scutirea se aplică la celălalt angajator) și contractul civil: fără scutiri,
        # fără bază cumulată — doar 12% din (brut − CNAM), lună de lună
        taxable = max(Decimal(0), gross - cnam)
        income_tax = _percent(taxable, income_rate)
        if ctype == ContractType.cim:
            details["cumul_extern"] = {"employer": contract.external_employer, "note": "fără scutiri la noi"}
    net = gross - cnam - income_tax
    if ctype == ContractType.cim and it_park_resident(db, contract.person.organization_id, end):
        # rezident IT Park (Legea 77/2016, art. 19): impozitul pe venit, CNAS și CNAM sunt incluse în impozitul unic
        cnas = cnam = income_tax = taxable = personal = spouse = dependents = Decimal(0)
        net = gross
        details.pop("cumulative", None)
        details["it_park"] = "impozit unic IT Park: fără impozit pe venit, CNAS și CNAM separate"

    calc = ContractCalc(
        contract=contract,
        person=contract.person,
        income_code=INCOME_CODES[ctype],
        period_start=period_start,
        period_end=period_end,
        gross=gross,
        cnas=cnas,
        cnas_tariff=cnas_rate.value,
        cnam=cnam,
        personal_exemption=personal,
        dependents_exemption=dependents + spouse,
        taxable=taxable,
        income_tax=income_tax,
        net=net,
        details=details,
        sick_benefit=sick_benefit,
    )
    _split_funding(db, calc, start, end)
    _apply_accounting_params(db, calc, end)
    return calc


def it_park_resident(db: Session, organization_id, on_date: date) -> bool:
    from app.posting.rules import policy_in_force

    policy = policy_in_force(db, organization_id, on_date)
    return bool(policy and (policy.settings or {}).get("it_park_resident"))


def _apply_accounting_params(db: Session, calc: ContractCalc, on_date: date) -> None:
    """L5 9.2: contul de cheltuială / articolul / linia bugetară din „Parametrii de contabilizare a salariului”."""
    from app.l5.service import resolve_param
    from app.l6.service import account_by_code

    org = calc.person.organization_id
    param = resolve_param(db, org, on_date, income_code=calc.income_code, person_id=calc.person.id,
                          department_id=calc.contract.department_id)
    if param is None:
        return
    calc.expense_account_id = account_by_code(db, org, param.expense_account).id
    calc.cost_item_id = param.cost_item_id
    calc.param_budget_line_id = param.budget_line_id
    if param.budget_line_id:
        calc.param_line_grant_id = db.scalar(select(BudgetLine.grant_id).where(BudgetLine.id == param.budget_line_id))
    calc.details["accounting_param"] = {"account": param.expense_account, "scope": param.scope, "valid_from": param.valid_from.isoformat()}


def _nko_line(db: Session, calc: "ContractCalc", on_date: date) -> uuid.UUID | None:
    from app.nko.service import resolve_payroll_line

    return resolve_payroll_line(
        db, calc.person.organization_id, on_date,
        income_code=calc.income_code, person_id=calc.person.id, department_id=calc.contract.department_id,
    )  # fmt: skip


def _nko_line_in_grant(db: Session, calc: "ContractCalc", on_date: date, grant_id: uuid.UUID) -> uuid.UUID | None:
    """Linia determinată de NKO, dacă aparține grantului contractului (altfel rămâne gol)."""
    line_id = _nko_line(db, calc, on_date)
    if line_id is None:
        return None
    return db.scalar(select(BudgetLine.id).where(BudgetLine.id == line_id, BudgetLine.grant_id == grant_id))


def _grant_cnas_line(db: Session, grant: Grant | None) -> uuid.UUID | None:
    """Linia CNAS din fișa proiectului, dacă e încă o linie a proiectului."""
    line_id = getattr(grant, "cnas_budget_line_id", None) if grant is not None else None
    if line_id is None:
        return None
    return db.scalar(select(BudgetLine.id).where(BudgetLine.id == line_id, BudgetLine.grant_id == grant.id))


def _nko_whole_month(db: Session, calc: "ContractCalc", on_date: date) -> bool:
    """Contract fără finanțare: proiectul rezultă din linia bugetară a salariilor (100% pe ea)."""
    line_id = _nko_line(db, calc, on_date)
    if line_id is None:
        return False
    line = db.get(BudgetLine, line_id)
    grant = db.get(Grant, line.grant_id)
    calc.parts = [FundingPart(grant, line.id, HUNDRED, cnas_line_id=_grant_cnas_line(db, grant))]
    for name in AMOUNTS:
        calc.parts[0].amounts[name] = getattr(calc, name)
    return True


def _split_funding(db: Session, calc: ContractCalc, start: date, end: date) -> None:
    """Cotele se ponderează cu zilele pe care le acoperă în perioada lucrată a lunii, deci
    finanțarea se poate schimba de la un grant la altul în mijlocul lunii; în fiecare zi
    suma cotelor trebuie să fie 100%."""
    first, last = calc.period_start, calc.period_end
    rows = [f for f in calc.contract.funding if _active(f.valid_from, f.valid_to, first, last)]
    if not rows:
        # fără repartizare pe granturi: linia bugetară a salariilor din setările ONG (NKO), cu prioritatea din 1C
        if _nko_whole_month(db, calc, last):
            _record_funding(calc)
            return
        if not _is_ngo(db, calc.person.organization_id):
            # SRL, SA, ÎI...: salariul e cheltuiala activității proprii, fără proiect
            calc.parts = [FundingPart(None, None, HUNDRED, {name: getattr(calc, name) for name in AMOUNTS})]
            _record_funding(calc)
            return
    day, uncovered = first, []
    while day <= last:
        total = sum((f.share_percent for f in rows if _active(f.valid_from, f.valid_to, day, day)), Decimal(0))
        if total != HUNDRED:
            uncovered.append((day, total))
        day += timedelta(days=1)
    if uncovered:
        day, total = uncovered[0]
        calc.error = (
            f"finanțarea contractului acoperă {total}% la {day:%d.%m.%Y} — completați în contract „Finanțarea” "
            "(proiectul sau sursele proprii) până la 100% în fiecare zi"
        )
        return
    period_days = (last - first).days + 1
    weights = []
    for f in rows:
        days = (min(last, f.valid_to or last) - max(first, f.valid_from)).days + 1
        weights.append(f.share_percent * days)
    grants = {g.id: g for g in db.scalars(select(Grant).where(Grant.id.in_({f.grant_id for f in rows})))}
    calc.parts = [
        FundingPart(
            grants[f.grant_id],
            f.budget_line_id or _nko_line_in_grant(db, calc, last, f.grant_id),
            money(w / period_days),
            cnas_line_id=f.cnas_budget_line_id or _grant_cnas_line(db, grants[f.grant_id]),
        )
        for f, w in zip(rows, weights, strict=True)
    ]
    shares = weights
    for name in AMOUNTS:
        for part, value in zip(calc.parts, split(getattr(calc, name), shares), strict=True):
            part.amounts[name] = value
    _record_funding(calc)


def _is_ngo(db: Session, organization_id: uuid.UUID) -> bool:
    from app.workspaces.models import Organization

    org = db.get(Organization, organization_id)
    return org is None or str(getattr(org.entity_type, "value", org.entity_type)).startswith("ngo")


def _record_funding(calc: ContractCalc) -> None:
    calc.details["funding"] = [
        {
            "grant_id": str(p.grant.id) if p.grant else None,
            "grant_code": p.grant.code if p.grant else None,
            "budget_line_id": str(p.budget_line_id) if p.budget_line_id else None,
            **({"cnas_budget_line_id": str(p.cnas_line_id)} if p.cnas_line_id and p.cnas_line_id != p.budget_line_id else {}),
            "share": str(p.share),
            **{k: str(v) for k, v in p.amounts.items()},
        }
        for p in calc.parts
    ]


def contract_operations(calc: ContractCalc, year: int, month: int) -> list[OperationInput]:
    person = [AnalyticsInput(side="K", subconto_type=SubcontoType.person, ref_id=calc.person.id)]
    person_d = [AnalyticsInput(side="D", subconto_type=SubcontoType.person, ref_id=calc.person.id)]
    label = f"{calc.income_code} {month:02d}.{year} — {calc.person.full_name}"
    ops: list[OperationInput] = []
    for part in calc.parts:
        funding = funding_of(part.grant) if part.grant else "commercial"
        a = part.amounts

        line_id = part.budget_line_id
        if line_id is None and calc.param_budget_line_id is not None:
            line_id = calc.param_budget_line_id if part.grant and calc.param_line_grant_id == part.grant.id else None

        cnas_line = part.cnas_line_id or line_id

        def op(operation: str, amount: Decimal, analytics: list, what: str, part=part, funding=funding, line_id=line_id):
            expense = operation in ("salary_expense", "employer_contribution")
            return OperationInput(
                operation=operation,
                amount=amount,
                attributes={"funding": funding, "income_code": calc.income_code},
                grant_id=part.grant.id if part.grant else None,
                budget_line_id=cnas_line if operation == "employer_contribution" else line_id,
                cost_item_id=calc.cost_item_id if expense else None,
                debit_account_id=calc.expense_account_id if expense else None,
                department_id=calc.contract.department_id if expense else None,  # locul de cost (secția / comanda)
                description=f"{what}: {label}",
                analytics=list(analytics),
            )

        # partea concediului acoperită din rezerva 538, repartizată pe sursele de finanțare ca și brutul
        r_sum = money(calc.reserve_amount * a["gross"] / calc.gross) if calc.reserve_amount and calc.gross else Decimal(0)
        r_cnas = money(calc.reserve_cnas * a["cnas"] / calc.cnas) if calc.reserve_cnas and calc.cnas else Decimal(0)
        candidates = [
            op("salary_expense", a["gross"] - r_sum, person, "Salariu calculat"),
            op("employer_contribution", a["cnas"] - r_cnas, [], "Contribuția CNAS"),
        ]
        if r_sum:
            o = op("salary_expense", r_sum, person, RESERVE_LABEL)
            o.debit_account_id, o.cost_item_id, o.budget_line_id, o.description = calc.reserve_account_id, None, None, f"{RESERVE_LABEL}: {label}"
            candidates.append(o)
        if r_cnas:
            o = op("employer_contribution", r_cnas, [], RESERVE_LABEL)
            o.debit_account_id, o.cost_item_id, o.budget_line_id, o.description = calc.reserve_contrib_account_id, None, None, f"{RESERVE_LABEL} (CNAS): {label}"
            candidates.append(o)
        if funding == "special_purpose":  # partea din rezervă a fost recunoscută ca cheltuială la constituirea rezervei
            candidates.append(op("income_recognition", a["gross"] + a["cnas"] - r_sum - r_cnas, [], "Venituri din grant"))
        candidates += [
            op("cnam_withholding", a["cnam"], person_d, "Prima CNAM reținută"),
            op("income_tax_withholding", a["income_tax"], person_d, "Impozit pe venit reținut"),
        ]
        ops += [o for o in candidates if o.amount > 0]
    return ops


@dataclass
class PayrollPlan:
    year: int
    month: int
    calcs: list[ContractCalc] = field(default_factory=list)
    lines: list[GeneratedLine] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def active_contracts(db: Session, organization_id: uuid.UUID, start: date, end: date) -> list[Contract]:
    return list(
        db.scalars(
            select(Contract)
            .join(Person, Person.id == Contract.person_id)
            .where(
                Person.organization_id == organization_id,
                Contract.start_date <= end,
                or_(Contract.end_date.is_(None), Contract.end_date >= start),
            )
            .options(
                selectinload(Contract.person), selectinload(Contract.funding), selectinload(Contract.exemptions)
            )
            .order_by(Person.full_name, Contract.start_date)
        )
    )


def plan(db: Session, organization_id: uuid.UUID, year: int, month: int, allow_refund: bool = False) -> PayrollPlan:
    """Calculul lunii fără să scrie nimic (previzualizare); `run` îl înregistrează."""
    start, end = month_bounds(year, month)
    result = PayrollPlan(year, month)
    for contract in active_contracts(db, organization_id, start, end):
        who = f"{contract.person.full_name} ({contract.number or contract.type.value})"
        try:
            calc = calculate_contract(db, contract, year, month, allow_refund)
        except PostingError as exc:
            result.errors.append(f"{who}: {exc}")
            continue
        if calc is None:
            continue
        result.calcs.append(calc)
        if calc.error:
            result.errors.append(f"{who}: {calc.error}")
    apply_vacation_reserve(db, organization_id, year, month, result.calcs)
    for calc in result.calcs:
        if calc.error:
            continue
        who = f"{calc.person.full_name} ({calc.contract.number or calc.contract.type.value})"
        ops = contract_operations(calc, year, month)
        if not ops:
            continue
        try:
            result.lines += build_lines(
                db, organization_id=organization_id, document_type=DOCUMENT_TYPE, doc_date=end, operations=ops
            )
        except PostingError as exc:
            result.errors.append(f"{who}: {exc}")
    return result


def ensure_budget_line(db: Session, organization_id: uuid.UUID, grant_id: uuid.UUID, line_id: uuid.UUID | None):
    """Verifică grantul și linia de buget (linia trebuie să fie a grantului)."""
    grant = db.scalar(select(Grant).where(Grant.id == grant_id, Grant.organization_id == organization_id))
    if grant is None:
        raise PostingError("Grantul nu aparține organizației")
    if line_id is not None and db.scalar(
        select(BudgetLine.id).where(BudgetLine.id == line_id, BudgetLine.grant_id == grant_id)
    ) is None:
        raise PostingError("Linia de buget nu aparține grantului")
    return grant


def exemption_carrier_of(db: Session, person_id: uuid.UUID, start: date, end: date) -> Contract | None:
    """CIM-ul de cumul intern care poartă scutirile persoanei în perioadă (dacă s-a ales unul)."""
    for c in db.scalars(
        select(Contract).where(
            Contract.person_id == person_id, Contract.type == ContractType.cim, Contract.cumul_kind == CUMUL_INTERN,
            Contract.exemption_carrier.is_(True),
        )
    ):
        if _active(c.start_date, c.end_date, start, end):
            return c
    return None


class _FullPeriod:
    """Contractul fără limitele de dată, pentru zilele graficului pe toată luna (numitorul proporției)."""

    def __init__(self, contract: Contract):
        self.schedule_id, self.work_rate = contract.schedule_id, contract.work_rate
        self.start_date, self.end_date = date(1900, 1, 1), None


def _full_period(contract: Contract):
    return _FullPeriod(contract)


def exemption_allowed(contract: Contract) -> bool:
    return contract.type == ContractType.cim and bool(contract.is_main_job)


def cumul_kind_of(type_: ContractType, is_main_job: bool | None, cumul_kind: str | None) -> str | None:
    """Felul contractului: baza / intern / extern (None la contractul civil). Fără `cumul_kind`, se deduce din `is_main_job`."""
    if type_ != ContractType.cim:
        return None
    if cumul_kind:
        return cumul_kind
    return CUMUL_BAZA if is_main_job else CUMUL_EXTERN

