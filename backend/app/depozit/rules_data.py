"""Formulele implicite ale actelor de depozit (copiate în migrarea `l3_0001` ca date în `posting_rules`).

Conturile sunt cele din Ordinul MF 119/2013 după cunoștințele echipei; contabilul-șef le confirmă. Conturile variabile
(articolul, cheltuiala) se aleg pe rândul actului sau din setări, deci regula dă doar valoarea implicită.
"""

GRANT = {"required": ["grant"], "activity_type": "special_purpose"}
DROP = {**GRANT, "budget_line": "drop"}

# (operațiune, Dt, Kt, analitică, descriere)
RULES = [
    ("markup_up", "217", "218", {}, "Reevaluare mărfuri în amănunt: creștere de preț (adaos)"),
    ("markup_down", "218", "217", {}, "Reevaluare mărfuri în amănunt: reducere de preț"),
    ("consume", "811", "211", {}, "Act de casare / factură-cerință"),
    ("consume_mirror", "537", "616", DROP, "Consum din proiect: oglinda 537 / 616"),
    ("consume_mirror_rev", "616", "537", DROP, "Anulare consum din proiect (returnare)"),
    ("transfer", "217", "211", {}, "Mișcarea mărfurilor între conturi"),
    ("kit", "216", "211", {}, "Complinirea nomenclaturii: componente în produsul complet"),
    ("pack_in", "211", "521", {}, "Intrarea ambalajelor de la furnizor"),
    ("pack_out_supplier", "521", "211", {}, "Returnarea ambalajelor către furnizor"),
    ("pack_to_buyer", "221", "211", {}, "Transmiterea ambalajelor către cumpărător"),
    ("pack_from_buyer", "211", "221", {}, "Returnarea ambalajelor de la cumpărător"),
    ("surplus", "211", "623", {}, "Inventariere: excedent trecut la venituri"),
    ("surplus_grant", "211", "535", GRANT, "Inventariere: excedent pe proiect (venit anticipat)"),
    ("deficit", "713", "211", {}, "Inventariere: deficit trecut la cheltuieli"),
    ("deficit_imputed", "225", "211", {}, "Inventariere: deficit imputat persoanei vinovate"),
    ("omvsd_in", "213", "521", {}, "Intrarea OMVSD"),
    ("omvsd_expense", "811", "213", {}, "Darea în exploatare a OMVSD (100%)"),
    ("omvsd_return", "213", "811", {}, "Returnarea OMVSD din exploatare"),
    ("omvsd_wear", "811", "214", {}, "Casarea liniară a costului OMVSD (uzură lunară)"),
    ("omvsd_retire_wear", "214", "213", {}, "Retragerea OMVSD: decontarea uzurii"),
    ("omvsd_retire_rest", "811", "213", {}, "Retragerea OMVSD: valoarea rămasă la cheltuieli"),
    ("fuel", "811", "211", {}, "Foaie de parcurs: combustibil consumat"),
    ("prod_output", "216", "811", {}, "Raport de producție: produse emise"),
    ("prod_service", "811", "812", {}, "Raport de producție: servicii ale producțiilor auxiliare"),
    ("prod_waste", "211", "811", {}, "Raport de producție: deșeuri returnabile"),
    ("prod_material", "811", "211", {}, "Raport de producție: consum de materiale"),
    # ("prod_wip", "215", "811") — adăugată în migrarea ent_0003: producția în curs la sfârșitul lunii
    ("sale_revenue", "221", "611", {}, "Act de prestare servicii: venit"),
    ("sale_cost", "711", "811", {}, "Act de prestare servicii: costul"),
    ("off_in", "913", "000", {}, "Materie primă a clientului: intrare (în afara bilanțului)"),
    ("off_out", "000", "913", {}, "Materie primă a clientului: ieșire (în afara bilanțului)"),
    ("proc_send", "811", "211", {}, "Materii prime transmise spre prelucrare la contractant"),
    ("proc_cost", "811", "521", {}, "Costurile prelucrării la contractant"),
    ("proc_return", "216", "811", {}, "Produse finite primite de la contractant"),
]
DEFAULT_ACCOUNTS = {
    "stock": "211", "goods": "217", "markup": "218", "omvsd": "213", "omvsd_wear": "214", "packaging": "211",
    "expense": "811", "aux_expense": "812", "finished": "216", "other_expense": "713", "other_income": "623",
    "receivables": "221", "personnel_receivable": "225", "payables": "521", "revenue": "611", "cost_sold": "711",
}  # fmt: skip
ACCOUNT_LABELS = {
    "stock": "Materiale (contul implicit al bunurilor)", "goods": "Mărfuri", "markup": "Adaos comercial",
    "omvsd": "OMVSD", "omvsd_wear": "Uzura OMVSD", "packaging": "Ambalaje (de confirmat)",
    "expense": "Cheltuieli (consum, producție)", "aux_expense": "Producții auxiliare", "finished": "Produse finite",
    "other_expense": "Alte cheltuieli operaționale (deficit)", "other_income": "Alte venituri operaționale (excedent)",
    "receivables": "Creanțe comerciale", "personnel_receivable": "Creanțe ale personalului (imputare)",
    "payables": "Datorii comerciale", "revenue": "Venituri din servicii", "cost_sold": "Costul vânzărilor",
}  # fmt: skip
