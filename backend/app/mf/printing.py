"""Formulare tipărite pentru MF / ANM (HTML A4, pregătit pentru „Tipărește → Salvează ca PDF”):
act de dare în exploatare, act de casare, fișa MF, fișa de inventariere."""

import uuid
from decimal import Decimal
from html import escape

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalogs.models import Account, Counterparty, Department
from app.ffx.models import Funder
from app.fixed_assets.models import FixedAsset
from app.mf.models import FaDocument
from app.mf.service import KINDS, METHODS, WRITEOFF_REASONS
from app.month_close.depreciation import accumulated
from app.payroll.models import Person
from app.posting.models import EntryLine
from app.workspaces.models import Organization

CSS = (
    "body{font:12px/1.4 Arial,sans-serif;margin:18mm 14mm;color:#000}h1{font-size:16px;text-align:center;margin:10px 0}"
    "h2{font-size:13px;margin:14px 0 4px}table{border-collapse:collapse;width:100%;margin:6px 0}"
    "td,th{border:1px solid #000;padding:3px 5px;vertical-align:top}th{background:#eee}.r{text-align:right}"
    ".kv td:first-child{width:34%;font-weight:bold;background:#f7f7f7}.sign{margin-top:28px;display:flex;gap:40px}"
    ".sign div{flex:1;border-top:1px solid #000;padding-top:3px;text-align:center}.hdr{display:flex;justify-content:space-between}"
    "@page{size:A4;margin:10mm}@media print{button{display:none}}"
)


def _m(x) -> str:
    return f"{Decimal(x or 0):,.2f}".replace(",", " ").replace(".", ",") if x is not None else "—"


def _d(d) -> str:
    return d.strftime("%d.%m.%Y") if d else "—"


def _e(x) -> str:
    return escape(str(x)) if x not in (None, "") else "—"


def page(title: str, body: str) -> str:
    return (f"<!doctype html><html lang='ro'><head><meta charset='utf-8'><title>{escape(title)}</title>"
            f"<style>{CSS}</style></head><body><button onclick='window.print()'>Tipărește</button>{body}</body></html>")  # fmt: skip


def _name(db: Session, model, obj_id, attr: str = "name") -> str:
    if not obj_id:
        return "—"
    obj = db.get(model, obj_id)
    return _e(getattr(obj, attr, None)) if obj else "—"


def _header(db: Session, organization_id: uuid.UUID, title: str, header: FaDocument | None = None) -> str:
    org = db.get(Organization, organization_id)
    right = f"Nr. {_e(header.number)} din {_d(header.doc_date)}" if header else ""
    return (f"<div class='hdr'><div><b>{_e(org.name)}</b><br>IDNO {_e(org.idno)}</div><div>{right}</div></div>"
            f"<h1>{escape(title)}</h1>")  # fmt: skip


def _kv(rows: list[tuple[str, str]]) -> str:
    return "<table class='kv'>" + "".join(f"<tr><td>{escape(k)}</td><td>{v}</td></tr>" for k, v in rows) + "</table>"


def _entries(db: Session, document_id: uuid.UUID | None) -> str:
    if not document_id:
        return ""
    rows = db.scalars(select(EntryLine).where(EntryLine.document_id == document_id).order_by(EntryLine.line_no)).all()
    if not rows:
        return ""
    body = "".join(
        f"<tr><td>{_e(db.get(Account, e.debit_account_id).code)}</td><td>{_e(db.get(Account, e.credit_account_id).code)}</td>"
        f"<td class='r'>{_m(e.amount)}</td><td>{_e(e.description)}</td></tr>" for e in rows
    )
    return f"<h2>Înregistrări contabile</h2><table><tr><th>Debit</th><th>Credit</th><th>Suma, lei</th><th>Conținut</th></tr>{body}</table>"


def _asset_block(db: Session, asset: FixedAsset, acc: Decimal) -> list[tuple[str, str]]:
    return [
        ("Denumirea", _e(asset.name)), ("Nr. de inventar", _e(asset.inventory_no)),
        ("Seria / anul fabricației", f"{_e(asset.serial_no)} / {_e(asset.manufacture_year)}"),
        ("Grupa / codul", f"{_e(asset.asset_group)} / {_e(asset.asset_code)}"),
        ("Valoarea inițială, lei", _m(asset.initial_cost)), ("Amortizarea acumulată, lei", _m(acc)),
        ("Valoarea de bilanț, lei", _m(asset.initial_cost - acc)),
        ("Subdiviziunea", _name(db, Department, asset.department_id)),
        ("Persoana responsabilă", _name(db, Person, asset.responsible_person_id, "full_name")),
        ("Amplasarea", _e(asset.location)),
    ]  # fmt: skip


def _signatures(*roles: str) -> str:
    return "<div class='sign'>" + "".join(f"<div>{escape(r)}<br>(semnătura)</div>" for r in roles) + "</div>"


def commissioning_act(db: Session, organization_id: uuid.UUID, header: FaDocument) -> str:
    """Actul de dare în exploatare (acceptare spre contabilizare), formular intern."""
    asset = db.get(FixedAsset, header.fixed_asset_id)
    acc = accumulated(db, organization_id, [asset.id]).get(asset.id, Decimal(0))
    fund = (header.payload or {}).get("fund")
    funder = _name(db, Funder, header.funder_id)
    rows = _asset_block(db, asset, acc) + [
        ("Data intrării în exploatare", _d(asset.commissioning_date or header.doc_date)),
        ("Începutul amortizării", _d(asset.depreciation_start)),
        ("Metoda de amortizare", _e(METHODS.get(asset.depreciation_method or "linear"))),
        ("Norma anuală, % / durata, luni", f"{_e(asset.depreciation_rate)} / {_e(asset.useful_life_months)}"),
        ("Furnizor", _name(db, Counterparty, asset.supplier_id)),
        ("Sursa de finanțare / fond de imobilizări", f"{funder} (Dt 537 — Kt 341.2)" if fund else "fără fond"),
    ]
    title = "Act de dare în exploatare a activelor nemateriale" if asset.asset_kind == "anm" else "Act de dare în exploatare a mijlocului fix"
    body = _header(db, organization_id, title, header) + _kv(rows) + _entries(db, header.document_id)
    body += f"<p>Nota: {_e(header.note)}</p>" + _signatures("Președintele comisiei", "Membru", "Persoana responsabilă", "Contabil-șef")
    return page(f"{title} {header.number}", body)


def writeoff_act(db: Session, organization_id: uuid.UUID, header: FaDocument) -> str:
    asset = db.get(FixedAsset, header.fixed_asset_id)
    p = header.payload or {}
    reason = WRITEOFF_REASONS.get(p.get("reason"), "—")
    rows = _asset_block(db, asset, Decimal(p.get("accumulated") or 0))[:5] + [
        ("Amortizarea acumulată la casare, lei", _m(p.get("accumulated"))),
        ("Valoarea de bilanț (rămasă), lei", _m(p.get("book_value"))),
        ("Motivul casării", f"{_e(reason)}{(' — ' + escape(p['reason_text'])) if p.get('reason_text') else ''}"),
        ("Regularizarea valorii rămase", "din fondul de imobilizări (Dt 341.2 — Kt 123.5)" if p.get("fund")
         else f"pe cheltuieli (cont {_e(header.credit_account)})"),
        ("Venit din ieșire, lei", _m(p["sale_amount"]) if p.get("sale_amount") else "—"),
        ("Comisia", _e(p.get("commission"))),
    ]  # fmt: skip
    title = "Act de casare a activelor nemateriale" if asset.asset_kind == "anm" else "Act de casare a mijlocului fix"
    body = _header(db, organization_id, title, header) + _kv(rows) + _entries(db, header.document_id)
    body += _signatures("Președintele comisiei", "Membru", "Membru", "Contabil-șef", "Conducătorul")
    return page(f"{title} {header.number}", body)


def asset_card(db: Session, organization_id: uuid.UUID, asset: FixedAsset) -> str:
    """Fișa mijlocului fix (OS-6): date, parametri de amortizare, mișcări și documente."""
    acc = accumulated(db, organization_id, [asset.id]).get(asset.id, Decimal(0))
    docs = db.scalars(
        select(FaDocument).where(FaDocument.organization_id == organization_id, FaDocument.fixed_asset_id == asset.id)
        .order_by(FaDocument.doc_date, FaDocument.created_at)
    ).all()  # fmt: skip
    rows = _asset_block(db, asset, acc) + [
        ("Tipul", "Activ nematerial" if asset.asset_kind == "anm" else "Mijloc fix"),
        ("Starea în evidență", _e(asset.status)), ("Data intrării", _d(asset.acquired_date)),
        ("Data dării în exploatare", _d(asset.commissioning_date)),
        ("Metoda de amortizare", _e(METHODS.get(asset.depreciation_method or "linear"))),
        ("Norma anuală, % / durata, luni", f"{_e(asset.depreciation_rate)} / {_e(asset.useful_life_months)}"),
        ("Valoarea reziduală, lei", _m(asset.residual_value)), ("Modernizări totale, lei", _m(asset.modernization_total)),
        ("Furnizor", _name(db, Counterparty, asset.supplier_id)),
        ("Fond de imobilizări", "da" if asset.fund_managed else "nu"),
    ]  # fmt: skip
    hist = "".join(
        f"<tr><td>{_d(d.doc_date)}</td><td>{_e(d.number)}</td><td>{_e(KINDS.get(d.kind, d.kind))}</td>"
        f"<td class='r'>{_m(d.amount)}</td><td>{'anulat' if d.status == 'cancelled' else ''}</td><td>{_e(d.note)}</td></tr>"
        for d in docs
    )
    body = _header(db, organization_id, f"Fișa mijlocului fix {asset.inventory_no}") + _kv(rows)
    body += (f"<h2>Documente și mișcări</h2><table><tr><th>Data</th><th>Nr.</th><th>Document</th><th>Suma</th><th></th>"
             f"<th>Nota</th></tr>{hist}</table>") + _signatures("Persoana responsabilă", "Contabil")  # fmt: skip
    return page(f"Fișa {asset.inventory_no}", body)


def inventory_sheet(db: Session, organization_id: uuid.UUID, header: FaDocument) -> str:
    """Fișa de inventariere (INV-1): situația din evidență, constatările comisiei, excedent / deficit."""
    p = header.payload or {}
    rows = ""
    tot_cost = tot_acc = Decimal(0)
    for ln in header.lines:
        state = "plus (fără fișă)" if ln.surplus else {True: "găsit", False: "LIPSĂ (deficit)", None: ""}[ln.found]
        tot_cost += ln.book_cost or 0
        tot_acc += ln.book_accumulated or 0
        rows += (f"<tr><td>{ln.position}</td><td>{_e(ln.description)}</td><td class='r'>{_m(ln.book_cost)}</td>"
                 f"<td class='r'>{_m(ln.book_accumulated)}</td><td>{state}</td>"
                 f"<td class='r'>{_m(ln.surplus_value) if ln.surplus else ''}</td><td>{_e(ln.condition)}</td>"
                 f"<td>{_e(ln.actual_location)}</td></tr>")  # fmt: skip
    summary = ""
    if header.status == "posted":
        summary = (f"<p>Rezultat: lipsă {p.get('missing', 0)}, excedent {p.get('surplus', 0)}, mutate "
                   f"{p.get('relocated', 0)}.</p>")
    body = _header(db, organization_id, "Fișa de inventariere a mijloacelor fixe" if p.get("asset_kind", "mf") == "mf"
                   else "Fișa de inventariere a activelor nemateriale", header)  # fmt: skip
    body += _kv([("Comisia", _e(p.get("commission"))), ("Subdiviziunea", _name(db, Department, header.department_to_id)),
                 ("Persoana responsabilă", _name(db, Person, header.person_to_id, "full_name")),
                 ("Starea documentului", _e(header.status))])  # fmt: skip
    body += ("<table><tr><th>Nr.</th><th>Obiect</th><th>Valoare contabilă</th><th>Amortizare</th><th>Constatare</th>"
             f"<th>Valoare excedent</th><th>Starea</th><th>Amplasare</th></tr>{rows}"
             f"<tr><td></td><td><b>Total</b></td><td class='r'>{_m(tot_cost)}</td><td class='r'>{_m(tot_acc)}</td>"
             "<td colspan='4'></td></tr></table>") + summary
    body += _signatures("Președintele comisiei", "Membru", "Membru", "Persoana responsabilă")
    return page(f"Inventariere {header.number}", body)
