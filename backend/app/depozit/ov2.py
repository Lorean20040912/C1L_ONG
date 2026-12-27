"""Fișa de evidență a obiectelor de mică valoare — formularul interdepartamental tipizat nr. OV-2
(aprobat prin hotărârea D.S. al Republicii Moldova nr. 08 din 12.04.1995), pe angajat: eliberat / restituit /
proces-verbal de scoatere din uz, din documentele de dare în exploatare, returnare și retragere OMVSD."""

import uuid
from html import escape

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.depozit.models import DepAsset, DepDoc, DepLine
from app.documents.models import Document
from app.payroll.models import Contract, Person
from app.workspaces.models import Organization

CSS = (
    "body{font:11px/1.3 Arial,sans-serif;margin:10mm;color:#000}table{border-collapse:collapse;width:100%}"
    ".f td,.f th{border:1px solid #000;padding:3px 4px;vertical-align:top}.f th{font-weight:normal;font-size:10px}"
    ".r{text-align:right}.c{text-align:center}.u{display:inline-block;min-width:240px;border-bottom:1px solid #000}"
    ".ru{color:#444}.hdr{display:flex;justify-content:space-between;gap:20px}h1{font-size:14px;margin:4px 0;text-align:center}"
    "@page{size:A4 landscape;margin:8mm}@media print{button{display:none}}"
)


def _d(x) -> str:
    return x.strftime("%d.%m.%Y") if x else ""


def _q(x) -> str:
    if x is None:
        return "1"
    s = f"{x:.3f}".rstrip("0").rstrip(".")
    return s.replace(".", ",")


def rows_for(db: Session, organization_id: uuid.UUID, person_id: uuid.UUID) -> list[dict]:
    posted = (select(DepLine, DepDoc, Document).join(DepDoc, DepDoc.id == DepLine.dep_doc_id)
              .join(Document, Document.id == DepDoc.document_id)
              .where(DepDoc.organization_id == organization_id, Document.is_posted.is_(True), DepLine.asset_id.is_not(None)))  # fmt: skip
    issued = db.execute(posted.where(DepDoc.kind == "omvsd_commission", DepDoc.params["person_id"].astext == str(person_id))
                        .order_by(Document.doc_date, Document.doc_number)).all()  # fmt: skip
    out = []
    for ln, _dd, doc in issued:
        a = db.get(DepAsset, ln.asset_id)
        # restituirea: primul document de returnare / retragere după această eliberare și înaintea următoarei eliberări
        # a aceluiași obiect (altui angajat); ordinea în aceeași zi — după data creării documentului
        after = ((Document.doc_date > doc.doc_date)
                 | ((Document.doc_date == doc.doc_date) & (Document.created_at >= doc.created_at)))  # fmt: skip
        nxt = db.execute(posted.where(DepDoc.kind == "omvsd_commission", DepLine.asset_id == ln.asset_id, after,
                                      Document.id != doc.id).order_by(Document.doc_date, Document.created_at)).first()  # fmt: skip
        q = posted.where(DepDoc.kind.in_(("omvsd_return", "omvsd_retire")), DepLine.asset_id == ln.asset_id, after)
        if nxt is not None:
            nd = nxt[2]
            q = q.where((Document.doc_date < nd.doc_date) | ((Document.doc_date == nd.doc_date) & (Document.created_at < nd.created_at)))
        back = db.execute(q.order_by(Document.doc_date, Document.created_at)).first()
        row = {"name": a.name, "nom": a.inventory_no, "issued_on": doc.doc_date, "qty": ln.quantity,
               "back_on": None, "back_qty": None, "act_no": "", "act_date": None,
               "life": f"{a.norm_months} luni" if a.norm_months else ""}  # fmt: skip
        if back:
            bln, bdd, bdoc = back
            row["back_on"], row["back_qty"] = bdoc.doc_date, bln.quantity
            if bdd.kind == "omvsd_retire":
                row["act_no"], row["act_date"] = bdoc.doc_number or "", bdoc.doc_date
        out.append(row)
    return out


def render(db: Session, organization_id: uuid.UUID, person_id: uuid.UUID) -> str:
    org = db.get(Organization, organization_id)
    person = db.scalar(select(Person).where(Person.id == person_id, Person.organization_id == organization_id))
    if person is None:
        raise LookupError("Persoana nu a fost găsită")
    position = db.scalar(select(Contract.position).where(Contract.person_id == person_id).order_by(Contract.start_date.desc()))
    rows = rows_for(db, organization_id, person_id)
    body_rows = "".join(
        f"<tr><td>{escape(r['name'])}</td><td>{escape(r['nom'])}</td><td>{_d(r['issued_on'])}</td><td class='r'>{_q(r['qty'])}</td>"
        f"<td></td><td>{_d(r['back_on'])}</td><td class='r'>{_q(r['back_qty']) if r['back_on'] else ''}</td><td></td>"
        f"<td>{escape(r['act_no'])}</td><td>{_d(r['act_date'])}</td><td>{escape(r['life'])}</td><td></td></tr>"
        for r in rows
    ) + "<tr>" + "<td>&nbsp;</td>" * 12 + "</tr>"
    head = (
        "<tr><th colspan='2'>Obiectul <span class='ru'>/ Предмет</span></th><th colspan='3'>Eliberat <span class='ru'>/ Выдано</span></th>"
        "<th colspan='3'>Restituit <span class='ru'>/ Возвращено</span></th><th colspan='2'>Proces-verbal de scoatere din uz "
        "<span class='ru'>/ Акт выбытия</span></th><th rowspan='2'>Durata de serviciu <span class='ru'>/ Срок службы</span></th>"
        "<th rowspan='2'>Număr fişă tehnică <span class='ru'>/ Номер паспорта</span></th></tr>"
        "<tr><th>denumirea, marca, dimensiunea <span class='ru'>/ наименование, размер, марка</span></th>"
        "<th>poziţie nomenclator <span class='ru'>/ номенклатурный номер</span></th><th>data <span class='ru'>/ дата</span></th>"
        "<th>cantitatea <span class='ru'>/ количество</span></th><th>Semnătura angajatului (şef brigadă) <span class='ru'>/ подпись "
        "работника (бригадира)</span></th><th>data <span class='ru'>/ дата</span></th><th>cantitatea <span class='ru'>/ количество</span></th>"
        "<th>semnătura magazierului <span class='ru'>/ подпись кладовщика</span></th><th>număr <span class='ru'>/ номер</span></th>"
        "<th>data <span class='ru'>/ дата</span></th></tr><tr class='c'>" + "".join(f"<td>{i}</td>" for i in range(1, 13)) + "</tr>"
    )
    body = (
        f"<div class='hdr'><div><span class='u'>{escape(org.name)}</span><br><span class='ru'>unitatea / предприятие</span></div>"
        "<div class='r'>Formular interdepartamental tipizat Nr. OV-2<br><span class='ru'>Типовая междуведомственная форма № МБ-2</span><br>"
        "Aprobat prin hotărîrea D.S. al Republicii Moldova Nr. 08 din 12 aprilie a. 1995<br>Cod CDUM 031033</div></div>"
        "<h1>FIŞA<br>de evidenţă a obiectelor de mică valoare<br><span class='ru'>КАРТОЧКА учета малоценных и быстроизнашивающихся "
        "предметов</span></h1>"
        f"<div class='hdr'><div>Numele, prenumele <span class='ru'>/ Фамилия, И., О.</span> <span class='u'>{escape(person.full_name)}</span><br>"
        f"Meseria, funcţia <span class='ru'>/ Профессия, должность</span> <span class='u'>{escape(position or '')}</span></div>"
        "<table class='f' style='width:auto'><tr><th>Atelier, secţie, sector</th><th>Magazie</th><th>Număr matricol</th></tr>"
        f"<tr><td>&nbsp;</td><td>&nbsp;</td><td>{escape(person.tab_number or '')}</td></tr></table></div><br>"
        f"<table class='f'>{head}{body_rows}</table>"
    )
    return (f"<!doctype html><html lang='ro'><head><meta charset='utf-8'><title>OV-2 {escape(person.full_name)}</title>"
            f"<style>{CSS}</style></head><body><button onclick='window.print()'>Tipărește</button>{body}</body></html>")  # fmt: skip
