# Manualul utilizatorului ContaHub

Fluxul de lucru este cel din 1C: se configurează organizația, se introduc soldurile inițiale, se înregistrează documentele, se închide luna, se depun declarațiile. Meniul din stânga are secțiunile de mai jos; denumirile între ghilimele sunt cele din interfață.

## 1. Configurarea organizației
1. **Autentificare** (cont demo: `demo@contahub.local` / `demo12345`) → „Bazele mele” → *Bază nouă*. Expertul cere tipul firmei (ONG, SRL, ÎI, GȚ), IDNO, adresa, CAEM; după tip se pornesc doar modulele potrivite.
2. **Administrare → Informații despre organizație**: date de identificare, plătitor de TVA, birou fiscal, director, contabil-șef.
3. **Politica contabilă** (cu dată de la care se aplică; versiunile vechi se păstrează) și **Parametri de contabilizare**: conturile folosite implicit. Planul de conturi este cel oficial (Ordinul MF 119/2013); subconturile se adaugă doar sub conturi existente (**Cataloage → Planul de conturi**).
4. **Conturi bancare**, **Valute** și **Curs BNM** (descărcare automată sau import manual în lot).
5. **Utilizatori și drepturi**: roluri (administrator, contabil, auditor — acesta doar citește).
6. **Cataloage**: *Contrapartide* (căutare după IDNO sau denumire; furnizori noi se creează rapid), *Subdiviziuni*, *Articole de cheltuieli*.
7. ONG: **Granturi și ONG → Donatori / Finanțatori**, **Proiecte / granturi**, **Linii de buget** și **Versiuni și tranșe**. Marcați articolele de mișcare „sursă țintă” (**Bancă și casă → Articole de mișcare**).
8. Salarii: **Persoane fizice**, **Angajare**, **Tipuri de calcul**, **Cereri de scutire**, **Parametrii de contabilizare a salariului**.

### Identificarea automată după IDNO (registrele publice)

La *Bază nouă*, la crearea unei contrapartide (sau rapid, din document — doar cu IDNO) și în
**Informații despre organizație → „Completează din registru”**, programul caută IDNO-ul în registrele publice
și completează singur: denumirea completă, forma juridică (SRL, ÎI, GȚ, SA, AO, fundație — tipul firmei în expert),
adresa juridică, CUATM, conducătorul, data înregistrării și dacă e **plătitor de TVA** (cu data înregistrării).
Firma lichidată e semnalată.

Sursele (date deschise, dataset.gov.md): Registrul de stat al unităților de drept — întreprinderile și
organizațiile necomerciale (ASP, actualizat săptămânal) și lista SFS a plătitorilor de TVA (anuală) cu listele
trimestriale ale celor anulați. Registrele se încarcă în baza programului (fără fondatori — doar datele firmei):

```bash
docker compose exec api python -m app.registry.update
```

Worker-ul le actualizează apoi singur o dată pe săptămână. Fără internet: `--rsud company.xlsx --rson rson.xlsx
--vat lista.pdf --vat-cancelled anulati.pdf`. Lista TVA a SFS e la 31 decembrie a anului trecut (plus anulările
publicate; o listă lunară a înregistrărilor noi nu se publică). Pentru firmele înregistrate după aceea bifați
**„Plătitor de TVA”** în fișa contrapartidei (Cataloage → Contrapartide): factura lor poate avea TVA deductibilă și
fără codul TVA. Codul TVA (7 cifre) nu e în liste; îl aduce importul e-Factura, altfel se scrie din factură.

## 2. Solduri inițiale
- **Administrare → Solduri inițiale**: soldurile conturilor la data începerii evidenței în ContaHub (cu analitică: contrapartidă, proiect, finanțator, valută).
- Dacă veniți din 1C: **Administrare → Import din 1C** — „Previzualizare” nu scrie nimic (arată ce e nou, conturi necunoscute, erori); apoi importul, cu reconcilierea balanței.
  - Ce se poate aduce: planul de conturi, contrapartidele, soldurile la data de start (și pe parteneri), **nomenclatorul cu stocurile** (cantitate și sumă pe bun), **angajații** (nr. tabelar, nume, IDNP, data nașterii, sex), **mijloacele fixe** (nr. inventar, valoarea de intrare, amortizarea acumulată, data punerii în funcțiune, durata), articolele de cheltuieli, facturile primite.
  - Cel mai simplu: **Descarcă șablonul** (un CSV care se deschide în Excel), copiați în el datele din rapoartele 1C (balanța cu subconto, stocurile pe depozit, lista angajaților și a mijloacelor fixe), apoi Previzualizează → Importă. Merge și Excel cu o foaie pe secțiune, sau XML-ul exportat din 1C.
  - **Toată baza dintr-un fișier (cel mai simplu):** în 1C, *Администрирование → Обслуживание → Создание резервной копии* (baza în mod fișier) dă o arhivă `.zip` cu `1Cv8.1CD`. În ContaHub: **Import din 1C → Toată baza 1C dintr-un fișier** → *Citește baza* (arată organizația, perioada, documentele, totalurile Dt/Kt) → *Importă toată istoria*. Se aduc planul de conturi, partenerii, nomenclatorul, persoanele (cu IDNP), mijloacele fixe și toate înregistrările contabile cu subconto, câte un document pe fiecare document 1C — balanța și rapoartele pe conturi ies ca în 1C. Se importă într-o organizație nouă, fără înregistrări proprii; repetarea nu dublează nimic; fișierul se șterge de pe server după import.
  - Câte o organizație nouă pentru fiecare bază 1C. Înregistrările 1C cu o singură parte (conturile extrabilanțiere) apar în corespondență cu contul 000. Mijloacele fixe vin cu valoarea de intrare; durata de utilizare și începutul amortizării se completează înainte de închiderea lunii. Rândurile în valută se aduc în lei (suma în valută nu se păstrează); raportul importului arată câte sunt și câte subconto n-au găsit obiectul (ex. persoane fără IDNP).
  - Fiecare document 1C vine cu partenerul, suma și textul lui (destinația plății, numărul documentului băncii, comentariul), ca să-l găsiți după partener sau text.
  - Ce nu vine din înregistrări: rândurile facturilor (registrul TVA pe facturi), statele de salarii pe persoane, ordinele de plată neînregistrate (documentele «Платежное поручение» care n-au făcut mișcări) și politica contabilă (configurația 1C pentru Moldova nu o ține într-un registru separat) — acestea se completează în ContaHub. Bazele client-server (fără `1Cv8.1CD`) și bazele cu mai multe organizații nu se pot încă importa așa.
  - Copia `.dt` din Configurator nu se poate citi (format închis 1C).
  - Stocurile și mijloacele fixe trebuie să dea aceleași sume ca soldurile conturilor lor (211/217, 123, 124), altfel importul se oprește și arată diferența. Amortizarea lunară continuă de la soldul importat. Contractele de muncă se trec apoi la Salarii.
- Verificați cu **Balanța de verificare (OSV)** și **Cifre de control**.

## 3. Documente curente
- **Bancă și casă**: ordine de plată, încasări / plăți pe cont, încasări / plăți numerar, transferuri și conversii, decont de avans, registru de casă, extras de cont. **Import extras bancar** acceptă formatele băncilor (de ex. Agroindbank XML, în lot, cu deduplicare); **Export ordine de plată** pentru banca-client.
- **Achiziții**: *Facturi primite* (furnizor fără cod TVA = fără coloana TVA), *Documente scanate (AI)* (citire cu Anthropic sau Azure; verificați câmpurile înainte de validare), servicii primite, decontări, compensarea avansurilor. Plata se leagă de factură; nu se acceptă același furnizor + număr de două ori.
- **Vânzări**: facturi emise, încasări, sold clienți, e-Factura emisă.
- **Depozit**, **Mijloace fixe și INM**: intrare 121.3 → *Act de dare în exploatare* (Dt 123.5 / Kt 121.3, concomitent Dt 537 / Kt 341), amortizare lunară (Dt 341 / Kt 214). Pragul de mijloc fix este 12.000 lei și peste un an; sub prag, contul 213.
- **Salarii și personal**: calcul (impozit cumulativ anual numai pentru CIM, scutiri 2026; contractul civil separat, fără scutiri), plata (borderouri), IPC21.
- **ONG**: *Intrare de finanțare* (valută: Dt 243 / Kt 537 sau 425; lei: Dt 242 / Kt 537), *Trecere / vânzare valută* (Dt 242 / Kt 243, diferența de curs pe finanțator în 537), *Plăți pe proiect*, *Acte de stoc* (stocuri neutilizate: Dt 537 / Kt 535; la casare Dt 716 / Kt stoc și Dt 535 / Kt 616).
- **Operațiuni → Operațiune manuală / șabloane** pentru ce nu are document propriu. Documentele înregistrate se corectează prin anulare, nu prin ștergere.

## 4. Închiderea lunii (**Operațiuni → Închiderea lunii**)
Pașii se rulează în ordine și se pot anula doar cât luna nu e închisă:
1. amortizarea, salariile, reevaluarea valutară (243 și 425.x pe finanțator);
2. ONG: *Calcul surse țintă*, *Distribuirea cheltuielilor pe proiecte* (824.2 → 716), *Închiderea contului 537* pe contul proiectului (537 → 425);
3. închiderea conturilor 6/7 și a 81x/82x; la sfârșit de an, **Închiderea anului**.
4. **Verificări contabile** (greșeli de cont, 213 > 12.000, creanțe vechi, 521 plătit din alt proiect, 242 față de 357) și **Cifre de control**: 616 = 716; sold(123) − sold(124) = sold Kt 341.
5. **Administrare → Perioade închise / Data interzicerii modificării** blochează luna.

## 5. Declarații și rapoarte (**Rapoarte**, grupate: Salarii / Impozite / Taxe locale / Financiare)
- **IPC21** (lunar) și **IRM19**: din calculele de salarii; „Previzualizează” arată rândurile și sumele de control, apoi se exportă XML în formatul oficial.
- **5-CON** (trimestrial, în mii lei) și **ONG17**; **RSF2** (anual; previzualizarea arată anexele și sumele de control și avertizează dacă bilanțul nu e închis). Selectorul „Varianta”: *Declarația corectată* (implicită: Anexa 3 doar fondurile, Anexa 2 necompletată) sau *Clasică* (granturile în Anexa 3, Anexa 2 completată).
- **TVA**: cartea de achiziții / vânzări și decontul pe cote. **TVA12** (Rapoarte → Impozite și declarații fiscale): alegeți luna, verificați rândurile și sumele de control, apoi „Descarcă XML” (windows-1251). Cifrele vin din facturile fiscale înregistrate; o factură eliberată în luna următoare se include prin câmpul „Luna declarației” din „Contabilizarea fiscală TVA”.
- **Taxe locale**: în „Taxe locale — obiecte impozabile” se introduc clădirile și terenurile (valoarea impozabilă, cota consiliului local, data dobândirii); raportul „Impozit pe bunuri imobiliare” calculează impozitul anual și ratele, cu export Excel / PDF (nu există formular oficial în aplicație).
- **BASS (CNAS)** și **CNAM**: declarații lunare pe persoană din statul de plată, cu control față de IPC21; export Excel / PDF. Fișierul depus rămâne IPC21 (XML). Termenele apar în „Sarcinile contabilului”.
- Rapoarte financiare: bilanț, cont de profit și pierdere, OSV, fișa și analiza contului, cartea mare. Orice cifră se decriptează până la document.
- **Pachet pentru donator** și **Execuția bugetului** pe grant. **Sarcinile contabilului** arată termenele.

Ce nu e încă acoperit: vezi `PUNCTE-DESCHISE.md`.

## 6. Baza demo (ONG complet, pentru a vedea programul în lucru)

```bash
docker compose exec api python -m app.demo_ong
```

Folosește utilizatorul din `DEMO_EMAIL` / `DEMO_PASSWORD` (sau `--email` / `--password`) și creează
„Asociația Obștească „Comunitatea Activă”” cu octombrie – noiembrie 2026: proiect în EUR cu linii de buget,
cotizații, angajări prin ordin (3 CIM + un contract civil), pontaj, concediu, facturi de la furnizori, mijloc fix,
rechizite (casare), ordine de plată, avans și decont, conversie valutară, salarii cu plata impozitelor la
trezorerie, servicii prestate, închiderea lunilor (amortizare, reevaluare, 616 = 716) și verificarea tuturor
rapoartelor. Datele sunt fictive, dar cu IDNO / IDNP / IBAN corecte ca format. A doua rulare nu dublează datele.

### Bazele demo SRL, SRL plătitor de TVA, ÎI și GȚ

```bash
docker compose exec api python -m app.demo_entitati
```

Creează patru organizații (sau doar cele numite: `srl`, `srl_tva`, `ii`, `gt`) cu octombrie – noiembrie 2026:
- **SRL** neplătitor de TVA (atelier de mobilă): materiale, chirie, vânzări pe 611, producția (811 → 216 → 711, cost automat din raportul de producție),
  un angajat cu salariul pe 713 și plata impozitelor la trezorerie;
- **SRL plătitor de TVA** (comerț cu ridicata): capitalul social, mărfuri pe 217 cu TVA 20% inclusă în factura
  furnizorului (TVA deductibilă pe 534.4 și în registrul TVA), vânzări cu TVA, costul mărfurilor vândute (711),
  reglementarea TVA și declarația TVA12;
- **GȚ**: trei membri (fictivi) cu cotele 50/30/20%, recolta pe culturi și repartizarea venitului;
- **ÎI** și **GȚ** (partidă simplă): registrul-jurnal de venituri și cheltuieli se completează singur din încasări
  și plăți (venit = încasare, cheltuială = plată); transferurile casă ↔ bancă, aportul titularului și împrumuturile
  nu intră; un rând adăugat manual pentru același document îl înlocuiește pe cel automat.

Diferențe față de ONG: venitul din vânzări pe **611** (altele pe 612), factura primită fără proiect pe **713**
(sau contul ales pe rând), rezultatul lunii pe **351**, pașii ONG ai închiderii lunii apar „nu se aplică”.

### Costul mărfurilor vândute (automat)

Creați marfa în **Stocuri → Nomenclator** (contul 217) și alegeți-o în coloana **„Articol stoc”** pe rândul
facturii primite (tip „Mărfuri” / „Materiale”) și pe rândul facturii emise (cu cantitate). La înregistrarea
vânzării costul mediu ponderat trece singur Dt 711 — Kt 217; nota de stornare readuce marfa în stoc la costul
vânzării. Vânzarea peste cantitatea din stoc e refuzată („Stoc insuficient”). Rândurile fără articol se
înregistrează ca până acum (costul prin operație manuală).

**Producția proprie:** în **Depozit → Raport de producție pe tură** rândurile „Consum de materiale” (articol +
cantitate) și „Produs emis” (articol pe 216 + cantitate) se lasă **fără sumă**. La înregistrare consumul ia costul
mediu ponderat (Dt 811 — Kt 211), iar produsele primesc costul efectiv (Dt 216 — Kt 811): materialele raportului,
serviciile auxiliare trecute pe 811, minus deșeurile, plus cheltuielile deja adunate pe 811 până la data raportului
(salariile de producție, energia etc.; `allocate_811: false` în parametri le exclude). Mai multe produse își
împart costul după cantitate × „Preț planificat” (sau după cantitate). La vânzarea produsului cu „Articol stoc”
costul trece singur Dt 711 — Kt 216. O sumă scrisă de mână pe rând rămâne neschimbată.

**Secții și comenzi (locuri de cost):** creați subdiviziunile (Cataloage → Subdiviziuni, de ex. „Comanda 208”) și
alegeți-le pe operațiile manuale (811 / 821), în parametrii de contabilizare a salariului (salariul pe 811 al
secției) și în antetul raportului de producție: raportul ia atunci doar costurile acelei comenzi. **Producția în
curs** la sfârșitul lunii: rândul „Producție în curs (215)” cu suma evaluată rămâne pe 215, restul trece pe produse.
Salariul muncitorilor de producție: **Parametrii de contabilizare a salariului**, angajatul, contul 811 — salariul și
CNAS ajung în costul produselor. Conturile 215, 812 și 821 se adaugă singure bazelor SRL / SA.

**Repartizarea costurilor indirecte (821):** înregistrați costurile indirecte pe secția lor (operație manuală
Dt 821, cu subdiviziunea secției). Comenzile se creează ca subdiviziuni ale secției. În **Producție → Repartizarea
costurilor indirecte (821) pe comenzi** alegeți secția (sursa), baza și, pe rânduri, comenzile:
- **salariile directe** ale comenzii (Dt 811 — Kt 531) — implicit;
- **costurile directe** ale comenzii (tot Dt 811, fără costurile indirecte);
- **baza de pe rând** (ore-mașină, ore-om), scrisă în coloana „Baza”.

La înregistrare soldul 821 al secției se împarte proporțional (Dt 811 comanda — Kt 821), ultimul rând ia restul
din rotunjire; coeficientul rămâne pe rând. Perioada bazei: de la data din câmpul **Perioada bazei de la** până la data actului (gol = de la începutul lunii actului). Un
sold deja repartizat nu se mai repartizează a doua oară. Apoi raportul de producție al fiecărei comenzi ia și
costurile indirecte ale ei.

### Registrul-jurnal: rânduri nedeductibile

În **Registru-jurnal (partidă simplă)** rândurile venite din plăți au bifa „Deductibilă” și butonul „Categoria”:
debifați plățile care nu se scad din venit (impozitul pe venit al titularului, cheltuielile personale). Alegerea se
păstrează și la recalcularea registrului.

### Gospodăria țărănească (GȚ)

Ecranul **Gospodăria țărănească** (Rapoarte, pornit singur pentru GȚ) are trei file:
- **Membri** — numele, IDNP, conducător / membru, cota-parte (%), perioada; avertizează dacă cotele active nu fac 100%;
- **Recoltă** — data, cultura, parcela, suprafața, cantitatea; totalul și randamentul la hectar pe culturi;
- **Repartizarea venitului** — pe an: venitul din registrul-jurnal minus cheltuielile deductibile, impozitul
  pe venit **7%** (Codul fiscal art. 15 lit. c; cota e dată cu perioadă de valabilitate, se adaugă alta dacă legea
  se schimbă) și venitul net împărțit membrilor după cotă × zilele de membru în an.

### Contribuția CNAS pe o linie de buget separată

În fișa proiectului (**Granturi**) alegeți „Linia pentru CNAS (24%)”: contribuția angajatorului din toate
contractele proiectului se înregistrează pe acea linie (salariul rămâne pe linia lui). O excepție se pune pe
rândul de finanțare al contractului, coloana „Linia CNAS”. Execuția bugetului și raportul „Salarii pe proiecte”
arată CNAS pe linia aleasă.

### Concediul înregistrat după validarea pontajului

Calculul nu mai plătește dublu: zilele de concediu / boală / absență se scad și din pontajul validat, iar
pasul „Salarii” al închiderii lunii afișează avertismentul „refaceți pontajul”.

## 7. Facturi din poze / PDF și asistentul AI

### Documente scanate → factură primită (**Achiziții → Documente scanate (AI)**)

**Din Google Drive, fără încărcare manuală:** conectați Drive la *Administrare → Stocare originale*. În Drive apare folderul **„De încărcat”**. Puneți acolo facturile scanate (PDF sau poze; pe luni, de ex. `2026-01`, sau grămadă) — și din telefon, cu aplicația Google Drive. În ContaHub apăsați **„Preia din Google Drive”**: fiecare fișier devine document scanat, e recunoscut cu AI și mutat în „De încărcat/Preluate”, ca să nu se ia de două ori. Câte 25 la o apăsare; același fișier încărcat de două ori se sare.

1. Încărcați poza sau PDF-ul, apăsați „Citește cu AI”. Se citesc furnizorul, IDNO, codul TVA, seria, numărul, data, totalul, TVA pe cote și toate rândurile. Dacă rândurile nu dau totalul, AI recitește automat o dată; dacă tot nu se potrivesc, apare un avertisment.
2. „Factură din scan” creează factura primită. Fiecare rând primește felul lui, cu motivul scris alături:
   - **mijloc fix** (123): bun durabil cu valoarea unitară mai mare decât pragul din *Setări verificări* (implicit 12 000 lei, ca în Codul fiscal art. 26¹; poate fi coborât în politica contabilă, de ex. 6 000 lei). La neplătitorul de TVA, TVA intră în valoare;
   - **OMVSD** (213): unelte, inventar, mobilier, tehnică sub prag — se primesc pe 213; când le dați în folosință bifați pe rând „dat în exploatare” (cheltuială);
   - **materiale** (211): consumabile (hârtie, cartușe, combustibil, piese, materiale de construcție);
   - **mărfuri** (217): la firmele cu comerț (cu amănuntul / ridicata), bunurile de revânzare;
   - **servicii**: chirie, comunicații, energie, transport, reparații — la cheltuieli.
   Bunurile (materiale, mărfuri) se caută în nomenclator după denumire (și cu mici greșeli de citire); cele noi se adaugă automat. „Verificați” marchează rândurile nesigure.
3. Bifa **„un rând pe cotă de TVA”** (la plătitorii de TVA e pusă din start; alegerea se ține minte): factura se adună doar pe cote (ex. 7 000 lei cu TVA 8% și 5 000 lei cu TVA 20%), fără poziții în nomenclator — cum lucrează des plătitorii de TVA. Pe aceeași cotă rămân separate doar mijloacele fixe, OMVSD și serviciile (au alte conturi); mărfurile și materialele se adună împreună.
4. **Legarea de nomenclator**: în tabelul „Rândurile facturii create”, coloana *Nomenclator* arată bunul legat (găsit, adăugat nou sau după o potrivire ținută minte) și alternativele cele mai apropiate, cu procentul de asemănare; **Caută** caută în tot nomenclatorul. Alegeți bunul, scrieți câte unități de evidență are o unitate de pe factură (ex. 1 bax = 12 buc; suma rândului rămâne aceeași) și apăsați **Leagă**. Alegerea se ține minte: la facturile următoare ale aceluiași furnizor, aceeași denumire se leagă singură. Se poate schimba până la înregistrarea facturii.

### Asistentul (butonul „Asistent” sau **Principal → Asistent AI**)
- Răspunde din datele organizației (solduri, facturi, cote fiscale, setări).
- **Propune modificări**, aplicate doar la clic pe „Aplică”: factura primită neînregistrată (număr, dată, cantitate, preț, cota TVA, felul rândului, rânduri noi / șterse), pragul mijloacelor fixe și alte setări de calcul, cote fiscale noi (cu temeiul legal), aspectul interfeței (culoare, mărimea literelor, densitate, locul butoanelor, tema întunecată — și din *Setări personale*).
- **Noutăți fiscale**: asistentul caută pe internet (SFS, Monitorul Fiscal, MF, legis.md) și le pune în widgetul „Noutăți fiscale” de pe pagina inițială. Contabilul-șef citește rezumatul și sursa, apoi „Am citit, accept” — cotele propuse intră în program de la data intrării în vigoare (cota veche se închide automat) — sau „Ignoră”.

### Panoul conducătorului: banii pe un ecran
**Pentru conducător** arată dintr-o privire: *Finanțele sunt în ordine?* — banii de azi în bancă și casă, salariile și impozitele de plătit (acoperite sau cât lipsește, procent din sold), facturile neîncasate după termen și declarațiile întârziate; soldul pe fiecare cont bancar (și în valută); clienții care întârzie plata (sumă, zile). Asistentul răspunde la „avem bani destui pentru…?” și „a plătit clientul X?”.

### Plăți de făcut (**Bancă și casă → Plăți de făcut**)
Toate facturile primite înregistrate și neachitate, de la toți furnizorii. Bifați ce plătiți (suma poate fi parțială), alegeți contul din care plătiți — oricare din conturile firmei, cu soldul lui; dacă bifați mai mult decât soldul, programul vă spune. **„Fă ordinele de plată”** face câte un ordin pe factură, cu destinația completată („Achitarea facturii … din …, inclusiv TVA … lei”) și legat de factură (nu se mai propune a doua oară). Apoi **Export ordine de plată** → fișierul pentru bancă. Coloana IBAN arată furnizorii fără cont bancar salvat.

### Bugete pe cheltuieli (**Cataloage → Bugete pe cheltuieli**)
Pe fiecare articol de cheltuieli (chirie, comunicații, transport…) puneți bugetul pe an. Programul arată cât s-a cheltuit (din facturile și operațiunile cu acel articol, fără TVA), cât a rămas și procentul. La *Plăți de făcut*, factura cu un articol peste buget apare cu ⚠ înainte s-o plătiți.

**Din Excel:** „Din Excel / CSV” → alegeți fișierul → *Previzualizează* → *Importă bugetul pe <an>*. Tabelul are o coloană „Articol” (sau „Denumire”, „Статья”) și una „Buget” / „Suma” pe an — sau 12 coloane pe luni (ian, feb, … dec), care se adună. Rândul „Total” și rândurile fără sumă se sar; articolele noi se creează singure; importul repetat înlocuiește bugetul. *Descarcă șablonul* dă un exemplu gata de completat.

### Costul de producție (**Rapoarte → Financiare → Costul de producție**)
Din rapoartele de producție înregistrate: fiecare produs cu cantitatea, costul total, **costul pe unitate** și abaterea față de prețul planificat (peste 10% e semnalat). Dedesubt — din ce e făcut costul: materiale, salarii și contribuții, amortizare, costuri indirecte, servicii/energie/chirie, cu procente; plus cât a trecut în produse și cât a rămas pe 811 (producție în curs sau nerepartizat). Ca programul să calculeze singur costul, lăsați suma produsului goală în raportul de producție: intră materialele consumate și tot ce s-a adunat pe 811 până la data raportului (salarii, amortizare, energie), împărțit pe produse după cantitate × prețul planificat.

### Facturi primite din e-Factura (**Bancă și casă → e-Factura**)
Cu utilizatorul API e-Factura salvat, facturile primite se preiau singure în fiecare zi (sau „Preia acum”). Tabelul „Facturi primite din e-Factura” arată furnizorul, suma și starea: *gata de înregistrat* sau *de verificat* (rânduri fără cont — primesc contul implicit). Bifați și **„Înregistrează bifatele”**; cea care nu se poate înregistra rămâne, cu motivul (ex. la ONG lipsește linia de buget). După înregistrare apar la *Plăți de făcut*. Semnarea facturii de cumpărător (MSign) și refuzul se fac în portalul e-Factura: semnătura electronică nu poate fi pusă de program fără acordul SFS pentru integrarea automată.

### Salariile lunii (**Salarii și personal → Salariile lunii**)
Un singur ecran pe lună, cu pașii bifați pe rând: 1) angajații și contractele, 2) pontajul, 3) **Calculează** (calculul și înregistrarea salariului), 4) plățile — tabelul arată pentru salariul net, impozitul pe venit, CNAS și CNAM cât e calculat, cât e deja în ordine de plată și cât a rămas; **„Fă ordinele de plată”** face ordinele cumulate pentru tot ce a rămas (impozitele la Trezorerie, cu IBAN-ul pe fiecare impozit din fișa contrapartidei „Ministerul Finanțelor / Trezoreria”), apoi *Export ordine de plată* pentru bancă; 5) IPC21, cu termenul (25 a lunii următoare). Apăsat a doua oară, nu dublează ordinele.

### Potrivirea încasărilor (**Vânzări → Potrivirea încasărilor**)
Încasările de la clienți din extras sau casă care nu sunt legate de facturi. Programul propune factura: întâi cea al cărei număr apare în destinația plății, apoi cea cu exact aceeași sumă, apoi cele mai vechi facturi neachitate ale clientului. Bifați și **„Leagă bifatele”** — facturile devin achitate (sau cu rest), iar suma rămasă se păstrează ca avans și se propune la următoarea factură a clientului. Legarea nu schimbă înregistrările contabile; schimbă doar starea facturilor, clienții întârziați de pe panou și răspunsul asistentului „a plătit clientul?”.

### Legătura cu e-Factura (utilizatorul API)
Utilizatorul și parola API create în portalul e-Factura se scriu doar în program: **Bancă și casă → e-Factura → Legătura API** (parola se păstrează criptată), mediul *producție* pentru facturile reale (*test* — pentru utilizatorul de test), apoi **Salvează** și **Preia acum**. Nu le trimiteți nimănui pe chat sau e-mail.

