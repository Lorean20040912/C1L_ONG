"""Chatul asistentului AI: conversații personale, răspunsuri din datele organizației.

Asistentul are exact drepturile utilizatorului (același `OrgContext`), citește prin instrumentele din `tools.py` și
PROPUNE modificări (`actions.py`): factură, setări, cote fiscale, aspectul interfeței. Propunerea se aplică doar la
clicul utilizatorului pe „Aplică” (ToR F8.3: nimic nu se scrie fără confirmare).
"""

import json
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.assistant.actions import ACTION_TOOLS, ActionError, apply, propose
from app.assistant.llm import GeminiClient, LLMClient, LLMError, LLMNotConfigured, get_llm_client
from app.assistant.models import AiConversation, AiMessage
from app.assistant.tools import TOOLS, run_tool
from app.audit.service import write_audit
from app.auth.deps import OrgContext, get_org_context
from app.core.db import get_db

router = APIRouter(prefix="/organizations/{organization_id}/assistant", tags=["asistent AI"])

MAX_STEPS = 8
HISTORY = 20

SYSTEM_PROMPT = (
    "Ești asistentul contabil al aplicației ContaHub (Republica Moldova: ONG, SRL, ÎI, GȚ). Răspunde în română, scurt "
    "și concret. Cifrele și documentele le iei DOAR din instrumente; dacă datele lipsesc, spune asta, nu inventa.\n"
    "Ce poți face:\n"
    "1) Citești datele: conturi, balanța, documente, facturi cu rânduri, cote fiscale, setări.\n"
    "2) Propui modificări cu instrumentele propose_*: factura neînregistrată (număr, dată, rânduri, felul rândului — "
    "mijloc fix / OMVSD / materiale / mărfuri / servicii), setări de calcul (pragul mijloacelor fixe), cote fiscale "
    "(formulele salariilor, TVA), aspectul interfeței (culori, mărimea literelor, densitate, locul butoanelor, tema). "
    "Propunerea apare cu butonul „Aplică”: spune utilizatorului s-o verifice și s-o aplice; NU spune că ai schimbat "
    "ceva înainte de clic. Dacă propose_* întoarce o eroare, explică motivul și ce trebuie făcut.\n"
    "3) Cauți pe internet noutăți fiscale (search_fiscal_news) — ele apar în „Noutăți fiscale” pe pagina inițială, unde "
    "contabilul le citește și le acceptă; poți propune acceptarea cu propose_accept_legal_update.\n"
    "Reguli: mijloc fix = durată > 1 an și valoare unitară mai mare decât pragul din setări (fiscal 12 000 lei, Codul fiscal "
    "art. 26¹); sub prag — OMVSD (213); consumabilele — materiale (211); revânzarea — mărfuri (217). Pentru a găsi o "
    "factură folosește find_documents, apoi get_invoice. Poți propune o factură emisă nouă (propose_sales_invoice), ca ciornă. "
    "La o întrebare despre o cotă, apelează o singură dată list_tax_rates (valorile în vigoare). Valoarea și temeiul le "
    "iei doar din rezultat; nu inventa alineate sau litere. Dacă rezultatul nu spune căror bunuri li se aplică cota, spune "
    "cota probabilă și că încadrarea bunului se verifică în art. 96 din Codul fiscal. search_fiscal_news doar când "
    "utilizatorul cere noutăți. "
    "Nu poți închide perioade, înregistra documente sau schimba drepturi. Nu arăta utilizatorului codurile interne "
    "(VAT_REDUCED, nume de instrumente, id-uri): spune numele obișnuit al cotei sau al documentului, cu valoarea luată din instrumente."
)


class ConversationIn(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    context: dict | None = None


class ConversationOut(BaseModel):
    id: uuid.UUID
    title: str | None
    context: dict | None
    created_at: datetime | None


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    context: dict | None = None  # ecranul / documentul deschis acum


class MessageOut(BaseModel):
    id: int
    role: str
    content: str | None
    tool_calls: list | None
    created_at: datetime | None


def llm_client() -> LLMClient:
    """Dependența clientului LLM (în teste se suprascrie cu un client fals)."""
    try:
        return get_llm_client()
    except LLMNotConfigured:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Asistentul AI nu este configurat: administratorul trebuie să seteze GEMINI_API_KEY (sau ANTHROPIC_API_KEY) în .env și să repornească aplicația.",
        ) from None


def _conversation(db: Session, ctx: OrgContext, conversation_id: uuid.UUID) -> AiConversation:
    conv = db.scalar(
        select(AiConversation).where(
            AiConversation.id == conversation_id,
            AiConversation.organization_id == ctx.organization_id,
            AiConversation.user_id == ctx.user.id,
        )
    )
    if conv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversația nu a fost găsită")
    return conv


@router.post("/conversations", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
def create_conversation(
    body: ConversationIn, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> AiConversation:
    conv = AiConversation(organization_id=ctx.organization_id, user_id=ctx.user.id, title=body.title, context=body.context)
    db.add(conv)
    db.flush()
    write_audit(db, action="create", entity="ai_conversation", entity_id=conv.id,
                organization_id=ctx.organization_id, user_id=ctx.user.id)
    db.commit()
    return conv


@router.get("/conversations", response_model=list[ConversationOut])
def list_conversations(ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)) -> list[AiConversation]:
    return list(
        db.scalars(
            select(AiConversation)
            .where(AiConversation.organization_id == ctx.organization_id, AiConversation.user_id == ctx.user.id)
            .order_by(AiConversation.created_at.desc())
            .limit(50)
        )
    )


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
def list_messages(
    conversation_id: uuid.UUID, ctx: OrgContext = Depends(get_org_context), db: Session = Depends(get_db)
) -> list[AiMessage]:
    conv = _conversation(db, ctx, conversation_id)
    return list(db.scalars(select(AiMessage).where(AiMessage.conversation_id == conv.id).order_by(AiMessage.id)))


@router.post("/conversations/{conversation_id}/messages", response_model=MessageOut)
def send_message(
    conversation_id: uuid.UUID,
    body: MessageIn,
    ctx: OrgContext = Depends(get_org_context),
    db: Session = Depends(get_db),
    llm: LLMClient = Depends(llm_client),
) -> AiMessage:
    conv = _conversation(db, ctx, conversation_id)
    return _answer(db, ctx, conv, body, llm)


def _answer(db: Session, ctx: OrgContext, conv: AiConversation, body: MessageIn, llm: LLMClient) -> AiMessage:
    history = list(
        db.scalars(
            select(AiMessage)
            .where(AiMessage.conversation_id == conv.id, AiMessage.role.in_(("user", "assistant")))
            .order_by(AiMessage.id.desc())
            .limit(HISTORY)
        )
    )[::-1]
    messages: list[dict] = [{"role": m.role, "content": m.content or ""} for m in history]
    messages.append({"role": "user", "content": body.content})
    if body.context:
        conv.context = body.context
    system = SYSTEM_PROMPT
    if conv.context:
        system += f"\nContext: utilizatorul are deschis {json.dumps(conv.context, ensure_ascii=False)[:500]}. Rolul lui: {ctx.role.value}."

    db.add(AiMessage(conversation_id=conv.id, role="user", content=body.content))
    if conv.title is None:
        conv.title = body.content[:60]
    used: list[dict] = []
    text = ""
    try:
        for _ in range(MAX_STEPS):
            reply = llm.complete(system, messages, TOOLS + ACTION_TOOLS)
            if not reply.tool_calls:
                text = reply.text
                break
            blocks: list[dict] = ([{"type": "text", "text": reply.text}] if reply.text else []) + [
                {"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} | ({"signature": c.signature} if c.signature else {})
                for c in reply.tool_calls
            ]  # fmt: skip
            results = []
            for call in reply.tool_calls:
                if call.name.startswith("propose_"):
                    try:
                        p = propose(db, ctx, call.name, dict(call.input or {}))
                        action = {"id": len([u for u in used if "action" in u]) + 1, "summary": p["summary"], "payload": p["payload"],
                                  "status": "pending"}  # fmt: skip
                        used.append({"name": call.name, "input": call.input, "action": action})
                        output = {"ok": True, "propunere": p["summary"], "nota": "Utilizatorul trebuie să apese „Aplică” sub mesaj."}
                    except (ActionError, HTTPException) as exc:
                        output = {"error": str(getattr(exc, "detail", exc))}
                        used.append({"name": call.name, "input": call.input})
                    results.append({"type": "tool_result", "tool_use_id": call.id, "content": json.dumps(output, ensure_ascii=False)})
                    continue
                output = run_tool(db, ctx, call.name, call.input)
                used.append({"name": call.name, "input": call.input})
                results.append({"type": "tool_result", "tool_use_id": call.id, "content": json.dumps(output, ensure_ascii=False)})
            messages += [{"role": "assistant", "content": blocks}, {"role": "user", "content": results}]
        else:
            text = "Nu am putut încheia analiza în numărul permis de pași. Reformulați întrebarea mai precis."
    except LLMError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None

    answer = AiMessage(conversation_id=conv.id, role="assistant", content=text or "(fără răspuns)", tool_calls=used or None)
    db.add(answer)
    write_audit(db, action="message", entity="ai_conversation", entity_id=conv.id, organization_id=ctx.organization_id,
                user_id=ctx.user.id, new_values={"tools": [u["name"] for u in used]})
    db.commit()
    return answer


class ActionResult(BaseModel):
    message: MessageOut
    done: str | None = None
    reload: str | None = None
    ui: dict | None = None


@router.post("/messages/{message_id}/actions/{action_id}/{decision}", response_model=ActionResult)
def decide_action(message_id: int, action_id: int, decision: str, ctx: OrgContext = Depends(get_org_context),
                  db: Session = Depends(get_db)) -> ActionResult:  # fmt: skip
    """Utilizatorul aplică (`apply`) sau refuză (`reject`) propunerea asistentului din mesaj."""
    if decision not in ("apply", "reject"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Decizie necunoscută")
    msg = db.scalar(
        select(AiMessage).join(AiConversation, AiConversation.id == AiMessage.conversation_id)
        .where(AiMessage.id == message_id, AiConversation.organization_id == ctx.organization_id, AiConversation.user_id == ctx.user.id)
        .with_for_update(of=AiMessage)
    )  # fmt: skip
    calls = list(msg.tool_calls or []) if msg else []
    idx = next((i for i, c in enumerate(calls) if (c.get("action") or {}).get("id") == action_id), None)
    if msg is None or idx is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Propunerea nu a fost găsită")
    call = dict(calls[idx])
    action = dict(call["action"])
    if action["status"] != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "Propunerea a fost deja tratată")
    result: dict = {}
    if decision == "apply":
        try:
            result = apply(db, ctx, call["name"], action["payload"])
        except ActionError as exc:
            db.rollback()
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
        msg = db.get(AiMessage, message_id)
        calls = list(msg.tool_calls or [])
    action["status"] = "applied" if decision == "apply" else "rejected"
    call["action"] = action
    calls[idx] = call
    msg.tool_calls = calls
    write_audit(db, action=f"assistant_{decision}", entity="ai_conversation", entity_id=msg.conversation_id,
                organization_id=ctx.organization_id, user_id=ctx.user.id, new_values={"action": call["name"], "summary": action["summary"]})  # fmt: skip
    db.commit()
    return ActionResult(message=MessageOut.model_validate(msg, from_attributes=True), done=result.get("done"), reload=result.get("reload"),
                        ui=result.get("ui"))  # fmt: skip


@router.get("/status")
def assistant_status(ctx: OrgContext = Depends(get_org_context)) -> dict:
    """Ce motor folosește asistentul și cine citește documentele scanate (fără a arăta cheile)."""
    from app.core.config import get_settings

    s = get_settings()
    try:
        c = get_llm_client()
        engine = f"Gemini ({c.model})" if isinstance(c, GeminiClient) else f"Claude ({s.ai_model})"
        ready = True
    except LLMNotConfigured:
        engine, ready = None, False
    reader = (getattr(s, "ai_provider", None) or "anthropic").strip().lower()
    return {"ready": ready, "engine": engine, "document_reader": {
        "azure_docint": "Azure Document Intelligence", "azure_openai": "Azure OpenAI"}.get(reader, "Claude")}  # fmt: skip
