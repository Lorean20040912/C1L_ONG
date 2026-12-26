"""Felul rândurilor facturii primite (MF / OMVSD / materiale / mărfuri / servicii) și rândurile pe cote de TVA."""

from decimal import Decimal as D

import pytest

from app.ai.classify import FIXED_ASSET, GOODS, LOW_VALUE, MATERIAL, SERVICE, classify
from app.ai.invoice_lines import build_plan

CASES = [
    # denumire, valoarea unitară, comerț, felul așteptat
    ("Laptop Lenovo ThinkPad E14 Gen 5, 16GB/512GB", "14500", False, FIXED_ASSET),
    ("Laptop ASUS VivoBook 15", "9800", False, LOW_VALUE),
    ("Imprimantă multifuncțională Canon i-SENSYS", "4300", False, LOW_VALUE),
    ("Autoturism Dacia Duster 1.5 dCi", "385000", False, FIXED_ASSET),
    ("Aparat de aer condiționat Gree 12000 BTU", "12500", False, FIXED_ASSET),
    ("Scaun ergonomic de birou", "1850", False, LOW_VALUE),
    ("Masă de birou 140×70 din PAL", "2600", False, LOW_VALUE),
    ("Bormașină Bosch GSB 13 RE", "1450", False, LOW_VALUE),
    ("Salopetă de lucru cu bretele", "420", False, LOW_VALUE),
    ("Hârtie A4 pentru imprimantă, 80 g/m², top 500 file", "89", False, MATERIAL),
    ("Cartuș toner HP 85A pentru imprimantă", "950", False, MATERIAL),
    ("Rechizite de birou (pixuri, dosare, capse)", "340", False, MATERIAL),
    ("Motorină Euro 5", "22.4", False, MATERIAL),
    ("Benzină A-95", "24.1", True, MATERIAL),
    ("Piese de schimb: filtru de ulei", "180", False, MATERIAL),
    ("Ciment Portland M400, sac 40 kg", "95", False, MATERIAL),
    ("Detergent pentru vase Fairy 1 l", "45", False, MATERIAL),
    ("Chiria oficiului pentru luna noiembrie 2026", "9000", False, SERVICE),
    ("Servicii de transport marfă Chișinău–Bălți", "1800", False, SERVICE),
    ("Reparația imprimantei (înlocuire cuptor)", "650", False, SERVICE),
    ("Energie electrică, noiembrie 2026", "1240", False, SERVICE),
    ("Abonament internet 100 Mbps", "250", False, SERVICE),
    ("Услуги по доставке груза", "700", False, SERVICE),
    ("Ремонт кондиционера", "900", False, SERVICE),
    ("Ноутбук HP 250 G9", "8700", False, LOW_VALUE),
    ("Mazăre verde conservată 400 g (bax 12 buc)", "120", True, GOODS),
    ("Ciocolată cu lapte 90 g", "17.5", True, GOODS),
    ("Apă minerală carbogazoasă 0,5 l", "6.2", True, GOODS),
    ("Lacăt metalic 50 mm", "160", False, MATERIAL),
]


@pytest.mark.parametrize("desc,price,trade,expected", CASES)
def test_felul_randului(desc, price, trade, expected):
    assert classify(desc, D(price), trade=trade, has_quantity=True).kind == expected


def test_pragul_din_politica_si_nomenclatorul():
    assert classify("Laptop Dell", D("9000"), threshold=D("6000")).kind == FIXED_ASSET  # prag propriu, mai mic
    assert classify("Produs X", D("10"), known_kind=GOODS).kind == GOODS  # nomenclatorul are întâietate
    # firma de comerț care revinde tehnică: citit ca marfă
    assert classify("Televizor Samsung 55\"", D("13000"), trade=True, ai_kind=GOODS).kind == GOODS


def _f(lines, total, vat=None, breakdown=None):
    return {"lines": lines, "total_amount": total, "vat_total": vat, "vat_breakdown": breakdown or []}


def test_sume_cu_si_fara_tva_si_rotunjirea():
    fields = _f([
        {"description": "Hârtie A4", "quantity": 10, "unit_price": 80, "vat_rate": 20, "net_amount": 800, "gross_amount": 960},
        {"description": "Pâine albă", "quantity": 10, "unit_price": 10, "vat_rate": 8, "net_amount": 100, "gross_amount": 108},
    ], 1068, vat=168)  # fmt: skip
    plan = build_plan(fields, D("1068"), payer=True, threshold=D("12000"), trade=False)
    assert [ln.amount for ln in plan.lines] == [D("960"), D("108")] and not plan.warnings
    # o singură sumă pe rând (fără să știm dacă e cu TVA): se alege varianta care dă totalul
    amb = _f([{"description": "Hârtie", "vat_rate": 20, "amount": 1000}], 1200)
    assert build_plan(amb, D("1200"), payer=True, threshold=D("12000"), trade=False).lines[0].amount == D("1200")
    amb2 = _f([{"description": "Hârtie", "vat_rate": 20, "amount": 1200}], 1200)
    assert build_plan(amb2, D("1200"), payer=True, threshold=D("12000"), trade=False).lines[0].amount == D("1200")


def test_un_rand_pe_cota_tva():
    """7 000 cu TVA 8% și 5 000 cu TVA 20% (fără TVA): două rânduri de mărfuri, sumele cu TVA."""
    lines = [
        {"description": "Pâine", "quantity": 100, "unit_price": 40, "vat_rate": 8, "net_amount": 4000, "gross_amount": 4320},
        {"description": "Lapte 2,5%", "quantity": 150, "unit_price": 20, "vat_rate": 8, "net_amount": 3000, "gross_amount": 3240},
        {"description": "Cafea boabe 1 kg", "quantity": 10, "unit_price": 300, "vat_rate": 20, "net_amount": 3000, "gross_amount": 3600},
        {"description": "Ciocolată 90 g", "quantity": 100, "unit_price": 20, "vat_rate": 20, "net_amount": 2000, "gross_amount": 2400},
    ]  # fmt: skip
    plan = build_plan(_f(lines, 13560, vat=1560), D("13560"), payer=True, threshold=D("12000"), trade=True, group_by_vat=True)
    assert [(ln.vat_rate, ln.amount, ln.kind) for ln in plan.lines] == [(D(8), D("7560"), GOODS), (D(20), D("6000"), GOODS)]
    assert all(ln.amount * ln.vat_rate / (100 + ln.vat_rate) in (D("560"), D("1000")) for ln in plan.lines)
    assert not plan.warnings
    # fără rânduri citite, doar tabelul pe cote
    only = _f([], 13560, vat=1560, breakdown=[{"rate": 8, "base": 7000, "vat": 560}, {"rate": 20, "base": 5000, "vat": 1000}])
    plan2 = build_plan(only, D("13560"), payer=True, threshold=D("12000"), trade=True)
    assert [(ln.vat_rate, ln.amount) for ln in plan2.lines] == [(D(8), D("7560")), (D(20), D("6000"))]


def test_neplatitorul_de_tva_compara_pragul_cu_tva():
    """La neplătitor TVA intră în cost: 10 500 + 20% = 12 600 ≥ 12 000 → mijloc fix; la plătitor 10 500 < prag → OMVSD."""
    line = [{"description": "Laptop Lenovo", "quantity": 1, "unit_price": 10500, "vat_rate": 20, "net_amount": 10500, "gross_amount": 12600}]
    assert build_plan(_f(line, 12600), D("12600"), payer=False, threshold=D("12000"), trade=False).lines[0].kind == FIXED_ASSET
    assert build_plan(_f(line, 12600), D("12600"), payer=True, threshold=D("12000"), trade=False).lines[0].kind == LOW_VALUE


def test_avertisment_cand_tva_sau_totalul_nu_se_potrivesc():
    lines = [{"description": "Hârtie", "quantity": 1, "vat_rate": 20, "net_amount": 100, "gross_amount": 120}]
    plan = build_plan(_f(lines, 500, vat=80), D("500"), payer=True, threshold=D("12000"), trade=False)
    assert any("diferă de totalul" in w for w in plan.warnings) and any("TVA din rânduri" in w for w in plan.warnings)


def test_facturi_reale_numar_cantitate_cod_tva_valuta():
    from decimal import Decimal

    from app.ai.invoice_lines import build_plan, normalize_fields
    from app.ai.providers import _checked_currency, _vat_code

    # seria lipită de număr (cum citește AI-ul facturile e-Factura)
    assert normalize_fields({"series": "EBX", "doc_number": "EBX000123456"})["doc_number"] == "000123456"
    assert normalize_fields({"series": "AA", "doc_number": "1234567"})["doc_number"] == "1234567"
    # „36” scris de mână peste cantitatea „4,000” → citit 364: valoarea ÷ preț dă 4
    plan = build_plan({"lines": [{"description": "Salam afumat", "quantity": 364, "unit_price": 24.17, "vat_rate": 20,
                                  "net_amount": 96.67, "gross_amount": 116.00}]},
                      Decimal("116.00"), payer=True, threshold=Decimal(12000), trade=True)  # fmt: skip
    assert plan.lines[0].quantity == Decimal("4") and any("364" in w for w in plan.warnings)
    # reducere de preț (10 × 100, valoarea 900): cantitatea rămâne 10, doar avertisment
    plan = build_plan({"lines": [{"description": "Hârtie A4", "quantity": 10, "unit_price": 100, "vat_rate": 0, "net_amount": 900,
                                  "gross_amount": 900}]}, Decimal("900"), payer=False, threshold=Decimal(12000), trade=False)  # fmt: skip
    assert plan.lines[0].quantity == Decimal("10") and any("reducere" in w for w in plan.warnings)
    # codul TVA după IDNO, cu IBAN-ul între ele (textul citit de Azure)
    t = "c.f./ nr.TVA\n1099000000123 /\nПоставщик\nMD00XX000000000000000000, BC\nф.к./ код НДС 0999123\n2."
    assert _vat_code(t, "1099000000123") == "0999123"
    # „RON” din „semnătura electronică” nu e valuta
    assert _checked_currency("RON", "APLICATĂ SEMNĂTURA ELECTRONICĂ, TOTAL 150,00", "1099000000456") == "MDL"


def test_marfa_la_firma_fara_comert_e_material():
    from decimal import Decimal

    from app.ai.classify import MATERIAL, classify

    assert classify("Patch cord cat. 5E 20m", Decimal(75), ai_kind="goods", has_quantity=True).kind == MATERIAL


def test_produsele_alimentare_nu_sunt_bunuri_durabile():
    from app.ai.classify import classify

    d = classify("Crenvurști din carne de vită și porc, pentru cuptor", D("75"), trade=False)
    assert d.kind == "material"
    assert classify("Crenvurști din carne de vită și porc, pentru cuptor", D("75"), trade=True).kind == "goods"
    assert classify("Carnet de note A5", D("20"), trade=False).kind != "goods"


def test_transportul_intra_in_costul_bunurilor():
    """PAL 10 800 + cant 1 500 + transport 600 (TVA 20%): transportul se repartizează proporțional pe bunuri (SNC „Stocuri”)."""
    lines = [
        {"description": "Placă PAL 18mm", "quantity": 20, "unit_price": 450, "vat_rate": 20, "net_amount": 9000, "gross_amount": 10800},
        {"description": "Cant ABS 2mm", "quantity": 100, "unit_price": 12.5, "vat_rate": 20, "net_amount": 1250, "gross_amount": 1500},
        {"description": "Transport", "quantity": 1, "unit_price": 500, "vat_rate": 20, "net_amount": 500, "gross_amount": 600, "kind": "service"},
    ]  # fmt: skip
    kw = {"payer": True, "threshold": D("12000"), "trade": False, "spread_transport": True}
    assert len(build_plan(_f(lines, 12900, vat=2150), D("12900"), payer=True, threshold=D("12000"), trade=False).lines) == 3
    plan = build_plan(_f(lines, 12900, vat=2150), D("12900"), **kw)
    assert [(ln.description, ln.amount) for ln in plan.lines] == [("Placă PAL 18mm", D("11326.83")), ("Cant ABS 2mm", D("1573.17"))]
    assert sum(ln.amount for ln in plan.lines) == D("12900") and "repartizat" in plan.warnings[0]
    # factura doar de transport rămâne serviciu
    only = build_plan(_f(lines[2:], 600, vat=100), D("600"), **kw)
    assert only.lines[0].kind == SERVICE and not only.warnings
    # furnizorul are regulă pentru transport: rândul rămâne
    assert len(build_plan(_f(lines, 12900, vat=2150), D("12900"), **kw, has_rule=lambda d: True).lines) == 3
    # „Montaj și livrare” nu e doar transport
    mont = [*lines[:2], {**lines[2], "description": "Montaj și livrare"}]
    assert len(build_plan(_f(mont, 12900, vat=2150), D("12900"), **kw).lines) == 3
    # cu un mijloc fix pe factură: nu se repartizează automat, doar avertisment
    eq = [{"description": "Mașină de frezat CNC", "quantity": 1, "unit_price": 100000, "vat_rate": 20, "net_amount": 100000,
           "gross_amount": 120000}, {"description": "Șuruburi 4x40", "quantity": 1, "unit_price": 200, "vat_rate": 20,
           "net_amount": 200, "gross_amount": 240}, lines[2]]  # fmt: skip
    p3 = build_plan(_f(eq, 120840, vat=20140), D("120840"), **kw)
    assert len(p3.lines) == 3 and any("manual" in w for w in p3.warnings)


def test_curatare_ghilimele_si_valuta_ghicita():
    from app.ai.invoice_lines import normalize_fields

    f = normalize_fields({"supplier_name": 'S.R.L. \\"A TEHNO DISTRIBUȚIE\\"', "series": "EBL", "doc_number": "EBL000995263",
                          "currency": "RUB", "lines": [{"name": 'Cablu \\"5E\\"', "amount": 10}]})  # fmt: skip
    assert f["supplier_name"] == 'S.R.L. "A TEHNO DISTRIBUȚIE"' and f["lines"][0]["name"] == 'Cablu "5E"'
    assert f["currency"] == "MDL" and f["doc_number"] == "000995263"
    assert normalize_fields({"currency": "EUR", "supplier_idno": "1099000000011"})["currency"] == "EUR"
    assert normalize_fields({"currency": "RUB", "supplier_idno": "7701234567"})["currency"] == "RUB"
