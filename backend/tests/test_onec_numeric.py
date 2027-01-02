"""Numerele din fișierul 1C (format Numeric, semn + cifre BCD): la lungime pară ultimul semioctet e umplutură."""

from app.onec_import.onec1cd.reader import numeric_to_int


def test_numeric_lungime_para_si_impara():
    assert numeric_to_int(bytes.fromhex("10000123456700"), 12, 2) == 123456.7  # lungime pară, ultimul semioctet umplutură
    assert numeric_to_int(bytes.fromhex("1000000012345670"), 15, 2) == 123456.7  # lungime impară, fără umplutură
    assert numeric_to_int(bytes.fromhex("00000000125050"), 12, 2) == -125.05  # negativ
    assert numeric_to_int(bytes.fromhex("100000000120"), 10, 0) == 12
