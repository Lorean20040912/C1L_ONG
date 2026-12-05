# Lotul `tva12-rsf2` — export TVA12 (XML) și verificarea RSF2 2025

Sursa: exemplele anonimizate din `docs/exemple-fisc/` (README-2026-12.md): `tva12_2026-10_anonim.xml` (TVA12 octombrie 2026,
windows-1251), `rsf2_2025_corectat_anonim.xml`, `osv_2025_anonim.csv` (balanța 2025). Nu s-au adăugat alte date reale.
Cod: `backend/app/regulated/tva12.py`, `backend/app/regulated/rsf2.py`; migrarea `tva12_0001`; teste `tests/test_tva12.py`,
`tests/test_rsf2_osv_2025.py` (jurnalul de test: `tests/osv_journal.py`).

## A. TVA12

Generat din registrele TVA ale lotului L6 (`vat_invoices`, facturile **înregistrate**; proporția și reglementarea din
`vat.prepare` / `vat_settlements`). `GET /organizations/{id}/reports/tva12.xml?year=&month=` (rol de înregistrare) și
`GET …/reports/tva12/preview` (rânduri, anexe, sume de control, avertismente). Ecran „TVA12” în Rapoarte (card cu perioadă
lunară și „Descarcă XML”, în grupul *Impozite și declarații fiscale*); termenul din calendarul obligațiilor (TVA12, ziua 25)
deschide ecranul pe luna respectivă. Fișierul: windows-1251, CRLF, indentare cu tab, `<x/>` pentru elementele goale — textul
exportat coincide cu exemplul (testul compară tot textul, în afara spațiilor de umplere din `<nrFact>`).

**Perioada fiscală a facturii.** Exemplul pune în octombrie și facturi eliberate pe 06–07.11. Registrul avea doar
`issue_date`; migrarea `tva12_0001` adaugă `vat_invoices.tax_period` (prima zi a lunii declarației, NULL = luna datei).
Formularul „Contabilizarea fiscală TVA” are câmpul „Luna declarației”; lista lunii, pregătirea raportării, reglementarea și
anularea folosesc aceeași regulă (`vat.in_period`).

| Element din XML | Sursa în aplicație | Temei |
|---|---|---|
| `fiscal`, `regnumber`, `name` | `organizations.idno`, `vat_code`, `name` | exemplu |
| `adres` | `organization_profiles.legal_address` (fără diacritice) | exemplu („Chisinau”) |
| `peroidnalog/datefisc` | `L/<LL>/<AAAA>` | exemplu |
| `group3t` (`classDohodT` 115, `codParag` 01), `liberIs` 0 | constante din exemplu | exemplu |
| `group4..group9` | `director_name`, `chief_accountant_name` | exemplu (repetate) |
| `row2t` / `row4t` (baza, TVA) | facturi emise `regular`/`advance` cu cota 20 / 8 | exemplu (sume pe cote) |
| `row9t` | totalul facturilor emise din anexă | exemplu: = totalul `dinamicTable1` |
| `row11t` | totalul facturilor primite din anexă | exemplu: = totalul `dinamicTable` |
| `row14t` | TVA reportată din luna precedentă (`carry_out` al reglementării lunii anterioare) | referință 1C (logica Итог13 / report), verificat pe exemplu |
| `row15t` = `row14t` + `row11t` TVA − nedeductibilă (proporția) | TVA deductibilă totală | exemplu: 2 757,28 + 5 779,69 = 8 536,97 |
| `row18t` = `row15t` − `row9t` TVA, când e pozitiv | TVA de reportat | exemplu: 8 536,97 − 8 071,25 = 465,72 |
| `NakladPrimit` / `NakladEliberat` | numărul de rânduri ale anexelor | exemplu |
| `dinamicTable` (facturi primite) | `tinFurniz` = IDNO contrapartidă, `dataEliberarii`, `seriaFact`, `nrFact`, `valFact` = baza, `sumTotFact` = TVA | exemplu |
| `dinamicTable1` (facturi eliberate) | `tinCump` (fără IDNO → `000000000000001`, ca în exemplu), restul la fel | exemplu |
| `total/totCol5`, `total/summContr` | Σ baza, Σ TVA | exemplu |

Reguli: o factură cu mai multe cote (rânduri de registru cu aceeași serie și număr) iese **un singur rând**, cu bazele și TVA
însumate (în exemplu 32 din 33 de facturi eliberate au 20% și 8%); anexele sunt ordonate după (data, seria, numărul), ca în
exemplu; avansul (`advance`) intră cu baza = suma − TVA. Elementele fără corespondent confirmat (`row5t`–`row8t`, `row10t`,
`row12t`, `row13t`, `row16t`, `row17t`, `row19t`, `ndsSum9t_v4`) rămân goale, ca în exemplu.

**Testul** (`tests/test_tva12.py`) reconstituie din exemplu un set echivalent: 54 de facturi primite (folosire mixtă) și
33 de facturi eliberate (două rânduri de registru pe cotă, sume alese ca `row2t`/`row4t` să fie cele din declarație),
reglementarea lunii septembrie cu 2 757,28 reportat, facturi din noiembrie cu `tax_period` = octombrie și
„capcane” (ciornă, anulată, noiembrie fără `tax_period`, septembrie) care nu trebuie să intre. Se compară: table1 element cu
element, antetul, fiecare rând al ambelor anexe, totalurile și textul complet.

Limite: livrările cu alte cote decât 20% / 8%, cele neimpozabile, stingerile de avans (`advance_applied`) și excedentul de TVA
reportat nu au rând confirmat în exemplu → intră doar în avertismentele din previzualizare. TVA de recuperat (negativ) nu are
rând cunoscut; se arată în avertisment și rămâne de completat manual.

## B. RSF2 2025 din balanță

OSV-ul dă doar rulaje pe cont, nu perechi Dt/Kt; testul construiește un jurnal echivalent (rulajele fiecărui cont frunză =
OSV, perechile reale la conturile 6/7/351/341.2/537). Exportul reproduce **exact** (rând cu rând, cele 3 tabele) declarația
corectată. Corespondența cont → rând din balanța 2025:

| Rând (bilanț, 31.12.2025) | Conturi din OSV | Valoare |
|---|---|---|
| r140 = r141 | 234.4: Dt 793 999,70 − Kt 614 182,58 | 179 817 |
| r150 (numerar) | 242 (273 207,87) + 244 (162,18) | 273 370 |
| r330 | 521: sold **debitor** 28 470,38 → datorie negativă | −28 470 |
| r340 | 531 | 26 293 |
| r350 | 533 | 3 937 |
| r360 | 534: sold debitor 934,28 | −934 |
| r310 | 537 | 452 124 |
| r210 = r260 | 332 (237,82); închiderea 6/7 → 351 → 336 → 332 | 238 |
| r390 | 452 124,31 − 28 470,38 + 26 293,07 + 3 936,63 − 934,28 = 452 949,35 | **452 949** |
| r190 = r400 | 453 187,17 | 453 187 |
| Anexa 3, r150 | 341.2: Kt 55 829 (majorare), Dt 55 829 (diminuare) | (0; 55 829; 55 829; 0) |

Corecții de mapare (clare, din comparația cu declarația):
1. **Totaluri din sume nerotunjite** (r390 = 452 949, nu 452 950 = suma rândurilor rotunjite); altfel r400 ≠ r190. Sumele de
   control „suma rândurilor = total” au toleranță de rotunjire.
2. **351** (rezultat financiar al închiderii anului în 1C) este cont de închidere ca 33x (`CLOSING_PREFIXES`): înregistrările
   6/7 ↔ 351 nu mai anulează veniturile și cheltuielile (altfel excedentul anului, r210, ieșea 0 în loc de 238; efect și în
   ONG17 / 5-CON pentru registre închise prin 351).
3. Anexa 3: trecerea între subconturile aceluiași rând (537.3 → 537.1) nu mai e majorare / diminuare.

Deduse din comparația celor două declarații pe aceeași balanță (**ipoteze**, vezi PUNCTE-DESCHISE): declarația corectată are în
Anexa 3 doar fondurile (r150), fără granturile 537 (r030: inițial 793 999 / 341 875 / 452 124), fără taxe de aderare (r110) și
fără excedent în r160 (238), iar Anexa 2 este zero (inițial 286 046 / 286 046 / 702 / 464 / 238), deși bilanțul păstrează
r210 = 238. Aplicația oferă ambele: `variant=corrected` (implicită, reproduce declarația corectată) și `variant=classic`
(completarea inițială; pe această balanță diferă cu 1 leu la r030 din rotunjire: 794 000 / 341 875 / 452 125). Ecranul RSF2 are
selectorul „Varianta”.

**Modificare (aliniere la logica 1C descrisă de utilizator):** rândurile 14 / 15 / 18 se înțeleg ca report / deductibil total / de reportat (înainte: de plată / calculată / nedeductibilă). TVA de plată (row9t > row15t) nu are rând în exemplu → avertisment. Proporția scade din row15t. Neacoperit: TVA la import, retururi, avansurile „în grupa 1/2”, soldul 2256 (Гр22 = 0).
