"""IBAN: normalizare, verificare (ISO 13616, mod 97) și recunoașterea băncii din Republica Moldova.

IBAN-ul moldovenesc are 24 de caractere: MD + 2 cifre de control + 2 litere ale băncii + 18 caractere.
Codurile băncilor sunt cele din lista BNM a identificatorilor folosiți la formarea IBAN.
"""

from dataclasses import asdict, dataclass

# cod din IBAN (pozițiile 5–6) → (denumire, BIC)
MD_BANKS: dict[str, tuple[str, str]] = {
    "AG": ("BC „Moldova Agroindbank” SA (maib)", "AGRNMD2X"),
    "ML": ("BC „Moldindconbank” SA", "MOLDMD2X"),
    "VI": ("BC „Victoriabank” SA", "VICBMD2X"),
    "MO": ("OTP Bank SA", "MOBBMD22"),
    "EX": ("BC „Eximbank” SA", "EXMMMD22"),
    "FT": ("BC „FinComBank” SA", "FTMDMD2X"),
    "PR": ("BC „ProCredit Bank” SA", "PRCBMD22"),
    "EN": ("BC „Energbank” SA", "ENEGMD22"),
    "RN": ("BCR Chișinău SA", "RNCBMD2X"),
    "TR": ("Ministerul Finanțelor — Trezoreria de Stat", "TREZMD2X"),
}
LENGTHS = {"MD": 24, "RO": 24, "UA": 29, "DE": 22, "GB": 22, "FR": 27, "IT": 27, "PL": 28, "BG": 22, "AT": 20,
           "NL": 18, "BE": 16, "CH": 21, "ES": 24, "CZ": 24, "LT": 20, "LV": 21, "EE": 20, "TR": 26}  # fmt: skip


def normalize(value: str | None) -> str:
    return "".join((value or "").split()).upper()


def _mod97(iban: str) -> int:
    digits = "".join(str(int(c, 36)) for c in iban[4:] + iban[:4])
    return int(digits) % 97


def error(value: str | None) -> str | None:
    """Motivul pentru care IBAN-ul nu e corect sau None dacă e corect."""
    iban = normalize(value)
    if not iban:
        return "Introduceți IBAN-ul"
    if not iban.isalnum() or not iban[:2].isalpha() or not iban[2:4].isdigit():
        return "IBAN-ul începe cu codul țării (2 litere) și 2 cifre de control, apoi doar litere și cifre"
    need = LENGTHS.get(iban[:2])
    if need and len(iban) != need:
        return f"IBAN-ul {iban[:2]} are {need} de caractere (acum {len(iban)})"
    if not 15 <= len(iban) <= 34:
        return "IBAN-ul are între 15 și 34 de caractere"
    if iban[:2] == "MD" and not iban[4:6].isalpha():
        return "După cifrele de control urmează codul băncii (2 litere), de ex. AG, ML, VI"
    if _mod97(iban) != 1:
        return "Cifrele de control nu se potrivesc — verificați IBAN-ul (o cifră greșită sau inversată)"
    return None


@dataclass
class IbanInfo:
    iban: str
    valid: bool
    error: str | None
    country: str
    bank_code: str | None
    bank_name: str | None
    bic: str | None
    is_treasury: bool


def info(value: str | None) -> IbanInfo:
    iban = normalize(value)
    err = error(iban)
    code = name = bic = None
    if iban[:2] == "MD" and len(iban) >= 6:
        code = iban[4:6]
        name, bic = MD_BANKS.get(code, (None, None))
    return IbanInfo(iban, err is None, err, iban[:2], code, name, bic, code == "TR")


def as_dict(value: str | None) -> dict:
    return asdict(info(value))


def pretty(value: str | None) -> str:
    iban = normalize(value)
    return " ".join(iban[i : i + 4] for i in range(0, len(iban), 4))
