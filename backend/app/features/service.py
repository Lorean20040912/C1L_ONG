"""Profilurile: ce pornește fiecare răspuns din expert și ce e activ la o dată (docs/13 §3)."""

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalogs.models import Account
from app.core.enums import AccountingMethod, AccountKind, EntityType
from app.features.models import CoaTemplate, Feature, OrganizationFeature

SINGLE_ENTRY_TYPES = {EntityType.ii, EntityType.gt}
NGO_TYPES = {EntityType.ngo_association, EntityType.ngo_foundation, EntityType.ngo_other}
ACTIVITIES = {"retail", "wholesale", "catering", "production", "services", "accommodation", "agriculture", "grants"}
TAX_REGIMES = {"general", "ivao_sme", "gt", "ngo", "independent_activity"}


@dataclass(frozen=True)
class Answers:
    entity_type: EntityType
    accounting_method: AccountingMethod
    vat_payer: bool = False
    activities: frozenset[str] = frozenset()
    has_employees: bool = False


def default_method(entity_type: EntityType) -> AccountingMethod:
    return AccountingMethod.single_entry if entity_type in SINGLE_ENTRY_TYPES else AccountingMethod.double_entry


def is_commercial(db: Session, organization_id: uuid.UUID) -> bool:
    """SRL, SA, ÎI, GȚ…: venituri din vânzări (611), cheltuieli fără proiect (713); ONG-urile — pe surse de finanțare."""
    from app.workspaces.models import Organization

    kind = db.scalar(select(Organization.entity_type).where(Organization.id == organization_id))
    return kind is not None and kind not in NGO_TYPES


def propose_regime(entity_type: EntityType) -> str:
    if entity_type in NGO_TYPES:
        return "ngo"
    return {EntityType.gt: "gt", EntityType.ii: "independent_activity"}.get(entity_type, "general")


def coa_template_code(entity_type: EntityType, method: AccountingMethod) -> str:
    if method == AccountingMethod.single_entry:
        return "ii_single_entry"
    return "ngo" if entity_type in NGO_TYPES else "general"


def _matches(rule: dict | None, a: Answers) -> bool:
    if not rule:
        return False
    return bool(
        rule.get("always")
        or a.entity_type.value in rule.get("entity_types", [])
        or (rule.get("vat") and a.vat_payer)
        or (rule.get("employees") and a.has_employees)
        or a.activities & set(rule.get("activities", []))
    )


def propose_features(db: Session, a: Answers) -> list[Feature]:
    """Funcționalitățile propuse după răspunsuri; regulile stau în `features.default_for`."""
    rows = db.scalars(select(Feature).order_by(Feature.code)).all()
    # metoda aleasă hotărăște între partida dublă și cea simplă, indiferent de tipul entității
    method_code = "single_entry" if a.accounting_method == AccountingMethod.single_entry else "double_entry"
    other = "double_entry" if method_code == "single_entry" else "single_entry"
    return [f for f in rows if f.code != other and (f.code == method_code or _matches(f.default_for, a))]


def active_features(db: Session, organization_id: uuid.UUID, on: date) -> list[Feature]:
    return list(
        db.scalars(
            select(Feature)
            .join(OrganizationFeature, OrganizationFeature.feature_code == Feature.code)
            .where(
                OrganizationFeature.organization_id == organization_id,
                OrganizationFeature.enabled_from <= on,
                (OrganizationFeature.enabled_to.is_(None)) | (OrganizationFeature.enabled_to >= on),
            )
            .order_by(Feature.code)
        )
    )


def enable_defaults(db: Session, org, start: date) -> list[str]:
    """Pornește funcționalitățile propuse pentru o organizație creată fără expert."""
    a = Answers(org.entity_type, org.accounting_method, vat_payer=org.vat_payer_from is not None)
    codes = [f.code for f in propose_features(db, a)]
    for code in codes:
        db.add(OrganizationFeature(organization_id=org.id, feature_code=code, enabled_from=start))
    db.flush()
    return codes


def copy_coa_template(db: Session, organization_id: uuid.UUID, code: str) -> int:
    """Copiază cea mai nouă versiune a șablonului în `accounts`; întoarce numărul de conturi create."""
    tpl = db.scalar(select(CoaTemplate).where(CoaTemplate.code == code).order_by(CoaTemplate.version.desc()))
    if tpl is None:
        return 0
    created: dict[str, Account] = {}
    for item in sorted(tpl.accounts, key=lambda a: (len(a["code"]), a["code"])):  # părinții înaintea subconturilor
        parent = created.get(item.get("parent") or "")
        acc = Account(
            id=uuid.uuid4(),
            organization_id=organization_id,
            code=item["code"],
            name=item["name"],
            account_kind=AccountKind(item["kind"]),
            parent_id=parent.id if parent else None,
        )
        db.add(acc)
        created[item["code"]] = acc
    db.flush()
    return len(tpl.accounts)


PAYROLL_FORMS = {"IPC21", "IRM19"}


def has_payroll(db: Session, organization_id: uuid.UUID, on: date) -> bool:
    """Are salariați sau plăți către persoane fizice: atunci se depun IPC21 / IRM19."""
    from app.payroll.models import Contract, IndividualPayment, Person

    if any(f.code == "payroll" for f in active_features(db, organization_id, on)):
        return True
    for model in (Contract, IndividualPayment):
        q = select(model.id).join(Person, Person.id == model.person_id).where(Person.organization_id == organization_id).limit(1)
        if db.scalar(q) is not None:
            return True
    return False
