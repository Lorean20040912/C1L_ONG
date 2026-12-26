"""Căutarea în registrele publice după IDNO (expertul „Bază nouă”, contrapartide, rechizitele organizației)."""

from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user
from app.core.db import get_db
from app.registry import service

router = APIRouter(prefix="/registry", tags=["registre publice"])


class CompanyOut(BaseModel):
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
    vat_payer: bool | None
    vat_registered_on: date | None
    vat_cancelled_on: date | None
    registry_as_of: date | None
    vat_as_of: date | None
    source: str | None


class SourceOut(BaseModel):
    kind: str
    resource: str
    as_of: date | None
    rows: int
    imported_at: datetime


@router.get("/idno/{idno}", response_model=CompanyOut)
def by_idno(idno: str, _user=Depends(get_current_user), db: Session = Depends(get_db)) -> CompanyOut:
    if not (len(idno) == 13 and idno.isdigit()):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "IDNO are exact 13 cifre")
    info = service.lookup(db, idno)
    if info is None:
        detail = "IDNO nu e în registrul ASP încărcat" if service.sources(db) else (
            "Registrele publice nu sunt încărcate — rulați actualizarea (python -m app.registry.update)"
        )
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail)
    return CompanyOut(**info.as_dict())


@router.get("/status", response_model=list[SourceOut])
def registry_status(_user=Depends(get_current_user), db: Session = Depends(get_db)) -> list[SourceOut]:
    return [SourceOut.model_validate(r, from_attributes=True) for r in service.sources(db).values()]
