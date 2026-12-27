"""Formulare tipărite pentru MF / ANM (HTML A4, pregătit pentru „Tipărește → Salvează ca PDF”):
act de dare în exploatare, act de casare, fișa MF, fișa de inventariere."""

import uuid
from datetime import date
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


def _fund_doc(db: Session, header: FaDocument):
    if not header.ffx_document_id:
        return None
    from app.ffx.models import FfxDocument

    return db.scalar(select(FfxDocument.document_id).where(FfxDocument.id == header.ffx_document_id))


def _fund_entry(db: Session, header: FaDocument) -> str:
    """Formula reală a formării fondului (Dt 537 sau 425 — Kt 341), luată din înregistrare."""
    doc_id = _fund_doc(db, header)
    e = db.scalar(select(EntryLine).where(EntryLine.document_id == doc_id).order_by(EntryLine.line_no)) if doc_id else None
    if e is None:
        return "fond de imobilizări"
    return f"Dt {db.get(Account, e.debit_account_id).code} — Kt {db.get(Account, e.credit_account_id).code}"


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
        ("Sursa de finanțare / fond de imobilizări", f"{funder} ({_fund_entry(db, header)})" if fund else "fără fond"),
    ]
    title = "Act de dare în exploatare a activelor nemateriale" if asset.asset_kind == "anm" else "Act de dare în exploatare a mijlocului fix"
    body = _header(db, organization_id, title, header) + _kv(rows) + _entries(db, header.document_id)
    body += _entries(db, _fund_doc(db, header)).replace("Înregistrări contabile", "Formarea fondului de imobilizări")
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


# ─────────────── formulare tipizate MF-2, MF-3, MF-6 (structura formularelor oficiale) ───────────────

FORM_CSS = (
    ".form-no{text-align:right;font-size:11px}.under{display:inline-block;min-width:180px;border-bottom:1px solid #000;"
    "text-align:center}.cap{font-size:9px;text-align:center;color:#333}.aprob{float:right;width:260px;text-align:center}"
    ".f th{font-size:10px;font-weight:normal;vertical-align:middle}.f td{height:18px}.f .n td{text-align:center;font-size:10px}"
    "p.line{margin:6px 0}.clear{clear:both}"
)
_MONTHS = ("ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie",
           "noiembrie", "decembrie")  # fmt: skip


def _b(x, width: int = 14) -> str:
    """Câmp de completat: valoarea, sau loc gol (linie) de completat de mână, ca pe formular."""
    return escape(str(x)) if x not in (None, "", "—") else "_" * width


def _u(x, width: int = 0) -> str:
    """Valoare pe o linie de completat (`.under`): goală rămâne linia, fără liniuțe dublate."""
    return escape(str(x)) if x not in (None, "", "—") else "&nbsp;"


def _long_date(d) -> str:
    return (
        f"„{d.day:02d}” {_MONTHS[d.month - 1]} {d.year}"
        if d
        else "„____” ______________ 20____"
    )


def _form_page(title: str, body: str) -> str:
    return (f"<!doctype html><html lang='ro'><head><meta charset='utf-8'><title>{escape(title)}</title>"
            f"<style>{CSS}{FORM_CSS}</style></head><body><button onclick='window.print()'>Tipărește</button>{body}</body></html>")  # fmt: skip


def _form_head(
    db: Session, organization_id: uuid.UUID, form_no: str, approve: bool
) -> str:
    org = db.get(Organization, organization_id)
    left = (f"<div style='display:inline-block;text-align:center'><span class='under'>{_e(org.name)}</span><div class='cap'>(denumirea întreprinderii)</div>"
            f"<span class='under'>{_e(org.idno)}</span><div class='cap'>(codul fiscal)</div></div>")  # fmt: skip
    aprob = (
        (
            "<div class='aprob'>APROB:<br><span class='under'>&nbsp;</span><div class='cap'>(funcţia)</div>"
            "<span class='under'>&nbsp;</span><div class='cap'>(semnătura) (numele, prenumele)</div>"
            "„______” _______________ 20____</div>"
        )
        if approve
        else ""
    )
    return f"<div class='form-no'>Formular nr. {form_no}</div>{aprob}{left}<div class='clear'></div>"


def _monthly(
    asset: FixedAsset, cost: Decimal | None = None, life: int | None = None
) -> Decimal | None:
    """Suma uzurii lunare pentru metoda liniară; la celelalte metode se ia din calculul lunar (necompletat aici)."""
    cost = asset.initial_cost if cost is None else cost
    life = asset.useful_life_months if life is None else life
    if (asset.depreciation_method or "linear") != "linear" or not life:
        return None
    return ((cost - (asset.residual_value or Decimal(0))) / life).quantize(
        Decimal("0.01")
    )


def _commission_html(p: dict) -> str:
    chair = p.get("chair") or ""
    members = [m for m in (p.get("members") or "").split("\n") if m.strip()] or ["", ""]
    rows = (f"comisia în componenţa preşedintelui comisiei <span class='under'>{_u(chair, 30)}</span>"
            "<div class='cap'>(funcţia, numele, prenumele)</div>şi membrilor comisiei: ")  # fmt: skip
    rows += "".join(f"<span class='under'>{_u(m.strip(), 30)}</span> " for m in members)
    return rows + "<div class='cap'>(funcţia, numele, prenumele)</div>"


def mf3_writeoff(db: Session, organization_id: uuid.UUID, header: FaDocument) -> str:
    """Formular nr. MF-3 — Proces-verbal de casare a mijloacelor fixe (structura formularului oficial)."""
    asset = db.get(FixedAsset, header.fixed_asset_id)
    p = header.payload or {}
    acc = Decimal(p.get("accumulated") or 0)
    reason = WRITEOFF_REASONS.get(p.get("reason"), "")
    state = p.get("technical_state") or " — ".join(
        x for x in (reason, p.get("reason_text")) if x
    )
    od = p.get("order_date")
    body = _form_head(db, organization_id, "MF-3", True)
    body += (f"<h1>PROCES-VERBAL<br>de casare a mijloacelor fixe<br><small>nr. {_b(header.number, 5)} din "
             f"{_long_date(header.doc_date)}</small></h1>")  # fmt: skip
    body += (f"<p class='line'>În baza ordinului nr. {_b(p.get('order_no'), 5)} din "
             f"{_long_date(date.fromisoformat(od)) if od else _long_date(None)}, {_commission_html(p)}"
             "a întocmit prezentul Proces-verbal de casare a următorului obiect de mijloace fixe (grupe de obiecte):</p>")  # fmt: skip
    body += (
        "<table class='f'><tr><th>Nr. crt.</th><th>Denumirea obiectului de mijloace fixe</th><th>Nr. de inventar</th>"
        "<th>Data punerii în funcţiune</th><th>Valoarea de intrare, lei</th><th>Suma uzurii acumulate la data casării, lei</th>"
        "<th>Durata de funcţionare utilă, luni</th><th>Valoarea rămasă probabilă, lei</th></tr>"
        "<tr class='n'>" + "".join(f"<td>{i}</td>" for i in range(1, 9)) + "</tr>"
        f"<tr><td>1</td><td>{_e(asset.name)}</td><td>{_e(asset.inventory_no)}</td><td>{_d(asset.commissioning_date)}</td>"
        f"<td class='r'>{_m(asset.initial_cost)}</td><td class='r'>{_m(acc)}</td><td class='r'>{_e(asset.useful_life_months)}</td>"
        f"<td class='r'>{_m(asset.residual_value or 0)}</td></tr>"
        f"<tr><td></td><td><b>Total</b></td><td></td><td></td><td class='r'><b>{_m(asset.initial_cost)}</b></td>"
        f"<td class='r'><b>{_m(acc)}</b></td><td></td><td class='r'><b>{_m(asset.residual_value or 0)}</b></td></tr></table>"
    )
    body += (f"<p class='line'>Codul de clasificare a obiectului de mijloace fixe conform Catalogului mijloacelor fixe şi "
             f"activelor nemateriale {_b(asset.asset_code)}, categoria de proprietate {_b(p.get('property_category'), 5)}.</p>"
             f"<p class='line'>Data de fabricare (de construire) {_b(asset.manufacture_year)}, nr. paşaportului tehnic "
             f"{_b(p.get('passport_no'))}</p><p class='line'>Numărul reparaţiilor capitale {_b(p.get('capital_repairs'), 6)} "
             f"în valoare de {_b(p.get('capital_repairs_sum'))}.</p>")  # fmt: skip
    body += ("<h2 style='text-align:center'>Conţinutul de metale preţioase în obiectul de mijloace fixe (grupa de obiecte)</h2>"
             "<table class='f'><tr><th>Nr. crt.</th><th>Denumirea metalului preţios</th><th>Unitatea de măsură</th>"
             "<th>Cantitatea</th></tr><tr class='n'><td>1</td><td>2</td><td>3</td><td>4</td></tr>"
             "<tr><td></td><td></td><td></td><td></td></tr></table>")  # fmt: skip
    body += (f"<p class='line'>Starea tehnică şi motivele casării obiectului de mijloace fixe: {_b(state, 60)}</p>"
             f"<p class='line'>Obiectul de mijloace fixe este casat din <span class='under'>"
             f"{_u(p.get('place') or _name(db, Department, asset.department_id).replace('—', ''), 40)}</span></p>"
             "<div class='cap'>(denumirea secţiei, sectorului, serviciului, locului de exploatare)</div>"
             f"<p class='line'>Concluzia comisiei: {_b(p.get('conclusion'), 70)}</p>"
             f"<p class='line'>Obiectul de mijloace fixe sus-menţionat în sumă de <b>{_m(asset.initial_cost)}</b> lei se casează.</p>"
             f"<p class='line'>Documentele anexate: {_b(p.get('attachments'), 70)}</p>")  # fmt: skip
    body += ("<h2 style='text-align:center'>Cheltuieli legate de casarea obiectului de mijloace fixe</h2>"
             "<table class='f'><tr><th>Nr. crt.</th><th>Denumirea articolului de cheltuieli</th><th>Suma, lei</th>"
             "<th>Denumirea documentului</th><th>Nr. şi data documentului</th></tr>"
             "<tr><td></td><td></td><td></td><td></td><td></td></tr><tr><td></td><td><b>Total</b></td><td></td><td></td><td></td></tr></table>"
             "<h2 style='text-align:center'>Recuperări în urma casării obiectului de mijloace fixe</h2>"
             "<table class='f'><tr><th>Nr. crt.</th><th>Denumirea valorilor materiale</th><th>Unitatea de măsură</th>"
             "<th>Cantitatea</th><th>Preţul, lei</th><th>Suma, lei</th></tr>"
             "<tr><td></td><td></td><td></td><td></td><td></td><td></td></tr>"
             "<tr><td></td><td><b>Total</b></td><td></td><td></td><td></td><td></td></tr></table>")  # fmt: skip
    members = [m for m in (p.get("members") or "").split("\n") if m.strip()] or ["", ""]
    body += (f"<p class='line'>Preşedintele comisiei <span class='under'>{_u(p.get('chair'), 25)}</span> ___________________"
             "<span class='cap'> (numele, prenumele) (semnătura)</span></p><p class='line'>Membrii comisiei: "
             + "".join(f"<span class='under'>{_u(m.strip(), 25)}</span> ___________________<br>" for m in members) + "</p>")  # fmt: skip
    resp = _name(db, Person, asset.responsible_person_id, "full_name").replace("—", "")
    body += (f"<p class='line'>Obiectul de mijloace fixe sus-menţionat a fost casat din gestiunea "
             f"_______________ <span class='under'>{_u(resp, 25)}</span> ___________________</p>"
             "<div class='cap'>(funcţia) (numele, prenumele) (semnătura)</div>"
             "<p class='line'>Menţiunea contabilităţii privind înregistrarea obiectului de mijloace fixe casat: "
             f"<span class='under'>Notă contabilă</span> nr. {_b(header.number, 5)} din {_long_date(header.doc_date)}</p>"
             "<div class='cap'>(denumirea documentului, registrului)</div>"
             "<p class='line'>Contabil-şef ______________________ _________________________________</p>"
             "<div class='cap'>(semnătura) (numele, prenumele)</div><p class='line'>„____” ___________________20____</p>")  # fmt: skip
    return _form_page(f"MF-3 {header.number}", body)


def mf2_modernization(
    db: Session, organization_id: uuid.UUID, header: FaDocument
) -> str:
    """Formular nr. MF-2 — Proces-verbal de recepţie-predare a mijloacelor fixe reparate, reconstruite şi modernizate."""
    asset = db.get(FixedAsset, header.fixed_asset_id)
    p = header.payload or {}
    amount = header.amount or Decimal(0)
    cost_b = (
        Decimal(p["cost_before"])
        if p.get("cost_before")
        else asset.initial_cost - amount
    )
    life_b = p.get("life_before") if p.get("life_before") is not None else (
        (asset.useful_life_months or 0) - int(p.get("extend_life_months") or 0)) or None  # fmt: skip
    od = p.get("order_date")
    monthly = _monthly(asset, cost_b, life_b)
    body = _form_head(db, organization_id, "MF-2", True)
    body += ("<h1>PROCES-VERBAL<br>de recepţie-predare a mijloacelor fixe reparate, reconstruite şi modernizate<br>"
             f"<small>nr. {_b(header.number, 5)} din {_long_date(header.doc_date)}</small></h1>")  # fmt: skip
    body += (f"<p class='line'>Conform comenzii nr. {_b(p.get('order_no'), 5)} din "
             f"{_long_date(date.fromisoformat(od)) if od else _long_date(None)}, s-a aflat în reparaţie, reconstruire, "
             f"modernizare planificată (neplanificată) {_b(p.get('planned'), 30)} următorul obiect de mijloace fixe:</p>")  # fmt: skip
    body += (
        "<table class='f'><tr><th>Denumirea obiectului de mijloace fixe</th><th>Nr. de inventar</th>"
        "<th>Codul de clasificare a obiectului de mijloace fixe conform Catalogului mijloacelor fixe şi activelor nemateriale</th>"
        "<th>Data punerii în funcţiune</th><th>Valoarea de intrare până la reparaţie, reconstruire, modernizare, lei</th>"
        "<th>Durata de funcţionare utilă până la reparaţie, reconstruire, modernizare, luni</th>"
        "<th>Valoarea rămasă probabilă până la reparaţie, reconstruire, modernizare, lei</th>"
        "<th>Suma uzurii lunare până la reparaţie, reconstruire, modernizare, lei</th></tr>"
        "<tr class='n'>" + "".join(f"<td>{i}</td>" for i in range(1, 9)) + "</tr>"
        f"<tr><td>{_e(asset.name)}</td><td>{_e(asset.inventory_no)}</td><td>{_b(asset.asset_code, 6)}</td>"
        f"<td>{_d(asset.commissioning_date)}</td><td class='r'>{_m(cost_b)}</td><td class='r'>{_b(life_b, 4)}</td>"
        f"<td class='r'>{_m(asset.residual_value or 0)}</td>"
        f"<td class='r'>{_m(monthly) if monthly is not None else '_____'}</td></tr></table>"
    )
    df, dt = p.get("work_from"), p.get("work_to")
    body += (f"<p class='line'>Reparaţia (reconstruirea, modernizarea) obiectului de mijloace fixe s-a efectuat de către "
             f"<span class='under'>{_u(p.get('executor') or _name(db, Counterparty, header.counterparty_id).replace('—', ''), 50)}</span></p>"
             "<div class='cap'>(denumirea secţiei, sectorului, serviciului, furnizorului)</div>"
             f"<p class='line'>de la {_long_date(date.fromisoformat(df)) if df else _long_date(None)} până la "
             f"{_long_date(date.fromisoformat(dt)) if dt else _long_date(None)}</p>"
             "<p class='line'>Lucrările privind reparaţia (reconstruirea, modernizarea) obiectului de mijloace fixe prevăzute "
             f"în situaţia de defecte au fost executate integral (parţial) {_b(p.get('works_not_done'), 50)}</p>"
             "<div class='cap'>(se indică lucrările care nu au fost executate)</div>"
             "<p class='line'>După terminarea reparaţiei, reconstrucţiei, modernizării obiectul de mijloace fixe a trecut "
             f"încercările respective şi a fost pus în funcţiune în <span class='under'>"
             f"{_u(p.get('place') or _name(db, Department, asset.department_id).replace('—', ''), 40)}</span> pe data de "
             f"{_long_date(header.doc_date)}</p><div class='cap'>(denumirea secţiei, sectorului, serviciului, locului de exploatare)</div>"
             "<p class='line'>Modificările caracteristicilor obiectului de mijloace fixe generate de reparaţia, reconstruirea, "
             f"modernizarea acestuia: {_b(p.get('changes') or header.note, 60)}</p>"
             "<p class='line'>A predat ____________________________ __________________________ __________________</p>"
             "<div class='cap'>(funcţia) (numele, prenumele) (semnătura)</div>"
             "<p class='line'>A primit ____________________________ __________________________ __________________</p>"
             "<div class='cap'>(funcţia) (numele, prenumele) (semnătura)</div>")  # fmt: skip
    body += ("<h2 style='text-align:center'>NOTĂ</h2><p class='line'>1. Costul de deviz al volumului de lucrări executate "
             "efectiv: lei</p><p class='line'>&nbsp;&nbsp;Reparaţie capitală ____________________________</p>"
             "<p class='line'>&nbsp;&nbsp;Reconstruire _________________________________</p>"
             f"<p class='line'>&nbsp;&nbsp;Modernizare {_b(p.get('estimate'), 30)}</p>"
             "<p class='line'>Persoana responsabilă ____________ _______________________________ ______________</p>"
             "<div class='cap'>(funcţia) (numele, prenumele) (semnătura)</div>"
             "<p class='line'>2. Costul efectiv: lei</p><p class='line'>&nbsp;&nbsp;Reparaţie capitală _____________________________</p>"
             "<p class='line'>&nbsp;&nbsp;Reconstruire _________________________________</p>"
             f"<p class='line'>&nbsp;&nbsp;Modernizare <b>{_m(amount)}</b></p>"
             "<p class='line'>Contabil-şef ___________________________ ______________</p>"
             "<div class='cap'>(numele, prenumele) (semnătura)</div>")  # fmt: skip
    return _form_page(f"MF-2 {header.number}", body)


def mf6_card(db: Session, organization_id: uuid.UUID, asset: FixedAsset) -> str:
    """Formular nr. MF-6 — Fişa de evidenţă a mijloacelor fixe (structura formularului oficial)."""
    docs = db.scalars(
        select(FaDocument).where(FaDocument.organization_id == organization_id, FaDocument.fixed_asset_id == asset.id,
                                 FaDocument.status != "cancelled").order_by(FaDocument.doc_date, FaDocument.created_at)
    ).all()  # fmt: skip
    entry = next(
        (
            d
            for d in docs
            if d.kind
            in ("receipt", "equipment_receipt", "construction_receipt", "acceptance")
        ),
        None,
    )
    acc_code = _name(db, Account, asset.account_id, "code").replace("—", "")
    # contul în care se trece uzura calculată: contul de cheltuieli al fișei; la ONG cu fond — 341 (fondul)
    dep_code = "341" if asset.fund_managed else _name(db, Account, asset.expense_account_id, "code").replace("—", "")
    monthly = _monthly(asset)
    body = _form_head(db, organization_id, "MF-6", False)
    body += f"<h1>FIŞA<br>de evidenţă a mijloacelor fixe<br><small>nr. {_b(asset.inventory_no, 5)} din {_long_date(asset.commissioning_date)}</small></h1>"
    body += (f"<p class='line' style='text-align:center'><span class='under' style='min-width:70%'>{_e(asset.name)}</span></p>"
             "<div class='cap'>(denumirea completă şi destinaţia utilizării mijlocului fix)</div>"
             "<p class='line' style='text-align:center'><span class='under' style='min-width:70%'>&nbsp;</span></p>"
             "<div class='cap'>(denumirea uzinei producătoare)</div>"
             f"<p class='line' style='text-align:center'><span class='under' style='min-width:70%'>&nbsp;</span></p>"
             "<div class='cap'>(modelul, tipul, marca)</div>")  # fmt: skip
    place = _name(db, Department, asset.department_id).replace("—", "") or (
        asset.location or ""
    )
    body += (
        "<table class='f'><tr><th rowspan=2>Locul de exploatare</th><th rowspan=2>Contul, subcontul</th><th colspan=2>Numărul</th>"
        "<th colspan=2>Documentul de intrare</th><th rowspan=2>Valoarea de intrare, lei</th>"
        "<th rowspan=2>Durata de funcţionare utilă, luni</th><th rowspan=2>Valoarea rămasă probabilă, lei</th></tr>"
        "<tr><th>de inventar</th><th>paşaportului tehnic</th><th>numărul</th><th>data</th></tr>"
        "<tr class='n'>" + "".join(f"<td>{i}</td>" for i in range(1, 10)) + "</tr>"
        f"<tr><td>{escape(place or '')}</td><td>{_e(acc_code)}</td><td>{_e(asset.inventory_no)}</td><td></td>"
        f"<td>{_e(entry.number) if entry else ''}</td><td>{_d(entry.doc_date) if entry else ''}</td>"
        f"<td class='r'>{_m(asset.initial_cost)}</td><td class='r'>{_e(asset.useful_life_months)}</td>"
        f"<td class='r'>{_m(asset.residual_value)}</td></tr></table>"
    )
    body += (
        "<table class='f'><tr><th colspan=3>Uzura</th><th rowspan=2>Codul conform Catalogului mijloacelor fixe şi activelor "
        "nemateriale</th><th rowspan=2>Categoria de proprietate pentru calcularea uzurii în scopuri fiscale</th>"
        "<th rowspan=2>Data de fabricare (de construire)</th><th colspan=3>Se completează pentru mijloace de transport</th></tr>"
        "<tr><th>Suma uzurii lunare, lei</th><th>Contul în care se trece uzura calculată</th><th>Codul de evidenţă analitică "
        "conform raportului statistic 5C</th><th>numărul motorului</th><th>numărul şasiului</th><th>numărul de înmatriculare</th></tr>"
        "<tr class='n'>" + "".join(f"<td>{i}</td>" for i in range(10, 19)) + "</tr>"
        f"<tr><td class='r'>{_m(monthly) if monthly is not None else ''}</td><td>{escape(dep_code)}</td><td></td>"
        f"<td>{_e(asset.asset_code) if asset.asset_code else ''}</td><td></td><td>{_e(asset.manufacture_year) if asset.manufacture_year else ''}</td>"
        "<td></td><td></td><td></td></tr></table>"
    )
    body += ("<table class='f'><tr><th colspan=3>Conţinutul de metale preţioase</th><th colspan=4>Caracteristica concisă "
             "individuală a obiectului</th></tr><tr><th>denumirea metalului preţios</th><th>unitatea de măsură</th>"
             "<th>cantitatea</th><th>denumirea elementelor principale</th><th>debit nominal, m3/h</th><th>consum, KW</th>"
             "<th>dimensiuni, mm</th></tr><tr><td></td><td></td><td></td><td></td><td></td><td></td><td></td></tr></table>")  # fmt: skip
    moves = [
        d
        for d in docs
        if d.kind in ("movement", "writeoff", "anm_transfer", "install_transfer")
    ]
    mrows = (
        "".join(
            f"<tr><td>{i}</td><td>{_e(d.number)} din {_d(d.doc_date)}</td><td>{_e(KINDS.get(d.kind, d.kind))}</td>"
            f"<td>{_name(db, Department, d.department_to_id).replace('—', '')} {escape((d.payload or {}).get('location_to') or '')}</td>"
            f"<td>{_name(db, Person, d.person_to_id, 'full_name').replace('—', '')}</td></tr>"
            for i, d in enumerate(moves, start=1)
        )
        or "<tr><td></td><td></td><td></td><td></td><td></td></tr>"
    )
    body += ("<h2 style='text-align:center'>Mişcări interne, ieşiri (casare, vânzare, transmitere cu titlu gratuit etc.)</h2>"
             "<table class='f'><tr><th>Nr. crt.</th><th>numărul şi data documentului</th><th>tipul operaţiunii</th>"
             "<th>secţia, sectorul, subdiviziunea, serviciul, unde s-a transmis obiectul</th><th>numele, prenumele gestionarului</th></tr>"
             "<tr class='n'><td>1</td><td>2</td><td>3</td><td>4</td><td>5</td></tr>" + mrows + "</table>")  # fmt: skip
    mods = [d for d in docs if d.kind == "modernization"]
    modrows = (
        "".join(
            f"<tr><td>{i}</td><td>Modernizare</td><td>{_e(d.number)} din {_d(d.doc_date)}</td><td class='r'>{_m(d.amount)}</td>"
            "<td></td><td></td><td></td></tr>"
            for i, d in enumerate(mods, start=1)
        )
        or "<tr><td></td><td></td><td></td><td></td><td></td><td></td><td></td></tr>"
    )
    body += ("<table class='f'><tr><th rowspan=2>Nr. crt.</th><th colspan=3>Construcţii anexe, reconstrucţii, modernizări</th>"
             "<th colspan=3>Reparaţii (curente sau capitale)</th></tr><tr><th>tipul operaţiunii</th><th>numărul şi data "
             "documentului</th><th>suma, lei</th><th>tipul reparaţiei</th><th>numărul şi data documentului</th><th>suma, lei</th></tr>"
             "<tr class='n'>" + "".join(f"<td>{i}</td>" for i in range(1, 8)) + "</tr>" + modrows + "</table>")  # fmt: skip
    revs = []
    for d in docs:
        if d.kind != "depreciation_params":
            continue
        old, new = (
            (d.payload or {}).get("old") or {},
            (d.payload or {}).get("new") or {},
        )
        if "useful_life_months" in new and str(old.get("useful_life_months")) != str(
            new.get("useful_life_months")
        ):
            revs.append(
                (d, old.get("useful_life_months"), new.get("useful_life_months"))
            )
    rrows = (
        "".join(
            f"<tr><td>{i}</td><td></td><td></td><td></td><td class='r'>{_e(o)}</td><td class='r'>{_e(n)}</td>"
            f"<td class='r'>{_m(_monthly(asset, life=int(n))) if _monthly(asset, life=int(n)) is not None else ''}</td></tr>"
            for i, (d, o, n) in enumerate(revs, start=1)
        )
        or "<tr><td></td><td></td><td></td><td></td><td></td><td></td><td></td></tr>"
    )
    body += ("<table class='f'><tr><th rowspan=2>Nr. crt.</th><th colspan=3>Reevaluări</th><th colspan=3>Revizuirea duratei de "
             "funcţionare utilă</th></tr><tr><th>numărul şi data documentului</th><th>coeficientul de reevaluare</th>"
             "<th>suma ecartului (reducerii) de reevaluare, lei</th><th>durata de funcţionare utilă până la revizuire</th>"
             "<th>durata de funcţionare utilă după revizuire</th><th>suma uzurii lunare după revizuire, lei</th></tr>"
             "<tr class='n'>" + "".join(f"<td>{i}</td>" for i in range(8, 15)) + "</tr>" + rrows + "</table>")  # fmt: skip
    body += ("<table class='f'><tr><th colspan=3>Parcursul sau timpul de lucru de la începutul exploatării</th></tr>"
             "<tr><th>anul</th><th>km</th><th>ore</th></tr><tr><td></td><td></td><td></td></tr></table>"
             "<p class='line'>Fişa completată de ____________ ____________________ _________________</p>"
             "<div class='cap'>(funcţia) (numele, prenumele) (semnătura)</div><p class='line'>„____” ______________20____</p>")  # fmt: skip
    return _form_page(f"MF-6 {asset.inventory_no}", body)
