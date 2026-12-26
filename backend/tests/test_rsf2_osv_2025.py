"""RSF2 2025: exportul aplicației, pornind de la balanța de verificare 2025 (docs/exemple-fisc/osv_2025_anonim.csv),
trebuie să reproducă rând cu rând cifrele declarației corectate (rsf2_2025_corectat_anonim.xml).

Jurnalul de test (tests/osv_journal.py) reproduce rulajele fiecărui cont din OSV; perechile Dt/Kt sunt cele reale la
conturile care contează pentru RSF2 (6, 7, 351, 341.2, 537) și deterministe în rest.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from sqlalchemy import select

from app.core.enums import DocumentType
from app.documents.models import Document
from app.posting.engine import LineInput, post_document
from app.posting.models import AccountTurnover
from tests.conftest import auth_headers, make_accounts, make_org, make_user
from tests.osv_journal import journal, leaves, read_osv
from tests.xml_structure import EXAMPLES

CORRECTED = EXAMPLES / "rsf2_2025_corectat_anonim.xml"


@pytest.fixture
def osv_org(db):
    user = make_user(db, "contabil@exemplu.md")
    org = make_org(db, user, "AO Delta")
    org.caem, org.sfs_office, org.cuiio, org.director_name = "9499", "DFC Centru", "40000000", "Director Exemplu"
    osv = read_osv()
    acc = make_accounts(db, org, *leaves(osv))
    for n, (debit, credit, amount, when) in enumerate(journal()):
        doc = Document(organization_id=org.id, type=DocumentType.other, doc_number=f"OSV{n:03d}", doc_date=when)
        db.add(doc)
        db.flush()
        post_document(db, organization_id=org.id, document_id=doc.id, user_id=user.id,
                      lines=[LineInput(debit_account_id=acc[debit].id, credit_account_id=acc[credit].id, amount=amount)])  # fmt: skip
    db.flush()
    return user, org


def _rows(root: ET.Element, table: str) -> dict[str, str]:
    return {el.tag: (el.text or "") for el in root.find(f"{table}/row") if el.tag not in ("dela", "pinala", "bilant")}


def _export(client, user, org, **params) -> ET.Element:
    query = "&".join(f"{k}={v}" for k, v in {"year": 2025, **params}.items())
    r = client.get(f"/organizations/{org.id}/reports/rsf2.xml?{query}", headers=auth_headers(user))
    assert r.status_code == 200, r.text
    return ET.fromstring(r.content)


def test_jurnalul_de_test_reproduce_osv(db, osv_org):
    """Balanța de verificare a jurnalului = OSV-ul din fișier (rulaje Dt / Kt pe fiecare cont frunză)."""
    _, org = osv_org
    from app.catalogs.models import Account

    totals = {
        code: (debit, credit)
        for code, debit, credit in db.execute(
            select(Account.code, AccountTurnover.debit, AccountTurnover.credit)
            .join(Account, Account.id == AccountTurnover.account_id)
            .where(AccountTurnover.organization_id == org.id)
        )
    }
    osv = read_osv()
    got: dict[str, list[Decimal]] = {}
    for code, debit, credit in db.execute(
        select(Account.code, AccountTurnover.debit, AccountTurnover.credit)
        .join(Account, Account.id == AccountTurnover.account_id)
        .where(AccountTurnover.organization_id == org.id)
    ):
        acc = got.setdefault(code, [Decimal(0), Decimal(0)])
        acc[0] += debit
        acc[1] += credit
    assert totals
    for code in leaves(osv):
        assert got[code] == [osv[code]["rulaj_debit"], osv[code]["rulaj_credit"]], code


@pytest.mark.parametrize("table", ["table1", "table2", "table3"])
def test_rsf2_reproduce_declaratia_corectata_rand_cu_rand(client, osv_org, table):
    user, org = osv_org
    got = _rows(_export(client, user, org), table)
    want = _rows(ET.fromstring(CORRECTED.read_bytes().lstrip(b"\xef\xbb\xbf")), table)
    # câmpurile pe care declarația le lasă goale (r330c5, r360c5 în varianta veche) au aici valoare; invers nu
    assert {k for k in want if want[k] != ""} <= set(got)
    diff = {k: (got.get(k), want[k]) for k in want if want[k] != "" and got.get(k) != want[k]}
    assert not diff, f"{table}: diferențe (obținut, așteptat): {diff}"
    # nicio celulă în plus față de declarație
    assert not (set(got) - set(want)), set(got) - set(want)


def test_rsf2_diferentele_cont_rand_din_balanta(client, osv_org):
    """Rândurile pomenite în analiză: conturile din OSV → rândurile bilanțului declarației."""
    user, org = osv_org
    t2 = {k: int(v) for k, v in _rows(_export(client, user, org), "table2").items()}
    assert t2["r140c5"] == t2["r141c5"] == 179817  # 234.4: 793 999,70 − 614 182,58 = 179 817,12
    assert t2["r150c5"] == 273370  # 242 (273 207,87) + 244 (162,18) = 273 370,05
    assert t2["r330c5"] == -28470  # 521: sold debitor 28 470,38 (avans plătit) → datorie negativă
    assert t2["r340c5"] == 26293  # 531: 26 293,07
    assert t2["r350c5"] == 3937  # 533: 3 936,63
    assert t2["r360c5"] == -934  # 534: sold debitor 934,28
    assert t2["r310c5"] == 452124  # 537: 452 124,31
    assert t2["r390c5"] == 452949  # 452 949,35 rotunjit o singură dată (nu 452 950 = suma rândurilor rotunjite)
    assert t2["r210c5"] == 238 and t2["r260c5"] == 238  # excedentul anului: 332 (237,82), cu închiderea prin 351 / 336
    assert t2["r190c5"] == t2["r400c5"] == 453187  # activ = pasiv


def test_rsf2_varianta_clasica_pastreaza_anexele_completate(client, osv_org):
    user, org = osv_org
    root = _export(client, user, org, variant="classic")
    t3 = {k: int(v) for k, v in _rows(root, "table3").items()}
    assert (t3["r010c4"], t3["r020c4"], t3["r040c4"], t3["r050c4"], t3["r110c4"]) == (286046, 286046, 702, 464, 238)
    t1 = {k: int(v) for k, v in _rows(root, "table1").items()}
    assert t1["r160c7"] == 238  # excedentul anului în fondul de autofinanțare
    # granturile în r030: trecerea 537.3 → 537.1 (304 705,87) nu e majorare / diminuare; față de declarația inițială
    # (793 999 / 341 875 / 452 124) rămâne o diferență de 1 leu din rotunjire (Kt 537.3 = 793 999,70)
    assert (t1["r030c5"], t1["r030c6"], t1["r030c7"]) == (794000, 341875, 452125)
    assert int({k: v for k, v in _rows(root, "table2").items()}["r210c5"]) == 238  # bilanțul e același în ambele variante


def test_rsf2_previzualizare_corectata_cu_sume_de_control(client, osv_org):
    user, org = osv_org
    body = client.get(f"/organizations/{org.id}/reports/rsf2/preview?year=2025", headers=auth_headers(user)).json()
    assert body["variant"] == "corrected" and body["balanced"] is True, [c for c in body["checks"] if not c["ok"]]
    assert client.get(f"/organizations/{org.id}/reports/rsf2/preview?year=2025&variant=x", headers=auth_headers(user)).status_code == 422
