"""Rândurile noi din extras se înregistrează după modelul plăților deja ținute de contabil (aduse din 1C).

În 1C multe plăți au formule puse de mână: comisionul băncii plătit din grant are două rânduri (cheltuiala și
recunoașterea venitului din finanțare), transferurile între conturile proprii, ratele împrumuturilor etc. Pentru un
rând nou se caută ultima plată adusă din 1C cu același partener sau același cont al beneficiarului (trezoreria are câte
un cont pe fiecare impozit) și în același sens; dacă există, documentul nou primește aceleași rânduri Dt/Kt, cu suma
nouă (în proporția din model), contul bancar curent în locul celui din model și același proiect, linie de buget și gen
de activitate. Fără model, documentul se înregistrează după regulile obișnuite."""

import uuid
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.bank.classify import guess_operation
from app.bank.models import BankAccount
from app.catalogs.models import Account
from app.core.crypto_bank import normalize_iban
from app.core.enums import PaymentDirection, SubcontoType
from app.documents.models import Document, PaymentOrder
from app.onec_import.models import OnecIdMap
from app.posting.engine import AnalyticsInput, LineInput, post_document
from app.posting.models import EntryLine, EntryLineAnalytics

CENT = Decimal("0.01")


def _treasury(order: PaymentOrder) -> bool:
    return "TRG" in (order.beneficiary_iban or "").upper() or (order.purpose or "").lstrip().upper().startswith("/P/")


def model_payment(db: Session, organization_id: uuid.UUID, doc: Document, order: PaymentOrder) -> Document | None:
    """Ultima plată adusă din 1C, de același fel, cu înregistrări (modelul), pe același cont bancar (formula depinde de
    sursa banilor din cont: grant, cont curent). Întâi după contul beneficiarului, apoi după partener; modelul trebuie
    să fie de același fel după destinație (un comision nu e model pentru salarii, deși ambele merg la bancă).
    Plățile la buget rămân pe reguli: în 1C toate impozitele mergeau pe același cont al trezoreriei, felul (CNAS, CNAM,
    impozit pe venit) se citește din destinație."""
    if not order.bank_account_id or _treasury(order):
        return None
    if order.beneficiary_iban:  # transfer între conturile proprii: contul corespondent e cel al celuilalt cont
        own = {normalize_iban(b.iban) for b in db.scalars(select(BankAccount).where(BankAccount.organization_id == organization_id))}
        if normalize_iban(order.beneficiary_iban) in own:
            return None
    kind = guess_operation(order.direction, order.purpose, order.beneficiary_name)
    onec = select(OnecIdMap.local_id).where(OnecIdMap.organization_id == organization_id)
    with_lines = select(EntryLine.document_id).where(EntryLine.organization_id == organization_id)
    base = (
        select(Document, PaymentOrder)
        .join(PaymentOrder, PaymentOrder.document_id == Document.id)
        .where(
            Document.organization_id == organization_id,
            Document.id != doc.id,
            PaymentOrder.direction == order.direction,
            PaymentOrder.bank_account_id == order.bank_account_id,
            Document.id.in_(onec),
            Document.id.in_(with_lines),
            Document.total_amount > 0,
        )
        .order_by(Document.doc_date.desc(), Document.doc_number.desc())
        .limit(40)
    )
    tries = []
    if order.beneficiary_iban:
        tries.append(base.where(PaymentOrder.beneficiary_iban == order.beneficiary_iban))
    if doc.counterparty_id:
        tries.append(base.where(Document.counterparty_id == doc.counterparty_id))
    for q in tries:
        for m_doc, m_order in db.execute(q):
            if guess_operation(m_order.direction, m_order.purpose, m_order.beneficiary_name) == kind:
                return m_doc
    return None


def post_like(db: Session, organization_id: uuid.UUID, doc: Document, order: PaymentOrder, user_id) -> Document | None:
    """Înregistrează `doc` după modelul găsit; întoarce modelul (None = nu există, se folosesc regulile)."""
    model = model_payment(db, organization_id, doc, order)
    if model is None:
        return None
    m_order = db.scalar(select(PaymentOrder).where(PaymentOrder.document_id == model.id))
    m_bank = db.get(BankAccount, m_order.bank_account_id) if m_order and m_order.bank_account_id else None
    bank = db.get(BankAccount, order.bank_account_id) if order.bank_account_id else None
    own = bank.account_id if bank else None
    outgoing = str(getattr(order.direction, "value", order.direction)) == PaymentDirection.outgoing.value
    codes = dict(db.execute(select(Account.id, Account.code).where(Account.organization_id == organization_id)).all())
    lines = list(db.scalars(select(EntryLine).where(EntryLine.organization_id == organization_id,
                                                    EntryLine.document_id == model.id).order_by(EntryLine.line_no)))  # fmt: skip
    if not lines:
        return None
    an = {}
    for a in db.scalars(select(EntryLineAnalytics).where(EntryLineAnalytics.entry_line_id.in_([ln.id for ln in lines]))):
        an.setdefault(a.entry_line_id, []).append(a)
    ratio = Decimal(doc.total_amount) / Decimal(model.total_amount)

    side = "K" if outgoing else "D"  # partea băncii: Kt la plată, Dt la încasare
    out = []
    for ln in lines:
        bank_acc = ln.credit_account_id if outgoing else ln.debit_account_id
        is_bank = bool(own) and (codes.get(bank_acc) or "").startswith("24")
        refs = []
        for a in an.get(ln.id, []):
            ref = a.ref_id
            if a.subconto_type == SubcontoType.bank_account and (a.side == side and is_bank):
                continue  # pus mai jos: contul bancar curent
            if a.subconto_type == SubcontoType.bank_account and m_bank and ref == m_bank.id and bank:
                ref = bank.id
            elif a.subconto_type == SubcontoType.counterparty and ref == model.counterparty_id:
                # partenerul plății (furnizorul) devine al plății noi; altul (finanțatorul pe 537) rămâne
                if not doc.counterparty_id:
                    continue
                ref = doc.counterparty_id
            elif a.subconto_type == SubcontoType.person:
                continue  # persoana din model nu e a plății noi (salariile se sting pe persoane la borderou)
            refs.append(AnalyticsInput(side=a.side, subconto_type=a.subconto_type, ref_id=ref))
        if is_bank:
            refs.append(AnalyticsInput(side=side, subconto_type=SubcontoType.bank_account, ref_id=bank.id))
        out.append(LineInput(
            debit_account_id=own if is_bank and not outgoing else ln.debit_account_id,
            credit_account_id=own if is_bank and outgoing else ln.credit_account_id,
            amount=(Decimal(ln.amount) * ratio).quantize(CENT, ROUND_HALF_UP),
            entry_date=doc.doc_date, currency=ln.currency, department_id=ln.department_id, grant_id=ln.grant_id,
            budget_line_id=ln.budget_line_id, cost_item_id=ln.cost_item_id, activity_type=ln.activity_type,
            activity_kind_id=ln.activity_kind_id, is_non_statutory=bool(ln.is_non_statutory),
            description=(order.purpose or ln.description or "")[:500] or None, analytics=refs,
        ))  # fmt: skip
    post_document(db, organization_id=organization_id, document_id=doc.id, lines=out, user_id=user_id,
                  rule_refs=[f"după plata din 1C nr. {model.doc_number} din {model.doc_date:%d.%m.%Y}"])  # fmt: skip
    return model


def post_own_transfer(db: Session, organization_id: uuid.UUID, doc: Document, order: PaymentOrder, other: BankAccount,
                      user_id) -> None:  # fmt: skip
    """Transfer între conturile proprii: un singur document pentru ambele extrase, Dt contul care primește — Kt contul
    care plătește, cu subconto-ul fiecărui cont bancar (rândul din extrasul celuilalt cont se leagă de același document)."""
    bank = db.get(BankAccount, order.bank_account_id)
    if bank is None or not bank.account_id or not other.account_id:
        from app.posting.engine import PostingError

        raise PostingError("Alegeți contul contabil al contrapartidei")
    outgoing = str(getattr(order.direction, "value", order.direction)) == PaymentDirection.outgoing.value
    src, dst = (bank, other) if outgoing else (other, bank)
    if (src.currency or "MDL") != (dst.currency or "MDL"):
        _post_fx_transfer(db, organization_id, doc, src, dst, user_id)
        return
    line = LineInput(debit_account_id=dst.account_id, credit_account_id=src.account_id, amount=Decimal(doc.total_amount),
                     entry_date=doc.doc_date, description=(order.purpose or "Transfer între conturi proprii")[:500],
                     analytics=[AnalyticsInput(side="D", subconto_type=SubcontoType.bank_account, ref_id=dst.id),
                                AnalyticsInput(side="K", subconto_type=SubcontoType.bank_account, ref_id=src.id)])  # fmt: skip
    post_document(db, organization_id=organization_id, document_id=doc.id, lines=[line], user_id=user_id,
                  rule_refs=["transfer între conturi proprii"])  # fmt: skip


def _book_value(db: Session, fx: BankAccount, foreign: Decimal, on_date) -> Decimal | None:
    """Valoarea în lei a valutei vândute, la cursul cu care a intrat: ultima încasare cu aceeași sumă pe contul în
    valută, din aceeași lună, până la data vânzării. Altfel None: se ia suma în lei a conversiei."""
    from app.bank.models import BankImport, BankTransaction

    start = on_date.replace(day=1)
    for tx in db.scalars(select(BankTransaction).join(BankImport, BankImport.id == BankTransaction.import_id).where(
            BankImport.bank_account_id == fx.id, BankTransaction.tx_date.between(start, on_date),
            BankTransaction.direction == PaymentDirection.incoming, BankTransaction.amount == foreign,
            BankTransaction.document_id.is_not(None)).order_by(BankTransaction.tx_date.desc())):  # fmt: skip
        mdl = db.scalar(select(func.sum(EntryLine.amount)).where(EntryLine.document_id == tx.document_id,
                                                                 EntryLine.debit_account_id == fx.account_id))  # fmt: skip
        if mdl:
            return Decimal(mdl)
    return None


def _post_fx_transfer(db: Session, organization_id: uuid.UUID, doc: Document, src: BankAccount, dst: BankAccount,
                      user_id) -> None:  # fmt: skip
    """Schimb valutar între conturile proprii (vânzarea valutei în contul în lei sau invers), la cursul conversiei
    (al finanțatorului / băncii), nu la cursul BNM: valuta iese la valoarea cu care a intrat, contul în lei cu suma
    primită / plătită efectiv; o diferență rămasă: 612.7 (favorabilă) / 714.7 (nefavorabilă). Sumele vin din
    rândurile ambelor extrase legate de document."""
    from app.bank.models import BankImport, BankTransaction
    from app.posting.engine import PostingError

    amounts = {imp_bank: tx.amount for tx, imp_bank in db.execute(
        select(BankTransaction, BankImport.bank_account_id).join(BankImport, BankImport.id == BankTransaction.import_id)
        .where(BankTransaction.document_id == doc.id))}  # fmt: skip
    if src.id not in amounts or dst.id not in amounts:
        raise PostingError("Schimb valutar: lipsește rândul din extrasul celuilalt cont (importați ambele extrase)")
    fx, lei = (src, dst) if (src.currency or "MDL") != "MDL" else (dst, src)
    if (lei.currency or "MDL") != "MDL":
        raise PostingError("Schimbul între două valute străine se înregistrează manual")
    foreign, mdl = Decimal(amounts[fx.id]), Decimal(amounts[lei.id])
    # cursul finanțatorului / al băncii la conversie (lei / valută), nu cursul BNM: valuta iese din cont la cursul cu
    # care a intrat în aceeași zi, deci fără diferență de curs; diferența apare doar dacă valuta a stat la alt curs
    rate = (mdl / foreign).quantize(Decimal("0.0001"), ROUND_HALF_UP) if foreign else Decimal(0)
    book = _book_value(db, fx, foreign, doc.doc_date) or mdl
    codes = {a.code: a.id for a in db.scalars(select(Account).where(Account.organization_id == organization_id,
                                                                    Account.code.in_(("612.7", "612", "714.7", "714"))))}  # fmt: skip
    gain, loss = codes.get("612.7") or codes.get("612"), codes.get("714.7") or codes.get("714")
    an = lambda side, b: AnalyticsInput(side=side, subconto_type=SubcontoType.bank_account, ref_id=b.id)  # noqa: E731
    text = (f"Schimb valutar {foreign} {fx.currency} la cursul {rate}")[:500]
    lines = []
    selling = src.id == fx.id  # valuta iese din contul în valută, intră lei
    main = min(book, mdl)
    if selling:
        lines.append(LineInput(debit_account_id=lei.account_id, credit_account_id=fx.account_id, amount=main, entry_date=doc.doc_date,
                               currency=fx.currency, currency_amount=foreign, description=text, analytics=[an("D", lei), an("K", fx)]))  # fmt: skip
        if mdl > book and gain:
            lines.append(LineInput(debit_account_id=lei.account_id, credit_account_id=gain, amount=mdl - book, entry_date=doc.doc_date,
                                   description="Diferența favorabilă de curs la vânzarea valutei", analytics=[an("D", lei)]))  # fmt: skip
        elif book > mdl and loss:
            lines.append(LineInput(debit_account_id=loss, credit_account_id=fx.account_id, amount=book - mdl, entry_date=doc.doc_date,
                                   currency=fx.currency, currency_amount=Decimal(0), description="Diferența nefavorabilă de curs la vânzarea valutei",
                                   analytics=[an("K", fx)]))  # fmt: skip
    else:  # cumpărarea valutei: lei ies, valuta intră la cursul BNM
        lines.append(LineInput(debit_account_id=fx.account_id, credit_account_id=lei.account_id, amount=main, entry_date=doc.doc_date,
                               currency=fx.currency, currency_amount=foreign, description=text, analytics=[an("D", fx), an("K", lei)]))  # fmt: skip
        if mdl > book and loss:
            lines.append(LineInput(debit_account_id=loss, credit_account_id=lei.account_id, amount=mdl - book, entry_date=doc.doc_date,
                                   description="Diferența nefavorabilă de curs la cumpărarea valutei", analytics=[an("K", lei)]))  # fmt: skip
        elif book > mdl and gain:
            lines.append(LineInput(debit_account_id=fx.account_id, credit_account_id=gain, amount=book - mdl, entry_date=doc.doc_date,
                                   currency=fx.currency, currency_amount=Decimal(0), description="Diferența favorabilă de curs la cumpărarea valutei",
                                   analytics=[an("D", fx)]))  # fmt: skip
    if (book != mdl) and len(lines) == 1:
        raise PostingError("Lipsesc conturile 612.7 / 714.7 pentru diferența de curs")
    post_document(db, organization_id=organization_id, document_id=doc.id, lines=lines, user_id=user_id,
                  rule_refs=["schimb valutar între conturi proprii (cursul conversiei; diferența 612.7 / 714.7)"])  # fmt: skip
