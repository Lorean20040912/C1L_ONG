"""Rulează facturile de test prin cititorul AI configurat (cheia din .env, nu se afișează) și le compară cu răspunsul
corect: furnizor, IDNO, serie/număr, dată, total, TVA, rânduri (număr, sume, cote) și felul rândurilor după clasificare.

Folosire:  python -m tools.facturi_test.evaluate --dir /tmp/facturi [--model gemini-3.5-flash] [--jobs 4]
"""

import argparse
import json
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

from app.ai.classify import norm
from app.ai.invoice_lines import build_plan, dec
from app.ai.providers import AIError, get_invoice_reader


def _eq(a, b, tol=Decimal("0.02")) -> bool:
    a, b = dec(a), dec(b)
    return a is not None and b is not None and abs(a - b) <= tol


def check(truth: dict, got: dict) -> dict:
    total = Decimal(truth["total"])
    res = {
        "idno": str(got.get("supplier_idno") or "").replace(" ", "") == truth["supplier_idno"],
        "number": str(got.get("doc_number") or "").lstrip("0") == truth["number"].lstrip("0"),
        "series": truth["layout"] == "simpla" or str(got.get("series") or "").upper() == truth["series"],
        "date": str(got.get("doc_date") or "") == truth["doc_date"],
        "total": _eq(got.get("total_amount"), total),
        "vat": truth["layout"] == "simpla" or _eq(got.get("vat_total"), truth["vat_total"]),
        "supplier": norm(truth["supplier_name"]).replace("srl", "").strip()[:8] in norm(str(got.get("supplier_name") or "")),
    }
    lines = got.get("lines") or []
    tl = truth["lines"]
    res["n_lines"] = len(lines) == len(tl)
    plan = build_plan(got, total, payer=truth["vat_payer"], threshold=Decimal("12000"), trade=truth["buyer_trade"])
    res["sum_ok"] = not any("diferă de totalul" in w for w in plan.warnings)
    ok_amounts = ok_kinds = 0
    kind_errors = []
    for i, t in enumerate(tl):
        if i < len(plan.lines):
            pl = plan.lines[i]
            ok_amounts += _eq(pl.amount, t["gross"], Decimal("1.00"))
            if pl.kind == t["kind"]:
                ok_kinds += 1
            else:
                kind_errors.append(f"{t['description']} → {pl.kind} (corect {t['kind']}; {pl.reason})")
    res["line_amounts"] = ok_amounts == len(tl)
    # denumirea (fără diacritice și semne; o greșeală mică de citire e tolerată), cantitatea, prețul unitar
    import difflib

    got_lines = [ln for ln in lines if isinstance(ln, dict)]
    names = qty = price = 0
    for g, t in zip(got_lines, tl, strict=False):
        names += difflib.SequenceMatcher(None, norm(str(g.get("description") or "")), norm(t["description"])).ratio() >= 0.9
        qty += _eq(g.get("quantity"), t["quantity"], Decimal("0.001"))
        price += _eq(g.get("unit_price"), t["unit_price"], Decimal("0.01"))
    res["names"] = names == len(tl)
    res["qty_price"] = qty == len(tl) and price == len(tl)
    # un rând pe cotă TVA: câte rânduri rămân față de câte cote are factura
    gp = build_plan(got, total, payer=truth["vat_payer"], threshold=Decimal("12000"), trade=truth["buyer_trade"], group_by_vat=True)
    res["grouped_rows"] = len(gp.lines) == len({(t["vat_rate"], t["kind"] if t["kind"] in ("fixed_asset", "low_value_item", "service")
                                                  else "bunuri") for t in tl})
    res["grouped_total"] = sum((p.amount for p in gp.lines), Decimal(0)) == total
    res["kinds"] = ok_kinds == len(tl)
    # felul se măsoară și separat de citire (aceleași rânduri corecte, doar clasificarea)
    ideal = {"lines": [{"description": t["description"], "quantity": t["quantity"], "unit_price": t["unit_price"],
                        "vat_rate": t["vat_rate"], "net_amount": t["net"], "gross_amount": t["gross"]} for t in tl]}  # fmt: skip
    ip = build_plan(ideal, total, payer=truth["vat_payer"], threshold=Decimal("12000"), trade=truth["buyer_trade"])
    res["kinds_ideal"] = all(p.kind == t["kind"] for p, t in zip(ip.lines, tl, strict=False))
    return {"ok": res, "kind_errors": kind_errors, "lines_got": len(lines), "lines_true": len(tl), "warnings": plan.warnings}


def run(folder: Path, model: str | None, jobs: int, limit: int | None) -> None:
    from app.core.config import get_settings

    if model:
        get_settings().gemini_model = model  # type: ignore[misc]
    reader = get_invoice_reader()
    index = json.loads((folder / "index.json").read_text())[:limit]
    out_dir = folder / f"res_{model or 'default'}"
    out_dir.mkdir(exist_ok=True)

    def one(t):
        cache = out_dir / f"{t['key']}.got.json"
        if cache.exists():
            got = json.loads(cache.read_text())
        else:
            for attempt in range(4):
                try:
                    got = reader.read((folder / t["file"]).read_bytes(), t["mime"])
                    break
                except AIError as exc:
                    if attempt == 3:
                        return t, {"error": str(exc)}
                    time.sleep(10 * (attempt + 1))
            cache.write_text(json.dumps(got, ensure_ascii=False, indent=1))
        return t, got

    stats: Counter = Counter()
    by_variant: dict[str, Counter] = {}
    report = []
    with ThreadPoolExecutor(jobs) as ex:
        for t, got in ex.map(one, index):
            if "error" in got:
                stats["error"] += 1
                report.append({"key": t["key"], "error": got["error"]})
                continue
            r = check(t, got)
            stats["n"] += 1
            v = by_variant.setdefault(t["variant"], Counter())
            v["n"] += 1
            for k, ok in r["ok"].items():
                stats[k] += ok
                v[k] += ok
            report.append({"key": t["key"], "variant": t["variant"], "layout": t["layout"], **r})
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    n = stats["n"] or 1
    print(f"facturi: {stats['n']} (erori AI: {stats['error']})")
    for k in ("supplier", "idno", "series", "number", "date", "total", "vat", "n_lines", "sum_ok", "line_amounts", "names", "qty_price",
              "kinds", "kinds_ideal", "grouped_rows", "grouped_total"):
        print(f"  {k:13} {stats[k]:4}/{stats['n']}  {100 * stats[k] / n:5.1f}%")
    for var, v in by_variant.items():
        print(f"  [{var}] n={v['n']} total={v['total']} rânduri={v['n_lines']} sume={v['line_amounts']} fel={v['kinds']}")
    bad = [r for r in report if "ok" in r and not all(r["ok"].values())]
    for r in bad[:25]:
        fails = [k for k, ok in r["ok"].items() if not ok]
        print(" ✗", r["key"], r["variant"], r["layout"], fails, f"rânduri {r['lines_got']}/{r['lines_true']}", r["kind_errors"][:2], r["warnings"][:1])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="/tmp/facturi")
    ap.add_argument("--model")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    run(Path(a.dir), a.model, a.jobs, a.limit)
    sys.exit(0)
