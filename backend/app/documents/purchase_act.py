"""Act de achiziție a mărfurilor — formular tipizat aprobat prin Ordinul Ministerului Finanțelor nr. 130 din
30.09.2010 (structura formularului oficial, bilingv): se întocmește la cumpărarea mărfurilor de la persoane fizice."""

from decimal import Decimal
from html import escape

from app.cashfin.words import amount_words
from app.catalogs.models import Counterparty
from app.documents.models import Document, Invoice
from app.workspaces.models import Organization

CSS = (
    "body{font:11px/1.35 Arial,sans-serif;margin:12mm 12mm;color:#000}table{border-collapse:collapse;width:100%}"
    ".f td,.f th{border:1px solid #000;padding:3px 5px;vertical-align:top}.f th{font-weight:normal;font-size:10px}"
    ".r{text-align:right}.c{text-align:center}.u{display:inline-block;min-width:200px;border-bottom:1px solid #000;"
    "text-align:center}.cap{font-size:9px;color:#333}.ru{color:#444}h1{font-size:15px;margin:4px 0}"
    ".hdr{display:flex;justify-content:space-between}p{margin:5px 0}@page{size:A4;margin:8mm}@media print{button{display:none}}"
)
_MONTHS = ("ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie",
           "noiembrie", "decembrie")  # fmt: skip


def _u(x, w: int = 200) -> str:
    v = escape(str(x)) if x not in (None, "") else "&nbsp;"
    return f"<span class='u' style='min-width:{w}px'>{v}</span>"


def _m(x: Decimal) -> str:
    return f"{x:,.2f}".replace(",", " ").replace(".", ",")


def _q(x) -> str:
    if x is None:
        return ""
    s = f"{Decimal(x):,.3f}".rstrip("0").rstrip(".")
    return s.replace(",", " ").replace(".", ",")


def render(org: Organization, doc: Document, invoice: Invoice, seller: Counterparty | None, *, series: str = "",
           number: str = "", contract_no: str = "", contract_date: str = "", seller_details: str = "",
           received_by: str = "", withheld: Decimal = Decimal(0), advances: Decimal = Decimal(0),
           org_address: str | None = None) -> str:  # fmt: skip
    d = doc.doc_date
    when = f"„{d.day:02d}” {_MONTHS[d.month - 1]} {d.year}" if d else "_________________ 20___"
    total = sum((ln.amount for ln in invoice.lines), Decimal(0))
    to_pay = total - withheld - advances
    rows = "".join(
        f"<tr><td>{escape(ln.description)}</td><td class='c'>{escape(ln.unit or '')}</td><td class='r'>{_q(ln.quantity)}</td>"
        f"<td class='r'>{_m(Decimal(ln.unit_price)) if ln.unit_price is not None else ''}</td><td class='r'>{_m(ln.amount)}</td></tr>"
        for ln in invoice.lines
    )
    seller_name = seller.name if seller else ""
    body = (
        "<div class='hdr'><div></div><div class='r'>Formular tipizat <span class='ru'>/ Типовая форма</span><br>"
        "Aprobat prin Ordinul Ministerului Finanţelor al Republicii Moldova nr.130 din 30 septembrie 2010<br>"
        "<span class='ru'>Утверждена приказом Министерства Финансов Республики Молдова № 130 от 30 сентября 2010 г.</span></div></div>"
        f"<div class='hdr'><div><h1>ACT DE ACHIZIŢIE A MĂRFURILOR<br><span class='ru'>АКТ ЗАКУПКИ ТОВАРОВ</span></h1>"
        f"din <span class='ru'>/ от</span> {when}</div>"
        f"<div>Seria <span class='ru'>/ Серия</span> {_u(series, 60)} Nr. <span class='ru'>/ №</span> {_u(number, 80)}<br><br>"
        f"Primit în baza contractului <span class='ru'>/ Принято в счет договора</span><br>nr. {_u(contract_no, 60)} din "
        f"{_u(contract_date, 100)}</div></div>"
        f"<p>{_u(org.name + (', ' + org_address if org_address else ''), 600)}<br><span class='cap'>denumirea entităţii, adresa (наименование субъекта, адрес)</span></p>"
        f"<p>Cod fiscal / IDNO <span class='ru'>/ Фискальный код</span> {_u(org.idno, 140)} &nbsp; Conducătorul entităţii / "
        f"persoana împuternicită <span class='ru'>/ Руководитель субъекта</span> {_u(org.director_name, 200)}</p>"
        f"<p>Primit mărfuri <span class='ru'>/ Принял товары</span> {_u(received_by, 400)}<br>"
        "<span class='cap'>numele, prenumele (фамилия, имя)</span></p>"
        f"<p>Predat mărfuri <span class='ru'>/ Сдал товары</span> {_u(seller_name, 400)}<br>"
        "<span class='cap'>numele, prenumele (фамилия, имя)</span></p>"
        f"<p>{_u(seller_details or ((seller.idno or '') + (', ' + seller.address if seller and seller.address else '') if seller else ''), 600)}<br>"
        "<span class='cap'>cod personal / IDNP, datele buletinului de identitate, adresa (идентификационный номер / IDNP, "
        "данные удостоверения личности, адрес)</span></p>"
        "<table class='f'><tr><th>Denumirea mărfurilor<br><span class='ru'>Наименование товаров</span></th>"
        "<th>Unit. de măsură<br><span class='ru'>Единица измерения</span></th><th>Cantitate<br><span class='ru'>Количество</span></th>"
        "<th>Preţ unitar, lei<br><span class='ru'>Цена единицы, леев</span></th><th>Valoare, lei<br><span class='ru'>Стоимость, леев</span></th></tr>"
        "<tr class='c'><td>1</td><td>2</td><td>3</td><td>4</td><td>5=3×4</td></tr>"
        f"{rows}<tr><td><b>Total</b> <span class='ru'>/ Итого</span></td><td class='c'>X</td><td class='c'>X</td><td class='c'>X</td>"
        f"<td class='r'><b>{_m(total)}</b></td></tr></table>"
        f"<p>Valoarea totală <span class='ru'>/ Общая стоимость</span> {_u(amount_words(total), 560)}<br>"
        "<span class='cap'>în litere (прописью)</span></p>"
        "<p>Reţineri: <span class='ru'>/ Удержания</span></p>"
        f"<p>la buget <span class='ru'>/ в бюджет</span> {_u(amount_words(withheld) if withheld else '', 420)} "
        f"{_u(_m(withheld) if withheld else '', 100)}<br><span class='cap'>în litere (прописью) · în cifre (цифрами)</span></p>"
        f"<p>avansuri achitate <span class='ru'>/ уплаченные авансы</span> {_u(amount_words(advances) if advances else '', 400)} "
        f"{_u(_m(advances) if advances else '', 100)}</p>"
        f"<p><b>Total de plată</b> <span class='ru'>/ Общая сумма к оплате</span> {_u(amount_words(to_pay), 400)} {_u(_m(to_pay), 100)}</p>"
        "<p>Predat mărfuri <span class='ru'>/ Сдал товары</span> _________________________ <span class='cap'>semnătura (подпись)</span></p>"
        "<p>Declaraţia pe propria răspundere a persoanei fizice care a predat mărfurile.<br><span class='ru'>Декларация под "
        "собственную ответственность физического лица, передавшего товары.</span><br>Declar că mărfurile predate sînt obţinute "
        "integral pe teritoriul Republicii Moldova:<br><span class='ru'>Заявляю, что переданные товары полностью получены на "
        "территории Республики Молдова:</span></p>"
        f"<p>{_u(seller_name, 260)}<br><span class='cap'>numele, prenumele (фамилия, имя)</span></p>"
        "<p>_______________________________<br><span class='cap'>semnătura (подпись)</span></p>"
        "<p>Declaraţiile şi înscrisurile false, precum şi însuşirea averii străine se pedepseşte conform legislaţiei în vigoare."
        "<br><span class='ru'>Ложные заявления и записи, а также присвоение чужого имущества наказывается согласно "
        "действующему законодательству.</span></p>"
        "<p>Primit mărfuri <span class='ru'>/ Принял товары</span> _________________________ <span class='cap'>semnătura (подпись)</span></p>"
        "<p>Conducătorul entităţii/persoana împuternicită <span class='ru'>/ Руководитель субъекта/уполномоченное лицо</span> "
        "__________________________ <span class='cap'>semnătura (подпись)</span></p><p>L.Ş. <span class='ru'>/ М.П.</span></p>"
    )
    return (f"<!doctype html><html lang='ro'><head><meta charset='utf-8'><title>Act de achiziție {escape(number)}</title>"
            f"<style>{CSS}</style></head><body><button onclick='window.print()'>Tipărește</button>{body}</body></html>")  # fmt: skip
