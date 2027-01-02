# Cerințe ale utilizatorului (contabil-șef) — de respectat în orice lot

Obiectiv: soft contabil profesional, la nivelul 1C:Contabilitate 8 (config. „Contabilitatea pentru Moldova”, ed. 3.0), PLUS corecturile de mai jos. ONG are prioritate; apoi celelalte forme organizatorice.
Referințe: `docs/referinte-1c/nko-instructiune-1c.txt` (modul ONG din 1C), `docs/referinte-1c/ghid-1c-contabilitate-moldova-cuprins.txt` (cuprinsul ghidului 1C, 12 capitole), `docs/exemple-fisc/` (declarații reale anonimizate), planul de conturi oficial (Ordinul MF 119/2013).
Ordine de lucru: ÎNTÂI funcțiile complete, apoi testele, documentația la sfârșit. UI în română. Nu se face merge în `main`. Fără mențiuni AI/Co-Authored-By în commit-uri.

## Reguli fiscale / contabile fixate (nu le încălca)
1. Impozit pe salarii: cumulativ anual, doar CIM, cu scutiri 2026 (personală 29.700, majoră 34.620, soț/soție 21.780, întreținut 9.900, dizabilitate 21.780; pierdută la venit anual ≥ 360.000; venit întreținut ≤ 12.400). Contractul civil/prestări servicii (cod PL) separat, fără scutiri, NU se amestecă în baza cumulativă CIM. Cumul intern (același angajator, scutiri o dată) și cumul extern (la alt angajator).
2. Plan de conturi = cel oficial (Ordinul MF 119/2013); fără conturi inventate.
3. ONG (vezi nko-instructiune-1c.txt): încasare surse țintă Kt 425; consum Dt 537; la Dt 716 automat Dt 537/Kt 616; închidere lunară 537 pe contul proiectului; 616 = 716 (cifră de control). Surse de la finanțator: valută Dt 243/Kt 537(425), lei Dt 242/Kt 537; trecere valută→lei Dt 242/Kt 243; diferențe de curs pe finanțator în 537. Analitica 537 pe finanțator/proiect.
4. Mijloace fixe: intrare 121.3 → act dare în exploatare Dt 123.5/Kt 121.3 + formare fond Dt 537/Kt 341(3412); amortizare Dt 341/Kt 214; cifră de control sold(123)−sold(124)=sold Kt 341. Prag mijloc fix: > 12.000 lei și > 1 an (art. 261 Cod fiscal); sub prag 213.
5. Stocuri neutilizate în luna procurării: Dt 211/213/216/217 Kt 521 + Dt 537 / Kt 535; la casare Dt 716 / Kt stoc + Dt 535 / Kt 616.
6. Factura fără TVA (furnizor neplătitor) nu cere TVA, ca în 1C. Furnizori noi creabili rapid; autocompletare IDNO↔denumire.
7. Import din copie de rezervă 1C; import extrase bancare (Agroindbank XML etc.) în lot; OCR facturi (Anthropic sau Azure).
8. Declarații reglementate reproduc cifrele declarațiilor reale: IPC21, IRM19, ONG17, 5-CON, RSF2, TVA. Rapoartele grupate în meniu: Salarii / Impozite / Taxe locale / Financiare.
9. Verificări contabile automate (211.9 greșit, 213 > 12.000, 224 vechi, 521 plătit din alt proiect, 242 vs 357, cifre de control) — extinde-le cu orice regulă nouă.
10. Bifele (checkbox) aranjate uniform; genuri de activitate specifice formei organizatorice (ONG implicit).
11. Tot ce e în 1C trebuie să existe, cu același flux de lucru (documente, jurnale, rapoarte cu decriptare, închiderea lunii/anului), plus tot ce e mai sus.

## Cum lucrează un lot
- Compară aplicația cu capitolele 1C indicate în prompt (cuprinsul din `docs/referinte-1c/`), scrie lista diferențelor în `docs/analiza-gap/<lot>.md`, apoi implementează TOT ce lipsește (prioritate ONG), fără a rupe ce merge.
- Migrații Alembic cu prefixul lotului; un singur head la final (două head-uri → migrare `mrg_`). Verificări: `service postgresql start`; `cd backend && DATABASE_URL=postgresql+psycopg://contahub:contahub@localhost:5432/contahub pytest -p no:warnings`; `alembic upgrade head && alembic check`; `cd frontend && npm run build`.
- Fișiere comune (tabs.ts, sections.ts, client.ts, types.ts, models.py, DEZVOLTARE.md): modificări minime, păstrează ambele părți la conflicte.
- Commit-uri mici în română, push pe ramura lotului, raport ≤8 rânduri (gata / rămas).
