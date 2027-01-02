"""Cititorul exporturilor 1C în mai multe formate: XML propriu (`<Export>`), XML de obiecte 1C
(`CatalogObject.*`, `ChartOfAccountsObject.*`), CSV și Excel (.xlsx).

Toate duc la același `ParsedExport` (vezi `service.py`). Rândurile greșite din CSV / Excel / XML 1C
nu opresc citirea: se adună în `ParsedExport.errors` (raportul de erori), iar utilizatorul decide dacă
importă doar rândurile valide. Fără GUID în fișier (CSV / Excel), GUID-ul se derivă determinist din
cheia obiectului (IDNO sau denumire), deci reimportul regăsește aceleași obiecte."""

import csv
import io
import re
import unicodedata
import uuid
import xml.etree.ElementTree as ET
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from app.core.enums import AccountKind
from app.onec_import.service import (
    CENT,
    AccountRow,
    ArticleRow,
    AssetRow,
    BalanceRow,
    CounterpartyRow,
    DocumentRow,
    ImportFormatError,
    ItemRow,
    ParsedExport,
    PersonRow,
    parse_export,
    parse_xml,
)

NAMESPACE = uuid.UUID("6f1c0a52-0f4e-4c1b-9a53-0d1c1c1c1c1c")  # spațiul GUID-urilor derivate
BINARY_EXT = (".dt", ".cf", ".cfu", ".epf", ".erf")

# sinonime de antet (fără diacritice, litere mici): română, rusă, engleză
_ALIASES: dict[str, set[str]] = {
    "code": {"cod", "code", "cont", "cont contabil", "cod cont", "account code", "код", "счет", "счёт"},
    "name": {"denumire", "name", "nume", "denumirea", "наименование", "название", "description", "descriere"},
    "kind": {"tip", "kind", "tip cont", "вид", "type"},
    "currency": {"valuta", "valutar", "currency", "валютный", "валюта"},
    "idno": {"idno", "idnp", "cod fiscal", "cf", "inn", "инн", "код фискальный", "фискальный код", "фиск код", "fiscal code",
             "персональный код", "идно", "идноп", "идн"},
    "vat_code": {"cod tva", "vat code", "vat", "кпп", "cod tva md"},
    "address": {"adresa", "address", "адрес"},
    "guid": {"guid", "ref", "ссылка", "uuid", "id 1c"},
    "account": {"cont", "cont contabil", "account", "счет", "счёт", "cod cont"},
    "debit": {"debit", "dt", "дебет", "sold debit", "sold debitor", "debitor"},
    "credit": {"credit", "kt", "кредит", "sold credit", "sold creditor", "creditor"},
    "counterparty": {"contrapartida", "contrapartid", "furnizor", "client", "counterparty", "контрагент"},
    "counterparty_idno": {"idno contrapartida", "idno furnizor", "idno client", "counterparty idno", "инн контрагента"},
    "number": {"numar", "nr", "number", "номер", "nr document", "numar document"},
    "series": {"serie", "series", "серия"},
    "date": {"data", "date", "дата", "data document"},
    "amount": {"suma", "amount", "сумма", "total", "valoare"},
    "description": {"continut", "content", "содержание", "explicatie", "explicatii"},
    # nomenclator / stocuri
    "unit": {"um", "u m", "unitate", "unitate de masura", "unit", "ед", "ед изм", "единица", "единица измерения"},
    "quantity": {"cantitate", "cant", "cantitatea", "quantity", "qty", "количество", "кол во", "stoc", "sold cantitate"},
    # angajați
    "full_name": {"nume prenume", "numele prenumele", "nume si prenume", "numele", "angajat", "salariat", "фио",
                  "сотрудник", "full name", "persoana"},
    "tab_number": {"nr tabelar", "numar tabelar", "numarul tabelar", "tabel nr", "tabelar", "табельный номер", "таб номер"},
    "birth_date": {"data nasterii", "nascut", "дата рождения", "birth date"},
    "gender": {"sex", "gen", "пол", "gender"},
    # mijloace fixe
    "inventory_no": {"nr inventar", "numar inventar", "numar de inventar", "nr de inventar", "inventar",
                     "инвентарный номер", "инв номер", "inventory no"},
    "initial_cost": {"valoare initiala", "valoarea initiala", "cost initial", "valoare de intrare", "valoarea de intrare",
                     "первоначальная стоимость", "initial cost"},
    "accumulated": {"amortizare", "amortizare acumulata", "amortizarea acumulata", "uzura", "uzura acumulata",
                    "амортизация", "накопленная амортизация", "износ"},
    "commissioning_date": {"data punerii in functiune", "data darii in exploatare", "data exploatarii", "pus in functiune",
                           "дата ввода в эксплуатацию", "дата ввода"},
    "useful_life": {"durata de utilizare", "durata utila", "termen util", "durata luni", "durata de functionare",
                    "срок полезного использования", "срок использования", "luni"},
    "depreciation_account": {"cont amortizare", "contul amortizarii", "счет амортизации"},
    "con5": {"articol 5-con", "5-con", "con5", "articol 5con", "con5 article"},
    "section": {"sectiune", "section", "tabel", "obiect"},
}
_KIND_WORDS = {
    "active": AccountKind.active, "a": AccountKind.active, "activ": AccountKind.active, "а": AccountKind.active,
    "passive": AccountKind.passive, "p": AccountKind.passive, "pasiv": AccountKind.passive, "п": AccountKind.passive,
    "active_passive": AccountKind.active_passive, "ap": AccountKind.active_passive, "ап": AccountKind.active_passive,
    "activ-pasiv": AccountKind.active_passive, "activ pasiv": AccountKind.active_passive,
}  # fmt: skip


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text or "")).lower().strip()
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[\s_\-.]+", " ", text).strip()


def derived_guid(kind: str, key: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{kind}|{_norm(key)}")


def _field(header: str) -> str | None:
    n = _norm(header)
    for field, names in _ALIASES.items():
        if n in {_norm(x) for x in names}:
            return field
    return None


def _decode(content: bytes) -> str:
    for enc in ("utf-8-sig", "cp1251", "cp1250"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ImportFormatError("Codificarea fișierului nu poate fi citită (folosiți UTF-8)")


def _amount(value, where: str) -> Decimal:
    if value is None or value == "":
        return Decimal(0)
    if isinstance(value, int | float | Decimal):
        amount = Decimal(str(value))
    else:
        clean = re.sub(r"[\s ]", "", str(value))
        if "," in clean and "." in clean:  # 1.234,50 → 1234.50
            clean = clean.replace(".", "").replace(",", ".") if clean.rfind(",") > clean.rfind(".") else clean.replace(",", "")
        clean = clean.replace(",", ".") or "0"
        try:
            amount = Decimal(clean)
        except InvalidOperation:
            raise ImportFormatError(f"{where}: sumă invalidă „{value}”") from None
    if not amount.is_finite() or amount != amount.quantize(CENT):
        raise ImportFormatError(f"{where}: suma trebuie să aibă cel mult 2 zecimale („{value}”)")
    return amount


def _day(value, where: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%dT%H:%M:%S", "%d.%m.%y"):
        try:
            return datetime.strptime(text[:19] if "T" in fmt else text, fmt).date()
        except ValueError:
            continue
    raise ImportFormatError(f"{where}: data „{value}” nu e în format AAAA-LL-ZZ sau ZZ.LL.AAAA")


# ───────────── tabele (CSV / Excel) ─────────────


REGISTER_HINTS = (("mijloac", "assets"), ("active fixe", "assets"), ("основн", "assets"), ("angaj", "persons"),
                  ("personal", "persons"), ("salariat", "persons"), ("persoan", "persons"), ("сотрудн", "persons"),
                  ("физическ", "persons"), ("nomenclat", "items"), ("номенклат", "items"), ("stoc", "items"),
                  ("marfur", "items"), ("materiale", "items"), ("остатк", "items"))  # fmt: skip


def _kind_of_table(fields: set[str], hint: str) -> str | None:
    hint = _norm(hint)
    for word, kind in REGISTER_HINTS:
        if word in hint:
            return kind
    if fields & {"inventory_no", "initial_cost", "accumulated", "commissioning_date"}:
        return "assets"
    if fields & {"tab_number", "birth_date", "full_name"}:
        return "persons"
    if "quantity" in fields or ("unit" in fields and "name" in fields):
        return "items"
    for word, kind in (("contrapart", "counterparties"), ("furniz", "counterparties"), ("client", "counterparties"),
                       ("control", "control"), ("sold", "balances"), ("articol", "articles"),
                       ("document", "documents"), ("factur", "documents"), ("conturi", "accounts"), ("plan", "accounts")):  # fmt: skip
        if word in hint and not (kind == "accounts" and "debit" in fields):
            return kind
    if {"account", "debit"} <= fields or {"account", "credit"} <= fields or ({"code", "debit"} <= fields):
        return "balances"
    if {"number", "date", "amount"} <= fields:
        return "documents"
    if "idno" in fields:
        return "counterparties"
    if "con5" in fields:
        return "articles"
    if {"code", "name"} <= fields:
        return "accounts"
    if fields == {"name"}:
        return "articles"
    return None


def _sheet_rows(rows: list[list], hint: str, out: ParsedExport) -> None:
    rows = [r for r in rows if any(str(c).strip() for c in r if c is not None)]
    if not rows:
        return
    header = [_field(str(h)) for h in rows[0]]
    fields = {h for h in header if h}
    kind = _kind_of_table(fields, hint)
    if kind in ("items", "assets"):  # aici „cod” e codul bunului, iar „cont” e contul contabil
        header = ["account" if _norm(str(raw)).startswith(("cont", "счет", "счёт", "account")) and h != "depreciation_account" else h
                  for raw, h in zip(rows[0], header, strict=False)]  # fmt: skip
    if kind == "counterparties" and any(_norm(str(raw)) == "idnp" for raw in rows[0]):
        kind = "persons"  # IDNP = persoană fizică
    if kind == "persons":
        header = ["full_name" if h == "name" else h for h in header]
    if kind is None:
        out.errors.append(f"{hint or 'tabel'}: antet necunoscut ({', '.join(str(h) for h in rows[0])}) — foaia/secțiunea a fost ignorată")
        return
    for i, raw in enumerate(rows[1:], start=2):
        rec = {}
        for h, cell in zip(header, raw, strict=False):
            if h and h not in rec:
                rec[h] = cell if not isinstance(cell, str) else cell.strip()
        where = f"{hint or kind}, rândul {i}"
        try:
            _add_record(kind, rec, where, out)
        except ImportFormatError as exc:
            out.errors.append(str(exc))


def _text(rec: dict, key: str) -> str:
    v = rec.get(key)
    return "" if v is None else str(v).strip()


def _add_record(kind: str, rec: dict, where: str, out: ParsedExport) -> None:
    if kind == "accounts":
        code = _text(rec, "code")
        if not code or len(code) > 10:
            raise ImportFormatError(f"{where}: cod de cont invalid „{code}” (1–10 caractere)")
        k = _KIND_WORDS.get(_norm(_text(rec, "kind")), AccountKind.active_passive)
        out.accounts.append(AccountRow(code, _text(rec, "name") or code, k, _norm(_text(rec, "currency")) in ("da", "true", "1", "yes", "x")))
    elif kind == "counterparties":
        name, idno = _text(rec, "name"), re.sub(r"\D", "", _text(rec, "idno")) or None
        if not name:
            raise ImportFormatError(f"{where}: lipsește denumirea")
        if idno and len(idno) != 13:
            raise ImportFormatError(f"{where}: IDNO „{idno}” trebuie să aibă 13 cifre")
        guid = _text(rec, "guid")
        try:
            g = uuid.UUID(guid) if guid else derived_guid("cp", idno or name)
        except ValueError:
            raise ImportFormatError(f"{where}: GUID invalid „{guid}”") from None
        out.counterparties.append(CounterpartyRow(g, name, idno, _text(rec, "vat_code") or None, _text(rec, "address") or None))
    elif kind in ("balances", "control"):
        code = _text(rec, "account") or _text(rec, "code")
        if not code:
            raise ImportFormatError(f"{where}: lipsește contul")
        net = _amount(rec.get("debit"), where) - _amount(rec.get("credit"), where)
        cp_key = _text(rec, "counterparty_idno") or _text(rec, "idno") or _text(rec, "counterparty")
        cp = derived_guid("cp", re.sub(r"\D", "", cp_key) if re.fullmatch(r"[\d\s]{13,}", cp_key) else cp_key) if cp_key else None
        row = BalanceRow(code, max(net, Decimal(0)), max(-net, Decimal(0)), cp)
        (out.control if kind == "control" else out.balances).append(row)
        if rec.get("date") and not (out.control_date if kind == "control" else out.balance_date):
            d = _day(rec["date"], where)
            if kind == "control":
                out.control_date = d
            else:
                out.balance_date = d
    elif kind == "articles":
        name = _text(rec, "name")
        if not name:
            raise ImportFormatError(f"{where}: lipsește denumirea articolului")
        out.articles.append(ArticleRow(name, _text(rec, "con5") or None))
    elif kind == "items":
        name = _text(rec, "name")
        if not name:
            raise ImportFormatError(f"{where}: lipsește denumirea bunului")
        qty = _quantity(rec.get("quantity"), where)
        amount = _amount(rec.get("amount"), where) if rec.get("amount") not in (None, "") else None
        if amount and amount < 0 or qty is not None and qty < 0:
            raise ImportFormatError(f"{where}: stocul nu poate fi negativ")
        out.items.append(ItemRow(_text(rec, "code") or None, name, _text(rec, "unit") or "buc", _text(rec, "account") or None,
                                 _text(rec, "kind") or None, qty, amount))  # fmt: skip
        _balance_date(rec, where, out)
    elif kind == "persons":
        name = _text(rec, "full_name") or _text(rec, "name")
        idnp = re.sub(r"\D", "", _text(rec, "idno"))
        if not name:
            raise ImportFormatError(f"{where}: lipsește numele")
        if len(idnp) != 13:
            raise ImportFormatError(f"{where}: IDNP „{idnp}” trebuie să aibă 13 cifre")
        g = _norm(_text(rec, "gender"))[:1]
        gender = "F" if g in ("f", "ж") else "M" if g in ("m", "b", "м") else None
        born = _day(rec["birth_date"], where) if rec.get("birth_date") else None
        out.persons.append(PersonRow(name, idnp, _text(rec, "tab_number") or None, born, gender))
    elif kind == "assets":
        inv, name = _text(rec, "inventory_no") or _text(rec, "code"), _text(rec, "name")
        if not inv or not name:
            raise ImportFormatError(f"{where}: lipsește numărul de inventar sau denumirea")
        cost, acc = _amount(rec.get("initial_cost") or rec.get("amount"), where), _amount(rec.get("accumulated"), where)
        if cost < 0 or acc < 0 or acc > cost:
            raise ImportFormatError(f"{where}: amortizarea ({acc}) nu poate depăși valoarea de intrare ({cost})")
        life = _text(rec, "useful_life")
        months = int(Decimal(life.replace(",", "."))) if re.fullmatch(r"\d+([.,]\d+)?", life) else None
        started = _day(rec["commissioning_date"], where) if rec.get("commissioning_date") else None
        out.assets.append(AssetRow(inv, name, cost, acc, started, months, _text(rec, "account") or None,
                                   _text(rec, "depreciation_account") or None))  # fmt: skip
        _balance_date(rec, where, out)
    elif kind == "documents":
        number = _text(rec, "number")
        if not number:
            raise ImportFormatError(f"{where}: lipsește numărul documentului")
        cp_key = _text(rec, "counterparty_idno") or _text(rec, "idno") or _text(rec, "counterparty") or _text(rec, "name")
        if not cp_key:
            raise ImportFormatError(f"{where}: lipsește contrapartida")
        digits = re.sub(r"\D", "", cp_key)
        cp_name = _text(rec, "counterparty") or _text(rec, "name")
        cp_guid = derived_guid("cp", digits if len(digits) == 13 else cp_key)
        amount = _amount(rec.get("amount"), where)
        if amount <= 0:
            raise ImportFormatError(f"{where}: suma documentului trebuie să fie pozitivă")
        d = _day(rec.get("date"), where)
        out.documents.append(DocumentRow(number, _text(rec, "series") or None, d, cp_guid, cp_name or cp_key,
                                         digits if len(digits) == 13 else None, amount, _text(rec, "description") or None,
                                         _text(rec, "guid") or None))  # fmt: skip


def _quantity(value, where: str) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        q = Decimal(str(value).replace(" ", "").replace("\u00a0", "").replace(",", "."))
    except InvalidOperation:
        raise ImportFormatError(f"{where}: cantitate invalidă „{value}”") from None
    return q.quantize(Decimal("0.001"))


def _balance_date(rec: dict, where: str, out: ParsedExport) -> None:
    if rec.get("date") and not out.balance_date:
        out.balance_date = _day(rec["date"], where)


def parse_csv(text: str, out: ParsedExport) -> None:
    sample = text[:4096]
    try:
        delim = csv.Sniffer().sniff(sample, delimiters=";,\t|").delimiter
    except csv.Error:
        delim = ";"
    rows = [list(r) for r in csv.reader(io.StringIO(text), delimiter=delim)]
    # CSV cu secțiuni: un rând „[conturi]” / „#solduri” sau coloana „sectiune” împart fișierul
    blocks: list[tuple[str, list[list]]] = []
    current_hint, current = "", []
    for r in rows:
        first = (r[0] if r else "").strip()
        if first.startswith(("[", "#")) and len([c for c in r if c.strip()]) <= 1:
            if current:
                blocks.append((current_hint, current))
            current_hint, current = first.strip("[]# "), []
        else:
            current.append(r)
    blocks.append((current_hint, current))
    for hint, block in blocks:
        _sheet_rows(block, hint, out)


def parse_xlsx(content: bytes, out: ParsedExport) -> None:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:
        raise ImportFormatError("Fișierul Excel nu poate fi citit (folosiți .xlsx)") from None
    for ws in wb.worksheets:
        _sheet_rows([list(r) for r in ws.iter_rows(values_only=True)], ws.title, out)


# ───────────── XML de obiecte 1C ─────────────


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(node: ET.Element, *names: str) -> str:
    wanted = {_norm(n) for n in names}
    for ch in node:
        if _norm(_local(ch.tag)) in wanted and (ch.text or "").strip():
            return ch.text.strip()
    return ""


def _is_ref(value: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", value or ""))


def parse_onec_objects(root: ET.Element, out: ParsedExport) -> None:
    """XML cu obiecte 1C: `CatalogObject.Контрагенты`, `ChartOfAccountsObject.*`, `DocumentObject.*`, `CatalogObject.Статьи*`."""
    found = False
    for node in root.iter():
        tag = _local(node.tag)
        if "." not in tag:
            continue
        kind, _, typ = tag.partition(".")
        typ_n = _norm(typ)
        where = f"{tag} „{_child_text(node, 'Code', 'Код', 'Number', 'Номер') or '?'}”"
        try:
            if kind == "ChartOfAccountsObject":
                found = True
                _add_record("accounts", {"code": _child_text(node, "Code", "Код"), "name": _child_text(node, "Description", "Наименование"),
                                         "kind": _child_text(node, "Type", "Вид"), "currency": _child_text(node, "Currency", "Валютный")},
                            where, out)  # fmt: skip
            elif kind == "CatalogObject" and re.search(r"контраг|counterpart|furnizor|client", typ_n):
                found = True
                ref = _child_text(node, "Ref", "Ссылка")
                rec = {"name": _child_text(node, "Description", "Наименование"), "idno": _child_text(node, "ИНН", "IDNO", "КодФискальный", "CodFiscal"),
                       "vat_code": _child_text(node, "КПП", "CodTVA"), "address": _child_text(node, "Адрес", "Address"), "guid": ref}  # fmt: skip
                _add_record("counterparties", rec, where, out)
            elif kind == "CatalogObject" and re.search(r"nomenclat|номенклатур", typ_n):
                found = True
                _add_record("items", {"code": _child_text(node, "Code", "Код"), "name": _child_text(node, "Description", "Наименование"),
                                      "unit": _child_text(node, "ЕдиницаИзмерения", "Unit") if not _is_ref(_child_text(node, "ЕдиницаИзмерения")) else ""},
                            where, out)  # fmt: skip
            elif kind == "CatalogObject" and re.search(r"физическ|сотрудник|angaj|persoan|персонал", typ_n):
                found = True
                _add_record("persons", {"full_name": _child_text(node, "Description", "Наименование"),
                                        "idno": _child_text(node, "IDNP", "ИДНП", "КодФискальный", "ИНН", "ПерсональныйКод"),
                                        "tab_number": _child_text(node, "ТабельныйНомер", "Code", "Код"),
                                        "birth_date": _child_text(node, "ДатаРождения", "BirthDate"), "gender": _child_text(node, "Пол", "Gender")},
                            where, out)  # fmt: skip
            elif kind == "CatalogObject" and re.search(r"основн|mijloac", typ_n):
                found = True
                _add_record("assets", {"inventory_no": _child_text(node, "ИнвентарныйНомер", "Code", "Код"),
                                       "name": _child_text(node, "Description", "Наименование")}, where, out)  # fmt: skip
            elif kind == "CatalogObject" and re.search(r"стать|articol", typ_n):
                found = True
                _add_record("articles", {"name": _child_text(node, "Description", "Наименование"), "con5": _child_text(node, "Code", "Код")}, where, out)
            elif kind == "DocumentObject" and re.search(r"поступлен|factur|intrare|invoice", typ_n):
                found = True
                cp = _child_text(node, "Контрагент", "Counterparty")
                _add_record("documents", {"number": _child_text(node, "Number", "Номер"), "date": _child_text(node, "Date", "Дата"),
                                          "counterparty": cp, "counterparty_idno": _child_text(node, "ИНН", "IDNO"),
                                          "amount": _child_text(node, "СуммаДокумента", "Amount", "Suma"), "guid": _child_text(node, "Ref", "Ссылка")},
                            where, out)  # fmt: skip
        except ImportFormatError as exc:
            out.errors.append(str(exc))
    if not found:
        raise ImportFormatError("XML necunoscut: nu conține <Export> și nici obiecte 1C (CatalogObject.*, ChartOfAccountsObject.*, DocumentObject.*)")


# ───────────── intrarea comună ─────────────


def parse_file(filename: str, content: bytes) -> ParsedExport:
    """Alege cititorul după extensie / conținut. `.dt` / `.1CD` sunt binare: nu se pot citi direct."""
    name = (filename or "").lower()
    if name.endswith(BINARY_EXT) or content[:4] == b"\x1c\x00\x00\x00" or content[:4] == b"\xff\xff\xff\x7f":
        raise ImportFormatError(
            "Copia .dt din Configurator nu poate fi citită (format închis 1C). Faceți copia de rezervă din 1C "
            "(Администрирование → Обслуживание → Создание резервной копии, arhivă .zip) și încărcați-o la „Toată baza 1C dintr-un fișier”, sau exportați "
            "(prelucrarea de export XML sau «Salvare în fișier» pentru plan de conturi, solduri, contrapartide) în XML, CSV sau Excel."
        )
    if content[:2] == b"PK" and b"1Cv8.1CD" in content[:4096]:
        raise ImportFormatError("Aceasta e copia de rezervă a bazei 1C: încărcați-o la „Toată baza 1C dintr-un fișier”, mai sus pe pagină.")
    if name.endswith(".1cd") or content[:8] == b"1CDBMSV8":
        raise ImportFormatError("Fișierul bazei 1C (1Cv8.1CD) se încarcă la „Toată baza 1C dintr-un fișier”, mai sus pe pagină.")
    if name.endswith((".xlsx", ".xlsm")) or content[:2] == b"PK":
        out = ParsedExport(source="xlsx")
        parse_xlsx(content, out)
    else:
        text = _decode(content)
        stripped = text.lstrip("﻿ \r\n\t")
        if stripped.startswith("<"):
            root = parse_xml(text)
            if root.tag == "Export":
                strict = parse_export(text)
                strict.source = "xml"
                return strict
            out = ParsedExport(source="xml-1c")
            parse_onec_objects(root, out)
        else:
            out = ParsedExport(source="csv")
            parse_csv(text, out)
    if not (out.accounts or out.counterparties or out.balances or out.articles or out.documents or out.control
            or out.items or out.persons or out.assets):
        raise ImportFormatError("Fișierul nu conține date recunoscute (conturi, contrapartide, solduri, articole, documente, "
                                "nomenclator, angajați, mijloace fixe)")
    if (out.balances and out.balance_date is None) or (out.control and out.control_date is None):
        out.errors.append("Soldurile nu au o dată (coloana „Data”): nu pot fi importate fără dată")
    return out
