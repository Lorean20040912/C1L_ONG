"""Acțiunile asistentului: el PROPUNE o modificare (cu „înainte → după”), utilizatorul o aplică cu un buton.

Propunerea se verifică pe loc (documentul există, e al organizației, nu e înregistrat, valorile sunt valide), se
păstrează în mesajul asistentului și se aplică abia la confirmare, cu drepturile utilizatorului și prin aceleași
funcții ca ecranele (aceleași verificări, jurnal de audit). Nimic nu se schimbă fără clic.
"""

import re
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import ADMIN_ROLES, POSTING_ROLES, OrgContext

KIND_RO = {"fixed_asset": "mijloc fix", "low_value_item": "OMVSD", "material": "materiale", "goods": "mărfuri", "service": "servicii"}
KIND_ALIASES = {"mijloc fix": "fixed_asset", "mf": "fixed_asset", "omvsd": "low_value_item", "obiecte de mică valoare": "low_value_item",
                "materiale": "material", "material": "material", "mărfuri": "goods", "marfuri": "goods", "marfa": "goods",
                "servicii": "service", "serviciu": "service"}  # fmt: skip

COLORS = {"albastru": "#2b6cb0", "verde": "#2f855a", "roșu": "#c53030", "rosu": "#c53030", "violet": "#6b46c1", "mov": "#6b46c1",
          "portocaliu": "#dd6b20", "galben": "#f5d34b", "gri": "#718096", "turcoaz": "#2c7a7b", "roz": "#d53f8c",
          "negru": "#2d3748"}  # fmt: skip
UI_KEYS = {"accent", "font_size", "density", "buttons", "theme"}
UI_VALUES = {"font_size": ("mic", "normal", "mare", "foarte mare"), "density": ("compact", "normal", "aerisit"),
             "buttons": ("stânga", "dreapta", "centru"), "theme": ("luminos", "întunecat")}  # fmt: skip

SETTINGS = {
    "fixed_asset_threshold": ("Pragul mijloacelor fixe (lei, valoarea unitară)", Decimal("0"), Decimal("1000000")),
    "stale_receivable_days": ("Creanțe vechi după (zile)", Decimal("1"), Decimal("3650")),
    "stale_stock_days": ("Stocuri fără mișcare după (zile)", Decimal("1"), Decimal("3650")),
    "tolerance": ("Toleranța verificărilor (lei)", Decimal("0"), Decimal("100")),
}

ACTION_TOOLS: list[dict] = [
    {
        "name": "propose_sales_invoice",
        "description": (
            "Propune o factură EMISĂ nouă (ciornă, neînregistrată) către un client: clientul după denumire sau IDNO, data, "
            "rândurile (denumire, cantitate, preț fără TVA sau suma fără TVA, cota TVA doar dacă utilizatorul o spune — altfel se ia "
            "după firmă). Utilizatorul confirmă cu un "
            "buton; apoi o verifică și o înregistrează din „Facturi emise”."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "client": {"type": "string", "description": "denumirea (sau o parte) ori IDNO-ul clientului"},
                "doc_date": {"type": "string", "description": "AAAA-LL-ZZ; gol = azi"},
                "due_date": {"type": "string", "description": "AAAA-LL-ZZ, termenul de plată"},
                "lines": {"type": "array", "minItems": 1, "items": {"type": "object", "properties": {
                    "description": {"type": "string"}, "quantity": {"type": "number"}, "unit_price": {"type": "number"},
                    "amount": {"type": "number", "description": "fără TVA"}, "vat_rate": {"type": "number"}},
                    "required": ["description"]}},
            },
            "required": ["client", "lines"],
        },  # fmt: skip
    },
    {
        "name": "propose_invoice_change",
        "description": (
            "Propune modificarea unei facturi primite NEÎNREGISTRATE (număr, dată, rânduri: denumire, cantitate, preț, "
            "cota TVA, suma cu TVA, felul — mijloc fix / OMVSD / materiale / mărfuri / servicii; ștergere sau adăugare "
            "de rânduri). Rândurile se numerotează de la 1, ca în get_invoice. Trimite DOAR rândurile și câmpurile pe care "
            "utilizatorul a cerut să le schimbe (fără felul, cota sau suma dacă nu le-a cerut). Utilizatorul confirmă cu un buton."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "document_id": {"type": "string"},
                "doc_number": {"type": "string"},
                "doc_date": {"type": "string", "description": "AAAA-LL-ZZ"},
                "lines": {"type": "array", "items": {"type": "object", "properties": {
                    "position": {"type": "integer"}, "description": {"type": "string"}, "quantity": {"type": "number"},
                    "unit_price": {"type": "number"}, "vat_rate": {"type": "number"}, "amount": {"type": "number"},
                    "kind": {"type": "string", "enum": list(KIND_RO)}, "delete": {"type": "boolean"}}, "required": ["position"]}},
                "add_lines": {"type": "array", "items": {"type": "object", "properties": {
                    "description": {"type": "string"}, "quantity": {"type": "number"}, "unit_price": {"type": "number"},
                    "vat_rate": {"type": "number"}, "amount": {"type": "number"}, "kind": {"type": "string", "enum": list(KIND_RO)}},
                    "required": ["description", "amount"]}},
                "reason": {"type": "string"},
            },
            "required": ["document_id"],
        },  # fmt: skip
    },
    {
        "name": "propose_ui_change",
        "description": (
            "Propune schimbări de aspect ale interfeței pentru utilizatorul curent: accent (culoarea butoanelor și a "
            "barei: nume ca „albastru” sau cod #rrggbb), font_size (mic | normal | mare | foarte mare), density "
            "(compact | normal | aerisit), buttons (stânga | dreapta | centru — unde stau butoanele în bare), theme "
            "(luminos | întunecat); reset=true revine la aspectul implicit."
        ),
        "input_schema": {
            "type": "object",
            "properties": {k: {"type": "string"} for k in sorted(UI_KEYS)} | {"reset": {"type": "boolean"}},
        },
    },
    {
        "name": "propose_setting_change",
        "description": (
            "Propune schimbarea unei setări de calcul a organizației: fixed_asset_threshold (pragul mijloacelor fixe "
            "din politica contabilă), stale_receivable_days, stale_stock_days, tolerance."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"setting": {"type": "string", "enum": list(SETTINGS)}, "value": {"type": "number"}, "reason": {"type": "string"}},
            "required": ["setting", "value"],
        },
    },
    {
        "name": "propose_tax_rate",
        "description": (
            "Propune o cotă / sumă fiscală nouă (formula de calcul a salariilor, TVA, rețineri) de la o dată: codul "
            "din list_tax_rates (pentru o cotă TVA nouă: cod nou VAT_<NUME>, ex. VAT_HORECA), valoarea, data intrării în vigoare "
            "și temeiul legal (obligatoriu, cu sursa)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"code": {"type": "string"}, "applies_to": {"type": "string", "enum": ["cim", "civil"]},
                           "value": {"type": "number"}, "valid_from": {"type": "string"}, "legal_basis": {"type": "string"},
                           "source_url": {"type": "string"}},
            "required": ["code", "value", "valid_from", "legal_basis"],
        },  # fmt: skip
    },
    {
        "name": "propose_accept_legal_update",
        "description": "Propune acceptarea unei noutăți fiscale găsite (id din list_fiscal_news): cotele ei intră în program.",
        "input_schema": {"type": "object", "properties": {"update_id": {"type": "string"}}, "required": ["update_id"]},
    },
]


class ActionError(Exception):
    pass


def _dec(v, name: str) -> Decimal:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise ActionError(f"Valoare invalidă pentru {name}: {v!r}") from None
    if not d.is_finite():
        raise ActionError(f"Valoare invalidă pentru {name}")
    return d


def _kind(v) -> str | None:
    if v is None:
        return None
    s = str(v).strip().lower()
    if s in KIND_RO:
        return s
    if s in KIND_ALIASES:
        return KIND_ALIASES[s]
    raise ActionError(f"Fel de rând necunoscut: {v!r} (mijloc fix, OMVSD, materiale, mărfuri, servicii)")


# ───────────────────────── factura ─────────────────────────


def _invoice(db: Session, ctx: OrgContext, document_id: str):
    from app.documents.invoices_router import get_invoice

    try:
        doc_id = uuid.UUID(str(document_id))
    except ValueError:
        raise ActionError("Identificator de document invalid; căutați întâi factura cu find_documents") from None
    try:
        return get_invoice(doc_id, ctx=ctx, db=db)
    except HTTPException as exc:
        raise ActionError(str(exc.detail)) from None


def _same(old, new) -> bool:
    if old is None or new is None:
        return old is None and new is None
    try:
        return Decimal(str(old)) == Decimal(str(new))
    except (InvalidOperation, ValueError):
        return str(old).strip() == str(new).strip()


def invoice_view(db: Session, ctx: OrgContext, document_id: str) -> dict:
    inv = _invoice(db, ctx, document_id)
    return {
        "document_id": str(inv.document_id), "numar": inv.doc_number, "serie": inv.series, "data": str(inv.doc_date),
        "furnizor": inv.counterparty_name, "total": str(inv.total_amount), "inregistrata": bool(inv.is_posted),
        "randuri": [{"rand": i + 1, "denumire": ln.description, "cantitate": str(ln.quantity) if ln.quantity is not None else None,
                     "pret": str(ln.unit_price) if ln.unit_price is not None else None,
                     "cota_tva": str(ln.vat_rate) if ln.vat_rate is not None else None, "suma_cu_tva": str(ln.amount),
                     "fel": KIND_RO.get(ln.line_kind.value, ln.line_kind.value)} for i, ln in enumerate(inv.lines)],
    }  # fmt: skip


def _new_invoice_body(db: Session, ctx: OrgContext, a: dict):
    from app.documents.invoices_router import InvoiceIn, InvoiceLineIn

    inv = _invoice(db, ctx, a["document_id"])
    if inv.is_posted:
        raise ActionError("Factura este înregistrată: anulați întâi înregistrarea (butonul „Anulează înregistrarea”), apoi cereți din nou.")
    lines = [InvoiceLineIn(**{k: getattr(ln, k) for k in InvoiceLineIn.model_fields}) for ln in inv.lines]
    changes: list[str] = []
    deleted: set[int] = set()
    for ch in a.get("lines") or []:
        pos = int(ch.get("position") or 0)
        if not 1 <= pos <= len(lines):
            raise ActionError(f"Factura are {len(lines)} rânduri; rândul {pos} nu există")
        ln = lines[pos - 1]
        if ch.get("delete"):
            deleted.add(pos)
            changes.append(f"rândul {pos} „{ln.description}” se șterge")
            continue
        old_q, old_p, old_amount = ln.quantity, ln.unit_price, ln.amount
        upd: dict[str, Any] = {}
        if ch.get("description"):
            upd["description"] = str(ch["description"])[:300]
        if ch.get("quantity") is not None:
            upd["quantity"] = _dec(ch["quantity"], "cantitate").quantize(Decimal("0.001"))
        if ch.get("unit_price") is not None:
            upd["unit_price"] = _dec(ch["unit_price"], "preț").quantize(Decimal("0.0001"))
        if ch.get("vat_rate") is not None:
            r = _dec(ch["vat_rate"], "cota TVA")
            if r not in (0, 6, 8, 12, 20):
                raise ActionError(f"Cota TVA {r}% nu există în Moldova (0, 6, 8, 12, 20)")
            upd["vat_rate"] = r
        # AI-ul retrimite adesea rândul întreg: rămân doar câmpurile care chiar se schimbă
        upd = {k: v for k, v in upd.items() if not _same(getattr(ln, k), v)}
        if ch.get("amount") is not None and not _same(ln.amount, _dec(ch["amount"], "suma").quantize(Decimal("0.01"))):
            upd["amount"] = _dec(ch["amount"], "suma").quantize(Decimal("0.01"))
        elif ch.get("amount") is not None and not ({"quantity", "unit_price", "vat_rate"} & upd.keys()):
            pass
        elif "quantity" in upd or "unit_price" in upd or "vat_rate" in upd:
            # suma se recalculează păstrând convenția rândului (preț cu sau fără TVA) — proporțional cu cantitate × preț
            q, p = upd.get("quantity", old_q), upd.get("unit_price", old_p)
            rate_old, rate_new = ln.vat_rate or 0, upd.get("vat_rate", ln.vat_rate) or 0
            if q is not None and p is not None and old_q and old_p:
                base = old_amount * (q * p) / (old_q * old_p)
            elif q is not None and p is not None:
                base = q * p
            else:
                base = old_amount
            upd["amount"] = (base * (100 + Decimal(rate_new)) / (100 + Decimal(rate_old))).quantize(Decimal("0.01"))
        if ch.get("kind"):
            from app.core.enums import LineKind

            if LineKind(_kind(ch["kind"])) != ln.line_kind:
                upd["line_kind"] = LineKind(_kind(ch["kind"]))
                # bunul din nomenclator are contul felului vechi (211 / 217): rândul se înregistrează pe contul felului nou
                upd["stock_item_id"] = None
                upd["account_id"] = None
                upd["put_into_use"] = upd["line_kind"].value not in ("low_value_item", "fixed_asset")
        before = {k: getattr(ln, k) for k in upd}
        for k, v in upd.items():
            setattr(ln, k, v)
        if upd:
            diff = ", ".join(f"{_ro(k)}: {_fmt(before[k])} → {_fmt(v)}" for k, v in upd.items()
                             if k not in ("account_id", "stock_item_id", "put_into_use"))  # fmt: skip
            changes.append(f"rândul {pos} „{ln.description}”: {diff}")
    lines = [ln for i, ln in enumerate(lines, 1) if i not in deleted]
    for add in a.get("add_lines") or []:
        from app.core.enums import LineKind

        amount = _dec(add.get("amount"), "suma").quantize(Decimal("0.01"))
        if amount <= 0:
            raise ActionError("Suma rândului nou trebuie să fie pozitivă")
        lines.append(InvoiceLineIn(description=str(add["description"])[:300], amount=amount,
                                   quantity=_dec(add["quantity"], "cantitate") if add.get("quantity") is not None else None,
                                   unit_price=_dec(add["unit_price"], "preț") if add.get("unit_price") is not None else None,
                                   vat_rate=_dec(add["vat_rate"], "cota TVA") if add.get("vat_rate") is not None else None,
                                   line_kind=LineKind(_kind(add.get("kind")) or "service")))  # fmt: skip
        changes.append(f"rând nou „{add['description']}” {amount} lei")
    if not lines:
        raise ActionError("Factura trebuie să păstreze cel puțin un rând")
    for ln in lines:
        if ln.amount <= 0:
            raise ActionError(f"Suma rândului „{ln.description}” trebuie să fie pozitivă")
    number = str(a["doc_number"])[:50] if a.get("doc_number") else inv.doc_number
    when = inv.doc_date
    if a.get("doc_date"):
        try:
            when = date.fromisoformat(str(a["doc_date"])[:10])
        except ValueError:
            raise ActionError("Data trebuie în formatul AAAA-LL-ZZ") from None
    if number != inv.doc_number:
        changes.insert(0, f"numărul: {inv.doc_number} → {number}")
    if when != inv.doc_date:
        changes.insert(0, f"data: {inv.doc_date} → {when}")
    if not changes:
        raise ActionError("Nu ați cerut nicio modificare")
    body = InvoiceIn(doc_number=number, series=inv.series, doc_date=when, counterparty_id=inv.counterparty_id, lines=lines, version=inv.version)
    total = sum((ln.amount for ln in lines), Decimal(0))
    return inv, body, changes, total


def _ro(k: str) -> str:
    return {"description": "denumirea", "quantity": "cantitatea", "unit_price": "prețul", "vat_rate": "cota TVA", "amount": "suma",
            "line_kind": "felul"}.get(k, k)  # fmt: skip


def _fmt(v) -> str:
    if v is None:
        return "—"
    if hasattr(v, "value"):
        return KIND_RO.get(v.value, v.value)
    if isinstance(v, Decimal):
        return f"{v.normalize():f}"
    return str(v)


# ───────────────────────── interfața ─────────────────────────


def _ui_values(a: dict) -> dict:
    if a.get("reset"):
        return {}
    out = {}
    for k in UI_KEYS:
        v = a.get(k)
        if v in (None, ""):
            continue
        v = str(v).strip().lower()
        if k == "accent":
            v = COLORS.get(v, v)
            if not re.fullmatch(r"#[0-9a-f]{6}", v):
                raise ActionError(f"Culoare necunoscută: {a[k]!r} (un nume ca „albastru” sau un cod #rrggbb)")
        else:
            norm = v.replace("stanga", "stânga").replace("intunecat", "întunecat")
            if norm not in UI_VALUES[k]:
                raise ActionError(f"{k}: alegeți una din {', '.join(UI_VALUES[k])}")
            v = norm
        out[k] = v
    if not out:
        raise ActionError("Spuneți ce să schimb: culoarea, mărimea literelor, densitatea, locul butoanelor sau tema")
    return out


def _current_ui(db: Session, ctx: OrgContext) -> dict:
    from app.service_admin.models import UserPref

    row = db.scalar(select(UserPref).where(UserPref.user_id == ctx.user.id, UserPref.organization_id == ctx.organization_id,
                                           UserPref.scope == "general", UserPref.key == "ui"))  # fmt: skip
    return dict(row.value) if row and isinstance(row.value, dict) else {}


# ───────────────────────── propunere / aplicare ─────────────────────────


def _sales_body(db: Session, ctx: OrgContext, a: dict):
    """Clientul găsit și corpul facturii emise; erori clare dacă lipsesc date."""
    from sqlalchemy import func, or_

    from app.catalogs.models import Counterparty
    from app.sales.router import InvoiceIn, LineIn

    q = str(a.get("client") or "").strip()
    if not q:
        raise ActionError("Spuneți clientul (denumirea sau IDNO)")
    found = db.scalars(select(Counterparty).where(Counterparty.organization_id == ctx.organization_id,
                                                  or_(Counterparty.idno == q, func.lower(Counterparty.name).contains(q.lower())))
                       .order_by(Counterparty.name).limit(6)).all()  # fmt: skip
    if not found:
        raise ActionError(f"Nu am găsit clientul „{q}” în contrapartide")
    if len(found) > 1 and not any(c.idno == q or c.name.lower() == q.lower() for c in found):
        raise ActionError("Sunt mai mulți clienți potriviți: " + "; ".join(f"{c.name} ({c.idno or 'fără IDNO'})" for c in found)
                          + ". Precizați care.")  # fmt: skip
    cp = next((c for c in found if c.idno == q or c.name.lower() == q.lower()), found[0])
    try:
        when = date.fromisoformat(a["doc_date"]) if a.get("doc_date") else date.today()
        due = date.fromisoformat(a["due_date"]) if a.get("due_date") else None
    except ValueError:
        raise ActionError("Data trebuie în formatul AAAA-LL-ZZ") from None
    from app.sales import service as sales_service
    from app.sales.router import _allowed_rates

    payer = sales_service.vat_payer_on(db, ctx.organization_id, when)
    allowed = {Decimal(r) for r in _allowed_rates(db, when)} if payer else {Decimal(0)}
    standard = max(allowed) if payer else Decimal(0)
    lines = []
    for i, ln in enumerate(a.get("lines") or [], 1):
        qty = _dec(ln["quantity"], f"Cantitatea rândului {i}") if ln.get("quantity") not in (None, "") else None
        price = _dec(ln["unit_price"], f"Prețul rândului {i}") if ln.get("unit_price") not in (None, "") else None
        amount = _dec(ln["amount"], f"Suma rândului {i}") if ln.get("amount") not in (None, "") else None
        if amount is None and qty is not None and price is not None:
            amount = (qty * price).quantize(Decimal("0.01"))
        if amount is None or amount <= 0:
            raise ActionError(f"Rândul {i}: lipsește suma (sau cantitatea și prețul)")
        if ln.get("vat_rate") in (None, ""):
            vat = standard  # plătitorul: cota standard; neplătitorul: 0
        else:
            vat = _dec(ln["vat_rate"], f"Cota TVA a rândului {i}")
        if not payer and vat > 0:
            raise ActionError(f"Organizația nu este plătitoare de TVA la {when:%d.%m.%Y}: factura se emite fără TVA")
        if payer and vat not in allowed:
            raise ActionError(f"Rândul {i}: cota TVA {vat.normalize():f}% nu se aplică la {when:%d.%m.%Y} "
                              f"(cotele în vigoare: {', '.join(f'{r.normalize():f}%' for r in sorted(allowed))})")  # fmt: skip
        lines.append(LineIn(description=str(ln.get("description") or "")[:300] or f"Rândul {i}", quantity=qty, unit_price=price,
                            amount=amount, vat_rate=vat))  # fmt: skip
    if not lines:
        raise ActionError("Factura are nevoie de cel puțin un rând")
    body = InvoiceIn(doc_date=when, due_date=due, counterparty_id=cp.id, lines=lines)
    net = sum((ln.amount for ln in lines), Decimal(0))
    vat_total = sum(((ln.amount * ln.vat_rate / 100).quantize(Decimal("0.01")) for ln in lines), Decimal(0))
    return cp, body, net, vat_total


def propose(db: Session, ctx: OrgContext, name: str, a: dict) -> dict:
    """Verifică propunerea și întoarce rezumatul (fără să schimbe ceva). Ridică ActionError cu motivul."""
    if name == "propose_invoice_change":
        ctx.require(POSTING_ROLES)
        inv, body, changes, total = _new_invoice_body(db, ctx, a)
        return {"summary": f"Factura {inv.doc_number} ({inv.counterparty_name or ''}): " + "; ".join(changes) +
                           f". Total: {inv.total_amount} → {total} lei.", "payload": a}  # fmt: skip
    if name == "propose_sales_invoice":
        ctx.require(POSTING_ROLES)
        cp, body, net, vat = _sales_body(db, ctx, a)
        rows = "; ".join(f"{ln.description} {ln.amount} lei + TVA {ln.vat_rate.normalize():f}%" for ln in body.lines)
        return {"summary": f"Factură emisă (ciornă) către {cp.name} din {body.doc_date:%d.%m.%Y}: {rows}. "
                           f"Total {net + vat} lei (TVA {vat}).", "payload": a}  # fmt: skip
    if name == "propose_ui_change":
        vals = _ui_values(a)
        cur = _current_ui(db, ctx)
        if not vals:
            return {"summary": "Aspectul revine la cel implicit.", "payload": {"reset": True}}
        return {"summary": "Interfața: " + ", ".join(f"{k} {cur.get(k, 'implicit')} → {v}" for k, v in vals.items()), "payload": vals}
    if name == "propose_setting_change":
        key = a.get("setting")
        if key not in SETTINGS:
            raise ActionError(f"Setare necunoscută: {key!r}")
        label, lo, hi = SETTINGS[key]
        val = _dec(a.get("value"), label)
        if not lo <= val <= hi:
            raise ActionError(f"{label}: valoarea trebuie între {lo} și {hi}")
        from app.verifications.settings import load_config

        cur = getattr(load_config(db, ctx.organization_id), key)
        return {"summary": f"{label}: {cur} → {val}", "payload": {"setting": key, "value": str(val)}}
    if name == "propose_tax_rate":
        from app.taxes.news import clean_rates

        if not str(a.get("legal_basis") or "").strip():
            raise ActionError("Pentru o cotă nouă trebuie temeiul legal (actul normativ și articolul)")
        rates = clean_rates(db, [{k: a.get(k) for k in ("code", "applies_to", "value", "valid_from")}])
        if not rates:
            raise ActionError("Codul nu există în list_tax_rates, data e invalidă sau valoarea e aceeași cu cea în vigoare")
        r = rates[0]
        return {"summary": f"Cota {r['code']}{' (' + r['applies_to'] + ')' if r['applies_to'] else ''}: {r['current']} → {r['value']} "
                           f"de la {r['valid_from']} ({a['legal_basis']})", "payload": r | {"legal_basis": str(a["legal_basis"])[:400],
                           "source_url": a.get("source_url")}}  # fmt: skip
    if name == "propose_accept_legal_update":
        from app.taxes.models import LegalUpdate

        try:
            upd = db.get(LegalUpdate, uuid.UUID(str(a.get("update_id"))))
        except ValueError:
            upd = None
        if upd is None or upd.status != "new":
            raise ActionError("Noutatea nu există sau a fost deja tratată")
        rates = "; ".join(f"{p['code']} {p.get('current')} → {p['value']} de la {p['valid_from']}" for p in upd.proposed or []) or "fără cote de schimbat (doar informare)"
        return {"summary": f"Accept noutatea „{upd.title}”: {rates}", "payload": {"update_id": str(upd.id)}}
    raise ActionError(f"Acțiune necunoscută: {name}")


def apply(db: Session, ctx: OrgContext, name: str, payload: dict) -> dict:
    """Aplică propunerea confirmată de utilizator, cu drepturile lui. Întoarce ce s-a schimbat și ce trebuie reîncărcat."""
    if name == "propose_sales_invoice":
        from app.sales.router import create_invoice

        cp, body, net, vat = _sales_body(db, ctx, payload)
        try:
            out = create_invoice(body, ctx=ctx, db=db)
        except HTTPException as exc:
            raise ActionError(str(exc.detail)) from None
        return {"done": f"Factura emisă {out.series}{out.number} către {cp.name} a fost creată ca ciornă ({net + vat} lei). "
                        "Verificați-o și înregistrați-o din „Facturi emise”.", "reload": "document"}  # fmt: skip
    if name == "propose_invoice_change":
        from app.documents.invoices_router import update_invoice

        _, body, changes, _ = _new_invoice_body(db, ctx, payload)
        try:
            update_invoice(uuid.UUID(payload["document_id"]), body, ctx=ctx, db=db)
        except HTTPException as exc:
            raise ActionError(str(exc.detail)) from None
        return {"done": "Factura a fost modificată: " + "; ".join(changes), "reload": "document"}
    if name == "propose_ui_change":
        from app.service_admin.org_router import _set_pref

        value = {} if payload.get("reset") else _current_ui(db, ctx) | _ui_values(payload)
        _set_pref(db, ctx, ctx.user.id, "general", "ui", value)
        db.commit()
        return {"done": "Aspectul interfeței a fost schimbat.", "reload": "ui", "ui": value}
    if name == "propose_setting_change":
        ctx.require(ADMIN_ROLES)
        from app.stocks.models import VerificationSettings

        row = db.scalar(select(VerificationSettings).where(VerificationSettings.organization_id == ctx.organization_id))
        if row is None:
            row = VerificationSettings(organization_id=ctx.organization_id)
            db.add(row)
        key = payload["setting"]
        val = Decimal(payload["value"])
        setattr(row, key, int(val) if key.endswith("_days") else val)
        from app.audit.service import write_audit

        write_audit(db, action="assistant_setting", entity="verification_settings", entity_id=ctx.organization_id,
                    organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={key: str(val)})  # fmt: skip
        db.commit()
        return {"done": f"{SETTINGS[key][0]} = {val}."}
    if name == "propose_tax_rate":
        ctx.require(ADMIN_ROLES)
        from app.taxes.models import LegalUpdate
        from app.taxes.news import _fingerprint, accept

        title = f"Cotă introdusă din asistent: {payload['code']} = {payload['value']} de la {payload['valid_from']}"
        upd = LegalUpdate(fingerprint=_fingerprint(title, str(uuid.uuid4())), title=title, summary=payload["legal_basis"], category="altele",
                          effective_from=date.fromisoformat(payload["valid_from"]), source_url=payload.get("source_url"),
                          source_title=payload["legal_basis"][:200], proposed=[{k: payload[k] for k in ("code", "applies_to", "value", "valid_from")}],
                          found_by=ctx.user.id)  # fmt: skip
        db.add(upd)
        db.flush()
        applied = accept(db, upd, ctx.user.id)
        db.commit()
        return {"done": f"Cota a fost introdusă ({len(applied)})."}
    if name == "propose_accept_legal_update":
        ctx.require(ADMIN_ROLES)
        from app.taxes.models import LegalUpdate
        from app.taxes.news import accept

        upd = db.get(LegalUpdate, uuid.UUID(payload["update_id"]))
        if upd is None or upd.status != "new":
            raise ActionError("Noutatea a fost deja tratată")
        applied = accept(db, upd, ctx.user.id)
        db.commit()
        return {"done": f"Noutatea a fost acceptată; cote schimbate: {len(applied)}.", "reload": "news"}
    raise ActionError(f"Acțiune necunoscută: {name}")
