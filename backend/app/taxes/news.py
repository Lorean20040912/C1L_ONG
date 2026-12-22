"""Noutățile fiscale: asistentul caută pe internet (Gemini cu Google Search), rezumă cu cuvintele lui (fapte, cifre,
date — fără a copia texte protejate) și propune modificări de cote; contabilul citește și acceptă sau ignoră.

La acceptare cotele propuse intră în `tax_rates` de la data intrării în vigoare (cota veche se închide cu o zi înainte),
cu trimitere la noutate; ce nu e o cotă cunoscută rămâne doar informare.
"""

import hashlib
import json
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import write_audit
from app.auth.deps import ADMIN_ROLES, POSTING_ROLES, OrgContext, get_org_context
from app.core.config import get_settings
from app.core.db import get_db
from app.taxes.models import LegalUpdate, TaxRate

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
CATEGORIES = ("tva", "salarii", "impozit_venit", "taxe_locale", "raportare", "contabilitate", "altele")

DEFAULT_QUERY = (
    "modificări fiscale noi în Republica Moldova: Codul fiscal, politica fiscală și vamală, cote de impozit, TVA, "
    "contribuții sociale (CNAS), prime medicale (CNAM), scutiri personale, salariul minim, termene și formulare de "
    "raportare SFS, taxe locale, standarde de contabilitate"
)

PROMPT = """Caută pe internet (surse oficiale de preferat: sfs.md, monitorul.fisc.md, mf.gov.md, legis.md, parlament.md,
gov.md, cnas.gov.md) {query}. Azi este {today}. Interesează-mă ce s-a aprobat sau publicat recent (ultimele luni) și
ce intră în vigoare în următorul an.

Răspunde DOAR cu un tablou JSON (fără alt text), maxim {limit} elemente, fiecare:
{{"title": "titlu scurt în română",
  "summary": "2-4 propoziții cu cuvintele tale: ce se schimbă, pentru cine, de când; cifrele exacte",
  "category": unul din {categories},
  "effective_from": "AAAA-LL-ZZ sau null",
  "source_url": "adresa paginii sursă",
  "source_title": "numele sursei",
  "rates": [{{"code": cod din lista de mai jos, "applies_to": "cim" | "civil" | null, "value": număr, "valid_from": "AAAA-LL-ZZ"}}]}}

Codurile de cote cunoscute de program (valoarea lor actuală): {codes}.
Pune în "rates" DOAR schimbările sigure ale acestor coduri, confirmate de sursă; altfel "rates": []. Nu inventa."""


class NewsError(Exception):
    pass


def _fingerprint(title: str, url: str | None) -> str:
    t = re.sub(r"[^0-9a-zăâîșțşţ]+", " ", (title or "").lower()).strip()
    return hashlib.sha1(f"{t}|{(url or '').split('?')[0]}".encode()).hexdigest()


def _date(v) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def current_rates(db: Session, on: date | None = None) -> dict[tuple[str, str | None], Decimal]:
    on = on or date.today()
    out = {}
    for r in db.scalars(select(TaxRate).where(TaxRate.valid_from <= on).order_by(TaxRate.valid_from)):
        if r.valid_to is None or r.valid_to >= on:
            out[(r.code, r.applies_to.value if r.applies_to else None)] = r.value
    return out


def parse_items(text: str) -> list[dict]:
    """Tabloul JSON din răspuns (și dacă vine între ```json ... ``` sau cu text în jur)."""
    m = re.search(r"\[.*\]", text or "", re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return []
    return [d for d in data if isinstance(d, dict) and d.get("title") and d.get("summary")]


def search(db: Session, query: str | None = None, limit: int = 6, http: httpx.Client | None = None) -> tuple[list[dict], list[dict]]:
    """(noutățile găsite, sursele web ale căutării). Cheia Gemini din .env; nu se trimit date ale utilizatorului."""
    s = get_settings()
    key = getattr(s, "gemini_api_key", None)
    if not key:
        raise NewsError("Căutarea pe internet folosește Gemini: lipsește GEMINI_API_KEY în .env.")
    codes = ", ".join(f"{c}{'/' + a if a else ''}={v.normalize():f}" for (c, a), v in sorted(current_rates(db).items(), key=lambda x: (x[0][0], x[0][1] or "")))
    prompt = PROMPT.format(query=(query or DEFAULT_QUERY)[:500], today=date.today().isoformat(), limit=limit,
                           categories=" | ".join(CATEGORIES), codes=codes)  # fmt: skip
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "tools": [{"google_search": {}}],
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 8192}}  # fmt: skip
    from app.assistant.llm import FALLBACK_MODEL, RATE_LIMIT_MODELS

    models = [getattr(s, "gemini_model", None) or FALLBACK_MODEL, "gemini-3.5-flash", FALLBACK_MODEL, *RATE_LIMIT_MODELS]
    limited = False
    post = http.post if http else httpx.post
    data = None
    for model in dict.fromkeys(models):
        try:
            resp = post(GEMINI_URL.format(model=model), json=body, headers={"x-goog-api-key": key}, timeout=120)
        except httpx.HTTPError:
            continue
        if resp.status_code == 200:
            data = resp.json()
            break
        if resp.status_code == 429:  # fiecare model are limita lui: se încearcă următorul
            limited = resp
    if data is None and limited is not False:
        from app.assistant.llm import rate_limit_message

        raise NewsError(rate_limit_message(limited))
    if data is None:
        raise NewsError("Căutarea pe internet nu a răspuns; încercați din nou.")
    cand = (data.get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts") or [] if not p.get("thought"))
    sources = [{"title": (c.get("web") or {}).get("title"), "uri": (c.get("web") or {}).get("uri")}
               for c in (cand.get("groundingMetadata") or {}).get("groundingChunks") or []]  # fmt: skip
    return parse_items(text), sources


def clean_rates(db: Session, rates) -> list[dict]:
    """Doar codurile cunoscute, valori numerice plauzibile și date valide; fără schimbări care nu schimbă nimic."""
    known = current_rates(db)
    codes = {c for c, _ in known}
    out = []
    for r in rates if isinstance(rates, list) else []:
        if not isinstance(r, dict) or r.get("code") not in codes:
            continue
        applies = r.get("applies_to") if r.get("applies_to") in ("cim", "civil") else None
        variants = [a for c, a in known if c == r["code"]]
        if applies not in variants:
            # modelul n-a spus (corect) tipul contractului: dacă codul are o singură variantă, e aceea; altfel nu ghicim
            if len(variants) != 1:
                continue
            applies = variants[0]
        try:
            value = Decimal(str(r.get("value")))
        except (InvalidOperation, ValueError):
            continue
        when = _date(r.get("valid_from"))
        if when is None or value < 0 or value > 10_000_000:
            continue
        cur = known.get((r["code"], applies))
        if cur is not None and cur == value:
            continue
        out.append({"code": r["code"], "applies_to": applies, "value": str(value), "valid_from": when.isoformat(),
                    "current": str(cur) if cur is not None else None})  # fmt: skip
    return out


def store(db: Session, items: list[dict], user_id: uuid.UUID | None, sources: list[dict] | None = None) -> list[LegalUpdate]:
    added = []
    for it in items:
        url = str(it.get("source_url") or "")[:500] or None
        if url and not url.startswith("http"):
            url = None
        if url is None and sources:
            url = sources[0].get("uri")
        fp = _fingerprint(str(it["title"]), url)
        if db.scalar(select(LegalUpdate.id).where(LegalUpdate.fingerprint == fp)):
            continue
        cat = it.get("category") if it.get("category") in CATEGORIES else "altele"
        row = LegalUpdate(fingerprint=fp, title=str(it["title"])[:300], summary=str(it["summary"])[:3000], category=cat,
                          effective_from=_date(it.get("effective_from")), source_url=url,
                          source_title=(str(it.get("source_title"))[:200] if it.get("source_title") else None),
                          proposed=clean_rates(db, it.get("rates")), found_by=user_id)  # fmt: skip
        db.add(row)
        db.flush()
        added.append(row)
    return added


def accept(db: Session, upd: LegalUpdate, user_id: uuid.UUID) -> list[dict]:
    """Cotele propuse intră în vigoare: cota veche se închide cu o zi înainte, cea nouă se adaugă cu trimitere."""
    from app.core.enums import ContractType

    applied = []
    for p in upd.proposed or []:
        when = date.fromisoformat(p["valid_from"])
        applies = ContractType(p["applies_to"]) if p.get("applies_to") else None
        same = select(TaxRate).where(TaxRate.code == p["code"], TaxRate.applies_to.is_(None) if applies is None else TaxRate.applies_to == applies)
        if db.scalar(same.where(TaxRate.valid_from == when)):
            continue
        for old in db.scalars(same.where(TaxRate.valid_from < when)):
            if old.valid_to is None or old.valid_to >= when:
                old.valid_to = when - timedelta(days=1)
        db.add(TaxRate(code=p["code"], applies_to=applies, value=Decimal(p["value"]), valid_from=when,
                       legal_basis=f"{upd.title} — {upd.source_title or 'sursa'}"[:500], source_url=upd.source_url,
                       approved_by=user_id, legal_update_id=upd.id))  # fmt: skip
        applied.append(p)
    upd.status, upd.decided_by, upd.decided_at = "accepted", user_id, datetime.now(timezone.utc)
    return applied


# ───────────────────────── API ─────────────────────────

router = APIRouter(prefix="/organizations/{organization_id}/legal-updates", tags=["noutăți fiscale"])


class UpdateOut(BaseModel):
    id: uuid.UUID
    title: str
    summary: str
    category: str | None
    effective_from: date | None
    source_url: str | None
    source_title: str | None
    proposed: list
    status: str
    found_at: datetime | None


class ScanIn(BaseModel):
    query: str | None = Field(default=None, max_length=500)


@router.get("", response_model=list[UpdateOut])
def list_updates(state: str | None = "new", ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)):
    q = select(LegalUpdate).order_by(LegalUpdate.found_at.desc()).limit(100)
    if state and state != "all":
        q = q.where(LegalUpdate.status == state)
    return list(db.scalars(q))


@router.post("/scan")
def scan(body: ScanIn | None = None, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    try:
        items, sources = search(db, (body or ScanIn()).query)
    except NewsError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None
    added = store(db, items, ctx.user.id, sources)
    db.commit()
    return {"found": len(items), "new": len(added), "sources": sources[:8]}


@router.post("/{update_id}/accept")
def accept_update(update_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(ADMIN_ROLES)
    upd = db.get(LegalUpdate, update_id)
    if upd is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Noutatea nu a fost găsită")
    if upd.status != "new":
        raise HTTPException(status.HTTP_409_CONFLICT, "Noutatea a fost deja tratată")
    applied = accept(db, upd, ctx.user.id)
    write_audit(db, action="legal_update_accept", entity="legal_updates", entity_id=upd.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"rates": applied})  # fmt: skip
    db.commit()
    return {"applied": applied}


@router.post("/{update_id}/dismiss")
def dismiss_update(update_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> dict:
    ctx.require(POSTING_ROLES)
    upd = db.get(LegalUpdate, update_id)
    if upd is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Noutatea nu a fost găsită")
    upd.status, upd.decided_by, upd.decided_at = "dismissed", ctx.user.id, datetime.now(timezone.utc)
    db.commit()
    return {"ok": True}
