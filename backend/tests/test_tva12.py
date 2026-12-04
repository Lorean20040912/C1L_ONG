"""TVA12: exportul XML din registrele TVA reproduce declarația reală anonimizată (octombrie 2026).

Setul de test se reconstituie din exemplul docs/exemple-fisc/tva12_2026-10_anonim.xml: fiecare factură din anexe
devine rânduri în registrul facturilor fiscale (`vat_invoices`); facturile eliberate cu două cote (20% și 8%) au câte un
rând de registru pe cotă (aceeași serie / număr), cu bazele și TVA alese astfel încât sumele pe cote să fie cele din
table1 (row2t, row4t). Rândurile se inserează direct, cu TVA explicit, ca la un import din 1C (TVA-ul facturii reale
nu se obține întotdeauna din cota × baza pe cent). Facturile din noiembrie incluse în octombrie au `tax_period`.

Ipoteza row18t (TVA nedeductibilă = ajustarea proporțională din reglementare): setul are o livrare neimpozabilă și
achiziții cu folosire mixtă alese așa încât proporția să dea 465,72, cifra din exemplu.
"""

import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from xml.etree import ElementTree as ET

import pytest

from app.catalogs.models import Counterparty
from app.l6 import vat
from app.l6.models import VatInvoice
from app.service_admin.models import OrganizationProfile
from tests.conftest import auth_headers, make_org, make_user
from tests.xml_structure import EXAMPLES

EXAMPLE = EXAMPLES / "tva12_2026-10_anonim.xml"
CENT = Decimal("0.01")
PERIOD = date(2026, 10, 1)


def _cents(x: Decimal) -> Decimal:
    return x.quantize(CENT, ROUND_HALF_UP)


def _example_rows(root: ET.Element, table: str) -> list[dict]:
    return [{c.tag: (c.text or "").strip() for c in row} for row in root.find(table).findall("row")]


def _split_issued(rows: list[dict]) -> list[tuple[dict, Decimal, Decimal, Decimal, Decimal]]:
    """Pentru fiecare factură emisă: (rând, baza 20%, TVA 20%, baza 8%, TVA 8%), cu sumele pe cote din table1."""
    target_b8, target_v8 = Decimal("17161.80"), Decimal("1372.80")
    mixed = [r for r in rows if Decimal(r["sumTotFact"]) != _cents(Decimal(r["valFact"]) * Decimal("0.2"))]
    pool = sum((Decimal(r["valFact"]) for r in mixed), Decimal(0))
    b8s = [_cents(Decimal(r["valFact"]) * target_b8 / pool) for r in mixed]
    b8s[-1] += target_b8 - sum(b8s)  # restul pe ultima factură: Σ baza 8% exactă
    v8s = [_cents(b * Decimal("0.08")) for b in b8s]
    v8s[-1] += target_v8 - sum(v8s)  # Σ TVA 8% exactă
    out = []
    by_id = {id(r): (b, v) for r, b, v in zip(mixed, b8s, v8s, strict=True)}
    for r in rows:
        base, vat_total = Decimal(r["valFact"]), Decimal(r["sumTotFact"])
        b8, v8 = by_id.get(id(r), (Decimal(0), Decimal(0)))
        out.append((r, base - b8, vat_total - v8, b8, v8))
    return out


@pytest.fixture
def tva12(db):
    example = ET.fromstring(EXAMPLE.read_bytes())
    user = make_user(db, "contabil@exemplu.md")
    org = make_org(db, user, example.findtext("name"))
    org.idno, org.vat_code = example.findtext("fiscal"), example.findtext("regnumber")
    org.vat_payer_from = date(2020, 1, 1)
    org.director_name, org.chief_accountant_name = example.findtext("group4/directorT"), example.findtext("group5/contabilT")
    db.add(OrganizationProfile(organization_id=org.id, legal_address=example.findtext("adres")))
    parties: dict[str, Counterparty] = {}

    def party(tin: str) -> Counterparty | None:
        if len(tin) != 13:  # „000000000000001” — cumpărător fără IDNO, nu se salvează
            return None
        if tin not in parties:
            parties[tin] = Counterparty(organization_id=org.id, name=f"Partener {tin}", idno=tin)
            db.add(parties[tin])
            db.flush()
        return parties[tin]

    def add(direction, row, base, vat_amount, rate, late_in_period=True, **extra):
        d = datetime.strptime(row["dataEliberarii"], "%d.%m.%Y").date()
        cp = party(row.get("tinFurniz") or row.get("tinCump") or "")
        db.add(VatInvoice(
            organization_id=org.id, direction=direction, kind=extra.pop("kind", "regular"), series=row["seriaFact"],
            number=row["nrFact"], issue_date=d, counterparty_id=cp.id if cp else None, base=base,
            vat_rate=Decimal(rate), vat_amount=vat_amount, status=extra.pop("status", "posted"),
            tax_period=PERIOD if late_in_period and (d.year, d.month) != (2026, 10) else None, **extra))  # fmt: skip

    received = _example_rows(example, "dinamicTable")
    for r in received:
        base, v = Decimal(r["valFact"]), Decimal(r["sumTotFact"])
        add("received", r, base, v, 20 if v / base > Decimal("0.14") else 8, common_use=True)
    for r, b20, v20, b8, v8 in _split_issued(_example_rows(example, "dinamicTable1")):
        if b20:
            add("issued", r, b20, v20, 20)
        if b8:
            add("issued", r, b8, v8, 8)
    # livrare neimpozabilă (nu apare în anexe) care dă proporția: nedeductibil = TVA achiziții × E / (impozabil + E)
    taxable = Decimal(example.findtext("table1/row9t/ndsSum9t"))
    deductible = Decimal(example.findtext("table1/row11t/sum11t"))
    want = Decimal(example.findtext("table1/row18t/sum18t"))
    exempt = next(Decimal(e) / 100 for e in range(1, 3_000_000) if _cents(deductible * (Decimal(e) / 100) / (taxable + Decimal(e) / 100)) == want)
    add("issued", {"dataEliberarii": "20.10.2026", "seriaFact": "AAA", "nrFact": "000000009999"}, exempt, Decimal(0), 0, kind="exempt")
    # facturi care NU trebuie să intre: ciornă, anulată, din altă lună fără tax_period
    db.flush()
    probe = {"dataEliberarii": "15.10.2026", "seriaFact": "ZZZ", "nrFact": "1"}
    add("issued", probe, Decimal(100), Decimal(20), 20, status="draft")
    add("issued", {**probe, "nrFact": "2"}, Decimal(100), Decimal(20), 20, status="cancelled")
    add("issued", {**probe, "dataEliberarii": "15.11.2026", "nrFact": "3"}, Decimal(100), Decimal(20), 20, late_in_period=False)
    add("received", {**probe, "dataEliberarii": "15.09.2026", "nrFact": "4", "tinFurniz": "2000000000001"}, Decimal(100), Decimal(20), 20, late_in_period=False)
    db.flush()
    return user, org


def _get(client, user, org, year=2026, month=10, path="tva12.xml"):
    return client.get(f"/organizations/{org.id}/reports/{path}?year={year}&month={month}", headers=auth_headers(user))


def _decode(content: bytes) -> str:
    return content.decode("windows-1251")


def test_tva12_codificare_si_format(client, tva12):
    user, org = tva12
    r = _get(client, user, org)
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"].endswith('tva12_2026-10.xml"')
    assert r.content.startswith(b'<?xml version="1.0" encoding="windows-1251"?>\r\n<dec TypeName="TVA12">\r\n\t<fiscal>')
    assert "<name>SRL EXEMPLU</name>" in _decode(r.content)


def test_tva12_table1_rand_cu_rand(client, tva12):
    user, org = tva12
    got = ET.fromstring(_get(client, user, org).content)
    want = ET.fromstring(EXAMPLE.read_bytes())
    for row in want.find("table1"):
        g = got.find(f"table1/{row.tag}")
        assert g is not None, row.tag
        assert [(c.tag, c.text or "") for c in g] == [(c.tag, c.text or "") for c in row], row.tag
    for tag in ("fiscal", "regnumber", "name", "adres", "peroidnalog/datefisc", "group3t/classDohodT", "group3t/codParag",
                "liberIs", "group4/directorT", "group5/contabilT", "group6/director", "group7/contabil", "group8/director",
                "group9/contabil", "NakladPrimit", "NakladEliberat"):
        assert got.findtext(tag) == want.findtext(tag), tag


@pytest.mark.parametrize("table", ["dinamicTable", "dinamicTable1"])
def test_tva12_anexele_rand_cu_rand(client, tva12, table):
    user, org = tva12
    got = ET.fromstring(_get(client, user, org).content)
    want = ET.fromstring(EXAMPLE.read_bytes())
    g_rows, w_rows = _example_rows(got, table), _example_rows(want, table)
    assert len(g_rows) == len(w_rows)
    for n, (g, w) in enumerate(zip(g_rows, w_rows, strict=True), 1):
        assert g == w, f"{table}, rândul {n}"  # numărul facturii: fără spațiile de umplere din export
    assert [(c.tag, c.text) for c in got.find(f"{table}/total")] == [(c.tag, c.text) for c in want.find(f"{table}/total")]
    assert [r.get("line") for r in got.find(table).findall("row")] == [r.get("line") for r in want.find(table).findall("row")]


def test_tva12_textul_complet_identic_cu_exemplul(client, tva12):
    """Aceleași octeți ca exemplul (windows-1251, CRLF, tab-uri), în afara spațiilor de umplere din <nrFact>."""
    user, org = tva12
    want = re.sub(r"(<nrFact>\s*\S+?)\s+(</nrFact>)", r"\1\2", _decode(EXAMPLE.read_bytes()))
    assert _decode(_get(client, user, org).content) == want


def test_tva12_previzualizare_si_sume_de_control(client, tva12):
    user, org = tva12
    body = _get(client, user, org, path="tva12/preview").json()
    assert body["balanced"] is True, body["checks"]
    rows = {r["code"]: r for r in body["rows"]}
    assert (rows["row9t"]["base"], rows["row9t"]["vat"]) == ("50655.15", "8071.25")
    assert (rows["row11t"]["base"], rows["row11t"]["vat"]) == ("38762.30", "5779.69")
    assert rows["row14t"]["vat"] == "2757.28" and rows["row15t"]["vat"] == "8536.97" and rows["row18t"]["vat"] == "465.72"
    assert len(body["received"]) == 54 and len(body["issued"]) == 33
    assert any("neimpozabil" in w or "exempt" in w for w in body["warnings"])


def test_tva12_luna_goala_si_validari(client, tva12):
    user, org = tva12
    r = _get(client, user, org, month=1)
    assert r.status_code == 200
    root = ET.fromstring(r.content)
    assert root.findtext("NakladPrimit") == "0" and root.find("dinamicTable/total/totCol5").text == "0.00"
    assert root.find("table1/row9t/ndsSum9t").text is None  # fără livrări: câmpul rămâne gol, ca în exemplu
    assert _get(client, user, org, month=13).status_code == 422
    assert client.get(f"/organizations/{org.id}/reports/tva12.xml?year=2026&month=10").status_code == 401


def test_tva12_perioada_fiscala_in_registru(client, tva12):
    """`tax_period` mută factura în declarația lunii; reglementarea și lista facturilor urmează aceeași regulă."""
    user, org = tva12
    rows = client.get(f"/organizations/{org.id}/vat/invoices?year=2026&month=10", headers=auth_headers(user)).json()
    assert any(r["issue_date"] == "2026-11-07" and r["tax_period"] == "2026-10-01" for r in rows)
    assert not any(r["number"] == "3" and r["series"] == "ZZZ" for r in rows)  # 15.11 fără tax_period → noiembrie
    prepared = client.get(f"/organizations/{org.id}/vat/settlement/2026/10", headers=auth_headers(user)).json()
    assert prepared["collected"] == "8071.25" and prepared["nondeductible"] == "465.72"
    assert vat.normalize_period(date(2026, 10, 17)) == date(2026, 10, 1)


def test_tva12_izolare_pe_organizatie(client, db, tva12):
    user, org = tva12
    other = make_user(db, "alt@exemplu.md")
    other_org = make_org(db, other, "AO Alta")
    body = _get(client, other, other_org, path="tva12/preview").json()
    assert body["received"] == [] and body["issued"] == []
    assert _get(client, other, org).status_code in (401, 403, 404)


def test_tva12_diacriticele_se_scriu_fara_semn(db):
    from app.regulated.tva12 import _ascii

    assert _ascii("mun. Chișinău, str. Ștefan cel Mare, nr. 5 ț") == "mun. Chisinau, str. Stefan cel Mare, nr. 5 t"
    assert _ascii(None) == ""


def test_factura_fiscala_cu_perioada_fiscala_prin_api(client, db):
    user = make_user(db, "contabil2@exemplu.md")
    org = make_org(db, user, "SRL Tau")
    body = {"direction": "issued", "kind": "regular", "series": "AAA", "number": "10", "issue_date": "2026-11-06",
            "base": "100.00", "vat_rate": "20", "tax_period": "2026-10-17"}  # ziua se normalizează la 1
    r = client.post(f"/organizations/{org.id}/vat/invoices?post=true&accounting=false", json=body, headers=auth_headers(user))
    assert r.status_code == 201, r.text
    assert r.json()["tax_period"] == "2026-10-01" and r.json()["vat_amount"] == "20.00"
    oct_rows = client.get(f"/organizations/{org.id}/vat/invoices?year=2026&month=10", headers=auth_headers(user)).json()
    nov_rows = client.get(f"/organizations/{org.id}/vat/invoices?year=2026&month=11", headers=auth_headers(user)).json()
    assert len(oct_rows) == 1 and nov_rows == []
    xml = _get(client, user, org).content.decode("windows-1251")
    assert "<number>1</number>" in xml and "<nrFact>10</nrFact>" in xml and "<dataEliberarii>06.11.2026</dataEliberarii>" in xml
