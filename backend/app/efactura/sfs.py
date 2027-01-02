"""Formatul XML al SIA „e-Factura” (SFS): `<Documents><Document><SupplierInfo>…<Merchandises><Row …/>`.

După ghidul SFS „Integrare semiautomatizată” (metoda PostInvoices, exemplul XML): furnizorul și cumpărătorul cu
atributul IDNO și contul bancar, data livrării, rândurile cu Name, UnitOfMeasure, Quantity, UnitPriceWithoutTVA,
TotalPriceWithoutTVA, TVA (cota), TotalTVA, TotalPrice; identificatorul intern al sistemului contabil în
`<AdditionalInformation><id>`. Seria și numărul le atribuie SIA (vin separat în răspunsul API).
"""

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

CENT = Decimal("0.01")


class SfsFormatError(ValueError):
    pass


@dataclass
class SfsRow:
    name: str
    unit: str | None
    quantity: Decimal | None
    unit_price: Decimal | None  # fără TVA
    net: Decimal
    vat_rate: Decimal | None
    vat: Decimal
    total: Decimal  # cu TVA
    code: str | None = None


@dataclass
class SfsInvoice:
    supplier_idno: str | None
    supplier_name: str | None
    buyer_idno: str | None
    delivery_date: date | None
    seria: str | None = None
    buyer_name: str | None = None
    number: str | None = None
    external_id: str | None = None
    rows: list[SfsRow] = field(default_factory=list)

    @property
    def total(self) -> Decimal:
        return sum((r.total for r in self.rows), Decimal(0))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(node: ET.Element, name: str) -> ET.Element | None:
    return next((c for c in node if _local(c.tag) == name), None)


def _num(value: str | None, where: str) -> Decimal | None:
    if value is None or value.strip() in ("", "-", "–", "—", "x", "X"):  # „-” = fără TVA / necompletat
        return None
    try:
        out = Decimal(value.replace(",", ".").replace(" ", ""))
    except InvalidOperation:
        raise SfsFormatError(f"{where}: număr invalid „{value}”") from None
    if not out.is_finite():
        raise SfsFormatError(f"{where}: număr invalid „{value}”")
    return out


def _date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")[:26].split("+")[0]).date()
    except ValueError:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            raise SfsFormatError(f"Data „{value}” nu se poate citi") from None


def is_sfs(text: str) -> bool:
    head = text.lstrip()[:400]
    return "<Documents" in head or ("<Document" in head and "<Invoice" not in head)


def parse(text: str, seria: str | None = None, number: str | None = None) -> list[SfsInvoice]:
    try:
        root = ET.fromstring(text.encode() if isinstance(text, str) else text)
    except ET.ParseError as exc:
        raise SfsFormatError(f"XML incorect: {exc}") from None
    docs = [root] if _local(root.tag) == "Document" else [c for c in root if _local(c.tag) == "Document"]
    if _local(root.tag) not in ("Documents", "Document") or not docs:
        raise SfsFormatError("Rădăcina trebuie să fie <Documents> cu <Document> (formatul SIA e-Factura)")
    out = []
    for n, doc in enumerate(docs, start=1):
        info = _child(doc, "SupplierInfo")
        if info is None:
            raise SfsFormatError(f"Documentul {n}: lipsește <SupplierInfo>")
        sup, buy = _child(info, "Supplier"), _child(info, "Buyer")
        add = _child(doc, "AdditionalInformation")
        ext = _child(add, "id") if add is not None else None
        inv = SfsInvoice(
            supplier_idno=(sup.get("IDNO") if sup is not None else None),
            supplier_name=(sup.get("Title") or sup.get("Name")) if sup is not None else None,
            buyer_idno=buy.get("IDNO") if buy is not None else None,
            buyer_name=(buy.get("Title") or buy.get("Name")) if buy is not None else None,
            delivery_date=_date((_child(info, "DeliveryDate").text or "").strip() if _child(info, "DeliveryDate") is not None else None),
            seria=doc.get("Seria") or info.get("Seria") or seria,
            number=doc.get("Number") or info.get("Number") or number,
            external_id=(ext.text or "").strip() if ext is not None and ext.text else None,
        )  # fmt: skip
        merch = _child(info, "Merchandises")
        for i, row in enumerate([r for r in (merch if merch is not None else []) if _local(r.tag) == "Row"], start=1):
            where = f"Documentul {n}, rândul {i}"
            net = _num(row.get("TotalPriceWithoutTVA"), f"{where}: TotalPriceWithoutTVA")
            vat = _num(row.get("TotalTVA"), f"{where}: TotalTVA") or Decimal(0)
            total = _num(row.get("TotalPrice"), f"{where}: TotalPrice")
            if total is None and net is None:
                raise SfsFormatError(f"{where}: lipsește suma (TotalPrice)")
            net = net if net is not None else total - vat
            total = total if total is not None else net + vat
            inv.rows.append(SfsRow(
                name=row.get("Name") or f"Rândul {i}", unit=row.get("UnitOfMeasure"),
                quantity=_num(row.get("Quantity"), f"{where}: Quantity"),
                unit_price=_num(row.get("UnitPriceWithoutTVA"), f"{where}: UnitPriceWithoutTVA"),
                net=net.quantize(CENT), vat_rate=_num(row.get("TVA"), f"{where}: TVA"), vat=vat.quantize(CENT),
                total=total.quantize(CENT), code=row.get("Code"),
            ))  # fmt: skip
        if not inv.rows:
            raise SfsFormatError(f"Documentul {n}: nu are rânduri (<Merchandises><Row>)")
        out.append(inv)
    return out


def build(invoices: list[SfsInvoice], supplier_account: str | None = None, buyer_accounts: dict | None = None) -> str:
    """XML-ul pentru PostInvoices (factura emisă; seria și numărul le dă SIA)."""
    root = ET.Element("Documents")
    for inv in invoices:
        doc = ET.SubElement(root, "Document")
        info = ET.SubElement(doc, "SupplierInfo")
        if inv.delivery_date:
            ET.SubElement(info, "DeliveryDate").text = f"{inv.delivery_date.isoformat()}T00:00:00Z"
        sup = ET.SubElement(info, "Supplier", IDNO=inv.supplier_idno or "")
        if supplier_account:
            ET.SubElement(sup, "BankAccount", Account=supplier_account)
        buy = ET.SubElement(info, "Buyer", IDNO=inv.buyer_idno or "")
        if buyer_accounts and buyer_accounts.get(inv.buyer_idno):
            ET.SubElement(buy, "BankAccount", Account=buyer_accounts[inv.buyer_idno])
        merch = ET.SubElement(info, "Merchandises")
        for i, r in enumerate(inv.rows, start=1):
            attrs = {"Code": r.code or str(i), "Name": r.name, "UnitOfMeasure": r.unit or "buc",
                     "Quantity": str(r.quantity if r.quantity is not None else 1),
                     "UnitPriceWithoutTVA": str(r.unit_price if r.unit_price is not None else r.net),
                     "TotalPriceWithoutTVA": str(r.net), "TVA": str(r.vat_rate if r.vat_rate is not None else 0),
                     "TotalTVA": str(r.vat), "TotalPrice": str(r.total)}  # fmt: skip
            ET.SubElement(merch, "Row", attrs)
        if inv.external_id:
            ET.SubElement(ET.SubElement(doc, "AdditionalInformation"), "id").text = inv.external_id
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")
