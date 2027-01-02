"""Transformarea documentelor de trezorerie în rânduri Dt/Kt.

Operațiunile standard folosesc regulile din `posting_rules` (cele existente sau cele din fix7_0001);
operațiunile „alt cont” scriu direct contul ales de contabil. Partea de bancă / casă se fixează
explicit (contul contabil al contului bancar, respectiv 241)."""

import re
import uuid
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.bank.models import BankAccount
from app.catalogs.models import Account
from app.core.enums import LineKind, SubcontoType
from app.documents.models import Document, Invoice, InvoiceLine
from app.documents.posting import _mdl, invoice_operations
from app.posting.engine import AnalyticsInput, LineInput, PostingError, post_document, unpost_document
from app.posting.models import EntryLine
from app.posting.rules import OperationInput, build_lines
from app.treasury.models import TreasuryDoc

KINDS = {
    "bank_receipt": "Încasare pe cont",
    "bank_payment": "Plată din cont",
    "cash_receipt": "Încasare în numerar",
    "cash_payment": "Plată în numerar",
    "advance_report": "Decont de avans",
    "service_act": "Act de servicii primite",
    "bank_transfer": "Transfer / conversie între conturi proprii",
}
PREFIX = {"bank_receipt": "ÎC", "bank_payment": "PC", "cash_receipt": "ÎN", "cash_payment": "PN",
          "advance_report": "DA", "service_act": "AS", "bank_transfer": "TC"}
LINE_KINDS = {"service", "material", "goods", "low_value_item"}
CASH_CODE = "241"


@dataclass(frozen=True)
class OpDef:
    label: str
    rule: tuple[str, str] | None = None  # (document_type, operation) din posting_rules
    bank: str | None = None  # "D"/"K": partea pe care stă contul bancar al organizației
    cash: str | None = None  # "D"/"K": partea pe care stă casa (241)
    needs: tuple[str, ...] = ()  # câmpuri obligatorii: bank, counterparty, person, grant, account
    analytics: tuple[str, str] | None = None  # (partea, counterparty|person)
    explicit: str | None = None  # "D"/"K": partea pe care o ocupă contul ales (operațiuni fără regulă)
    optional: tuple[str, ...] = ()  # câmpuri opționale afișate
    default_account: str | None = None  # contul propus (se poate schimba), pentru operațiunile fără regulă


OPS: dict[str, dict[str, OpDef]] = {
    "bank_receipt": {
        "tranche": OpDef("Tranșă de grant", ("grant_income", "tranche_received"), "D", needs=("bank", "grant")),
        "membership": OpDef("Cotizații de membru", ("membership_fee", "receipt"), "D", needs=("bank",)),
        "supplier_refund": OpDef("Restituire de la furnizor", ("bank_receipt", "supplier_refund"), "D",
                                 needs=("bank", "counterparty"), analytics=("K", "counterparty")),
        "cash_deposit": OpDef("Depunere numerar în cont", ("bank_receipt", "cash_deposit"), "D", needs=("bank",)),
        "customer": OpDef("Încasare de la client", ("bank_receipt", "customer_payment"), "D",
                          needs=("bank", "counterparty"), analytics=("K", "counterparty")),
        "loan": OpDef("Împrumut primit", None, "D", needs=("bank", "account"), explicit="K",
                      optional=("counterparty", "grant"), default_account="512"),
        "interest": OpDef("Dobânzi bancare încasate", None, "D", needs=("bank", "account"), explicit="K",
                          optional=("grant",), default_account="622"),
        "pos_card": OpDef("Încasări prin card (terminal POS)", None, "D", needs=("bank", "account"), explicit="K",
                          optional=("counterparty", "grant"), default_account="221"),
        "service_income": OpDef("Încasare pentru servicii prestate (fără factură)", None, "D", needs=("bank", "account"),
                                explicit="K", optional=("counterparty",), default_account="618.1"),
        "donation": OpDef("Donații / sponsorizări", None, "D", needs=("bank", "account"), explicit="K",
                          optional=("counterparty", "grant"), default_account="617.1"),
        "advance_return": OpDef("Restituire avans de la persoană", None, "D", needs=("bank", "person", "account"),
                                analytics=("K", "person"), explicit="K", default_account="226"),
        "other": OpDef("Altă operațiune (contul creditor se alege)", None, "D", needs=("bank", "account"), explicit="K",
                       optional=("counterparty", "grant")),
    },
    "bank_payment": {
        "supplier": OpDef("Plată către furnizor", ("payment_order", "supplier_payment"), "K",
                          needs=("bank", "counterparty"), analytics=("D", "counterparty")),
        "cash_withdrawal": OpDef("Ridicare numerar din cont", ("bank_payment", "cash_withdrawal"), "K", needs=("bank",)),
        "salary": OpDef("Salarii", ("bank_payment", "salary"), "K", needs=("bank",), analytics=("D", "person"),
                        optional=("person", "grant")),
        "social": OpDef("Contribuții sociale / medicale", ("bank_payment", "social"), "K", needs=("bank",),
                        optional=("grant", "account")),
        "budget": OpDef("Plăți către buget", ("bank_payment", "budget"), "K", needs=("bank",), optional=("grant", "account")),
        "grant_refund": OpDef("Restituire grant către donator", ("payment_order", "grant_refund"), "K",
                              needs=("bank", "grant")),
        "bank_fee": OpDef("Comision bancar", None, "K", needs=("bank", "account"), explicit="D", optional=("grant",),
                          default_account="713.5"),
        "customer_refund": OpDef("Returnare către cumpărător", None, "K", needs=("bank", "counterparty", "account"),
                                 analytics=("D", "counterparty"), explicit="D", default_account="221"),
        "loan_repay": OpDef("Rambursare împrumut", None, "K", needs=("bank", "account"), explicit="D",
                            optional=("counterparty",), default_account="512"),
        "loan_issue": OpDef("Împrumut acordat", None, "K", needs=("bank", "account"), explicit="D",
                            optional=("counterparty",), default_account="251"),
        "advance_issue": OpDef("Avans către persoană (virament)", None, "K", needs=("bank", "person", "account"),
                               analytics=("D", "person"), explicit="D", default_account="226"),
        "individual_payment": OpDef("Plată către persoană fizică (servicii, chirie — suma netă)", None, "K",
                                    needs=("bank", "person", "account"), analytics=("D", "person"), explicit="D",
                                    optional=("grant",), default_account="544"),
        "card_payment": OpDef("Plată prin card bancar", None, "K", needs=("bank", "account"), explicit="D",
                              optional=("counterparty", "grant")),
        "other": OpDef("Altă operațiune (contul debitor se alege)", None, "K", needs=("bank", "account"), explicit="D",
                       optional=("counterparty", "grant")),
    },
    "cash_receipt": {
        "from_bank": OpDef("Ridicare numerar din cont", ("bank_payment", "cash_withdrawal"), "K", needs=("bank",)),
        "membership": OpDef("Cotizații de membru", ("membership_fee", "receipt"), cash="D"),
        "customer": OpDef("Încasare de la client", ("bank_receipt", "customer_payment"), cash="D",
                          needs=("counterparty",), analytics=("K", "counterparty")),
        "advance_return": OpDef("Restituire avans de la persoană", None, cash="D", needs=("person", "account"),
                                analytics=("K", "person"), explicit="K"),
        "fiscal_register": OpDef("Încasări de la registrator fiscal", None, cash="D", needs=("account",), explicit="K",
                                 optional=("grant",)),
        "donation": OpDef("Donații / sponsorizări în numerar", None, cash="D", needs=("account",), explicit="K",
                          optional=("grant",)),
        "loan": OpDef("Împrumut primit", None, cash="D", needs=("account",), explicit="K",
                      optional=("counterparty",)),
        "other": OpDef("Alt cont (se alege contul creditor)", None, cash="D", needs=("account",), explicit="K",
                       optional=("counterparty", "grant")),
    },
    "cash_payment": {
        "supplier": OpDef("Plată către furnizor", ("payment_order", "supplier_payment"), cash="K",
                          needs=("counterparty",), analytics=("D", "counterparty")),
        "salary": OpDef("Salarii", ("bank_payment", "salary"), cash="K", analytics=("D", "person"),
                        optional=("person", "grant")),
        "to_bank": OpDef("Depunere numerar în cont", ("bank_receipt", "cash_deposit"), "D", needs=("bank",)),
        "advance_issue": OpDef("Avans către persoană", None, cash="K", needs=("person", "account"),
                               analytics=("D", "person"), explicit="D"),
        "individual_payment": OpDef("Plată către persoană fizică (servicii, chirie — suma netă)", None, cash="K",
                                    needs=("person", "account"), analytics=("D", "person"), explicit="D",
                                    optional=("grant",), default_account="544"),
        "budget": OpDef("Plăți către buget", ("bank_payment", "budget"), cash="K", optional=("grant",)),
        "social": OpDef("Contribuții sociale / medicale", ("bank_payment", "social"), cash="K", optional=("grant",)),
        "loan_repay": OpDef("Rambursare împrumut", None, cash="K", needs=("account",), explicit="D",
                            optional=("counterparty",)),
        "other": OpDef("Alt cont (se alege contul debitor)", None, cash="K", needs=("account",), explicit="D",
                       optional=("counterparty", "grant")),
    },
    "bank_transfer": {
        "own_accounts": OpDef("Transfer între conturi proprii", None, needs=("bank", "bank_to")),
        "conversion": OpDef("Conversie valutară (vânzare / cumpărare de valută)", None, needs=("bank", "bank_to"),
                            optional=("account",)),
    },
}
# operațiunile proprii organizațiilor necomerciale (granturi, cotizații, donații) — nu se oferă entităților comerciale
NGO_OPS = {"tranche", "membership", "grant_refund", "donation"}


def org_is_ngo(db: Session, organization_id: uuid.UUID) -> bool:
    from app.workspaces.models import Organization

    org = db.get(Organization, organization_id)
    return org is not None and str(getattr(org.entity_type, "value", org.entity_type)).startswith("ngo")


CASH_KINDS = {"cash_receipt", "cash_payment"}
LINE_DOCS = {"advance_report", "service_act"}
DOC_TYPE = {"advance_report": "receipt", "service_act": "act"}

NEED_LABELS = {"bank": "contul bancar", "bank_to": "contul bancar de destinație", "counterparty": "contrapartida", "person": "persoana", "grant": "grantul",
               "account": "contul contabil"}


@dataclass
class Row:
    line: LineInput
    ref: str
    source_ref: str


@dataclass
class _Ctx:
    db: Session
    org: uuid.UUID
    doc: Document
    td: TreasuryDoc
    _cash: uuid.UUID | None = field(default=None, repr=False)

    def account_by_code(self, code: str) -> uuid.UUID:
        acc = self.db.scalar(select(Account.id).where(Account.organization_id == self.org, Account.code == code))
        if acc is None:
            raise PostingError(f"Contul {code} lipsește din planul de conturi al organizației")
        return acc


def cash_balance(db: Session, org: uuid.UUID, on_date, exclude_document: uuid.UUID | None = None) -> Decimal:
    from app.catalogs.subaccounts import family_ids

    ids = family_ids(db, org, CASH_CODE)  # 241 cu subconturile 241.1 / 241.2
    if not ids:
        return Decimal(0)
    q = select(func.coalesce(func.sum(EntryLine.amount), 0)).where(
        EntryLine.organization_id == org, EntryLine.entry_date <= on_date
    )
    if exclude_document:
        q = q.where(EntryLine.document_id != exclude_document)
    debit = db.scalar(q.where(EntryLine.debit_account_id.in_(ids)))
    credit = db.scalar(q.where(EntryLine.credit_account_id.in_(ids)))
    return Decimal(debit) - Decimal(credit)


def cash_balance_fx(db: Session, org: uuid.UUID, on_date, currency: str, exclude_document: uuid.UUID | None = None) -> Decimal:
    """Soldul casei într-o valută străină (suma în valută a mișcărilor pe 241 cu acea valută)."""
    from app.catalogs.subaccounts import family_ids

    ids = family_ids(db, org, CASH_CODE)
    if not ids:
        return Decimal(0)

    def total(col):
        q = select(func.coalesce(func.sum(EntryLine.currency_amount), 0)).where(
            EntryLine.organization_id == org, EntryLine.entry_date <= on_date, EntryLine.currency == currency, col.in_(ids))
        if exclude_document:
            q = q.where(EntryLine.document_id != exclude_document)
        return Decimal(db.scalar(q))

    return total(EntryLine.debit_account_id) - total(EntryLine.credit_account_id)


def person_balance(db: Session, org: uuid.UUID, person_id: uuid.UUID, account_id: uuid.UUID, on_date) -> Decimal:
    """Soldul debitor al persoanei pe contul de avans (cât a primit și nu a justificat)."""
    from app.catalogs.subaccounts import family_of
    from app.posting.models import EntryLineAnalytics

    ids = family_of(db, account_id)  # 226 cu subcontul 226.1

    def total(account_col, side):
        return Decimal(
            db.scalar(
                select(func.coalesce(func.sum(EntryLine.amount), 0))
                .join(EntryLineAnalytics, (EntryLineAnalytics.entry_line_id == EntryLine.id)
                      & (EntryLineAnalytics.entry_date == EntryLine.entry_date))
                .where(EntryLine.organization_id == org, EntryLine.entry_date <= on_date, account_col.in_(ids),
                       EntryLineAnalytics.side == side, EntryLineAnalytics.subconto_type == SubcontoType.person,
                       EntryLineAnalytics.ref_id == person_id)
            )
        )

    return total(EntryLine.debit_account_id, "D") - total(EntryLine.credit_account_id, "K")


def _analytics(opdef: OpDef, doc: Document, td: TreasuryDoc) -> list[AnalyticsInput]:
    if opdef.analytics is None:
        return []
    side, what = opdef.analytics
    if what == "counterparty" and doc.counterparty_id:
        return [AnalyticsInput(side=side, subconto_type=SubcontoType.counterparty, ref_id=doc.counterparty_id)]
    if what == "person" and td.person_id:
        return [AnalyticsInput(side=side, subconto_type=SubcontoType.person, ref_id=td.person_id)]
    return []


def _members_accrued(c: _Ctx) -> bool:
    """Organizația calculează cotizațiile (Dt 234 — Kt 617) înainte de încasare."""
    from app.catalogs.subaccounts import family_ids
    from app.posting.models import EntryLine

    debit, credit = family_ids(c.db, c.org, "234"), family_ids(c.db, c.org, "617")
    return bool(debit and credit) and c.db.scalar(select(EntryLine.id).where(
        EntryLine.organization_id == c.org, EntryLine.debit_account_id.in_(debit), EntryLine.credit_account_id.in_(credit)).limit(1)) is not None  # fmt: skip


def _money_rows(c: _Ctx) -> list[Row]:
    doc, td = c.doc, c.td
    opdef = OPS[td.kind].get(td.operation or "")
    if opdef is None:
        raise PostingError("Alegeți operațiunea documentului")
    if td.operation in NGO_OPS and not org_is_ngo(c.db, c.org):
        raise PostingError(f"Operațiunea „{opdef.label}” e doar pentru organizațiile necomerciale")
    if doc.total_amount is None or doc.total_amount <= 0:
        raise PostingError("Suma documentului trebuie să fie pozitivă")
    if doc.doc_date is None:
        raise PostingError("Documentul nu are dată")
    bank = None
    if td.bank_account_id:
        bank = c.db.get(BankAccount, td.bank_account_id)
        if bank is None or bank.organization_id != c.org:
            raise PostingError("Contul bancar nu aparține organizației")
    if "bank" in opdef.needs and (bank is None or bank.account_id is None):
        raise PostingError("Alegeți contul bancar (legat de un cont contabil)")
    cash_fx = bool(opdef.cash) and "bank" not in opdef.needs and doc.currency not in (None, "MDL")
    currency = doc.currency if (bank is not None and opdef.bank) or cash_fx else None
    amount, currency_amount = _mdl(doc.total_amount, currency, td.exchange_rate)
    grant_id = td.grant_id or (bank.grant_id if bank else None)
    debit_id = credit_id = None
    if opdef.bank and bank is not None:
        if opdef.bank == "D":
            debit_id = bank.account_id
        else:
            credit_id = bank.account_id
    if opdef.cash:
        cash = c.account_by_code(CASH_CODE)
        if opdef.cash == "D":
            debit_id = cash
        else:
            credit_id = cash
    analytics = _analytics(opdef, doc, td)
    if opdef.bank and bank is not None:  # subcontoul băncii: contul bancar al organizației (ca în 1C)
        analytics.append(AnalyticsInput(side=opdef.bank, subconto_type=SubcontoType.bank_account, ref_id=bank.id))
    description = td.purpose
    fx = dict(currency=currency if currency_amount is not None else None, currency_amount=currency_amount)
    if opdef.rule and opdef.rule[1] in ("budget", "social"):
        # datoria achitată pe subcontul ei (534.2, 533.1 …): contul ales sau după destinația plății
        from app.catalogs.subaccounts import tax_subaccount

        if td.account_id:
            debit_id = td.account_id
        elif (sub := tax_subaccount(td.purpose, opdef.rule[1])) is not None:
            debit_id = c.db.scalar(select(Account.id).where(Account.organization_id == c.org, Account.code == sub))
    if td.operation == "membership" and opdef.bank == "D" and not td.account_id and not _members_accrued(c):
        # cotizațiile necalculate în prealabil (Dt 234 — Kt 617): încasarea e direct venit, ca în 1C (Dt 242 — Kt 617)
        credit_id = c.db.scalar(select(Account.id).where(Account.organization_id == c.org, Account.code == "617"))
    if opdef.rule:
        op = OperationInput(operation=opdef.rule[1], amount=amount, grant_id=grant_id, budget_line_id=td.budget_line_id,
                            description=description,
                            analytics=analytics, debit_account_id=debit_id, credit_account_id=credit_id, **fx)
        generated = build_lines(c.db, organization_id=c.org, document_type=opdef.rule[0], doc_date=doc.doc_date,
                                operations=[op])
        return [Row(g.line, f"{g.rule.id} ({g.rule.source_ref})", g.rule.source_ref) for g in generated]
    account = td.account_id
    default = opdef.default_account
    if td.operation == "service_income" and not org_is_ngo(c.db, c.org):
        default = "611.3"  # entitatea comercială: venit din prestarea serviciilor
    if td.operation == "bank_fee" and grant_id and org_is_ngo(c.db, c.org):
        default = "716.1"  # comisionul pe proiect: cheltuială cu destinație specială, acoperită de finanțare (616)
    if account is None and default:
        account = c.db.scalar(select(Account.id).where(Account.organization_id == c.org, Account.code == default))
        if account is None and "." in default:  # planul fără subcont: contul sintetic
            account = c.db.scalar(select(Account.id).where(Account.organization_id == c.org,
                                                           Account.code == default.split(".")[0]))
    if account is None:
        raise PostingError("Alegeți contul contabil al contrapartidei")
    other = c.db.get(Account, account)
    if other is None or other.organization_id != c.org:
        raise PostingError("Contul contabil nu aparține organizației")
    if opdef.explicit == "D":
        debit_id = account
    else:
        credit_id = account
    if not any(a.side == (opdef.explicit or "D") for a in analytics) and doc.counterparty_id and "counterparty" in opdef.optional:
        analytics = [*analytics, AnalyticsInput(side=opdef.explicit or "D", subconto_type=SubcontoType.counterparty,
                                                ref_id=doc.counterparty_id)]  # subconto-ul băncii rămâne
    line = LineInput(debit_account_id=debit_id, credit_account_id=credit_id, amount=amount, entry_date=doc.doc_date,
                     grant_id=grant_id, budget_line_id=td.budget_line_id, description=description, analytics=analytics, **fx)
    rows = [Row(line, "operațiune cu cont ales de contabil", "Cont ales de contabil")]
    fee = _acquiring_fee(td.purpose) if td.operation == "service_income" and opdef.bank == "D" else None
    if fee and (fee_acc := c.db.scalar(select(Account.id).where(Account.organization_id == c.org, Account.code.in_(("713.5", "713")))
                                       .order_by(Account.code.desc()).limit(1))):  # fmt: skip
        # plata QR / card: banca virează suma fără comision; venitul e suma întreagă, comisionul e cheltuială
        rows.append(Row(LineInput(debit_account_id=fee_acc, credit_account_id=credit_id, amount=fee, entry_date=doc.doc_date,
                                  description=description), "comisionul băncii reținut din încasare", "Cont ales de contabil"))  # fmt: skip
    return rows


def _acquiring_fee(purpose: str | None) -> Decimal | None:
    """Comisionul reținut de bancă, scris în destinație: „… plata QR … ( MDL 16.00 )”."""
    m = re.search(r"\(\s*MDL\s*([0-9]+(?:\.[0-9]{1,2})?)\s*\)", purpose or "")
    return Decimal(m.group(1)) if m and Decimal(m.group(1)) > 0 else None


def _line_doc_rows(c: _Ctx) -> list[Row]:
    doc, td = c.doc, c.td
    if not td.lines:
        raise PostingError("Documentul nu are rânduri")
    if doc.doc_date is None:
        raise PostingError("Documentul nu are dată")
    invoice = Invoice(
        lines=[
            InvoiceLine(description=ln.description, amount=ln.amount, quantity=ln.quantity,
                        line_kind=LineKind(ln.line_kind), account_id=ln.account_id,
                        budget_line_id=ln.budget_line_id, cost_item_id=ln.cost_item_id, put_into_use=True)
            for ln in td.lines
        ]
    )
    ops = invoice_operations(c.db, c.org, doc, invoice)
    if td.kind == "advance_report":
        if td.account_id is None or td.person_id is None:
            raise PostingError("Decontul cere persoana și contul de avans")
        for op in ops:
            if op.operation in ("expense", "stock_receipt"):
                op.credit_account_id = td.account_id
                op.analytics = [AnalyticsInput(side="K", subconto_type=SubcontoType.person, ref_id=td.person_id)]
    generated = build_lines(c.db, organization_id=c.org, document_type="invoice", doc_date=doc.doc_date, operations=ops)
    return [Row(g.line, f"{g.rule.id} ({g.rule.source_ref})", g.rule.source_ref) for g in generated]


def _transfer_rows(c: _Ctx) -> list[Row]:
    """Transfer între conturi proprii / conversie valutară: Dt contul destinație, Kt contul sursă;
    diferența de curs (dacă valorile în MDL diferă) se duce în contul ales de contabil (ONG: 537)."""
    doc, td = c.doc, c.td
    src = c.db.get(BankAccount, td.bank_account_id) if td.bank_account_id else None
    dst = c.db.get(BankAccount, td.bank_account_to_id) if td.bank_account_to_id else None
    if src is None or dst is None or src.organization_id != c.org or dst.organization_id != c.org:
        raise PostingError("Alegeți ambele conturi bancare ale organizației")
    if src.account_id is None or dst.account_id is None:
        raise PostingError("Conturile bancare trebuie legate de conturi contabile")
    if src.id == dst.id:
        raise PostingError("Contul sursă și cel de destinație trebuie să difere")
    if doc.total_amount is None or doc.total_amount <= 0 or td.amount_to is None or td.amount_to <= 0:
        raise PostingError("Indicați sumele de debitat și de creditat")
    src_mdl, src_fx = _mdl(doc.total_amount, src.currency, td.exchange_rate)
    dst_mdl, dst_fx = _mdl(td.amount_to, dst.currency, td.exchange_rate_to)
    fx = dict(currency=src.currency if src_fx is not None else (dst.currency if dst_fx is not None else None),
              currency_amount=src_fx if src_fx is not None else dst_fx)
    grant_id = td.grant_id or src.grant_id or dst.grant_id
    base = dict(entry_date=doc.doc_date, grant_id=grant_id, description=td.purpose, **fx)
    rows = [Row(LineInput(debit_account_id=dst.account_id, credit_account_id=src.account_id,
                          amount=min(src_mdl, dst_mdl), **base), "transfer între conturi proprii", "Transfer / conversie")]
    diff = dst_mdl - src_mdl
    if diff != 0:
        if td.account_id is None:
            raise PostingError("Valorile în lei diferă: alegeți contul diferențelor de curs")
        if diff > 0:  # câștig: Dt cont destinație / Kt cont diferențe
            line = LineInput(debit_account_id=dst.account_id, credit_account_id=td.account_id, amount=diff,
                             entry_date=doc.doc_date, grant_id=grant_id, description="Diferență de curs")
        else:  # pierdere: Dt cont diferențe / Kt cont sursă
            line = LineInput(debit_account_id=td.account_id, credit_account_id=src.account_id, amount=-diff,
                             entry_date=doc.doc_date, grant_id=grant_id, description="Diferență de curs")
        bank = dst if diff > 0 else src  # contul bancar atins de diferență
        if bank.currency not in (None, "MDL"):  # valuta lui (suma în valută 0), ca reevaluarea să vadă soldul în lei
            line.currency, line.currency_amount = bank.currency, Decimal(0)
        rows.append(Row(line, "diferență de curs la conversie", "Diferență de curs"))
    return rows


def build_rows(db: Session, org: uuid.UUID, doc: Document, td: TreasuryDoc) -> list[Row]:
    c = _Ctx(db, org, doc, td)
    if td.kind == "bank_transfer":
        return _transfer_rows(c)
    rows = _line_doc_rows(c) if td.kind in LINE_DOCS else _money_rows(c)
    if td.kind in CASH_KINDS:
        cash_id = c.account_by_code(CASH_CODE)
        if doc.currency not in (None, "MDL") and "bank" not in OPS[td.kind][td.operation].needs:
            spent = sum((r.line.currency_amount or Decimal(0) for r in rows if r.line.credit_account_id == cash_id), Decimal(0))
            if spent and cash_balance_fx(db, org, doc.doc_date, doc.currency, exclude_document=doc.id) < spent:
                raise PostingError(f"Soldul casei în {doc.currency} este insuficient pentru această plată")
        else:
            spent = sum((r.line.amount for r in rows if r.line.credit_account_id == cash_id), Decimal(0))
            if spent and cash_balance(db, org, doc.doc_date, exclude_document=doc.id) < spent:
                raise PostingError("Soldul casei este insuficient pentru această plată")
    return rows


def post_treasury(db: Session, org: uuid.UUID, doc: Document, td: TreasuryDoc, user_id: uuid.UUID | None):
    rows = build_rows(db, org, doc, td)
    return post_document(db, organization_id=org, document_id=doc.id, lines=[r.line for r in rows], user_id=user_id,
                         rule_refs=[r.ref for r in rows])


__all__ = ["KINDS", "OPS", "build_rows", "post_treasury", "unpost_document", "person_balance", "cash_balance",
           "cash_balance_fx"]
