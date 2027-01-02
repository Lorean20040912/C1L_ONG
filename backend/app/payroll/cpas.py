"""„Completează CPAS automat”: codul personal de asigurări sociale din declarațiile depuse (XML).

Nu există un serviciu public care să dea CPAS-ul după IDNP (Acces CPAS de la CNAS cere autentificarea persoanei),
așa că programul îl ia din declarațiile pe care contabilul le are deja: IPC21 (Tabelul 2, `dinamicTable2/row`),
IRM19 și alte declarații CNAS cu același tabel nominal (`row` cu `c3` = IDNP, `c4` = CPAS). Se completează doar
persoanele fără CPAS, potrivite după IDNP; ce diferă de CPAS-ul existent se arată, nu se suprascrie.
Din importul 1C CPAS-ul vine deja (`onec_import/infobase.py`, „СтраховойНомерПФР”), tot doar unde fișa nu-l are.
"""

import base64
import binascii
import io
import re
import uuid
import zipfile
from collections import defaultdict
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import POSTING_ROLES, OrgContext, get_org_context
from app.core import crypto
from app.core.db import get_db
from app.payroll.models import Person

router = APIRouter(prefix="/organizations/{organization_id}/persons/cpas-fill", tags=["persoane fizice"])
IDNP_RE = re.compile(r"\d{13}")
MAX_BYTES = 20 * 1024 * 1024


def normalize_cpas(value: str | None) -> str | None:
    """CPAS fără spații; gol → None. Ridică ValueError dacă are altceva decât cifre."""
    v = re.sub(r"\s", "", value or "")
    if not v:
        return None
    if not v.isdigit():
        raise ValueError("CPAS are doar cifre")
    if len(v) > 20:
        raise ValueError("CPAS e prea lung")
    return v


def cpas_warning(cpas: str | None, idnp: str | None = None) -> str | None:
    """Verificare blândă (nu blochează): lungimea obișnuită și confuzia cu IDNP-ul."""
    if not cpas:
        return None
    if idnp and cpas == idnp:
        return "CPAS e la fel ca IDNP-ul — verificați (sunt coduri diferite)"
    if len(cpas) < 9:
        return "CPAS pare prea scurt — verificați în declarația CNAS"
    if len(cpas) > 13:
        return "CPAS pare prea lung — verificați în declarația CNAS"
    return None


class FileIn(BaseModel):
    file_name: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=4)


class FillIn(BaseModel):
    files: list[FileIn] = Field(min_length=1, max_length=50)
    person_ids: list[uuid.UUID] | None = None  # la aplicare: doar acestea (implicit toate cele „de completat”)


class FillRow(BaseModel):
    person_id: uuid.UUID | None
    person_name: str | None
    idnp_masked: str
    current_cpas: str | None
    found_cpas: str | None
    status: str  # fill / same / conflict / ambiguous / not_found
    note: str | None = None
    sources: list[str] = []


class FillOut(BaseModel):
    rows: list[FillRow]
    files_read: int
    errors: list[str] = []
    filled: int = 0


def _xml_blobs(f: FileIn) -> list[tuple[str, bytes]]:
    try:
        data = base64.b64decode(f.content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError(f"{f.file_name}: fișierul nu e codificat corect") from None
    if len(data) > MAX_BYTES:
        raise ValueError(f"{f.file_name}: fișierul e mai mare de 20 MB")
    if data[:2] == b"PK":
        out = []
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for info in z.infolist():
                if info.filename.lower().endswith(".xml") and info.file_size <= MAX_BYTES:
                    out.append((f"{f.file_name}/{info.filename}", z.read(info)))
        return out
    return [(f.file_name, data)]


def parse_pairs(name: str, data: bytes) -> list[tuple[str, str]]:
    """Perechile (IDNP, CPAS) din tabelul nominal: orice `row` cu `c3` de 13 cifre și `c4` din cifre."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        raise ValueError(f"{name}: nu e un XML valid") from None
    out = []
    for row in root.iter("row"):
        c3, c4 = row.find("c3"), row.find("c4")
        idnp = (c3.text or "").strip() if c3 is not None else ""
        cpas = re.sub(r"\s", "", (c4.text or "") if c4 is not None else "")
        if IDNP_RE.fullmatch(idnp) and cpas.isdigit():
            out.append((idnp, cpas))
    return out


def plan(db: Session, organization_id: uuid.UUID, files: list[FileIn]) -> FillOut:
    found: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))  # idnp → cpas → fișiere
    errors, read = [], 0
    for f in files:
        try:
            blobs = _xml_blobs(f)
        except (ValueError, zipfile.BadZipFile) as exc:
            errors.append(str(exc) if isinstance(exc, ValueError) else f"{f.file_name}: arhiva zip nu se poate deschide")
            continue
        for name, data in blobs:
            try:
                pairs = parse_pairs(name, data)
            except ValueError as exc:
                errors.append(str(exc))
                continue
            read += 1
            if not pairs:
                errors.append(f"{name}: nu are tabelul nominal cu IDNP și CPAS")
            for idnp, cpas in pairs:
                found[idnp][cpas].add(name)
    persons = {crypto.decrypt(p.idnp_enc): p for p in db.scalars(select(Person).where(Person.organization_id == organization_id))}
    rows = []
    for idnp, variants in found.items():
        p = persons.get(idnp)
        sources = sorted({s for names in variants.values() for s in names})
        base = dict(person_id=p.id if p else None, person_name=p.full_name if p else None, idnp_masked=crypto.mask(idnp),
                    current_cpas=p.cpas if p else None, sources=sources)  # fmt: skip
        if len(variants) > 1:
            rows.append(FillRow(**base, found_cpas=", ".join(sorted(variants)), status="ambiguous",
                                note="declarațiile au CPAS diferite pentru aceeași persoană — alegeți de mână"))  # fmt: skip
            continue
        cpas = next(iter(variants))
        if p is None:
            rows.append(FillRow(**base, found_cpas=cpas, status="not_found", note="persoana cu acest IDNP nu e în program"))
        elif not p.cpas:
            rows.append(FillRow(**base, found_cpas=cpas, status="fill", note=cpas_warning(cpas, idnp)))
        elif p.cpas == cpas:
            rows.append(FillRow(**base, found_cpas=cpas, status="same"))
        else:
            rows.append(FillRow(**base, found_cpas=cpas, status="conflict", note="fișa are alt CPAS; nu se schimbă automat"))
    order = {"fill": 0, "conflict": 1, "ambiguous": 2, "not_found": 3, "same": 4}
    rows.sort(key=lambda r: (order[r.status], r.person_name or "", r.idnp_masked))
    return FillOut(rows=rows, files_read=read, errors=errors)


@router.post("/preview", response_model=FillOut)
def preview(body: FillIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> FillOut:
    ctx.require(POSTING_ROLES)
    return plan(db, ctx.organization_id, body.files)


@router.post("/apply", response_model=FillOut)
def apply(body: FillIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> FillOut:
    ctx.require(POSTING_ROLES)
    out = plan(db, ctx.organization_id, body.files)
    wanted = set(body.person_ids) if body.person_ids is not None else None
    n = 0
    for r in out.rows:
        if r.status != "fill" or (wanted is not None and r.person_id not in wanted):
            continue
        p = db.get(Person, r.person_id)
        if p is None or p.organization_id != ctx.organization_id or p.cpas:
            continue
        p.cpas = r.found_cpas
        n += 1
        write_audit(db, action="update", entity="persons", entity_id=p.id, organization_id=ctx.organization_id, user_id=ctx.user.id,
                    old_values={"cpas": None}, new_values={"cpas": p.cpas, "source": "declarație XML"})  # fmt: skip
    if n == 0 and not out.rows:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Fișierele nu au niciun CPAS de completat")
    db.commit()
    out.filled = n
    return out
