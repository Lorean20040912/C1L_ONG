"""Mijloace fixe și active nemateriale — capitolul 8 din ghidul 1C (lotul l4).

Construit peste lotul `ffx` (fără duplicare): actul de dare în exploatare cu fond de imobilizări
(`Dt 123.5 — Kt 121.3` + `Dt 537 — Kt 341`), formarea fondului, amortizarea `Dt 341 — Kt 124` și cifrele
de control rămân în `app/ffx/`; aici se adaugă fluxul documentelor 1C:

- intrarea MF (fără instalare / echipament / obiecte de construcție) și transmiterea echipamentului la instalare;
- acceptarea spre contabilizare (și pentru mijloacele fără fond: `Dt 123.5 — Kt 121.3`), cu pragul de 12.000 lei;
- mișcarea între subdiviziuni / persoane responsabile, modernizarea, casarea, inventarierea;
- metodele de amortizare (liniară, soldul degresiv, proporțională cu volumul) și calculul lunar integrat în închiderea lunii;
- ANM: intrare (Dt 111 — Kt furnizor), acceptare (Dt 112 — Kt 111), transmitere, casare, parametri de amortizare.

Conturile ANM și cele ale MF sunt parametri în politica contabilă (`l4_acc_*`); funcțiile nu fac commit.
"""

import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.catalogs.models import Account, Counterparty, Department
from app.core.enums import AccountKind, DocumentType, SubcontoType
from app.documents.models import Document
from app.ffx import service as ffx
from app.ffx.models import Funder
from app.fix6.models import FixedAssetEvent
from app.fixed_assets.models import FixedAsset
from app.grants.models import Grant
from app.mf.models import FaDocument, FaDocumentLine, FaOutput
from app.month_close.depreciation import accumulated
from app.payroll.models import Person
from app.posting.engine import AnalyticsInput, LineInput, PostingError, post_document, unpost_document
from app.posting.rules import policy_in_force

CENT = Decimal("0.01")
METHODS = {"linear": "Liniară", "declining": "Soldul degresiv", "units": "Proporțională cu volumul"}

# cod → denumire (conturile ANM; de confirmat cu planul oficial 119/2013)
L4_ACCOUNTS = {
    "l4_acc_equipment": ("121.3", "Echipament de instalat (investiții)"),
    "l4_acc_anm_invest": ("111", "Investiții în active nemateriale"),
    "l4_acc_anm": ("112", "Active nemateriale"),
    "l4_acc_anm_depr": ("113", "Amortizarea activelor nemateriale"),
    "l4_acc_supplier": ("521", "Datorii comerciale curente"),
}
PREFIX = {
    "receipt": "IMF",
    "equipment_receipt": "IEC",
    "construction_receipt": "IOC",
    "install_transfer": "TEI",
    "acceptance": "AMF",
    "movement": "MMF",
    "modernization": "MOD",
    "writeoff": "CMF",
    "inventory": "INV",
    "depreciation_params": "PAM",
    "anm_receipt": "IAN",
    "anm_acceptance": "AAN",
    "anm_transfer": "TAN",
    "anm_writeoff": "CAN",
}
KINDS = {
    "receipt": "Intrare MF (fără instalare)",
    "equipment_receipt": "Intrare de echipament",
    "construction_receipt": "Intrare obiecte de construcție",
    "install_transfer": "Transmiterea echipamentului pentru instalare",
    "acceptance": "Acceptare spre contabilizare MF (act de dare în exploatare)",
    "movement": "Mișcare MF",
    "modernization": "Modernizare MF",
    "writeoff": "Casare MF",
    "inventory": "Inventariere MF",
    "depreciation_params": "Parametri de amortizare",
    "anm_receipt": "Intrare ANM",
    "anm_acceptance": "Acceptare spre contabilizare ANM",
    "anm_transfer": "Transmitere ANM",
    "anm_writeoff": "Casare ANM",
}


def money(x) -> Decimal:
    return Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)


# ───────────────────────── setări și conturi ─────────────────────────


def l4_settings(db: Session, organization_id: uuid.UUID, on_date: date) -> dict:
    policy = policy_in_force(db, organization_id, on_date)
    stored = (policy.settings or {}) if policy else {}
    return {key: stored.get(key) or default for key, (default, _) in L4_ACCOUNTS.items()}


def account(db: Session, organization_id: uuid.UUID, code: str, name: str | None = None) -> Account:
    """Contul după cod; lipsa lui se acoperă (subcont sub sintetic sau cont nou din planul oficial)."""
    found = db.scalar(select(Account).where(Account.organization_id == organization_id, Account.code == code))
    if found is not None:
        return found
    if "." in code:
        return ffx.ensure_account(db, organization_id, code)
    found = Account(
        organization_id=organization_id, code=code, name=name or f"Contul {code}", account_kind=AccountKind.active
    )
    db.add(found)
    db.flush()
    return found


def configured(db: Session, organization_id: uuid.UUID, on_date: date, key: str) -> Account:
    code = l4_settings(db, organization_id, on_date)[key]
    return account(db, organization_id, code, L4_ACCOUNTS[key][1])


def threshold(db: Session, organization_id: uuid.UUID, on_date: date) -> Decimal:
    return ffx.threshold_in_force(db, organization_id, on_date)


def asset_of(db: Session, organization_id: uuid.UUID, asset_id: uuid.UUID, lock: bool = True) -> FixedAsset:
    query = select(FixedAsset).where(FixedAsset.id == asset_id, FixedAsset.organization_id == organization_id)
    asset = db.scalar(query.with_for_update() if lock else query)
    if asset is None:
        raise PostingError("Fișa mijlocului fix nu aparține organizației")
    return asset


def _owned(db: Session, organization_id: uuid.UUID, model, obj_id, label: str):
    if obj_id is None:
        return None
    obj = db.scalar(select(model).where(model.id == obj_id, model.organization_id == organization_id))
    if obj is None:
        raise PostingError(f"{label} nu aparține organizației")
    return obj


def check_refs(db: Session, organization_id: uuid.UUID, **refs) -> None:
    """Verifică apartenența subdiviziunii, persoanei, furnizorului, proiectului și finanțatorului la organizație."""
    models = {
        "department_id": (Department, "Subdiviziunea"),
        "person_id": (Person, "Persoana responsabilă"),
        "supplier_id": (Counterparty, "Furnizorul"),
        "grant_id": (Grant, "Proiectul"),
        "funder_id": (Funder, "Finanțatorul"),
    }
    for key, value in refs.items():
        model, label = models[key]
        _owned(db, organization_id, model, value, label)


def next_number(db: Session, organization_id: uuid.UUID, kind: str) -> str:
    count = db.scalar(
        select(func.count()).select_from(FaDocument).where(
            FaDocument.organization_id == organization_id, FaDocument.kind == kind
        )
    )
    return f"{PREFIX[kind]}-{(count or 0) + 1:05d}"


def next_inventory_no(db: Session, organization_id: uuid.UUID, kind: str = "mf") -> str:
    prefix = "MF" if kind == "mf" else "ANM"
    count = db.scalar(
        select(func.count()).select_from(FixedAsset).where(
            FixedAsset.organization_id == organization_id, FixedAsset.inventory_no.like(f"{prefix}-%")
        )
    )
    n = (count or 0) + 1
    while db.scalar(
        select(FixedAsset.id).where(
            FixedAsset.organization_id == organization_id, FixedAsset.inventory_no == f"{prefix}-{n:05d}"
        )
    ):
        n += 1
    return f"{prefix}-{n:05d}"


def _acc_doc(db: Session, organization_id: uuid.UUID, user_id, kind: str, doc_date: date, amount: Decimal, number: str):
    doc = Document(
        organization_id=organization_id,
        type=DocumentType.act if kind in ("acceptance", "anm_acceptance", "writeoff") else DocumentType.other,
        doc_number=number,
        doc_date=doc_date,
        total_amount=amount,
        uploaded_by=user_id,
    )
    db.add(doc)
    db.flush()
    return doc


def new_fa_document(
    db: Session, organization_id: uuid.UUID, user_id, kind: str, doc_date: date, **fields
) -> FaDocument:
    number = fields.pop("number", None) or next_number(db, organization_id, kind)
    header = FaDocument(
        organization_id=organization_id, kind=kind, number=number, doc_date=doc_date, created_by=user_id, **fields
    )
    db.add(header)
    db.flush()
    return header


def _on_asset(side: str, asset: FixedAsset) -> AnalyticsInput:
    return AnalyticsInput(side=side, subconto_type=SubcontoType.fixed_asset, ref_id=asset.id)


def _check_date(doc_date: date) -> None:
    if doc_date > date.today():
        raise PostingError("Data documentului nu poate fi în viitor")


# ───────────────────────── directorul MF ─────────────────────────

CARD_FIELDS = (
    "name", "asset_code", "asset_group", "location", "serial_no", "manufacture_year", "acquired_date",
    "department_id", "responsible_person_id", "supplier_id", "grant_id", "funder_id", "depreciation_method",
    "depreciation_rate", "useful_life_months", "residual_value", "total_output", "output_unit",
)


def validate_card(db: Session, organization_id: uuid.UUID, values: dict) -> None:
    check_refs(
        db, organization_id, department_id=values.get("department_id"), person_id=values.get("responsible_person_id"),
        supplier_id=values.get("supplier_id"), grant_id=values.get("grant_id"), funder_id=values.get("funder_id"),
    )
    method = values.get("depreciation_method")
    if method is not None and method not in METHODS:
        raise PostingError("Metoda de amortizare: liniară, soldul degresiv sau proporțională cu volumul")
    if method == "units" and values.get("total_output") is not None and values["total_output"] <= 0:
        raise PostingError("Volumul total de producție trebuie să fie pozitiv")
    rate = values.get("depreciation_rate")
    if rate is not None and not (0 < rate <= 100):
        raise PostingError("Norma de amortizare se scrie în procente pe an, între 0 și 100")
    year = values.get("manufacture_year")
    if year is not None and not (1800 <= year <= date.today().year + 1):
        raise PostingError("Anul fabricației nu este valid")


def apply_card(asset: FixedAsset, values: dict) -> None:
    for key in CARD_FIELDS:
        if key in values:
            attr = "responsible_person_id" if key == "responsible_person_id" else key
            setattr(asset, attr, values[key])
    if values.get("depreciation_rate") and not values.get("useful_life_months"):
        asset.useful_life_months = int((Decimal(1200) / values["depreciation_rate"]).to_integral_value(ROUND_HALF_UP))
    if values.get("useful_life_months") and not values.get("depreciation_rate") and "depreciation_rate" not in values:
        if asset.depreciation_rate is None:
            asset.depreciation_rate = (Decimal(1200) / values["useful_life_months"]).quantize(Decimal("0.0001"))


# ───────────────────────── intrarea ─────────────────────────


def create_receipt(
    db: Session, organization_id: uuid.UUID, user_id, *, kind: str, doc_date: date, name: str, cost: Decimal,
    card: dict, credit_account: str | None = None, inventory_no: str | None = None,
    target_asset_id: uuid.UUID | None = None, below_threshold_ok: bool = False, note: str | None = None,
) -> FaDocument:
    """Intrarea MF / ANM: `Dt 121.3 (111 la ANM) — Kt furnizor (521)`, analitica pe obiect. Echipamentul stă în
    investiții până la montare; obiectul de construcție acumulează costurile (`target_asset_id` le adaugă)."""
    if kind not in ("receipt", "equipment_receipt", "construction_receipt", "anm_receipt"):
        raise PostingError("Tip de intrare necunoscut")
    _check_date(doc_date)
    cost = money(cost)
    if cost <= 0:
        raise PostingError("Valoarea trebuie să fie pozitivă")
    validate_card(db, organization_id, card)
    is_anm = kind == "anm_receipt"
    limit = threshold(db, organization_id, doc_date)
    if not is_anm and kind != "construction_receipt" and cost <= limit and not below_threshold_ok:
        raise PostingError(
            f"Valoarea {cost} nu depășește pragul mijlocului fix ({limit} lei): obiectul se contabilizează ca OMVSD (213). "
            "Confirmați explicit dacă îl țineți totuși ca mijloc fix"
        )
    debit = configured(db, organization_id, doc_date, "l4_acc_anm_invest" if is_anm else "l4_acc_equipment")
    credit_code = credit_account or l4_settings(db, organization_id, doc_date)["l4_acc_supplier"]
    credit = account(db, organization_id, credit_code)

    created = False
    if kind == "construction_receipt" and target_asset_id:
        asset = asset_of(db, organization_id, target_asset_id)
        if asset.asset_stage != "construction" or asset.status != "suspended":
            raise PostingError("Obiectul de construcție ales nu există sau a fost deja acceptat")
        asset.initial_cost = asset.initial_cost + cost
    else:
        no = inventory_no or next_inventory_no(db, organization_id, "anm" if is_anm else "mf")
        if db.scalar(select(FixedAsset.id).where(FixedAsset.organization_id == organization_id, FixedAsset.inventory_no == no)):
            raise PostingError(f"Numărul de inventar {no} există deja")
        asset = FixedAsset(
            organization_id=organization_id, inventory_no=no, name=name, initial_cost=cost, status="suspended",
            asset_kind="anm" if is_anm else "mf",
            asset_stage={"equipment_receipt": "equipment", "construction_receipt": "construction"}.get(kind, "asset"),
            account_id=debit.id, acquired_date=doc_date, depreciation_method="linear", residual_value=Decimal(0),
        )
        db.add(asset)
        db.flush()
        apply_card(asset, card)
        if not asset.acquired_date:
            asset.acquired_date = doc_date
        created = True
    number = next_number(db, organization_id, kind)
    acc_doc = _acc_doc(db, organization_id, user_id, kind, doc_date, cost, number)
    analytics_k = []
    if card.get("supplier_id"):
        analytics_k.append(AnalyticsInput("K", SubcontoType.counterparty, card["supplier_id"]))
    post_document(
        db, organization_id=organization_id, document_id=acc_doc.id, user_id=user_id,
        lines=[LineInput(debit.id, credit.id, cost, grant_id=asset.grant_id, department_id=asset.department_id,
                         description=f"{KINDS[kind]} {asset.inventory_no} {asset.name}",
                         analytics=[_on_asset("D", asset), *analytics_k])],
    )  # fmt: skip
    asset.document_id = asset.document_id or acc_doc.id
    return new_fa_document(
        db, organization_id, user_id, kind, doc_date, number=number, document_id=acc_doc.id, fixed_asset_id=asset.id,
        counterparty_id=card.get("supplier_id"), grant_id=asset.grant_id, funder_id=asset.funder_id, amount=cost,
        credit_account=credit.code, note=note, payload={"new_card": created},
    )


def transfer_for_installation(
    db: Session, organization_id: uuid.UUID, user_id, *, equipment_id: uuid.UUID, construction_id: uuid.UUID,
    doc_date: date, note: str | None = None,
) -> FaDocument:
    """Echipamentul se transmite la instalare: valoarea lui trece în obiectul de construcție (analitica 121.3)."""
    _check_date(doc_date)
    equipment = asset_of(db, organization_id, equipment_id)
    target = asset_of(db, organization_id, construction_id)
    if equipment.asset_stage != "equipment" or equipment.status != "suspended":
        raise PostingError("Echipamentul trebuie să fie înregistrat prin „Intrare de echipament” și netransmis")
    if target.asset_stage != "construction" or target.status != "suspended":
        raise PostingError("Obiectul de construcție trebuie să fie în curs de execuție")
    if equipment.id == target.id:
        raise PostingError("Echipamentul și obiectul de construcție sunt aceeași fișă")
    acc = account(db, organization_id, "121.3")
    number = next_number(db, organization_id, "install_transfer")
    acc_doc = _acc_doc(db, organization_id, user_id, "install_transfer", doc_date, equipment.initial_cost, number)
    post_document(
        db, organization_id=organization_id, document_id=acc_doc.id, user_id=user_id,
        lines=[LineInput(equipment.account_id or acc.id, target.account_id or acc.id, equipment.initial_cost,
                         grant_id=target.grant_id,
                         description=f"Transmitere la instalare {equipment.inventory_no} → {target.inventory_no}",
                         analytics=[_on_asset("D", target), _on_asset("K", equipment)])],
    )  # fmt: skip
    target.initial_cost = target.initial_cost + equipment.initial_cost
    equipment.status = "installed"
    equipment.installed_into_id = target.id
    return new_fa_document(
        db, organization_id, user_id, "install_transfer", doc_date, number=number, document_id=acc_doc.id,
        fixed_asset_id=equipment.id, target_asset_id=target.id, amount=equipment.initial_cost, note=note,
    )


# ───────────────────────── acceptarea spre contabilizare ─────────────────────────


def _event(db, organization_id, user_id, asset, kind, event_date, doc_id, previous_status, reason=None):
    ev = FixedAssetEvent(
        organization_id=organization_id, fixed_asset_id=asset.id, kind=kind, event_date=event_date, reason=reason,
        document_id=doc_id, previous_status=previous_status, created_by=user_id,
    )
    db.add(ev)
    db.flush()
    return ev


def accept_for_accounting(
    db: Session, organization_id: uuid.UUID, user_id, *, asset_id: uuid.UUID, act_date: date, card: dict,
    funder_id: uuid.UUID | None = None, source_account: str | None = None, below_threshold_ok: bool = False,
    note: str | None = None,
) -> FaDocument:
    """Actul de dare în exploatare. Fond de imobilizări (ONG: `funder_id`): delegat la lotul ffx —
    `Dt 123.5 — Kt 121.3` + `Dt 537 — Kt 341`. Fără fond: doar `Dt 123.5 — Kt 121.3`."""
    _check_date(act_date)
    asset = asset_of(db, organization_id, asset_id)
    is_anm = asset.asset_kind == "anm"
    if asset.status != "suspended" or asset.asset_stage == "equipment":
        raise PostingError("Se acceptă doar fișele din investiții (neintrate în exploatare); echipamentul se transmite la instalare")
    if asset.acquired_date and act_date < asset.acquired_date:
        raise PostingError("Data actului nu poate precede data intrării")
    validate_card(db, organization_id, card)
    apply_card(asset, card)
    limit = threshold(db, organization_id, act_date)
    if not is_anm and asset.initial_cost <= limit and not below_threshold_ok:
        raise PostingError(
            f"Valoarea {asset.initial_cost} nu depășește pragul de {limit} lei (art. 261 Cod fiscal): obiectul se "
            "contabilizează în 213; confirmați explicit dacă îl țineți ca mijloc fix"
        )
    if not (asset.depreciation_rate or asset.useful_life_months):
        raise PostingError("Indicați norma de amortizare sau durata de utilizare")
    if not asset.depreciation_rate:
        asset.depreciation_rate = (Decimal(1200) / asset.useful_life_months).quantize(Decimal("0.0001"))
    if asset.depreciation_method == "units" and not asset.total_output:
        raise PostingError("Metoda pe volum cere volumul total de producție în fișă")
    number = next_number(db, organization_id, "anm_acceptance" if is_anm else "acceptance")
    kind = "anm_acceptance" if is_anm else "acceptance"
    header_fields = dict(fixed_asset_id=asset.id, amount=asset.initial_cost, grant_id=asset.grant_id, note=note)
    if is_anm:
        return _accept_anm(db, organization_id, user_id, asset, act_date, funder_id or asset.funder_id, source_account,
                           number, header_fields)  # fmt: skip
    if funder_id or asset.funder_id:
        fid = funder_id or asset.funder_id
        previous = asset.status
        ffx_doc = ffx.create_commissioning_act(
            db, organization_id, user_id, asset_id=asset.id, act_date=act_date, funder_id=fid,
            depreciation_rate=asset.depreciation_rate, source_account=source_account, note=note,
        )
        return new_fa_document(
            db, organization_id, user_id, kind, act_date, number=number, document_id=ffx_doc.document_id,
            ffx_document_id=ffx_doc.id, funder_id=fid, credit_account="121.3",
            payload={"fund": True, "previous_status": previous}, **header_fields,
        )
    in_use = ffx.configured_account(db, organization_id, act_date, "ffx_fa_in_use")
    depr = ffx.configured_account(db, organization_id, act_date, "ffx_depr")
    invest = db.get(Account, asset.account_id)
    if invest is None or not invest.code.startswith("121"):
        raise PostingError("Mijlocul fix nu este în 121.3 (investiții); nu se poate da în exploatare")
    acc_doc = _acc_doc(db, organization_id, user_id, kind, act_date, asset.initial_cost, number)
    post_document(
        db, organization_id=organization_id, document_id=acc_doc.id, user_id=user_id,
        lines=[LineInput(in_use.id, invest.id, asset.initial_cost, grant_id=asset.grant_id,
                         department_id=asset.department_id,
                         description=f"Dare în exploatare {asset.inventory_no} {asset.name}",
                         analytics=[_on_asset("D", asset), _on_asset("K", asset)])],
    )  # fmt: skip
    previous = asset.status
    asset.invest_account_id = invest.id
    asset.account_id = in_use.id
    asset.depreciation_account_id = depr.id
    asset.commissioning_date = act_date
    asset.depreciation_start = ffx._next_month(act_date)
    asset.asset_stage = "asset"
    asset.status = "in_use"
    ev = _event(db, organization_id, user_id, asset, "commissioning", act_date, acc_doc.id, previous, note)
    return new_fa_document(
        db, organization_id, user_id, kind, act_date, number=number, document_id=acc_doc.id, event_id=ev.id,
        credit_account=invest.code, payload={"fund": False, "previous_status": previous}, **header_fields,
    )


def _accept_anm(db, organization_id, user_id, asset, act_date, funder_id, source_account, number, header_fields):
    invest = configured(db, organization_id, act_date, "l4_acc_anm_invest")
    in_use = configured(db, organization_id, act_date, "l4_acc_anm")
    depr = configured(db, organization_id, act_date, "l4_acc_anm_depr")
    acc_doc = _acc_doc(db, organization_id, user_id, "anm_acceptance", act_date, asset.initial_cost, number)
    lines = [
        LineInput(in_use.id, invest.id, asset.initial_cost, grant_id=asset.grant_id, department_id=asset.department_id,
                  description=f"Acceptare ANM {asset.inventory_no} {asset.name}",
                  analytics=[_on_asset("D", asset), _on_asset("K", asset)])
    ]  # fmt: skip
    fund = None
    if funder_id:
        funder = ffx.get_funder(db, organization_id, funder_id)
        fund = ffx.configured_account(db, organization_id, act_date, "ffx_fund")
        source = ffx.ensure_account(db, organization_id, source_account) if source_account in ("537", "425") else (
            ffx.configured_account(db, organization_id, act_date, "ffx_source"))
        lines.append(
            LineInput(source.id, fund.id, asset.initial_cost, grant_id=asset.grant_id,
                      description=f"Formare fond de imobilizări {asset.name}",
                      analytics=[AnalyticsInput("D", SubcontoType.financing_source, funder.id), _on_asset("K", asset)])
        )  # fmt: skip
    post_document(db, organization_id=organization_id, document_id=acc_doc.id, user_id=user_id, lines=lines)
    previous = asset.status
    asset.invest_account_id = invest.id
    asset.account_id = in_use.id
    asset.depreciation_account_id = depr.id
    asset.commissioning_date = act_date
    asset.depreciation_start = ffx._next_month(act_date)
    asset.status = "in_use"
    if fund is not None:
        asset.fund_managed = True
        asset.funder_id = funder_id
    ev = _event(db, organization_id, user_id, asset, "commissioning", act_date, acc_doc.id, previous, header_fields["note"])
    return new_fa_document(
        db, organization_id, user_id, "anm_acceptance", act_date, number=number, document_id=acc_doc.id,
        event_id=ev.id, funder_id=funder_id, credit_account=invest.code,
        payload={"fund": fund is not None, "previous_status": previous}, **header_fields,
    )


# ───────────────────────── mișcarea ─────────────────────────


def move_asset(
    db: Session, organization_id: uuid.UUID, user_id, *, asset_id: uuid.UUID, doc_date: date,
    department_id: uuid.UUID | None, person_id: uuid.UUID | None, location: str | None, note: str | None = None,
    kind: str = "movement",
) -> FaDocument:
    """Mișcarea între subdiviziuni / persoane responsabile: fără înregistrări contabile, cu istoricul în document."""
    _check_date(doc_date)
    asset = asset_of(db, organization_id, asset_id)
    if asset.status in ("written_off", "cancelled"):
        raise PostingError("Obiectul este casat; nu se mai mută")
    check_refs(db, organization_id, department_id=department_id, person_id=person_id)
    if department_id is None and person_id is None and not location:
        raise PostingError("Indicați subdiviziunea, persoana responsabilă sau amplasarea nouă")
    if (department_id in (None, asset.department_id) and person_id in (None, asset.responsible_person_id)
            and location in (None, asset.location)):  # fmt: skip
        raise PostingError("Nu s-a schimbat nimic față de situația curentă")
    header = new_fa_document(
        db, organization_id, user_id, kind, doc_date, fixed_asset_id=asset.id, department_from_id=asset.department_id,
        department_to_id=department_id or asset.department_id, person_from_id=asset.responsible_person_id,
        person_to_id=person_id or asset.responsible_person_id, amount=asset.initial_cost, note=note,
        payload={"location_from": asset.location, "location_to": location or asset.location},
    )  # fmt: skip
    if department_id:
        asset.department_id = department_id
    if person_id:
        asset.responsible_person_id = person_id
    if location:
        asset.location = location
    return header


# ───────────────────────── modernizarea ─────────────────────────


def modernize(
    db: Session, organization_id: uuid.UUID, user_id, *, asset_id: uuid.UUID, doc_date: date, amount: Decimal | None,
    source_asset_id: uuid.UUID | None = None, credit_account: str | None = None, extend_life_months: int = 0,
    funder_id: uuid.UUID | None = None, source_account: str | None = None, note: str | None = None,
) -> FaDocument:
    """Modernizarea mărește valoarea obiectului: `Dt 123.5 — Kt 121.3` (costurile acumulate în investiții,
    eventual fișa separată `source_asset_id`) sau `Kt` contul indicat; la mijloc cu fond se completează fondul
    (`Dt 537 — Kt 341`) cu aceeași sumă. Durata se prelungește cu `extend_life_months`."""
    _check_date(doc_date)
    asset = asset_of(db, organization_id, asset_id)
    if asset.status != "in_use":
        raise PostingError("Se modernizează doar obiectele în exploatare")
    source = asset_of(db, organization_id, source_asset_id) if source_asset_id else None
    if source is not None:
        if source.status != "suspended" or source.id == asset.id:
            raise PostingError("Fișa cu costurile modernizării trebuie să fie în investiții (neacceptată)")
        value = money(amount) if amount is not None else source.initial_cost
        if value != source.initial_cost:
            raise PostingError("Suma modernizării trebuie să fie egală cu valoarea fișei din investiții")
    else:
        if amount is None:
            raise PostingError("Indicați suma modernizării")
        value = money(amount)
    if value <= 0:
        raise PostingError("Suma modernizării trebuie să fie pozitivă")
    if extend_life_months < 0:
        raise PostingError("Prelungirea duratei nu poate fi negativă")
    if credit_account:
        credit = account(db, organization_id, credit_account)
    else:
        credit = db.get(Account, source.account_id) if source is not None else None
        credit = credit or account(db, organization_id, "121.3")
    number = next_number(db, organization_id, "modernization")
    acc_doc = _acc_doc(db, organization_id, user_id, "modernization", doc_date, value, number)
    analytics_k = [_on_asset("K", source)] if source is not None else [_on_asset("K", asset)]
    post_document(
        db, organization_id=organization_id, document_id=acc_doc.id, user_id=user_id,
        lines=[LineInput(asset.account_id, credit.id, value, grant_id=asset.grant_id, department_id=asset.department_id,
                         description=f"Modernizare {asset.inventory_no} {asset.name}",
                         analytics=[_on_asset("D", asset), *analytics_k])],
    )  # fmt: skip
    asset.initial_cost = asset.initial_cost + value
    asset.modernization_total = (asset.modernization_total or Decimal(0)) + value
    if extend_life_months:
        asset.useful_life_months = (asset.useful_life_months or 0) + extend_life_months
    if source is not None:
        source.status = "installed"
        source.installed_into_id = asset.id
    ffx_id = None
    fid = funder_id or asset.funder_id
    if asset.fund_managed and fid:
        form = ffx.create_fund_formation(
            db, organization_id, user_id, asset_id=asset.id, doc_date=doc_date, funder_id=fid, amount=value,
            source_account=source_account, note=f"Modernizare {number}",
        )
        ffx_id = form.id
    return new_fa_document(
        db, organization_id, user_id, "modernization", doc_date, number=number, document_id=acc_doc.id,
        ffx_document_id=ffx_id, fixed_asset_id=asset.id, target_asset_id=source.id if source else None,
        amount=value, credit_account=credit.code, funder_id=fid, grant_id=asset.grant_id, note=note,
        payload={"extend_life_months": extend_life_months},
    )  # fmt: skip


# ───────────────────────── parametri de amortizare ─────────────────────────


def set_depreciation_params(
    db: Session, organization_id: uuid.UUID, user_id, *, asset_id: uuid.UUID, doc_date: date, params: dict,
    note: str | None = None,
) -> FaDocument:
    """Modifică parametrii de amortizare (metoda, norma, durata, valoarea reziduală, volumul total) cu istoric."""
    asset = asset_of(db, organization_id, asset_id)
    if asset.status == "written_off":
        raise PostingError("Obiectul este casat")
    allowed = {"depreciation_method", "depreciation_rate", "useful_life_months", "residual_value", "total_output",
               "output_unit"}  # fmt: skip
    values = {k: v for k, v in params.items() if k in allowed and v is not None}
    if not values:
        raise PostingError("Nu s-a indicat niciun parametru de amortizare")
    validate_card(db, organization_id, values)
    if "residual_value" in values and values["residual_value"] >= asset.initial_cost:
        raise PostingError("Valoarea reziduală trebuie să fie mai mică decât valoarea inițială")
    old = {k: str(getattr(asset, k)) for k in values}
    for k, v in values.items():
        setattr(asset, k, v)
    if "depreciation_rate" in values and "useful_life_months" not in values:
        asset.useful_life_months = int((Decimal(1200) / values["depreciation_rate"]).to_integral_value(ROUND_HALF_UP))
    if "useful_life_months" in values and "depreciation_rate" not in values:
        asset.depreciation_rate = (Decimal(1200) / values["useful_life_months"]).quantize(Decimal("0.0001"))
    return new_fa_document(
        db, organization_id, user_id, "depreciation_params", doc_date, fixed_asset_id=asset.id, amount=asset.initial_cost,
        note=note, payload={"old": old, "new": {k: str(v) for k, v in values.items()}},
    )


def set_output(db: Session, organization_id: uuid.UUID, *, asset_id: uuid.UUID, year: int, month: int, quantity: Decimal):
    asset = asset_of(db, organization_id, asset_id, lock=False)
    if not 1 <= month <= 12:
        raise PostingError("Luna trebuie să fie între 1 și 12")
    if quantity < 0:
        raise PostingError("Volumul nu poate fi negativ")
    row = db.scalar(select(FaOutput).where(FaOutput.fixed_asset_id == asset.id, FaOutput.year == year, FaOutput.month == month))
    if row is None:
        row = FaOutput(organization_id=organization_id, fixed_asset_id=asset.id, year=year, month=month, quantity=quantity)
        db.add(row)
    else:
        row.quantity = quantity
    db.flush()
    return row


# ───────────────────────── metodele de amortizare ─────────────────────────


def special_amount(db: Session, asset: FixedAsset, accumulated_before: Decimal, year: int, month: int) -> Decimal | None:
    """Suma lunii pentru metodele altele decât cea liniară; `None` = metoda liniară (calculul existent).

    - soldul degresiv: (valoarea − amortizarea acumulată) × norma anuală dublată / 12; nu coboară sub valoarea reziduală;
    - proporțională cu volumul: (valoarea − reziduala) × volumul lunii / volumul total."""
    method = asset.depreciation_method or "linear"
    if method == "linear":
        return None
    residual = asset.residual_value or Decimal(0)
    remaining = asset.initial_cost - residual - accumulated_before
    if remaining <= 0:
        return Decimal(0)
    if method == "declining":
        rate = asset.depreciation_rate or (
            Decimal(1200) / asset.useful_life_months if asset.useful_life_months else Decimal(0)
        )
        if not rate:
            raise PostingError("lipsește norma de amortizare (metoda soldului degresiv)")
        amount = ((asset.initial_cost - accumulated_before) * (rate * 2) / Decimal(1200)).quantize(CENT, ROUND_HALF_UP)
        return min(amount, remaining)
    if method == "units":
        if not asset.total_output:
            raise PostingError("lipsește volumul total de producție în fișă (metoda pe volum)")
        qty = db.scalar(
            select(FaOutput.quantity).where(
                FaOutput.fixed_asset_id == asset.id, FaOutput.year == year, FaOutput.month == month
            )
        )
        if qty is None:
            raise PostingError(f"lipsește volumul lunii {month:02d}.{year} (Mijloace fixe → Volume de producție)")
        base = asset.initial_cost - residual
        return min((base * qty / asset.total_output).quantize(CENT, ROUND_HALF_UP), remaining)
    return None


# ───────────────────────── închiderea lunii ─────────────────────────


def fund_amortization_preview(db: Session, organization_id: uuid.UUID, year: int, month: int):
    """Amortizarea mijloacelor cu fond (document separat ffx) pentru luna închisă — fără înregistrare."""
    existing = db.scalar(
        select(ffx.FfxDocument.id).where(
            ffx.FfxDocument.organization_id == organization_id, ffx.FfxDocument.kind == "amortization",
            ffx.FfxDocument.period_year == year, ffx.FfxDocument.period_month == month,
            ffx.FfxDocument.status == "posted",
        )
    )
    return ffx.amortization_plan(db, organization_id, year, month, exclude_document=None), existing


def run_fund_amortization(db: Session, organization_id: uuid.UUID, user_id, year: int, month: int) -> Decimal:
    """În pasul „Calculul amortizării” al închiderii lunii: documentul lunar al mijloacelor cu fond (Dt 341 — Kt 124),
    recalculat la repetare. Întoarce totalul."""
    plan, existing = fund_amortization_preview(db, organization_id, year, month)
    if existing is not None:
        ffx.cancel_document(db, organization_id, user_id, existing)
    if plan.errors:
        raise PostingError("Amortizarea (cu fond de imobilizări) nu se poate calcula: " + "; ".join(plan.errors))
    if not [r for r in plan.rows if r.amount > 0]:
        return Decimal(0)
    return ffx.create_amortization(db, organization_id, user_id, year=year, month=month).amount


def revert_fund_amortization(db: Session, organization_id: uuid.UUID, user_id, year: int, month: int) -> None:
    existing = db.scalar(
        select(ffx.FfxDocument.id).where(
            ffx.FfxDocument.organization_id == organization_id, ffx.FfxDocument.kind == "amortization",
            ffx.FfxDocument.period_year == year, ffx.FfxDocument.period_month == month,
            ffx.FfxDocument.status == "posted",
        )
    )
    if existing is not None:
        ffx.cancel_document(db, organization_id, user_id, existing)


# ───────────────────────── anulare ─────────────────────────


def cancel(db: Session, organization_id: uuid.UUID, user_id, doc_id: uuid.UUID) -> FaDocument:
    header = db.scalar(
        select(FaDocument).where(FaDocument.id == doc_id, FaDocument.organization_id == organization_id).with_for_update()
    )
    if header is None:
        raise PostingError("Documentul nu a fost găsit")
    if header.status == "cancelled":
        raise PostingError("Documentul este deja anulat")
    kind = header.kind
    asset = asset_of(db, organization_id, header.fixed_asset_id) if header.fixed_asset_id else None
    if kind in ("receipt", "equipment_receipt", "construction_receipt", "anm_receipt"):
        later = db.scalar(select(FaDocument.id).where(
            FaDocument.fixed_asset_id == asset.id, FaDocument.status == "posted", FaDocument.id != header.id,
        )) or db.scalar(select(FaDocument.id).where(
            FaDocument.target_asset_id == asset.id, FaDocument.status == "posted", FaDocument.id != header.id,
        ))  # fmt: skip
        if asset.status != "suspended" or later:
            raise PostingError("Obiectul are documente ulterioare (transmitere, acceptare...); anulați-le întâi")
        _unpost(db, organization_id, user_id, header.document_id)
        if (header.payload or {}).get("new_card", True):
            asset.status = "cancelled"
        else:
            asset.initial_cost = asset.initial_cost - header.amount
    elif kind == "install_transfer":
        target = asset_of(db, organization_id, header.target_asset_id)
        if target.status != "suspended":
            raise PostingError("Obiectul de construcție a fost deja acceptat; anulați întâi acceptarea")
        _unpost(db, organization_id, user_id, header.document_id)
        target.initial_cost = target.initial_cost - header.amount
        asset.status = "suspended"
        asset.installed_into_id = None
    elif kind in ("acceptance", "anm_acceptance"):
        if accumulated(db, organization_id, [asset.id]).get(asset.id, Decimal(0)) > 0:
            raise PostingError("S-a calculat deja amortizarea; anulați întâi amortizarea")
        if asset.status != "in_use":
            raise PostingError("Obiectul nu mai este în exploatare (casat); anulați întâi casarea")
        if (header.payload or {}).get("fund") and header.ffx_document_id and kind == "acceptance":
            ffx.cancel_document(db, organization_id, user_id, header.ffx_document_id)
        else:
            _unpost(db, organization_id, user_id, header.document_id)
            asset.account_id = asset.invest_account_id
            asset.invest_account_id = None
            asset.status = "suspended"
            asset.commissioning_date = None
            asset.depreciation_start = None
            asset.depreciation_account_id = None
            if kind == "anm_acceptance":
                asset.fund_managed = False
            if header.event_id:
                ev = db.get(FixedAssetEvent, header.event_id)
                if ev is not None:
                    ev.status = "cancelled"
    elif kind == "movement" or kind == "anm_transfer":
        payload = header.payload or {}
        asset.department_id = header.department_from_id
        asset.responsible_person_id = header.person_from_id
        asset.location = payload.get("location_from")
    elif kind == "modernization":
        if asset.status != "in_use":
            raise PostingError("Obiectul nu mai este în exploatare")
        if accumulated(db, organization_id, [asset.id]).get(asset.id, Decimal(0)) > 0:
            raise PostingError("S-a calculat amortizarea după modernizare; anulați întâi amortizarea")
        if header.ffx_document_id:
            ffx.cancel_document(db, organization_id, user_id, header.ffx_document_id)
        _unpost(db, organization_id, user_id, header.document_id)
        asset.initial_cost = asset.initial_cost - header.amount
        asset.modernization_total = (asset.modernization_total or Decimal(0)) - header.amount
        ext = (header.payload or {}).get("extend_life_months") or 0
        if ext:
            asset.useful_life_months = (asset.useful_life_months or 0) - ext
        if header.target_asset_id:
            src = asset_of(db, organization_id, header.target_asset_id)
            src.status = "suspended"
            src.installed_into_id = None
    elif kind == "depreciation_params":
        old = (header.payload or {}).get("old") or {}
        for k, v in old.items():
            setattr(asset, k, None if v == "None" else (Decimal(v) if k in ("depreciation_rate", "residual_value",
                    "total_output") else (int(v) if k == "useful_life_months" else v)))  # fmt: skip
    elif kind in ("inventory",):
        pass
    else:
        raise PostingError("Acest document se anulează din ecranul de casare")
    header.status = "cancelled"
    db.flush()
    return header


def _unpost(db: Session, organization_id: uuid.UUID, user_id, document_id: uuid.UUID | None) -> None:
    if document_id is None:
        return
    unpost_document(db, organization_id=organization_id, document_id=document_id, user_id=user_id)
    db.get(Document, document_id).deletion_mark = True


# ───────────────────────── inventarierea ─────────────────────────


def create_inventory(
    db: Session, organization_id: uuid.UUID, user_id, *, doc_date: date, asset_kind: str = "mf",
    department_id: uuid.UUID | None = None, person_id: uuid.UUID | None = None, commission: str | None = None,
    note: str | None = None,
) -> FaDocument:
    """Fișa de inventariere: toate obiectele neîncasate din evidență (opțional pe subdiviziune / persoană)."""
    _check_date(doc_date)
    check_refs(db, organization_id, department_id=department_id, person_id=person_id)
    query = select(FixedAsset).where(
        FixedAsset.organization_id == organization_id, FixedAsset.asset_kind == asset_kind,
        FixedAsset.status.in_(["in_use", "suspended"]), FixedAsset.asset_stage != "equipment",
    ).order_by(FixedAsset.inventory_no)
    if department_id:
        query = query.where(FixedAsset.department_id == department_id)
    if person_id:
        query = query.where(FixedAsset.responsible_person_id == person_id)
    assets = db.scalars(query).all()
    if not assets:
        raise PostingError("Nu există obiecte de inventariat pentru filtrele alese")
    acc = accumulated(db, organization_id, [a.id for a in assets])
    header = new_fa_document(
        db, organization_id, user_id, "inventory", doc_date, department_to_id=department_id, person_to_id=person_id,
        status="draft", note=note, payload={"asset_kind": asset_kind, "commission": commission},
        amount=sum((a.initial_cost for a in assets), Decimal(0)),
    )
    for pos, a in enumerate(assets, start=1):
        header.lines.append(FaDocumentLine(
            organization_id=organization_id, position=pos, fixed_asset_id=a.id,
            description=f"{a.inventory_no} {a.name}", book_cost=a.initial_cost,
            book_accumulated=acc.get(a.id, Decimal(0)),
        ))  # fmt: skip
    db.flush()
    return header


def inventory_differences(header: FaDocument) -> dict:
    missing = [ln for ln in header.lines if ln.found is False and not ln.surplus]
    surplus = [ln for ln in header.lines if ln.surplus]
    relocated = [ln for ln in header.lines if ln.found and (ln.actual_department_id or ln.actual_person_id or ln.actual_location)]
    pending = [ln for ln in header.lines if ln.found is None and not ln.surplus]
    return {"missing": missing, "surplus": surplus, "relocated": relocated, "pending": pending}


def close_inventory(
    db: Session, organization_id: uuid.UUID, user_id, header: FaDocument, apply_relocations: bool = True
) -> FaDocument:
    if header.kind != "inventory" or header.status != "draft":
        raise PostingError("Inventarierea nu este în lucru")
    diff = inventory_differences(header)
    if diff["pending"]:
        raise PostingError(f"{len(diff['pending'])} obiecte nu au fost marcate (găsit / lipsă)")
    if apply_relocations:
        for ln in diff["relocated"]:
            asset = asset_of(db, organization_id, ln.fixed_asset_id)
            check_refs(db, organization_id, department_id=ln.actual_department_id, person_id=ln.actual_person_id)
            if ln.actual_department_id:
                asset.department_id = ln.actual_department_id
            if ln.actual_person_id:
                asset.responsible_person_id = ln.actual_person_id
            if ln.actual_location:
                asset.location = ln.actual_location
    header.status = "posted"
    header.payload = {**(header.payload or {}), "missing": len(diff["missing"]), "surplus": len(diff["surplus"]),
                      "relocated": len(diff["relocated"])}  # fmt: skip
    db.flush()
    return header
