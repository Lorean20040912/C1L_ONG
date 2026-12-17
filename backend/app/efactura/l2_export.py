"""e-Factura emisă pentru documentele L2 de vânzare (lotul L2b): prestări către mai multe contrapartide
(câte un XML pe client) și ajustări ale comercializării (381 pentru reducere, 383 pentru majorare).

Aceleași verificări ca la facturile emise (`sales_invoice_problems`); transportul către SFS rămâne extern."""

import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.catalogs.models import Counterparty
from app.documents.models import Document
from app.efactura.models import EfacturaMessage
from app.efactura.service import EfacturaError, _sub
from app.l2.models import L2Document, L2DocumentLine
from app.sales.models import SalesInvoice
from app.workspaces.models import Organization
import xml.etree.ElementTree as ET

from app.efactura.service import NS

EXPORT_KINDS = ("multi_service_sale", "sales_adjustment")
TAX_CATEGORY = {"taxable": "S", "zero": "Z", "exempt": "E"}


def is_l2_sale(db: Session, organization_id: uuid.UUID, document_id: uuid.UUID) -> bool:
    return db.scalar(select(L2Document.id).where(L2Document.organization_id == organization_id,
                                                 L2Document.document_id == document_id,
                                                 L2Document.kind.in_(EXPORT_KINDS))) is not None


def _groups(l2: L2Document, doc: Document) -> list[tuple[uuid.UUID | None, list[L2DocumentLine]]]:
    """Rândurile grupate pe client (în ordinea apariției); ajustarea are un singur client, cel din antet."""
    if l2.kind == "sales_adjustment":
        return [(doc.counterparty_id, list(l2.lines))]
    out: dict[uuid.UUID | None, list[L2DocumentLine]] = {}
    for ln in l2.lines:
        out.setdefault(ln.counterparty_id, []).append(ln)
    return list(out.items())


def l2_sale_problems(db: Session, organization_id: uuid.UUID, document_id: uuid.UUID) -> list[str]:
    doc = db.scalar(select(Document).where(Document.id == document_id, Document.organization_id == organization_id))
    l2 = db.scalar(select(L2Document).where(L2Document.document_id == document_id, L2Document.organization_id == organization_id,
                                            L2Document.kind.in_(EXPORT_KINDS))) if doc else None
    if doc is None or l2 is None:
        return ["Documentul de vânzare nu a fost găsit"]
    out: list[str] = []
    if not doc.is_posted:
        out.append("Documentul nu este înregistrat")
    org = db.get(Organization, organization_id)
    if org is None or not org.idno:
        out.append("Organizația nu are IDNO")
    if any(Decimal(ln.vat_rate or 0) > 0 for ln in l2.lines) and not (org and org.vat_code):
        out.append("Documentul are TVA, dar organizația nu are cod TVA")
    if l2.kind == "sales_adjustment":
        signs = {Decimal(ln.amount) > 0 for ln in l2.lines}
        if len(signs) > 1:
            out.append("Ajustarea are rânduri cu semne diferite; împărțiți-o în două documente (reducere / majorare)")
    for cp_id, _ in _groups(l2, doc):
        cp = db.get(Counterparty, cp_id) if cp_id else None
        if cp is None or cp.organization_id != organization_id or not (cp.idno or "").strip():
            out.append(f"Clientul „{cp.name if cp else 'nealeș'}” nu are IDNO")
    return out


def _base_number(db: Session, l2: L2Document) -> str | None:
    """Numărul facturii de bază pentru ajustare (factură emisă sau alt document)."""
    if not l2.related_document_id:
        return None
    si = db.scalar(select(SalesInvoice).where(SalesInvoice.document_id == l2.related_document_id))
    if si is not None:
        return f"{si.series}{si.number}"
    rel = db.get(Document, l2.related_document_id)
    return rel.doc_number if rel else None


def export_l2_sale(db: Session, *, organization_id: uuid.UUID, user_id: uuid.UUID, document_id: uuid.UUID) -> list[EfacturaMessage]:
    problems = l2_sale_problems(db, organization_id, document_id)
    if problems:
        raise EfacturaError("; ".join(problems))
    doc = db.get(Document, document_id)
    l2 = db.scalar(select(L2Document).where(L2Document.document_id == document_id))
    org = db.get(Organization, organization_id)
    assert doc is not None and l2 is not None and org is not None
    cur = doc.currency or "MDL"
    groups = _groups(l2, doc)
    negative = l2.kind == "sales_adjustment" and all(Decimal(ln.amount) < 0 for ln in l2.lines)
    code = "380" if l2.kind == "multi_service_sale" else ("381" if negative else "383")
    sign = Decimal(-1) if negative else Decimal(1)
    messages: list[EfacturaMessage] = []
    for idx, (cp_id, lines) in enumerate(groups, start=1):
        customer = db.get(Counterparty, cp_id)
        assert customer is not None
        number = doc.doc_number if len(groups) == 1 else f"{doc.doc_number}/{idx}"
        efactura_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"efactura:{organization_id}:{document_id}:{cp_id}"))
        root = ET.Element(f"{{{NS['inv']}}}Invoice")
        _sub(root, "cbc:ID", number)
        _sub(root, "cbc:UUID", efactura_id)
        _sub(root, "cbc:IssueDate", doc.doc_date.isoformat())
        _sub(root, "cbc:InvoiceTypeCode", code)
        _sub(root, "cbc:DocumentCurrencyCode", cur)
        base = _base_number(db, l2) if l2.kind == "sales_adjustment" else None
        if base:
            _sub(_sub(_sub(root, "cac:BillingReference"), "cac:InvoiceDocumentReference"), "cbc:ID", base)
        for tag, name, idno, vat in (("cac:AccountingSupplierParty", org.name, org.idno, org.vat_code),
                                     ("cac:AccountingCustomerParty", customer.name, customer.idno, customer.vat_code)):
            party = _sub(_sub(root, tag), "cac:Party")
            if vat:
                _sub(_sub(party, "cac:PartyTaxScheme"), "cbc:CompanyID", vat)
            legal = _sub(party, "cac:PartyLegalEntity")
            _sub(legal, "cbc:RegistrationName", name)
            if idno:
                _sub(legal, "cbc:CompanyID", idno)
        net = tax = Decimal(0)
        for i, ln in enumerate(lines, start=1):
            amount = Decimal(ln.amount) * sign
            vat = (amount * Decimal(ln.vat_rate or 0) / 100).quantize(Decimal("0.01"))
            line = _sub(root, "cac:InvoiceLine")
            _sub(line, "cbc:ID", str(i))
            if ln.quantity is not None:
                _sub(line, "cbc:InvoicedQuantity", str(ln.quantity), **({"unitCode": ln.unit} if ln.unit else {}))
            _sub(line, "cbc:LineExtensionAmount", str(amount), currencyID=cur)
            item = _sub(line, "cac:Item")
            _sub(item, "cbc:Name", ln.description)
            cat = _sub(item, "cac:ClassifiedTaxCategory")
            _sub(cat, "cbc:ID", TAX_CATEGORY.get(ln.vat_regime, "S"))
            _sub(cat, "cbc:Percent", str(ln.vat_rate))
            if ln.vat_regime == "exempt":
                _sub(cat, "cbc:TaxExemptionReason", "Livrare fără drept de deducere")
            net += amount
            tax += vat
        _sub(_sub(root, "cac:TaxTotal"), "cbc:TaxAmount", str(tax), currencyID=cur)
        totals = _sub(root, "cac:LegalMonetaryTotal")
        _sub(totals, "cbc:LineExtensionAmount", str(net))
        _sub(totals, "cbc:TaxExclusiveAmount", str(net))
        _sub(totals, "cbc:PayableAmount", str(net + tax))
        xml = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")
        msg = db.scalar(select(EfacturaMessage).where(EfacturaMessage.organization_id == organization_id,
                                                      EfacturaMessage.efactura_id == efactura_id))
        if msg is None:
            msg = EfacturaMessage(organization_id=organization_id, direction="sent", efactura_id=efactura_id, status="draft",
                                  document_id=doc.id, counterparty_id=cp_id)
            db.add(msg)
        elif msg.status not in (None, "draft", "rejected"):
            raise EfacturaError("Factura a fost deja trimisă; XML-ul nu se mai regenerează")
        msg.payload_xml, msg.status = xml, "draft"
        messages.append(msg)
    write_audit(db, action="export_efactura", entity="documents", entity_id=doc.id, organization_id=organization_id, user_id=user_id,
                new_values={"kind": l2.kind, "messages": len(messages)})
    db.flush()
    return messages
