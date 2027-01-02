"""O cotă TVA nouă (cod nou, ex. 12% HoReCa) se introduce din noutăți, cu temei; se aplică doar de la data ei."""

from datetime import date
from decimal import Decimal

from app.sales.router import _allowed_rates
from app.taxes.models import LegalUpdate
from app.taxes.news import accept, clean_rates


def test_cota_noua_de_tva(db, client):
    rates = clean_rates(db, [{"code": "VAT_HORECA", "value": 12, "valid_from": "2027-01-01"},
                             {"code": "ALT_COD", "value": 5, "valid_from": "2027-01-01"},
                             {"code": "VAT_PREA_MARE", "value": 45, "valid_from": "2027-01-01"}])  # fmt: skip
    assert [r["code"] for r in rates] == ["VAT_HORECA"] and rates[0]["applies_to"] is None
    upd = LegalUpdate(fingerprint="test-horeca", title="Cota TVA 12% HoReCa", summary="test", category="tva",
                      proposed=rates, source_title="Legea de test")  # fmt: skip
    db.add(upd)
    db.flush()
    assert len(accept(db, upd, None)) == 1
    db.flush()
    assert Decimal("12.00") in _allowed_rates(db, date(2027, 1, 5))
    assert Decimal("12.00") not in _allowed_rates(db, date(2026, 12, 31))
