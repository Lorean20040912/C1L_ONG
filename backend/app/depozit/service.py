"""Actele de depozit și producție: transformarea rândurilor în operațiuni, înregistrare, efecte asupra obiectelor în exploatare."""

import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.catalogs.models import Account
from app.core.enums import SubcontoType
from app.depozit.models import DepAsset, DepDoc, DepLine, ItemGroup
from app.depozit.rules_data import DEFAULT_ACCOUNTS
from app.documents.models import Document
from app.documents.posting import funding_of
from app.grants.models import Grant
from app.posting.engine import AnalyticsInput, PostingError
from app.posting.models import EntryLine, EntryLineAnalytics
from app.posting.rules import OperationInput, build_lines
from app.stocks.models import StockItem
from app.verifications.settings import Config, code_filter

CENT = Decimal("0.01")
DOC_TYPE = "dep_doc"
EXPENSE_KEY = {"special_purpose": "expense", "unrestricted": "unrestricted_expense", "economic": "economic_expense"}

# kind → (denumire, prefix număr)
KINDS = {
    "reprice": ("Reevaluarea mărfurilor în amănunt", "RV-"),
    "writeoff_req": ("Act de casare (factură-cerință)", "AC-"),
    "movement": ("Mișcarea mărfurilor", "MM-"),
    "kitting": ("Complinirea nomenclaturii", "CN-"),
    "pack_in": ("Intrarea ambalajelor de la furnizor", "AI-"),
    "pack_return_supplier": ("Returnarea ambalajelor către furnizor", "AF-"),
    "pack_to_buyer": ("Transmiterea ambalajelor către cumpărător", "AT-"),
    "pack_return_buyer": ("Returnarea ambalajelor de la cumpărător", "AR-"),
    "inventory": ("Inventarierea VMM", "IN-"),
    "omvsd_intake": ("Intrarea OMVSD / anvelope / baterii", "OI-"),
    "omvsd_commission": ("Introducerea în exploatare", "OE-"),
    "omvsd_return": ("Returnarea din exploatare", "OR-"),
    "omvsd_retire": ("Retragerea / demontarea din exploatare", "OT-"),
    "omvsd_amort": ("Uzura liniară lunară OMVSD", "OU-"),
    "waybill": ("Foaie de parcurs", "FP-"),
    "prod_report": ("Raport de producție pe tură", "RP-"),
    "service_act": ("Act de prestare a serviciilor de producție", "PS-"),
    "wip": ("Inventarierea producției nefinisate", "PN-"),
    "overhead": ("Repartizarea costurilor indirecte (821) pe comenzi", "RI-"),
    "client_intake": ("Intrarea materiei prime de la client", "CI-"),
    "client_transfer": ("Transmiterea materiei clientului în producție", "CT-"),
    "client_output": ("Emiterea produselor din materia clientului", "CO-"),
    "client_release": ("Predarea produselor către client", "CR-"),
    "client_service": ("Servicii de prelucrare a materiei clientului", "CS-"),
    "proc_send": ("Transmiterea materiilor prime la contractant", "PT-"),
    "proc_cost": ("Costurile prelucrării la contractant", "PC-"),
    "proc_return": ("Primirea produselor de la contractant", "PR-"),
}
PRODUCTION_KINDS = {"prod_report", "service_act", "wip", "overhead", "client_intake", "client_transfer", "client_output", "client_release", "client_service", "proc_send", "proc_cost", "proc_return"}  # fmt: skip


def q2(x: Decimal) -> Decimal:
    return Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)


def dep_accounts(db: Session, organization_id: uuid.UUID) -> dict[str, str]:
    from app.depozit.models import Settings

    row = db.scalar(select(Settings).where(Settings.organization_id == organization_id))
    return {**DEFAULT_ACCOUNTS, **{k: v for k, v in ((row.accounts if row else None) or {}).items() if k in DEFAULT_ACCOUNTS and v}}


def account_id(db: Session, organization_id: uuid.UUID, code: str) -> uuid.UUID:
    acc = db.scalar(select(Account.id).where(Account.organization_id == organization_id, Account.code == code))
    if acc is None:
        raise PostingError(f"Contul {code} lipsește din planul de conturi")
    return acc


def item_stock_account(db: Session, item: StockItem, default_code: str) -> uuid.UUID:
    """Contul bunului: al articolului, apoi al grupei (și al grupelor părinte), apoi cel implicit."""
    if item.account_id:
        return item.account_id
    gid, seen = item.group_id, set()
    while gid and gid not in seen:
        seen.add(gid)
        g = db.get(ItemGroup, gid)
        if g is None:
            break
        if g.stock_account_id:
            return g.stock_account_id
        gid = g.parent_id
    return account_id(db, item.organization_id, default_code)


def _item_stock(db: Session, oid, line: DepLine, accs: dict, default_key: str = "stock") -> tuple[StockItem | None, uuid.UUID]:
    item = db.get(StockItem, line.stock_item_id) if line.stock_item_id else None
    if item is not None and item.organization_id != oid:
        raise PostingError(f"Rândul {line.position + 1}: articolul nu aparține organizației")
    acc = line.account_id or (item_stock_account(db, item, accs[default_key]) if item else account_id(db, oid, accs[default_key]))
    return item, acc


def _an(item: StockItem | None, side: str) -> list[AnalyticsInput]:
    return [AnalyticsInput(side=side, subconto_type=SubcontoType.item, ref_id=item.id)] if item else []


def book_balance(
    db: Session, cfg: Config, oid: uuid.UUID, item_id: uuid.UUID, on_date: date | None = None, grant_id: uuid.UUID | None = None
) -> tuple[Decimal, Decimal]:
    """Cantitatea și valoarea de carte a articolului din rulajele conturilor de bunuri (analitica `item`)."""
    stock_ids = [a.id for a in db.scalars(select(Account).where(Account.organization_id == oid)) if any(a.code == c or a.code.startswith(c + ".") for c in cfg.codes("stock_accounts"))]  # fmt: skip
    qty = val = Decimal(0)
    for side, col, sign in (("D", EntryLine.debit_account_id, 1), ("K", EntryLine.credit_account_id, -1)):
        q = (
            select(func.coalesce(func.sum(EntryLine.quantity), 0), func.coalesce(func.sum(EntryLine.amount), 0))
            .join(EntryLineAnalytics, (EntryLineAnalytics.entry_line_id == EntryLine.id) & (EntryLineAnalytics.entry_date == EntryLine.entry_date))
            .where(EntryLine.organization_id == oid, EntryLineAnalytics.side == side, EntryLineAnalytics.subconto_type == SubcontoType.item,
                   EntryLineAnalytics.ref_id == item_id, col.in_(stock_ids))
        )  # fmt: skip
        if on_date:
            q = q.where(EntryLine.entry_date <= on_date)
        if grant_id:
            q = q.where(EntryLine.grant_id == grant_id)
        a, b = db.execute(q).one()
        qty += sign * a
        val += sign * b
    return qty, val


# ───────────────────────── operațiunile actului ─────────────────────────


class _Ctx:
    def __init__(self, db: Session, dd: DepDoc, doc: Document):
        self.db, self.dd, self.doc, self.oid = db, dd, doc, dd.organization_id
        self.accs = dep_accounts(db, self.oid)
        self.cfg = None
        self.grant = db.get(Grant, dd.grant_id) if dd.grant_id else None
        if self.grant is not None and self.grant.organization_id != self.oid:
            raise PostingError("Proiectul nu aparține organizației")
        self.funding = funding_of(self.grant) if self.grant else None
        self.ops: list[OperationInput] = []

    def op(self, name, amount, *, dt=None, kt=None, item=None, item_side=None, line=None, cp=True, grant=False, description=None, **kw):
        amount = q2(abs(amount))
        if amount <= 0:
            return
        analytics = _an(item, item_side) if item_side else []
        department = kw.pop("department_id", self.dd.department_id)
        if cp and self.doc.counterparty_id:
            analytics.append(AnalyticsInput(side="K" if name in ("pack_in", "omvsd_in", "proc_cost") else "D", subconto_type=SubcontoType.counterparty, ref_id=self.doc.counterparty_id))  # fmt: skip
        self.ops.append(OperationInput(
            operation=name, amount=amount, debit_account_id=dt, credit_account_id=kt, analytics=analytics,
            grant_id=self.grant.id if (grant and self.grant) else None, department_id=department,
            quantity=(abs(line.quantity) if line is not None and line.quantity else None), description=description or (item.name if item else None), **kw,
        ))  # fmt: skip

    def expense(self, name, amount, line, *, side="D", item=None, item_side=None, reverse=False, **kw):
        """Operațiune cu cheltuială: pe proiect → 716 / 717 / 718 (+ oglinda 537 / 616), altfel contul ales sau cel implicit."""
        override = None
        if self.grant is not None:
            override = account_id(self.db, self.oid, self.cfg_code(EXPENSE_KEY[self.funding]))
        elif line is not None and line.account2_id:
            override = line.account2_id
        elif self.dd.params.get("expense_account_id"):
            override = uuid.UUID(self.dd.params["expense_account_id"])
        pair = {"dt": override} if side == "D" else {"kt": override}
        self.op(name, amount, item=item, item_side=item_side, line=line, grant=self.grant is not None, **pair, **kw)
        if self.grant is not None and self.funding == "special_purpose":
            self.op("consume_mirror_rev" if reverse else "consume_mirror", amount, grant=True, cp=False)

    def cfg_code(self, key: str) -> str:
        from app.verifications.settings import load_config

        if self.cfg is None:
            self.cfg = load_config(self.db, self.oid)
        return self.cfg.code(key)


def _check_asset(db: Session, oid, line: DepLine) -> DepAsset:
    a = db.get(DepAsset, line.asset_id) if line.asset_id else None
    if a is None or a.organization_id != oid:
        raise PostingError(f"Rândul {line.position + 1}: obiectul în exploatare lipsește sau nu aparține organizației")
    return a


def build_operations(db: Session, dd: DepDoc, doc: Document) -> list[OperationInput]:
    if doc.doc_date is None:
        raise PostingError("Actul nu are dată")
    if not dd.lines:
        raise PostingError("Actul nu are rânduri")
    c, k, oid, accs = _Ctx(db, dd, doc), dd.kind, dd.organization_id, None
    accs = c.accs
    if k == "prod_report":
        auto_production_cost(db, dd, doc, accs)
    if k == "overhead":
        allocate_overhead(db, dd, doc, accs)
    acc = lambda key: account_id(db, oid, accs[key])  # noqa: E731
    for ln in dd.lines:
        amount = ln.amount
        role = (ln.extra or {}).get("role")
        if k == "reprice":
            item, goods = _item_stock(db, oid, ln, accs, "goods")
            markup = ln.account2_id or acc("markup")
            if amount >= 0:
                c.op("markup_up", amount, dt=goods, kt=markup, item=item, item_side="D", line=ln)
            else:
                c.op("markup_down", amount, dt=markup, kt=goods, item=item, item_side="K", line=ln)
        elif k == "writeoff_req":
            item, src = _item_stock(db, oid, ln, accs)
            c.expense("consume", amount, ln, side="D", item=item, item_side="K", kt=src)
        elif k == "movement":
            item, src = _item_stock(db, oid, ln, accs)
            dst = ln.account2_id or src
            if dst != src:
                c.op("transfer", amount, dt=dst, kt=src, item=item, item_side="K", line=ln)
        elif k == "kitting":
            item, src = _item_stock(db, oid, ln, accs)
            out = uuid.UUID(dd.params["out_account_id"]) if dd.params.get("out_account_id") else acc("finished")
            out_item = db.get(StockItem, uuid.UUID(dd.params["out_item_id"])) if dd.params.get("out_item_id") else None
            c.op("kit", amount, dt=out, kt=src, item=item, item_side="K", line=ln)
            if out_item is not None and c.ops:
                c.ops[-1].analytics.append(AnalyticsInput(side="D", subconto_type=SubcontoType.item, ref_id=out_item.id))
        elif k in ("pack_in", "pack_return_supplier", "pack_to_buyer", "pack_return_buyer"):
            item, pk = _item_stock(db, oid, ln, accs, "packaging")
            name = {"pack_in": "pack_in", "pack_return_supplier": "pack_out_supplier", "pack_to_buyer": "pack_to_buyer", "pack_return_buyer": "pack_from_buyer"}[k]  # fmt: skip
            side = "D" if k in ("pack_in", "pack_return_buyer") else "K"
            c.op(name, amount, dt=pk if side == "D" else None, kt=pk if side == "K" else None, item=item, item_side=side, line=ln)
        elif k == "inventory":
            item, st = _item_stock(db, oid, ln, accs)
            ex = ln.extra or {}
            diff = Decimal(str(ex.get("fact", 0))) - Decimal(str(ex.get("book", 0)))
            if diff > 0:
                if c.grant is not None and c.funding == "special_purpose":
                    c.op("surplus_grant", amount, dt=st, item=item, item_side="D", grant=True, cp=False)
                else:
                    c.op("surplus", amount, dt=st, item=item, item_side="D", line=ln, cp=False)
            elif diff < 0:
                if ex.get("imputed"):
                    c.op("deficit_imputed", amount, kt=st, item=item, item_side="K", cp=False)
                elif c.grant is not None:
                    c.expense("consume", amount, ln, side="D", item=item, item_side="K", kt=st)
                else:
                    c.op("deficit", amount, kt=st, item=item, item_side="K", cp=False)
        elif k == "omvsd_intake":
            a = _check_asset(db, oid, ln)
            c.op("omvsd_in", amount, dt=ln.account_id or acc("omvsd"), line=ln, description=a.name)
        elif k == "omvsd_commission":
            a = _check_asset(db, oid, ln)
            if a.method == "full" and a.status in ("stock", "returned"):
                c.expense("omvsd_expense", amount, ln, kt=ln.account_id or acc("omvsd"), description=a.name)
        elif k == "omvsd_return":
            a = _check_asset(db, oid, ln)
            if a.method == "full" and amount > 0:
                c.expense("omvsd_return", amount, ln, side="K", dt=ln.account_id or acc("omvsd"), reverse=True)
        elif k == "omvsd_retire":
            a = _check_asset(db, oid, ln)
            if a.method == "linear":
                c.op("omvsd_retire_wear", a.amortized, dt=acc("omvsd_wear"), kt=ln.account_id or acc("omvsd"), cp=False)
                c.expense("omvsd_retire_rest", a.cost - a.amortized, ln, kt=ln.account_id or acc("omvsd"))
        elif k == "omvsd_amort":
            _check_asset(db, oid, ln)
            c.expense("omvsd_wear", amount, ln, kt=acc("omvsd_wear"))
        elif k == "waybill":
            if role == "fuel":
                item, st = _item_stock(db, oid, ln, accs)
                c.expense("fuel", amount, ln, item=item, item_side="K", kt=st)
            else:
                _check_asset(db, oid, ln)
                c.expense("omvsd_wear", amount, ln, kt=acc("omvsd_wear"))
        elif k == "prod_report":
            item, st = _item_stock(db, oid, ln, accs, "finished" if role == "output" else "stock")
            if role == "output":
                c.op("prod_output", amount, dt=st, item=item, item_side="D", line=ln, cp=False)
            elif role == "service":
                c.op("prod_service", amount, dt=ln.account2_id, kt=ln.account_id or acc("aux_expense"), cp=False)
            elif role == "waste":
                c.op("prod_waste", amount, dt=st, item=item, item_side="D", line=ln, cp=False)
            elif role == "wip":  # producția neterminată la sfârșitul lunii (evaluată), rămâne pe 215
                c.op("prod_wip", amount, dt=ln.account_id, cp=False)
            else:
                c.op("prod_material", amount, kt=st, item=item, item_side="K", line=ln, cp=False)
        elif k in ("service_act", "client_service"):
            if role == "cost":
                c.op("sale_cost", amount, cp=False)
            else:
                c.op("sale_revenue", amount, kt=ln.account_id)
        elif k in ("client_intake", "client_output"):
            c.op("off_in", amount, dt=ln.account_id, cp=False)
        elif k in ("client_transfer", "client_release"):
            c.op("off_out", amount, kt=ln.account_id, cp=False)
        elif k in ("proc_send", "proc_cost", "proc_return"):
            item, st = _item_stock(db, oid, ln, accs, "finished" if k == "proc_return" else "stock")
            if k == "proc_send":
                c.op("proc_send", amount, kt=st, item=item, item_side="K", cp=False)
            elif k == "proc_cost":
                c.op("proc_cost", amount)
            else:
                c.op("proc_return", amount, dt=st, item=item, item_side="D", cp=False)
        elif k == "overhead":  # Dt 811 (comanda) — Kt 821 (secția); locul de cost al rândului = comanda
            target = uuid.UUID(ln.extra["department_id"])
            c.op("overhead_alloc", amount, dt=ln.account2_id, kt=ln.account_id, line=None, cp=False, department_id=target,
                 description=(ln.extra or {}).get("label"))  # fmt: skip
        # wip: fără note contabile
    return c.ops


# ───────────────────────── costul automat al producției ─────────────────────────


def _is_auto(ln: DepLine) -> bool:
    """Rândul fără sumă (sau calculat anterior) primește costul automat."""
    return not ln.amount or bool((ln.extra or {}).get("auto_cost"))


def _balance(db: Session, oid: uuid.UUID, account: uuid.UUID, on: date, exclude: uuid.UUID,
             department_id: uuid.UUID | None = None) -> Decimal:  # fmt: skip
    """Soldul contului de costuri; cu subdiviziune (secția / comanda) — doar costurile acelui loc de cost."""
    def side(col) -> Decimal:
        q = select(func.coalesce(func.sum(EntryLine.amount), 0)).where(
            EntryLine.organization_id == oid, col == account, EntryLine.entry_date <= on, EntryLine.document_id != exclude)  # fmt: skip
        if department_id is not None:
            q = q.where(EntryLine.department_id == department_id)
        return db.scalar(q)

    return Decimal(side(EntryLine.debit_account_id)) - Decimal(side(EntryLine.credit_account_id))


def auto_production_cost(db: Session, dd: DepDoc, doc: Document, accs: dict) -> None:
    """Raportul de producție cu cost automat:
    - consumul de materiale cu articol și cantitate, fără sumă → costul mediu ponderat (Dt 811 — Kt 211);
    - produsele emise fără sumă → costul efectiv: materialele consumate + serviciile auxiliare trecute pe 811
      − deșeurile − producția în curs (rând „wip”, Dt 215) + soldul cheltuielilor deja acumulate pe 811 până la data raportului (salariile, amortizarea,
      alte costuri de producție; `params.allocate_811 = false` îl exclude; cu subdiviziune pe raport — doar costurile
      acelei secții / comenzi), repartizat pe produse după
      cantitate × prețul planificat (sau după cantitate)."""
    from app.stocks.cost import Consumption

    lines = list(dd.lines)
    cons = Consumption(db, dd.organization_id, doc.doc_date, doc.id)
    for ln in lines:
        role = (ln.extra or {}).get("role") or "material"
        if role == "material" and ln.stock_item_id and ln.quantity and _is_auto(ln):
            item = db.get(StockItem, ln.stock_item_id)
            pos = cons.take(item.id, item.name, Decimal(ln.quantity))
            ln.amount = pos.amount
            ln.account_id = ln.account_id or pos.account_id
            ln.extra = {**(ln.extra or {}), "auto_cost": True}
    outputs = [ln for ln in lines if (ln.extra or {}).get("role") == "output"]
    auto = [ln for ln in outputs if _is_auto(ln)]
    if not auto:
        return
    expense = account_id(db, dd.organization_id, accs["expense"])
    total = Decimal(0)
    for ln in lines:
        role = (ln.extra or {}).get("role") or "material"
        if role == "material":
            total += ln.amount
        elif role == "service" and ln.account2_id == expense:
            total += ln.amount
        elif role in ("waste", "wip"):
            total -= ln.amount
    if dd.params.get("allocate_811", True):
        total += _balance(db, dd.organization_id, expense, doc.doc_date, doc.id, dd.department_id)
    total -= sum((ln.amount for ln in outputs if ln not in auto), Decimal(0))
    if total <= 0:
        raise PostingError(f"Costul produselor nu se poate calcula: pe contul {accs['expense']} nu sunt cheltuieli de repartizat")
    if any(not ln.quantity for ln in auto):
        raise PostingError("Produsul emis cu cost automat cere cantitatea")
    weights = [Decimal(ln.quantity) * (ln.price if all(x.price for x in auto) else 1) for ln in auto]
    left, rest = total, sum(weights)
    for ln, w in zip(auto, weights, strict=True):
        part = left if ln is auto[-1] else q2(total * w / rest)
        left -= part
        ln.amount = q2(part)
        ln.extra = {**(ln.extra or {}), "auto_cost": True}
    doc.total_amount = sum((abs(ln.amount) for ln in lines), Decimal(0))


# ───────────────────────── repartizarea costurilor indirecte (821) ─────────────────────────

OVERHEAD_BASES = {
    "salary": "salariile directe (Dt 811 — Kt 531) ale comenzii în perioadă",
    "direct": "costurile directe ale comenzii (Dt 811, fără costurile indirecte) în perioadă",
    "manual": "baza dată pe rând (ore-mașină, ore-om, cantitate)",
}


def _subtree(db: Session, oid: uuid.UUID, root: uuid.UUID) -> set[uuid.UUID]:
    from app.catalogs.models import Department

    rows = db.execute(select(Department.id, Department.parent_id).where(Department.organization_id == oid)).all()
    out, todo = {root}, [root]
    while todo:
        cur = todo.pop()
        for did, parent in rows:
            if parent == cur and did not in out:
                out.add(did)
                todo.append(did)
    return out


def overhead_balance(db: Session, dd: DepDoc, doc: Document, account: uuid.UUID) -> Decimal:
    """Costurile indirecte de repartizat: soldul contului 821 al secției (subdiviziunea actului și subdiviziunile ei),
    fără ce au repartizat deja alte acte de repartizare ale aceleiași secții; fără secție — soldul întreg."""
    oid, on = dd.organization_id, doc.doc_date
    base = select(func.coalesce(func.sum(EntryLine.amount), 0)).where(
        EntryLine.organization_id == oid, EntryLine.entry_date <= on, EntryLine.document_id != doc.id)  # fmt: skip
    if dd.department_id is None:
        debit = db.scalar(base.where(EntryLine.debit_account_id == account))
        credit = db.scalar(base.where(EntryLine.credit_account_id == account))
        return Decimal(debit) - Decimal(credit)
    tree = _subtree(db, oid, dd.department_id)
    earlier = (
        select(DepDoc.document_id).join(Document, Document.id == DepDoc.document_id)
        .where(DepDoc.organization_id == oid, DepDoc.kind == "overhead", DepDoc.department_id == dd.department_id,
               Document.is_posted.is_(True))
    )  # fmt: skip
    debit = db.scalar(base.where(EntryLine.debit_account_id == account, EntryLine.department_id.in_(tree)))
    credit = db.scalar(base.where(EntryLine.credit_account_id == account,
                                  EntryLine.department_id.in_(tree) | EntryLine.document_id.in_(earlier)))  # fmt: skip
    return Decimal(debit) - Decimal(credit)


def _overhead_base(db: Session, oid: uuid.UUID, target: uuid.UUID, start: date, end: date, expense: uuid.UUID,
                   kind: str, exclude: list[uuid.UUID]) -> Decimal:  # fmt: skip
    q = select(func.coalesce(func.sum(EntryLine.amount), 0)).where(
        EntryLine.organization_id == oid, EntryLine.debit_account_id == expense, EntryLine.department_id == target,
        EntryLine.entry_date >= start, EntryLine.entry_date <= end)  # fmt: skip
    if kind == "salary":
        salary = db.scalar(select(Account.id).where(Account.organization_id == oid, Account.code == "531"))
        q = q.where(EntryLine.credit_account_id == salary)
    else:
        q = q.where(EntryLine.credit_account_id.not_in(exclude))
    return Decimal(db.scalar(q))


def allocate_overhead(db: Session, dd: DepDoc, doc: Document, accs: dict) -> None:
    """Repartizează costurile indirecte ale secției pe comenzi (rândurile actului, fiecare cu subdiviziunea comenzii),
    proporțional cu baza aleasă (`params.base`: salary / direct / manual); perioada bazei: `params.date_from`
    (implicit prima zi a lunii) — data actului. Suma fiecărui rând se calculează la înregistrare; ultimul rând ia
    restul din rotunjire."""
    oid = dd.organization_id
    kind = dd.params.get("base") or "salary"
    if kind not in OVERHEAD_BASES:
        raise PostingError("Baza de repartizare: salariile directe, costurile directe sau baza dată pe rând")
    lines = list(dd.lines)
    if any(not (ln.extra or {}).get("department_id") for ln in lines):
        raise PostingError("Fiecare rând al repartizării are comanda (subdiviziunea) căreia i se repartizează costurile")
    try:
        start = date.fromisoformat(dd.params["date_from"]) if dd.params.get("date_from") else doc.doc_date.replace(day=1)
    except (TypeError, ValueError):
        raise PostingError("Perioada bazei: data de început nu e o dată validă") from None
    if start > doc.doc_date:
        raise PostingError("Perioada bazei începe după data actului")
    indirect = account_id(db, oid, dd.params.get("indirect_account") or "821")
    expense = account_id(db, oid, accs["expense"])
    total = q2(Decimal(str(dd.params["amount"]))) if dd.params.get("amount") else overhead_balance(db, dd, doc, indirect)
    if total <= 0:
        raise PostingError("Pe contul costurilor indirecte nu este sold de repartizat la data actului")
    bases = []
    for ln in lines:
        target = uuid.UUID(ln.extra["department_id"])
        if kind == "manual":
            b = Decimal(ln.quantity or 0)
        else:
            b = _overhead_base(db, oid, target, start, doc.doc_date, expense, kind, [indirect])
        bases.append(b)
    rest = sum(bases)
    if rest <= 0:
        raise PostingError(f"Baza de repartizare e zero: {OVERHEAD_BASES[kind]}")
    left = total
    for i, (ln, b) in enumerate(zip(lines, bases, strict=True)):
        part = left if i == len(lines) - 1 else q2(total * b / rest)
        left -= part
        ln.amount, ln.price = part, (b if kind != "manual" else ln.price)
        ln.account_id, ln.account2_id = indirect, expense
        ln.extra = {**(ln.extra or {}), "base": str(b), "coefficient": str((total / rest).quantize(Decimal("0.000001")))}
    doc.total_amount = total


def build(db: Session, dd: DepDoc, doc: Document):
    ops = build_operations(db, dd, doc)
    return build_lines(db, organization_id=dd.organization_id, document_type=DOC_TYPE, doc_date=doc.doc_date, operations=ops) if ops else []


# ───────────────────────── efecte asupra obiectelor în exploatare ─────────────────────────


def apply_effects(db: Session, dd: DepDoc, doc: Document) -> None:
    """Actualizează starea obiectelor (la înregistrare); valorile vechi se păstrează pe rând pentru anulare."""
    for ln in dd.lines:
        if not ln.asset_id:
            continue
        a = db.get(DepAsset, ln.asset_id)
        ln.extra = {**(ln.extra or {}), "prev": {"status": a.status, "in_use_date": str(a.in_use_date) if a.in_use_date else None,
                                                  "amortized": str(a.amortized), "used_km": str(a.used_km)}}  # fmt: skip
        if dd.kind == "omvsd_commission":
            a.status, a.in_use_date = "in_use", doc.doc_date
            a.department_id = dd.department_id or a.department_id
            a.grant_id = dd.grant_id or a.grant_id
            if dd.params.get("person_id"):
                a.person_id = uuid.UUID(dd.params["person_id"])
            if a.method == "full":
                a.amortized = a.cost
        elif dd.kind == "omvsd_return":
            a.status = "returned" if a.method == "full" else "stock"
            if a.method == "full":
                a.amortized = Decimal(0)
        elif dd.kind == "omvsd_retire":
            a.status = "retired"
        elif dd.kind == "omvsd_amort":
            a.amortized += ln.amount
        elif dd.kind == "waybill":
            a.amortized += ln.amount
            a.used_km += ln.quantity or 0


def revert_effects(db: Session, dd: DepDoc) -> None:
    for ln in dd.lines:
        prev = (ln.extra or {}).get("prev")
        if not ln.asset_id or not prev:
            continue
        a = db.get(DepAsset, ln.asset_id)
        a.status, a.amortized, a.used_km = prev["status"], Decimal(prev["amortized"]), Decimal(prev["used_km"])
        a.in_use_date = date.fromisoformat(prev["in_use_date"]) if prev["in_use_date"] else None
        ln.extra = {k_: v for k_, v in ln.extra.items() if k_ != "prev"}


def compute_amounts(db: Session, dd: DepDoc) -> None:
    """Sumele calculate din cantități / prețuri (nu se iau de la client)."""
    for ln in dd.lines:
        ex = ln.extra or {}
        if dd.kind == "reprice":
            ln.amount = q2((ln.quantity or 0) * ((ln.price2 or 0) - (ln.price or 0)))
        elif dd.kind == "inventory":
            diff = Decimal(str(ex.get("fact", 0))) - Decimal(str(ex.get("book", 0)))
            ln.amount = q2(abs(diff) * (ln.price or 0))
        elif dd.kind == "waybill" and ex.get("role") != "fuel" and ln.asset_id:
            a = db.get(DepAsset, ln.asset_id)
            if a is not None and a.norm_km:
                ln.amount = min(q2(a.cost * (ln.quantity or 0) / a.norm_km), a.cost - a.amortized)
        elif dd.kind == "omvsd_amort" and ln.asset_id:
            a = db.get(DepAsset, ln.asset_id)
            if a is not None and a.norm_months and not ln.amount:
                ln.amount = min(q2(a.cost / a.norm_months), a.cost - a.amortized)
        elif dd.kind in ("omvsd_intake", "omvsd_commission", "omvsd_return") and ln.asset_id and not ln.amount:
            a = db.get(DepAsset, ln.asset_id)
            if a is not None:
                ln.amount = a.cost
