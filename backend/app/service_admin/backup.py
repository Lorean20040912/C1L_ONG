"""Copia de rezervă a bazei unei organizații (export / import / restabilire), generică pe schemă (1C 12.2.5).

Fișierul: JSON comprimat (gzip) cu rândurile tuturor tabelelor care aparțin organizației (au `organization_id`
sau pointează, direct ori prin lanț de chei străine, spre un astfel de tabel). Restabilirea înlocuiește datele
organizației; referințele circulare (ex. conturi → cont-părinte) se completează după inserare.
"""

import base64
import gzip
import hashlib
import json
import uuid
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Table, delete, insert, select, text, update
from sqlalchemy import types as satypes
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app.models  # noqa: F401 — toate tabelele în metadata
from app.core.db import Base

FORMAT = "contahub-backup"
# pachet portabil (altă instalare, alte chei): datele criptate pleacă în clar în pachet și se recriptează la primire
PORTABLE = {("bank_accounts", "iban_enc"), ("counterparties", "iban_enc"), ("persons", "idnp_enc"), ("l5_pd_consents", "id_document_enc")}
SECRETS = {"efactura_api_settings", "storage_connections"}  # parole și tokenuri nu pleacă din instalare
EXCLUDED = {"base_backups", "active_sessions", "background_jobs", "org_locks", "alembic_version", "organization_members", "member_blocks"}
BATCH = 1000
# nomenclatoarele comune ale instalării (din migrări, cu identificatori diferiți pe alt calculator):
# rândurile organizației le găsesc la primire după cheia naturală
GLOBAL_KEYS = {
    "report_forms": ("code", "version"),
    "tax_rates": ("code", "applies_to", "valid_from"),
    "bank_formats": ("bank_name", "file_type", "direction", "version"),  # doar cele comune (fără organizație)
    "task_templates": ("feature_code", "title"),
}


def _global_rows(name: str):
    t = Base.metadata.tables[name]
    keys = GLOBAL_KEYS[name]
    query = select(t.c.id, *(t.c[k] for k in keys))
    return query.where(t.c.organization_id.is_(None)) if "organization_id" in t.c else query


class BackupError(Exception):
    pass


def _org_col(t: Table):
    return t.c.get("organization_id")


def scoped_tables() -> tuple[list[Table], dict[str, dict]]:
    """Tabelele organizației în ordine de inserare + meta (cum se filtrează, ce coloane se completează ulterior)."""
    tables = {t.name: t for t in Base.metadata.tables.values() if t.name not in EXCLUDED and t.name != "organizations"}
    scope: dict[str, dict] = {}
    for name, t in tables.items():
        if _org_col(t) is not None:
            scope[name] = {"kind": "org"}
    # tabelele fără coloana organizației: prin legăturile către tabele deja în scop (rangul mai mic → fără cicluri).
    # O legătură obligatorie ajunge; altfel oricare din cele opționale (un rând cu o singură legătură goală
    # nu se pierde din copie și nici nu rămâne la înlocuire)
    rank = {n: 0 for n in scope}
    for only_required in (True, False):
        changed = True
        while changed:
            changed = False
            for name, t in tables.items():
                if name in scope:
                    continue
                fks = [fk for fk in t.foreign_key_constraints if fk.referred_table.name in rank and fk.referred_table.name != name]
                required = [fk for fk in fks if not any(c.nullable for c in fk.columns)]
                if required or (fks and not only_required):
                    chosen = required[:1] or fks
                    rank[name] = max(rank[fk.referred_table.name] for fk in chosen) + 1
                    scope[name] = {"kind": "child", "fks": chosen}
                    changed = True
    # graf de dependențe între tabelele din scop
    deps: dict[str, set[str]] = {n: set() for n in scope}
    optional: dict[tuple[str, str], list] = {}
    for n in scope:
        for fk in tables[n].foreign_key_constraints:
            p = fk.referred_table.name
            if p in scope:
                nullable = all(c.nullable for c in fk.columns)
                optional[(n, p)] = [c.name for c in fk.columns] if nullable else None
                deps[n].add(p)
    deferred: dict[str, set[str]] = defaultdict(set)
    order: list[str] = []
    remaining = {n: set(d) for n, d in deps.items()}
    while remaining:
        done = set(order)
        ready = sorted(n for n, d in remaining.items() if all(p in done or p == n for p in d))
        if not ready:
            # ciclu: ignoră muchiile cu FK nul-abil (se completează ulterior)
            # doar muchiile din ciclu (părintele depinde, prin alte tabele, de acesta): celelalte așteaptă ordinea firească
            progressed = False

            def reaches(start: str, goal: str) -> bool:
                seen, stack = set(), [start]
                while stack:
                    x = stack.pop()
                    for q in remaining.get(x, ()):
                        if q == goal:
                            return True
                        if q not in seen and q in remaining and q != x:
                            seen.add(q)
                            stack.append(q)
                return False

            for n in sorted(remaining):
                blocking = [p for p in remaining[n] if p not in order and p != n and reaches(p, n)]
                if blocking and all(optional.get((n, p)) for p in blocking):
                    for p in blocking:
                        deferred[n].update(optional[(n, p)])
                        remaining[n].discard(p)
                    progressed = True
                    break
            if not progressed:
                raise BackupError("Dependențe circulare ireductibile în schemă")
            continue
        for n in ready:
            order.append(n)
            del remaining[n]
    for n in scope:
        for fk in tables[n].foreign_key_constraints:
            if fk.referred_table.name == n and all(c.nullable for c in fk.columns):
                deferred[n].update(c.name for c in fk.columns)
    for n in scope:
        scope[n]["deferred"] = sorted(deferred.get(n, set()))
    return [tables[n] for n in order], scope


def _scope_where(t: Table, scope: dict, org_id: uuid.UUID, tables: dict[str, Table]):
    info = scope[t.name]
    if info["kind"] == "org":
        return _org_col(t) == org_id
    from sqlalchemy import or_, tuple_

    conds = []
    for fk in info["fks"]:
        cols = [c for c in fk.columns]
        refs = [e.column for e in fk.elements]
        sub = select(*refs).where(_scope_where(fk.referred_table, scope, org_id, tables))
        conds.append(tuple_(*cols).in_(sub) if len(cols) > 1 else cols[0].in_(sub))
    return or_(*conds) if len(conds) > 1 else conds[0]


def _to_json(v):
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, (bytes, memoryview)):
        return {"__b64__": base64.b64encode(bytes(v)).decode()}
    if hasattr(v, "value") and not isinstance(v, (dict, list)):
        return v.value
    if isinstance(v, (dict, list)):
        return v
    return str(v)


def _from_json(col, v):
    if v is None:
        return None
    t = col.type
    if isinstance(t, pg.JSONB) or isinstance(t, satypes.JSON):
        return v
    if isinstance(v, dict) and "__b64__" in v:
        return base64.b64decode(v["__b64__"])
    if isinstance(v, dict) and "__plain__" in v:
        return _encrypted(v)
    if isinstance(t, (pg.UUID, satypes.Uuid)):
        return uuid.UUID(v)
    if isinstance(t, satypes.DateTime):
        return datetime.fromisoformat(v)
    if isinstance(t, satypes.Date):
        return date.fromisoformat(v)
    if isinstance(t, satypes.Numeric):
        return Decimal(v)
    if isinstance(t, satypes.Enum) and getattr(t, "enum_class", None):
        return t.enum_class(v)
    return v


def _plain(value: str | None) -> dict | str | None:
    """Valoarea criptată → {"__plain__": text, "__key__": "bank"|"personal"} (cheia cu care se recriptează)."""
    from app.core import crypto, crypto_bank

    if not value or not crypto_bank.is_encrypted(value):
        return value
    try:
        return {"__plain__": crypto_bank.decrypt(value), "__key__": "bank"}
    except ValueError:
        from cryptography.fernet import InvalidToken

        try:
            text_ = crypto._fernet().decrypt(value.encode()).decode()  # gol criptat (fără IDNP) e valid
        except InvalidToken:
            raise BackupError("Date criptate care nu se pot citi cu cheile acestei instalări") from None
        return {"__plain__": text_, "__key__": "personal"}


def _encrypted(v: dict) -> str:
    from app.core import crypto, crypto_bank

    return crypto_bank.encrypt(v["__plain__"]) if v.get("__key__") == "bank" else crypto.encrypt(v["__plain__"])


def export_org(db: Session, org_id: uuid.UUID, org_meta: dict, only: set[str] | None = None, portable: bool = False) -> tuple[bytes, dict]:
    """`portable`: pachetul se poate deschide pe altă instalare (datele criptate se recriptează acolo, secretele rămân aici)."""
    ordered, scope = scoped_tables()
    by_name = {t.name: t for t in ordered}
    data: dict[str, list] = {}
    unreadable: dict[str, int] = {}
    rows_total = 0
    for t in ordered:
        if only is not None and t.name not in only:
            continue
        if portable and t.name in SECRETS:
            continue
        rows = []
        for r in db.execute(select(t).where(_scope_where(t, scope, org_id, by_name))).mappings():
            row = {k: _to_json(v) for k, v in r.items()}
            if portable:
                for k in row:
                    if (t.name, k) in PORTABLE:
                        try:
                            row[k] = _plain(row[k])
                        except BackupError:  # criptat cu o cheie veche: rămâne cum e (necitibil și aici), se completează din nou
                            unreadable[f"{t.name}.{k}"] = unreadable.get(f"{t.name}.{k}", 0) + 1
            rows.append(row)
        if rows:
            data[t.name] = rows
            rows_total += len(rows)
    head = db.scalar(text("select version_num from alembic_version limit 1"))
    refs = {name: {str(r[0]): [_to_json(v) for v in r[1:]] for r in db.execute(_global_rows(name))} for name in GLOBAL_KEYS}
    doc = {"format": FORMAT, "version": 1, "portable": portable, "refs": refs, "created_at": datetime.utcnow().isoformat(), "schema": head, "organization": org_meta, "tables": data}
    raw = gzip.compress(json.dumps(doc, ensure_ascii=False).encode())
    return raw, {"tables_count": len(data), "rows_count": rows_total, "sha256": hashlib.sha256(raw).hexdigest(), "size_bytes": len(raw),
                 "unreadable": unreadable}  # fmt: skip


def read_package(raw: bytes) -> dict:
    try:
        doc = json.loads(gzip.decompress(raw))
    except Exception:  # noqa: BLE001
        raise BackupError("Fișierul nu este o copie de rezervă ContaHub validă") from None
    if doc.get("format") != FORMAT or "tables" not in doc:
        raise BackupError("Fișierul nu este o copie de rezervă ContaHub validă")
    return doc


def _user_ids(db: Session) -> set[uuid.UUID]:
    return {u for (u,) in db.execute(text("select id from users"))}


def _global_remap(db: Session, doc: dict) -> dict[str, dict[str, uuid.UUID | None]]:
    """Identificatorul din pachet → identificatorul de aici al aceluiași formular / aceleiași cote (cheia naturală)."""
    out: dict[str, dict[str, uuid.UUID | None]] = {}
    for name in GLOBAL_KEYS:
        here = {tuple(_to_json(v) for v in r[1:]): r[0] for r in db.execute(_global_rows(name))}
        out[name] = {old: here.get(tuple(nat)) for old, nat in (doc.get("refs") or {}).get(name, {}).items()}
    return out


def _prepare_rows(db: Session, t: Table, rows: list[dict], users: set[uuid.UUID], defer: set[str],
                  org_map: tuple[str, str] | None = None, fallback_user: uuid.UUID | None = None,
                  remap: dict | None = None) -> tuple[list[dict], list[dict]]:
    user_cols = {fk.parent.name for fk in t.foreign_keys if fk.column.table.name == "users"}
    global_cols = {fk.parent.name: fk.column.table.name for fk in t.foreign_keys if fk.column.table.name in GLOBAL_KEYS}
    out, patches = [], []
    pk = [c.name for c in t.primary_key.columns]
    for raw in rows:
        row = {}
        for col in t.columns:
            if col.name not in raw:
                continue
            value = raw[col.name]
            if org_map and value == org_map[0] and col.name == "organization_id":
                value = org_map[1]
            row[col.name] = _from_json(col, value)
        for c, ref in global_cols.items():
            if row.get(c) is None or remap is None or str(row[c]) not in remap.get(ref, {}):
                continue  # pachet vechi fără chei naturale: identificatorul rămâne (aceeași instalare)
            new_id = remap[ref][str(row[c])]
            if new_id is None and not t.c[c].nullable:
                raise BackupError(f"{t.name}: formularul / cota din pachet nu există pe acest server — actualizați aplicația")
            row[c] = new_id
        for c in user_cols:
            if row.get(c) is not None and row[c] not in users:
                if t.c[c].nullable:
                    row[c] = None
                elif fallback_user is not None:
                    row[c] = fallback_user
                else:
                    raise BackupError(f"{t.name}.{c}: utilizatorul {row[c]} nu există pe acest server")
        if defer:
            patch = {c: row[c] for c in defer if row.get(c) is not None}
            if patch:
                patches.append({"pk": {k: row[k] for k in pk}, "set": patch})
                for c in patch:
                    row[c] = None
        out.append(row)
    return out, patches


def restore_org(db: Session, org_id: uuid.UUID, doc: dict, mode: str = "replace", fallback_user: uuid.UUID | None = None) -> dict:
    """mode="replace": șterge datele organizației și le înlocuiește; mode="merge": adaugă doar rândurile lipsă.
    Un pachet portabil al aceleiași organizații (același IDNO) de pe altă instalare se mută pe `org_id`;
    utilizatorii care nu există aici devin `fallback_user`."""
    source = str(doc.get("organization", {}).get("id"))
    org_map = (source, str(org_id)) if source != str(org_id) else None
    if org_map and not doc.get("portable"):
        raise BackupError("Copia aparține altei organizații")
    ordered, scope = scoped_tables()
    by_name = {t.name: t for t in ordered}
    head = db.scalar(text("select version_num from alembic_version limit 1"))
    if doc.get("schema") != head:
        raise BackupError(f"Copia are schema {doc.get('schema')}, serverul {head}: restabilirea se face pe aceeași versiune")
    users = _user_ids(db)
    remap = _global_remap(db, doc)
    data = doc["tables"]
    unknown = set(data) - set(by_name)
    if unknown:
        raise BackupError(f"Tabele necunoscute în fișier: {', '.join(sorted(unknown))}")
    if mode == "replace":
        for t in reversed(ordered):
            deferred = scope[t.name]["deferred"]
            where = _scope_where(t, scope, org_id, by_name)
            if deferred:
                # rândurile se șterg oricum: direct, dacă nimic nu le mai cere; golirea legăturii poate încălca
                # unicitatea (ex. rulajele pe proiect devin „fără proiect” de două ori)
                try:
                    with db.begin_nested():
                        db.execute(delete(t).where(where))
                except IntegrityError:
                    db.execute(update(t).where(where).values({c: None for c in deferred}))
        for t in reversed(ordered):
            db.execute(delete(t).where(_scope_where(t, scope, org_id, by_name)))
    stats = {"tables": 0, "rows": 0, "skipped_existing": 0}
    all_patches: list[tuple[Table, list[dict]]] = []
    for t in ordered:
        rows = data.get(t.name)
        if not rows:
            continue
        if scope[t.name]["kind"] == "org":
            for r in rows:
                if str(r.get("organization_id")) not in (str(org_id), org_map[0] if org_map else None):
                    raise BackupError(f"{t.name}: rând al altei organizații")
        prepared, patches = _prepare_rows(db, t, rows, users, set(scope[t.name]["deferred"]), org_map, fallback_user, remap)
        for i in range(0, len(prepared), BATCH):
            chunk = prepared[i : i + BATCH]
            if mode == "merge":
                res = db.execute(pg.insert(t).values(chunk).on_conflict_do_nothing())
                stats["rows"] += res.rowcount
                stats["skipped_existing"] += len(chunk) - res.rowcount
            else:
                db.execute(insert(t), chunk)
                stats["rows"] += len(chunk)
        if patches:
            all_patches.append((t, patches))
        stats["tables"] += 1
    for t, patches in all_patches:
        for p in patches:
            cond = [t.c[k] == v for k, v in p["pk"].items()]
            db.execute(update(t).where(*cond).values(p["set"]))
    _fix_sequences(db, ordered)
    return stats


def _fix_sequences(db: Session, tables: list[Table]) -> None:
    for t in tables:
        for col in t.primary_key.columns:
            if isinstance(col.type, (satypes.Integer, satypes.BigInteger)):
                seq = db.scalar(text("select pg_get_serial_sequence(:t, :c)"), {"t": t.name, "c": col.name})
                if seq:
                    db.execute(text(f"select setval(:s, greatest((select coalesce(max({col.name}), 1) from {t.name}), 1))"), {"s": seq})
