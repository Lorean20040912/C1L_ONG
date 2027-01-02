"""Modelul ONG din instrucțiunea 1C (NKO): cursul liniei bugetare, linia salariilor, registrele proiectelor,
datoria de finanțare, distribuirea cheltuielilor pe proiecte și închiderea contului 537.

Principiu (nko-instructiune-1c.txt): încasarea țintă Kt 425 / 537, consumul Dt 537, la sfârșit de lună închiderea
Dt 425 — Kt 537; la orice Dt 716 se adaugă Dt 537 — Kt 616. Registrele „Cheltuieli pe proiecte” și „Executarea
proiectelor” nu se țin ca tabele separate: se deduc din registrul contabil (și din plățile marcate „pe proiect”
la metoda de casă), deci nu pot ieși din sincron cu înregistrările.
Funcțiile de aici nu fac commit.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.bank.rates import rate_on
from app.catalogs.models import Account
from app.core.enums import DocumentType, PaymentDirection
from app.documents.models import Document, PaymentOrder
from app.grants.models import BudgetLine, Donor, Grant, GrantDonor
from app.month_close.depreciation import month_bounds
from app.nko.models import (
    BudgetLineRate,
    Closing537,
    Closing537Line,
    CostDistribution,
    CostDistributionLine,
    FundingAccrual,
    FundingAccrualLine,
    PayrollBudgetLine,
)
from app.posting.engine import PostingError, post_document, unpost_document
from app.posting.models import EntryLine
from app.posting.rules import OperationInput, build_lines, policy_in_force

CENT = Decimal("0.01")
RATE_Q = Decimal("0.0001")
METHODS = ("cash", "accrual")
DISTRIBUTION_METHODS = ("equal_receipts_month", "equal_receipts_cumulative", "direct_expenses", "direct_expenses_item")
# prioritatea la determinarea liniei bugetare a salariilor (instrucțiunea 1C, pct. 1.1–1.5)
PAYROLL_SCOPES = ("income_type", "person", "department", "organization", "department_line")


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def split(amount: Decimal, weights: list[Decimal]) -> list[Decimal]:
    """Împarte suma proporțional cu ponderile; diferența de rotunjire merge pe ultimul rând."""
    total = sum(weights, Decimal(0))
    parts = [money(amount * w / total) for w in weights]
    parts[-1] += amount - sum(parts, Decimal(0))
    return parts


# ───────────── politica contabilă ONG ─────────────


def expense_method(db: Session, organization_id: uuid.UUID, on_date: date) -> str:
    """Metoda de consum al surselor țintă la data dată: `cash` (de casă) sau `accrual` (angajamente, implicit)."""
    policy = policy_in_force(db, organization_id, on_date)
    value = (policy.settings or {}).get("nko_expense_method") if policy else None
    return value if value in METHODS else "accrual"


# ───────────── cursul liniei bugetare ─────────────


def line_rate(db: Session, organization_id: uuid.UUID, budget_line_id: uuid.UUID, on_date: date) -> Decimal | None:
    """Cursul istoric al liniei, valabil la data documentului (ultimul cu `valid_from` ≤ data)."""
    return db.scalar(
        select(BudgetLineRate.rate)
        .where(
            BudgetLineRate.organization_id == organization_id,
            BudgetLineRate.budget_line_id == budget_line_id,
            BudgetLineRate.valid_from <= on_date,
        )
        .order_by(BudgetLineRate.valid_from.desc())
        .limit(1)
    )


def project_rate(
    db: Session, organization_id: uuid.UUID, grant: Grant, budget_line_id: uuid.UUID | None, on_date: date
) -> Decimal | None:
    """Cursul de recalcul în valuta proiectului: cel al liniei, altfel cursul BNM; 1 pentru MDL."""
    if grant.currency == "MDL":
        return Decimal(1)
    rate = line_rate(db, organization_id, budget_line_id, on_date) if budget_line_id else None
    if rate is None:
        bnm = rate_on(db, organization_id, grant.currency, on_date)
        rate = bnm.rate if bnm else None
    return rate


def to_project_currency(amount_mdl: Decimal, rate: Decimal | None) -> Decimal | None:
    return None if not rate else money(amount_mdl / rate)


# ───────────── linia bugetară a salariilor ─────────────


def resolve_payroll_line(
    db: Session,
    organization_id: uuid.UUID,
    on_date: date,
    *,
    income_code: str | None = None,
    person_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
) -> uuid.UUID | None:
    """Prioritate: tipul de calcul → angajat → subdiviziune → organizație → subdiviziune–linie bugetară."""
    keys = {
        "income_type": income_code,
        "person": str(person_id) if person_id else None,
        "department": str(department_id) if department_id else None,
        "organization": "",
        "department_line": str(department_id) if department_id else None,
    }
    for scope in PAYROLL_SCOPES:
        key = keys[scope]
        if key is None:
            continue
        found = db.scalar(
            select(PayrollBudgetLine.budget_line_id)
            .where(
                PayrollBudgetLine.organization_id == organization_id,
                PayrollBudgetLine.scope == scope,
                PayrollBudgetLine.ref_key == key,
                PayrollBudgetLine.valid_from <= on_date,
            )
            .order_by(PayrollBudgetLine.valid_from.desc())
            .limit(1)
        )
        if found:
            return found
    return None


# ───────────── registrele proiectelor ─────────────


@dataclass
class Movement:
    kind: str  # receipt / expense
    date: date
    grant_id: uuid.UUID
    budget_line_id: uuid.UUID | None
    amount: Decimal  # MDL
    document_id: uuid.UUID
    currency: str | None = None
    currency_amount: Decimal | None = None
    rate: Decimal | None = None


def _codes(db: Session, organization_id: uuid.UUID) -> dict[uuid.UUID, str]:
    return dict(db.execute(select(Account.id, Account.code).where(Account.organization_id == organization_id)).all())


def project_movements(
    db: Session,
    organization_id: uuid.UUID,
    start: date,
    end: date,
    method: str | None = None,
    exclude_documents: set[uuid.UUID] | None = None,
) -> list[Movement]:
    """„Executarea proiectelor” (încasări) și „Cheltuieli pe proiecte” (consum) pe perioadă.

    Încasarea țintă: Dt bancă/casă (24x) — Kt 537 / 425 / 234.4 pe proiect, suma în lei la cursul zilei.
    Consumul, după politica ONG: la angajamente = Dt 716; de casă = plățile marcate „pe proiect”.
    Valuta proiectului se recalculează la cursul liniei bugetare."""
    method = method or expense_method(db, organization_id, end)
    codes = _codes(db, organization_id)
    grants = {g.id: g for g in db.scalars(select(Grant).where(Grant.organization_id == organization_id))}
    rows: list[Movement] = []
    lines = db.scalars(
        select(EntryLine).where(
            EntryLine.organization_id == organization_id,
            EntryLine.entry_date.between(start, end),
            EntryLine.grant_id.is_not(None),
        )
    )
    for e in lines:
        if exclude_documents and e.document_id in exclude_documents:
            continue
        debit, credit = codes.get(e.debit_account_id, ""), codes.get(e.credit_account_id, "")
        kind = None
        if debit.startswith("24") and credit.startswith(("537", "425", "234.4")):
            kind = "receipt"
        elif method == "accrual" and debit.startswith("716"):
            kind = "expense"
        if kind:
            rows.append(Movement(kind, e.entry_date, e.grant_id, e.budget_line_id, e.amount, e.document_id))
    if method == "cash":
        paid = db.execute(
            select(Document, PaymentOrder)
            .join(PaymentOrder, PaymentOrder.document_id == Document.id)
            .where(
                Document.organization_id == organization_id,
                Document.doc_date.between(start, end),
                Document.is_posted.is_(True),
                PaymentOrder.direction == PaymentDirection.outgoing,
                PaymentOrder.nko_grant_id.is_not(None),
            )
        )
        for doc, order in paid:
            if exclude_documents and doc.id in exclude_documents:
                continue
            rows.append(
                Movement("expense", doc.doc_date, order.nko_grant_id, order.nko_budget_line_id,
                         doc.total_amount or Decimal(0), doc.id)  # fmt: skip
            )
    for m in rows:
        grant = grants.get(m.grant_id)
        if grant is not None and grant.currency != "MDL":
            m.currency = grant.currency
            m.rate = project_rate(db, organization_id, grant, m.budget_line_id, m.date)
            m.currency_amount = to_project_currency(m.amount, m.rate)
    return rows


# ───────────── „Calcul surse țintă” (datoria de finanțare) ─────────────


def _grant(db: Session, organization_id: uuid.UUID, grant_id: uuid.UUID) -> Grant:
    grant = db.scalar(select(Grant).where(Grant.id == grant_id, Grant.organization_id == organization_id))
    if grant is None:
        raise PostingError("Proiectul nu aparține organizației")
    return grant


def _new_document(db: Session, organization_id: uuid.UUID, number: str, doc_date: date, user_id, total=None) -> Document:
    doc = Document(
        organization_id=organization_id, type=DocumentType.other, doc_number=number, doc_date=doc_date,
        total_amount=total, uploaded_by=user_id,
    )  # fmt: skip
    db.add(doc)
    db.flush()
    return doc


def _post(db, organization_id, doc: Document, generated, user_id) -> None:
    post_document(
        db, organization_id=organization_id, document_id=doc.id, lines=[g.line for g in generated], user_id=user_id,
        rule_refs=sorted({f"{g.rule.id} ({g.rule.source_ref})" for g in generated}),
    )  # fmt: skip


@dataclass
class AccrualRow:
    donor_id: uuid.UUID | None
    donor_name: str | None
    currency: str
    currency_amount: Decimal
    rate: Decimal
    amount: Decimal


def accrual_fill(
    db: Session, organization_id: uuid.UUID, grant: Grant, on_date: date
) -> list[AccrualRow]:
    """Butonul „Completează”: donorii proiectului, suma în valuta proiectului, în lei la cursul zilei."""
    if grant.currency == "MDL":
        rate = Decimal(1)
    else:
        found = rate_on(db, organization_id, grant.currency, on_date)
        if found is None:
            raise PostingError(f"Lipsește cursul {grant.currency} la {on_date:%d.%m.%Y}")
        rate = found.rate
    donors = db.execute(
        select(GrantDonor, Donor).join(Donor, Donor.id == GrantDonor.donor_id).where(GrantDonor.grant_id == grant.id)
    ).all()
    parts: list[tuple[uuid.UUID | None, str | None, Decimal]] = []
    for link, donor in donors:
        value = link.amount if link.amount is not None else (
            money(grant.total_amount * link.share_percent / 100) if link.share_percent is not None else None
        )
        if value:
            parts.append((donor.id, donor.name, value))
    if not parts:
        parts = [(None, None, grant.total_amount)]
    return [AccrualRow(d, n, grant.currency, v, rate, money(v * rate)) for d, n, v in parts]


def create_accrual(
    db: Session,
    organization_id: uuid.UUID,
    grant_id: uuid.UUID,
    doc_date: date,
    user_id,
    rows: list[AccrualRow] | None = None,
) -> FundingAccrual:
    grant = _grant(db, organization_id, grant_id)
    if not grant.accrue_funding_debt:
        raise PostingError("Proiectul nu are bifat „Calculează datorie de finanțare”")
    if grant.account_id is None:
        raise PostingError("Proiectul nu are contul de proiect (425 / 537)")
    rows = rows or accrual_fill(db, organization_id, grant, doc_date)
    if any(r.amount <= 0 for r in rows):
        raise PostingError("Sumele datoriei de finanțare trebuie să fie pozitive")
    count = db.scalar(select(func.count()).select_from(FundingAccrual).where(FundingAccrual.organization_id == organization_id))
    doc = _new_document(
        db, organization_id, f"CST-{grant.code}-{count + 1}", doc_date, user_id, sum((r.amount for r in rows), Decimal(0))
    )
    generated = build_lines(
        db,
        organization_id=organization_id,
        document_type="nko.funding_accrual",
        doc_date=doc_date,
        operations=[
            OperationInput(
                operation="accrual",
                amount=r.amount,
                attributes={"currency_kind": "mdl" if r.currency == "MDL" else "fx"},
                grant_id=grant.id,
                credit_account_id=grant.account_id,
                currency=None if r.currency == "MDL" else r.currency,
                currency_amount=None if r.currency == "MDL" else r.currency_amount,
                description=f"Datorie de finanțare {grant.code}" + (f" — {r.donor_name}" if r.donor_name else ""),
            )
            for r in rows
        ],
    )
    _post(db, organization_id, doc, generated, user_id)
    header = FundingAccrual(
        organization_id=organization_id, document_id=doc.id, grant_id=grant.id, doc_date=doc_date, created_by=user_id
    )
    db.add(header)
    db.flush()
    for r in rows:
        db.add(
            FundingAccrualLine(
                organization_id=organization_id, accrual_id=header.id, donor_id=r.donor_id, currency=r.currency,
                currency_amount=r.currency_amount, rate=r.rate, amount=r.amount,
            )
        )  # fmt: skip
    db.flush()
    return header


def cancel_accrual(db: Session, organization_id: uuid.UUID, accrual_id: uuid.UUID, user_id) -> None:
    header = db.scalar(
        select(FundingAccrual).where(FundingAccrual.id == accrual_id, FundingAccrual.organization_id == organization_id)
    )
    if header is None:
        raise PostingError("Documentul nu a fost găsit")
    doc_id = header.document_id
    unpost_document(db, organization_id=organization_id, document_id=doc_id, user_id=user_id)
    db.delete(header)
    db.flush()
    db.delete(db.get(Document, doc_id))
    db.flush()


def debt_balance(db: Session, organization_id: uuid.UUID, grant_id: uuid.UUID, on_date: date) -> Decimal:
    """Datoria de finanțare rămasă: Dt 234.4* minus Kt 234.4* (stinsă prin încasarea țintă) pe proiect."""
    codes = _codes(db, organization_id)
    total = Decimal(0)
    for e in db.scalars(
        select(EntryLine).where(
            EntryLine.organization_id == organization_id, EntryLine.grant_id == grant_id, EntryLine.entry_date <= on_date
        )
    ):
        if codes.get(e.debit_account_id, "").startswith("234.4"):
            total += e.amount
        if codes.get(e.credit_account_id, "").startswith("234.4"):
            total -= e.amount
    return total


# ───────────── „Distribuirea cheltuielilor pe proiecte” ─────────────


@dataclass
class DistRow:
    grant: Grant
    line: BudgetLine
    base: Decimal
    coefficient: Decimal
    amount: Decimal = Decimal(0)


@dataclass
class DistPlan:
    pool: Decimal = Decimal(0)
    amount: Decimal = Decimal(0)
    rows: list[DistRow] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def pool_account(db: Session, organization_id: uuid.UUID, on_date: date) -> Account | None:
    """Contul costurilor fără proiect: `acc_nko_pool` din politică (implicit 824.2 din 1C)."""
    policy = policy_in_force(db, organization_id, on_date)
    code = ((policy.settings or {}).get("acc_nko_pool") if policy else None) or "824.2"
    return _account_by_code(db, organization_id, code)


def _account_by_code(db: Session, organization_id: uuid.UUID, code: str) -> Account | None:
    return db.scalar(select(Account).where(Account.organization_id == organization_id, Account.code == code))


def distribution_pool(
    db: Session, organization_id: uuid.UUID, end: date, cost_item_id: uuid.UUID, exclude: uuid.UUID | None
) -> Decimal:
    """Soldul debitor al lui 824.2 pe articolul de cheltuieli (costuri fără proiect), până la sfârșitul lunii."""
    acc = pool_account(db, organization_id, end)
    if acc is None:
        raise PostingError("Contul costurilor fără proiect (824.2) lipsește din planul de conturi; alegeți altul în Setări")
    base = (
        EntryLine.organization_id == organization_id, EntryLine.cost_item_id == cost_item_id, EntryLine.entry_date <= end,
    )  # fmt: skip

    def total(column):
        query = select(func.coalesce(func.sum(EntryLine.amount), 0)).where(*base, column == acc.id)
        if exclude is not None:
            query = query.where(EntryLine.document_id != exclude)
        return db.scalar(query)

    return total(EntryLine.debit_account_id) - total(EntryLine.credit_account_id)


def distribution_plan(
    db: Session,
    organization_id: uuid.UUID,
    year: int,
    month: int,
    cost_item_id: uuid.UUID,
    method: str,
    amount: Decimal | None = None,
    exclude: uuid.UUID | None = None,
) -> DistPlan:
    if method not in DISTRIBUTION_METHODS:
        raise PostingError("Metoda de distribuire necunoscută")
    start, end = month_bounds(year, month)
    plan = DistPlan(pool=distribution_pool(db, organization_id, end, cost_item_id, exclude))
    plan.amount = amount if amount is not None else plan.pool
    if plan.amount <= 0:
        plan.errors.append("Nu există costuri nedistribuite pe acest articol de cheltuieli")
        return plan
    if plan.amount > plan.pool:
        plan.errors.append(f"Suma de distribuit ({plan.amount}) depășește costurile acumulate pe 824.2 ({plan.pool})")
        return plan
    grants = {
        g.id: g
        for g in db.scalars(
            select(Grant).where(Grant.organization_id == organization_id, Grant.is_closed.is_not(True))
        )
    }
    # liniile versiunii curente ale proiectelor deschise cu articolul ales
    from app.grants.admin_router import current_version_id

    lines = [
        ln
        for ln in db.scalars(
            select(BudgetLine).where(BudgetLine.grant_id.in_(list(grants)), BudgetLine.cost_item_id == cost_item_id)
        )
        if ln.budget_version_id == current_version_id(db, ln.grant_id)
    ]
    by_grant: dict[uuid.UUID, list[BudgetLine]] = {}
    for ln in sorted(lines, key=lambda x: x.code):
        by_grant.setdefault(ln.grant_id, []).append(ln)
    base: dict[uuid.UUID, Decimal] = {}  # linia → baza de calcul
    if method in ("equal_receipts_month", "equal_receipts_cumulative"):
        first = start if method == "equal_receipts_month" else date(1900, 1, 1)
        receipts: dict[uuid.UUID, Decimal] = {}
        for m in project_movements(db, organization_id, first, end, "accrual", {exclude} if exclude else None):
            if m.kind == "receipt":
                receipts[m.grant_id] = receipts.get(m.grant_id, Decimal(0)) + m.amount
        for gid, total in receipts.items():
            glines = by_grant.get(gid)
            if glines and total > 0:
                for ln, part in zip(glines, split(total, [Decimal(1)] * len(glines))):
                    base[ln.id] = part
    else:
        spent: dict[tuple, Decimal] = {}
        query = (
            select(EntryLine.grant_id, EntryLine.budget_line_id, func.sum(EntryLine.amount))
            .join(Account, Account.id == EntryLine.debit_account_id)
            .where(
                EntryLine.organization_id == organization_id,
                EntryLine.entry_date.between(start, end),
                EntryLine.grant_id.is_not(None),
                Account.code.like("716%"),
            )
            .group_by(EntryLine.grant_id, EntryLine.budget_line_id)
        )
        if exclude is not None:
            query = query.where(EntryLine.document_id != exclude)
        for gid, lid, total in db.execute(query):
            spent[(gid, lid)] = total
        if method == "direct_expenses":
            per_grant: dict[uuid.UUID, Decimal] = {}
            for (gid, _), total in spent.items():
                per_grant[gid] = per_grant.get(gid, Decimal(0)) + total
            for gid, total in per_grant.items():
                glines = by_grant.get(gid)
                if glines and total > 0:
                    for ln, part in zip(glines, split(total, [Decimal(1)] * len(glines))):
                        base[ln.id] = part
        else:
            for ln in lines:
                total = spent.get((ln.grant_id, ln.id), Decimal(0))
                if total > 0:
                    base[ln.id] = total
    if not base:
        plan.errors.append("Nu există proiecte și linii bugetare cu articolul ales pentru baza de calcul")
        return plan
    by_id = {ln.id: ln for ln in lines}
    ids = sorted(base, key=lambda i: (grants[by_id[i].grant_id].code, by_id[i].code))
    shares = split(plan.amount, [base[i] for i in ids])
    total_base = sum(base.values(), Decimal(0))
    for i, share in zip(ids, shares):
        ln = by_id[i]
        plan.rows.append(DistRow(grants[ln.grant_id], ln, base[i], (base[i] / total_base).quantize(Decimal("0.000001")), share))
    plan.rows = [r for r in plan.rows if r.amount > 0]
    return plan


def distribute(
    db: Session,
    organization_id: uuid.UUID,
    year: int,
    month: int,
    cost_item_id: uuid.UUID,
    method: str,
    user_id,
    amount: Decimal | None = None,
) -> CostDistribution:
    """Înregistrează documentul: Dt 716 pe linia bugetară — Kt 824.2, apoi Dt 537 — Kt 616. Refacerea
    lunii și articolului înlocuiește documentul anterior."""
    old = db.scalar(
        select(CostDistribution).where(
            CostDistribution.organization_id == organization_id,
            CostDistribution.year == year,
            CostDistribution.month == month,
            CostDistribution.cost_item_id == cost_item_id,
        )
    )
    plan = distribution_plan(db, organization_id, year, month, cost_item_id, method, amount, old.document_id if old else None)
    if plan.errors:
        raise PostingError("; ".join(plan.errors))
    _, end = month_bounds(year, month)
    acc = pool_account(db, organization_id, end)
    generated = []
    for row in plan.rows:
        common = dict(amount=row.amount, grant_id=row.grant.id, description=f"Distribuire {row.grant.code} / {row.line.code}")
        generated += build_lines(
            db, organization_id=organization_id, document_type="nko.cost_distribution", doc_date=end,
            operations=[
                OperationInput(operation="distribution", budget_line_id=row.line.id, credit_account_id=acc.id,
                               cost_item_id=cost_item_id, **common),
                OperationInput(operation="income_recognition", attributes={"funding": "special_purpose"}, **common),
            ],
        )  # fmt: skip
    if old is not None:
        doc = db.get(Document, old.document_id)
        if doc.is_posted:
            unpost_document(db, organization_id=organization_id, document_id=doc.id, user_id=user_id)
        db.delete(old)
        db.flush()
    else:
        doc = _new_document(db, organization_id, f"DCP-{year}-{month:02d}-{str(cost_item_id)[:4]}", end, user_id, plan.amount)
    _post(db, organization_id, doc, generated, user_id)
    header = CostDistribution(
        organization_id=organization_id, document_id=doc.id, year=year, month=month, cost_item_id=cost_item_id,
        method=method, amount=plan.amount, created_by=user_id,
    )  # fmt: skip
    db.add(header)
    db.flush()
    for row in plan.rows:
        db.add(
            CostDistributionLine(
                organization_id=organization_id, distribution_id=header.id, grant_id=row.grant.id,
                budget_line_id=row.line.id, base=row.base, coefficient=row.coefficient, amount=row.amount,
            )
        )  # fmt: skip
    db.flush()
    return header


def cancel_distribution(db: Session, organization_id: uuid.UUID, distribution_id: uuid.UUID, user_id) -> None:
    header = db.scalar(
        select(CostDistribution).where(
            CostDistribution.id == distribution_id, CostDistribution.organization_id == organization_id
        )
    )
    if header is None:
        raise PostingError("Documentul nu a fost găsit")
    doc = db.get(Document, header.document_id)
    unpost_document(db, organization_id=organization_id, document_id=doc.id, user_id=user_id)
    db.delete(header)
    db.flush()
    db.delete(doc)
    db.flush()


# ───────────── „Închiderea contului 537” ─────────────


@dataclass
class CloseRow:
    grant: Grant
    line: BudgetLine
    amount: Decimal
    currency: str | None = None
    currency_amount: Decimal | None = None
    rate: Decimal | None = None


@dataclass
class ClosePlan:
    rows: list[CloseRow] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def total(self) -> Decimal:
        return sum((r.amount for r in self.rows), Decimal(0))


def _net(db: Session, organization_id: uuid.UUID, grant_id, end: date, exclude, *, debit=None, credit=None) -> Decimal:
    """Rulajul net (Dt − Kt) al unui cont pe proiect, până la data dată."""
    base = [EntryLine.organization_id == organization_id, EntryLine.grant_id == grant_id, EntryLine.entry_date <= end]
    if exclude is not None:
        base.append(EntryLine.document_id != exclude)
    account = debit or credit
    from app.catalogs.subaccounts import family_of

    ids = family_of(db, account)
    dt = db.scalar(select(func.coalesce(func.sum(EntryLine.amount), 0)).where(*base, EntryLine.debit_account_id.in_(ids)))
    kt = db.scalar(select(func.coalesce(func.sum(EntryLine.amount), 0)).where(*base, EntryLine.credit_account_id.in_(ids)))
    return dt - kt


def closing_plan(db: Session, organization_id: uuid.UUID, year: int, month: int, exclude: uuid.UUID | None = None) -> ClosePlan:
    """Soldul Dt 537 al proiectului (în limita cheltuielilor acumulate pe liniile lui bugetare) se închide pe
    contul proiectului (în limita soldului creditor al acestuia). Proiectul și contul rezultă din linia bugetară;
    valuta se recalculează la cursul liniei."""
    _, end = month_bounds(year, month)
    plan = ClosePlan()
    acc537 = _account_by_code(db, organization_id, "537")
    if acc537 is None:
        raise PostingError("Contul 537 lipsește din planul de conturi")
    codes = _codes(db, organization_id)
    spent = db.execute(  # Dt 716 acumulat pe linii (cheltuiala efectivă a liniei)
        select(EntryLine.grant_id, EntryLine.budget_line_id, func.sum(EntryLine.amount))
        .join(Account, Account.id == EntryLine.debit_account_id)
        .where(
            EntryLine.organization_id == organization_id,
            EntryLine.entry_date <= end,
            EntryLine.budget_line_id.is_not(None),
            Account.code.like("716%"),
            *([EntryLine.document_id != exclude] if exclude else []),
        )
        .group_by(EntryLine.grant_id, EntryLine.budget_line_id)
    ).all()
    closed = dict(
        db.execute(
            select(Closing537Line.budget_line_id, func.sum(Closing537Line.amount))
            .join(Closing537, Closing537.id == Closing537Line.closing_id)
            .where(Closing537.organization_id == organization_id, Closing537.document_id != (exclude or uuid.UUID(int=0)),
                   (Closing537.year * 100 + Closing537.month) <= year * 100 + month)
            .group_by(Closing537Line.budget_line_id)
        ).all()
    )  # fmt: skip
    by_grant: dict[uuid.UUID, list[tuple[BudgetLine, Decimal]]] = {}
    for gid, lid, total in spent:
        line = db.get(BudgetLine, lid)
        pool = total - (closed.get(lid) or Decimal(0))
        if pool > 0:
            by_grant.setdefault(gid, []).append((line, pool))
    for gid, pools in sorted(by_grant.items(), key=lambda kv: str(kv[0])):
        grant = db.get(Grant, gid)
        if grant.account_id is None or codes.get(grant.account_id, "").startswith("537"):
            plan.notes.append(f"{grant.code}: contul proiectului nu e 425.x — nu se închide")
            continue
        remaining537 = _net(db, organization_id, gid, end, exclude, debit=acc537.id)  # Dt 537 − Kt 537
        project_credit = -_net(db, organization_id, gid, end, exclude, debit=grant.account_id)  # Kt − Dt proiect
        cap = min(remaining537, project_credit)
        if cap <= 0:
            plan.notes.append(f"{grant.code}: nu are sold Dt 537 sau sold creditor pe contul proiectului")
            continue
        for line, pool in sorted(pools, key=lambda p: p[0].code):
            take = min(pool, cap)
            if take <= 0:
                break
            cap -= take
            row = CloseRow(grant, line, take)
            if grant.currency != "MDL":
                row.currency = grant.currency
                row.rate = project_rate(db, organization_id, grant, line.id, end)
                row.currency_amount = to_project_currency(take, row.rate)
            plan.rows.append(row)
    return plan


def close_537(db: Session, organization_id: uuid.UUID, year: int, month: int, user_id) -> Closing537:
    old = db.scalar(
        select(Closing537).where(
            Closing537.organization_id == organization_id, Closing537.year == year, Closing537.month == month
        )
    )
    plan = closing_plan(db, organization_id, year, month, old.document_id if old else None)
    if not plan.rows:
        raise PostingError("Nu există sold Dt 537 de închis" + (": " + "; ".join(plan.notes) if plan.notes else ""))
    _, end = month_bounds(year, month)
    generated = build_lines(
        db, organization_id=organization_id, document_type="nko.closing_537", doc_date=end,
        operations=[
            OperationInput(
                operation="close", amount=r.amount, grant_id=r.grant.id, budget_line_id=r.line.id,
                debit_account_id=r.grant.account_id, currency=r.currency, currency_amount=r.currency_amount,
                description=f"Închidere 537 {r.grant.code} / {r.line.code}",
            )
            for r in plan.rows
        ],
    )  # fmt: skip
    if old is not None:
        doc = db.get(Document, old.document_id)
        if doc.is_posted:
            unpost_document(db, organization_id=organization_id, document_id=doc.id, user_id=user_id)
        db.delete(old)
        db.flush()
    else:
        doc = _new_document(db, organization_id, f"I537-{year}-{month:02d}", end, user_id, plan.total)
    _post(db, organization_id, doc, generated, user_id)
    header = Closing537(
        organization_id=organization_id, document_id=doc.id, year=year, month=month, total=plan.total, created_by=user_id
    )
    db.add(header)
    db.flush()
    for r in plan.rows:
        db.add(
            Closing537Line(
                organization_id=organization_id, closing_id=header.id, grant_id=r.grant.id, budget_line_id=r.line.id,
                amount=r.amount, currency=r.currency, currency_amount=r.currency_amount, rate=r.rate,
            )
        )  # fmt: skip
    db.flush()
    return header


def cancel_closing(db: Session, organization_id: uuid.UUID, closing_id: uuid.UUID, user_id) -> None:
    header = db.scalar(select(Closing537).where(Closing537.id == closing_id, Closing537.organization_id == organization_id))
    if header is None:
        raise PostingError("Documentul nu a fost găsit")
    doc = db.get(Document, header.document_id)
    unpost_document(db, organization_id=organization_id, document_id=doc.id, user_id=user_id)
    db.delete(header)
    db.flush()
    db.delete(doc)
    db.flush()


# ───────────── rapoarte: fișa pe proiecte / pe linii bugetare ─────────────

COLUMNS = ("receipts", "expenses", "balance", "currency_receipts", "currency_expenses", "planned", "remaining")


def project_statement(
    db: Session,
    organization_id: uuid.UUID,
    start: date,
    end: date,
    *,
    group_by: str = "project",
    method: str | None = None,
    grant_ids: list[uuid.UUID] | None = None,
    columns: list[str] | None = None,
) -> list[dict]:
    """„Fișa pe proiecte” (încasări și cheltuieli) sau pe linii bugetare (doar cheltuieli)."""
    if group_by not in ("project", "budget_line"):
        raise PostingError("Gruparea poate fi pe proiect sau pe linie de buget")
    columns = [c for c in (columns or COLUMNS) if c in COLUMNS]
    grants = {g.id: g for g in db.scalars(select(Grant).where(Grant.organization_id == organization_id))}
    lines = {
        ln.id: ln
        for ln in db.scalars(select(BudgetLine).where(BudgetLine.grant_id.in_(list(grants) or [uuid.uuid4()])))
    }
    acc: dict[tuple, dict] = {}
    for m in project_movements(db, organization_id, start, end, method):
        if grant_ids and m.grant_id not in grant_ids:
            continue
        if group_by == "budget_line" and (m.kind == "receipt" or m.budget_line_id is None):
            continue
        key = (m.grant_id, m.budget_line_id if group_by == "budget_line" else None)
        row = acc.setdefault(
            key, {"receipts": Decimal(0), "expenses": Decimal(0), "currency_receipts": Decimal(0), "currency_expenses": Decimal(0)}
        )
        name = "receipts" if m.kind == "receipt" else "expenses"
        row[name] += m.amount
        row["currency_" + name] += m.currency_amount or Decimal(0)
    out = []
    for (gid, lid), v in sorted(acc.items(), key=lambda kv: (grants[kv[0][0]].code, lines[kv[0][1]].code if kv[0][1] else "")):
        grant = grants[gid]
        row = {
            "grant_id": str(gid), "grant_code": grant.code, "grant_title": grant.title, "currency": grant.currency,
            "budget_line_id": str(lid) if lid else None, "budget_line": f"{lines[lid].code} {lines[lid].name}" if lid else None,
            **v, "balance": v["receipts"] - v["expenses"],
        }  # fmt: skip
        if lid:
            row["planned"] = lines[lid].planned_amount
            row["remaining"] = lines[lid].planned_amount - v["expenses"]
        out.append(
            {k: val for k, val in row.items() if k not in COLUMNS or k in columns}
        )
    return out
