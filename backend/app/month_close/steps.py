"""Pașii închiderii lunii în afară de amortizare.

- `special_purpose_income`: pe fiecare grant, cheltuielile lunii pe 716 trebuie
  acoperite de venituri pe 616 (docs/11 §2.2: Dt 537 — Kt 616 în aceeași sumă).
  Documentele generează deja venitul; pasul completează doar diferența (ex.
  cheltuieli din operațiuni manuale) și semnalează venitul mai mare decât cheltuiala.
- `account_closing`: conturile de venituri (6) și cheltuieli (7) cu sold de la 1 ianuarie la
  sfârșitul lunii se închid la contul de rezultat 33x (ToR F2b.4): venit Dt 6xx — Kt 331,
  cheltuială Dt 331 — Kt 7xx, pe grant. Contul se alege din politică (`settings.closing_account`),
  altfel 331, altfel primul cont 33x al planului.
- `checks`: totalurile = suma înregistrărilor, documentele neînregistrate ale lunii,
  conturile active cu sold creditor și pasive cu sold debitor. Nu înregistrează nimic.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.catalogs.models import Account
from app.core.enums import AccountKind, DocumentType
from app.documents.models import Document
from app.grants.models import Grant
from app.month_close.depreciation import month_bounds
from app.payroll.models import ContractDocument
from app.posting.engine import PostingError, turnover_differences
from app.posting.models import AccountTurnover, EntryLine
from app.posting.rules import GeneratedLine, OperationInput, build_lines

# conturile mijloacelor cu destinație specială (docs/11 §1)
SPECIAL_EXPENSE, SPECIAL_INCOME = "716", "616"


@dataclass
class StepRow:
    label: str
    amount: Decimal = Decimal(0)
    debit_account: str | None = None
    credit_account: str | None = None
    note: str | None = None


@dataclass
class StepResult:
    rows: list[StepRow] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    lines: list[GeneratedLine] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def total(self) -> Decimal:
        return sum((r.amount for r in self.rows), Decimal(0))


def income_plan(
    db: Session, organization_id: uuid.UUID, year: int, month: int, exclude_document: uuid.UUID | None
) -> StepResult:
    start, end = month_bounds(year, month)
    debit, credit = aliased(Account), aliased(Account)
    # tot grupul contului (716, 716.1 …): salariile pe proiect vin pe 716, venitul lor pe 616.1
    def family(acc, code):
        return (acc.code == code) | acc.code.like(f"{code}.%")

    is_716, back_716 = family(debit, SPECIAL_EXPENSE), family(credit, SPECIAL_EXPENSE)
    is_616, back_616 = family(credit, SPECIAL_INCOME), family(debit, SPECIAL_INCOME)
    # net: mutările / stornările (Kt 716, Dt 616) se scad
    amount_716 = func.sum(case((is_716, EntryLine.amount), else_=0)) - func.sum(case((back_716, EntryLine.amount), else_=0))
    amount_616 = func.sum(case((is_616, EntryLine.amount), else_=0)) - func.sum(case((back_616, EntryLine.amount), else_=0))
    query = (
        select(Grant, amount_716, amount_616)
        .join(EntryLine, EntryLine.grant_id == Grant.id)
        .join(debit, debit.id == EntryLine.debit_account_id)
        .join(credit, credit.id == EntryLine.credit_account_id)
        .where(
            EntryLine.organization_id == organization_id,
            EntryLine.entry_date.between(start, end),
            is_716 | is_616 | back_716 | back_616,
            # închiderea conturilor de venituri/cheltuieli (pe 33x) nu e cheltuială sau venit al lunii
            ~debit.code.like("33%"),
            ~credit.code.like("33%"),
        )
        .group_by(Grant.id)
        .order_by(Grant.code)
    )
    if exclude_document is not None:
        query = query.where(EntryLine.document_id != exclude_document)
    result = StepResult()
    for grant, expense, income in db.execute(query).all():
        gap = (expense or Decimal(0)) - (income or Decimal(0))
        label = f"{grant.code} {grant.title}: cheltuieli 716 {expense}, venituri 616 {income}"
        if gap < 0:
            result.rows.append(StepRow(label=label, note=f"venitul depășește cheltuiala cu {-gap} — de verificat"))
            continue
        if gap == 0:
            continue
        try:
            generated = build_lines(
                db,
                organization_id=organization_id,
                document_type="month_close.income",
                doc_date=end,
                operations=[
                    OperationInput(
                        operation="income_recognition",
                        amount=gap,
                        grant_id=grant.id,
                        description=f"Venituri din mijloace cu destinație specială {grant.code}",
                    )
                ],
            )[0]
        except PostingError as exc:
            result.errors.append(f"{grant.code}: {exc}")
            continue
        result.lines.append(generated)
        result.rows.append(
            StepRow(label=label, amount=gap, debit_account="537", credit_account="616", note=generated.rule.source_ref)
        )
    return result


def closing_account(db: Session, organization_id: uuid.UUID, on_date) -> Account:
    from app.features.service import is_commercial
    from app.posting.rules import policy_in_force

    policy = policy_in_force(db, organization_id, on_date)
    default = "351" if is_commercial(db, organization_id) else "336"  # SRL / ÎI / GȚ: rezultatul financiar total
    wanted = ((policy.settings or {}).get("closing_account") if policy else None) or default
    base = select(Account).where(Account.organization_id == organization_id, Account.is_group.is_not(True))
    account = db.scalar(base.where(Account.code == wanted))
    if account is None and wanted == "336":  # planurile create înainte de fixd_0003 folosesc 331
        account = db.scalar(base.where(Account.code == "331"))
    if account is None:
        account = db.scalar(base.where(Account.code.like("33%")).order_by(Account.code).limit(1))
    if account is None:
        raise PostingError(f"Contul de rezultat {wanted} (336 / 331 / 33x) lipsește din planul de conturi")
    return account


def _cost_accounts(db: Session, organization_id: uuid.UUID, end, raw, result: "StepResult") -> list:
    """Conturile de gestiune (clasa 8) nu se închid în rezultat (Planul general de conturi): costurile indirecte
    821–824 se repartizează în 811 (Dt 811 — Kt 82x), activitățile auxiliare 812 în 811, iar 811 se decontează în
    costul vânzărilor (Dt 711 — Kt 811; contul se alege în politica contabilă, `cost_811_account`). Producția
    fabricată (Dt 215/216 — Kt 811) se înregistrează cu documentul ei înainte de închidere. ONG: 824.2 se distribuie
    la pasul „distribuirea costurilor din 824.2”. Întoarce rândurile 6/7 cu decontarea adăugată."""
    from app.features.service import is_commercial
    from app.posting.rules import policy_in_force

    commercial = is_commercial(db, organization_id)
    policy = policy_in_force(db, organization_id, end)
    wanted = ((policy.settings or {}).get("cost_811_account") if policy else None) or ("711" if commercial else "718")
    base = select(Account).where(Account.organization_id == organization_id, Account.is_group.is_not(True))

    def find(code):
        return db.scalar(base.where(Account.code == code)) or db.scalar(base.where(Account.code.like(f"{code}.%")).order_by(Account.code).limit(1))

    net: dict = {}
    accounts: dict = {}
    for account, grant_id, amount in raw:
        accounts[account.id] = account
        net[(account.id, grant_id)] = net.get((account.id, grant_id), Decimal(0)) + Decimal(amount or 0)
    eight = {k: v for k, v in net.items() if accounts[k[0]].code.startswith("8") and v}
    if not eight:
        return [(accounts[a], g, v) for (a, g), v in net.items()]
    basic = find("811")

    def move(debit: Account, credit: Account, grant_id, amount: Decimal, label: str) -> bool:
        if amount < 0:
            debit, credit, amount = credit, debit, -amount
        try:
            generated = build_lines(db, organization_id=organization_id, document_type="month_close.account_closing",
                                    doc_date=end, operations=[OperationInput(
                                        operation="close_expense", amount=amount, grant_id=grant_id,
                                        debit_account_id=debit.id, credit_account_id=credit.id, description=label)])[0]  # fmt: skip
        except PostingError as exc:
            result.errors.append(f"{credit.code}: {exc}")
            return False
        result.lines.append(generated)
        result.rows.append(StepRow(label=label, amount=amount, debit_account=debit.code, credit_account=credit.code,
                                   note="Planul general de conturi: clasa 8 se decontează, nu se închide în 351"))  # fmt: skip
        for acc, sign in ((debit, 1), (credit, -1)):
            accounts[acc.id] = acc
            net[(acc.id, grant_id)] = net.get((acc.id, grant_id), Decimal(0)) + sign * amount
        return True

    for (acc_id, grant_id), amount in sorted(eight.items(), key=lambda kv: accounts[kv[0][0]].code):
        code = accounts[acc_id].code
        if code.startswith("811") or code.startswith("83"):
            continue
        if code.startswith("824") and not commercial:
            result.errors.append(f"Contul {code} are sold {amount}: distribuiți-l pe proiecte (pasul 824.2) înainte de închidere")
            continue
        if basic is None:
            result.errors.append(f"Contul {code} are sold {amount}, dar contul 811 lipsește din plan: nu se poate repartiza")
            continue
        move(basic, accounts[acc_id], grant_id, amount, f"Repartizarea costurilor {code} în 811")
    target = find(wanted)
    for (acc_id, grant_id), amount in list(net.items()):
        code = accounts[acc_id].code
        if not code.startswith("811") or not amount:
            continue
        if target is None:
            result.errors.append(f"Contul {code} are sold {amount}: contul {wanted} pentru decontare lipsește din plan")
            continue
        move(target, accounts[acc_id], grant_id, amount, f"Decontarea costurilor {code} în {target.code}")
    leftover = [(accounts[a].code, v) for (a, g), v in net.items() if accounts[a].code.startswith("83") and v]
    for code, amount in leftover:
        result.errors.append(f"Contul {code} are sold {amount}: se decontează cu documentul lui, nu la închidere")
    return [(accounts[a], g, v) for (a, g), v in net.items() if accounts[a].code[0] in "67"]


def closing_plan(
    db: Session, organization_id: uuid.UUID, year: int, month: int, exclude_document: uuid.UUID | None
) -> StepResult:
    """Închiderea conturilor 6/7 (docs/11, ToR F2b.4): soldul anului până la sfârșitul lunii → 33x."""
    _, end = month_bounds(year, month)
    year_start = date(year, 1, 1)
    result = StepResult()
    try:
        target = closing_account(db, organization_id, end)
    except PostingError as exc:
        result.errors.append(str(exc))
        return result

    def side(account_column, sign):
        query = (
            select(account_column.label("account_id"), EntryLine.grant_id, (sign * EntryLine.amount).label("amount"))
            .where(
                EntryLine.organization_id == organization_id,
                EntryLine.entry_date.between(year_start, end),
            )
        )
        return query.where(EntryLine.document_id != exclude_document) if exclude_document else query

    union = side(EntryLine.debit_account_id, 1).union_all(side(EntryLine.credit_account_id, -1)).subquery()
    raw = db.execute(
        select(Account, union.c.grant_id, func.sum(union.c.amount))
        .join(Account, Account.id == union.c.account_id)
        .where(Account.organization_id == organization_id, Account.code.like("6%") | Account.code.like("7%") | Account.code.like("81%") | Account.code.like("82%"))
        .group_by(Account.id, union.c.grant_id)
        .order_by(Account.code)
    ).all()
    grants = {g.id: g for g in db.scalars(select(Grant).where(Grant.organization_id == organization_id))}
    rows = _cost_accounts(db, organization_id, end, raw, result)  # clasa 8 nu se închide în 33x: se decontează
    for account, grant_id, net in rows:
        if not net:
            continue
        # sold creditor (venit) → Dt cont — Kt 33x; sold debitor (cheltuială) → Dt 33x — Kt cont
        income = net < 0
        amount = abs(net)
        operation = "close_income" if income else "close_expense"
        grant = grants.get(grant_id)
        try:
            generated = build_lines(
                db,
                organization_id=organization_id,
                document_type="month_close.account_closing",
                doc_date=end,
                operations=[
                    OperationInput(
                        operation=operation,
                        amount=amount,
                        grant_id=grant_id,
                        debit_account_id=account.id if income else target.id,
                        credit_account_id=target.id if income else account.id,
                        description=f"Închiderea contului {account.code}",
                    )
                ],
            )[0]
        except PostingError as exc:
            result.errors.append(f"{account.code}: {exc}")
            continue
        result.lines.append(generated)
        result.rows.append(
            StepRow(
                label=f"{account.code} {account.name}" + (f" — {grant.code}" if grant else ""),
                amount=amount,
                debit_account=account.code if income else target.code,
                credit_account=target.code if income else account.code,
                note=generated.rule.source_ref,
            )
        )
    return result


def checks(
    db: Session, organization_id: uuid.UUID, year: int, month: int, own_documents: set[uuid.UUID] | None = None
) -> StepResult:
    """`own_documents` = documentele închiderii înseși (nu sunt „documente uitate”)."""
    start, end = month_bounds(year, month)
    result = StepResult()
    for diff in turnover_differences(db, organization_id):
        result.errors.append(f"Totalurile nu corespund înregistrărilor: cont {diff[0]}, luna {diff[1]:%m.%Y}")
    query = select(Document.doc_number, Document.doc_date).where(
        Document.organization_id == organization_id,
        Document.doc_date.between(start, end),
        Document.is_posted.is_not(True),
        Document.deletion_mark.is_not(True),
        # contractele semnate (și actele lor de recepție, doar originalul, fără înregistrări) nu sunt „documente uitate”
        or_(Document.type.is_(None), Document.type != DocumentType.contract),
        Document.id.not_in(select(ContractDocument.document_id)),
    )
    if own_documents:
        query = query.where(Document.id.not_in(own_documents))
    unposted = db.execute(query).all()
    for number, doc_date in unposted:
        result.errors.append(f"Document neînregistrat: nr. {number or '—'} din {doc_date:%d.%m.%Y}")
    balance = func.sum(AccountTurnover.debit - AccountTurnover.credit)
    for code, name, kind, value in db.execute(
        select(Account.code, Account.name, Account.account_kind, balance)
        .join(AccountTurnover, AccountTurnover.account_id == Account.id)
        .where(Account.organization_id == organization_id, AccountTurnover.period <= start)
        .group_by(Account.id)
        .order_by(Account.code)
    ).all():
        if (kind == AccountKind.active and value < 0) or (kind == AccountKind.passive and value > 0):
            side = "creditor" if value < 0 else "debitor"
            result.errors.append(f"Contul {code} {name} ({kind.value}) are sold {side} {abs(value)} la {end:%d.%m.%Y}")
    if not result.errors:
        result.rows.append(StepRow(label="Toate verificările au trecut"))
    return result


def long_term_current_plan(
    db: Session, organization_id: uuid.UUID, year: int, month: int, exclude_document: uuid.UUID | None = None
) -> StepResult:
    """Decembrie: soldul creditor al lui 425 pe proiect care se va recunoaște în următoarele 12 luni trece în 537
    (datorie curentă). Proiectul care se termină în 12 luni — tot soldul; cel mai lung — partea lunilor următoare
    (12 din lunile rămase, liniar; dacă bugetul are alt ritm, corectați documentul)."""
    result = StepResult()
    if month != 12:
        result.rows.append(StepRow(label="Pasul se face la închiderea lui decembrie"))
        return result
    from app.catalogs.subaccounts import family_ids

    _, end = month_bounds(year, month)
    ids = family_ids(db, organization_id, "425")
    if not ids:
        return result
    query = (
        select(Grant, func.sum(case((EntryLine.credit_account_id.in_(ids), EntryLine.amount), else_=0))
               - func.sum(case((EntryLine.debit_account_id.in_(ids), EntryLine.amount), else_=0)))
        .join(EntryLine, EntryLine.grant_id == Grant.id)
        .where(EntryLine.organization_id == organization_id, EntryLine.entry_date <= end,
               (EntryLine.debit_account_id.in_(ids)) | (EntryLine.credit_account_id.in_(ids)))
        .group_by(Grant.id).order_by(Grant.code)
    )  # fmt: skip
    if exclude_document is not None:
        query = query.where(EntryLine.document_id != exclude_document)
    for grant, balance in db.execute(query).all():
        if not balance or balance <= 0:
            continue
        months = None
        if grant.end_date is not None and grant.end_date > end:
            months = (grant.end_date.year - end.year) * 12 + grant.end_date.month - end.month
        amount = balance if months is None or months <= 12 else (balance * 12 / months).quantize(Decimal("0.01"))
        note = "se termină în 12 luni: tot soldul" if months is None or months <= 12 else f"12 din {months} luni rămase"
        try:
            generated = build_lines(db, organization_id=organization_id, document_type="month_close.year_end", doc_date=end,
                                    operations=[OperationInput(operation="long_term_current", amount=amount, grant_id=grant.id,
                                                               description=f"Partea curentă a finanțării {grant.code}")])  # fmt: skip
        except PostingError as exc:
            result.errors.append(f"{grant.code}: {exc}")
            continue
        result.lines += generated
        result.rows.append(StepRow(label=f"{grant.code}: sold 425 {balance}", amount=amount, debit_account="425",
                                   credit_account="537", note=note))  # fmt: skip
    if not result.rows:
        result.rows.append(StepRow(label="Nu există sold pe 425"))
    return result
