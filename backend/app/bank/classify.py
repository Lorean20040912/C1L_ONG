"""Tipul operațiunii unui rând de extras / ordin de plată, recunoscut după destinație (ca „Вид операции” din 1C).

Cele mai dese operațiuni din extrasele băncilor din Moldova: plata furnizorului, comisioanele băncii (pachet,
plăți, acceptarea cardurilor), impozitele și contribuțiile la Trezoreria de Stat (formatul /P/suma/M//IDNO/),
salariile, numerarul, încasările de la clienți și din acceptarea cardurilor (POS), dobânzile."""

import re
import unicodedata

from app.core.enums import PaymentDirection


def _plain(text: str | None) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", text)


def _has(text: str, *words: str) -> bool:
    return any(w in text for w in words)


def guess_operation(direction: PaymentDirection | str, purpose: str | None, counterparty_name: str | None = None,
                    has_grant: bool = False) -> str:
    p = _plain(purpose)
    name = _plain(counterparty_name)
    squeezed = p.replace(" ", "")  # extrasele rup cuvintele: „Impozit pe ven itul”, „asigu rare”
    outgoing = str(getattr(direction, "value", direction)) == "outgoing"
    if outgoing:
        if _has(p, "comision", "comisioane", "com.plati", "retinere taxa", "com.trans", "taxa de deservire", "deservirea contului", "abonament"):
            return "bank_fee"
        treasury = p.startswith("/p/") or _has(name, "trezoreria", "trezorerie")
        if treasury or _has(squeezed, "impozit", "asigurari", "asigurare", "cnas", "cnam", "contributi"):
            if _has(squeezed, "asigurarisociale", "contributiidea", "contributiisociale", "cnas", "asistentamedic",
                    "primedeasigu", "cnam", "medical"):
                return "social"
            return "budget"
        if _has(squeezed, "salari", "remunerar", "indemniza"):
            return "salary"
        if _has(squeezed, "ridicarenumerar", "eliberarenumerar", "numerarpentru"):
            return "cash_withdrawal"
        if _has(squeezed, "rambursareaimprumut", "rambursareimprumut", "rambursarecredit", "rambursareacredit"):
            return "loan_repay"
        return "supplier"
    if _has(squeezed, "laplataqr", "plataqr"):
        return "service_income"  # plățile cu cardul prin cod QR (MIA): bani de la persoane pentru servicii
    if _has(squeezed, "acceptareacard", "acceptarecard", "operatiunideaccep", "terminalpos", "pos-terminal"):
        return "pos_card"
    if _has(squeezed, "dobanda", "dobinda", "dobanzi", "dobinzi"):
        return "interest"
    if _has(squeezed, "depunerenumerar", "depunereanumerar", "incasarenumerar"):
        return "cash_deposit"
    if _has(squeezed, "cotizati", "cotizatie"):
        return "membership"
    if _has(squeezed, "donation", "donatie", "donatii", "sponsorizar"):
        return "donation"
    if _has(squeezed, "factur", "contdeplata", "cursdeschimb", "forex"):
        return "tranche" if has_grant else "customer"  # plata unei facturi emise / schimb valutar: nu venit direct
    if _has(squeezed, "serviciieduca", "activitatieducat", "activitatieduca", "curspregatire", "cursuri",
            "lectie", "lectii", "lectia", "oredelimb", "oredeclinb", "oradelimb", "oraderoman", "serviciisociale"):
        return "service_income"
    if _has(squeezed, "imprumut", "credit"):
        return "loan"
    if _has(squeezed, "restituire", "returnare", "rambursare", "refund", "eronat", "gresit", "erroneous"):
        return "supplier_refund"
    return "tranche" if has_grant else "customer"
