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
    """Lista de inventariere a mijloacelor fixe — structura formularului INV-1 (Anexa 2): coloanele A, 1–16,
    totalul, semnăturile comisiei și ale gestionarului, declarația gestionarului."""
    p = header.payload or {}
    org = db.get(Organization, organization_id)
    anm = p.get("asset_kind", "mf") == "anm"
    what = "activelor nemateriale" if anm else "mijloacelor fixe"
    nom = "activele nemateriale" if anm else "mijloacele fixe"

    def blank(x) -> str:  # câmp necompletat: loc gol de completat de mână, ca pe formular
        return escape(str(x)) if x not in (None, "", "—") else "______________"

    rows = ""
    tot = {k: Decimal(0) for k in ("cost", "book", "pc", "pb", "lc", "lb")}
    fact_n = book_n = plus_n = minus_n = 0
    for n, ln in enumerate(header.lines, start=1):
        asset = db.get(FixedAsset, ln.fixed_asset_id) if ln.fixed_asset_id else None
        inv_no = asset.inventory_no if asset else ""
        name = asset.name if asset else ln.description
        if ln.surplus:
            fact, book = 1, 0
            cost = Decimal(0)
            bal = Decimal(0)
            pc = pb = ln.surplus_value or Decimal(0)
            lc = lb = Decimal(0)
        else:
            cost = ln.book_cost or Decimal(0)
            bal = cost - (ln.book_accumulated or Decimal(0))
            book = 1
            fact = 1 if ln.found else (0 if ln.found is False else None)
            pc = pb = Decimal(0)
            lc, lb = (cost, bal) if ln.found is False else (Decimal(0), Decimal(0))
        plus = 1 if ln.surplus else 0
        minus = 1 if (not ln.surplus and ln.found is False) else 0
        fact_n += fact or 0
        book_n += book
        plus_n += plus
        minus_n += minus
        for k, v in (("cost", cost), ("book", bal), ("pc", pc), ("pb", pb), ("lc", lc), ("lb", lb)):
            tot[k] += v
        note = "; ".join(x for x in (ln.condition, ln.actual_location, ln.note) if x)
        note = escape(note)
        cells = [str(n), _e(name), "", "", "", _e(inv_no), "" if fact is None else str(fact), str(book) if book else "",
                 str(plus) if plus else "", str(minus) if minus else "", _m(cost) if cost else "", _m(bal) if book else "",
                 _m(pc) if pc else "", _m(pb) if pb else "", _m(lc) if lc else "", _m(lb) if minus else "", note]  # fmt: skip
        rows += "<tr>" + "".join(
            f"<td class='{'r' if 6 <= i <= 15 else ''}'>{c}</td>" for i, c in enumerate(cells)
        ) + "</tr>"
    head = (
        "<tr><th rowspan='3'>Nr. d/o</th><th rowspan='3'>Denumirea mijloacelor fixe inventariate</th>"
        "<th colspan='3' rowspan='2'>Document primar privind mijloacele fixe primite spre utilizare temporară</th>"
        "<th rowspan='3'>Numărul de inventar</th><th rowspan='3'>Mijloace fixe efectiv (unităţi)</th>"
        "<th rowspan='3'>Mijloace fixe înregistrate în contabilitate (unităţi)</th>"
        "<th colspan='2' rowspan='2'>Diferenţa cantitativă</th><th rowspan='3'>Valoarea de intrare (lei)</th>"
        "<th rowspan='3'>Valoarea de bilanţ (lei)</th><th colspan='4'>Diferenţe (lei)</th><th rowspan='3'>Menţiuni</th></tr>"
        "<tr><th colspan='2'>plusuri</th><th colspan='2'>lipsuri</th></tr>"
        "<tr><th>denumirea documentului</th><th>numărul şi seria</th><th>data</th><th>plusuri</th><th>lipsuri</th>"
        "<th>valoarea de intrare</th><th>valoarea de bilanţ</th><th>valoarea de intrare</th><th>valoarea de bilanţ</th></tr>"
        "<tr>" + "".join(f"<th>{x}</th>" for x in ["A"] + [str(i) for i in range(1, 17)]) + "</tr>"
    )
    total = ("<tr><td></td><td><b>TOTAL:</b></td><td>X</td><td>X</td><td>X</td><td>X</td>"
             f"<td class='r'>{fact_n}</td><td class='r'>{book_n}</td><td class='r'>{plus_n or ''}</td>"
             f"<td class='r'>{minus_n or ''}</td><td class='r'>{_m(tot['cost'])}</td><td class='r'>{_m(tot['book'])}</td>"
             f"<td class='r'>{_m(tot['pc']) if tot['pc'] else ''}</td><td class='r'>{_m(tot['pb']) if tot['pb'] else ''}</td>"
             f"<td class='r'>{_m(tot['lc']) if tot['lc'] else ''}</td><td class='r'>{_m(tot['lb']) if tot['lb'] else ''}</td>"
             "<td></td></tr>")  # fmt: skip
    dept = blank(_name(db, Department, header.department_to_id) if header.department_to_id else None)
    keeper = _name(db, Person, header.person_to_id, "full_name") if header.person_to_id else ""
    keeper = keeper if keeper not in ("", "—") else ""
    chair = escape(p.get("chair")) if p.get("chair") else "______________________________"
    members = [m for m in (p.get("members") or []) if m] or ["", ""]
    order = ""
    if p.get("order_no") or p.get("order_date"):
        od = p.get("order_date") or ""
        od = f"{od[8:10]}.{od[5:7]}.{od[:4]}" if len(od) == 10 else od
        order = f"<p>În baza ordinului nr. {blank(p.get('order_no'))} din {blank(od)}</p>"
    period = f"{header.doc_date.day:02d}.{header.doc_date.month:02d}.{header.doc_date.year}"
    body = (
        "<div class='hdr'><div></div><div><b>Formular INV-1</b></div></div>"
        f"<div class='hdr'><div><b>{_e(org.name)}</b><br>Cod (IDNO) {_e(org.idno)}<br>Subdiviziunea: {dept}</div>"
        f"<div>Nr. {_e(header.number)}</div></div>"
        f"<h1>LISTA DE INVENTARIERE<br>a {what} din {period}</h1>{order}"
        f"<table class='inv'>{head}{rows}{total}</table>"
        "<p><b>Comisia de inventariere:</b></p>"
        f"<p>Preşedintele comisiei de inventariere: {chair} _________________ (semnătura)</p>"
        "<p>Membrii comisiei de inventariere:</p>"
        + "".join(f"<p>{escape(m) if m else '______________________________'} _________________ (semnătura)</p>"
                  for m in members)
        + f"<p>Gestionar: {keeper or '______________'} ______________ (semnătura)</p>"
        f"<p>Toate {nom} înregistrate în prezenta listă de la nr. 1 pînă la nr. {len(header.lines)} au fost verificate "
        "efectiv de către comisia de inventariere în prezenţa mea (noastră), pentru care nu am (avem) obiecţii către "
        f"comisia de inventariere. {nom[0].upper() + nom[1:]} enumerate în prezenta listă se află la păstrare în "
        "răspunderea mea (noastră).</p>"
        f"<p>Gestionar (i): {keeper or '______________________________'} _________________ (semnătura)</p>"
        f"<p>{header.doc_date.day:02d}.{header.doc_date.month:02d}.{header.doc_date.year}</p>"
        "<p>Contabil: ______________ (numele, prenumele) ______________ (semnătura)</p>"
    )
    css = "<style>@page{size:A4 landscape}table.inv th,table.inv td{font-size:10px;padding:2px 3px}</style>"
    return page(f"Inventariere {header.number}", css + body)

