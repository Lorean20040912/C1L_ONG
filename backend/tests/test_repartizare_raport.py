"""Repartizarea după raportul depus la finanțator (date fictive): salariul calculat pe alt proiect și plătit din
contul proiectului raportat se mută pe proiectul și linia din raport, împreună cu venitul; plata fără factură (avans
pe 521) devine cheltuiala proiectului; rândul fără plată în extras rămâne pe listă; reaplicarea nu dublează nimic."""

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select

from app.bank.models import BankImport, BankTransaction
from app.core.enums import DocumentType, PaymentDirection, SubcontoType
from app.documents.models import Document
from app.donor_reports.ledger_apply import apply
from app.donor_reports.models import DonorReport, DonorReportRow
from app.grants.models import BudgetLine, Grant
from app.posting.engine import AnalyticsInput, LineInput, post_document
from app.posting.models import EntryLine
from tests.conftest import make_accounts
from tests.test_bank import fmt, ong  # noqa: F401


def _doc(db, org, number, day, lines):
    doc = Document(organization_id=org.id, type=DocumentType.other, doc_number=number, doc_date=day, currency="MDL")
    db.add(doc)
    db.flush()
    post_document(db, organization_id=org.id, document_id=doc.id, user_id=None, lines=lines)
    return doc


def _paid(db, org, bank, imp, number, day, amount, debit, credit, cp=None):
    an = [AnalyticsInput(side="D", subconto_type=SubcontoType.counterparty, ref_id=cp.id)] if cp else []
    doc = _doc(db, org, number, day, [LineInput(debit_account_id=debit.id, credit_account_id=credit.id, amount=Decimal(amount),
                                                analytics=an)])  # fmt: skip
    db.add(BankTransaction(import_id=imp.id, dedup_key=f"t-{number}", tx_date=day, direction=PaymentDirection.outgoing,
                           amount=Decimal(amount), doc_number=number, purpose="Plata", document_id=doc.id))  # fmt: skip
    db.flush()
    return doc


def _sum(db, org, grant, code, side):
    from app.catalogs.models import Account

    col = EntryLine.debit_account_id if side == "D" else EntryLine.credit_account_id
    return db.scalar(select(func.coalesce(func.sum(EntryLine.amount), 0)).join(Account, Account.id == col).where(
        EntryLine.organization_id == org.id, EntryLine.grant_id == grant.id, Account.code == code)) or Decimal(0)  # fmt: skip


def test_cheltuielile_se_muta_pe_proiectul_si_linia_din_raport(db, ong):  # noqa: F811
    user, org, acc, other, supplier, donor, bank = ong
    acc |= make_accounts(db, org, "531")
    bank.grant_id = None
    g = Grant(organization_id=org.id, code="PR-02", title="Proiectul raportat", funding_type="grant", currency="MDL",
              total_amount=Decimal(50000), start_date=date(2026, 1, 1), end_date=date(2026, 12, 31), bank_account_id=bank.id)  # fmt: skip
    db.add(g)
    db.flush()
    line = BudgetLine(grant_id=g.id, code="1.1", name="Manager de proiect", planned_amount=Decimal(20000))
    db.add(line)
    db.flush()
    # 1C: salariul martie calculat pe celălalt proiect, cu venitul lui; plătit în aprilie din contul proiectului raportat
    _doc(db, org, "S-03", date(2026, 3, 31), [
        LineInput(debit_account_id=acc["716"].id, credit_account_id=acc["531"].id, amount=Decimal(1000), grant_id=other.id),
        LineInput(debit_account_id=acc["537"].id, credit_account_id=acc["616"].id, amount=Decimal(1000), grant_id=other.id)])  # fmt: skip
    imp = BankImport(organization_id=org.id, bank_account_id=bank.id, format_id=fmt(db, "MAIB", "import_statement", "txt").id)
    db.add(imp)
    db.flush()
    _paid(db, org, bank, imp, "55", date(2026, 4, 10), "1000.00", acc["531"], acc["242"])
    _paid(db, org, bank, imp, "56", date(2026, 4, 12), "500.00", acc["521"], acc["242"], cp=supplier)  # fără factură
    rep = DonorReport(organization_id=org.id, grant_id=g.id, number=1, period_start=date(2026, 3, 1), period_end=date(2026, 5, 31))
    db.add(rep)
    db.flush()
    for i, (day, doc, amount) in enumerate(((date(2026, 4, 10), "55", 1000), (date(2026, 4, 11), "56", 500),
                                            (date(2026, 4, 20), "99", 10))):  # fmt: skip
        db.add(DonorReportRow(report_id=rep.id, position=i, pay_date=day, pay_doc=doc, amount_mdl=Decimal(amount),
                              budget_line_id=line.id, description="rând"))  # fmt: skip
    db.flush()
    for _ in range(2):  # a doua aplicare reface același document
        res = apply(db, org.id, rep, user.id)
    assert [e["pay_doc"] for e in res["exceptions"]] == ["99"]
    assert {(m["kind"], m["amount"]) for m in res["moves"]} == {("move", "1000.00"), ("advance", "500.00")}
    assert db.scalar(select(func.count()).select_from(Document).where(Document.doc_number == "REP-PR-02-1")) == 1
    net = lambda grant, code: _sum(db, org, grant, code, "D") - _sum(db, org, grant, code, "K")  # noqa: E731
    assert (net(g, "716"), net(other, "716")) == (Decimal(1500), Decimal(0))
    assert (net(g, "616"), net(other, "616")) == (Decimal(-1500), Decimal(0))
    moved = db.scalars(select(EntryLine).where(EntryLine.grant_id == g.id, EntryLine.debit_account_id == acc["716"].id))
    assert {x.budget_line_id for x in moved} == {line.id}
    # soldurile 531 și 521 (partenerul) se închid; banca nu se atinge
    total = lambda code, side: db.scalar(select(func.sum(EntryLine.amount)).where(  # noqa: E731
        EntryLine.organization_id == org.id, (EntryLine.debit_account_id if side == "D" else EntryLine.credit_account_id) == acc[code].id))
    assert total("521", "D") == total("521", "K") == Decimal(500)
    assert total("531", "D") == total("531", "K")


def test_salariul_de_dupa_sfarsitul_proiectului_trece_pe_proiectul_contului_platii(db, ong):  # noqa: F811
    from app.donor_reports.ledger_apply import apply_after_end

    user, org, acc, old, supplier, donor, bank = ong
    acc |= make_accounts(db, org, "531")
    bank.grant_id = None
    old.end_date = date(2026, 2, 28)
    new = Grant(organization_id=org.id, code="PR-03", title="Proiectul nou", funding_type="grant", currency="MDL",
                total_amount=Decimal(50000), start_date=date(2026, 3, 1), end_date=date(2026, 12, 31), bank_account_id=bank.id)  # fmt: skip
    db.add(new)
    db.flush()
    # 1C: salariul aprilie lăsat pe proiectul încheiat; plătit în mai din contul proiectului nou
    _doc(db, org, "S-04", date(2026, 4, 30), [
        LineInput(debit_account_id=acc["716"].id, credit_account_id=acc["531"].id, amount=Decimal(800), grant_id=old.id),
        LineInput(debit_account_id=acc["537"].id, credit_account_id=acc["616"].id, amount=Decimal(800), grant_id=old.id)])  # fmt: skip
    imp = BankImport(organization_id=org.id, bank_account_id=bank.id, format_id=fmt(db, "MAIB", "import_statement", "txt").id)
    db.add(imp)
    db.flush()
    _paid(db, org, bank, imp, "77", date(2026, 5, 8), "800.00", acc["531"], acc["242"])
    for _ in range(2):
        res = apply_after_end(db, org.id, old, user.id)
    assert [(m["to_grant"], m["amount"]) for m in res["moves"]] == [("PR-03", "800.00")] and not res["exceptions"]
    net = lambda grant, code: _sum(db, org, grant, code, "D") - _sum(db, org, grant, code, "K")  # noqa: E731
    assert (net(new, "716"), net(old, "716"), net(new, "616"), net(old, "616")) == (800, 0, -800, 0)
