"""Facturile din SIA e-Factura văzute din program: lista pe o perioadă aleasă (ca cumpărător sau ca furnizor), cu
datele fiecărei facturi citite din XML-ul ei (furnizor, cumpărător, sumă, rânduri), și preluarea celor alese.

Ca cumpărător, factura devine factură primită (ca la preluarea zilnică); ca furnizor, factura emisă din portal
devine factură de vânzare în program, dacă nu există deja cu aceeași serie și număr."""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.efactura import sfs
from app.efactura.api import INVOICE_STATUS, ROLE_BUYER, ROLE_SUPPLIER, EfacturaClient, RemoteInvoice  # noqa: F401
from app.efactura.models import EfacturaMessage

MAX_LIST = 300
BATCH = 20
DRAFT, CANCELLED = 0, 5


@dataclass
class Fetched:
    remote: RemoteInvoice
    parsed: sfs.SfsInvoice | None
    error: str | None = None
    alt: bool = False  # găsită cu celălalt cod de rol: rămâne doar dacă firma e pe partea cerută


def message_status(code: int | None) -> str:
    """Codul SIA → starea mesajului din program (draft / sent / signed / accepted / rejected)."""
    return {2: "rejected", 3: "accepted", 8: "accepted", 7: "sent", 0: "draft"}.get(code if code is not None else -1, "signed")


def other_company(org_idno: str | None, role: int, p: sfs.SfsInvoice | None) -> str | None:
    """IDNO-ul firmei de pe factură, dacă nu e firma deschisă (factura ar intra în contabilitatea altei firme)."""
    mine = (p.buyer_idno if role == ROLE_BUYER else p.supplier_idno) if p else None
    return mine if org_idno and mine and mine != org_idno else None


def fetch(client: EfacturaClient, role: int, date_from: date, date_to: date) -> tuple[list[Fetched], bool]:
    """Facturile perioadei cu XML-ul lor (în loturi de câte 20); ciornele nu se arată. Al doilea: lista e tăiată."""
    allf = [r for r in client.search(role=role, date_from=date_from, date_to=date_to) if r.seria and r.number and r.status != DRAFT]
    client.search_diag = getattr(client, "last", None)  # răspunsul căutării, pentru lista goală
    alt = False
    if not allf:
        alt = True
        # lista goală: încercăm și celălalt cod de rol (1 / 2); ce nu e al firmei se oprește mai jos, după IDNO din XML
        allf = [r for r in client.search(role=ROLE_SUPPLIER if role == ROLE_BUYER else ROLE_BUYER, date_from=date_from,
                                         date_to=date_to) if r.seria and r.number and r.status != DRAFT]  # fmt: skip
    found = allf[:MAX_LIST]
    out: list[Fetched] = []
    for i in range(0, len(found), BATCH):
        batch = found[i:i + BATCH]
        got = {(x.seria, x.number): x for x in client.xml_by_seria_number([(r.seria, r.number) for r in batch])}
        for r in batch:
            x = got.get((r.seria, r.number))
            rem = RemoteInvoice(seria=r.seria, number=r.number, status=r.status, xml=x.xml if x else None,
                                message=(x.message if x else None) or r.message)  # fmt: skip
            if not rem.xml:
                if not alt:
                    out.append(Fetched(rem, None, rem.message or "fără XML"))
                continue
            try:
                docs = sfs.parse(rem.xml, r.seria, r.number)
                out.append(Fetched(rem, docs[0] if docs else None, alt=alt))
            except sfs.SfsFormatError as exc:
                if not alt:
                    out.append(Fetched(rem, None, str(exc)))
    out.sort(key=lambda f: ((f.parsed.delivery_date if f.parsed and f.parsed.delivery_date else date.min), f.remote.number), reverse=True)
    return out, len(allf) > MAX_LIST


def _known(db: Session, org: uuid.UUID, role: int) -> tuple[dict[str, uuid.UUID | None], set[tuple[str, str]]]:
    msgs = {m.efactura_id.split(":", 1)[-1]: m.document_id for m in db.scalars(select(EfacturaMessage).where(
        EfacturaMessage.organization_id == org, EfacturaMessage.direction == ("received" if role == ROLE_BUYER else "sent")))}  # fmt: skip
    sales: set[tuple[str, str]] = set()
    if role == ROLE_SUPPLIER:
        from app.sales.models import SalesInvoice

        sales = {(s or "", n or "") for s, n in db.execute(select(SalesInvoice.series, SalesInvoice.number).where(SalesInvoice.organization_id == org))}
    return msgs, sales


def _entered_purchase(db: Session, org: uuid.UUID, p: sfs.SfsInvoice | None, full: str) -> uuid.UUID | None:
    """Factura primită introdusă deja altfel (din scanare sau de mână): același furnizor, număr și an."""
    from app.catalogs.models import Counterparty
    from app.documents.duplicates import duplicate_invoice

    if not p or not p.supplier_idno:
        return None
    cp = db.scalar(select(Counterparty.id).where(Counterparty.organization_id == org, Counterparty.idno == p.supplier_idno))
    doc = duplicate_invoice(db, organization_id=org, counterparty_id=cp, doc_number=full, doc_date=p.delivery_date or date.today())
    return doc.id if doc else None


def describe(db: Session, org: uuid.UUID, org_idno: str | None, role: int, items: list[Fetched]) -> list[dict]:
    msgs, sales = _known(db, org, role)
    rows = []
    for f in items:
        r, p = f.remote, f.parsed
        mine = (p.buyer_idno if role == ROLE_BUYER else p.supplier_idno) if p else None
        if f.alt and (not org_idno or mine != org_idno):
            continue
        full = f"{r.seria}{r.number}"
        doc_id = msgs.get(full)
        if doc_id is None and full not in msgs and role == ROLE_BUYER:
            doc_id = _entered_purchase(db, org, p, full)
        imported = doc_id is not None or full in msgs or (r.seria, r.number) in sales or ("", full) in sales
        rows.append({
            "seria": r.seria, "number": r.number, "full": full,
            "status": r.status, "status_label": INVOICE_STATUS.get(r.status, "—") if r.status is not None else "—",
            "date": p.delivery_date.isoformat() if p and p.delivery_date else None,
            "supplier_name": p.supplier_name if p else None, "supplier_idno": p.supplier_idno if p else None,
            "buyer_name": p.buyer_name if p else None, "buyer_idno": p.buyer_idno if p else None,
            "net": str(sum((x.net for x in p.rows), Decimal(0))) if p else None,
            "vat": str(sum((x.vat for x in p.rows), Decimal(0))) if p else None,
            "total": str(p.total) if p else None,
            "rows": [{"name": x.name, "unit": x.unit, "quantity": str(x.quantity) if x.quantity is not None else None,
                      "unit_price": str(x.unit_price) if x.unit_price is not None else None,
                      "vat_rate": str(x.vat_rate) if x.vat_rate is not None else None,
                      "net": str(x.net), "vat": str(x.vat), "total": str(x.total)} for x in (p.rows if p else [])],
            "cancelled": r.status == CANCELLED,
            "imported": imported, "document_id": str(doc_id) if doc_id else None,
            "other_company": other_company(org_idno, role, p),
            "error": f.error,
        })  # fmt: skip
    return rows


def import_issued(db: Session, ctx, f: Fetched) -> uuid.UUID:
    """Factura emisă din portal → factură de vânzare în program (clientul se caută după IDNO sau se adaugă)."""
    from app.catalogs.models import Counterparty
    from app.documents.models import Document
    from app.core.enums import DocumentType
    from app.sales.models import SalesInvoice
    from app.sales.router import InvoiceIn, LineIn, _save_new

    p = f.parsed
    assert p is not None
    cp = None
    if p.buyer_idno:
        cp = db.scalar(select(Counterparty).where(Counterparty.organization_id == ctx.organization_id, Counterparty.idno == p.buyer_idno))
    if cp is None:
        cp = Counterparty(organization_id=ctx.organization_id, name=p.buyer_name or f"Client IDNO {p.buyer_idno}", idno=p.buyer_idno,
                          kind="customer", is_resident=True, country="MD")  # fmt: skip
        db.add(cp)
        db.flush()
    body = InvoiceIn(series=(f.remote.seria or "")[:10], number=f.remote.number[:30], doc_date=p.delivery_date or date.today(),
                     counterparty_id=cp.id, currency="MDL",
                     lines=[LineIn(description=(x.name or "Poziție")[:300], unit=(x.unit or None) and x.unit[:20],
                                   quantity=x.quantity.quantize(Decimal("0.001")) if x.quantity and x.quantity > 0 else None,
                                   unit_price=x.unit_price.quantize(Decimal("0.0001")) if x.unit_price is not None and x.unit_price >= 0 else None,
                                   amount=x.net if x.net > 0 else None, vat_rate=x.vat_rate or Decimal(0))
                            for x in p.rows])  # fmt: skip
    doc = Document(organization_id=ctx.organization_id, type=DocumentType.other, uploaded_by=ctx.user.id)
    inv = SalesInvoice(kind="invoice", organization_id=ctx.organization_id)
    _save_new(db, ctx, doc, inv, body)
    db.add(EfacturaMessage(organization_id=ctx.organization_id, direction="sent", efactura_id=f"{p.supplier_idno or ''}:{f.remote.seria}{f.remote.number}",
                           status=message_status(f.remote.status), payload_xml=f.remote.xml, document_id=doc.id,
                           counterparty_id=cp.id, synced_at=datetime.now()))  # fmt: skip
    db.flush()
    return doc.id
