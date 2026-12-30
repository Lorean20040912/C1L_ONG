"""Proiectele ONG din 1C („НКО_Проекты”) devin granturi ContaHub, iar liniile lor de buget („НКО_БюджетныеЛинии”)
devin linii de buget. Pe ele se deschide analitica înregistrărilor (grant și linie de buget) și finanțarea
contractelor de muncă. Un grant existent cu același cod sau aceeași denumire se folosește, nu se dublează.
„Proiectul” finanțat de fondator fără linii și fără înregistrări e, de fapt, o subdiviziune a activității economice
(ex. CUIB): devine gen de activitate „economică”, nu grant."""

import re
import unicodedata

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.activity_kinds.models import ActivityKind
from app.grants.models import BudgetLine, Grant
from app.onec_import.infobase import Infobase
from app.onec_import.models import OnecIdMap, OnecImportRun

FUNDING = {"Гранты": "grant", "ФинансированиеОтУчредителя": "donație"}



def misread(value: Decimal) -> Decimal:
    """Cum citea importul vechi un număr cu lungime pară din 1C: prima zecimală intra și în partea întreagă
    (123456.70 → 1234567.70)."""
    whole = int(value)
    frac = value - whole
    return Decimal(whole * 10 + int(frac * 10)) + frac

def _link(db: Session, org_id: uuid.UUID, onec_type: str, g: str) -> OnecIdMap | None:
    return db.scalar(select(OnecIdMap).where(OnecIdMap.organization_id == org_id, OnecIdMap.onec_type == onec_type,
                                             OnecIdMap.onec_guid == uuid.UUID(g)))  # fmt: skip


def _remember(db: Session, org_id: uuid.UUID, run: OnecImportRun, onec_type: str, g: str, table: str, local_id) -> None:
    db.add(OnecIdMap(organization_id=org_id, onec_type=onec_type, onec_guid=uuid.UUID(g), local_table=table,
                     local_id=local_id, import_run_id=run.id))  # fmt: skip


def _economic_kind(db: Session, org_id: uuid.UUID, run: OnecImportRun, p: dict) -> tuple[ActivityKind, bool]:
    """Subdiviziunea activității economice: aceeași denumire se refolosește; o legătură veche spre un grant
    nefolosit (adus la un import anterior) se mută pe subdiviziune, iar grantul gol se șterge."""
    name = (p["_description"] or p["_code"] or "Activitate economică")[:200]
    link = _link(db, org_id, "Catalog.НКО_Проекты", p["_guid"])
    if link and link.local_table == "activity_kinds" and (k := db.get(ActivityKind, link.local_id)):
        return k, False
    kind = db.scalar(select(ActivityKind).where(ActivityKind.organization_id == org_id,
                                                func.lower(ActivityKind.name) == name.lower()).limit(1))  # fmt: skip
    made = kind is None
    if made:
        plain = "".join(c for c in unicodedata.normalize("NFKD", name.upper()) if not unicodedata.combining(c))
        base = re.sub(r"[^A-Z0-9]+", "_", plain).strip("_")[:26] or "SUBDIV"
        code, i = base, 2
        while db.scalar(select(ActivityKind.id).where(ActivityKind.organization_id == org_id, ActivityKind.code == code)):
            code, i = f"{base}_{i}", i + 1
        n = db.scalar(select(func.count()).select_from(ActivityKind).where(ActivityKind.organization_id == org_id)) or 0
        kind = ActivityKind(organization_id=org_id, code=code, name=name, report_activity_type="economic", sort_order=n + 1)
        db.add(kind)
        db.flush()
    if link and link.local_table == "grants":
        old = db.get(Grant, link.local_id)
        link.local_table, link.local_id = "activity_kinds", kind.id
        db.flush()
        if old is not None and old.funding_type in ("economic", "donație"):
            try:
                with db.begin_nested():
                    db.delete(old)  # folosit undeva (o înregistrare, o factură): rămâne
            except IntegrityError:
                pass
    elif link is None:
        _remember(db, org_id, run, "Catalog.НКО_Проекты", p["_guid"], "activity_kinds", kind.id)
    return kind, made


def import_projects(db: Session, org_id: uuid.UUID, run: OnecImportRun, ib: Infobase, refs: dict) -> dict:
    """Completează `refs` cu („grant”, GUID) și („budget_line”, GUID) → id-urile ContaHub."""
    projects = ib.objects.get("Reference.НКО_Проекты", [])
    lines = [x for x in ib.objects.get("Reference.НКО_БюджетныеЛинии", []) if not x["_folder"]]
    line_project = {x["_guid"]: x["_owner"] for x in lines}
    # perioada proiectului: prima și ultima înregistrare pe liniile lui (în 1C proiectul nu are date)
    used: dict[str, list[date]] = {}
    for e in ib.entries:
        for kind, ref in e.sub_dt + e.sub_ct:
            p = ref if kind == "grant" else line_project.get(ref) if kind == "budget_line" else None
            if p:
                used.setdefault(p, []).append(e.period)
    year_end = date(date.today().year, 12, 31)
    created = reused = 0
    economic: list[str] = []
    owners = {x["_owner"] for x in lines}
    for p in projects:
        if p["_folder"]:
            continue
        kind = FUNDING.get(p.get("ВидФинансирования") or "", "grant")
        if kind == "donație" and p["_guid"] not in owners and p["_guid"] not in used:
            # 1C n-are loc pentru activitatea economică: se ținea ca „proiect” finanțat de fondator, fără linii de buget
            k, _ = _economic_kind(db, org_id, run, p)
            economic.append(k.name)
            continue
        link = _link(db, org_id, "Catalog.НКО_Проекты", p["_guid"])
        grant = db.get(Grant, link.local_id) if link else None
        if grant is None:
            code = (p["_code"] or p["_description"])[:40]
            title = p["_description"] or code
            grant = db.scalar(select(Grant).where(Grant.organization_id == org_id,
                                                  (Grant.code == code) | (func.lower(Grant.title) == title.lower())).limit(1))  # fmt: skip
            if grant is not None:
                reused += 1
            else:
                days = used.get(p["_guid"]) or [run.started_at.date() if run.started_at else date.today()]
                grant = Grant(organization_id=org_id, code=code, title=title,
                              funding_type=kind,
                              currency=(ib.names.get(p.get("Валюта") or "", "MDL") or "MDL")[:3],
                              total_amount=Decimal(p.get("СуммаПроекта") or 0).quantize(Decimal("0.01")),
                              accrue_funding_debt=bool(p.get("НачислятьЗадолженностьПоФинансированию")),
                              is_closed=bool(p.get("Закрыт")), start_date=min(days),
                              end_date=max(days) if p.get("Закрыт") else max(max(days), year_end))  # fmt: skip
                db.add(grant)
                db.flush()
                created += 1
            _remember(db, org_id, run, "Catalog.НКО_Проекты", p["_guid"], "grants", grant.id)
        else:
            total = Decimal(p.get("СуммаПроекта") or 0).quantize(Decimal("0.01"))
            if total and grant.total_amount == misread(total):
                grant.total_amount = total  # suma citită greșit de importul vechi (cifra în plus) se corectează
        refs[("grant", p["_guid"])] = grant.id
    db.flush()
    made = 0
    for x in lines:
        grant_id = refs.get(("grant", x["_owner"] or ""))
        if grant_id is None:
            continue
        link = _link(db, org_id, "Catalog.НКО_БюджетныеЛинии", x["_guid"])
        line = db.get(BudgetLine, link.local_id) if link else None
        if line is None:
            name = x["_description"] or x["_code"] or "?"
            line = db.scalar(select(BudgetLine).where(BudgetLine.grant_id == grant_id, func.lower(BudgetLine.name) == name.lower()).limit(1))
            if line is None:
                code = (x["_code"] or name)[:40]
                while db.scalar(select(BudgetLine.id).where(BudgetLine.grant_id == grant_id, BudgetLine.code == code).limit(1)):
                    code = f"{code}*"
                line = BudgetLine(grant_id=grant_id, code=code, name=name, planned_amount=Decimal(0))
                db.add(line)
                db.flush()
                made += 1
            _remember(db, org_id, run, "Catalog.НКО_БюджетныеЛинии", x["_guid"], "budget_lines", line.id)
        refs[("budget_line", x["_guid"])] = line.id
    db.flush()
    return {"grants": {"created": created, "existing": reused}, "budget_lines": {"created": made}, "economic": economic}
