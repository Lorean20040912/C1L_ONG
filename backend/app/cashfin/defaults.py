"""Valutele și articolele de mișcare implicite (ONG și entități comerciale). Se creează la prima deschidere a nomenclatorului."""

CURRENCIES = [
    # cod, cod numeric, denumire, simbol, nominal, principală
    ("MDL", "498", "Leu moldovenesc", "L", 1, True),
    ("EUR", "978", "Euro", "€", 1, False),
    ("USD", "840", "Dolar SUA", "$", 1, False),
    ("RON", "946", "Leu românesc", "lei", 1, False),
    ("UAH", "980", "Grivnă ucraineană", "₴", 1, False),
    ("RUB", "643", "Rublă rusească", "₽", 1, False),
    ("GBP", "826", "Liră sterlină", "£", 1, False),
    ("CHF", "756", "Franc elvețian", "Fr", 1, False),
    ("PLN", "985", "Zlot polonez", "zł", 1, False),
    ("CZK", "203", "Coroană cehă", "Kč", 1, False),
    ("TRY", "949", "Liră turcească", "₺", 1, False),
    ("JPY", "392", "Yen japonez", "¥", 100, False),
]

# cod, denumire, direcție (in/out/both), secțiune, sursă țintă (ONG)
CASH_FLOW_ITEMS = [
    ("001", "Încasări din granturi și surse țintă (finanțatori)", "in", "operating", True),
    ("002", "Cotizații de membru", "in", "operating", False),
    ("003", "Donații și sponsorizări", "in", "operating", False),
    ("004", "Încasări din activitatea economică", "in", "operating", False),
    ("005", "Dobânzi încasate", "in", "investing", False),
    ("006", "Împrumuturi primite", "in", "financing", False),
    ("007", "Alte încasări", "in", "operating", False),
    ("101", "Plăți către furnizori", "out", "operating", False),
    ("102", "Salarii și contribuții", "out", "operating", False),
    ("103", "Plăți către buget", "out", "operating", False),
    ("104", "Cheltuieli din surse țintă (proiecte)", "out", "operating", True),
    ("105", "Achiziția mijloacelor fixe", "out", "investing", False),
    ("106", "Rambursarea împrumuturilor", "out", "financing", False),
    ("107", "Comisioane bancare", "out", "operating", False),
    ("108", "Avansuri către persoane responsabile", "out", "operating", False),
    ("109", "Alte plăți", "out", "operating", False),
    ("201", "Transfer între conturi proprii / conversie valutară", "both", "operating", False),
]

# Entități comerciale (SRL, ÎI, GȚ…): fără granturi, cotizații și surse țintă
CASH_FLOW_ITEMS_COMMERCIAL = [
    ("001", "Încasări de la clienți (vânzări)", "in", "operating", False),
    ("002", "Avansuri primite de la clienți", "in", "operating", False),
    ("003", "Aporturi ale fondatorilor în capital", "in", "financing", False),
    ("004", "Încasări din vânzarea activelor imobilizate", "in", "investing", False),
    ("005", "Dobânzi încasate", "in", "investing", False),
    ("006", "Împrumuturi primite", "in", "financing", False),
    ("007", "Alte încasări", "in", "operating", False),
    ("101", "Plăți către furnizori", "out", "operating", False),
    ("102", "Salarii și contribuții", "out", "operating", False),
    ("103", "Plăți către buget", "out", "operating", False),
    ("104", "Dividende plătite", "out", "financing", False),
    ("105", "Achiziția mijloacelor fixe", "out", "investing", False),
    ("106", "Rambursarea împrumuturilor", "out", "financing", False),
    ("107", "Comisioane bancare", "out", "operating", False),
    ("108", "Avansuri către persoane responsabile", "out", "operating", False),
    ("109", "Alte plăți", "out", "operating", False),
    ("201", "Transfer între conturi proprii / conversie valutară", "both", "operating", False),
]

# ÎI și GȚ: nu au capital social și dividende — titularul (membrii GȚ) aduc mijloace și retrag din venit
SINGLE_OWNER_RENAMES = {
    "003": ("Aportul titularului (membrilor GȚ)", "financing"),
    "104": ("Sume retrase de titular (membrii GȚ)", "financing"),
}
