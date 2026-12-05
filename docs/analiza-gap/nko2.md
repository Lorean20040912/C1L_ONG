# Lotul nko2 — închiderea lunii ONG și ecranele rămase

Pornit din „Rămas deschis” al lotului `nko` (DEZVOLTARE.md) și din cap. 10.3.7 (reevaluarea valutară, lăsată deschisă de L1).

| Cerință | Stare înainte | Stare acum |
|---|---|---|
| Ecrane ONG: proiecte, linii bugetare, donori, politică ONG, calcul surse țintă, încasare țintă, distribuire, închidere 537, fișa pe proiecte | existau (meniul „Granturi și ONG”) | neschimbate (nu s-au duplicat) |
| Curs istoric al liniei bugetare | doar API | ecran „Cursul liniei bugetare” |
| Linia bugetară pe salarii (prioritate tip calcul → angajat → subdiviziune → organizație) | doar API | ecran „Linii bugetare pe salarii” |
| Plăți „pe proiect” (metoda de casă) | doar `PUT` | ecran „Plăți pe proiect” + `GET /nko/payments?marked=` |
| Asistentul de închidere: distribuire 824.2, închidere 537 | rute proprii | pașii `nko_distribution`, `nko_closing_537` (se anulează în ordine inversă; refacerea nu dublează) |
| Reevaluare 243 și 425.x pe finanțator, diferența în 537 (10.3.7) | doar 243 (`ffx`), în ecran propriu | pasul `nko_reval`: 243 **și** 425.x; reguli noi `reval_up_425` / `reval_down_425` (migrarea `nk2_0001`) |
| Cifre de control 616 = 716 și 123 − 124 = 341 | 123−124=341 doar în ecranul „Cifre de control” | pasul `nko_checks`: Kt 616 = Dt 716 de la 1 ianuarie; 123 − 124 = Kt 341 (din `ffx.control_figures`) |
| Fișa pe proiecte / linii bugetare | existau | neschimbate |

## Decizii
- Pașii ONG sunt opționali (nu blochează statusul „done” al lunii) și își păstrează documentele proprii; asistentul doar le declanșează/anulează.
- Reevaluarea 425.x: soldul creditor în valută al contului 425.x pe finanțator se aduce la cursul BNM din ultima zi; creștere = Dt 537 — Kt 425, scădere invers. Compensează reevaluarea lui 243 pentru aceeași sursă (537 net = 0). **Ipoteză de confirmat de contabilul-șef**: contrapartida 537.
- Când organizația are finanțatori, pasul generic „Diferențe de curs” omite 243 și 425.x (altfel ar reevalua de două ori); restul conturilor valutare rămân în pasul generic.
- Ordinea în asistent: distribuire → reevaluare → diferențe de curs → … → închidere 537 → închiderea conturilor → cifre de control ONG → verificări.

## Rămas deschis
Varianta „proiect = subdiviziune” în Calcul/Concediu/Boală, salariul în valută, ștampilarea „Calculează datorie” pe documente existente, stingerea automată a datoriei din încasarea țintă. Cheia (`ref_key`) a liniilor pe salarii se introduce ca text (cod venit / id), fără selector de persoane.
