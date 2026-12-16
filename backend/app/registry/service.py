"""Identificarea după IDNO: denumirea, forma, adresa, conducătorul și statutul de plătitor TVA."""

from dataclasses import asdict, dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.registry.importer import entity_type_of
from app.registry.models import RegistryCompany, RegistryImport

ENTITY_LABELS = {
    "srl": "SRL", "sa": "SA", "ii": "Întreprindere individuală", "gt": "Gospodărie țărănească",
    "ngo_association": "Asociație obștească", "ngo_foundation": "Fundație / instituție privată",
    "ngo_other": "Altă organizație necomercială", "other": "Altă formă",
}  # fmt: skip


@dataclass
class CompanyInfo:
    idno: str
    name: str
    legal_form: str | None
    entity_type: str
    entity_label: str
    address: str | None
    cuatm: str | None
    director: str | None
    caem: str | None
    registered_on: date | None
    liquidated_on: date | None
    active: bool
    vat_payer: bool | None  # None: lista SFS nu e încărcată
    vat_registered_on: date | None
    vat_cancelled_on: date | None
    registry_as_of: date | None
    vat_as_of: date | None
    source: str | None

    def as_dict(self) -> dict:
        return asdict(self)


LEGAL_FORM_LABELS = {
    "srl": "Societate cu răspundere limitată (SRL)", "sa": "Societate pe acțiuni (SA)",
    "ii": "Întreprindere individuală (ÎI)", "gt": "Gospodărie țărănească (GȚ)",
    "ngo_association": "Asociație obștească",
}  # fmt: skip


def pays_vat(db: Session, cp) -> bool:
    """Contrapartida e plătitor de TVA: are cod TVA, e marcată, sau e în lista SFS (fără anulare)."""
    if (cp.vat_code or "").strip() or cp.vat_payer:
        return True
    info = lookup(db, cp.idno) if cp.idno else None
    return bool(info and info.vat_payer)


def fill_organization(db: Session, org, profile_cls) -> bool:
    """Completează rechizitele goale ale organizației din registru (forma, CUATM, conducătorul, adresa, data înregistrării)."""
    info = lookup(db, org.idno or "")
    if info is None:
        return False
    et = org.entity_type.value if hasattr(org.entity_type, "value") else str(org.entity_type)
    if not org.legal_form:
        if et == "ngo_foundation":
            org.legal_form = "Instituție privată" if "privat" in (info.legal_form or "").lower() else "Fundație"
        else:
            org.legal_form = LEGAL_FORM_LABELS.get(et if info.entity_type == et else "", None)
    org.cuatm = org.cuatm or info.cuatm
    org.director_name = org.director_name or (info.director.title() if info.director else None)
    prof = db.get(profile_cls, org.id)
    if prof is None:
        prof = profile_cls(organization_id=org.id)
        db.add(prof)
    prof.legal_address = prof.legal_address or info.address
    prof.registration_date = prof.registration_date or info.registered_on
    prof.registration_authority = prof.registration_authority or "Agenția Servicii Publice"
    return True


def sources(db: Session) -> dict[str, RegistryImport]:
    return {r.kind: r for r in db.scalars(select(RegistryImport))}


def lookup(db: Session, idno: str) -> CompanyInfo | None:
    row = db.get(RegistryCompany, idno.strip())
    if row is None:
        return None
    src = sources(db)
    vat_loaded = "vat_payers" in src
    vat_payer = (row.vat_registered_on is not None and row.vat_cancelled_on is None) if vat_loaded else None
    vat_as_of = src["vat_payers"].as_of if vat_loaded else None
    if vat_payer is False and row.registered_on and vat_as_of and row.registered_on > vat_as_of:
        vat_payer = None  # înregistrată după lista SFS: statutul TVA nu se cunoaște din datele deschise
    reg = src.get(row.source or "") or src.get("rsud")
    et = entity_type_of(row.legal_form, row.source)
    return CompanyInfo(
        idno=row.idno, name=row.vat_name if row.source == "sfs_tva" else row.name, legal_form=row.legal_form,
        entity_type=et, entity_label=ENTITY_LABELS[et], address=row.address, cuatm=row.cuatm, director=row.director,
        caem=row.caem, registered_on=row.registered_on, liquidated_on=row.liquidated_on,
        active=row.liquidated_on is None, vat_payer=vat_payer, vat_registered_on=row.vat_registered_on,
        vat_cancelled_on=row.vat_cancelled_on, registry_as_of=reg.as_of if reg else None,
        vat_as_of=vat_as_of, source=row.source,
    )  # fmt: skip
