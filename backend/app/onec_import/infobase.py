"""Citirea bazei 1C:Enterprise 8 direct din fișier (1Cv8.1CD sau copia de rezervă .zip a bazei în mod fișier):
planul de conturi, contrapartidele, nomenclatorul, persoanele, mijloacele fixe și toate înregistrările registrului
contabil „Хозрасчетный”, cu subconto. Tabelele se găsesc după numele din metadate (DBNames + CONFIG), nu după număr,
deci merge la orice bază BP 3.0. Doar citire: nimic nu se scrie în fișier."""

import collections
import re
import zipfile
import zlib
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from app.onec_import.onec1cd.reader import DatabaseReader

UUID_RE = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
EMPTY = "0" * 32
CENT = Decimal("0.01")
OBJECT_KINDS = ("Reference", "Document", "Acc", "AccRg", "CKinds", "Chrc")
SUBCONTO_CATALOGS = {"Контрагенты": "counterparty", "Номенклатура": "item", "ОсновныеСредства": "fixed_asset",
                     "ФизическиеЛица": "person", "НКО_Проекты": "grant", "НКО_БюджетныеЛинии": "budget_line"}  # fmt: skip
ACCOUNT_KINDS = {0: "active", 1: "passive", 2: "active_passive"}
MAX_UNPACKED = 8 * 1024**3


class InfobaseError(ValueError):
    """Fișierul nu e o bază 1C citibilă; mesajul e pentru utilizator."""


def guid(rref: str) -> str:
    """Referința internă (16 octeți) → GUID-ul 1C (cum apare în XML: 0000000b-000c-000d-0102-030405060708)."""
    h = rref
    return f"{h[24:32]}-{h[20:24]}-{h[16:20]}-{h[0:4]}-{h[4:16]}"


def _hx(v) -> str:
    return v.hex() if isinstance(v, bytes | bytearray) else (v or "")


def _money(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(CENT)


@dataclass
class Entry:
    recorder: str  # GUID-ul documentului 1C
    recorder_type: str
    period: date
    line: int
    debit: str | None  # codul contului (None: partea lipsă la conturile extrabilanțiere)
    credit: str | None
    amount: Decimal
    quantity_dt: Decimal | None = None
    quantity_ct: Decimal | None = None
    currency_dt: Decimal | None = None
    currency_ct: Decimal | None = None
    content: str = ""
    sub_dt: list[tuple[str, str]] = field(default_factory=list)  # (felul: counterparty/item/…, GUID)
    sub_ct: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class Infobase:
    organizations: list[dict] = field(default_factory=list)
    accounts: list[dict] = field(default_factory=list)  # code, name, kind, off_balance, currency, quantity
    catalogs: dict[str, list[dict]] = field(default_factory=dict)  # felul subconto → [{guid, code, name, …}]
    documents: dict[str, dict] = field(default_factory=dict)  # GUID → {type, number, date}
    entries: list[Entry] = field(default_factory=list)
    # documentele și cataloagele citite întregi (antet + părți tabelare), după numele 1C: „Document.ПриемНаРаботу” → [...]
    objects: dict[str, list[dict]] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)  # GUID → denumirea (cataloage, feluri de calcul)


class _Meta:
    """Numele obiectelor și ale câmpurilor: DBNames (uuid → _Reference138, _Fld11965) + CONFIG (uuid → „Контрагенты”, „ИНН”)."""

    def __init__(self, db: DatabaseReader):
        files = {}
        for r in db.tables["PARAMS"]:
            d = r.as_dict()
            if d.get("FILENAME") == "DBNames":
                files["DBNames"] = zlib.decompress(bytes(d["BINARYDATA"].value), -15).decode("utf-8-sig")
        if "DBNames" not in files:
            raise InfobaseError("Fișierul nu conține tabela de nume a bazei 1C (DBNames)")
        self.tables: dict[str, str] = {}  # _Reference138 → Контрагенты
        self.fields: dict[str, str] = {}  # _FLD11965 → ИНН
        objects: dict[str, list[tuple[str, int]]] = collections.defaultdict(list)
        for u, kind, num in re.findall(r"\{(" + UUID_RE + r"),\"(\w+)\",(\d+)\}", files["DBNames"]):
            objects[u].append((kind, int(num)))
        wanted = {u for u, lst in objects.items() if any(k in OBJECT_KINDS for k, _ in lst)}
        enum_files = {u: num for u, lst in objects.items() for k, num in lst if k == "Enum"}
        self.enum_values: dict[int, list[str]] = {}  # numărul tabelei _EnumN → numele valorilor, în ordinea lor
        names: dict[str, str] = {}
        pat = re.compile(r"\{\d+,\d+,(" + UUID_RE + r")\},\"([^\"]+)\"")
        for r in db.tables["CONFIG"]:
            d = r.as_dict()
            fname = d.get("FILENAME")
            if fname not in wanted and fname not in enum_files:
                continue
            try:
                text = zlib.decompress(bytes(d["BINARYDATA"].value), -15).decode("utf-8-sig", "replace")
            except zlib.error:
                continue
            if fname in enum_files:
                found = [n for _, n in pat.findall(text)]
                self.enum_values[enum_files[fname]] = found
                self.tables[f"_ENUM{enum_files[fname]}"] = found[0] if found else ""
                continue
            for u, n in pat.findall(text):
                names.setdefault(u, n)
        for u, lst in objects.items():
            for kind, num in lst:
                n = names.get(u)
                if n:
                    (self.fields if kind == "Fld" else self.tables)[f"_{kind}{num}".upper()] = n

    def table(self, kind: str, name: str) -> str | None:
        for t, n in self.tables.items():
            if n == name and re.fullmatch("_" + kind.upper() + r"\d+", t):
                return t
        return None

    def by_number(self, kind: str, num: int) -> str | None:
        return self.tables.get(f"_{kind}{num}".upper())

    def field(self, fields, name: str, suffix: str = "") -> str | None:
        for f in fields:
            base = f[: len(f) - len(suffix)] if suffix and f.endswith(suffix) else f
            if self.fields.get(base) == name and (not suffix or f.endswith(suffix)):
                return f
        return None


def _rows(db: DatabaseReader, table: str) -> list[dict]:
    """Rândurile tabelei (o tabelă din 1Cv8.1CD se parcurge o singură dată: rezultatul se păstrează pe cititor)."""
    cache = db.__dict__.setdefault("_contahub_rows", {})
    if table in cache:
        return cache[table]
    real = next((t for t in db.tables if t.upper() == table), None)
    out = []
    if real is not None:
        for r in db.tables[real]:
            d = r.as_dict()
            if all(v is None for v in d.values()):
                continue
            out.append({k.upper(): (v.value if hasattr(v, "value") else v) for k, v in d.items()})
    cache[table] = out
    return out


def open_infobase(path: Path, workdir: Path) -> Path:
    """Calea către 1Cv8.1CD: fișierul însuși sau scos din copia de rezervă .zip (în `workdir`)."""
    with open(path, "rb") as f:
        head = f.read(8)
    if head[:2] == b"PK":
        try:
            z = zipfile.ZipFile(path)
        except zipfile.BadZipFile:
            raise InfobaseError("Arhiva .zip e deteriorată sau incompletă: încărcați din nou copia de rezervă") from None
        with z:
            member = next((i for i in z.infolist() if i.filename.lower().endswith("1cv8.1cd")), None)
            if member is None:
                raise InfobaseError("Arhiva nu conține 1Cv8.1CD (copia de rezervă a unei baze 1C în mod fișier)")
            if member.file_size > MAX_UNPACKED:
                raise InfobaseError("Baza din arhivă e prea mare (peste 8 GB)")
            target = workdir / "1Cv8.1CD"
            with z.open(member) as src, open(target, "wb") as dst:
                while chunk := src.read(1 << 20):
                    dst.write(chunk)
            return target
    if head != b"1CDBMSV8":
        raise InfobaseError("Fișierul nu e o bază 1C (1Cv8.1CD) și nici copia ei de rezervă .zip. Copia .dt nu se poate citi.")
    return path


def read_infobase(path: Path) -> Infobase:
    with open(path, "rb") as f:
        try:
            db = DatabaseReader(f)
        except Exception:
            raise InfobaseError("Baza 1C nu poate fi citită (fișier deteriorat sau altă versiune)") from None
        meta = _Meta(db)
        acc_t, rg_t = meta.table("Acc", "Хозрасчетный"), meta.table("AccRg", "Хозрасчетный")
        if not acc_t or not rg_t:
            raise InfobaseError("Baza nu are planul de conturi „Хозрасчетный” (nu e o configurație de contabilitate)")
        out = Infobase()
        read_objects(db, meta, out)

        org_t = meta.table("Reference", "Организации")
        for r in _rows(db, org_t or ""):
            inn = meta.field(r, "ИНН")
            out.organizations.append({"guid": guid(_hx(r["_IDRREF"])), "name": r["_DESCRIPTION"], "idno": (r.get(inn) or "").strip()})

        codes: dict[str, str] = {}
        name_ro = None
        for r in _rows(db, acc_t):
            name_ro = name_ro or meta.field(r, "НаименованиеРум")
            cur, qty = meta.field(r, "Валютный"), meta.field(r, "Количественный")
            code = (r["_CODE"] or "").strip()
            codes[_hx(r["_IDRREF"])] = code
            out.accounts.append({"guid": guid(_hx(r["_IDRREF"])), "code": code, "name": ((r.get(name_ro) or "").strip() if name_ro else "") or r["_DESCRIPTION"],
                                 "kind": ACCOUNT_KINDS.get(r.get("_KIND"), "active_passive"), "off_balance": bool(r.get("_OFFBALANCE")),
                                 "currency": bool(r.get(cur)), "quantity": bool(r.get(qty))})  # fmt: skip

        refs: dict[int, str] = {}  # numărul tabelei → felul subconto
        for name, kind in SUBCONTO_CATALOGS.items():
            t = meta.table("Reference", name)
            if not t:
                continue
            refs[int(t[len("_REFERENCE"):])] = kind
            items = []
            for r in _rows(db, t):
                if r.get("_FOLDER") is False:  # grupă (în 1C câmpul e inversat); cele marcate pentru ștergere rămân: pot avea înregistrări
                    continue
                rec = {"guid": guid(_hx(r["_IDRREF"])), "code": (r.get("_CODE") or "").strip(), "name": (r.get("_DESCRIPTION") or "").strip()}
                inn = meta.field(r, "ИНН")
                if inn:
                    rec["idno"] = re.sub(r"\D", "", r.get(inn) or "")
                cpas = meta.field(r, "СтраховойНомерПФР")  # CPAS (codul personal de asigurări sociale)
                if cpas and (r.get(cpas) or "").strip():
                    rec["cpas"] = re.sub(r"\s", "", r.get(cpas))
                born = meta.field(r, "ДатаРождения")
                if born and r.get(born) and r[born].year > 1900:
                    rec["birth_date"] = r[born].date()
                service = meta.field(r, "Услуга")
                if service:
                    rec["service"] = bool(r.get(service))
                items.append(rec)
            out.catalogs[kind] = items

        rg_real = next(t for t in db.tables if t.upper() == rg_t)
        fields = list(db.tables[rg_real].fields)
        up = [f.upper() for f in fields]
        f_sum = meta.field(up, "Сумма")
        content_f = meta.field(up, "Содержание")
        q_dt, q_ct = meta.field(up, "Количество", "DT"), meta.field(up, "Количество", "CT")
        c_dt, c_ct = meta.field(up, "ВалютнаяСумма", "DT"), meta.field(up, "ВалютнаяСумма", "CT")
        ed_t = next((t.upper() for t in db.tables if t.upper().startswith("_ACCRGED")), "")
        subconto: dict[tuple[str, int], tuple[list, list]] = collections.defaultdict(lambda: ([], []))
        for r in _rows(db, ed_t):
            kind = refs.get(int(_hx(r.get("_VALUE_RTREF")) or "0", 16))
            if not kind:
                continue
            ref = _hx(r.get("_VALUE_RRREF"))
            if ref and ref != EMPTY:
                subconto[(_hx(r["_RECORDERRREF"]), r["_LINENO"])][1 if r["_CORRESPOND"] else 0].append((kind, guid(ref)))

        recorders: dict[int, set[str]] = collections.defaultdict(set)
        for r in _rows(db, rg_t):
            if not r.get("_ACTIVE"):
                continue
            rec_ref, rec_type = _hx(r["_RECORDERRREF"]), int(_hx(r["_RECORDERTREF"]), 16)
            recorders[rec_type].add(rec_ref)
            dt_, ct_ = codes.get(_hx(r["_ACCOUNTDTRREF"])), codes.get(_hx(r["_ACCOUNTCTRREF"]))
            sd, sc = subconto.get((rec_ref, r["_LINENO"]), ([], []))

            def opt(f):
                return _money(r.get(f)) if f and r.get(f) not in (None, 0, 0.0) else None

            out.entries.append(Entry(guid(rec_ref), meta.by_number("Document", rec_type) or "?", r["_PERIOD"].date(), r["_LINENO"],
                                     dt_ or None, ct_ or None, _money(r.get(f_sum)),
                                     Decimal(str(r[q_dt])) if q_dt and r.get(q_dt) else None,
                                     Decimal(str(r[q_ct])) if q_ct and r.get(q_ct) else None, opt(c_dt), opt(c_ct),
                                     (r.get(content_f) or "").strip() if content_f else "", sd, sc))  # fmt: skip

        for num, refs_set in recorders.items():
            t = f"_DOCUMENT{num}"
            type_name = meta.by_number("Document", num) or "?"
            head: dict | None = None
            for r in _rows(db, t):
                if head is None:
                    head = _header_fields(meta, r)
                ref = _hx(r["_IDRREF"])
                if ref in refs_set:
                    when = r.get("_DATE_TIME")
                    doc = {"type": type_name, "number": (r.get("_NUMBER") or "").strip(),
                           "date": when.date() if when else None, "posted": bool(r.get("_POSTED"))}  # fmt: skip
                    if head.get("cp") and _hx(r.get(head["cp"])) not in ("", EMPTY):
                        doc["counterparty"] = guid(_hx(r[head["cp"]]))
                    if head.get("amount") and r.get(head["amount"]):
                        doc["amount"] = _money(r[head["amount"]])
                    for key in ("purpose", "comment", "incoming_number"):
                        if head.get(key) and (r.get(head[key]) or "").strip():
                            doc[key] = r[head[key]].strip()[:500]
                    out.documents[guid(ref)] = doc
        return out


HEADER = {"cp": "Контрагент", "amount": "СуммаДокумента", "purpose": "НазначениеПлатежа", "comment": "Комментарий",
          "incoming_number": "НомерВходящегоДокумента"}  # fmt: skip


def _header_fields(meta: _Meta, row: dict) -> dict:
    """Coloanele antetului documentului (partenerul, suma, destinația plății…), după numele din metadate.
    Partenerul poate fi o referință simplă (`_FLDnRREF`) sau compusă (`_FLDn_RRREF`, alături de tipul ei)."""
    out = {}
    for key, name in HEADER.items():
        for col in row:
            base = re.sub(r"(_RRREF|RREF|_TYPE|_RTREF)$", "", col)
            if meta.fields.get(base) == name:
                if key == "cp":
                    if col.endswith("RREF") and not col.endswith("_RTREF"):
                        out[key] = col
                else:
                    out[key] = col
    return out


def turnovers(ib: Infobase) -> dict[str, tuple[Decimal, Decimal]]:
    """Rulajele Dt / Kt pe cont, pentru controlul după import."""
    out: dict[str, list[Decimal]] = collections.defaultdict(lambda: [Decimal(0), Decimal(0)])
    for e in ib.entries:
        if e.debit:
            out[e.debit][0] += e.amount
        if e.credit:
            out[e.credit][1] += e.amount
    return {k: (v[0], v[1]) for k, v in out.items()}


# documentele și cataloagele citite întregi pentru importul complet (nu doar înregistrările contabile)
FULL_DOCUMENTS = ("ПриемНаРаботу", "КадровыйПеревод", "Увольнение", "НачислениеЗарплаты", "НаправлениеНаВыплату",
                  "ВедомостьНаВыплатуЗарплатыВБанк", "ВедомостьНаВыплатуЗарплатыВКассу", "Отпуск", "БольничныйЛист",
                  "ЗаявлениеНаПредоставлениеСтандартныхВычетовПоНДФЛ", "ТабельУчетаРабочегоВремени",
                  "ПоступлениеТоваровУслуг", "РеализацияТоваровУслуг", "СписаниеСРасчетногоСчета",
                  "ПоступлениеНаРасчетныйСчет", "ПриходныйКассовыйОрдер", "РасходныйКассовыйОрдер", "АвансовыйОтчет",
                  "СчетФактураПолученный", "СчетФактураВыданный", "РегламентированныйОтчет", "ПринятиеКУчетуОС",
                  "ПередачаМатериаловВЭксплуатацию", "ТребованиеНакладная", "ПоступлениеНМА", "ПринятиеКУчетуНМА",
                  "НКО_НачислениеЦелевыхСредств", "ИсполнительныйЛист", "АктСверкиВзаиморасчетов", "ОперацияБух",
                  "РегламентнаяОперация", "СписаниеОС", "АмортизацияОС")  # fmt: skip
FULL_REFERENCES = ("Сотрудники", "ФизическиеЛица", "Должности", "ПодразделенияОрганизаций", "БанковскиеСчета",
                   "ДоговорыКонтрагентов", "ОсновныеСредства", "Номенклатура", "Контрагенты", "НКО_Проекты",
                   "НКО_БюджетныеЛинии", "НКО_Доноры", "СтатьиЗатрат")  # fmt: skip
_COL = re.compile(r"(_FLD\d+)(RREF|_RRREF|_RTREF|_TYPE|_S|_N|_L|_B|_T|_D)?")


def _conv(v):
    if isinstance(v, datetime):
        return v.date() if v.year > 1 else None
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, int | float | Decimal):
        return Decimal(str(v))
    if isinstance(v, str):
        return v.strip()
    return None  # date binare (valori stocate, imagini): nu se folosesc


def decode(meta: "_Meta", row: dict, enums: dict[str, str]) -> dict:
    """Rândul tabelei 1C → {numele câmpului: valoarea}; referințele devin GUID-uri, enumerările numele valorii."""
    out: dict = {}
    for col, v in row.items():
        m = _COL.fullmatch(col)
        if not m:
            continue
        name = meta.fields.get(m.group(1))
        if not name:
            continue
        suf = m.group(2) or ""
        if suf in ("RREF", "_RRREF"):
            h = _hx(v)
            if h and h != EMPTY:
                out[name] = enums.get(h) or guid(h)
            else:
                out.setdefault(name, None)
        elif suf in ("_RTREF", "_TYPE"):
            continue
        elif suf:
            c = _conv(v)
            if c not in (None, "", Decimal(0), False) or name not in out:
                if out.get(name) is None:
                    out[name] = c
        else:
            out[name] = _conv(v)
    return out


def _owner(r: dict) -> str | None:
    """Proprietarul elementului subordonat (simplu `_OWNERIDRREF` sau compus `_OWNERID_RRREF`, ca la conturile bancare)."""
    h = _hx(r.get("_OWNERIDRREF")) or _hx(r.get("_OWNERID_RRREF"))
    return guid(h) if h and h != EMPTY else None


def read_objects(db: DatabaseReader, meta: "_Meta", out: Infobase) -> None:
    """Citește documentele și cataloagele din FULL_* cu părțile lor tabelare, plus denumirile tuturor cataloagelor."""
    enums: dict[str, str] = {}
    for t in db.tables:
        m = re.fullmatch(r"_ENUM(\d+)", t.upper())
        if not m:
            continue
        values = meta.enum_values.get(int(m.group(1)), [])
        for r in _rows(db, t.upper()):
            order = r.get("_ENUMORDER")
            if order is not None and order + 1 < len(values):
                enums[_hx(r["_IDRREF"])] = values[order + 1]
    wanted = {f"Document.{n}" for n in FULL_DOCUMENTS} | {f"Reference.{n}" for n in FULL_REFERENCES}
    for t in list(db.tables):
        u = t.upper()
        m = re.fullmatch(r"_(DOCUMENT|REFERENCE|CKINDS|CHRC)(\d+)", u)
        if not m:
            continue
        kind = {"DOCUMENT": "Document", "REFERENCE": "Reference", "CKINDS": "CKinds", "CHRC": "Chrc"}[m.group(1)]
        name = meta.tables.get(u, "")
        full = f"{kind}.{name}" in wanted or kind == "CKinds"  # felurile de calcul (salariu, onorariu…): puține, se citesc întregi
        if not full and "_DESCRIPTION" not in [f.upper() for f in db.tables[t].fields]:
            continue
        recs = {}
        for r in _rows(db, u):
            g = guid(_hx(r["_IDRREF"]))
            if r.get("_DESCRIPTION"):
                out.names[g] = r["_DESCRIPTION"].strip()
            if not full:
                continue
            rec = decode(meta, r, enums)
            rec.update({"_guid": g, "_marked": bool(r.get("_MARKED")), "_posted": bool(r.get("_POSTED")),
                        "_number": (r.get("_NUMBER") or "").strip() if isinstance(r.get("_NUMBER"), str) else r.get("_NUMBER"),
                        "_code": (r.get("_CODE") or "").strip() if isinstance(r.get("_CODE"), str) else r.get("_CODE"),
                        "_description": (r.get("_DESCRIPTION") or "").strip(), "_folder": r.get("_FOLDER") is False,
                        "_date": r["_DATE_TIME"].date() if r.get("_DATE_TIME") else None, "_parts": {},
                        "_owner": _owner(r),
                        "_parent": guid(_hx(r["_PARENTIDRREF"])) if _hx(r.get("_PARENTIDRREF")) not in ("", EMPTY) else None})  # fmt: skip
            recs[_hx(r["_IDRREF"])] = rec
        if not full:
            continue
        for vt in db.tables:
            mv = re.fullmatch(re.escape(u) + r"_VT(\d+)", vt.upper())
            if not mv:
                continue
            part = meta.tables.get(f"_VT{mv.group(1)}", vt)
            for r in _rows(db, vt.upper()):
                parent = recs.get(_hx(r.get(f"{u}_IDRREF")))
                if parent is not None:
                    parent["_parts"].setdefault(part, []).append(decode(meta, r, enums))
        out.objects[f"{kind}.{name}"] = list(recs.values())
