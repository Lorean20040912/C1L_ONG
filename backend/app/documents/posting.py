"""Înregistrarea documentelor concrete: factura primită și ordinul de plată.

Documentul nu conține formule: își transformă rândurile în operațiuni
(`OperationInput`), regulile din `posting_rules` dau conturile, iar motorul
(`post_document`) scrie înregistrările și rulajele în aceeași tranzacție.

Sursa de finanțare a rândului vine din linia de buget → grant → funding_type:
- „unrestricted” / „cotizații” → mijloace nepredestinate (717);
- „economic” → activitatea economică (718);
- orice alt tip de grant → mijloace cu destinație specială (716 + 537/616).
"""

import uuid
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.bank.models import BankAccount
from app.catalogs.models import Account
from app.core.enums import LineKind, PaymentDirection, SubcontoType
from app.documents.models import Document, Invoice, InvoiceLine, PaymentOrder
from app.fixed_assets.models import FixedAsset
from app.grants.models import BudgetLine, Grant
from app.posting.engine import AnalyticsInput, PostingError, post_document, unpost_document
from app.posting.models import EntryLine, EntryLineAnalytics
from app.posting.rules import GeneratedLine, OperationInput, build_lines, policy_in_force

BASE_CURRENCY = "MDL"
CENT = Decimal("0.01")

UNRESTRICTED_FUNDING = {"unrestricted", "cotizatii", "cotizații", "membership_fees", "own_funds"}
ECONOMIC_FUNDING = {"economic"}

# rândurile care se consumă imediat (cheltuială), nu intră în stoc / mijloace fixe
EXPENSE_KINDS = {LineKind.service}


def funding_of(grant: Grant) -> str:
    kind = (grant.funding_type or "").strip().lower()
    if kind in UNRESTRICTED_FUNDING:
        return "unrestricted"
    if kind in ECONOMIC_FUNDING:
        return "economic"
    return "special_purpose"


def _term(grant: Grant, on_date: date) -> str:
    """Finanțarea pe termen lung (425) dacă proiectul mai durează peste un an, altfel curentă (537)."""
    return "long" if grant.end_date - on_date > timedelta(days=365) else "current"


def _load(db: Session, model, organization_id: uuid.UUID, document_id: uuid.UUID):
    row = db.scalar(
        select(model)
        .join(Document, Document.id == model.document_id)
        .where(model.document_id == document_id, Document.organization_id == organization_id)
    )
    if row is None:
        raise PostingError("Documentul nu a fost găsit")
    return row


# ───────────────────────── factura primită ─────────────────────────


@dataclass
class _LineContext:
    line: InvoiceLine
    grant: Grant | None
    funding: str | None


def _line_context(db: Session, organization_id: uuid.UUID, line: InvoiceLine) -> _LineContext:
    if line.budget_line_id is None:
        return _LineContext(line, None, None)
    grant = db.scalar(
        select(Grant)
        .join(BudgetLine, BudgetLine.grant_id == Grant.id)
        .where(BudgetLine.id == line.budget_line_id, Grant.organization_id == organization_id)
    )
    if grant is None:
        raise PostingError(f"Rândul „{line.description}”: linia de buget nu aparține organizației")
    return _LineContext(line, grant, funding_of(grant))


def invoice_operations(
    db: Session, organization_id: uuid.UUID, doc: Document, invoice: Invoice
) -> list[OperationInput]:
    if not invoice.lines:
        raise PostingError("Factura nu are rânduri")
    if doc.doc_date is None:
        raise PostingError("Factura nu are dată")
    policy = policy_in_force(db, organization_id, doc.doc_date)
    supplier = (
        [AnalyticsInput(side="K", subconto_type=SubcontoType.counterparty, ref_id=doc.counterparty_id)]
        if doc.counterparty_id
        else []
    )
    ops: list[OperationInput] = []
    from app.features.service import is_commercial

    commercial = is_commercial(db, organization_id)
    payer = commercial and _vat_payer(db, organization_id, doc.doc_date)
    for no, line in enumerate(invoice.lines, start=1):
        vat = deductible_vat(line, payer)
        ctx = _line_context(db, organization_id, line)
        if ctx.funding is None and commercial:
            ctx.funding = "commercial"  # SRL / ÎI / GȚ: cheltuiala fără proiect (Dt 713 sau contul rândului)
        attrs: dict = {"line_kind": line.line_kind.value}
        if ctx.funding:
            attrs["funding"] = ctx.funding

        item = (
            [AnalyticsInput(side="D", subconto_type=SubcontoType.item, ref_id=line.stock_item_id)]
            if line.stock_item_id and line.line_kind in (LineKind.goods, LineKind.material) else []
        )
        stock_acc = None
        if line.line_kind == LineKind.fixed_asset and not line.account_id and not line.put_into_use:
            # MF cumpărat: Dt 121.3 (investiții), actul de dare în exploatare îl mută în 123.5; bifat „în exploatare” → contul regulii (123)
            from app.ffx.service import configured_account

            stock_acc = configured_account(db, organization_id, doc.doc_date, "ffx_fa_invest").id
        if item and not line.account_id:
            from app.stocks.models import StockItem

            stock_acc = db.scalar(select(StockItem.account_id).where(StockItem.id == line.stock_item_id))

        def op(operation: str, extra: dict | None = None, main: bool = False, line=line, attrs=attrs, ctx=ctx, vat=vat,
               item=item, stock_acc=stock_acc):  # fmt: skip
            return OperationInput(
                operation=operation,
                amount=line.amount - vat,
                attributes={**attrs, **(extra or {})},
                grant_id=ctx.grant.id if ctx.grant else None,
                budget_line_id=line.budget_line_id,
                cost_item_id=line.cost_item_id,
                quantity=line.quantity,
                description=line.description,
                analytics=(list(supplier) + item) if main else [],
                debit_account_id=(line.account_id or stock_acc) if main else None,
            )

        consumed = line.line_kind in EXPENSE_KINDS or (line.line_kind == LineKind.low_value_item and line.put_into_use)
        if consumed:
            # cheltuiala se ține pe proiecte (docs/11 §1, SEM): fără linie de buget nu știm sursa
            if ctx.funding is None:
                raise PostingError(f"Rândul {no} („{line.description}”): alegeți linia de buget (proiectul)")
            ops.append(op("expense", main=True))
            if ctx.funding == "special_purpose":
                ops.append(op("income_recognition"))
        elif line.line_kind == LineKind.fixed_asset:
            ops.append(op("fixed_asset_receipt", main=True))
            # fondul (Dt 537 — Kt 341) se formează la darea în exploatare: la cumpărare doar dacă intră direct în 123
            if ctx.funding == "special_purpose" and line.put_into_use:
                ops.append(op("fixed_asset_fund", {"term": _term(ctx.grant, doc.doc_date)}))
        else:  # materiale, mărfuri, OMVSD care nu se dau încă în exploatare
            ops.append(op("stock_receipt", main=True))
            if ctx.funding == "special_purpose" and policy and policy.stock_to_deferred_income == "all":
                ops.append(op("deferred_income"))
        if vat:  # plătitorul de TVA: TVA inclusă în sumă se deduce (Dt 534.4 — Kt 521)
            ops.append(OperationInput(operation="vat_deductible", amount=vat, attributes={"line_kind": line.line_kind.value},
                                      description=f"TVA {line.vat_rate}%: {line.description}"[:300], analytics=list(supplier)))  # fmt: skip
    return ops


def _vat_payer(db: Session, organization_id: uuid.UUID, on_date: date) -> bool:
    from app.workspaces.models import Organization

    org = db.get(Organization, organization_id)
    return bool(org and org.vat_payer_from and org.vat_payer_from <= on_date)


def deductible_vat(line: InvoiceLine, payer: bool) -> Decimal:
    """TVA inclusă în suma rândului (cota pe rând), deductibilă doar la plătitorul de TVA."""
    rate = Decimal(line.vat_rate or 0)
    if not payer or rate <= 0:
        return Decimal(0)
    return (Decimal(line.amount) * rate / (100 + rate)).quantize(CENT, rounding=ROUND_HALF_UP)


def _register_rows(db: Session, organization_id: uuid.UUID, doc: Document, invoice: Invoice) -> list:
    from app.features.service import is_commercial
    from app.l2.vat_register import RegRow

    payer = is_commercial(db, organization_id) and _vat_payer(db, organization_id, doc.doc_date)
    rows = []
    for line in invoice.lines:
        vat = deductible_vat(line, payer)
        if vat:
            rows.append(RegRow("received", "regular", doc.counterparty_id, Decimal(line.vat_rate), Decimal(line.amount) - vat, vat))
    return rows


def _create_fixed_assets(
    db: Session,
    organization_id: uuid.UUID,
    doc: Document,
    invoice: Invoice,
    generated: list[GeneratedLine],
    entries: list[EntryLine],
) -> None:
    """Fișa MF pentru fiecare rând „mijloc fix” (ToR F2b.2); punerea în funcțiune la data facturii,
    amortizarea din luna următoare."""
    receipts = iter(
        (g, e) for g, e in zip(generated, entries, strict=True) if g.rule.operation == "fixed_asset_receipt"
    )
    count = db.scalar(select(func.count()).select_from(FixedAsset).where(FixedAsset.organization_id == organization_id))
    depreciation_account = db.scalar(
        select(Account.id).where(Account.organization_id == organization_id, Account.code == "124")
    )
    for line in invoice.lines:
        if line.line_kind != LineKind.fixed_asset:
            continue
        generated_receipt, entry = next(receipts)
        generated_line = generated_receipt.line
        count += 1
        in_use = bool(line.put_into_use)
        next_month = (doc.doc_date.replace(day=1) + timedelta(days=32)).replace(day=1)
        asset = FixedAsset(
            organization_id=organization_id,
            inventory_no=f"MF-{count:05d}",
            name=line.description,
            initial_cost=generated_line.amount,  # fără TVA deductibilă la plătitorul de TVA
            account_id=generated_line.debit_account_id,
            depreciation_account_id=depreciation_account,
            commissioning_date=doc.doc_date if in_use else None,
            depreciation_start=next_month if in_use else None,
            status="in_use" if in_use else "suspended",
            grant_id=generated_line.grant_id,
            budget_line_id=line.budget_line_id,
            document_id=doc.id,
        )
        db.add(asset)
        db.flush()
        line.fixed_asset_id = asset.id
        if entry is not None:
            # analitica pe obiect (fișa MF) pe 121.3 sau 123.5; actul de dare în exploatare o mută din 121.3 în 123.5
            db.add(
                EntryLineAnalytics(
                    entry_line_id=entry.id, entry_date=entry.entry_date, side="D",
                    subconto_type=SubcontoType.fixed_asset, ref_id=asset.id,
                )
            )  # fmt: skip


def _remove_fixed_assets(db: Session, doc: Document) -> None:
    db.execute(
        update(InvoiceLine)
        .where(InvoiceLine.invoice_id == select(Invoice.id).where(Invoice.document_id == doc.id).scalar_subquery())
        .values(fixed_asset_id=None)
        .execution_options(synchronize_session="fetch")
    )
    for asset in db.scalars(select(FixedAsset).where(FixedAsset.document_id == doc.id)):
        db.delete(asset)
    db.flush()


def preview_invoice(db: Session, organization_id: uuid.UUID, document_id: uuid.UUID) -> list[GeneratedLine]:
    """Rândurile Dt/Kt ale facturii: după reguli, cu formulele corectate de mână aplicate (`manual_entries`)."""
    return apply_manual(db, organization_id, db.get(Document, document_id), auto_invoice(db, organization_id, document_id))


def auto_invoice(db: Session, organization_id: uuid.UUID, document_id: uuid.UUID) -> list[GeneratedLine]:
    invoice = _load(db, Invoice, organization_id, document_id)
    doc = db.get(Document, document_id)
    ops = invoice_operations(db, organization_id, doc, invoice)
    return build_lines(
        db, organization_id=organization_id, document_type="invoice", doc_date=doc.doc_date, operations=ops
    )


# ───────────── formulele corectate de mână ─────────────

# subconto-urile legate de cont: la schimbarea contului fără subconto-uri stabilite în plan se scot (211 → 713: fără material)
_ACCOUNT_BOUND = {SubcontoType.item, SubcontoType.fixed_asset}


def line_keys(generated: list[GeneratedLine]) -> list[str]:
    """Cheia fiecărui rând generat: operațiunea + conținutul + al câtelea e (nu poziția, care se mută)."""
    seen: dict[str, int] = {}
    keys = []
    for g in generated:
        base = f"{g.rule.operation}|{g.line.description or ''}"
        seen[base] = seen.get(base, 0) + 1
        keys.append(f"{base}|{seen[base]}")
    return keys


def _codes(db: Session, ids: set) -> dict:
    return dict(db.execute(select(Account.id, Account.code).where(Account.id.in_(ids))).all()) if ids else {}


def auto_of(g: GeneratedLine, code: dict) -> list[str]:
    return [code.get(g.line.debit_account_id, ""), code.get(g.line.credit_account_id, ""), str(Decimal(g.line.amount))]


def manual_status(db: Session, doc: Document, generated: list[GeneratedLine]) -> dict[str, str]:
    """cheie → "manual" (se aplică) / "stale" (rândul automat s-a schimbat de la corectare: nu se mai aplică)."""
    saved = {k: v for k, v in ((doc.manual_entries or {}) if doc else {}).items() if not k.startswith("__")}
    if not saved:
        return {}
    code = _codes(db, {g.line.debit_account_id for g in generated} | {g.line.credit_account_id for g in generated})
    out = {}
    for key, g in zip(line_keys(generated), generated, strict=True):
        if key in saved:
            out[key] = "manual" if saved[key].get("auto") == auto_of(g, code) else "stale"
    for key in saved:
        out.setdefault(key, "stale")
    return out


def _bound(db: Session, account_id: uuid.UUID) -> set | None:
    from app.catalogs.models import AccountAnalytics

    kinds = set(db.scalars(select(AccountAnalytics.subconto_type).where(AccountAnalytics.account_id == account_id)))
    return kinds or None


def apply_manual(db: Session, organization_id: uuid.UUID, doc: Document | None, generated: list[GeneratedLine]) -> list[GeneratedLine]:
    """Aceleași rânduri, în aceeași ordine (fișa MF și registrul TVA se leagă de ele), cu Dt / Kt / conținutul ales
    de mână acolo unde rândul automat a rămas cum era la corectare."""
    status = manual_status(db, doc, generated)
    if not status:
        return generated
    saved = {k: v for k, v in doc.manual_entries.items() if not k.startswith("__")}
    wanted = {c for v in saved.values() for c in (v.get("dt"), v.get("kt")) if c}
    by_code = dict(db.execute(select(Account.code, Account.id).where(Account.organization_id == organization_id,
                                                                     Account.code.in_(wanted))).all())  # fmt: skip
    out = []
    for key, g in zip(line_keys(generated), generated, strict=True):
        if status.get(key) != "manual":
            out.append(g)
            continue
        m = saved[key]
        line = replace(g.line, analytics=list(g.line.analytics))
        for side, field_name, code in (("D", "debit_account_id", m.get("dt")), ("K", "credit_account_id", m.get("kt"))):
            if not code or code not in by_code or by_code[code] == getattr(line, field_name):
                continue
            setattr(line, field_name, by_code[code])
            keep = _bound(db, by_code[code])
            line.analytics = [a for a in line.analytics if a.side != side or
                              (a.subconto_type in keep if keep else a.subconto_type not in _ACCOUNT_BOUND)]  # fmt: skip
        if m.get("text") is not None:
            line.description = m["text"] or None
        out.append(GeneratedLine(line=line, rule=g.rule))
    return out


def save_manual(db: Session, organization_id: uuid.UUID, doc: Document, rows: list[dict] | None) -> None:
    """rows: [{key, dt, kt, text}] — corectările contabilului; None șterge tot (revine la reguli)."""
    if doc.is_posted:
        raise PostingError("Documentul e înregistrat: anulați înregistrarea, apoi corectați formulele")
    if rows is None:
        doc.manual_entries = None
        return
    # (cheile „__…” sunt corectări după înregistrare; un document neînregistrat nu le mai are)
    generated = auto_invoice(db, organization_id, doc.id)
    keys = line_keys(generated)
    code = _codes(db, {g.line.debit_account_id for g in generated} | {g.line.credit_account_id for g in generated})
    invoice = _load(db, Invoice, organization_id, doc.id)
    saved = {}
    for row in rows:
        if row.get("key") not in keys:
            raise PostingError("Rândul corectat nu mai există (factura s-a schimbat): reîncărcați")
        g = generated[keys.index(row["key"])]
        auto = auto_of(g, code)
        dt, kt = (row.get("dt") or "").strip(), (row.get("kt") or "").strip()
        for c in (dt, kt):
            if c and not db.scalar(select(Account.id).where(Account.organization_id == organization_id, Account.code == c)):
                raise PostingError(f"Contul {c} nu există în planul de conturi al organizației")
        if g.rule.operation == "fixed_asset_receipt" and dt and dt != auto[0]:
            src = next((ln for ln in invoice.lines if ln.line_kind == LineKind.fixed_asset and ln.description == g.line.description), None)
            if src is not None and not src.put_into_use and not dt.startswith("121"):
                raise PostingError("Mijlocul fix nedat în exploatare stă în 121 (investiții); ca să intre direct în "
                                   f"{dt}, bifați pe rând „dat în exploatare acum”")
            if src is not None and src.put_into_use and dt.startswith("121"):
                raise PostingError("Rândul e bifat „dat în exploatare acum”: debifați-l ca mijlocul fix să stea în 121")
        text_ = row.get("text")
        if (dt or auto[0]) == auto[0] and (kt or auto[1]) == auto[1] and (text_ is None or text_ == (g.line.description or "")):
            continue  # nimic schimbat pe rând
        saved[row["key"]] = {"auto": auto, "dt": dt or auto[0], "kt": kt or auto[1], "text": text_}
    doc.manual_entries = saved or None


def post_invoice(
    db: Session, organization_id: uuid.UUID, document_id: uuid.UUID, user_id: uuid.UUID | None
) -> list[EntryLine]:
    generated = preview_invoice(db, organization_id, document_id)
    invoice = _load(db, Invoice, organization_id, document_id)
    doc = db.get(Document, document_id)
    manual = {k for k, v in manual_status(db, doc, auto_invoice(db, organization_id, document_id)).items() if v == "manual"}
    keys = line_keys(generated)
    entries = post_document(
        db,
        organization_id=organization_id,
        document_id=document_id,
        lines=[g.line for g in generated],
        user_id=user_id,
        rule_refs=[(f"{g.rule.id} ({g.rule.source_ref})" if g.rule.id else g.rule.source_ref) + (" — corectat manual" if k in manual else "")
                   for k, g in zip(keys, generated, strict=True)],
    )
    _remove_fixed_assets(db, doc)  # la reînregistrare fișele se refac
    _create_fixed_assets(db, organization_id, doc, invoice, generated, entries)
    rows = _register_rows(db, organization_id, doc, invoice)
    if rows:  # TVA deductibilă în registrul TVA (TVA12, anexa achizițiilor)
        from app.l2.vat_register import replace_register

        replace_register(db, organization_id, user_id, doc, f"{invoice.series or ''}{doc.doc_number or ''}", rows)
    return entries


def unpost_invoice(db: Session, organization_id: uuid.UUID, document_id: uuid.UUID, user_id: uuid.UUID | None) -> None:
    from app.l2.vat_register import clear_register

    clear_register(db, organization_id, db.get(Document, document_id))
    unpost_document(db, organization_id=organization_id, document_id=document_id, user_id=user_id)
    _remove_fixed_assets(db, db.get(Document, document_id))


# ───────────────────────── ordinul de plată ─────────────────────────


def _mdl(amount: Decimal, currency: str | None, rate: Decimal | None) -> tuple[Decimal, Decimal | None]:
    if not currency or currency == BASE_CURRENCY:
        return amount, None
    if not rate:
        raise PostingError(f"Plata în {currency}: lipsește cursul BNM")
    return (amount * rate).quantize(CENT, rounding=ROUND_HALF_UP), amount


def payment_operations(
    db: Session, organization_id: uuid.UUID, doc: Document, order: PaymentOrder
) -> tuple[str, list[OperationInput]]:
    if doc.total_amount is None or doc.total_amount <= 0:
        raise PostingError("Ordinul de plată nu are sumă")
    bank = db.get(BankAccount, order.bank_account_id) if order.bank_account_id else None
    if bank is None or bank.organization_id != organization_id:
        raise PostingError("Alegeți contul bancar al organizației")
    if order.kind == "grouped_tax":
        return "payment_order", grouped_tax_operations(doc, order, bank)
    amount, currency_amount = _mdl(doc.total_amount, doc.currency, order.exchange_rate)
    counterparty = doc.counterparty_id
    if counterparty is None and order.invoice_id:
        counterparty = db.scalar(
            select(Document.counterparty_id)
            .join(Invoice, Invoice.document_id == Document.id)
            .where(Invoice.id == order.invoice_id)
        )
    grant_id = bank.grant_id or next((ln.grant_id for ln in order.lines if ln.grant_id), None)
    common = dict(
        amount=amount,
        currency=doc.currency if currency_amount is not None else None,
        currency_amount=currency_amount,
        grant_id=grant_id,
        description=order.purpose,
    )

    if order.direction == PaymentDirection.outgoing:
        analytics = (
            [AnalyticsInput(side="D", subconto_type=SubcontoType.counterparty, ref_id=counterparty)]
            if counterparty
            else []
        ) + [AnalyticsInput(side="K", subconto_type=SubcontoType.bank_account, ref_id=bank.id)]
        return "payment_order", [
            OperationInput(
                operation="supplier_payment", analytics=analytics, credit_account_id=bank.account_id, **common
            )
        ]

    # încasare: deocamdată tranșa grantului (alte încasări vin cu documentele lor)
    if grant_id is None:
        raise PostingError(
            "Încasarea fără grant nu are încă regulă; indicați grantul (cont bancar dedicat sau rândul plății)"
        )
    return "grant_income", [OperationInput(operation="tranche_received", debit_account_id=bank.account_id, **common,
                                           analytics=[AnalyticsInput(side="D", subconto_type=SubcontoType.bank_account,
                                                                     ref_id=bank.id)])]


def grouped_tax_operations(doc: Document, order: PaymentOrder, bank: BankAccount) -> list[OperationInput]:
    """Plata cumulată (docs/09 §3): un singur ordin, dar înregistrarea stinge datoria
    fiecărei persoane pe fiecare grant (un rând Dt 533/534/531 — Kt 242 pe rândul plății)."""
    if order.tax_kind not in ("income_tax", "cnas", "cnam", "net_salary"):
        raise PostingError("Plata cumulată: alegeți obligația (impozit pe venit, CNAS, CNAM sau salariu net)")
    if not order.lines:
        raise PostingError("Plata cumulată nu are rânduri pe persoane")
    if doc.currency and doc.currency != BASE_CURRENCY:
        raise PostingError("Plata cumulată se face în MDL")
    total = sum((ln.amount for ln in order.lines), Decimal(0))
    if total != doc.total_amount:
        raise PostingError(f"Suma ordinului ({doc.total_amount}) ≠ suma rândurilor pe persoane ({total})")
    return [
        OperationInput(
            operation="tax_payment",
            amount=ln.amount,
            attributes={"tax_kind": order.tax_kind},
            grant_id=ln.grant_id,
            credit_account_id=bank.account_id,
            description=order.purpose,
            analytics=(
                [AnalyticsInput(side="D", subconto_type=SubcontoType.person, ref_id=ln.person_id)]
                if ln.person_id
                else []
            ) + [AnalyticsInput(side="K", subconto_type=SubcontoType.bank_account, ref_id=bank.id)],
        )
        for ln in order.lines
    ]


@dataclass
class _ChosenRule:
    """Rândul fără regulă din `posting_rules` (contul ales de contabil sau regula operațiunii de trezorerie)."""

    source_ref: str
    id: uuid.UUID | None = None


def order_kind(order: PaymentOrder) -> str:
    return "bank_payment" if order.direction == PaymentDirection.outgoing else "bank_receipt"


def _operation_lines(db: Session, organization_id: uuid.UUID, doc: Document, order: PaymentOrder) -> list:
    """Ordinul / rândul extrasului cu tipul operațiunii: aceleași reguli ca „Plăți din cont” / „Încasări pe cont”."""
    from app.treasury.models import TreasuryDoc
    from app.treasury.service import OPS, _Ctx, _money_rows

    kind = order_kind(order)
    if order.operation not in OPS[kind]:
        raise PostingError("Tipul operațiunii nu se potrivește cu plata / încasarea")
    td = TreasuryDoc(kind=kind, operation=order.operation, bank_account_id=order.bank_account_id,
                     person_id=order.person_id, account_id=order.account_id, exchange_rate=order.exchange_rate,
                     grant_id=next((ln.grant_id for ln in order.lines if ln.grant_id), None), purpose=order.purpose)
    rows = _money_rows(_Ctx(db, organization_id, doc, td))
    return [GeneratedLine(line=r.line, rule=_ChosenRule(r.source_ref)) for r in rows]


def preview_payment(db: Session, organization_id: uuid.UUID, document_id: uuid.UUID) -> list[GeneratedLine]:
    order = _load(db, PaymentOrder, organization_id, document_id)
    doc = db.get(Document, document_id)
    if order.operation and order.kind != "grouped_tax":
        return _operation_lines(db, organization_id, doc, order)
    document_type, ops = payment_operations(db, organization_id, doc, order)
    return build_lines(
        db, organization_id=organization_id, document_type=document_type, doc_date=doc.doc_date, operations=ops
    )


def post_payment(
    db: Session, organization_id: uuid.UUID, document_id: uuid.UUID, user_id: uuid.UUID | None
) -> list[EntryLine]:
    generated = preview_payment(db, organization_id, document_id)
    return post_document(
        db,
        organization_id=organization_id,
        document_id=document_id,
        lines=[g.line for g in generated],
        user_id=user_id,
        rule_refs=[f"{g.rule.id} ({g.rule.source_ref})" if g.rule.id else g.rule.source_ref for g in generated],
    )
