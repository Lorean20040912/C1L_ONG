"""Actualizarea registrelor din datele deschise (dataset.gov.md, CKAN): `python -m app.registry.update`.

Se descarcă ultima versiune a fiecărui set (ASP publică săptămânal; SFS — lista anuală a plătitorilor de TVA
și listele trimestriale ale celor anulați) și se încarcă în `registry_companies`. Fără internet, fișierele
se pot da local: `python -m app.registry.update --rsud company.xlsx --rson rson.xlsx --vat lista.pdf`.
"""

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from app.registry import importer

CKAN = "https://dataset.gov.md/api/3/action/package_show?id="
DATASETS = {
    "rsud": "11736-date-din-registrul-de-stat-al-unitatilor-de-drept-privind-intreprinderile-inregistrate-in-repu",
    "rson": "date-din-registrul-de-stat-al-unitatilor-de-drept-privind-organizatiile-necomerciale",
    "vat_payers": "5278-lista-agentilor-economici-platitori-de-tva",
    "vat_cancelled": "5280-lista-agentilor-economici-anulati-ca-platitori-de-tva",
}
TIMEOUT = 300


@dataclass
class Resource:
    name: str
    url: str
    created: str


def _get(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "ContaHub-registry/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — adresa fixă, https
        return r.read()


def resources(kind: str) -> list[Resource]:
    data = json.loads(_get(CKAN + urllib.parse.quote(DATASETS[kind])))["result"]["resources"]
    out = [Resource(r.get("name") or "", r["url"], r.get("created") or "") for r in data if r.get("url")]
    return sorted(out, key=lambda r: r.created)


def download(url: str, folder: str) -> str:
    path = os.path.join(folder, os.path.basename(urllib.parse.urlparse(url).path) or "file")
    req = urllib.request.Request(url, headers={"User-Agent": "ContaHub-registry/1.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r, open(path, "wb") as f:  # noqa: S310
        shutil.copyfileobj(r, f)
    return path


def _as_of(res: Resource) -> date | None:
    m = re.search(r"(\d{2}\.\d{2}\.\d{4})", res.name)
    return importer._date(m.group(1)) if m else None


def update(db: Session, files: dict[str, str] | None = None, log=print) -> dict[str, int]:
    """Încarcă registrele (din fișierele date sau descărcate). Întoarce numărul de rânduri pe sursă."""
    files = files or {}
    counts: dict[str, int] = {}
    with tempfile.TemporaryDirectory() as tmp:
        for kind, reader in (("rsud", importer.read_rsud), ("rson", importer.read_rson)):
            if kind in files:
                path, res = files[kind], importer_resource(files[kind])
            elif files:
                continue
            else:
                res = resources(kind)[-1]
                log(f"• {kind}: descarc „{res.name}”…")
                path = download(res.url, tmp)
            as_of = importer.xlsx_as_of(path) or _as_of(res)
            counts[kind] = importer.import_units(db, reader(path), kind, res.name, as_of)
            db.commit()
            log(f"✓ {kind}: {counts[kind]} unități")
        if "vat" in files or not files:
            if "vat" in files:
                path, res = files["vat"], importer_resource(files["vat"])
            else:
                res = [r for r in resources("vat_payers") if r.url.lower().endswith(".pdf")][-1]
                log(f"• TVA: descarc „{res.name}”…")
                path = download(res.url, tmp)
            as_of, rows = importer.read_vat_pdf(path)
            counts["vat_payers"] = importer.import_vat_payers(db, as_of, rows, res.name)
            db.commit()
            log(f"✓ plătitori TVA la {as_of:%d.%m.%Y}: {len(rows)}" if as_of else f"✓ plătitori TVA: {len(rows)}")
            cancelled = [(p, importer_resource(p)) for p in files.get("vat_cancelled", [])] if files else []
            if not files:
                for r in resources("vat_cancelled"):
                    if r.url.lower().endswith(".pdf") and (not res.created or r.created > res.created):
                        cancelled.append((download(r.url, tmp), r))
            total = 0
            for path, r in cancelled:
                c_as_of, c_rows = importer.read_vat_pdf(path)
                if as_of and c_as_of and c_as_of <= as_of:
                    continue
                total += importer.import_vat_cancelled(db, c_as_of, c_rows, r.name, f"vat_cancelled:{r.name}"[:120])
            db.commit()
            counts["vat_cancelled"] = total
            log(f"✓ anulați ca plătitori TVA după listă: {total}")
    return counts


def importer_resource(path: str) -> Resource:
    return Resource(os.path.basename(path), path, "")


def main() -> None:
    p = argparse.ArgumentParser(description="Actualizează registrele publice (ASP, SFS TVA) pentru căutarea după IDNO")
    p.add_argument("--rsud", help="fișierul XLSX al întreprinderilor (ASP)")
    p.add_argument("--rson", help="fișierul XLSX al organizațiilor necomerciale (ASP)")
    p.add_argument("--vat", help="lista PDF a plătitorilor de TVA (SFS)")
    p.add_argument("--vat-cancelled", nargs="*", default=[], help="listele PDF ale celor anulați ca plătitori TVA")
    a = p.parse_args()
    files: dict = {k: v for k, v in (("rsud", a.rsud), ("rson", a.rson), ("vat", a.vat)) if v}
    if a.vat_cancelled:
        files["vat_cancelled"] = a.vat_cancelled
    from app.core.db import SessionLocal

    with SessionLocal() as db:
        try:
            update(db, files)
        except OSError as exc:
            sys.exit(f"✗ Nu s-a putut descărca: {exc}. Dați fișierele local (--rsud / --rson / --vat).")


if __name__ == "__main__":
    main()
