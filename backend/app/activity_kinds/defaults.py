"""Seturile standard de genuri de activitate pe forma organizatorică.

Denumirile urmează configurația 1C (genul de activitate la veniturile și cheltuielile entității) și
formularele ONG17 / 5-CON: la ONG, `report_activity_type` face legătura cu rândurile 01011–01013 / 01021–01023.
"""

from app.core.enums import EntityType

# (cod, denumire, tipul activității în rapoarte, implicit)
ONG = [
    ("STATUTARA", "Activitate statutară (necomercială)", "other", True),
    ("ECONOMICA", "Activitate economică / antreprenorială (prevăzută în statut)", "economic", False),
    ("PROIECTE", "Proiecte și granturi (mijloace cu destinație specială)", "special_purpose", False),
    ("CONTRIBUTII", "Contribuții ale membrilor și donații nepredestinate", "other", False),
    ("DESEMNARE", "Desemnarea procentuală (2%)", "other", False),
    ("ADMIN", "Activitate administrativă / cheltuieli generale", "other", False),
]
SRL = [
    ("COMERCIALA", "Activitate comercială (de bază)", None, True),
    ("AMANUNT", "Comerț cu amănuntul", None, False),
    ("RIDICATA", "Comerț cu ridicata", None, False),
    ("PRESTARI", "Prestări servicii", None, False),
    ("PRODUCTIE", "Producție", None, False),
    ("ALIMENTATIE", "Alimentație publică", None, False),
    ("FINANCIARA", "Activitate financiară și de investiții", None, False),
    ("ALTE", "Alte activități", None, False),
]
II = [
    ("COMERCIALA", "Activitate comercială (de bază)", None, True),
    ("PRESTARI", "Prestări servicii", None, False),
    ("ALTE", "Alte activități", None, False),
]
GT = [
    ("AGRICOLA", "Activitate agricolă (producție vegetală / zootehnică)", None, True),
    ("PRESTARI", "Prestări servicii agricole", None, False),
    ("COMERCIALA", "Comercializarea producției", None, False),
    ("ALTE", "Alte activități", None, False),
]
INSTITUTIE = [
    ("BUGETARA", "Activitate din mijloacele bugetului", None, True),
    ("EXTRABUGETARA", "Activitate extrabugetară (mijloace speciale)", None, False),
    ("PROIECTE", "Proiecte finanțate din surse externe", None, False),
    ("ECONOMICA", "Activitate economică", None, False),
]

TEMPLATES = {"ong": ONG, "srl": SRL, "ii": II, "gt": GT, "institutie_publica": INSTITUTIE}
TEMPLATE_LABELS = {
    "ong": "ONG (asociație, fundație, instituție privată)",
    "srl": "SRL / SA",
    "ii": "Întreprindere individuală",
    "gt": "Gospodărie țărănească",
    "institutie_publica": "Instituție publică",
}
_BY_ENTITY = {
    EntityType.srl: "srl",
    EntityType.sa: "srl",
    EntityType.ii: "ii",
    EntityType.gt: "gt",
}
REPORT_TYPES = ("special_purpose", "economic", "other")


def template_for(entity_type: EntityType | None) -> str:
    """Setul implicit: ONG, dacă forma organizatorică nu are un set propriu."""
    return _BY_ENTITY.get(entity_type, "ong") if entity_type else "ong"
