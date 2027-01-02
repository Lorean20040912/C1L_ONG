"""Importul registrelor din bazele anterioare (1C sau Excel): nomenclatorul cu stocurile, angajații, mijloacele fixe.
Repetarea nu face dubluri: bunurile se regăsesc după cod (sau denumire), persoanele după numărul tabelar sau IDNP,
mijloacele fixe după numărul de inventar. Soldurile lor (cantitate, valoare, amortizare) se înregistrează în
`service._import_balances`, cu analitica pe bun / obiect. Funcțiile nu fac commit."""

import uuid
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.classify import ACCOUNT_KIND, GOODS, MATERIAL, norm
from app.catalogs.models import Account
from app.core import crypto
from app.fixed_assets.models import FixedAsset
from app.onec_import.service import AssetRow, ImportFormatError, ItemRow, ParsedExport, PersonRow
from app.payroll.models import Person
from app.stocks.models import StockItem

KIND_WORDS = {"marfa": GOODS, "marfuri": GOODS, "goods": GOODS, "товар": GOODS, "товары": GOODS,
              "material": MATERIAL, "materiale": MATERIAL, "материал": MATERIAL, "материалы": MATERIAL}  # fmt: skip


def item_kind(row: ItemRow) -> str:
    if row.account_code and ACCOUNT_KIND.get(row.account_code.split(".")[0]) in (GOODS, MATERIAL):
        return ACCOUNT_KIND[row.account_code.split(".")[0]]
    return KIND_WORDS.get(norm(row.kind or ""), MATERIAL)


def item_account(row: ItemRow) -> str:
    return row.account_code or ("217" if item_kind(row) == GOODS else "211")


def asset_accounts(row: AssetRow) -> tuple[str, str]:
    return row.account_code or "123", row.depreciation_account_code or "124"


def _needed_accounts(parsed: ParsedExport) -> set[str]:
    codes = {item_account(i) for i in parsed.items if i.amount or i.account_code}
    for a in parsed.assets:
        acc, dep = asset_accounts(a)
        codes |= {acc} | ({dep} if a.accumulated else set())
    return codes


def _next_code(db: Session, org_id: uuid.UUID, prefix: str) -> str:
    used = set(db.scalars(select(StockItem.code).where(StockItem.organization_id == org_id)))
    n = 1
    while f"{prefix}{n:05d}" in used:
        n += 1
    return f"{prefix}{n:05d}"


def import_registers(db: Session, org_id: uuid.UUID, parsed: ParsedExport) -> dict:
    accounts = {a.code: a for a in db.scalars(select(Account).where(Account.organization_id == org_id))}
    missing = sorted(_needed_accounts(parsed) - set(accounts))
    if missing:
        raise ImportFormatError(f"Conturi necunoscute la stocuri / mijloace fixe: {', '.join(missing)} (adăugați-le în planul de conturi)")
    stats: dict = {}
    if parsed.items:
        stats["items"] = _items(db, org_id, parsed.items, accounts)
    if parsed.persons:
        stats["persons"] = _persons(db, org_id, parsed.persons)
    if parsed.assets:
        stats["assets"] = _assets(db, org_id, parsed.assets, accounts)
    return stats


def _items(db: Session, org_id: uuid.UUID, rows: list[ItemRow], accounts: dict[str, Account]) -> dict:
    existing = list(db.scalars(select(StockItem).where(StockItem.organization_id == org_id)))
    by_code = {i.code.strip().lower(): i for i in existing if i.code}
    by_name = {norm(i.name): i for i in existing}
    created = updated = 0
    for r in rows:
        item = (by_code.get(r.code.strip().lower()) if r.code else None) or by_name.get(norm(r.name))
        kind = item_kind(r)
        acc = accounts[item_account(r)] if (r.amount or r.account_code) else accounts.get("217" if kind == GOODS else "211")
        if item is None:
            item = StockItem(organization_id=org_id, code=r.code or _next_code(db, org_id, "I"), name=r.name, unit=r.unit or "buc",
                             account_id=acc.id if acc else None, item_kind=kind)  # fmt: skip
            db.add(item)
            db.flush()
            by_code[item.code.lower()] = item
            by_name[norm(item.name)] = item
            created += 1
        else:
            item.name, item.unit, item.item_kind = r.name, r.unit or item.unit, kind
            if acc is not None:
                item.account_id = acc.id
            updated += 1
        r.id = item.id
    return {"created": created, "updated": updated, "with_stock": sum(1 for r in rows if r.amount)}


def _persons(db: Session, org_id: uuid.UUID, rows: list[PersonRow]) -> dict:
    existing = list(db.scalars(select(Person).where(Person.organization_id == org_id)))
    by_tab = {p.tab_number: p for p in existing if p.tab_number}
    by_idnp = {crypto.decrypt(p.idnp_enc): p for p in existing}
    created = updated = 0
    for r in rows:
        person = (by_tab.get(r.tab_number) if r.tab_number else None) or by_idnp.get(r.idnp)
        if person is None:
            if r.tab_number and r.tab_number in by_tab:
                raise ImportFormatError(f"Numărul tabelar {r.tab_number} e deja al altei persoane")
            person = Person(organization_id=org_id, full_name=r.full_name, idnp_enc=crypto.encrypt(r.idnp),
                            birth_date=r.birth_date, gender=r.gender, tab_number=r.tab_number)  # fmt: skip
            db.add(person)
            created += 1
        else:
            person.full_name = r.full_name
            person.idnp_enc = crypto.encrypt(r.idnp)
            person.birth_date = r.birth_date or person.birth_date
            person.gender = r.gender or person.gender
            person.tab_number = r.tab_number or person.tab_number
            updated += 1
        by_idnp[r.idnp] = person
        if person.tab_number:
            by_tab[person.tab_number] = person
    db.flush()
    return {"created": created, "updated": updated}


def _first_of_next_month(d: date) -> date:
    return date(d.year + d.month // 12, d.month % 12 + 1, 1)


def _assets(db: Session, org_id: uuid.UUID, rows: list[AssetRow], accounts: dict[str, Account]) -> dict:
    existing = {a.inventory_no.strip().lower(): a for a in db.scalars(select(FixedAsset).where(FixedAsset.organization_id == org_id))}
    created = updated = 0
    for r in rows:
        acc, dep = asset_accounts(r)
        asset = existing.get(r.inventory_no.strip().lower())
        values = {"name": r.name, "useful_life_months": r.useful_life_months, "commissioning_date": r.commissioning_date,
                  "depreciation_start": _first_of_next_month(r.commissioning_date) if r.commissioning_date else None,
                  "account_id": accounts[acc].id if acc in accounts else None,
                  "depreciation_account_id": accounts[dep].id if dep in accounts else None}  # fmt: skip
        if r.initial_cost:
            values["initial_cost"] = r.initial_cost
        if asset is None:
            asset = FixedAsset(organization_id=org_id, inventory_no=r.inventory_no, initial_cost=r.initial_cost, status="in_use",
                               **{k: v for k, v in values.items() if k != "initial_cost"})  # fmt: skip
            db.add(asset)
            existing[r.inventory_no.strip().lower()] = asset
            created += 1
        else:
            for k, v in values.items():
                if v is not None:
                    setattr(asset, k, v)
            updated += 1
        db.flush()
        r.id = asset.id
    return {"created": created, "updated": updated}


def registers_preview(db: Session, org_id: uuid.UUID, parsed: ParsedExport, known_codes: set[str]) -> dict:
    items = list(db.scalars(select(StockItem).where(StockItem.organization_id == org_id)))
    codes, names = {i.code.strip().lower() for i in items if i.code}, {norm(i.name) for i in items}
    inv = {a.inventory_no.strip().lower() for a in db.scalars(select(FixedAsset).where(FixedAsset.organization_id == org_id))}
    tabs = {p.tab_number for p in db.scalars(select(Person).where(Person.organization_id == org_id)) if p.tab_number}
    return {
        "items": {"total": len(parsed.items),
                  "new": sum(not ((i.code and i.code.strip().lower() in codes) or norm(i.name) in names) for i in parsed.items),
                  "amount": str(sum((i.amount or 0 for i in parsed.items), 0)),
                  "rows": [{"code": i.code, "name": i.name, "unit": i.unit, "quantity": str(i.quantity) if i.quantity is not None else None,
                            "amount": str(i.amount) if i.amount is not None else None} for i in parsed.items[:200]]},  # fmt: skip
        "persons": {"total": len(parsed.persons), "new": sum(not (p.tab_number and p.tab_number in tabs) for p in parsed.persons),
                    "rows": [{"name": p.full_name, "idnp": crypto.mask(p.idnp), "tab_number": p.tab_number} for p in parsed.persons[:200]]},  # fmt: skip
        "assets": {"total": len(parsed.assets), "new": sum(a.inventory_no.strip().lower() not in inv for a in parsed.assets),
                   "initial_cost": str(sum((a.initial_cost for a in parsed.assets), 0)),
                   "accumulated": str(sum((a.accumulated for a in parsed.assets), 0)),
                   "rows": [{"inventory_no": a.inventory_no, "name": a.name, "initial_cost": str(a.initial_cost),
                             "accumulated": str(a.accumulated)} for a in parsed.assets[:200]]},  # fmt: skip
        "register_unknown_accounts": sorted(_needed_accounts(parsed) - known_codes),
    }
