"""Contabilizarea fiscală a TVA (1C 10.2): facturi fiscale primite / emise, avansuri, livrări impozabile și
neimpozabile (proporția), operațiuni de reglementare și pregătirea declarației.

Conturi (planul oficial, Ordin 119/2013): 534.4 „Datorii privind TVA” (colectată în Kt, dedusă în Dt),
221 creanțe comerciale, 521 datorii comerciale, 523 avansuri primite, 224 avansuri acordate. TVA nedeductibilă
(proporția) se trece pe cheltuieli: Setări `acc_vat_nondeductible` (implicit 713).

Tipuri de factură: `regular` (livrare/achiziție impozabilă; cota 0% = cu drept de deducere), `exempt`
(neimpozabilă fără drept de deducere), `advance` (avans primit/acordat: suma include TVA, TVA = suma·cota/(100+cota)),
`advance_applied` (stingerea avansului la livrare: storno TVA de pe avans).
"""

import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.l6.models import VatInvoice, VatSettlement
from app.l6.service import CENT, LineSpec, line_inputs, new_document, setting_account, check_counterparty
from app.month_close.depreciation import month_bounds
from app.posting.engine import PostingError, post_document, unpost_document

VAT_ACCOUNT = "534.4"
DIRECTIONS = ("received", "issued")
KINDS = ("regular", "exempt", "advance", "advance_applied")


def in_period(start: date, end: date):
    """Factura aparține declarației lunii [start, end]: `tax_period` (dacă e indicată) sau data eliberării."""
    return or_(
        and_(VatInvoice.tax_period.is_(None), VatInvoice.issue_date.between(start, end)),
        VatInvoice.tax_period == start,
    )


def normalize_period(value: date | None) -> date | None:
    return value.replace(day=1) if value else None


def vat_from_gross(gross: Decimal, rate: Decimal) -> Decimal:
    return (gross * rate / (100 + rate)).quantize(CENT, ROUND_HALF_UP)


def vat_of_base(base: Decimal, rate: Decimal) -> Decimal:
    return (base * rate / 100).quantize(CENT, ROUND_HALF_UP)


def compute_vat(kind: str, base: Decimal, rate: Decimal) -> Decimal:
    if kind == "exempt":
        return Decimal(0)
    return vat_from_gross(base, rate) if kind in ("advance", "advance_applied") else vat_of_base(base, rate)


def validate(direction: str, kind: str) -> None:
    if direction not in DIRECTIONS:
        raise PostingError("Direcția facturii: received sau issued")
    if kind not in KINDS:
        raise PostingError("Tipul facturii: " + ", ".join(KINDS))


def post_invoice(
    db: Session, organization_id: uuid.UUID, user_id: uuid.UUID | None, invoice: VatInvoice, accounting: bool
) -> VatInvoice:
    """Înregistrează factura în registru; cu `accounting` generează și Dt/Kt al TVA (altfel TVA e deja
    în documentul sursă — factura primită / vânzarea)."""
    if invoice.status == "posted":
        raise PostingError("Factura fiscală este deja înregistrată")
    if invoice.status == "cancelled":
        raise PostingError("Factura fiscală este anulată")
    validate(invoice.direction, invoice.kind)
    invoice.vat_amount = compute_vat(invoice.kind, Decimal(invoice.base), Decimal(invoice.vat_rate))
    if accounting and invoice.vat_amount > 0:
        d, k = {
            ("issued", "regular"): ("221", VAT_ACCOUNT),
            ("received", "regular"): (VAT_ACCOUNT, "521"),
            ("issued", "advance"): ("523", VAT_ACCOUNT),
            ("received", "advance"): (VAT_ACCOUNT, "224"),
            ("issued", "advance_applied"): (VAT_ACCOUNT, "523"),
            ("received", "advance_applied"): ("224", VAT_ACCOUNT),
        }[(invoice.direction, invoice.kind)]
        label = f"Factura fiscală {invoice.series or ''}{invoice.number} ({invoice.direction}/{invoice.kind})"
        specs = [LineSpec(debit=d, credit=k, amount=invoice.vat_amount, description=label, counterparty_id=invoice.counterparty_id)]
        doc = new_document(db, organization_id, f"TVA-{invoice.number}", invoice.issue_date, user_id, invoice.counterparty_id, invoice.vat_amount)
        post_document(db, organization_id=organization_id, document_id=doc.id,
                      lines=line_inputs(db, organization_id, specs, invoice.issue_date), user_id=user_id, rule_refs=["l6.vat_invoice"])  # fmt: skip
        invoice.document_id = doc.id
    invoice.status = "posted"
    db.flush()
    return invoice


def cancel_invoice(db: Session, organization_id: uuid.UUID, user_id: uuid.UUID | None, invoice: VatInvoice) -> VatInvoice:
    if invoice.status == "cancelled":
        raise PostingError("Factura fiscală este deja anulată")
    period = invoice.tax_period or invoice.issue_date
    settled = db.scalar(select(VatSettlement.id).where(
        VatSettlement.organization_id == organization_id, VatSettlement.year == period.year,
        VatSettlement.month == period.month, VatSettlement.status == "closed"))  # fmt: skip
    if invoice.status == "posted" and settled:
        raise PostingError("Luna are reglementarea TVA închisă: anulați-o întâi")
    if invoice.document_id:
        unpost_document(db, organization_id=organization_id, document_id=invoice.document_id, user_id=user_id)
    invoice.status = "cancelled"
    db.flush()
    return invoice


def prepare(db: Session, organization_id: uuid.UUID, year: int, month: int) -> dict:
    """Pregătirea raportării TVA (1C 10.2.6): sume din registrul facturilor fiscale înregistrate + proporția."""
    start, end = month_bounds(year, month)
    rows = list(db.scalars(select(VatInvoice).where(
        VatInvoice.organization_id == organization_id, VatInvoice.status == "posted", in_period(start, end))))  # fmt: skip
    z = Decimal(0)
    collected = deductible = taxable = exempt = common_input = z
    for r in rows:
        sign = -1 if r.kind == "advance_applied" else 1
        vat = Decimal(r.vat_amount) * sign
        if r.direction == "issued":
            collected += vat
            if r.kind == "regular":
                taxable += Decimal(r.base)
            elif r.kind == "exempt":
                exempt += Decimal(r.base)
        else:
            deductible += vat
            if r.kind == "regular" and r.common_use:
                common_input += Decimal(r.vat_amount)
    total_sales = taxable + exempt
    ratio = (taxable / total_sales) if exempt > 0 and total_sales > 0 else Decimal(1)
    nondeductible = (common_input * (1 - ratio)).quantize(CENT, ROUND_HALF_UP) if ratio < 1 else z
    previous = db.scalar(select(VatSettlement).where(
        VatSettlement.organization_id == organization_id, VatSettlement.status == "closed",
        (VatSettlement.year * 12 + VatSettlement.month) < (year * 12 + month)
    ).order_by(VatSettlement.year.desc(), VatSettlement.month.desc()).limit(1))  # fmt: skip
    carry_in = Decimal(previous.snapshot.get("carry_out", "0")) if previous else z
    effective_deductible = deductible - nondeductible
    balance = collected - effective_deductible - carry_in
    return {
        "year": year, "month": month, "invoices": len(rows),
        "collected": str(collected), "deductible": str(deductible), "nondeductible": str(nondeductible),
        "taxable_sales": str(taxable), "exempt_sales": str(exempt), "ratio": str(ratio.quantize(Decimal("0.0001"))),
        "carry_in": str(carry_in), "payable": str(max(balance, z)), "carry_out": str(max(-balance, z)),
    }


def close_settlement(db: Session, organization_id: uuid.UUID, user_id: uuid.UUID | None, year: int, month: int) -> VatSettlement:
    """Operațiunea de reglementare: trece TVA nedeductibilă (proporția) pe cheltuieli și fixează cifrele lunii."""
    start, end = month_bounds(year, month)
    if db.scalar(select(VatSettlement.id).where(VatSettlement.organization_id == organization_id,
                 VatSettlement.year == year, VatSettlement.month == month)):  # fmt: skip
        raise PostingError("Reglementarea TVA pentru această lună este deja închisă")
    drafts = db.scalar(select(VatInvoice.id).where(VatInvoice.organization_id == organization_id,
                       VatInvoice.status == "draft", in_period(start, end)).limit(1))  # fmt: skip
    if drafts:
        raise PostingError("Există facturi fiscale neînregistrate în această lună")
    snapshot = prepare(db, organization_id, year, month)
    document_id = None
    nondeductible = Decimal(snapshot["nondeductible"])
    if nondeductible > 0:
        expense = setting_account(db, organization_id, end, "acc_vat_nondeductible", "713")
        specs = [LineSpec(debit=expense, credit=VAT_ACCOUNT, amount=nondeductible,
                          description=f"TVA nedeductibilă (proporția {snapshot['ratio']}), {month:02d}.{year}")]  # fmt: skip
        doc = new_document(db, organization_id, f"TVA-REG-{year}-{month:02d}", end, user_id, None, nondeductible)
        post_document(db, organization_id=organization_id, document_id=doc.id,
                      lines=line_inputs(db, organization_id, specs, end), user_id=user_id, rule_refs=["l6.vat_settlement"])  # fmt: skip
        document_id = doc.id
    settlement = VatSettlement(organization_id=organization_id, year=year, month=month, document_id=document_id,
                               status="closed", snapshot=snapshot, created_by=user_id)  # fmt: skip
    db.add(settlement)
    db.flush()
    return settlement


def reopen_settlement(db: Session, organization_id: uuid.UUID, user_id: uuid.UUID | None, year: int, month: int) -> None:
    settlement = db.scalar(select(VatSettlement).where(VatSettlement.organization_id == organization_id,
                           VatSettlement.year == year, VatSettlement.month == month))  # fmt: skip
    if settlement is None:
        raise PostingError("Reglementarea TVA a lunii nu este închisă")
    later = db.scalar(select(VatSettlement.id).where(VatSettlement.organization_id == organization_id,
                      (VatSettlement.year * 12 + VatSettlement.month) > (year * 12 + month)).limit(1))  # fmt: skip
    if later:
        raise PostingError("Există reglementări ale lunilor următoare: anulați-le întâi")
    if settlement.document_id:
        unpost_document(db, organization_id=organization_id, document_id=settlement.document_id, user_id=user_id)
    db.delete(settlement)
    db.flush()


def vat_invoice_check(db: Session, organization_id: uuid.UUID, counterparty_id: uuid.UUID | None) -> None:
    check_counterparty(db, organization_id, counterparty_id)
