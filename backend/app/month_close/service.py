"""Asistentul „Închiderea lunii”: pași cu previzualizare → executare → anulare (docs/02 §4).

Fiecare lună are un rând `month_close_runs` și un document-registrator; pasul
executat înregistrează pe acest document, deci Dt/Kt arată exact ce a făcut
închiderea. Implementate: amortizarea, calculul salariului (app/payroll/calc.py,
cu rezultatele înghețate în payroll_entries), veniturile, verificările; ceilalți
pași din ToR (repartizare pe granturi, diferențe de curs...) apar ca „în lucru”.
"""

import uuid
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.bank.fx import fx_plan
from app.core.enums import DocumentType
from app.documents.models import Document
from app.grants import allocation as grant_allocation
from app.month_close.depreciation import DepreciationPlan, month_bounds, plan
from app.month_close.models import MonthCloseRun
from app.month_close import nko_steps
from app.month_close.steps import StepResult, StepRow, checks, closing_plan, income_plan, long_term_current_plan
from app.payroll import calc as payroll_calc
from app.payroll.service import clear_entries, store_entries
from app.posting.engine import PostingError, _ensure_periods_open, post_document, unpost_document

# pașii din ToR F2b.4, în ordine; `implemented` = are deja calcul
STEPS = [
    ("depreciation", "Calculul amortizării", True),
    ("payroll", "Calculul salariului", True),
    ("grant_allocation", "Repartizarea cheltuielilor pe granturi", True),
    ("nko_distribution", "ONG: distribuirea costurilor din 824.2 pe proiecte", True),
    ("nko_reval", "ONG: reevaluarea soldurilor valutare 243 și 425.x pe finanțator", True),
    ("fx_difference", "Diferențe de curs valutar", True),
    ("special_purpose_income", "Recunoașterea veniturilor din mijloace cu destinație specială", True),
    ("omvsd_writeoff", "Casarea costului OMVSD (metoda liniară)", True),
    ("tire_depreciation", "Amortizarea anvelopelor și bateriilor", True),
    ("anm_depreciation", "Amortizarea activelor nemateriale", True),
    ("deferred_expenses", "Casarea cheltuielilor anticipate", True),
    ("trade_markup", "Adaos comercial pentru mărfurile vândute", True),
    ("nko_closing_537", "ONG: închiderea contului 537 pe contul proiectului", True),
    ("long_term_current", "ONG, decembrie: partea curentă a finanțărilor pe termen lung (425 → 537)", True),
    ("account_closing", "Închiderea conturilor 6/7 în rezultat (821–824 → 811 → 711)", True),
    ("nko_checks", "ONG: cifre de control 616 = 716 și 123 − 124 = 341", True),
    ("checks", "Verificări (Dt = Kt, solduri negative, documente neînregistrate)", True),
]


L6_STEPS = ("omvsd_writeoff", "tire_depreciation", "anm_depreciation", "deferred_expenses", "trade_markup")
OPTIONAL_STEPS = {"grant_allocation", "long_term_current", *L6_STEPS, *nko_steps.NKO_STEPS}
NGO_ONLY_STEPS = {"grant_allocation", "special_purpose_income", "long_term_current", *nko_steps.NKO_STEPS}


def get_run(db: Session, organization_id: uuid.UUID, year: int, month: int, lock: bool = False) -> MonthCloseRun | None:
    query = select(MonthCloseRun).where(
        MonthCloseRun.organization_id == organization_id, MonthCloseRun.year == year, MonthCloseRun.month == month
    )
    return db.scalar(query.with_for_update() if lock else query)


def steps_view(run: MonthCloseRun | None, commercial: bool = False) -> list[dict]:
    """Pașii lunii; la SRL / ÎI / GȚ pașii ONG (proiecte, fonduri, 537) sunt marcați „nu se aplică”."""
    saved = {s["step"]: s for s in (run.steps or [])} if run else {}
    out = []
    for code, title, implemented in STEPS:
        step = {"step": code, "title": title, "implemented": implemented, "status": "pending", **saved.get(code, {})}
        if commercial and code in NGO_ONLY_STEPS:
            step["not_applicable"] = True
        out.append(step)
    return out


def _ensure_month_open(db: Session, organization_id: uuid.UUID, year: int, month: int) -> None:
    """Pașii nu se execută și nu se anulează într-o lună închisă (și când nu au înregistrări de scris)."""
    _ensure_periods_open(db, organization_id, {date(year, month, 1)})


def _ensure_run(
    db: Session, organization_id: uuid.UUID, year: int, month: int, user_id: uuid.UUID | None
) -> MonthCloseRun:
    _ensure_month_open(db, organization_id, year, month)
    run = get_run(db, organization_id, year, month, lock=True)
    if run is None:
        run = MonthCloseRun(organization_id=organization_id, year=year, month=month, steps=[], status="draft")
        db.add(run)
        db.flush()
    if run.document_id is None:
        _, end = month_bounds(year, month)
        doc = Document(
            organization_id=organization_id,
            type=DocumentType.other,
            doc_number=f"ÎL-{year}-{month:02d}",
            doc_date=end,
            uploaded_by=user_id,
        )
        db.add(doc)
        db.flush()
        run.document_id = doc.id
    from app.features.service import is_commercial

    done = {s["step"] for s in (run.steps or [])}
    if is_commercial(db, organization_id) and not NGO_ONLY_STEPS <= done:
        # SRL / ÎI / GȚ: pașii ONG nu se aplică — nu blochează închiderea conturilor și starea lunii
        for step in sorted(NGO_ONLY_STEPS - done):
            _set_step(run, step, status="done", entries=0, total="0", not_applicable=True)
    return run


def _set_step(run: MonthCloseRun, step: str, **values) -> None:
    steps = [s for s in (run.steps or []) if s["step"] != step]
    steps.append({"step": step, **values})
    order = [code for code, _, _ in STEPS]
    run.steps = sorted(steps, key=lambda s: order.index(s["step"]))  # listă nouă → SQLAlchemy vede schimbarea
    # repartizarea pe granturi e opțională: nu toate organizațiile au cheltuieli comune
    implemented = [code for code, _, ok in STEPS if ok and code not in OPTIONAL_STEPS]
    statuses = {s["step"]: s.get("status") for s in run.steps}
    run.status = "done" if all(statuses.get(code) == "done" for code in implemented) else "draft"


def preview_depreciation(db: Session, organization_id: uuid.UUID, year: int, month: int) -> DepreciationPlan:
    run = get_run(db, organization_id, year, month)
    return plan(db, organization_id, year, month, exclude_document=run.document_id if run else None)


def run_depreciation(
    db: Session, organization_id: uuid.UUID, year: int, month: int, user_id: uuid.UUID | None
) -> DepreciationPlan:
    """Execută pasul: înregistrează amortizarea pe documentul închiderii (repetarea înlocuiește calculul)."""
    run = _ensure_run(db, organization_id, year, month, user_id)
    result = plan(db, organization_id, year, month, exclude_document=run.document_id)
    if result.errors:
        raise PostingError("Amortizarea nu se poate calcula: " + "; ".join(result.errors))
    doc = db.get(Document, run.document_id)
    if result.lines:
        post_document(
            db,
            organization_id=organization_id,
            document_id=doc.id,
            lines=[g.line for g in result.lines],
            user_id=user_id,
            rule_refs=sorted({f"{g.rule.id} ({g.rule.source_ref})" for g in result.lines}),
        )
    elif doc.is_posted:
        unpost_document(db, organization_id=organization_id, document_id=doc.id, user_id=user_id)
    from app.mf.service import run_fund_amortization  # mijloacele cu fond: document lunar ffx (lotul l4)

    fund_total = run_fund_amortization(db, organization_id, user_id, year, month)
    run.run_by = user_id
    run.run_at = datetime.now()
    _set_step(run, "depreciation", status="done", entries=len(result.lines), total=str(result.total + fund_total))
    db.flush()
    return result


def revert_depreciation(
    db: Session, organization_id: uuid.UUID, year: int, month: int, user_id: uuid.UUID | None
) -> None:
    _ensure_month_open(db, organization_id, year, month)
    run = get_run(db, organization_id, year, month, lock=True)
    if run is None or not any(s["step"] == "depreciation" and s.get("status") == "done" for s in run.steps or []):
        raise PostingError("Amortizarea lunii nu a fost executată")
    doc = db.get(Document, run.document_id) if run.document_id else None
    if doc is not None and doc.is_posted:
        unpost_document(db, organization_id=organization_id, document_id=doc.id, user_id=user_id)
    from app.mf.service import revert_fund_amortization

    revert_fund_amortization(db, organization_id, user_id, year, month)
    _set_step(run, "depreciation", status="reverted", entries=0, total="0")
    db.flush()


# ───────────── ceilalți pași: fiecare pas care înregistrează are documentul lui ─────────────

STEP_DOCUMENT_SUFFIX = {
    "special_purpose_income": "VEN",
    "payroll": "SAL",
    "grant_allocation": "REP",
    "fx_difference": "CV",
    "account_closing": "INC",
    "omvsd_writeoff": "OMV",
    "tire_depreciation": "ANV",
    "anm_depreciation": "ANM",
    "deferred_expenses": "CHA",
    "trade_markup": "ADC",
    "long_term_current": "TL",
}


def _step(run: MonthCloseRun | None, step: str) -> dict:
    return next((s for s in (run.steps or []) if s["step"] == step), {}) if run else {}


def _step_document(db: Session, run: MonthCloseRun, step: str, user_id: uuid.UUID | None) -> Document:
    saved = _step(run, step).get("document_id")
    if saved:
        return db.get(Document, uuid.UUID(saved))
    _, end = month_bounds(run.year, run.month)
    doc = Document(
        organization_id=run.organization_id,
        type=DocumentType.other,
        doc_number=f"ÎL-{run.year}-{run.month:02d}-{STEP_DOCUMENT_SUFFIX[step]}",
        doc_date=end,
        uploaded_by=user_id,
    )
    db.add(doc)
    db.flush()
    return doc


def _payroll(db: Session, organization_id: uuid.UUID, year: int, month: int) -> tuple[StepResult, object]:
    """Calculul salariului ca rezultat de pas: un rând pe contract, cu brutul și reținerile."""
    plan = payroll_calc.plan(db, organization_id, year, month)
    result = StepResult(errors=list(plan.errors), lines=list(plan.lines))
    for c in plan.calcs:
        grants = ", ".join(f"{p.grant.code} {p.share}%" if p.grant else "activitatea proprie" for p in c.parts) or "fără finanțare"
        result.rows.append(
            StepRow(
                label=f"{c.person.full_name} — {c.income_code} ({c.contract.number or c.contract.type.value})",
                amount=c.gross,
                debit_account=None,
                credit_account="531",
                note=f"CNAS {c.cnas}, CNAM {c.cnam}, impozit {c.income_tax}, net {c.net}; {grants}",
            )
        )
        if (c.details or {}).get("timesheet_warning"):
            result.warnings.append(f"{c.person.full_name}: {c.details['timesheet_warning']}")
    return result, plan


def preview_step(
    db: Session, organization_id: uuid.UUID, year: int, month: int, step: str, params: dict | None = None
) -> StepResult:
    if step == "grant_allocation":
        run = get_run(db, organization_id, year, month)
        saved = _step(run, step)
        doc_id = uuid.UUID(saved["document_id"]) if saved.get("document_id") else None
        return grant_allocation.plan(db, organization_id, year, month, params or saved.get("params"), doc_id)[0]
    if step == "payroll":
        return _payroll(db, organization_id, year, month)[0]
    if step == "nko_distribution":
        saved = _step(get_run(db, organization_id, year, month), step)
        method = (params or saved.get("params") or {}).get("method")
        return nko_steps.distribution_step(db, organization_id, year, month, method)[0]
    if step == "nko_reval":
        return nko_steps.reval_step(db, organization_id, year, month)
    if step == "nko_closing_537":
        return nko_steps.closing_step(db, organization_id, year, month)
    if step == "nko_checks":
        return nko_steps.checks_step(db, organization_id, year, month)
    if step == "checks":
        run = get_run(db, organization_id, year, month)
        own = {run.document_id} if run and run.document_id else set()
        own |= {uuid.UUID(s["document_id"]) for s in (run.steps or []) if s.get("document_id")} if run else set()
        return checks(db, organization_id, year, month, own)
    if step == "special_purpose_income":
        saved = _step(get_run(db, organization_id, year, month), step).get("document_id")
        return income_plan(db, organization_id, year, month, uuid.UUID(saved) if saved else None)
    if step == "fx_difference":
        saved = _step(get_run(db, organization_id, year, month), step).get("document_id")
        return fx_plan(db, organization_id, year, month, uuid.UUID(saved) if saved else None)
    if step in L6_STEPS:
        from app.l6 import closing as l6

        if step == "trade_markup":
            saved = _step(get_run(db, organization_id, year, month), step).get("document_id")
            return l6.markup_plan(db, organization_id, year, month, uuid.UUID(saved) if saved else None)
        return l6.writeoff_plan(db, organization_id, year, month, step)
    if step == "long_term_current":
        saved = _step(get_run(db, organization_id, year, month), step).get("document_id")
        return long_term_current_plan(db, organization_id, year, month, uuid.UUID(saved) if saved else None)
    if step == "account_closing":
        saved = _step(get_run(db, organization_id, year, month), step).get("document_id")
        return closing_plan(db, organization_id, year, month, uuid.UUID(saved) if saved else None)
    raise PostingError("Pasul nu este încă implementat")


def run_step(
    db: Session,
    organization_id: uuid.UUID,
    year: int,
    month: int,
    step: str,
    user_id: uuid.UUID | None,
    params: dict | None = None,
    cascade: bool = True,
) -> StepResult:
    run = _ensure_run(db, organization_id, year, month, user_id)
    from app.features.service import is_commercial

    if step in NGO_ONLY_STEPS and is_commercial(db, organization_id):
        return StepResult()  # SRL / ÎI / GȚ: pasul nu se aplică (marcat în _ensure_run)
    if step in nko_steps.NKO_STEPS:
        return _run_nko_step(db, run, organization_id, year, month, step, user_id, params)
    payroll_plan = allocations = None
    if step == "grant_allocation":
        saved = _step(run, step)
        params = params or saved.get("params")
        doc_id = uuid.UUID(saved["document_id"]) if saved.get("document_id") else None
        result, allocations = grant_allocation.plan(db, organization_id, year, month, params, doc_id)
    elif step == "payroll":
        result, payroll_plan = _payroll(db, organization_id, year, month)
    else:
        result = preview_step(db, organization_id, year, month, step)
    if step == "account_closing":
        # conturile 6/7 se închid ultimele: pașii care înregistrează în ele trebuie să fie executați
        pending = [
            title
            for code, title, ok in STEPS
            if ok and code not in OPTIONAL_STEPS and code not in ("account_closing", "checks")
            and _step(run, code).get("status") != "done"
        ]
        for code in L6_STEPS:
            if _step(run, code).get("status") != "done" and preview_step(db, organization_id, year, month, code).lines:
                pending.append(dict((c, t) for c, t, _ in STEPS)[code])
        if pending:
            raise PostingError("Închideți conturile după ceilalți pași; neexecutați: " + ", ".join(pending))
    values: dict = {"status": "done", "entries": len(result.lines), "total": str(result.total)}
    if step == "grant_allocation":
        values["params"] = params
    if step == "checks":
        # verificările nu înregistrează; cu probleme pasul rămâne „de corectat”
        values = {"status": "error" if result.errors else "done", "entries": 0, "total": "0", "issues": result.errors}
    else:
        if result.errors:
            raise PostingError("Pasul nu se poate executa: " + "; ".join(result.errors))
        doc = _step_document(db, run, step, user_id)
        values["document_id"] = str(doc.id)
        if result.lines:
            post_document(
                db, organization_id=organization_id, document_id=doc.id, lines=[g.line for g in result.lines], user_id=user_id,
                rule_refs=sorted({f"{g.rule.id} ({g.rule.source_ref})" for g in result.lines}),
            )  # fmt: skip
        elif doc.is_posted:
            unpost_document(db, organization_id=organization_id, document_id=doc.id, user_id=user_id)
        if payroll_plan is not None:
            store_entries(db, organization_id, payroll_plan, user_id)
        if allocations is not None:
            grant_allocation.store(db, doc.id, allocations)
    run.run_by = user_id
    run.run_at = datetime.now()
    _set_step(run, step, **values)
    db.flush()
    if step == "payroll" and cascade:
        result.warnings += _recalculate_following_payroll(db, organization_id, year, month, user_id)
        if result.warnings:
            saved = {k: v for k, v in _step(run, step).items() if k != "step"}
            _set_step(run, step, **saved, warnings=result.warnings)
    return result


def _run_nko_step(db, run, organization_id, year, month, step, user_id, params) -> StepResult:
    """Pașii ONG își țin documentele proprii (distribuire, reevaluare, închidere 537); aici se păstrează doar urma lor."""
    saved = _step(run, step)
    if step == "nko_checks":
        result = nko_steps.checks_step(db, organization_id, year, month)
        values = {"status": "error" if result.errors else "done", "entries": 0, "total": "0", "issues": result.errors}
    else:
        if step == "nko_distribution":
            method = (params or saved.get("params") or {}).get("method")
            result, extra = nko_steps.run_distribution(db, organization_id, year, month, user_id, method)
            # distribuirea rescrie documentele existente: se păstrează id-urile curente
            extra["distribution_ids"] = [
                str(h.id) for h in nko_steps._existing_distributions(db, organization_id, year, month).values()
            ]
        elif step == "nko_reval":
            result, extra = nko_steps.run_reval(db, organization_id, year, month, user_id)
        else:
            result, extra = nko_steps.run_closing(db, organization_id, year, month, user_id)
        values = {"status": "done", "entries": len(result.rows) if extra else 0, "total": str(result.total if extra else 0), **extra}
    run.run_by = user_id
    run.run_at = datetime.now()
    _set_step(run, step, **values)
    db.flush()
    return result


def _recalculate_following_payroll(
    db: Session, organization_id: uuid.UUID, year: int, month: int, user_id: uuid.UUID | None
) -> list[str]:
    """Impozitul pe salarii e cumulativ: recalcularea unei luni schimbă reținerile lunilor următoare,
    deci cele deja calculate se refac în ordine; ce nu se poate reface (lună închisă, plăți cumulate)
    rămâne ca avertisment."""
    warnings: list[str] = []
    for m in range(month + 1, 13):
        if _step(get_run(db, organization_id, year, m), "payroll").get("status") != "done":
            continue
        try:
            with db.begin_nested():
                run_step(db, organization_id, year, m, "payroll", user_id, cascade=False)
        except PostingError as exc:
            warnings.append(f"Luna {m:02d}.{year} nu a putut fi recalculată (impozitul cumulat s-a schimbat): {exc}")
    return warnings


def revert_step(
    db: Session, organization_id: uuid.UUID, year: int, month: int, step: str, user_id: uuid.UUID | None
) -> None:
    _ensure_month_open(db, organization_id, year, month)
    run = get_run(db, organization_id, year, month, lock=True)
    saved = _step(run, step)
    if saved.get("status") not in ("done", "error"):
        raise PostingError("Pasul nu a fost executat")
    if step == "payroll":
        clear_entries(db, organization_id, year, month)
    if step == "nko_distribution":
        nko_steps.revert_distribution(db, organization_id, saved, user_id)
    if step == "nko_reval":
        nko_steps.revert_reval(db, organization_id, saved, user_id)
    if step == "nko_closing_537":
        nko_steps.revert_closing(db, organization_id, saved, user_id)
    if step == "grant_allocation" and saved.get("document_id"):
        grant_allocation.clear(db, uuid.UUID(saved["document_id"]))
    if saved.get("document_id"):
        doc = db.get(Document, uuid.UUID(saved["document_id"]))
        if doc.is_posted:
            unpost_document(db, organization_id=organization_id, document_id=doc.id, user_id=user_id)
    _set_step(
        run,
        step,
        **{
            **{k: v for k, v in saved.items() if k != "step"},
            "status": "reverted",
            "entries": 0,
            "total": "0",
            "issues": [],
        },
    )
    db.flush()
