"""Auto-identificarea după IDNO din registrele publice (ASP + lista SFS a plătitorilor de TVA).

Datele sunt fictive (IDNO 10999…); fișierele se generează aici în formatul celor de pe dataset.gov.md."""

from datetime import date

import openpyxl
from sqlalchemy import select

from app.models import Counterparty, Organization, OrganizationProfile
from app.registry import importer
from app.registry.service import lookup
from tests.conftest import auth_headers, make_org, make_user

SRL, SRL_TVA, II, GT, AO = "1099900000011", "1099900000022", "1099900000033", "1099900000044", "1099900000055"


def _xlsx(path, title, header, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append([title])
    ws.append(header)
    for r in rows:
        ws.append(r)
    wb.save(path)


def _load(db, tmp_path):
    rsud = tmp_path / "company.xlsx"
    _xlsx(rsud, "Lista întreprinderilor (starea pînă la 14.12.2026)",
          ["IDNO/ Cod fiscal", "Data înregistrării", "Denumirea completă", "Forma org./jurid.", "Adresa", "CUATM",
           "Lista conducătorilor", "Fondatori", "Genuri nelicențiate", "Genuri licențiate", "Data lichidării"],
          [[int(SRL), "05.03.2020", "Societatea cu Răspundere Limitată «ALFA TEST»", "Societate cu răspundere limitată",
            "MD-2001, mun. Chişinău, str. Testului 1", 100, "POPESCU ION [Administrator]", "x", "47.11", None, None],
           [int(SRL_TVA), "10.01.2019", "Societatea cu Răspundere Limitată «BETA TVA»", "Societate cu răspundere limitată",
            "MD-3100, mun. Bălţi, str. Probei 2", 300, "RUSU ANA [Administrator]", "x", "46.90", None, None],
           [int(II), "01.06.2021", "Întreprinderea Individuală «GAMA»", "Întreprindere individuală",
            "MD-6801, or. Ialoveni", 5501, "CODREANU VASILE [Conducător]", "x", "95.21", None, None],
           [int(GT), "12.02.2015", "Gospodăria Ţărănească «DELTA»",
            "Întreprindere individuală în agricultură (gospodăria ţărănească, de fermier)",
            "MD-6201, s. Testeni, r. Orhei", 6401, "MORARU PETRU [Conducător]", "x", "01.11", None, None],
           [None, "01.01.1995", "Veche fără IDNO", "SRL", "", None, None, None, None, None, None]])  # fmt: skip
    rson = tmp_path / "rson.xlsx"
    _xlsx(rson, "Organizațiile necomerciale (starea pînă la 14.12.2026)",
          ["IDNO", "Data înregistrării", "Forma juridică", "Denumirea", "CUATM", "Adresa", "Conducător", "Data lichidării"],
          [[int(AO), "20.09.2010", "Asociaţie obştească", "Asociaţia Obştească «EPSILON»", 100, "mun. Chişinău",
            "LUNGU MARIA", None]])  # fmt: skip
    assert importer.xlsx_as_of(str(rsud)) == date(2026, 12, 14)
    n = importer.import_units(db, importer.read_rsud(str(rsud)), "rsud", "company.xlsx", date(2026, 12, 14))
    assert n == 4  # rândul fără IDNO e sărit
    importer.import_units(db, importer.read_rson(str(rson)), "rson", "rson.xlsx", date(2026, 12, 14))
    lines = [f"1 {SRL_TVA} \"BETA TVA\" S.R.L. 01.03.2019", f"2 {AO} AO EPSILON 01.01.2020"]
    vat = [(m.group(1), m.group(2), importer._date(m.group(3))) for m in map(importer.VAT_LINE.match, lines)]
    importer.import_vat_payers(db, date(2025, 12, 31), vat, "tva.pdf")
    importer.import_vat_cancelled(db, date(2026, 3, 31), [(AO, "AO", date(2026, 2, 1))], "anulati.pdf", "vat_cancelled_1")
    db.flush()


def test_tipul_entitatii_dupa_forma():
    assert importer.entity_type_of("Societate cu răspundere limitată") == "srl"
    assert importer.entity_type_of("Întreprindere individuală") == "ii"
    assert importer.entity_type_of("Întreprindere individuală în agricultură (gospodăria ţărănească, de fermier)") == "gt"
    assert importer.entity_type_of("Societate pe acţiuni") == "sa"
    assert importer.entity_type_of("Asociaţie obştească", "rson") == "ngo_association"
    assert importer.entity_type_of("Fundaţie", "rson") == "ngo_foundation"
    m = importer.VAT_LINE.match('21896 1024600006742 "DASCAL TENSAI" S.R.L. 01.03.2024')
    assert m and m.group(1) == "1024600006742" and m.group(3) == "01.03.2024"


def test_cautare_dupa_idno_pe_tipuri(client, db, tmp_path):
    _load(db, tmp_path)
    exp = {SRL: ("srl", False), SRL_TVA: ("srl", True), II: ("ii", False), GT: ("gt", False), AO: ("ngo_association", False)}
    for idno, (kind, vat) in exp.items():
        info = lookup(db, idno)
        assert info.entity_type == kind and info.vat_payer is vat, (idno, info)
    assert lookup(db, GT).cuatm == "6401" and lookup(db, GT).director == "MORARU PETRU"
    u = make_user(db, "r@exemplu.md")
    r = client.get(f"/registry/idno/{SRL_TVA}", headers=auth_headers(u))
    assert r.status_code == 200
    body = r.json()
    assert body["name"].endswith("«BETA TVA»") and body["vat_payer"] and body["vat_registered_on"] == "2019-03-01"
    assert client.get("/registry/idno/1099900000099", headers=auth_headers(u)).status_code == 404
    assert client.get("/registry/idno/123", headers=auth_headers(u)).status_code == 422
    st = client.get("/registry/status", headers=auth_headers(u)).json()
    assert st


def test_registrul_neincarcat_404(client, db):
    u = make_user(db, "r@exemplu.md")
    r = client.get(f"/registry/idno/{SRL}", headers=auth_headers(u))
    assert r.status_code == 404


def test_contrapartida_din_registru(client, db, tmp_path):
    _load(db, tmp_path)
    u = make_user(db, "r@exemplu.md")
    org = make_org(db, u, "Org test")
    h = auth_headers(u)
    r = client.get(f"/organizations/{org.id}/counterparties/lookup?q={II}", headers=h)
    assert r.status_code == 200 and r.json()["registry"]["name"] == "Întreprinderea Individuală «GAMA»"
    r = client.post(f"/organizations/{org.id}/l2/counterparties/quick", json={"idno": GT, "kind": "supplier"}, headers=h)
    assert r.status_code == 201, r.text
    cp = db.scalar(select(Counterparty).where(Counterparty.organization_id == org.id, Counterparty.idno == GT))
    assert cp.name == "Gospodăria Ţărănească «DELTA»" and cp.director == "Moraru Petru" and "Orhei" in cp.address


def test_asistentul_completeaza_din_registru(client, db, tmp_path):
    _load(db, tmp_path)
    u = make_user(db, "r@exemplu.md")
    r = client.post("/workspaces/wizard", headers=auth_headers(u),
                    json={"name": "Baza", "organization_name": "BETA TVA", "idno": SRL_TVA, "entity_type": "srl",
                          "vat_payer": True})  # fmt: skip
    assert r.status_code == 201, r.text
    org = db.scalar(select(Organization).where(Organization.idno == SRL_TVA))
    assert org.vat_payer_from == date(2019, 3, 1)  # din lista SFS
    assert org.cuatm == "0300" and org.director_name == "Rusu Ana"
    prof = db.scalar(select(OrganizationProfile).where(OrganizationProfile.organization_id == org.id))
    assert "Bălţi" in prof.legal_address and prof.registration_date == date(2019, 1, 10)
