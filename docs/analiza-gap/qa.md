# QA în browser (Playwright, cont demo, 1440×900)

Parcurse ~175 din cele 204 legături din meniu (secțiunile Conducătorului, Bancă și casă, Vânzări, Achiziții, Mijloace fixe, Salarii, Granturi/ONG, Operațiuni, Rapoarte, Cataloage, Administrare): niciun ecran gol/„în lucru”, nicio eroare 5xx, nicio excepție JS, fără tabele care depășesc ecranul.

## Găsit / reparat
- Administrare › Parametri de contabilizare: avertisment React „Received NaN” (câmp numeric fără valoare) — **reparat** (valoarea implicită sau câmp gol).

## Verificat, nu sunt defecte
- „Stat de plată detaliat” / „Salarii neachitate”: formular cu „Generează”, tabelul apare după apăsare.
- 401 pe `service/heartbeat` la expirarea jetonului: reînnoire normală (refresh), apoi reluare.
- Cuvinte „Import/Export/Date” sunt termeni valizi în română.

## Rămas
- Apăsarea sistematică a butoanelor Creare/Postează/Generează/Export nu a fost automatizată complet (parcurgerea durează mult); ~30 de legături din meniu nu au fost parcurse automat (script de ordonare a listelor).
- Teste backend noi: nu au fost necesare (nicio eroare de backend găsită).
