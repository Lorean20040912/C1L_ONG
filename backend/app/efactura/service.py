"""e-Factura: import / export XML (UBL 2.1, subset) legat de modulul facturi.

Importul creează o *Factură primită* nerezolvată (nu se înregistrează automat) și mesajul e-Factura
asociat; exportul generează XML-ul facturii și mesajul „draft”. Transportul către SFS
(descărcare / trimitere automată, semnare) e un adaptor separat, încă neimplementat."""

import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.catalogs.models import Counterparty
from app.core.enums import DocumentType
from app.documents.duplicates import duplicate_invoice, duplicate_message
from app.documents.models import Document, Invoice, InvoiceLine
from app.efactura.models import EfacturaMessage
from app.onec_import.service import ImportFormatError, parse_xml

NS = {
    "inv": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
}
for _p, _u in NS.items():
    ET.register_namespace("" if _p == "inv" else _p, _u)

# tranziții permise ale statutului unui mesaj trimis
TRANSITIONS = {
    "draft": {"sent"},
    "sent": {"signed", "accepted", "rejected"},
    "signed": {"accepted", "rejected"},
    "rejected": {"draft"},
    "accepted": set(),
}
STATUSES = ("draft", "sent", "signed", "accepted", "rejected")
CENT = Decimal("0.01")


class EfacturaError(ValueError):
    """XML-ul / starea nu permit operația; mesajul e pentru utilizator."""


@dataclass
class ParsedLine:
    description: str
    quantity: Decimal | None
    unit: str | None
    unit_price: Decimal | None
    vat_rate: Decimal | None
    amount: Decimal
    net: Decimal | None = None  # fără TVA (formatul SIA îl are separat)


@dataclass
class ParsedInvoice:
    efactura_id: str
    number: str
    issue_date: date
    currency: str | None
    supplier_name: str
    supplier_idno: str | None
    supplier_vat: str | None
    lines: list[ParsedLine] = field(default_factory=list)


def _text(node: ET.Element | None, path: str) -> str | None:
    found = node.find(path, NS) if node is not None else None
    return found.text.strip() if found is not None and found.text and found.text.strip() else None


def _num(value: str | None, where: str, *, required: bool = True) -> Decimal | None:
    if value is not None and value.strip() in ("-", "–", "—"):
        value = None
    if value is None:
        if required:
            raise EfacturaError(f"Lipsește {where}")
        return None
    try:
        out = Decimal(value)
    except InvalidOperation:
        raise EfacturaError(f"{where}: număr invalid „{value}”") from None
    if not out.is_finite():
        raise EfacturaError(f"{where}: număr invalid „{value}”")
    return out


def parse_invoice(text: str) -> ParsedInvoice:
    try:
        root = parse_xml(text)
    except ImportFormatError as exc:
        raise EfacturaError(str(exc)) from None
    if root.tag != f"{{{NS['inv']}}}Invoice":
        raise EfacturaError("Rădăcina trebuie să fie <Invoice> (UBL 2.1)")
    number = _text(root, "cbc:ID")
    issued = _text(root, "cbc:IssueDate")
    if not number or not issued:
        raise EfacturaError("Factura nu are număr (cbc:ID) sau dată (cbc:IssueDate)")
    try:
        issue_date = date.fromisoformat(issued)
    except ValueError:
        raise EfacturaError(f"Data „{issued}” trebuie să fie AAAA-LL-ZZ") from None
    party = root.find("cac:AccountingSupplierParty/cac:Party", NS)
    name = _text(party, "cac:PartyLegalEntity/cbc:RegistrationName") or _text(party, "cac:PartyName/cbc:Name")
    if not name:
        raise EfacturaError("Lipsește furnizorul (cac:AccountingSupplierParty)")
    idno = _text(party, "cac:PartyLegalEntity/cbc:CompanyID")
    if idno and len(idno) > 13:
        raise EfacturaError("IDNO-ul furnizorului depășește 13 caractere")
    parsed = ParsedInvoice(
        efactura_id=_text(root, "cbc:UUID") or f"{idno or name}:{number}",
        number=number,
        issue_date=issue_date,
        currency=_text(root, "cbc:DocumentCurrencyCode"),
        supplier_name=name,
        supplier_idno=idno,
        supplier_vat=_text(party, "cac:PartyTaxScheme/cbc:CompanyID"),
    )
    for i, ln in enumerate(root.findall("cac:InvoiceLine", NS), start=1):
        where = f"Rândul {i}"
        amount = _num(_text(ln, "cbc:LineExtensionAmount"), f"{where}: LineExtensionAmount")
        assert amount is not None
        if amount <= 0:
            raise EfacturaError(f"{where}: suma trebuie să fie pozitivă")
        qty_node = ln.find("cbc:InvoicedQuantity", NS)
        parsed.lines.append(
            ParsedLine(
                description=_text(ln, "cac:Item/cbc:Name") or _text(ln, "cbc:Note") or f"Rândul {i}",
                quantity=_num(qty_node.text.strip() if qty_node is not None and qty_node.text else None,
                              f"{where}: cantitatea", required=False),  # fmt: skip
                unit=qty_node.get("unitCode") if qty_node is not None else None,
                unit_price=_num(_text(ln, "cac:Price/cbc:PriceAmount"), f"{where}: prețul", required=False),
                vat_rate=_num(_text(ln, "cac:Item/cac:ClassifiedTaxCategory/cbc:Percent"), f"{where}: TVA", required=False),
                amount=amount.quantize(CENT),
            )
        )
    if not parsed.lines:
        raise EfacturaError("Factura nu are rânduri (cac:InvoiceLine)")
    return parsed


def parse_any(text: str, seria: str | None = None, number: str | None = None) -> ParsedInvoice:
    """UBL 2.1 sau formatul SIA e-Factura (`<Documents><Document>…`, cel descărcat prin API)."""
    from app.efactura import sfs

    if not sfs.is_sfs(text):
        return parse_invoice(text)
    try:
        docs = sfs.parse(text, seria, number)
    except sfs.SfsFormatError as exc:
        raise EfacturaError(str(exc)) from None
    if len(docs) != 1:
        raise EfacturaError("Se importă câte o factură; fișierul are mai multe <Document>")
    d = docs[0]
    full = f"{d.seria or ''}{d.number or ''}"
    if not full:
        raise EfacturaError("Factura nu are serie și număr (vin din SIA e-Factura)")
    if d.supplier_idno and len(d.supplier_idno) > 13:
        raise EfacturaError("IDNO-ul furnizorului depășește 13 caractere")
    parsed = ParsedInvoice(
        efactura_id=f"{d.supplier_idno or ''}:{full}", number=full, issue_date=d.delivery_date or date.today(),
        currency="MDL", supplier_name=d.supplier_name or f"Furnizor IDNO {d.supplier_idno}",
        supplier_idno=d.supplier_idno, supplier_vat=None,
    )  # fmt: skip
    parsed.lines = [ParsedLine(description=r.name, quantity=r.quantity, unit=r.unit, unit_price=r.unit_price,
                               vat_rate=r.vat_rate, amount=r.total, net=r.net) for r in d.rows]  # fmt: skip
    return parsed


def import_invoice(db: Session, *, organization_id: uuid.UUID, user_id: uuid.UUID, text: str,
                   seria: str | None = None, number: str | None = None, group: str = "lines",
                   kinds: dict | None = None) -> tuple[Document, EfacturaMessage]:  # fmt: skip
    """Factură primită din e-Factura (UBL sau formatul SIA). Același `efactura_id` nu se importă de două ori.
    Rândurile primesc felul (MF / OMVSD / materiale / mărfuri / servicii) ca la scanare; `kinds` = felul ales de contabil
    pe rând (indice → fel), `group` = pe poziții / pe cotă TVA / pe fel și cotă TVA."""
    p = parse_any(text, seria, number)
    if db.scalar(select(EfacturaMessage.id).where(EfacturaMessage.organization_id == organization_id,
                                                    EfacturaMessage.efactura_id == p.efactura_id)) is not None:  # fmt: skip
        raise EfacturaError(f"Factura {p.efactura_id} a fost deja importată")
    cp = None
    if p.supplier_idno:
        cp = db.scalar(select(Counterparty).where(Counterparty.organization_id == organization_id,
                                                  Counterparty.idno == p.supplier_idno))  # fmt: skip
    if cp is None:
        cp = Counterparty(organization_id=organization_id, name=p.supplier_name, idno=p.supplier_idno, vat_code=p.supplier_vat)
        db.add(cp)
        db.flush()
    dup = duplicate_invoice(db, organization_id=organization_id, counterparty_id=cp.id, doc_number=p.number, doc_date=p.issue_date,
                           total=sum((ln.amount for ln in p.lines), Decimal(0)))  # fmt: skip
    if dup is not None:
        raise EfacturaError(duplicate_message(db, dup, p.number, p.issue_date))
    # seria în câmpul ei, numărul fără serie (ca la introducerea manuală și la scanare)
    series = seria if seria and (p.number or "").upper().startswith(seria.upper()) else None
    number_only = (p.number or "")[len(series):] if series else p.number
    doc = Document(organization_id=organization_id, type=DocumentType.invoice, doc_number=number_only, doc_date=p.issue_date,
                   counterparty_id=cp.id, total_amount=sum((ln.amount for ln in p.lines), Decimal(0)),
                   currency=p.currency, uploaded_by=user_id)  # fmt: skip
    db.add(doc)
    db.flush()
    invoice = Invoice(document_id=doc.id, e_invoice_id=p.efactura_id, series=series)
    invoice.lines = plan_lines(db, organization_id, cp.id, p, issue=p.issue_date, group=group, kinds=kinds)
    doc.total_amount = sum((ln.amount for ln in invoice.lines), Decimal(0))
    db.add(invoice)
    msg = EfacturaMessage(organization_id=organization_id, direction="received", efactura_id=p.efactura_id,
                          status="accepted", payload_xml=text, document_id=doc.id, synced_at=datetime.now())  # fmt: skip
    db.add(msg)
    db.flush()
    write_audit(db, action="import_efactura", entity="documents", entity_id=doc.id, organization_id=organization_id,
                user_id=user_id, new_values={"efactura_id": p.efactura_id})  # fmt: skip
    from app.autopost.service import apply_rules  # contul rândurilor după regula furnizorului, cu motivul

    apply_rules(db, organization_id, doc.id, user_id)
    from app.storage.service import register_document  # originalul XML în arhiva aleasă (dacă e configurată)

    register_document(db, doc, text.encode("utf-8"), f"e-Factura {p.number or p.efactura_id}.xml", "application/xml")
    return doc, msg


def plan_lines(db: Session, organization_id: uuid.UUID, cp_id: uuid.UUID | None, p: ParsedInvoice, *, issue: date,
               group: str = "lines", kinds: dict | None = None) -> list[InvoiceLine]:  # fmt: skip
    """Rândurile facturii prin planul comun (felul, nomenclatorul, gruparea); dacă planul nu se poate face, rândurile
    rămân cum sunt pe factură."""
    from app.ai.intake import rows_to_fields
    from app.ai.invoice_lines import build_plan
    from app.fix6.scans import _known_items, _org_catering, _org_context, plan_invoice_lines

    rows = [{"name": ln.description, "quantity": ln.quantity, "unit": ln.unit, "unit_price": ln.unit_price,
             "vat_rate": ln.vat_rate, "net": ln.net, "total": ln.amount} for ln in p.lines]  # fmt: skip
    total = sum((ln.amount for ln in p.lines), Decimal(0))
    payer, threshold, trade = _org_context(db, organization_id, issue)
    known, items = _known_items(db, organization_id)
    plan = build_plan(rows_to_fields(rows, kinds), total, payer=payer, threshold=threshold, trade=trade, known=known,
                      group=group, catering=_org_catering(db, organization_id, issue))  # fmt: skip
    lines, _, _ = plan_invoice_lines(db, organization_id, cp_id, plan, items, grouped=group != "lines")
    return lines


def _sub(parent: ET.Element, tag: str, text: str | None = None, **attrs: str) -> ET.Element:
    prefix, name = tag.split(":")
    el = ET.SubElement(parent, f"{{{NS[prefix]}}}{name}", attrs)
    if text is not None:
        el.text = text
    return el


def export_invoice(db: Session, *, organization_id: uuid.UUID, user_id: uuid.UUID, document_id: uuid.UUID,
                   supplier_name: str, supplier_idno: str | None) -> EfacturaMessage:  # fmt: skip
    """XML UBL al unei facturi din aplicație (furnizor = organizația noastră, client = contrapartida)."""
    doc = db.scalar(select(Document).where(Document.id == document_id, Document.organization_id == organization_id,
                                           Document.type == DocumentType.invoice))  # fmt: skip
    invoice = db.scalar(select(Invoice).where(Invoice.document_id == document_id)) if doc else None
    if doc is None or invoice is None:
        raise EfacturaError("Factura nu a fost găsită")
    if db.scalar(select(EfacturaMessage.id).where(EfacturaMessage.organization_id == organization_id,
                                                  EfacturaMessage.document_id == doc.id,
                                                  EfacturaMessage.direction == "received")) is not None:  # fmt: skip
        raise EfacturaError("Factura a fost primită prin e-Factura; se exportă doar facturile emise de organizație")
    if not invoice.lines or doc.doc_date is None or not doc.doc_number:
        raise EfacturaError("Factura nu are număr, dată sau rânduri")
    customer = db.get(Counterparty, doc.counterparty_id) if doc.counterparty_id else None
    if customer is not None and customer.organization_id != organization_id:
        customer = None
    efactura_id = invoice.e_invoice_id or str(uuid.uuid4())
    root = ET.Element(f"{{{NS['inv']}}}Invoice")
    _sub(root, "cbc:ID", doc.doc_number)
    _sub(root, "cbc:UUID", efactura_id)
    _sub(root, "cbc:IssueDate", doc.doc_date.isoformat())
    _sub(root, "cbc:InvoiceTypeCode", "380")
    _sub(root, "cbc:DocumentCurrencyCode", doc.currency or "MDL")
    for tag, name, idno in (("cac:AccountingSupplierParty", supplier_name, supplier_idno),
                            ("cac:AccountingCustomerParty", customer.name if customer else "", customer.idno if customer else None)):  # fmt: skip
        legal = _sub(_sub(_sub(root, tag), "cac:Party"), "cac:PartyLegalEntity")
        _sub(legal, "cbc:RegistrationName", name)
        if idno:
            _sub(legal, "cbc:CompanyID", idno)
    net = Decimal(0)
    tax = Decimal(0)
    for i, ln in enumerate(invoice.lines, start=1):
        line = _sub(root, "cac:InvoiceLine")
        _sub(line, "cbc:ID", str(i))
        if ln.quantity is not None:
            attrs = {"unitCode": ln.unit} if ln.unit else {}
            _sub(line, "cbc:InvoicedQuantity", str(ln.quantity), **attrs)
        _sub(line, "cbc:LineExtensionAmount", str(ln.amount), currencyID=doc.currency or "MDL")
        item = _sub(line, "cac:Item")
        _sub(item, "cbc:Name", ln.description)
        if ln.vat_rate is not None:
            _sub(_sub(item, "cac:ClassifiedTaxCategory"), "cbc:Percent", str(ln.vat_rate))
            tax += (ln.amount * ln.vat_rate / 100).quantize(CENT)
        if ln.unit_price is not None:
            _sub(_sub(line, "cac:Price"), "cbc:PriceAmount", str(ln.unit_price))
        net += ln.amount
    totals = _sub(root, "cac:LegalMonetaryTotal")
    _sub(totals, "cbc:LineExtensionAmount", str(net))
    _sub(totals, "cbc:PayableAmount", str(net + tax))
    xml = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")

    msg = db.scalar(select(EfacturaMessage).where(EfacturaMessage.organization_id == organization_id,
                                                  EfacturaMessage.efactura_id == efactura_id))  # fmt: skip
    if msg is None:
        msg = EfacturaMessage(organization_id=organization_id, direction="sent", efactura_id=efactura_id, status="draft",
                              document_id=doc.id)  # fmt: skip
        db.add(msg)
    elif msg.direction != "sent" or msg.status not in (None, "draft", "rejected"):
        raise EfacturaError("Factura a fost deja trimisă; XML-ul nu se mai regenerează")
    msg.payload_xml, msg.status = xml, "draft"
    invoice.e_invoice_id = efactura_id
    write_audit(db, action="export_efactura", entity="documents", entity_id=doc.id, organization_id=organization_id,
                user_id=user_id, new_values={"efactura_id": efactura_id})  # fmt: skip
    db.flush()
    return msg


# ───────────────────────── facturi emise (modulul vânzări) ─────────────────────────


def sales_invoice_problems(db: Session, organization_id: uuid.UUID, document_id: uuid.UUID) -> list[str]:
    """Verificările de dinaintea trimiterii către SFS (aceleași pentru export individual și în lot)."""
    from app.sales.models import SalesInvoice
    from app.workspaces.models import Organization

    doc = db.scalar(select(Document).where(Document.id == document_id, Document.organization_id == organization_id))
    inv = db.scalar(select(SalesInvoice).where(SalesInvoice.document_id == document_id)) if doc else None
    if doc is None or inv is None:
        return ["Factura emisă nu a fost găsită"]
    out: list[str] = []
    if inv.status == "cancelled":
        out.append("Factura este anulată")
    if not doc.is_posted:
        out.append("Factura nu este înregistrată")
    org = db.get(Organization, organization_id)
    if org is None or not org.idno:
        out.append("Organizația nu are IDNO")
    cp = db.get(Counterparty, doc.counterparty_id) if doc.counterparty_id else None
    if cp is None or not (cp.idno or "").strip():
        out.append("Clientul nu are IDNO")
    if any(Decimal(ln.vat_rate or 0) > 0 for ln in inv.lines) and not (org and org.vat_code):
        out.append("Factura are TVA, dar organizația nu are cod TVA")
    return out


def export_sales_invoice(db: Session, *, organization_id: uuid.UUID, user_id: uuid.UUID, document_id: uuid.UUID,
                         supplier_name: str, supplier_idno: str | None, supplier_vat: str | None = None) -> EfacturaMessage:  # fmt: skip
    """XML UBL 2.1 al unei facturi emise (sau note de stornare, cod 381), cu TVA pe rând și pe total."""
    from app.sales.models import SalesInvoice

    problems = sales_invoice_problems(db, organization_id, document_id)
    if problems:
        raise EfacturaError("; ".join(problems))
    doc = db.get(Document, document_id)
    inv = db.scalar(select(SalesInvoice).where(SalesInvoice.document_id == document_id))
    assert doc is not None and inv is not None
    customer = db.get(Counterparty, doc.counterparty_id)
    assert customer is not None
    efactura_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"efactura:{organization_id}:{document_id}"))
    cur = doc.currency or "MDL"
    root = ET.Element(f"{{{NS['inv']}}}Invoice")
    _sub(root, "cbc:ID", f"{inv.series}{inv.number}")
    _sub(root, "cbc:UUID", efactura_id)
    _sub(root, "cbc:IssueDate", doc.doc_date.isoformat())
    if inv.due_date:
        _sub(root, "cbc:DueDate", inv.due_date.isoformat())
    _sub(root, "cbc:InvoiceTypeCode", "381" if inv.kind == "credit_note" else "380")
    _sub(root, "cbc:DocumentCurrencyCode", cur)
    if inv.kind == "credit_note" and inv.storno_of_id:
        base = db.get(SalesInvoice, inv.storno_of_id)
        if base is not None:
            _sub(_sub(_sub(root, "cac:BillingReference"), "cac:InvoiceDocumentReference"), "cbc:ID", f"{base.series}{base.number}")
    for tag, name, idno, vat in (("cac:AccountingSupplierParty", supplier_name, supplier_idno, supplier_vat),
                                 ("cac:AccountingCustomerParty", customer.name, customer.idno, customer.vat_code)):  # fmt: skip
        party = _sub(_sub(root, tag), "cac:Party")
        if vat:
            _sub(_sub(party, "cac:PartyTaxScheme"), "cbc:CompanyID", vat)
        legal = _sub(party, "cac:PartyLegalEntity")
        _sub(legal, "cbc:RegistrationName", name)
        if idno:
            _sub(legal, "cbc:CompanyID", idno)
    net = tax = Decimal(0)
    for i, ln in enumerate(inv.lines, start=1):
        line = _sub(root, "cac:InvoiceLine")
        _sub(line, "cbc:ID", str(i))
        if ln.quantity is not None:
            _sub(line, "cbc:InvoicedQuantity", str(ln.quantity), **({"unitCode": ln.unit} if ln.unit else {}))
        _sub(line, "cbc:LineExtensionAmount", str(ln.amount), currencyID=cur)
        item = _sub(line, "cac:Item")
        _sub(item, "cbc:Name", ln.description)
        _sub(_sub(item, "cac:ClassifiedTaxCategory"), "cbc:Percent", str(ln.vat_rate))
        if ln.unit_price is not None:
            _sub(_sub(line, "cac:Price"), "cbc:PriceAmount", str(ln.unit_price))
        net += Decimal(ln.amount)
        tax += Decimal(ln.vat_amount)
    _sub(_sub(root, "cac:TaxTotal"), "cbc:TaxAmount", str(tax), currencyID=cur)
    totals = _sub(root, "cac:LegalMonetaryTotal")
    _sub(totals, "cbc:LineExtensionAmount", str(net))
    _sub(totals, "cbc:TaxExclusiveAmount", str(net))
    _sub(totals, "cbc:PayableAmount", str(net + tax))
    xml = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")

    msg = db.scalar(select(EfacturaMessage).where(EfacturaMessage.organization_id == organization_id,
                                                  EfacturaMessage.efactura_id == efactura_id))  # fmt: skip
    if msg is None:
        msg = EfacturaMessage(organization_id=organization_id, direction="sent", efactura_id=efactura_id, status="draft",
                              document_id=doc.id)  # fmt: skip
        db.add(msg)
    elif msg.status not in (None, "draft", "rejected"):
        raise EfacturaError("Factura a fost deja trimisă; XML-ul nu se mai regenerează")
    msg.payload_xml, msg.status = xml, "draft"
    write_audit(db, action="export_efactura", entity="documents", entity_id=doc.id, organization_id=organization_id,
                user_id=user_id, new_values={"efactura_id": efactura_id, "kind": inv.kind})  # fmt: skip
    db.flush()
    return msg
