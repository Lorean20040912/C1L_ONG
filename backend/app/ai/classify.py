"""Felul rândului de factură primită: mijloc fix, OMVSD, materiale, mărfuri sau servicii — cu motivul deciziei.

Regulile (fapte, nu texte copiate):
- mijloc fix (cont 123): bun material folosit mai mult de un an, cu valoarea unitară (fără TVA deductibilă) MAI MARE
  decât pragul de semnificație din politica contabilă; în scopuri fiscale (Codul fiscal, art. 26¹) pragul este
  12 000 lei din 2023 — pragul implicit al aplicației (Setări verificări → „pragul mijloacelor fixe”);
- OMVSD (cont 213): obiecte folosite ca mijloace de muncă (unelte, inventar, mobilier mic, echipament, veselă,
  îmbrăcăminte specială) cu valoarea unitară sub prag sau cu durata de folosire sub un an (SNC „Stocuri”);
- materiale (cont 211): se consumă în activitate (rechizite, combustibil, piese de schimb, materie primă, ambalaj,
  produse de curățenie, materiale de construcție pentru reparații);
- mărfuri (cont 217): cumpărate pentru revânzare — firma are comerț (cu amănuntul / ridicata) și bunul nu e de uz
  propriu;
- servicii: lucrări și servicii (chirie, transport, comunicații, utilități, reparații, consultanță) — cheltuială.

Ordinea: nomenclatorul existent (contul bunului) > servicii > bunuri durabile (prag) > consumabile > comerț >
sugestia modelului AI > implicit. Contabilul vede motivul și corectează; corectura rămâne regulă (autopost).
"""

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

FIXED_ASSET = "fixed_asset"
LOW_VALUE = "low_value_item"
MATERIAL = "material"
GOODS = "goods"
SERVICE = "service"
KINDS = (FIXED_ASSET, LOW_VALUE, MATERIAL, GOODS, SERVICE)
LABELS = {FIXED_ASSET: "mijloc fix", LOW_VALUE: "OMVSD", MATERIAL: "materiale", GOODS: "mărfuri", SERVICE: "servicii"}
ACCOUNT_KIND = {"123": FIXED_ASSET, "213": LOW_VALUE, "211": MATERIAL, "217": GOODS}
KIND_ACCOUNT = {v: k for k, v in ACCOUNT_KIND.items()}

DEFAULT_THRESHOLD = Decimal("12000")
# o singură bucată scumpă (≥ 1/6 din pragul MF, 2 000 lei la pragul de 12 000) fără alt indiciu: bun de uz propriu
LOW_VALUE_SHARE = Decimal(6)


def norm(text: str | None) -> str:
    """Litere mici, fără diacritice și semne (ș/ş, ț/ţ), spații simple — pentru potriviri robuste."""
    t = unicodedata.normalize("NFKD", (text or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^0-9a-zа-яё]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _words(*items: str) -> tuple[str, ...]:
    """Rădăcini (potrivire la început de cuvânt); cu „=” la sfârșit — doar cuvântul întreg („var=” nu prinde „varza”)."""
    return tuple(norm(x) + ("=" if x.endswith("=") else "") for x in items)


# servicii și lucrări (rădăcini, română + rusă)
SERVICE_WORDS = _words(
    "servici", "prestar", "chiri", "arend", "locatiune", "transport", "livrare", "expediere", "curierat", "posta",
    "comunicati", "internet", "telefonie", "abonament", "energie electric", "energia electric", "energie termic",
    "agent termic", "gaze naturale", "furnizarea gaz", "apa potabil", "apa si canalizare", "canalizare", "salubr",
    "evacuare deseuri", "deseuri", "paza", "securitate fizic", "curatenie", "dezinsec", "deratiz", "reparati",
    "reparare", "intretinere", "deservire", "mentenant", "diagnostic", "instalare", "montaj", "demontaj", "consult",
    "audit", "contabil", "juridic", "notarial", "asigurar", "publicitat", "reclam", "marketing", "instruire",
    "training", "curs=", "cursuri=", "seminar", "conferint", "cazare", "alimentare participanti", "catering", "hosting",
    "domeniu", "comision", "verificare metrolog", "etalonare", "proiectare", "elaborare", "dezvoltare software",
    "programare", "lucrari", "manopera", "spalare", "vulcanizare", "parcare", "taxa de=", "licenta de utilizare",
    "inchiriere", "transportare", "bilet", "calatori", "montare", "instalar", "conectare", "abonare", "cotizati",
    "услуг", "аренд", "перевоз", "доставк", "ремонт", "обслуживан", "монтаж", "связ",
    "электроэнерг", "консультац",
)  # fmt: skip

# bunuri durabile: mijloc fix peste prag, OMVSD sub prag
DURABLE_WORDS = _words(
    "calculator", "computer", "laptop", "notebook", "ultrabook", "server", "imprimant", "multifunctional",
    "copiator", "scaner", "proiector", "televizor", "monitor", "tablet", "telefon mobil", "smartphone", "frigider",
    "congelator", "masina de spalat", "masina de cusut", "masina de", "automobil", "autoturism", "autovehicul",
    "camion", "microbuz", "tractor", "remorca", "combina", "utilaj", "echipament", "strung", "freza", "generator",
    "compresor", "aparat", "mobilier", "dulap", "birou=", "masa=", "mese=", "scaun", "fotoliu", "canapea", "raft",
    "etajer", "stelaj", "aer conditionat", "conditioner", "climatizor", "centrala termic", "cazan", "boiler", "pompa",
    "cantar", "casa de marcat", "camera video", "camera de supraveghere", "sistem de supraveghere", "ups=",
    "router", "switch", "access point", "cuptor", "plita", "hota", "aspirator", "fierbator", "ceainic", "cafetier",
    "espressor", "microunde", "unelt", "scula", "bormasin", "flex", "polizor", "fierastrau", "drujba", "trimmer",
    "motocoasa", "set de chei", "trusa", "scara", "extinctor", "vesela", "tacamuri", "lenjerie",
    "prosoape", "salopet", "uniform", "imbracaminte special", "incaltaminte special", "halat", "cizme", "mouse",
    "tastatur", "casti", "boxe", "difuzor", "stick usb", "flash=", "hard disk", "ssd", "baterie de rezerva",
    "lampa de birou", "veioza", "perdele", "jaluzele", "covor", "seif", "panou solar", "invertor", "grill", "gratar",
    "friteuz", "blender", "mixer", "robot de bucatarie", "storcator", "prajitor", "toaster", "sandwich", "waffle",
    "vitrin", "bonet", "lada frigorific", "dulap frigorific", "masina de gheata", "generator de gheata", "feliator",
    "tocator", "masina de tocat", "malaxor", "cuptor", "plita", "salamandra", "bain marie", "termos", "dozator",
    "dispenser", "masina de spalat vase", "masina de vase", "aparat de cafea", "rasnita", "expozitor", "rafturi",
    "cantar", "boxa", "laminator", "distrugator", "videoproiector", "ecran de proiectie", "mobila", "pat=", "saltea",
    "компьютер",
    "ноутбук", "принтер", "мебел", "стол", "стул", "шкаф", "холодильник", "кондиционер", "инструмент", "оборудован",
)  # fmt: skip

# consumabile de uz propriu: întotdeauna materiale (nu mărfuri, nici OMVSD)
MATERIAL_WORDS = _words(
    "hartie", "rechizit", "pix", "creion", "marker", "dosar", "biblioraft", "plic", "capse", "agrafe", "lipici",
    "banda adeziv", "cartus", "toner", "cerneala", "combustibil", "benzin", "motorin", "diesel", "gpl",
    "gaz lichefiat", "ulei de motor", "ulei motor", "lubrifiant", "antigel", "lichid de parbriz", "piese de schimb",
    "piesa de schimb", "filtru", "placute de frana", "anvelop", "acumulator", "bec", "becuri", "detergent",
    "dezinfectant", "sapun", "solutie de curatat", "produse de curatenie", "saci menajeri", "hartie igienic",
    "servetele", "prosoape de hartie", "ciment", "nisip", "var=", "vopsea", "lac=", "grund", "gips", "glet",
    "adeziv", "silicon", "spuma", "suruburi", "cuie", "dibluri", "cablu", "teava", "fitinguri", "robinet", "materie prim",
    "material", "ambalaj", "cutii de carton", "folie", "pal=", "pal melaminat", "mdf", "cherestea", "scandura",
    "ingrasamant", "seminte", "rasad", "furaj", "pesticid", "erbicid", "fungicid", "medicamente", "apa distilata",
    "manusi", "masti de protectie", "baterii", "electrozi", "bumbac", "tesatura", "fire=", "ata=", "fasoane",
    "бумаг", "картридж", "топлив", "бензин", "дизел", "запчаст", "моющ", "материал",
)  # fmt: skip

# produse alimentare: la comerț mărfuri, altfel materiale (consum) — niciodată bun durabil („Crenvurști … pentru cuptor”)
FOOD_WORDS = _words(
    "crenvurst", "salam", "parizer", "safalad", "pastram", "piept de porc", "carne=", "carnati", "cirnati", "sunca",
    "lapte", "branza", "cascaval", "unt=", "iaurt", "chefir", "smantana", "oua=", "paine", "franzel", "faina",
    "zahar", "orez", "hrisca", "crupe", "paste fainoase", "ulei de floarea", "ulei vegetal", "cafea", "ceai=",
    "apa minerala", "apa plata", "suc=", "sucuri", "biscuit", "ciocolat", "bomboane", "fructe", "legume", "peste=",
    "conserv", "condiment", "колбас", "сосиск", "молок", "хлеб", "мясо", "сыр=", "сахар",
)  # fmt: skip


@dataclass
class Decision:
    kind: str
    reason: str
    confidence: str  # high | medium | low

    @property
    def label(self) -> str:
        return LABELS[self.kind]


def _find(text: str, words: tuple[str, ...]) -> tuple[int, str] | None:
    """Prima potrivire (poziția, cuvântul): rădăcinile la început de cuvânt („chiri” în „chiria”, nu în „machiri”)."""
    padded = f" {text} "
    best: tuple[int, str] | None = None
    for w in words:
        whole = w.endswith("=")
        root = w.rstrip("=")
        if not root:
            continue
        pos = padded.find(f" {root} " if whole else f" {root}")
        if pos >= 0 and (best is None or pos < best[0]):
            best = (pos, root)
    return best


def _head(text: str) -> tuple[str, str] | None:
    """Felul indicat de primul cuvânt-cheie din denumire: în română substantivul de bază stă primul
    („Hârtie pentru imprimantă” = material, „Reparația imprimantei” = serviciu, „Imprimantă laser” = bun durabil)."""
    found = [(m[0], group, m[1]) for group, words in (("service", SERVICE_WORDS), ("durable", DURABLE_WORDS), ("material", MATERIAL_WORDS), ("food", FOOD_WORDS))
             if (m := _find(text, words))]  # fmt: skip
    if not found:
        return None
    _, group, word = min(found)
    return group, word


def unit_net_price(amount_net: Decimal | None, quantity: Decimal | None, unit_price: Decimal | None) -> Decimal | None:
    """Valoarea unitară fără TVA: prețul unitar dacă e dat, altfel suma / cantitate."""
    if unit_price is not None and unit_price > 0:
        return Decimal(unit_price)
    if amount_net is not None and quantity:
        try:
            return (Decimal(amount_net) / Decimal(quantity)).quantize(Decimal("0.01"))
        except (ArithmeticError, ValueError):
            return None
    return Decimal(amount_net) if amount_net is not None else None


def classify(
    description: str | None,
    unit_price_net: Decimal | None,
    *,
    threshold: Decimal = DEFAULT_THRESHOLD,
    trade: bool = False,
    known_kind: str | None = None,
    ai_kind: str | None = None,
    has_quantity: bool = False,
    quantity: Decimal | None = None,
    catering: bool = False,
) -> Decision:
    """Felul rândului. `trade` = firma are comerț (cu amănuntul / ridicata): bunurile nedurabile sunt mărfuri."""
    text = norm(description)
    price = Decimal(unit_price_net) if unit_price_net is not None else None
    over = price is not None and price > threshold
    if known_kind in KINDS:
        guess = classify(description, unit_price_net, threshold=threshold, trade=trade, ai_kind=ai_kind,
                         has_quantity=has_quantity, quantity=quantity, catering=catering)  # fmt: skip
        if guess.kind == known_kind or guess.confidence == "low":
            return Decision(known_kind, f"Bunul există în nomenclator ca {LABELS[known_kind]}.", "high")
        return Decision(known_kind, f"Bunul există în nomenclator ca {LABELS[known_kind]}, dar după denumire și preț pare "
                                    f"{guess.label} — verificați.", "medium")  # fmt: skip
    head = _head(text)
    group, w = head if head else (None, None)
    # firma de comerț care cumpără mai multe bucăți din același bun (5 laptopuri, 50 de saci de ciment): marfă
    bulk = trade and quantity is not None and quantity >= 3 and group in ("durable", "material")
    if group == "service":
        return Decision(SERVICE, f"Serviciu / lucrare („{w}”): se trece la cheltuieli.", "high")
    if group == "durable":
        # o bucată-două (grill, congelator): echipament de uz propriu, chiar dacă AI-ul a scris marfă; cantitatea
        # necunoscută la firma de comerț: rămâne ce a citit AI-ul
        if bulk or (trade and ai_kind == GOODS and quantity is None):
            why = f"{quantity.normalize():f} bucăți" if bulk else "citit ca marfă"
            return Decision(GOODS, f"Bun durabil („{w}”) la o firmă de comerț ({why}): marfă pentru revânzare — verificați.", "medium")
        conf = "medium" if trade else "high"  # firma de comerț poate cumpăra același bun pentru revânzare
        hint = " (firma are comerț: dacă e pentru revânzare, alegeți mărfuri)" if trade else ""
        if over:
            return Decision(FIXED_ASSET, f"Bun durabil („{w}”) cu valoarea unitară {price} lei > pragul {threshold} lei: mijloc fix{hint}.", conf)
        if price is not None:
            return Decision(LOW_VALUE, f"Bun durabil („{w}”) cu valoarea unitară {price} lei ≤ pragul {threshold} lei: OMVSD{hint}.", conf)
        return Decision(LOW_VALUE, f"Bun durabil („{w}”), valoarea unitară necunoscută: OMVSD — verificați pragul.", "medium")
    if group == "food":
        if trade and catering:  # magazin și fast-food la aceeași firmă: nu se știe pentru ce e
            return Decision(GOODS, f"Produs alimentar („{w}”): firma are și magazin, și alimentație publică — marfă dacă se "
                                   "vinde ca atare, materiale dacă merge la bucătărie. Verificați.", "medium")  # fmt: skip
        if trade:
            return Decision(GOODS, f"Produs alimentar („{w}”) la o firmă de comerț: marfă.", "high" if ai_kind != MATERIAL else "medium")
        if catering:
            return Decision(MATERIAL, f"Produs alimentar („{w}”) la alimentația publică: materie primă (materiale).", "high")
        return Decision(MATERIAL, f"Produs alimentar („{w}”): consum în activitate (materiale).", "medium")
    if group == "material":
        if trade and (ai_kind == GOODS or bulk):
            return Decision(GOODS, f"„{w}” la o firmă de comerț, în cantitate de revânzare: marfă — verificați.", "medium")
        if trade:
            return Decision(MATERIAL, f"Consumabil / material („{w}”) pentru activitate — la o firmă de comerț verificați "
                                      "dacă nu e marfă de revânzare.", "medium")  # fmt: skip
        return Decision(MATERIAL, f"Consumabil / material („{w}”): se consumă în activitate.", "high")
    single = quantity is None or quantity <= 2
    if single and price is not None and ai_kind in (None, GOODS, MATERIAL):
        if over:
            return Decision(FIXED_ASSET, f"O singură bucată cu valoarea unitară {price} lei > pragul {threshold} lei: mijloc "
                                         "fix (dacă e pentru revânzare, alegeți mărfuri).", "medium")  # fmt: skip
        if price >= threshold / LOW_VALUE_SHARE:
            return Decision(LOW_VALUE, f"O singură bucată de {price} lei (≥ {(threshold / LOW_VALUE_SHARE).quantize(Decimal('1'))} "
                                       "lei, 1/6 din pragul MF): obiect de mică valoare (OMVSD) — dacă e pentru revânzare "
                                       "sau consum, alegeți mărfuri / materiale.", "medium")  # fmt: skip
    if ai_kind == FIXED_ASSET and not over and price is not None:
        return Decision(LOW_VALUE, f"Bun durabil după AI, dar valoarea nu depășește pragul de {threshold} lei: OMVSD.", "medium")
    if ai_kind == LOW_VALUE and over:
        return Decision(FIXED_ASSET, f"Bun durabil după AI, cu valoarea unitară > {threshold} lei: mijloc fix.", "medium")
    if trade and ai_kind in (None, GOODS, MATERIAL):
        return Decision(GOODS, "Firma are comerț: bunul se primește ca marfă pentru revânzare.", "medium")
    if ai_kind == GOODS and not trade:
        # fără activitate de comerț bunul nu se revinde: se consumă în activitate (materiale) — ca în 1C, cont 211
        return Decision(MATERIAL, "Bun citit ca marfă, dar firma nu are comerț (Setări → funcționalități): materiale — "
                                  "verificați.", "medium")  # fmt: skip
    if ai_kind in KINDS:
        return Decision(ai_kind, f"După citirea AI: {LABELS[ai_kind]}.", "medium")
    if over:
        return Decision(FIXED_ASSET, f"Valoarea unitară {price} lei > pragul {threshold} lei: probabil mijloc fix — verificați.", "low")
    if has_quantity:
        return Decision(MATERIAL, "Bun cu cantitate, fără alt indiciu: materiale — verificați.", "low")
    return Decision(SERVICE, "Fără cantitate și fără alt indiciu: serviciu — verificați.", "low")
