"""Formularul tipărit al acordului la prelucrarea datelor personale, după macheta din 1C
(Documents.СогласиеНаОбработкуПерсональныхДанных, ПФ_MXL): preambul, p. 1–6, datele operatorului și ale subiectului.
Trimiterile la legea rusă din machetă sunt înlocuite cu Legea nr. 133/2011 privind protecția datelor cu caracter personal."""

import io

from sqlalchemy.orm import Session

from app.core import crypto
from app.l5.models import PdConsent
from app.payroll.models import Person
from app.workspaces.models import Organization

LAW = "Legea nr. 133/2011 privind protecția datelor cu caracter personal"
PURPOSES = ["executarea contractului individual de muncă;", "asigurarea securității personale, protecția vieții și sănătății salariatului;",
            "desfășurarea activității financiar-economice a organizației;", "altele (se cere indicarea precisă a scopurilor)."]
DATA = ["data și locul nașterii;", "informații biografice;", "informații despre educație (instituție de învățământ, timp de studiu, calificări atribuite);",
        "informații despre locurile de muncă (orașul, numele organizației, funcția, termenii de muncă);",
        "informații despre starea civilă, copii (nume de familie, numele, patronimicul, data nașterii);", "informații despre locul înregistrării, reședința;",
        "informații de contact;", "informații despre înregistrarea fiscală (cod fiscal);", "informații despre înregistrarea la CNAS (cod personal de asigurări sociale);",
        "informații despre conturile bancare deschise;", "altele (se cere indicarea precisă)."]
ACTIONS = ["colectare;", "sistematizare;", "acumulare;", "stocare;", "precizare (actualizare, modificare);", "utilizare;", "răspândire/transmitere;",
           "blocare;", "distrugere;", "altele (necesară indicarea precisă)."]


def _d(x) -> str:
    return x.strftime("%d.%m.%Y") if x else ""


def to_pdf(db: Session, c: PdConsent) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    from app.l7.tabular import _register_fonts

    font, bold = _register_fonts()
    p = lambda s, f=font, sz=10, al=4, ind=0: Paragraph(str(s), ParagraphStyle("x", fontName=f, fontSize=sz, leading=sz + 3, alignment=al, leftIndent=ind))  # noqa: E731
    person, org = db.get(Person, c.person_id), db.get(Organization, c.organization_id)
    period = f"de la {_d(c.received_date)} până la {_d(c.valid_until)}." if c.valid_until else f"de la {_d(c.received_date)}, nelimitat."
    resp = c.responsible or "____________________"
    story = [p("Acord la procesarea datelor personale", bold, 13, 1), Spacer(1, 2 * mm),
             p(f"Nr. {c.number or '___'} din {_d(c.received_date)}", font, 10, 1), Spacer(1, 5 * mm),
             p(f"{person.full_name}, numit în continuare „Subiect de date personale”, permite organizației {org.name}, în persoana responsabilului "
               f"pentru prelucrarea datelor personale {resp}, în continuare „Operator”, prelucrarea datelor personale menționate mai jos, "
               "în condițiile următoare:"), Spacer(1, 3 * mm),
             p(f"1. În conformitate cu {LAW}, subiectul datelor personale își dă consimțământul la prelucrarea de către Operator a datelor sale personale în scopul:")]
    story += [p("– " + x, ind=8 * mm) for x in PURPOSES]
    story += [p("2. Lista datelor cu caracter personal pentru prelucrarea cărora este dat consimțământul (subliniați necesarul):")]
    story += [p("– " + x, ind=8 * mm) for x in DATA]
    story += [p("3. Operatorul are dreptul de a efectua următoarele acțiuni cu datele personale indicate mai sus prin prelucrarea automatizată "
                "și prin prelucrarea fără utilizarea mijloacelor de automatizare (subliniați necesarul):")]
    story += [p("– " + x, ind=8 * mm) for x in ACTIONS]
    story += [p(f"4. Subiectul datelor personale are dreptul de acces la datele sale personale în modul stabilit de {LAW}."),
              p(f"5. Termenul de acțiune al prezentului acord este determinat pentru perioada: {period}"),
              p("6. Acordul poate fi revocat de mine în orice timp în temeiul cererii mele scrise."), Spacer(1, 6 * mm),
              p("Datele despre operatorul datelor personale:", bold),
              p(f"Denumirea organizației: {org.name} (cod fiscal {org.idno})"), p(f"Adresa operatorului: {c.operator_address or ''}"),
              p(f"Responsabilul pentru procesarea datelor personale: {c.responsible or ''}"), Spacer(1, 4 * mm),
              p("Subiectul datelor personale:", bold), p(f"Numele, prenumele: {person.full_name}"), p(f"Adresa: {c.subject_address or ''}"),
              p(f"Datele b/i: {crypto.decrypt(c.id_document_enc) if c.id_document_enc else ''}"), Spacer(1, 12 * mm),
              p(f"__________________ (semnătura)          {person.full_name}", al=0)]
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=15 * mm, topMargin=15 * mm, bottomMargin=15 * mm).build(story)
    return buf.getvalue()
