"""Notificarea IRM19 — angajările și încetările raporturilor de muncă din lună.

Sursa: contractele CIM ale organizației cu `start_date` în luna raportată. Codul evenimentului
(clasificatorul din anexa la Ordinul MF nr. 126 din 04.10.2017): `01` — angajare pe perioadă
nedeterminată, `05` — angajare pe perioadă determinată (contractul are dată de sfârșit).
Încetări: ordinele de concediere din lună (cod `02`, temeiul din ordin — codul din cifre de la
începutul câmpului „motiv”, ex. „114 …”) și contractele CIM care se încheie în lună fără a fi
continuate (transfer). Structura XML: docs/exemple-fisc/irm19.xml.
"""

import uuid
from dataclasses import dataclass, field
import re
from datetime import date, timedelta
from xml.etree import ElementTree as ET

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import crypto
from app.core import fisc_xml as fx
from app.core.enums import ContractType
from app.month_close.depreciation import month_bounds
from app.l5.models import HrOrder
from app.payroll.models import Contract, Person
from app.workspaces.models import Organization

EVENTS = {
    "01": "ANGAJARE PE PERIOADĂ NEDETERMINATĂ",
    "02": "ÎNCETAREA RAPORTURILOR DE MUNCĂ",
    "05": "ANGAJARE PE PERIOADĂ DETERMINATĂ",
}


@dataclass
class Irm19Row:
    no: int
    full_name: str
    idnp: str
    cpas: str | None
    event_code: str | None
    event_date: date
    date_from: date | None = None
    date_to: date | None = None
    category: str = ""
    reason_code: str | None = None
    reason: str | None = None


@dataclass
class Irm19:
    year: int
    month: int
    organization: Organization
    rows: list[Irm19Row] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def build(db: Session, organization_id: uuid.UUID, year: int, month: int) -> Irm19:
    start, end = month_bounds(year, month)
    report = Irm19(year=year, month=month, organization=db.get(Organization, organization_id))
    found = db.execute(
        select(Contract, Person)
        .join(Person, Person.id == Contract.person_id)
        .where(
            Person.organization_id == organization_id,
            Contract.type == ContractType.cim,
            Contract.start_date.between(start, end),
        )
        .order_by(Contract.start_date, Person.full_name)
    ).all()
    def category(c: Contract) -> str:
        return {"intern": "Cumul intern", "extern": "Cumul extern"}.get(c.cumul_kind or "", "Funcția de bază")

    def add(person: Person, contract: Contract, code: str, when: date, reason: str | None = None) -> None:
        idnp = crypto.decrypt(person.idnp_enc)
        m = re.match(r"\s*(\d{2,4})", reason or "")
        report.rows.append(Irm19Row(len(report.rows) + 1, person.full_name, idnp, person.cpas, code, when,
                                    contract.start_date, contract.end_date, category(contract),
                                    m.group(1) if m else None, reason))
        if not (len(idnp) == 13 and idnp.isdigit()):
            report.errors.append(f"{person.full_name}: IDNP lipsă sau incorect")

    def follows(person_id: uuid.UUID, day: date) -> bool:
        """Există alt CIM al persoanei care începe în ziua dată (transfer = continuarea raporturilor)."""
        return db.scalar(select(Contract.id).where(Contract.person_id == person_id, Contract.type == ContractType.cim,
                                                   Contract.start_date == day).limit(1)) is not None

    def preceded(person_id: uuid.UUID, day: date) -> bool:
        return db.scalar(select(Contract.id).where(Contract.person_id == person_id, Contract.type == ContractType.cim,
                                                   Contract.end_date == day - timedelta(days=1)).limit(1)) is not None

    for contract, person in found:
        if contract.parent_contract_id or preceded(person.id, contract.start_date):  # acord adițional / transfer
            continue
        add(person, contract, "05" if contract.end_date else "01", contract.start_date)
    seen: set[uuid.UUID] = set()
    for order, contract, person in db.execute(
        select(HrOrder, Contract, Person)
        .join(Contract, Contract.id == HrOrder.contract_id)
        .join(Person, Person.id == HrOrder.person_id)
        .where(HrOrder.organization_id == organization_id, HrOrder.kind == "dismissal", HrOrder.order_date.between(start, end))
        .order_by(HrOrder.order_date, Person.full_name)
    ).all():
        seen.add(contract.id)
        add(person, contract, "02", contract.end_date or order.order_date, order.reason)
    for contract, person in db.execute(
        select(Contract, Person)
        .join(Person, Person.id == Contract.person_id)
        .where(Person.organization_id == organization_id, Contract.type == ContractType.cim, Contract.end_date.between(start, end))
        .order_by(Contract.end_date, Person.full_name)
    ).all():
        if contract.id in seen or contract.parent_contract_id or follows(person.id, contract.end_date + timedelta(days=1)):
            continue
        add(person, contract, "02", contract.end_date, "Expirarea termenului contractului")
    return report


def to_xml(report: Irm19) -> bytes:
    org = report.organization
    root = ET.Element("dec", {"TypeName": "irm19"})
    fisc = fx.sub(root, "fiscCod")
    fx.sub(fisc, "fiscal", org.idno)
    fx.sub(fisc, "name", org.name)
    fx.sub(fisc, "cnas", org.cnas_code)
    fx.sub(fisc, "fisc", org.sfs_office, title="")
    fx.sub(fisc, "email")
    fx.sub(fisc, "telefon")
    fx.sub(root, "dataPrezent")
    ds = fx.sub(fx.sub(root, "table"), "ds")
    fx.sub(ds, "primara", 1)
    fx.sub(ds, "corectare", 0)
    fx.sub(root, "dlncds")
    dyn = fx.sub(root, "dinamicTable")
    for line, n in enumerate(report.rows or [None], start=1):
        r = fx.sub(dyn, "row", line=str(line))
        fx.sub(r, "c1", n.no if n else line)
        fx.sub(r, "c2", n.full_name if n else None)
        fx.sub(r, "c3", n.idnp if n else None)
        fx.sub(r, "c4", n.cpas if n else None)
        fx.sub(r, "c5", title="")
        fx.sub(r, "c6")
        fx.sub(r, "c7")
        if n and n.event_code:
            fx.sub(r, "c8", n.event_code, title=f"{n.event_code}, {EVENTS[n.event_code]}")
        else:
            fx.sub(r, "c8", title="")
        if n and n.reason_code:
            fx.sub(r, "c9", n.reason_code, title=n.reason or "")
        else:
            fx.sub(r, "c9", title="")
        fx.sub(r, "c10", fx.date_text(n.event_date) if n else None)
        fx.sub(r, "c11", title="")
        fx.sub(r, "c12")
    return fx.serialize(root)
