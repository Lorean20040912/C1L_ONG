# Puncte deschise ContaHub

Consolidare a secțiunilor „Rămas / limite / de confirmat” din `docs/analiza-gap/*.md` și din `DEZVOLTARE.md`. Sursa fiecărui punct e în paranteze (lotul).

## 1. De confirmat de contabilul-șef

**Cote și formule fiscale**
- Indemnizația de boală: procentele după stagiu (60/65/70/80), media zilnică — aliniată cu 1C: (venit / zile lucrate × normă) / (zile calendaristice − sărbători), la concediu, compensație și boală și tratamentul fiscal al ajutorului material — acum se impozitează întreaga sumă (L5).
- Schema XML 5-CON: alinierea la `5CON_xsd_2023` față de varianta implementată (`docs/07-specificatie-5CON.md`).
- RSF2 — conturile alese (nu cifrele, care reproduc declarațiile reale): granturi = 537 (+425 cu proiect), majorări = rulaj creditor, diminuări = rulaj debitor, taxe de aderare = 425 fără proiect (DEZVOLTARE, p. 5) — acestea au rămas doar în varianta `classic`.
- **RSF2 2025 corectat (`tva12-rsf2`)** — cifrele din balanța 2025 sunt reproduse exact în varianta `corrected` (implicită), dar *motivele* diferențelor față de declarația inițială sunt deduse, nu confirmate: (1) Anexa 3 fără granturi (r030), fără taxe de aderare (r110) și fără excedent în fondul de autofinanțare (r160) — doar fondurile 341.2; (2) Anexa 2 (venituri și cheltuieli) necompletată (zero), deși bilanțul păstrează excedentul r210 = 238; (3) 521 cu sold debitor (avans plătit, 28 470) rămâne în r330 ca valoare negativă, nu în creanțe (r110); la fel 534 cu sold debitor în r360 (−934); (4) rotunjirea: totalurile din sume nerotunjite (r390 = 452 949). Se confirmă dacă regula e generală sau specifică acelei declarații; dacă nu, se folosește `variant=classic`.
- **351** = „Итоговый финансовый результат” (Rezultat financiar final) în planul 1C (`ChartsOfAccounts/Хозрасчетный`): cont de închidere ca 33x — veniturile și cheltuielile se închid prin 351 → 336; tratamentul din cod corespunde.
- **TVA12 (`tva12-rsf2`)**: `row14t` = TVA reportată din luna precedentă, `row15t` = report + dedusă − nedeductibilă, `row18t` = TVA de reportat (logica 1C; TVA de plată nu are rând cunoscut, doar avertisment; neacoperit: import, retururi, avansuri în grupa 1/2, soldul 2256); rândurile `row5t`–`row8t`, `row10t`, `row12t`, `row13t`, `row16t`, `row17t`, `row19t` rămân goale (fără corespondent confirmat); `group3t` (115 / 01) și `liberIs` (0) sunt constantele din exemplu; cumpărătorul fără IDNO = `000000000000001`; excedentul de TVA reportat și TVA de recuperat nu au rând cunoscut (apar doar ca avertisment); livrările cu cote ≠ 20% / 8%, neimpozabile și stingerile de avans nu au rând propriu; `nrFact` fără spațiile de umplere ale exportului inițial.

**Conturi implicite alese de echipă (setări modificabile)**
- Achiziții / vânzări L2: 221, 224, 521, 523, 534.4 (TVA colectată și deductibilă), 617/618, 217, 241, 712; contul taxei vamale se alege în document (L2).
- Depozit L3: ambalaje, 218 adaos, conturile în afara bilanțului pentru materia clientului, `dep_*` (L3).
- Politica contabilă: `acc_vat_nondeductible` (713), `acc_markup` (218), `acc_markup_stock` (217), `acc_markup_cost` (711), `acc_year_result` (333) (L6).
- Reevaluarea 425.x: contrapartida 537 pentru creșterea / scăderea soldului în valută (nko2).
- TVA deductibilă pe factura primită generică: decizie net / brut (L2b).

**Taxe locale și BASS / CNAM (lotul `tl`)**
- Cotele impozitului pe bunuri imobiliare nu sunt în cod: se introduc pe obiect (stabilite de consiliul local), la fel valoarea impozabilă; de confirmat metoda de calcul pentru fiecare tip de obiect (clădiri cu valoare estimată / terenuri cu valoare normativă).
- Proratarea pe luni: luna dobândirii / înstrăinării se numără integral (`app/localtax/service.py`).
- Termenele ratelor (15 iulie și 15 octombrie, două rate egale) sunt valori implicite de confirmat (`INSTALLMENT_DUE`); apar în calendar ca „termen de confirmat”, doar pentru organizațiile cu obiecte impozabile active.
- CNAM: în calcul se stochează doar prima reținută de la angajat (`cnam_employee`); prima angajatorului nu apare în raportul `cnam`.

**Alte ipoteze**
- Compensarea avansului stornează TVA-ul din avans la fiecare rând cu cotă > 0, presupunând că a fost înregistrat „TVA pe avans” (L2).
- Casarea mijlocului fix cu fond: valoarea rămasă se regularizează Dt 341 / Kt 123.5, nu pe 537 (L4b).
- Adaosul comercial: metoda medie pe rulajele 217/218, fără prețuri de vânzare pe articol (L6).

## 2. Neimplementat

**Integrări externe**
- Transportul efectiv al e-Facturii către SFS (semnare, trimitere automată); statutul se ține manual (L2, L2b).
- e-Factura pentru vânzarea prin comision și comerțul cu amănuntul (nu se emite factură pe client) (L2b).
- Stocarea externă pe Google Drive (DEZVOLTARE, `fixb`).
- Declarația TVA12 în XML oficial (nu există exemplu în `docs/exemple-fisc`; nu se inventează) (L7).
- Rapoarte *Taxe locale* (impozit pe bunuri imobiliare, terenuri): fără calcul și fără format de export (DEZVOLTARE, p. 14).
- BASS / CNAS / CNAM doar ca raport de control, nu ca declarații separate (L7).
- *Taxe locale* (impozit pe bunuri imobiliare, terenuri): calculul și exportul de verificare (tabel / Excel / PDF) există (lotul `tl`), dar **nu există format oficial de depunere**. De furnizat de utilizator: exemplul de declarație / formular către primărie (XML sau formularul oficial) și baza legală a cotelor și a termenelor de plată; până atunci nu se generează XML.
- BASS / CNAS / CNAM: declarațiile proprii (`bass`, `cnam`) sunt construite din salarii, cu export de verificare (Excel / PDF); fișierul depus rămâne IPC21. **De furnizat de utilizator**: un exemplu XML oficial pentru o eventuală declarație BASS / CNAM separată de IPC21 (dacă există) — fără el nu se generează XML.

**Salarii (L5, nko2)**
- Metoda de cheltuială „la plată” (refuzată explicit; doar „la calcul”).
- Ajutor material cu scutire legală; concediu plătit în avans. (Sărbătorile legale se scad acum din zilele de concediu, ca în 1C.)
- Tipărirea ordinului de angajare și a foii de calcul; import de la bancă al confirmării transferurilor salariale; comision bancar pe proiect salarial.
- Varianta „proiect = subdiviziune” în Calcul / Concediu / Boală; salariul în valută; „Calculează datorie” pe documente existente; stingerea automată a datoriei din încasarea țintă; selector de persoane pentru cheia liniilor pe salarii.

**Mijloace financiare (L1)**
- Reevaluarea automată a casei în valută la sfârșit de lună.
- Import separat al extrasului de card; import Z din registratorul fiscal; TVA pe raportul Z; returnări separate la registrator.
- Descărcarea cursurilor BNM depinde de accesul la bnm.md; alternativ, import manual în lot.

**Altele**
- 12.2.3 actualizări, 12.2.11 căutare full-text, 12.6.2 rapoarte externe (L8).
- 12.4 e-mail: implementat pentru notificări (termene, sarcini, atribuiri; vezi DEZVOLTARE.md). Calendarul termenelor (zile nelucrătoare, abonări, tipuri) e implementat; de confirmat: lista sărbătorilor (1 iunie), zilele mutate prin hotărâre de guvern 2026–2027, termenele `SALARIU`/`VERIFICARE_LUNA`, art. 129 pct. 8 Cod fiscal. Rămân de confirmat: trimiterea documentelor/rapoartelor tipărite ca atașament, șabloanele de text finale, ora de trimitere a rezumatului zilnic (acum la prima rulare a zilei) și testarea cu serverul SMTP real al organizației.
- Schimb automat bidirecțional între baze; importul de pachet doar prin „Import bază → adaugă ce lipsește” (L8).
- Butoane „marcare pentru ștergere” în listele altor loturi (doar API, `POST /service/marked`); comparația versiunilor politicii contabile doar în API (L8).
- Ecran dedicat de configurare a ANM în afara `writeoff_items` (L6).
- Casarea din ecranul vechi „Casare” (`fix6`) nu creează document `l4_documents` — pentru actul tipărit se folosește ecranul nou (L4b).
- `docker compose up --build` de verificat o dată pe o mașină cu Docker (DEZVOLTARE, p. 4).

### Inspirate din Saldo (realizate; de confirmat)
- Regulile pe furnizor + „De ce” + „De verificat” (eșantion ~10%): pragul eșantionului de confirmat.
- IT Park: minimul impozitului unic = 30% × salariul mediu prognozat × angajați (setat în Politică); conturile Dt 731 / Kt 534 implicite — de confirmat.
- Calendar pe regim (general / IMM 4% / IT Park); EI-7/EI-8 și INR14 inactive implicit.
- e-Factura API: de probat de pe o rețea din Moldova cu un utilizator API real (vezi `docs/14-integrari-efactura-banca-ai.md`).
- maib: necesită contract (Open Banking TPP sau integrare directă).

## 3. Limitări

- Formulele documentelor L2 sunt construite în cod (`app/l2/service.py`), nu în `posting_rules`; de mutat în reguli standard dacă se cer formule editabile (L2).
- Valută / u.c. în L2: diferențele de curs rămân în închiderea lunii (L2).
- Stornarea este contra-înregistrare (nu „storno roșu” cu sume negative), motorul de înregistrare cere sume pozitive (L6).
- Reglementarea TVA fixează cifrele lunii și înregistrează doar TVA nedeductibilă; compensarea 534.4 cu bugetul se face prin ordinul de plată (L6).
- Mijloacele fixe fără fond și ANM nu setează `expense_account_id`; amortizarea lor merge pe formula din închiderea lunii (L4b).
- Soldul pe depozit nu e urmărit în registru (doar documentar); actele de producție sunt simplificate (L3).
- PDF-ul declarațiilor reglementate este ieșire de verificare / tipar, nu formularul oficial; fișierul depus rămâne XML (L7).
- Setările de coloane ale rapoartelor sunt fixe (fără designer ca în 1C) (L7).
- Restabilirea copiei de rezervă cere aceeași versiune de schemă; utilizatorii inexistenți devin NULL unde coloana permite (L8).
- Tipărirea documentelor din trezorerie / vânzări se face din browser („Salvare ca PDF”), nu pe server (DEZVOLTARE, `fix7`, `fixa`).
- Interdicția de modificare se aplică la înregistrare / anulare; editarea antetelor neînregistrate nu o verifică în toate loturile (L8).

## Din citirea exportului 1C — nerealizat încă (conturile exacte de confirmat de contabil)
- Salariu depus: realizat după planul 1C — la depunere Dt 531 / Kt 531.2 „Obligații față de deponenți” (cont creat automat sub 531), iar plata ulterioară se face din 531.2. Cartea deponenților = raportul „Salarii neachitate”.
- Cotizația sindicală: realizată ca în 1C (ПРФВЗ = baza × % / 100, baza fără indemnizații de boală), ca fel de reținere „Cotizație sindicală”; la plată Dt 531 / Kt 544 (în 1C contul se alege pe reținere, fără implicit).
- Tichete de masă: realizat ca în 1C (zile lucrate / ore÷8, Dt cheltuială — Kt 532.2.1; cumpărare/eliberare prin Documente bănești 246.1). Salariu net→brut: realizat (formula 1C, verificată cu calculul direct). Foaia de parcurs există în Depozit.
- Absență nemotivată (fără plată) și staționare (% din salariul tarifar, implicit 50% — Codul muncii art. 80): realizate ca în 1C. Rapoarte noi: concedii rămase (28 zile/an, pe ani de muncă), angajați/concediați, registrul indemnizațiilor medicale.
- Încă netratate: cerere de plată (ПлатежноеТребование — nu se folosește în MD), IU17 / TAXI18 (nu privesc ONG).
- Taxe locale: ca în planul 1C — Dt 713.3 / Kt 534.6 (dacă subconturile lipsesc, se folosesc 713 / 534); se pot schimba pe rând.

- Raportul M1 (trimestrial): rândurile 10–120 după 1C; rândurile pentru medici (31, 74) și în natură (72) sunt 0, aplicația nu ține aceste categorii.
- Analiza calculelor și reținerilor, analiza cheltuielilor pentru retribuirea muncii, dinamica datoriilor cumpărătorilor / către furnizori — realizate ca în 1C. M1: rândul 71 cuprinde doar plățile pentru timp nelucrat (aplicația nu are premii separate).
- Nerealizate: „Raport cu privire la petrol” (în 1C corpul raportului este gol, comentat), „Analiza financiară” (în 1C pe bilanțul rusesc, în mii de ruble).
- Controlul utilizării scutirilor și acordurile la prelucrarea datelor personale (cu retragere, rapoarte valabile / care expiră) — realizate ca în 1C.
- Rezerva de concedii: realizată ca în 1C (РезервОтпусков) — metoda obligațiilor (media zilnică × zile rămase + CNAS, ajustare la soldul 538.1.1/538.1.2) și metoda normativă (fond salarii × %). Plata concediului/compensației din rezervă (Dt 538.1.1 / 538.1.2, coeficient Мин(sold/sumă, 1), restul pe cheltuieli) — ca în 1C, se activează din Politica contabilă.
- Asistent AI / citirea facturilor: Anthropic, Gemini (GEMINI_API_KEY, model implicit gemini-3.5-flash-lite) sau Azure Document Intelligence. Azure verificat pe o factură de test; Gemini testat doar cu răspunsuri simulate (cheia nu este configurată în mediul de test).
- Amortizarea MF comparată cu 1C (УчетОС.ПодготовитьТаблицуАмортизацияОС): liniară și pe volum — identice; soldul degresiv rescris ca în 1C (baza anului × coeficientul de accelerare din fișă); adăugată metoda „suma cifrelor anilor”. Diferență păstrată: amortizarea începe din luna următoare punerii în funcțiune (SNC; în 1C e opțiune de politică, implicit de la data punerii în funcțiune, pro rata zilelor). Metoda „după normă %” (ПоЕНАОФ) se acoperă prin norma → durata în luni (diferențe de rotunjire la norme care nu împart exact 1200).
- Module 1C neaplicabile în Moldova sau neimplementate: РасчетИмущественныхНалогов (impozitele rusești pe proprietate, transport, teren — baza rusă; la noi taxele locale sunt în lotul `tl`); УчетНалогов — contribuțiile pentru rezidenții parcurilor IT (impozit unic) nu sunt implementate; restul modulului e baza rusă (ПФР/ФСС/ФОМС). Modulul НКО (Dt 537 Kt 616 la cheltuielile 716.1, linia bugetară din subdiviziune la salarii) corespunde loturilor nko.
