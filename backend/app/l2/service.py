"""Lotul L2: conturile de decontare, formulele documentelor de achiziții / vânzări, solduri și acte de verificare.

Documentele L2 își transformă rândurile direct în `LineInput` (conturile implicite sunt setări, nu cod fix) și
trec prin `post_document`, deci rulajele, perioadele închise și auditul rămân cele ale motorului."""

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.catalogs.models import Account, Counterparty
from app.core.enums import SubcontoType
from app.documents.models import Document
from app.l2.vat_register import RegRow
from app.l2.models import CounterpartyAgreement, L2Document, L2DocumentLine, L2Settings
from app.posting.engine import AnalyticsInput, LineInput, PostingError
from app.workspaces.models import Organization

CENT = Decimal("0.01")
ZERO = Decimal(0)

# cheia → (denumire, cod implicit); contabilul-șef le poate schimba în Setări → Decontări (și pe fiecare acord)
ACCOUNT_KEYS: dict[str, tuple[str, str]] = {
    "payable": ("Datorii către furnizori", "521"),
    "advance_given": ("Avansuri acordate", "224"),
    "receivable": ("Creanțe de la cumpărători", "221"),
    "advance_received": ("Avansuri primite", "523"),
    "vat_output": ("TVA colectată", "534.4"),
    "vat_input": ("TVA deductibilă", "534.4"),
    "revenue_economic": ("Venituri din activitatea economică", "618"),
    "revenue_organization": ("Alte venituri ale organizației", "617"),
    "stock": ("Stocuri (mărfuri / materiale)", "217"),
    "cash": ("Casa", "241"),
    "bad_debt": ("Cheltuieli cu creanțe nerecuperabile", "712"),
    "commission_revenue": ("Venituri din comision", "618"),
    "principal_settlement": ("Decontări cu comitentul", "221"),
}
# SRL / ÎI / GȚ: veniturile din vânzări pe 611, celelalte pe 612 (planul oficial)
COMMERCIAL_DEFAULTS = {"revenue_economic": "611", "revenue_organization": "612", "commission_revenue": "611"}
AGREEMENT_KEYS = ("payable", "advance_given", "receivable", "advance_received")
SETTLEMENT_KEYS = ("payable", "advance_given", "receivable", "advance_received")

KINDS: dict[str, dict] = {
    # decontări
    "advance_offset_given": {"label": "Compensarea avansului acordat", "group": "Decontări", "posts": True},
    "advance_offset_received": {"label": "Compensarea avansului primit", "group": "Decontări", "posts": True},
    "vat_advance_received": {"label": "TVA pe avans primit", "group": "Decontări", "posts": True},
    "vat_advance_given": {"label": "TVA pe avans acordat", "group": "Decontări", "posts": True},
    "receivable_adjustment": {"label": "Ajustarea creanței", "group": "Decontări", "posts": True},
    "reconciliation_act": {"label": "Act de verificare a decontărilor", "group": "Decontări", "posts": False},
    "inventory_act": {"label": "Act de inventariere a decontărilor", "group": "Decontări", "posts": False},
    # achiziții
    "payment_invoice_in": {"label": "Factură de plată de la furnizor", "group": "Achiziții", "posts": False},
    "power_of_attorney": {"label": "Procură", "group": "Achiziții", "posts": False},
    "additional_costs": {"label": "Cheltuieli suplimentare la intrare", "group": "Achiziții", "posts": True},
    "import_goods": {"label": "Mărfuri importate", "group": "Achiziții", "posts": True},
    "supplier_return": {"label": "Returnare către furnizor", "group": "Achiziții", "posts": True},
    "intake_adjustment": {"label": "Ajustarea intrării", "group": "Achiziții", "posts": True},
    "commission_purchase": {"label": "Achiziție prin acord de comision", "group": "Achiziții", "posts": True},
    # vânzări
    "payment_invoice_out": {"label": "Factură de plată către cumpărător", "group": "Vânzări", "posts": False},
    "multi_service_sale": {"label": "Prestări servicii către mai multe contrapartide", "group": "Vânzări", "posts": True},
    "sales_adjustment": {"label": "Ajustarea comercializării", "group": "Vânzări", "posts": True},
    "commission_sale": {"label": "Vânzare prin acord de comision", "group": "Vânzări", "posts": True},
    "retail_sale": {"label": "Comerț cu amănuntul", "group": "Vânzări", "posts": True},
}
PREFIX = {
    "advance_offset_given": "CAA", "advance_offset_received": "CAP", "vat_advance_received": "TAP", "vat_advance_given": "TAA",
    "receivable_adjustment": "AC", "reconciliation_act": "AV", "inventory_act": "AI", "payment_invoice_in": "FPF",
    "power_of_attorney": "PR", "additional_costs": "CS", "import_goods": "IM", "supplier_return": "RF",
    "intake_adjustment": "AIN", "commission_purchase": "ACM", "payment_invoice_out": "FPC", "multi_service_sale": "PS",
    "sales_adjustment": "AV2", "commission_sale": "VCM", "retail_sale": "CA",
}  # fmt: skip
# documentele cu rânduri negative (ajustări) permit sume < 0
SIGNED_KINDS = {"intake_adjustment", "sales_adjustment"}
# documentele care cer contrapartida în antet
SALES_KINDS = {"multi_service_sale", "sales_adjustment", "commission_sale", "retail_sale", "payment_invoice_out"}
NEEDS_COUNTERPARTY = set(KINDS) - {"retail_sale", "multi_service_sale", "inventory_act", "power_of_attorney"}


def money(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


# ───────────────────────── conturi de decontare ─────────────────────────


def get_settings(db: Session, org_id: uuid.UUID) -> dict[str, str]:
    """Codurile conturilor: implicite + setările organizației."""
    row = db.scalar(select(L2Settings).where(L2Settings.organization_id == org_id))
    saved = (row.settlement_accounts if row else {}) or {}
    from app.features.service import is_commercial

    defaults = {k: d for k, (_, d) in ACCOUNT_KEYS.items()}
    if is_commercial(db, org_id):
        defaults.update(COMMERCIAL_DEFAULTS)
    return {k: (saved.get(k) or default) for k, default in defaults.items()}


def account_by_code(db: Session, org_id: uuid.UUID, code: str, label: str = "") -> uuid.UUID:
    acc = db.scalar(select(Account.id).where(Account.organization_id == org_id, Account.code == code))
    if acc is None:
        raise PostingError(f"Contul {code}{' (' + label + ')' if label else ''} lipsește din planul de conturi")
    return acc


@dataclass
class Ctx:
    db: Session
    org_id: uuid.UUID
    doc: Document
    l2: L2Document
    settings: dict[str, str]
    agreement_accounts: dict[str, str]
    rate: Decimal
    currency: str | None
    vat_payer: bool
    register: list = field(default_factory=list)  # rânduri pentru registrul TVA (vezi vat_register.py)

    def reg(self, direction: str, kind: str, cp: uuid.UUID | None, rate, base: Decimal, vat: Decimal) -> None:
        """Rând de registru TVA (sume în valuta documentului, convertite la curs ca și înregistrările)."""
        if vat or base:
            self.register.append(RegRow(direction, kind, cp, Decimal(rate or 0), self.mdl(base), self.mdl(vat)))

    def acc(self, key: str) -> uuid.UUID:
        code = self.agreement_accounts.get(key) or self.settings[key]
        return account_by_code(self.db, self.org_id, code, ACCOUNT_KEYS[key][0])

    def mdl(self, amount: Decimal) -> Decimal:
        return money(Decimal(amount) * self.rate)

    def cp(self, side: str, cp_id: uuid.UUID | None) -> list[AnalyticsInput]:
        if not cp_id:
            return []
        return [AnalyticsInput(side=side, subconto_type=SubcontoType.counterparty, ref_id=cp_id)]

    def line(self, debit: uuid.UUID, credit: uuid.UUID, amount: Decimal, ln: L2DocumentLine | None = None, *,
             cp_d: uuid.UUID | None = None, cp_k: uuid.UUID | None = None, label: str = "") -> LineInput:  # fmt: skip
        mdl = self.mdl(amount)
        foreign = self.currency and self.currency != "MDL"
        return LineInput(
            debit_account_id=debit, credit_account_id=credit, amount=mdl,
            currency=self.currency if foreign else None, currency_amount=money(amount) if foreign else None,
            grant_id=ln.grant_id if ln else None, budget_line_id=ln.budget_line_id if ln else None,
            cost_item_id=ln.cost_item_id if ln else None,
            description=(label or (ln.description if ln else None)),
            analytics=self.cp("D", cp_d) + self.cp("K", cp_k),
        )  # fmt: skip


def vat_of(amount: Decimal, rate: Decimal) -> Decimal:
    return money(Decimal(amount) * Decimal(rate or 0) / 100)


def vat_in_gross(gross: Decimal, rate: Decimal) -> Decimal:
    """TVA dintr-o sumă cu TVA inclusă (avansuri, comerț cu amănuntul)."""
    rate = Decimal(rate or 0)
    return money(Decimal(gross) * rate / (100 + rate)) if rate else ZERO


def _vat_payer(db: Session, org_id: uuid.UUID, on: date) -> bool:
    org = db.get(Organization, org_id)
    return bool(org and org.vat_payer_from and org.vat_payer_from <= on)


def _require_counterparty(c: Ctx, cp_id: uuid.UUID | None, label: str = "contrapartida") -> Counterparty:
    cp = c.db.get(Counterparty, cp_id) if cp_id else None
    if cp is None or cp.organization_id != c.org_id:
        raise PostingError(f"Alegeți {label}")
    return cp


def _check_supplier_vat(c: Ctx, cp: Counterparty, lines: list[L2DocumentLine]) -> None:
    """Factura fără TVA nu cere TVA; cu TVA cere furnizor plătitor (cod TVA, marcat sau în lista SFS)."""
    from app.registry.service import pays_vat

    if any(Decimal(ln.vat_rate or 0) > 0 for ln in lines) and not pays_vat(c.db, cp):
        raise PostingError(f"„{cp.name}” nu e plătitor de TVA: rândurile cu TVA nu sunt permise (factură fără TVA)")


def _deductible(c: Ctx, ln: L2DocumentLine) -> bool:
    """TVA se deduce doar dacă organizația e plătitoare și rândul are drept de deducere."""
    return bool(ln.vat_deductible) and c.vat_payer


def _cost(c: Ctx, ln: L2DocumentLine) -> tuple[Decimal, Decimal]:
    """(baza costului, TVA deductibilă) pentru un rând de achiziție; TVA nedeductibilă intră în cost."""
    net = Decimal(ln.amount)
    vat = vat_of(net, ln.vat_rate)
    if vat and not _deductible(c, ln):
        return net + vat, ZERO
    return net, vat


# ───────────────────────── formulele ─────────────────────────


def build_lines(db: Session, org_id: uuid.UUID, doc: Document, l2: L2Document) -> list[LineInput]:
    return build(db, org_id, doc, l2)[0]


def build(db: Session, org_id: uuid.UUID, doc: Document, l2: L2Document) -> tuple[list[LineInput], list[RegRow]]:
    """Înregistrările contabile + rândurile registrului TVA, din aceleași sume."""
    spec = KINDS.get(l2.kind)
    if spec is None or not spec["posts"]:
        raise PostingError("Acest document nu are înregistrări contabile")
    if doc.doc_date is None:
        raise PostingError("Documentul nu are dată")
    if not l2.lines:
        raise PostingError("Documentul nu are rânduri")
    agreement_accounts: dict[str, str] = {}
    currency = doc.currency
    if l2.agreement_id:
        ag = db.get(CounterpartyAgreement, l2.agreement_id)
        if ag is None or ag.organization_id != org_id:
            raise PostingError("Acordul nu aparține organizației")
        agreement_accounts = {k: v for k, v in (ag.accounts or {}).items() if v}
        currency = currency or ag.currency
    rate = Decimal(1)
    if currency and currency != "MDL":
        if not l2.exchange_rate:
            raise PostingError(f"Document în {currency}: indicați cursul BNM")
        rate = Decimal(l2.exchange_rate)
    c = Ctx(db, org_id, doc, l2, get_settings(db, org_id), agreement_accounts, rate, currency,
            _vat_payer(db, org_id, doc.doc_date))  # fmt: skip
    for ln in l2.lines:
        if l2.kind in SIGNED_KINDS:
            if Decimal(ln.amount) == 0:
                raise PostingError(f"Rândul „{ln.description}”: suma nu poate fi 0")
        elif Decimal(ln.amount) <= 0:
            raise PostingError(f"Rândul „{ln.description}”: suma trebuie să fie pozitivă")
        if Decimal(ln.vat_rate or 0) > 0 and not c.vat_payer and l2.kind in {
            "multi_service_sale", "retail_sale", "sales_adjustment", "commission_sale", "vat_advance_received",
        }:
            raise PostingError("Organizația nu este plătitoare de TVA la data documentului: cota TVA trebuie să fie 0%")
    out = BUILDERS[l2.kind](c)
    if not out:
        raise PostingError("Documentul nu produce înregistrări (sume zero)")
    return out, c.register


def _signed(c: Ctx, debit: uuid.UUID, credit: uuid.UUID, amount: Decimal, ln, *, cp_d=None, cp_k=None, label="") -> list[LineInput]:
    """Sumă cu semn: negativă = înregistrare inversă."""
    if amount == 0:
        return []
    if amount < 0:
        return [c.line(credit, debit, -amount, ln, cp_d=cp_k, cp_k=cp_d, label=label)]
    return [c.line(debit, credit, amount, ln, cp_d=cp_d, cp_k=cp_k, label=label)]


def _b_advance_offset_given(c: Ctx) -> list[LineInput]:
    cp = _require_counterparty(c, c.doc.counterparty_id, "furnizorul")
    out = []
    for ln in c.l2.lines:
        net = Decimal(ln.amount)
        vat = vat_of(net, ln.vat_rate)
        out.append(c.line(c.acc("payable"), c.acc("advance_given"), net + vat, ln, cp_d=cp.id, cp_k=cp.id,
                          label=f"Compensare avans: {ln.description}"))  # fmt: skip
        if vat and _deductible(c, ln):  # TVA din avans se stornează (TVA facturii intră prin factura primită)
            out.append(c.line(c.acc("advance_given"), c.acc("vat_input"), vat, ln, cp_d=cp.id, label="Stornare TVA pe avans acordat"))
            c.reg("received", "advance_applied", cp.id, ln.vat_rate, net + vat, vat)
    return out


def _b_advance_offset_received(c: Ctx) -> list[LineInput]:
    cp = _require_counterparty(c, c.doc.counterparty_id, "cumpărătorul")
    out = []
    for ln in c.l2.lines:
        net = Decimal(ln.amount)
        vat = vat_of(net, ln.vat_rate)
        out.append(c.line(c.acc("advance_received"), c.acc("receivable"), net + vat, ln, cp_d=cp.id, cp_k=cp.id,
                          label=f"Compensare avans primit: {ln.description}"))  # fmt: skip
        if vat:
            out.append(c.line(c.acc("vat_output"), c.acc("advance_received"), vat, ln, cp_k=cp.id, label="Stornare TVA pe avans primit"))
            c.reg("issued", "advance_applied", cp.id, ln.vat_rate, net + vat, vat)
    return out


def _b_vat_advance_received(c: Ctx) -> list[LineInput]:
    cp = _require_counterparty(c, c.doc.counterparty_id, "cumpărătorul")
    out = []
    for ln in c.l2.lines:  # `amount` = avansul încasat (cu TVA inclusă)
        vat = vat_in_gross(ln.amount, ln.vat_rate)
        if vat:
            out.append(c.line(c.acc("advance_received"), c.acc("vat_output"), vat, ln, cp_d=cp.id,
                              label=f"TVA pe avans primit: {ln.description}"))  # fmt: skip
            c.reg("issued", "advance", cp.id, ln.vat_rate, Decimal(ln.amount), vat)
    return out


def _b_vat_advance_given(c: Ctx) -> list[LineInput]:
    cp = _require_counterparty(c, c.doc.counterparty_id, "furnizorul")
    if not c.vat_payer:
        raise PostingError("TVA pe avans acordat se deduce doar de plătitorii de TVA")
    out = []
    for ln in c.l2.lines:
        vat = vat_in_gross(ln.amount, ln.vat_rate) if ln.vat_deductible else ZERO
        if vat:
            out.append(c.line(c.acc("vat_input"), c.acc("advance_given"), vat, ln, cp_k=cp.id,
                              label=f"TVA pe avans acordat: {ln.description}"))  # fmt: skip
            c.reg("received", "advance", cp.id, ln.vat_rate, Decimal(ln.amount), vat)
    return out


def _b_receivable_adjustment(c: Ctx) -> list[LineInput]:
    cp = _require_counterparty(c, c.doc.counterparty_id)
    sub = (c.l2.payload or {}).get("subtype")
    out = []
    for ln in c.l2.lines:
        amount = Decimal(ln.amount)
        if sub == "write_off":
            debit = ln.account_id or c.acc("bad_debt")
            out.append(c.line(debit, c.acc("receivable"), amount, ln, cp_k=cp.id, label=f"Scoatere creanță: {ln.description}"))
        elif sub == "offset":
            out.append(c.line(c.acc("payable"), c.acc("receivable"), amount, ln, cp_d=cp.id, cp_k=cp.id,
                              label=f"Compensare datorii/creanțe: {ln.description}"))  # fmt: skip
        elif sub == "reclass":
            p = c.l2.payload or {}
            d, k = p.get("debit_account_id"), p.get("credit_account_id")
            if not d or not k or d == k:
                raise PostingError("Reclasificarea cere contul debitor și contul creditor, diferite")
            out.append(c.line(uuid.UUID(d), uuid.UUID(k), amount, ln, cp_d=cp.id, cp_k=cp.id, label=ln.description))
        else:
            raise PostingError("Tipul ajustării: write_off (scoatere), offset (compensare) sau reclass (reclasificare)")
    return out


def _b_additional_costs(c: Ctx) -> list[LineInput]:
    cp = _require_counterparty(c, c.doc.counterparty_id, "furnizorul de servicii")
    _check_supplier_vat(c, cp, c.l2.lines)
    out = []
    for ln in c.l2.lines:
        base, vat = _cost(c, ln)
        target = ln.account_id or c.acc("stock")
        out.append(c.line(target, c.acc("payable"), base, ln, cp_k=cp.id, label=f"Cheltuieli suplimentare: {ln.description}"))
        if vat:
            out.append(c.line(c.acc("vat_input"), c.acc("payable"), vat, ln, cp_k=cp.id, label="TVA deductibilă"))
            c.reg("received", "regular", cp.id, ln.vat_rate, base, vat)
    return out


def _b_import_goods(c: Ctx) -> list[LineInput]:
    cp = _require_counterparty(c, c.doc.counterparty_id, "furnizorul extern")
    p = c.l2.payload or {}
    duty, imp_vat = money(Decimal(str(p.get("customs_duty") or 0))), money(Decimal(str(p.get("import_vat") or 0)))
    customs_acc = p.get("customs_account_id")
    if (duty or imp_vat) and not customs_acc:
        raise PostingError("Alegeți contul de plată pentru taxa vamală / TVA la import (customs_account_id)")
    goods_total = sum((Decimal(ln.amount) for ln in c.l2.lines), ZERO)
    out: list[LineInput] = []
    left = duty
    for i, ln in enumerate(c.l2.lines):
        target = ln.account_id or c.acc("stock")
        out.append(c.line(target, c.acc("payable"), Decimal(ln.amount), ln, cp_k=cp.id, label=f"Import: {ln.description}"))
        if duty:  # taxa vamală se repartizează proporțional cu valoarea; restul la ultimul rând
            share = left if i == len(c.l2.lines) - 1 else money(duty * Decimal(ln.amount) / goods_total)
            left -= share
            if share:
                out.append(LineInput(target, uuid.UUID(customs_acc), share, grant_id=ln.grant_id,
                                     budget_line_id=ln.budget_line_id, cost_item_id=ln.cost_item_id,
                                     description="Taxă vamală"))  # fmt: skip
    if imp_vat:
        if c.vat_payer and all(ln.vat_deductible for ln in c.l2.lines):
            out.append(LineInput(c.acc("vat_input"), uuid.UUID(customs_acc), imp_vat, description="TVA la import"))
            base_mdl = c.mdl(goods_total) + duty  # taxa vamală și TVA de import sunt deja în lei
            c.register.append(RegRow("received", "regular", cp.id, (imp_vat * 100 / base_mdl).quantize(CENT) if base_mdl else ZERO,
                                     base_mdl, imp_vat))  # fmt: skip
        else:  # TVA nedeductibilă → în costul mărfurilor (primul rând)
            first = c.l2.lines[0]
            out.append(LineInput(first.account_id or c.acc("stock"), uuid.UUID(customs_acc), imp_vat,
                                 grant_id=first.grant_id, description="TVA la import (nedeductibilă)"))  # fmt: skip
    return out


def _b_supplier_return(c: Ctx) -> list[LineInput]:
    cp = _require_counterparty(c, c.doc.counterparty_id, "furnizorul")
    out = []
    for ln in c.l2.lines:
        base, vat = _cost(c, ln)
        out.append(c.line(c.acc("payable"), ln.account_id or c.acc("stock"), base, ln, cp_d=cp.id,
                          label=f"Returnare furnizor: {ln.description}"))  # fmt: skip
        if vat:
            out.append(c.line(c.acc("payable"), c.acc("vat_input"), vat, ln, cp_d=cp.id, label="Stornare TVA deductibilă"))
            c.reg("received", "regular", cp.id, ln.vat_rate, -base, -vat)
    return out


def _b_intake_adjustment(c: Ctx) -> list[LineInput]:
    cp = _require_counterparty(c, c.doc.counterparty_id, "furnizorul")
    _check_supplier_vat(c, cp, c.l2.lines)
    out = []
    for ln in c.l2.lines:
        net = Decimal(ln.amount)
        vat = vat_of(net, ln.vat_rate)
        if vat and not _deductible(c, ln):
            net, vat = net + vat, ZERO
        out += _signed(c, ln.account_id or c.acc("stock"), c.acc("payable"), net, ln, cp_k=cp.id, label=f"Ajustare intrare: {ln.description}")
        out += _signed(c, c.acc("vat_input"), c.acc("payable"), vat, ln, cp_k=cp.id, label="Ajustare TVA deductibilă")
        if vat:
            c.reg("received", "regular", cp.id, ln.vat_rate, net, vat)
    return out


def _b_commission_purchase(c: Ctx) -> list[LineInput]:
    supplier = _require_counterparty(c, c.doc.counterparty_id, "furnizorul")
    principal = _require_counterparty(c, uuid.UUID(str((c.l2.payload or {}).get("principal_id") or "")) if (c.l2.payload or {}).get("principal_id") else None, "comitentul")
    out = []
    for ln in c.l2.lines:
        total = Decimal(ln.amount) + vat_of(ln.amount, ln.vat_rate)
        out.append(c.line(c.acc("principal_settlement"), c.acc("payable"), total, ln, cp_d=principal.id, cp_k=supplier.id,
                          label=f"Achiziție pentru comitent: {ln.description}"))  # fmt: skip
    return out


def _revenue_account(c: Ctx, ln: L2DocumentLine) -> uuid.UUID:
    if ln.account_id:
        return ln.account_id
    return c.acc("revenue_organization" if ln.revenue_type == "organization" else "revenue_economic")


def _sale_kind(ln: L2DocumentLine) -> str:
    """Livrare fără drept de deducere → `exempt`; impozabilă sau cota 0% (cu drept de deducere) → `regular`."""
    return "exempt" if ln.vat_regime == "exempt" else "regular"


def _b_multi_service_sale(c: Ctx) -> list[LineInput]:
    out = []
    for ln in c.l2.lines:
        client = _require_counterparty(c, ln.counterparty_id, f"clientul rândului „{ln.description}”")
        if not (client.idno or "").strip():
            raise PostingError(f"Clientul „{client.name}” nu are IDNO")
        net = Decimal(ln.amount)
        vat = vat_of(net, ln.vat_rate)
        out.append(c.line(c.acc("receivable"), _revenue_account(c, ln), net, ln, cp_d=client.id, label=ln.description))
        if vat:
            out.append(c.line(c.acc("receivable"), c.acc("vat_output"), vat, ln, cp_d=client.id, label="TVA colectată"))
        c.reg("issued", _sale_kind(ln), client.id, ln.vat_rate, net, vat)
    return out


def _b_sales_adjustment(c: Ctx) -> list[LineInput]:
    client = _require_counterparty(c, c.doc.counterparty_id, "clientul")
    out = []
    for ln in c.l2.lines:
        net = Decimal(ln.amount)
        out += _signed(c, c.acc("receivable"), _revenue_account(c, ln), net, ln, cp_d=client.id, label=f"Ajustare vânzare: {ln.description}")
        out += _signed(c, c.acc("receivable"), c.acc("vat_output"), vat_of(net, ln.vat_rate), ln, cp_d=client.id, label="Ajustare TVA colectată")
        c.reg("issued", _sale_kind(ln), client.id, ln.vat_rate, net, vat_of(net, ln.vat_rate))
    return out


def _b_commission_sale(c: Ctx) -> list[LineInput]:
    buyer = _require_counterparty(c, c.doc.counterparty_id, "cumpărătorul")
    pid = (c.l2.payload or {}).get("principal_id")
    principal = _require_counterparty(c, uuid.UUID(str(pid)) if pid else None, "comitentul")
    rate = Decimal(str((c.l2.payload or {}).get("commission_rate") or 0))
    if rate <= 0:
        raise PostingError("Indicați procentul comisionului (commission_rate)")
    vat_rate = Decimal(str((c.l2.payload or {}).get("commission_vat_rate") or 0))
    if vat_rate and not c.vat_payer:
        raise PostingError("Organizația nu este plătitoare de TVA: TVA pe comision trebuie să fie 0%")
    out = []
    for ln in c.l2.lines:
        goods = Decimal(ln.amount) + vat_of(ln.amount, ln.vat_rate)  # valoarea mărfii comitentului (TVA a comitentului inclusă)
        out.append(c.line(c.acc("receivable"), c.acc("payable"), goods, ln, cp_d=buyer.id, cp_k=principal.id,
                          label=f"Vânzare pentru comitent: {ln.description}"))  # fmt: skip
        commission = money(Decimal(ln.amount) * rate / 100)
        vat = vat_of(commission, vat_rate)
        out.append(c.line(c.acc("payable"), c.acc("commission_revenue"), commission, ln, cp_d=principal.id,
                          label=f"Comision: {ln.description}"))  # fmt: skip
        if vat:
            out.append(c.line(c.acc("payable"), c.acc("vat_output"), vat, ln, cp_d=principal.id, label="TVA pe comision"))
        c.reg("issued", "regular", principal.id, vat_rate, commission, vat)
    return out


def _b_retail_sale(c: Ctx) -> list[LineInput]:
    p = c.l2.payload or {}
    money_acc = uuid.UUID(p["receipt_account_id"]) if p.get("receipt_account_id") else c.acc("cash")
    out = []
    for ln in c.l2.lines:  # `amount` = încasarea cu TVA inclusă (prețul cu amănuntul)
        gross = Decimal(ln.amount)
        vat = vat_in_gross(gross, ln.vat_rate)
        out.append(c.line(money_acc, _revenue_account(c, ln), gross - vat, ln, label=f"Vânzare cu amănuntul: {ln.description}"))
        if vat:
            out.append(c.line(money_acc, c.acc("vat_output"), vat, ln, label="TVA colectată"))
        c.reg("issued", _sale_kind(ln), None, ln.vat_rate, gross - vat, vat)
    return out


BUILDERS = {
    "advance_offset_given": _b_advance_offset_given,
    "advance_offset_received": _b_advance_offset_received,
    "vat_advance_received": _b_vat_advance_received,
    "vat_advance_given": _b_vat_advance_given,
    "receivable_adjustment": _b_receivable_adjustment,
    "additional_costs": _b_additional_costs,
    "import_goods": _b_import_goods,
    "supplier_return": _b_supplier_return,
    "intake_adjustment": _b_intake_adjustment,
    "commission_purchase": _b_commission_purchase,
    "multi_service_sale": _b_multi_service_sale,
    "sales_adjustment": _b_sales_adjustment,
    "commission_sale": _b_commission_sale,
    "retail_sale": _b_retail_sale,
}


def totals(l2: L2DocumentLine | L2Document) -> tuple[Decimal, Decimal]:
    """(fără TVA, TVA) pentru un document (sau un rând)."""
    lines = l2.lines if isinstance(l2, L2Document) else [l2]
    net = sum((Decimal(ln.amount) for ln in lines), ZERO)
    vat = sum((vat_of(ln.amount, ln.vat_rate) for ln in lines), ZERO)
    return money(net), money(vat)


# ───────────────────────── solduri, act de verificare, inventariere ─────────────────────────

_BALANCE_SQL = text(
    """
WITH legs AS (
  SELECT ela.ref_id AS cp, el.debit_account_id AS account_id, el.amount AS debit, 0::numeric AS credit,
         el.entry_date, COALESCE(el.currency, 'MDL') AS currency, COALESCE(el.currency_amount, 0) AS cur_amt
    FROM entry_lines el
    JOIN entry_line_analytics ela ON ela.entry_line_id = el.id AND ela.entry_date = el.entry_date
         AND ela.side = 'D' AND ela.subconto_type = 'counterparty'
   WHERE el.organization_id = :org
  UNION ALL
  SELECT ela.ref_id, el.credit_account_id, 0, el.amount, el.entry_date, COALESCE(el.currency, 'MDL'),
         -COALESCE(el.currency_amount, 0)
    FROM entry_lines el
    JOIN entry_line_analytics ela ON ela.entry_line_id = el.id AND ela.entry_date = el.entry_date
         AND ela.side = 'K' AND ela.subconto_type = 'counterparty'
   WHERE el.organization_id = :org
)
SELECT l.cp, a.code, a.name,
       COALESCE(SUM(l.debit - l.credit) FILTER (WHERE l.entry_date < :d_from), 0) AS opening,
       COALESCE(SUM(l.debit) FILTER (WHERE l.entry_date >= :d_from AND l.entry_date <= :d_to), 0) AS debit,
       COALESCE(SUM(l.credit) FILTER (WHERE l.entry_date >= :d_from AND l.entry_date <= :d_to), 0) AS credit,
       COALESCE(SUM(l.debit - l.credit) FILTER (WHERE l.entry_date <= :d_to), 0) AS closing
  FROM legs l JOIN accounts a ON a.id = l.account_id
 WHERE a.code = ANY(:codes) AND (CAST(:cp AS uuid) IS NULL OR l.cp = CAST(:cp AS uuid))
 GROUP BY l.cp, a.code, a.name
HAVING COALESCE(SUM(l.debit - l.credit) FILTER (WHERE l.entry_date <= :d_to), 0) <> 0
    OR COALESCE(SUM(l.debit + l.credit) FILTER (WHERE l.entry_date >= :d_from AND l.entry_date <= :d_to), 0) <> 0
    OR COALESCE(SUM(l.debit - l.credit) FILTER (WHERE l.entry_date < :d_from), 0) <> 0
 ORDER BY l.cp, a.code
"""
)


def settlement_codes(db: Session, org_id: uuid.UUID) -> list[str]:
    s = get_settings(db, org_id)
    return sorted({s[k] for k in SETTLEMENT_KEYS})


def balances(db: Session, org_id: uuid.UUID, d_from: date, d_to: date, counterparty_id: uuid.UUID | None = None) -> list[dict]:
    """Sold inițial / rulaje / sold final (Dt − Kt) pe contrapartidă și cont de decontare."""
    rows = db.execute(_BALANCE_SQL, {"org": org_id, "d_from": d_from, "d_to": d_to, "cp": counterparty_id,
                                     "codes": settlement_codes(db, org_id)}).all()  # fmt: skip
    names = {c.id: c for c in db.scalars(select(Counterparty).where(Counterparty.organization_id == org_id,
                                                                     Counterparty.id.in_({r.cp for r in rows})))} if rows else {}  # fmt: skip
    out = []
    for r in rows:
        cp = names.get(r.cp)
        out.append({"counterparty_id": r.cp, "counterparty": cp.name if cp else None, "idno": cp.idno if cp else None,
                    "account_code": r.code, "account_name": r.name, "opening": money(r.opening), "debit": money(r.debit),
                    "credit": money(r.credit), "closing": money(r.closing)})  # fmt: skip
    return out


def advances_report(db: Session, org_id: uuid.UUID, as_of: date) -> dict:
    """Avansuri acordate (sold debitor 224) și primite (sold creditor 523) pe contrapartidă."""
    s = get_settings(db, org_id)
    rows = balances(db, org_id, date(1900, 1, 1), as_of)
    given = [r for r in rows if r["account_code"] == s["advance_given"] and r["closing"] != 0]
    received = [{**r, "closing": -r["closing"]} for r in rows if r["account_code"] == s["advance_received"] and r["closing"] != 0]
    return {"as_of": as_of, "given": given, "received": received,
            "total_given": sum((r["closing"] for r in given), ZERO), "total_received": sum((r["closing"] for r in received), ZERO)}  # fmt: skip


def reconciliation(db: Session, org_id: uuid.UUID, counterparty_id: uuid.UUID, d_from: date, d_to: date) -> dict:
    rows = balances(db, org_id, d_from, d_to, counterparty_id)
    # semnul: pentru conturile de datorii/avansuri primite sold final creditor = datorăm noi
    net = sum((r["closing"] for r in rows), ZERO)
    return {"counterparty_id": counterparty_id, "date_from": d_from, "date_to": d_to, "lines": rows,
            "net_balance": money(net), "we_owe": money(-net) if net < 0 else ZERO, "they_owe": money(net) if net > 0 else ZERO}  # fmt: skip


def inventory(db: Session, org_id: uuid.UUID, as_of: date) -> list[dict]:
    """Toate contrapartidele cu sold net ≠ 0 la data inventarierii."""
    rows = balances(db, org_id, date(1900, 1, 1), as_of)
    by: dict[uuid.UUID, dict] = {}
    for r in rows:
        e = by.setdefault(r["counterparty_id"], {"counterparty_id": r["counterparty_id"], "counterparty": r["counterparty"],
                                                 "idno": r["idno"], "receivable": ZERO, "payable": ZERO, "accounts": []})  # fmt: skip
        e["accounts"].append({"account_code": r["account_code"], "closing": r["closing"]})
        if r["closing"] > 0:
            e["receivable"] += r["closing"]
        else:
            e["payable"] += -r["closing"]
    out = [e for e in by.values() if e["receivable"] or e["payable"]]
    return sorted(out, key=lambda e: (e["counterparty"] or ""))


def convert(amount: Decimal, rate: Decimal, to: str) -> Decimal:
    """Valută / u.c. → MDL (`to` = "mdl") sau invers."""
    if rate <= 0:
        raise PostingError("Cursul trebuie să fie pozitiv")
    return money(Decimal(amount) * rate) if to == "mdl" else money(Decimal(amount) / rate)
