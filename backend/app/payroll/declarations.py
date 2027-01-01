"""BASS (asigurări sociale, CNAS) și CNAM ca declarații proprii, construite din salariile calculate.

Sursa e aceeași ca la IPC21 (`ipc21.build`): Tabelul 2 (evidența nominală CNAS) și coloana 6 din Tabelul 1 (CNAM).
Nu există în repo un format XML separat pentru aceste declarații: ieșirea este tabel / Excel / PDF de verificare;
fișierul depus rămâne IPC21 (XML). Controlul față de IPC21 se face pe totaluri.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.auth.deps import OrgContext
from app.l7.builders import MONTHS_RO, bad
from app.l7.tabular import Col, Row, Table, plain
from app.payroll import ipc21
from app.payroll.service import directed_in_month, period_entries

ZERO = Decimal(0)


def _period(q: dict) -> tuple[int, int]:
    try:
        year = int(q.get("year") or date.today().year)
        month = int(q.get("month") or date.today().month)
    except ValueError:
        raise bad("Anul sau luna nu sunt valide") from None
    if not 1 <= month <= 12 or not 2000 <= year <= 2100:
        raise bad("Anul sau luna nu sunt valide")
    return year, month


def build_bass(db: Session, ctx: OrgContext, q: dict) -> Table:
    """Declarația BASS lunară: evidența nominală a contribuțiilor de asigurări sociale (CNAS) pe persoană."""
    year, month = _period(q)
    rep = ipc21.build(db, ctx.organization_id, year, month)
    cols = [Col("no", "Nr.", "num", 6), Col("name", "Nume, prenume", "text", 30), Col("idnp", "IDNP", "text", 15), Col("cpas", "CPAS", "text", 12),
            Col("from", "De la", "date", 11), Col("to", "Până la", "date", 11), Col("cat", "Categoria", "text", 10), Col("tariff", "Cota, %", "num", 8),
            Col("base", "Baza de calcul", "money", 15), Col("sick", "Indemnizații CNAS", "money", 15), Col("contrib", "Contribuția BASS", "money", 15)]  # fmt: skip
    t = Table("bass", "Declarația BASS — contribuții de asigurări sociale", f"{MONTHS_RO[month]} {year} · {rep.organization.name}", cols, params={k: v for k, v in q.items() if v})
    by_tariff: dict[Decimal, list[Decimal]] = defaultdict(lambda: [ZERO, ZERO])
    for n in rep.nominal:
        t.rows.append(Row({"no": n.no, "name": n.full_name, "idnp": n.idnp, "cpas": n.cpas or "", "from": n.period_start, "to": n.period_end,
                           "cat": n.insured_category or "", "tariff": plain(n.tariff), "base": n.base, "sick": n.sick_benefit, "contrib": n.contribution},
                          drill={"kind": "screen", "screen": "ipc21", "title": f"IPC21 {month:02d}.{year}", "params": {"year": str(year), "month": str(month)}}))  # fmt: skip
        by_tariff[n.tariff][0] += n.base
        by_tariff[n.tariff][1] += n.contribution
    for tariff, (base, contrib) in sorted(by_tariff.items()):
        t.rows.append(Row({"name": f"Total la cota {plain(tariff)}%", "base": base, "contrib": contrib}, bold=True, subtotal=True))
    total_base = sum((n.base for n in rep.nominal), ZERO)
    total_contrib = sum((n.contribution for n in rep.nominal), ZERO)
    t.totals = {"base": total_base, "sick": sum((n.sick_benefit for n in rep.nominal), ZERO), "contrib": total_contrib}
    tariff_contrib = sum((v[1] for v in by_tariff.values()), ZERO)
    stat_contrib = sum(((r.entry.cnas_employer or ZERO) for r in period_entries(db, ctx.organization_id, year, month)
                        if (r.entry.cnas_employer or ZERO) > 0), ZERO)  # fmt: skip
    t.checks = [
        {"label": "Total pe cote = total evidență nominală", "ok": tariff_contrib == total_contrib, "expected": total_contrib, "actual": tariff_contrib},
        {"label": "Contribuția BASS = CNAS angajator al salariilor calculate pentru lună", "ok": stat_contrib == total_contrib, "expected": stat_contrib, "actual": total_contrib},
    ]  # fmt: skip
    for e in rep.errors:
        t.checks.append({"label": e, "ok": False, "expected": None, "actual": None})
    if not rep.nominal:
        t.notes.append("Nu există salarii calculate pentru luna aleasă (Tabelul 2 din IPC21 ia contribuțiile lunii calculate).")
    t.notes.append("Declarația BASS se depune în IPC21 (Tabelul 2, XML). Un format XML separat nu este disponibil în repo: tabelul este ieșire de verificare.")
    return t


def build_cnam(db: Session, ctx: OrgContext, q: dict) -> Table:
    """Declarația CNAM lunară: primele de asigurare medicală reținute de la angajați, pe persoană."""
    year, month = _period(q)
    rep = ipc21.build(db, ctx.organization_id, year, month)
    cols = [Col("no", "Nr.", "num", 6), Col("name", "Nume, prenume", "text", 30), Col("contract", "Contract", "text", 14), Col("gross", "Venit calculat", "money", 15),
            Col("cnam", "Prima CNAM reținută", "money", 16)]  # fmt: skip
    t = Table("cnam", "Declarația CNAM — prime de asigurare medicală", f"{MONTHS_RO[month]} {year} · {rep.organization.name}", cols, params={k: v for k, v in q.items() if v})
    people: dict[str, list] = {}
    for d in directed_in_month(db, ctx.organization_id, year, month):
        r, e = d.row, d.row.entry
        if e.income_code != "SAL":
            continue
        p = people.setdefault(r.person.full_name, [ZERO, ZERO, set()])
        p[0] += d.gross
        p[1] += d.cnam_employee
        p[2].add(r.contract.number)
    for i, (name, (gross, cnam, contracts)) in enumerate(sorted(people.items()), 1):
        t.rows.append(Row({"no": i, "name": name, "contract": ", ".join(sorted(str(c) for c in contracts if c)), "gross": gross, "cnam": cnam},
                          drill={"kind": "screen", "screen": "ipc21", "title": f"IPC21 {month:02d}.{year}", "params": {"year": str(year), "month": str(month)}}))  # fmt: skip
    total_gross = sum((p[0] for p in people.values()), ZERO)
    total_cnam = sum((p[1] for p in people.values()), ZERO)
    t.totals = {"gross": total_gross, "cnam": total_cnam}
    ipc_cnam = rep.total.c6 if rep.total else ZERO
    t.checks = [{"label": "Prima CNAM = total IPC21 (Tabelul 1, coloana 6)", "ok": ipc_cnam == total_cnam, "expected": ipc_cnam, "actual": total_cnam}]
    if not people:
        t.notes.append("Nu există salarii îndreptate către plată în luna aleasă (IPC21 ia salariul în luna plății).")
    t.notes.append("Prima CNAM a angajatorului nu se stochează în calcul; aici apare doar cea reținută de la angajat. Se declară în IPC21 (XML).")
    return t
