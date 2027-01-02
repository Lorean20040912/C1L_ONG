"""Surse finanțate, valută și fonduri fixe cu fond de imobilizări (regulile contabilului-șef).

Formulele sunt reguli `ffx.*` (migrarea ffx_0001); conturile se aleg în Setări (politica contabilă,
`settings.acc_*`, vezi `SETTING_ACCOUNTS`). Funcțiile nu fac commit.

1. Surse finanțate: analitica 537 (425) și a contului valutar 243 se ține pe finanțator
   (`financing_source` → `funders`). Intrare în valută: Dt 243 — Kt 537 (suma în valută × cursul BNM);
   în lei: Dt 242 — Kt 537. Trecerea / vânzarea valutei: Dt 242 — Kt 243; diferența de curs
   rămâne pe finanțator: pierdere Dt 537 — Kt 243, câștig Dt 242 — Kt 537. Reevaluarea lunară
   a soldurilor valutare pe finanțator are aceeași logică.
2. Fonduri fixe: intrarea în 121.3; actul de dare în exploatare Dt 123.5 — Kt 121.3 și, concomitent,
   formarea fondului de imobilizări Dt 537 (finanțator) — Kt 341; amortizarea lunară Dt 341 — Kt 124.
   Cifra de control: sold(123 Dt) − sold(124 Kt) = sold Kt 341.
3. Pragul mijlocului fix (Codul fiscal art. 261 alin. 2): bunurile din 213 au valoarea ≤ pragul din Setări.
"""

import uuid
from app.catalogs.subaccounts import family_ids
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import and_, func, literal_column, or_, select
from sqlalchemy.orm import Session

from app.bank.models import BankAccount
from app.bank.rates import RateError, fresh_rate
from app.catalogs.models import Account
from app.core.enums import AccountKind, DocumentType, SubcontoType
from app.documents.models import Document
from app.ffx.models import FfxDocument, FfxDocumentLine, Funder
from app.fix6.models import FixedAssetEvent
from app.fixed_assets.models import FixedAsset
from app.grants.models import Grant
from app.month_close.depreciation import month_bounds
from app.posting.engine import (
    BASE_CURRENCY,
    AnalyticsInput,
    PostingError,
    post_document,
    unpost_document,
)
from app.posting.models import EntryLine, EntryLineAnalytics
from app.posting.rules import SETTING_ACCOUNTS, GeneratedLine, OperationInput, build_lines, policy_in_force

CENT = Decimal("0.01")
DEFAULT_THRESHOLD = Decimal("12000")  # Codul fiscal art. 261 alin. 2
OMVSD_ACCOUNT = "213"

# cheile din politica contabilă (`settings`) pe care le citește lotul
SETTING_KEYS = {key: default for key, default in SETTING_ACCOUNTS.values()} | {"acc_omvsd": OMVSD_ACCOUNT}
ACCOUNT_NAMES = {
    "121.3": "Investiții în mijloace fixe (neintrate în exploatare)",
    "123.5": "Mijloace fixe în exploatare",
}
PREFIX = {
    "funding_receipt": "IF",
    "currency_sale": "VV",
    "revaluation": "RV",
    "commissioning_act": "AE",
    "fund_formation": "FF",
    "amortization": "AM",
}
KINDS = {
    "funding_receipt": "Intrare de finanțare",
    "currency_sale": "Trecere / vânzare valută",
    "revaluation": "Reevaluare lunară a valutei",
    "commissioning_act": "Act de dare în exploatare",
    "fund_formation": "Formare fond de imobilizări",
    "amortization": "Amortizare lunară",
}


class DuplicateDocument(PostingError):
    """Documentul lunar există deja (se anulează întâi cel vechi)."""


# ───────────────────────── setări ─────────────────────────


def settings_in_force(db: Session, organization_id: uuid.UUID, on_date: date) -> dict:
    """Setările lotului la o dată: valorile din politica contabilă peste cele implicite."""
    policy = policy_in_force(db, organization_id, on_date)
    stored = (policy.settings or {}) if policy else {}
    result: dict = {key: stored.get(key) or default for key, default in SETTING_KEYS.items()}
    threshold = stored.get("fa_threshold")
    try:
        result["fa_threshold"] = Decimal(str(threshold)) if threshold is not None else DEFAULT_THRESHOLD
    except ArithmeticError:
        result["fa_threshold"] = DEFAULT_THRESHOLD
    return result


def threshold_in_force(db: Session, organization_id: uuid.UUID, on_date: date) -> Decimal:
    return settings_in_force(db, organization_id, on_date)["fa_threshold"]


def ensure_account(db: Session, organization_id: uuid.UUID, code: str) -> Account:
    """Contul după cod; un subcont lipsă (121.3, 123.5) se creează sub contul sintetic, dacă acesta există."""
    account = db.scalar(select(Account).where(Account.organization_id == organization_id, Account.code == code))
    if account is not None:
        return account
    if "." not in code:
        raise PostingError(f"Contul {code} lipsește din planul de conturi")
    parent = db.scalar(
        select(Account).where(Account.organization_id == organization_id, Account.code == code.split(".")[0])
    )
    account = Account(
        organization_id=organization_id,
        code=code,
        name=ACCOUNT_NAMES.get(code, f"Contul {code}"),
        parent_id=parent.id if parent else None,
        account_kind=parent.account_kind if parent else AccountKind.active_passive,
    )
    db.add(account)
    db.flush()
    return account


def configured_account(db: Session, organization_id: uuid.UUID, on_date: date, name: str) -> Account:
    """Contul din Setări pentru numele din formulă (ffx_fund, ffx_depr...); subcontul lipsă se creează."""
    key, _ = SETTING_ACCOUNTS[name]
    return ensure_account(db, organization_id, settings_in_force(db, organization_id, on_date)[key])


def _ensure_configured(db: Session, organization_id: uuid.UUID, on_date: date, *names: str) -> None:
    for name in names:
        configured_account(db, organization_id, on_date, name)


# ───────────────────────── nomenclator ─────────────────────────


def get_funder(db: Session, organization_id: uuid.UUID, funder_id: uuid.UUID | None, required: bool = True) -> Funder | None:
    if funder_id is None:
        if required:
            raise PostingError("Alegeți finanțatorul")
        return None
    funder = db.scalar(select(Funder).where(Funder.id == funder_id, Funder.organization_id == organization_id))
    if funder is None:
        raise PostingError("Finanțatorul nu aparține organizației")
    if not funder.is_active:
        raise PostingError(f"Finanțatorul {funder.code} este dezactivat")
    return funder


def _asset(db: Session, organization_id: uuid.UUID, asset_id: uuid.UUID) -> FixedAsset:
    asset = db.scalar(
        select(FixedAsset)
        .where(FixedAsset.id == asset_id, FixedAsset.organization_id == organization_id)
        .with_for_update()
    )
    if asset is None:
        raise PostingError("Fișa mijlocului fix nu a fost găsită")
    return asset


# ───────────────────────── solduri analitice ─────────────────────────


def analytic_balance(
    db: Session,
    organization_id: uuid.UUID,
    account_ids: list[uuid.UUID],
    subconto: SubcontoType,
    ref_ids: list[uuid.UUID] | None = None,
    upto: date | None = None,
    exclude_document: uuid.UUID | None = None,
) -> dict[tuple[uuid.UUID, str], list[Decimal]]:
    """(ref_id, valută) → [debit MDL, credit MDL, debit valută, credit valută] pe conturile date,
    după analitica `subconto` de pe partea corespunzătoare a rândului."""
    result: dict[tuple[uuid.UUID, str], list[Decimal]] = defaultdict(lambda: [Decimal(0)] * 4)
    currency_col = func.coalesce(EntryLine.currency, literal_column(f"'{BASE_CURRENCY}'"))
    for side, column, offset in (("D", EntryLine.debit_account_id, 0), ("K", EntryLine.credit_account_id, 1)):
        query = (
            select(
                EntryLineAnalytics.ref_id,
                currency_col,
                func.sum(EntryLine.amount),
                func.sum(func.coalesce(EntryLine.currency_amount, 0)),
            )
            .join(
                EntryLine,
                and_(
                    EntryLine.id == EntryLineAnalytics.entry_line_id,
                    EntryLine.entry_date == EntryLineAnalytics.entry_date,
                ),
            )
            .where(
                EntryLine.organization_id == organization_id,
                EntryLineAnalytics.subconto_type == subconto,
                EntryLineAnalytics.side == side,
                column.in_(account_ids),
            )
            .group_by(EntryLineAnalytics.ref_id, currency_col)
        )
        if ref_ids is not None:
            query = query.where(EntryLineAnalytics.ref_id.in_(ref_ids))
        if upto is not None:
            query = query.where(EntryLine.entry_date <= upto)
        if exclude_document is not None:
            query = query.where(EntryLine.document_id != exclude_document)
        for ref_id, currency, amount, cur_amount in db.execute(query).all():
            row = result[(ref_id, str(currency).strip())]
            row[offset] += amount
            row[2 + offset] += cur_amount
    return result


def ledger_balance(
    db: Session, organization_id: uuid.UUID, code: str, upto: date | None = None
) -> tuple[Decimal, Decimal]:
    """(total debit, total credit) pe contul `code` și subconturile lui (123 → 123, 123.5...)."""
    ids = list(
        db.scalars(
            select(Account.id).where(
                Account.organization_id == organization_id, or_(Account.code == code, Account.code.like(f"{code}.%"))
            )
        )
    )
    if not ids:
        return Decimal(0), Decimal(0)
    totals = []
    for column in (EntryLine.debit_account_id, EntryLine.credit_account_id):
        query = select(func.coalesce(func.sum(EntryLine.amount), 0)).where(
            EntryLine.organization_id == organization_id, column.in_(ids)
        )
        if upto is not None:
            query = query.where(EntryLine.entry_date <= upto)
        totals.append(Decimal(db.scalar(query)))
    return totals[0], totals[1]


def fund_balances(db: Session, organization_id: uuid.UUID, asset_ids: list[uuid.UUID], on_date: date) -> dict:
    """Soldul fondului de imobilizări (Kt 341 − Dt 341) pe fiecare mijloc fix, din analitica `fixed_asset`."""
    if not asset_ids:
        return {}
    fund = configured_account(db, organization_id, on_date, "ffx_fund")
    rows = analytic_balance(db, organization_id, [fund.id], SubcontoType.fixed_asset, asset_ids)
    balances: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
    for (ref_id, _), (debit, credit, _, _) in rows.items():
        balances[ref_id] += credit - debit
    return dict(balances)


def accumulated_depreciation(db: Session, organization_id: uuid.UUID, asset_ids: list[uuid.UUID], exclude_document=None):
    from app.month_close.depreciation import accumulated

    return accumulated(db, organization_id, asset_ids, exclude_document)


# ───────────────────────── documente ─────────────────────────


def _next_number(db: Session, organization_id: uuid.UUID, kind: str, suffix: str | None = None) -> str:
    count = db.scalar(
        select(func.count()).select_from(FfxDocument).where(
            FfxDocument.organization_id == organization_id, FfxDocument.kind == kind
        )
    )
    number = f"{PREFIX[kind]}-{(count or 0) + 1:05d}"
    return f"{number}/{suffix}" if suffix else number


def _new_document(
    db: Session, organization_id: uuid.UUID, user_id, kind: str, doc_date: date, amount: Decimal, number_suffix=None
) -> Document:
    doc = Document(
        organization_id=organization_id,
        type=DocumentType.act if kind in ("commissioning_act", "fund_formation") else DocumentType.other,
        doc_number=_next_number(db, organization_id, kind, number_suffix),
        doc_date=doc_date,
        total_amount=amount,
        uploaded_by=user_id,
    )
    db.add(doc)
    db.flush()
    return doc


def _post(db: Session, organization_id: uuid.UUID, doc: Document, generated: list[GeneratedLine], user_id) -> None:
    post_document(
        db,
        organization_id=organization_id,
        document_id=doc.id,
        lines=[g.line for g in generated],
        user_id=user_id,
        rule_refs=[f"{g.rule.id} ({g.rule.source_ref})" for g in generated],
    )


def _rate_for(db: Session, organization_id: uuid.UUID, currency: str, on_date: date, rate: Decimal | None) -> Decimal:
    if rate is not None:
        return rate
    try:
        return fresh_rate(db, organization_id, currency, on_date).rate
    except RateError as exc:
        raise PostingError(f"{exc}. Introduceți cursul BNM în document sau în ecranul Curs valutar") from None


def _bank_account(db: Session, organization_id: uuid.UUID, bank_account_id, currency: str) -> BankAccount | None:
    if bank_account_id is None:
        return None
    bank = db.scalar(
        select(BankAccount).where(BankAccount.id == bank_account_id, BankAccount.organization_id == organization_id)
    )
    if bank is None:
        raise PostingError("Contul bancar nu aparține organizației")
    if bank.account_id is None:
        raise PostingError("Contul bancar nu are contul contabil (242 / 243) stabilit")
    if bank.currency.strip() != currency:
        raise PostingError(f"Contul bancar este în {bank.currency.strip()}, documentul în {currency}")
    return bank


def _header(
    db: Session, organization_id: uuid.UUID, user_id, doc: Document, kind: str, amount: Decimal, **fields
) -> FfxDocument:
    header = FfxDocument(
        organization_id=organization_id, document_id=doc.id, kind=kind, doc_date=doc.doc_date, amount=amount,
        created_by=user_id, **fields,
    )  # fmt: skip
    db.add(header)
    db.flush()
    return header


def _source_override(db: Session, organization_id: uuid.UUID, on_date: date, source_account: str | None):
    """Contul sursei (537 sau 425) ales în document, dacă diferă de cel din Setări."""
    if not source_account:
        return None
    if source_account not in ("537", "425"):
        raise PostingError("Sursa poate fi 537 (curentă) sau 425 (pe termen lung)")
    configured = configured_account(db, organization_id, on_date, "ffx_source")
    return None if configured.code == source_account else ensure_account(db, organization_id, source_account).id


def _funder_side(side: str, funder: Funder) -> AnalyticsInput:
    return AnalyticsInput(side=side, subconto_type=SubcontoType.financing_source, ref_id=funder.id)


# ───────────────────────── 1. intrarea finanțării ─────────────────────────


def _guard_double_receipt(db: Session, organization_id: uuid.UUID, doc_date: date, mdl: Decimal, bank_account_id,
                          funder_id: uuid.UUID, currency: str, amount: Decimal, grant_id: uuid.UUID | None) -> None:  # fmt: skip
    """Aceeași încasare de la finanțator înregistrată deja — din extrasul bancar, din altă intrare de finanțare sau
    prin tranșa recunoscută (Dt 234.4 — Kt 537): a doua înregistrare ar credita fondul (537 / 425) de două ori."""
    from app.grants.models import GrantTranche

    if grant_id is not None:
        tr = db.scalar(select(GrantTranche).where(GrantTranche.grant_id == grant_id, GrantTranche.status.in_(("recognized", "received")),
                                                  GrantTranche.currency == currency, GrantTranche.amount == amount).limit(1))  # fmt: skip
        if tr is not None:
            how = ("e recunoscută (Dt 234.4 — Kt 537): încasarea ei stinge creanța 234.4 — înregistrați extrasul și legați-l "
                   "de tranșă în „Finanțare primită”" if tr.status == "recognized" else "e deja încasată (legată de extras)")  # fmt: skip
            raise PostingError(f"Tranșa nr. {tr.number} de {amount} {currency} a acestui proiect {how}. "
                               "Dacă e o încasare diferită, confirmați „Înregistrează oricum”.")  # fmt: skip
    src = select(Account.id).where(Account.organization_id == organization_id,
                                   or_(Account.code.like("537%"), Account.code.like("425%")))  # fmt: skip
    same = (and_(EntryLine.currency == currency, EntryLine.currency_amount == amount) if currency != BASE_CURRENCY
            else EntryLine.amount == mdl)  # în valută se compară suma în valută (cursul altei zile schimbă suma în lei)
    q = (select(Document.doc_number, Document.doc_date).join(EntryLine, EntryLine.document_id == Document.id)
         .outerjoin(FfxDocument, FfxDocument.document_id == Document.id)
         .where(or_(FfxDocument.id.is_(None), FfxDocument.funder_id == funder_id), Document.organization_id == organization_id,
                Document.is_posted.is_(True), same, EntryLine.credit_account_id.in_(src),
                Document.doc_date.between(doc_date - timedelta(days=3), doc_date + timedelta(days=3))))  # fmt: skip
    if bank_account_id is not None:
        q = q.where(EntryLine.debit_account_id == bank_account_id)
    hit = db.execute(q.limit(1)).first()
    if hit:
        raise PostingError(f"Încasarea de {amount} {currency} pare deja înregistrată (documentul {hit[0] or ''} din "
                           f"{hit[1]:%d.%m.%Y}, Kt 537/425). Dacă e o încasare diferită, confirmați „Înregistrează oricum”.")  # fmt: skip


def create_funding_receipt(
    db: Session,
    organization_id: uuid.UUID,
    user_id,
    *,
    funder_id: uuid.UUID,
    doc_date: date,
    currency: str,
    amount: Decimal,
    rate: Decimal | None = None,
    bank_account_id: uuid.UUID | None = None,
    grant_id: uuid.UUID | None = None,
    source_account: str | None = None,
    note: str | None = None,
    force: bool = False,
) -> FfxDocument:
    """Intrare în cont valutar: Dt 243 — Kt 537 (valuta × cursul BNM); în cont curent (MDL): Dt 242 — Kt 537."""
    funder = get_funder(db, organization_id, funder_id)
    currency = currency.upper()
    if amount <= 0:
        raise PostingError("Suma trebuie să fie pozitivă")
    if grant_id is not None and db.scalar(
        select(Grant.id).where(Grant.id == grant_id, Grant.organization_id == organization_id)
    ) is None:
        raise PostingError("Proiectul (grantul) nu aparține organizației")
    bank = _bank_account(db, organization_id, bank_account_id, currency)
    _ensure_configured(db, organization_id, doc_date, "ffx_source", "ffx_bank_mdl", "ffx_bank_fx")
    foreign = currency != BASE_CURRENCY
    used_rate = _rate_for(db, organization_id, currency, doc_date, rate) if foreign else None
    mdl = (amount * used_rate).quantize(CENT, rounding=ROUND_HALF_UP) if foreign else amount
    if mdl <= 0:
        raise PostingError("Suma în lei rezultă zero")
    if not force:
        _guard_double_receipt(db, organization_id, doc_date, mdl, bank.account_id if bank else None, funder.id,
                              currency, amount, grant_id)  # fmt: skip

    analytics = [_funder_side("K", funder)] + ([_funder_side("D", funder)] if foreign else [])
    label = f"Intrare finanțare {funder.code}" + (f" {amount} {currency} × {used_rate}" if foreign else "")
    generated = build_lines(
        db,
        organization_id=organization_id,
        document_type="ffx.funding",
        doc_date=doc_date,
        operations=[
            OperationInput(
                operation="receipt_fx" if foreign else "receipt_mdl",
                amount=mdl,
                grant_id=grant_id,
                currency=currency if foreign else None,
                currency_amount=amount if foreign else None,
                description=label,
                analytics=analytics,
                debit_account_id=bank.account_id if bank else None,
                credit_account_id=_source_override(db, organization_id, doc_date, source_account),
            )
        ],
    )
    doc = _new_document(db, organization_id, user_id, "funding_receipt", doc_date, mdl)
    _post(db, organization_id, doc, generated, user_id)
    return _header(
        db, organization_id, user_id, doc, "funding_receipt", mdl, funder_id=funder.id, bank_account_id=bank_account_id,
        grant_id=grant_id, currency=currency, currency_amount=amount, rate=used_rate,
        source_account=source_account, note=note,
    )  # fmt: skip


# ───────────────────────── trecerea / vânzarea valutei ─────────────────────────


def funder_currency_balance(
    db: Session, organization_id: uuid.UUID, funder_id: uuid.UUID, currency: str, on_date: date, exclude_document=None
) -> tuple[Decimal, Decimal]:
    """(sold MDL, sold în valută) al finanțatorului pe contul valutar."""
    fx = configured_account(db, organization_id, on_date, "ffx_bank_fx")
    row = analytic_balance(
        db, organization_id, family_ids(db, organization_id, fx.code), SubcontoType.financing_source, [funder_id], upto=on_date,
        exclude_document=exclude_document,
    ).get((funder_id, currency), [Decimal(0)] * 4)  # fmt: skip
    return row[0] - row[1], row[2] - row[3]


def create_currency_sale(
    db: Session,
    organization_id: uuid.UUID,
    user_id,
    *,
    funder_id: uuid.UUID,
    doc_date: date,
    currency: str,
    currency_amount: Decimal,
    received_amount: Decimal,
    bank_account_id: uuid.UUID | None = None,
    book_amount: Decimal | None = None,
    note: str | None = None,
) -> FfxDocument:
    """Trecere din cont valutar în cont lei: Dt 242 — Kt 243. Diferența dintre lei încasați și valoarea
    contabilă a valutei se așază pe finanțator în 537: pierdere Dt 537 — Kt 243, câștig Dt 242 — Kt 537."""
    funder = get_funder(db, organization_id, funder_id)
    currency = currency.upper()
    if currency == BASE_CURRENCY:
        raise PostingError("Alegeți o valută străină")
    if currency_amount <= 0 or received_amount <= 0:
        raise PostingError("Valuta vândută și suma în lei încasată trebuie să fie pozitive")
    _ensure_configured(db, organization_id, doc_date, "ffx_source", "ffx_bank_mdl", "ffx_bank_fx")
    mdl_balance, cur_balance = funder_currency_balance(db, organization_id, funder.id, currency, doc_date)
    if cur_balance < currency_amount:
        raise PostingError(
            f"Sold insuficient în {currency} pentru {funder.code}: {cur_balance} disponibil, {currency_amount} cerut"
        )
    book = book_amount
    if book is None:
        book = mdl_balance if currency_amount == cur_balance else (currency_amount * mdl_balance / cur_balance).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
    bank = _bank_account(db, organization_id, bank_account_id, BASE_CURRENCY)
    debit_override = bank.account_id if bank else None
    base = dict(currency=currency, description=f"Vânzare valută {funder.code} {currency_amount} {currency}")
    ops: list[OperationInput] = []
    if received_amount <= book:
        ops.append(
            OperationInput(
                operation="sale_main", amount=received_amount, currency_amount=currency_amount,
                analytics=[_funder_side("K", funder)], debit_account_id=debit_override, **base,
            )
        )  # fmt: skip
        if book > received_amount:
            ops.append(
                OperationInput(
                    operation="sale_loss", amount=book - received_amount, currency_amount=Decimal(0),
                    analytics=[_funder_side("D", funder), _funder_side("K", funder)], **base,
                )
            )  # fmt: skip
    else:
        ops.append(
            OperationInput(
                operation="sale_main", amount=book, currency_amount=currency_amount,
                analytics=[_funder_side("K", funder)], debit_account_id=debit_override, **base,
            )
        )  # fmt: skip
        ops.append(
            OperationInput(
                operation="sale_gain", amount=received_amount - book, analytics=[_funder_side("K", funder)],
                debit_account_id=debit_override, description=base["description"],
            )
        )  # fmt: skip
    if book <= 0:
        raise PostingError("Valoarea contabilă a valutei rezultă zero")
    generated = build_lines(db, organization_id=organization_id, document_type="ffx.currency", doc_date=doc_date,
                            operations=ops)  # fmt: skip
    doc = _new_document(db, organization_id, user_id, "currency_sale", doc_date, received_amount)
    _post(db, organization_id, doc, generated, user_id)
    return _header(
        db, organization_id, user_id, doc, "currency_sale", received_amount, funder_id=funder.id,
        bank_account_id=bank_account_id, currency=currency, currency_amount=currency_amount,
        rate=(received_amount / currency_amount).quantize(Decimal("0.0001")), received_amount=received_amount,
        book_amount=book, note=note,
    )  # fmt: skip


# ───────────────────────── reevaluarea lunară ─────────────────────────


@dataclass
class RevaluationRow:
    funder: Funder
    currency: str
    currency_balance: Decimal
    book_mdl: Decimal
    rate: Decimal
    revalued_mdl: Decimal
    liability: Account | None = None  # cont 425.x (sursă pe termen lung în valută); None = contul valutar 243

    @property
    def difference(self) -> Decimal:
        return self.revalued_mdl - self.book_mdl


@dataclass
class RevaluationPlan:
    year: int
    month: int
    entry_date: date
    rows: list[RevaluationRow] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def revaluation_plan(
    db: Session, organization_id: uuid.UUID, year: int, month: int, exclude_document: uuid.UUID | None = None
) -> RevaluationPlan:
    """Soldurile valutare pe finanțator reevaluate la cursul BNM din ultima zi a lunii."""
    _, end = month_bounds(year, month)
    plan = RevaluationPlan(year=year, month=month, entry_date=end)
    fx = configured_account(db, organization_id, end, "ffx_bank_fx")
    balances = analytic_balance(
        db, organization_id, family_ids(db, organization_id, fx.code), SubcontoType.financing_source, upto=end, exclude_document=exclude_document
    )
    funders = {f.id: f for f in db.scalars(select(Funder).where(Funder.organization_id == organization_id))}
    rates: dict[str, Decimal | None] = {}
    for (funder_id, currency), (debit, credit, cur_debit, cur_credit) in sorted(
        balances.items(), key=lambda kv: (funders[kv[0][0]].code, kv[0][1])
    ):
        if currency == BASE_CURRENCY or funder_id not in funders:
            continue
        mdl, cur = debit - credit, cur_debit - cur_credit
        if mdl == 0 and cur == 0:
            continue
        if currency not in rates:
            try:
                rates[currency] = fresh_rate(db, organization_id, currency, end).rate
            except RateError as exc:
                rates[currency] = None
                plan.errors.append(str(exc))
        rate = rates[currency]
        if rate is None:
            continue
        revalued = (cur * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        if revalued != mdl:
            plan.rows.append(RevaluationRow(funders[funder_id], currency, cur, mdl, rate, revalued))
    _liability_rows(db, organization_id, plan, end, funders, rates, exclude_document)
    return plan


def _liability_rows(db, organization_id, plan, end, funders, rates, exclude_document) -> None:
    """Soldurile în valută ale surselor pe termen lung (425.x), pe finanțator: sold creditor reevaluat la cursul
    BNM; creșterea datoriei = Dt 537 — Kt 425, scăderea = invers (diferența rămâne pe finanțator în 537, deci
    compensează reevaluarea contului valutar 243 al aceleiași surse)."""
    accounts = list(
        db.scalars(
            select(Account)
            .where(
                Account.organization_id == organization_id,
                or_(Account.code == "425", Account.code.like("425.%")),
                Account.is_group.is_not(True),
            )
            .order_by(Account.code)
        )
    )
    for account in accounts:
        balances = analytic_balance(
            db, organization_id, [account.id], SubcontoType.financing_source, upto=end, exclude_document=exclude_document
        )
        for (funder_id, currency), (debit, credit, cur_debit, cur_credit) in sorted(
            balances.items(), key=lambda kv: (funders[kv[0][0]].code if kv[0][0] in funders else "", kv[0][1])
        ):
            if currency == BASE_CURRENCY or funder_id not in funders:
                continue
            mdl, cur = credit - debit, cur_credit - cur_debit
            if mdl == 0 and cur == 0:
                continue
            if currency not in rates:
                try:
                    rates[currency] = fresh_rate(db, organization_id, currency, end).rate
                except RateError as exc:
                    rates[currency] = None
                    plan.errors.append(str(exc))
            rate = rates[currency]
            if rate is None:
                continue
            revalued = (cur * rate).quantize(CENT, rounding=ROUND_HALF_UP)
            if revalued != mdl:
                plan.rows.append(RevaluationRow(funders[funder_id], currency, cur, mdl, rate, revalued, liability=account))


def create_revaluation(db: Session, organization_id: uuid.UUID, user_id, *, year: int, month: int) -> FfxDocument:
    """Reevaluarea lunară: diferența rămâne pe finanțator în 537 (creștere Dt 243 — Kt 537, scădere Dt 537 — Kt 243)."""
    _check_no_duplicate(db, organization_id, "revaluation", year, month)
    plan = revaluation_plan(db, organization_id, year, month)
    if plan.errors:
        raise PostingError("; ".join(plan.errors))
    if not plan.rows:
        raise PostingError("Nu există diferențe de reevaluat: soldurile valutare corespund cursului BNM")
    _ensure_configured(db, organization_id, plan.entry_date, "ffx_source", "ffx_bank_fx")
    ops = []
    for row in plan.rows:
        both = [_funder_side("D", row.funder), _funder_side("K", row.funder)]
        up = row.difference > 0
        if row.liability is None:
            operation, override = ("reval_up" if up else "reval_down"), {}
        else:  # sursa pe termen lung: creșterea datoriei = Dt 537 — Kt 425.x
            operation = "reval_up_425" if up else "reval_down_425"
            override = {"credit_account_id" if up else "debit_account_id": row.liability.id}
        ops.append(
            OperationInput(
                operation=operation,
                amount=abs(row.difference),
                currency=row.currency,
                currency_amount=Decimal(0),
                description=f"Reevaluare {row.liability.code if row.liability else ''} {row.funder.code} "
                f"{row.currency_balance} {row.currency} × {row.rate}".replace("  ", " "),
                analytics=both,
                **override,
            )
        )
    generated = build_lines(db, organization_id=organization_id, document_type="ffx.currency",
                            doc_date=plan.entry_date, operations=ops)  # fmt: skip
    total = sum((abs(r.difference) for r in plan.rows), Decimal(0))
    doc = _new_document(db, organization_id, user_id, "revaluation", plan.entry_date, total, f"{month:02d}.{year}")
    _post(db, organization_id, doc, generated, user_id)
    header = _header(db, organization_id, user_id, doc, "revaluation", total, period_year=year, period_month=month)
    for pos, row in enumerate(plan.rows, start=1):
        header.lines.append(
            FfxDocumentLine(
                organization_id=organization_id, position=pos, funder_id=row.funder.id, currency=row.currency,
                description=f"{row.liability.code + ' ' if row.liability else ''}{row.funder.code}: {row.currency_balance} {row.currency} × {row.rate} = {row.revalued_mdl}, "
                f"în contabilitate {row.book_mdl}",
                amount=row.difference,
            )
        )  # fmt: skip
    db.flush()
    return header


# ───────────────────────── 2. fonduri fixe ─────────────────────────


def _next_month(d: date) -> date:
    return (d.replace(day=1) + timedelta(days=32)).replace(day=1)


def _validate_rate(rate: Decimal | None) -> Decimal:
    if rate is None or rate <= 0 or rate > 100:
        raise PostingError("Stabiliți norma anuală de amortizare (% între 0 și 100) în fișa mijlocului fix")
    return rate


def create_commissioning_act(
    db: Session,
    organization_id: uuid.UUID,
    user_id,
    *,
    asset_id: uuid.UUID,
    act_date: date,
    funder_id: uuid.UUID,
    depreciation_rate: Decimal | None = None,
    source_account: str | None = None,
    note: str | None = None,
) -> FfxDocument:
    """Actul de dare în exploatare (obligatoriu): Dt 123.5 — Kt 121.3, analitica pe obiect, și concomitent
    formarea fondului de imobilizări: Dt 537 (finanțator) — Kt 341, aceeași sumă."""
    asset = _asset(db, organization_id, asset_id)
    if asset.status == "written_off":
        raise PostingError("Mijlocul fix a fost casat")
    if asset.fund_managed and asset.status == "in_use":
        raise PostingError("Mijlocul fix a fost deja dat în exploatare printr-un act")
    if act_date > date.today():
        raise PostingError("Data actului nu poate fi în viitor")
    inv_doc = db.get(Document, asset.document_id) if asset.document_id else None
    if inv_doc and inv_doc.doc_date and act_date < inv_doc.doc_date:
        raise PostingError("Data actului nu poate precede data facturii de intrare")
    funder = get_funder(db, organization_id, funder_id)
    rate = _validate_rate(depreciation_rate if depreciation_rate is not None else asset.depreciation_rate)
    invest_code = db.scalar(select(Account.code).where(Account.id == asset.account_id)) if asset.account_id else None
    if invest_code is None or not invest_code.startswith("121"):
        raise PostingError(
            "Mijlocul fix nu este înregistrat în 121.3 (investiții): actul mută valoarea din 121.3 în 123.5. "
            "Alegeți contul 121.3 pe rândul facturii de intrare"
        )
    _ensure_configured(db, organization_id, act_date, "ffx_fa_in_use", "ffx_fund", "ffx_depr", "ffx_source")
    in_use = configured_account(db, organization_id, act_date, "ffx_fa_in_use")
    depreciation = configured_account(db, organization_id, act_date, "ffx_depr")
    cost = asset.initial_cost
    on_asset = lambda side: AnalyticsInput(side=side, subconto_type=SubcontoType.fixed_asset, ref_id=asset.id)  # noqa: E731
    description = f"Dare în exploatare {asset.inventory_no} {asset.name}"
    generated = build_lines(
        db,
        organization_id=organization_id,
        document_type="ffx.fixed_asset",
        doc_date=act_date,
        operations=[
            OperationInput(
                operation="commissioning", amount=cost, description=description, grant_id=asset.grant_id,
                department_id=asset.department_id, analytics=[on_asset("D"), on_asset("K")],
                credit_account_id=asset.account_id,
            ),
            OperationInput(
                operation="fund_formation", amount=cost, description=f"Formare fond de imobilizări {asset.name}",
                grant_id=asset.grant_id, analytics=[_funder_side("D", funder), on_asset("K")],
                debit_account_id=_source_override(db, organization_id, act_date, source_account),
            ),
        ],
    )  # fmt: skip
    doc = _new_document(db, organization_id, user_id, "commissioning_act", act_date, cost)
    _post(db, organization_id, doc, generated, user_id)

    asset.invest_account_id = asset.account_id
    asset.account_id = in_use.id
    asset.depreciation_account_id = depreciation.id
    asset.depreciation_rate = rate
    asset.funder_id = funder.id
    asset.fund_managed = True
    asset.commissioning_date = act_date
    asset.depreciation_start = _next_month(act_date)
    asset.useful_life_months = int((Decimal(1200) / rate).to_integral_value(rounding=ROUND_HALF_UP))
    previous_status = asset.status
    asset.status = "in_use"
    db.add(
        FixedAssetEvent(
            organization_id=organization_id, fixed_asset_id=asset.id, kind="commissioning", event_date=act_date,
            reason=note, document_id=doc.id, previous_status=previous_status, created_by=user_id,
        )
    )  # fmt: skip
    return _header(
        db, organization_id, user_id, doc, "commissioning_act", cost, funder_id=funder.id, fixed_asset_id=asset.id,
        source_account=source_account, note=note,
    )  # fmt: skip


def create_fund_formation(
    db: Session,
    organization_id: uuid.UUID,
    user_id,
    *,
    asset_id: uuid.UUID,
    doc_date: date,
    funder_id: uuid.UUID,
    amount: Decimal | None = None,
    source_account: str | None = None,
    note: str | None = None,
) -> FfxDocument:
    """Document separat de formare a fondului (Dt 537 finanțator — Kt 341) pentru un mijloc fix dat deja în
    exploatare la care fondul lipsește sau e incomplet."""
    asset = _asset(db, organization_id, asset_id)
    if asset.status == "written_off":
        raise PostingError("Mijlocul fix a fost casat")
    funder = get_funder(db, organization_id, funder_id)
    _ensure_configured(db, organization_id, doc_date, "ffx_fund", "ffx_source")
    accumulated = accumulated_depreciation(db, organization_id, [asset.id]).get(asset.id, Decimal(0))
    formed = fund_balances(db, organization_id, [asset.id], doc_date).get(asset.id, Decimal(0)) + accumulated
    missing = asset.initial_cost - formed
    value = amount if amount is not None else missing
    if value <= 0:
        raise PostingError("Fondul de imobilizări este deja format în întregime pentru acest mijloc fix")
    if value > missing:
        raise PostingError(f"Fondul nu poate depăși valoarea mijlocului fix: mai lipsesc {missing}")
    generated = build_lines(
        db,
        organization_id=organization_id,
        document_type="ffx.fixed_asset",
        doc_date=doc_date,
        operations=[
            OperationInput(
                operation="fund_formation", amount=value, grant_id=asset.grant_id,
                description=f"Formare fond de imobilizări {asset.inventory_no} {asset.name}",
                analytics=[
                    _funder_side("D", funder),
                    AnalyticsInput(side="K", subconto_type=SubcontoType.fixed_asset, ref_id=asset.id),
                ],
                debit_account_id=_source_override(db, organization_id, doc_date, source_account),
            )
        ],
    )  # fmt: skip
    doc = _new_document(db, organization_id, user_id, "fund_formation", doc_date, value)
    _post(db, organization_id, doc, generated, user_id)
    if asset.funder_id is None:
        asset.funder_id = funder.id
    return _header(
        db, organization_id, user_id, doc, "fund_formation", value, funder_id=funder.id, fixed_asset_id=asset.id,
        source_account=source_account, note=note,
    )  # fmt: skip


@dataclass
class AmortizationRow:
    asset: FixedAsset
    amount: Decimal = Decimal(0)
    accumulated_before: Decimal = Decimal(0)
    error: str | None = None


@dataclass
class AmortizationPlan:
    year: int
    month: int
    entry_date: date
    rows: list[AmortizationRow] = field(default_factory=list)

    @property
    def total(self) -> Decimal:
        return sum((r.amount for r in self.rows if not r.error), Decimal(0))

    @property
    def errors(self) -> list[str]:
        return [f"{r.asset.inventory_no} {r.asset.name}: {r.error}" for r in self.rows if r.error]


def amortization_plan(
    db: Session, organization_id: uuid.UUID, year: int, month: int, exclude_document: uuid.UUID | None = None
) -> AmortizationPlan:
    """Amortizarea lunii: valoarea × norma anuală / 12, rotunjită la bani; fondul se diminuează cu aceeași sumă."""
    start, end = month_bounds(year, month)
    plan = AmortizationPlan(year=year, month=month, entry_date=end)
    assets = db.scalars(
        select(FixedAsset)
        .where(
            FixedAsset.organization_id == organization_id,
            FixedAsset.fund_managed.is_(True),
            FixedAsset.status == "in_use",
            FixedAsset.depreciation_start.is_not(None),
            FixedAsset.depreciation_start <= start,
        )
        .order_by(FixedAsset.inventory_no)
    ).all()
    done = accumulated_depreciation(db, organization_id, [a.id for a in assets], exclude_document)
    for asset in assets:
        row = AmortizationRow(asset=asset, accumulated_before=done.get(asset.id, Decimal(0)))
        base = asset.initial_cost - (asset.residual_value or Decimal(0))
        remaining = base - row.accumulated_before
        if remaining <= 0:
            continue  # amortizat integral
        if not asset.depreciation_rate and asset.depreciation_method != "units":
            row.error = "lipsește norma de amortizare în fișă"
            plan.rows.append(row)
            continue
        from app.mf.service import special_amount  # metodele degresivă / pe volum (lotul l4)

        try:
            special = special_amount(db, asset, row.accumulated_before, year, month)
        except PostingError as exc:
            row.error = str(exc)
            plan.rows.append(row)
            continue
        if special is not None:
            if special > 0:
                row.amount = special
                plan.rows.append(row)
            continue
        monthly = (base * asset.depreciation_rate / Decimal(1200)).quantize(CENT, rounding=ROUND_HALF_UP)
        row.amount = min(monthly, remaining)
        # ultima lună: restul, ca suma totală să fie exactă
        if remaining - row.amount < monthly:
            row.amount = remaining
        plan.rows.append(row)
    return plan


def _check_no_duplicate(db: Session, organization_id: uuid.UUID, kind: str, year: int, month: int) -> None:
    exists = db.scalar(
        select(FfxDocument.id).where(
            FfxDocument.organization_id == organization_id,
            FfxDocument.kind == kind,
            FfxDocument.period_year == year,
            FfxDocument.period_month == month,
            FfxDocument.status == "posted",
        )
    )
    if exists:
        raise DuplicateDocument(f"Documentul „{KINDS[kind]}” pentru {month:02d}.{year} există deja; anulați-l întâi")


def create_amortization(db: Session, organization_id: uuid.UUID, user_id, *, year: int, month: int) -> FfxDocument:
    """Documentul lunar de amortizare: Dt 341 (fondul de imobilizări) — Kt 124, suma calculată pe fiecare obiect."""
    _check_no_duplicate(db, organization_id, "amortization", year, month)
    plan = amortization_plan(db, organization_id, year, month)
    if plan.errors:
        raise PostingError("; ".join(plan.errors))
    rows = [r for r in plan.rows if r.amount > 0]
    if not rows:
        raise PostingError("Nu există mijloace fixe de amortizat în această lună")
    _ensure_configured(db, organization_id, plan.entry_date, "ffx_fund", "ffx_depr")
    ops = []
    for row in rows:
        asset = row.asset
        ops.append(
            OperationInput(
                operation="amortization", amount=row.amount, grant_id=asset.grant_id, department_id=asset.department_id,
                description=f"Amortizare {asset.inventory_no} {asset.name}",
                analytics=[
                    AnalyticsInput(side="D", subconto_type=SubcontoType.fixed_asset, ref_id=asset.id),
                    AnalyticsInput(side="K", subconto_type=SubcontoType.fixed_asset, ref_id=asset.id),
                ],
                credit_account_id=asset.depreciation_account_id,
            )
        )  # fmt: skip
    generated = build_lines(db, organization_id=organization_id, document_type="ffx.fixed_asset",
                            doc_date=plan.entry_date, operations=ops)  # fmt: skip
    total = sum((r.amount for r in rows), Decimal(0))
    doc = _new_document(db, organization_id, user_id, "amortization", plan.entry_date, total, f"{month:02d}.{year}")
    _post(db, organization_id, doc, generated, user_id)
    header = _header(db, organization_id, user_id, doc, "amortization", total, period_year=year, period_month=month)
    for pos, row in enumerate(rows, start=1):
        header.lines.append(
            FfxDocumentLine(
                organization_id=organization_id, position=pos, fixed_asset_id=row.asset.id, funder_id=row.asset.funder_id,
                description=f"{row.asset.inventory_no} {row.asset.name} (norma {row.asset.depreciation_rate}%)",
                amount=row.amount,
            )
        )  # fmt: skip
    db.flush()
    return header


def writeoff_lines(
    db: Session, organization_id: uuid.UUID, asset: FixedAsset, on_date: date, accumulated: Decimal, residual: Decimal
) -> list[GeneratedLine]:
    """Casarea unui mijloc fix cu fond: derecunoaște obiectul și regularizează fondul 341.
    Amortizarea acumulată: Dt 124 — Kt 123.5; valoarea rămasă: Dt 341 — Kt 123.5 (fondul se închide odată cu obiectul)."""
    _ensure_configured(db, organization_id, on_date, "ffx_fund", "ffx_depr", "ffx_fa_in_use")
    desc = f"Casare {asset.inventory_no} {asset.name}"
    on_asset = lambda side: AnalyticsInput(side=side, subconto_type=SubcontoType.fixed_asset, ref_id=asset.id)  # noqa: E731
    ops = []
    if accumulated > 0:
        ops.append(
            OperationInput(
                operation="writeoff_depr", amount=accumulated, grant_id=asset.grant_id, description=desc,
                analytics=[on_asset("D"), on_asset("K")], debit_account_id=asset.depreciation_account_id,
                credit_account_id=asset.account_id,
            )
        )  # fmt: skip
    if residual > 0:
        ops.append(
            OperationInput(
                operation="writeoff_residual", amount=residual, grant_id=asset.grant_id, description=desc,
                analytics=[on_asset("D"), on_asset("K")], credit_account_id=asset.account_id,
            )
        )  # fmt: skip
    if not ops:
        raise PostingError("Nu există valori de derecunoscut")
    return build_lines(db, organization_id=organization_id, document_type="ffx.fixed_asset", doc_date=on_date,
                       operations=ops)  # fmt: skip


# ───────────────────────── anulare ─────────────────────────


def cancel_document(db: Session, organization_id: uuid.UUID, user_id, ffx_id: uuid.UUID) -> FfxDocument:
    header = db.scalar(
        select(FfxDocument)
        .where(FfxDocument.id == ffx_id, FfxDocument.organization_id == organization_id)
        .with_for_update()
    )
    if header is None:
        raise PostingError("Documentul nu a fost găsit")
    if header.status == "cancelled":
        raise DuplicateDocument("Documentul este deja anulat")
    asset = _asset(db, organization_id, header.fixed_asset_id) if header.fixed_asset_id else None
    if header.kind == "commissioning_act" and asset is not None:
        if asset.status == "written_off":
            raise PostingError("Mijlocul fix a fost casat; anulați întâi casarea")
        if accumulated_depreciation(db, organization_id, [asset.id]).get(asset.id, Decimal(0)) > 0:
            raise PostingError("Pentru acest mijloc fix s-a calculat deja amortizarea; anulați întâi amortizarea")
    if header.kind == "fund_formation" and asset is not None and asset.status == "written_off":
        raise PostingError("Mijlocul fix a fost casat")
    unpost_document(db, organization_id=organization_id, document_id=header.document_id, user_id=user_id)
    db.get(Document, header.document_id).deletion_mark = True
    if header.kind == "commissioning_act" and asset is not None:
        asset.account_id = asset.invest_account_id
        asset.invest_account_id = None
        asset.fund_managed = False
        asset.status = "suspended"
        asset.commissioning_date = None
        asset.depreciation_start = None
        event = db.scalar(
            select(FixedAssetEvent).where(
                FixedAssetEvent.document_id == header.document_id, FixedAssetEvent.kind == "commissioning"
            )
        )
        if event is not None:
            event.status = "cancelled"
    header.status = "cancelled"
    db.flush()
    return header


# ───────────────────────── 3. pragul mijlocului fix ─────────────────────────


@dataclass
class ThresholdWarning:
    line_no: int
    description: str | None
    amount: Decimal
    threshold: Decimal
    account: str
    message: str
    proposal: str


def threshold_warnings(
    db: Session, organization_id: uuid.UUID, on_date: date, generated: list[GeneratedLine]
) -> list[ThresholdWarning]:
    """Achizițiile în 213 cu valoarea peste prag (Codul fiscal art. 261 alin. 2) → avertisment și propunerea
    de a le trece la 123 (fonduri fixe) cu formarea fondului de imobilizări."""
    cfg = settings_in_force(db, organization_id, on_date)
    threshold: Decimal = cfg["fa_threshold"]
    omvsd = cfg["acc_omvsd"]
    ids = {g.line.debit_account_id for g in generated}
    codes = dict(db.execute(select(Account.id, Account.code).where(Account.id.in_(ids))).all()) if ids else {}
    warnings = []
    for no, g in enumerate(generated, start=1):
        code = codes.get(g.line.debit_account_id, "")
        if (code == omvsd or code.startswith(f"{omvsd}.")) and g.line.amount > threshold:
            warnings.append(
                ThresholdWarning(
                    line_no=no, description=g.line.description, amount=g.line.amount, threshold=threshold, account=code,
                    message=(
                        f"Valoarea {g.line.amount} depășește pragul de {threshold} lei pentru contul {code}: "
                        f"un bun cu durată peste 1 an și valoare peste {threshold} lei este mijloc fix "
                        "(Codul fiscal art. 261 alin. 2)"
                    ),
                    proposal="Treceți bunul la mijloace fixe (121.3 → act de dare în exploatare → 123.5) "
                    "cu formarea fondului de imobilizări",
                )
            )
    return warnings


# ───────────────────────── cifre de control ─────────────────────────


@dataclass
class ControlCheck:
    code: str
    label: str
    left: Decimal
    right: Decimal
    detail: str = ""

    @property
    def difference(self) -> Decimal:
        return self.left - self.right

    @property
    def ok(self) -> bool:
        return self.difference == 0


def control_figures(db: Session, organization_id: uuid.UUID, on_date: date | None = None) -> dict:
    """Verificările afișate în ecran: valoarea bilanțieră a fondurilor fixe = sold Kt 341."""
    on_date = on_date or date.today()
    cfg = settings_in_force(db, organization_id, on_date)
    fund_code = cfg["acc_fa_fund"]
    d123, c123 = ledger_balance(db, organization_id, "123", on_date)
    d124, c124 = ledger_balance(db, organization_id, "124", on_date)
    dfund, cfund = ledger_balance(db, organization_id, fund_code, on_date)
    book_value = (d123 - c123) - (c124 - d124)
    fund = cfund - dfund
    checks = [
        ControlCheck(
            "book_value_equals_fund",
            f"Sold(123 Dt) − sold(124 Kt) = sold Kt {fund_code} (fondul de imobilizări)",
            book_value,
            fund,
            f"123 Dt {d123 - c123} − 124 Kt {c124 - d124} = {book_value}; {fund_code} Kt {fund}",
        )
    ]

    assets = db.scalars(
        select(FixedAsset).where(FixedAsset.organization_id == organization_id, FixedAsset.fund_managed.is_(True))
    ).all()
    done = accumulated_depreciation(db, organization_id, [a.id for a in assets])
    funds = fund_balances(db, organization_id, [a.id for a in assets], on_date)
    asset_rows = []
    for a in assets:
        if a.status == "written_off":
            continue
        acc = done.get(a.id, Decimal(0))
        book = a.initial_cost - acc
        fund_asset = funds.get(a.id, Decimal(0))
        asset_rows.append(
            {
                "id": a.id, "inventory_no": a.inventory_no, "name": a.name, "initial_cost": a.initial_cost,
                "accumulated": acc, "book_value": book, "fund": fund_asset, "difference": book - fund_asset,
                "ok": book == fund_asset,
            }
        )  # fmt: skip
    checks.append(
        ControlCheck(
            "assets_equal_fund",
            "Pe fiecare mijloc fix: valoarea de bilanț (cost − amortizare) = fondul formării",
            sum((r["book_value"] for r in asset_rows), Decimal(0)),
            sum((r["fund"] for r in asset_rows), Decimal(0)),
            f"{sum(1 for r in asset_rows if not r['ok'])} obiecte cu diferențe",
        )
    )
    # fiecare obiect trebuie să fie în regulă, nu doar totalul
    if any(not r["ok"] for r in asset_rows):
        checks[-1].detail += "; totalul poate masca diferențe pe obiecte"

    d121, c121 = ledger_balance(db, organization_id, "121", on_date)
    not_in_use = db.scalar(
        select(func.coalesce(func.sum(FixedAsset.initial_cost), 0)).where(
            FixedAsset.organization_id == organization_id,
            FixedAsset.status == "suspended",
            FixedAsset.account_id.in_(
                select(Account.id).where(Account.organization_id == organization_id, Account.code.like("121%"))
            ),
        )
    )
    checks.append(
        ControlCheck(
            "invest_equals_not_in_use",
            "Sold 121 (investiții) = valoarea mijloacelor fixe încă neintrate în exploatare",
            d121 - c121,
            Decimal(not_in_use),
        )
    )

    # sursele pe finanțator
    funder_rows = []
    funders = {f.id: f for f in db.scalars(select(Funder).where(Funder.organization_id == organization_id))}
    source_ids = list(
        db.scalars(
            select(Account.id).where(
                Account.organization_id == organization_id,
                or_(Account.code.like("537%"), Account.code.like("425%")),
            )
        )
    )
    fx_ids = list(
        db.scalars(
            select(Account.id).where(Account.organization_id == organization_id, or_(
                Account.code == cfg["acc_bank_fx"], Account.code.like(f"{cfg['acc_bank_fx']}.%")))
        )
    )
    source = analytic_balance(db, organization_id, source_ids, SubcontoType.financing_source, upto=on_date) if source_ids else {}
    holdings = analytic_balance(db, organization_id, fx_ids, SubcontoType.financing_source, upto=on_date) if fx_ids else {}
    per_funder: dict[uuid.UUID, dict] = {}
    for (funder_id, _), (debit, credit, _, _) in source.items():
        per_funder.setdefault(funder_id, {"source": Decimal(0), "currency": []})["source"] += credit - debit
    for (funder_id, currency), (debit, credit, cur_debit, cur_credit) in holdings.items():
        if debit - credit == 0 and cur_debit - cur_credit == 0:
            continue
        per_funder.setdefault(funder_id, {"source": Decimal(0), "currency": []})["currency"].append(
            {"currency": currency, "currency_balance": cur_debit - cur_credit, "mdl_balance": debit - credit}
        )
    for funder_id, data in per_funder.items():
        f = funders.get(funder_id)
        funder_rows.append(
            {"id": funder_id, "code": f.code if f else "?", "name": f.name if f else "?",
             "source_balance": data["source"], "currency_holdings": data["currency"]}
        )  # fmt: skip
    funder_rows.sort(key=lambda r: r["code"])

    from app.posting.engine import turnover_differences

    diffs = turnover_differences(db, organization_id)
    checks.append(
        ControlCheck(
            "turnovers",
            "Rulajele lunare = totalul înregistrărilor (diferențe găsite)",
            Decimal(len(diffs)),
            Decimal(0),
            f"{len(diffs)} diferențe",
        )
    )
    return {
        "as_of": on_date,
        "checks": checks,
        "assets": asset_rows,
        "funders": funder_rows,
        "book_value": book_value,
        "fund": fund,
        "threshold": cfg["fa_threshold"],
    }

