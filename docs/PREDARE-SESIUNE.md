# Predare către o sesiune nouă de orchestrare (ContaHub)

## Rol
Sesiunea „administrare” (orchestrator): deleagă lucrul unor sesiuni Sonnet (`claude-sonnet-5-5`) prin claude-code-remote (create_session / send_message / list_sessions / archive_session / send_later), verifică local și integrează. Utilizatorul: contabil-șef/programator, vorbește română; răspunsuri scurte, în română, economice cu tokenurile.

## Proiect
ContaHub — FastAPI + SQLAlchemy/Alembic + PostgreSQL + Redis/RQ + React/TypeScript/Vite, docker compose (nginx/api/worker/postgres/redis). Repo: https://github.com/Lorean20040912/C1L_ONG. Ramură de lucru: `feature/schelet-aplicatie` (PR #1 → `main`; NU se face merge în `main`). Pornire locală: `docker compose up --build` → http://localhost:8080, cont demo din README.

## Reguli permanente
- Întâi toate funcțiile complete, apoi testele, documentația la sfârșit.
- Reguli contabile/fiscale ale utilizatorului: `docs/CERINTE-UTILIZATOR.md` (obligatoriu de citit). Referințe: `docs/referinte-1c/`, `docs/exemple-fisc/`.
- Fără mențiuni AI / Co-Authored-By în commit-uri; nu se rescrie istoricul publicat.
- Repo-ul e PUBLIC: nu se publică date fiscale/financiare reale fără acord explicit al utilizatorului; ghidul 1C (413 pag.) nu se pune în repo (drepturi de autor).
- Nu ocoli refuzurile clasificatorului/permisiunilor și nu cere sesiunilor să le ocolească.
- Limita comună de 5 ore: maxim 4–5 sesiuni simultan. La „usage limit reached” → așteaptă resetarea, apoi send_message „Reia: git fetch+merge origin/feature/schelet-aplicatie, continuă, commit+push după fiecare funcție”.
- Sesiunile noi iau `.claude/settings.json` (sonnet + advisor opus) și agentul Explore pe Haiku din repo.

## Procedura de integrare a unei ramuri (lot)
`git fetch origin; git merge --no-edit origin/<ramură>`; la conflicte păstrează ambele părți, verifică `frontend/src/shell/tabs.ts` și `sections.ts` (liste duplicate), două head-uri Alembic → migrare `mrg_00NN` cu `down_revision` tuplu (ultima: `mrg_0013`), coliziuni de tabele/rute cu același nume. Apoi `service postgresql start`; în `backend`: `DATABASE_URL=postgresql+psycopg://contahub:contahub@localhost:5432/contahub`, `alembic upgrade head`, `alembic check`, `pytest -p no:warnings -q` (~4 min, în fundal cu Monitor); în `frontend`: `npm run build`; `git push origin feature/schelet-aplicatie`; arhivează sesiunea. GitHub MCP e retras: doar `gh api` REST.

## Stare
Integrate pe `feature/schelet-aplicatie`: impozit CIM cumulativ + scutiri 2026, OCR Azure, parser Agroindbank, plan oficial, import 1C, furnizori/IDNO, factură fără TVA, cumul intern/extern, genuri de activitate, rapoarte grupate, finanțatori/valută/fonduri fixe, stocuri/verificări, model ONG, loturile L1–L8 (cap. 3–12 din ghidul 1C) incl. L2b și L4b, QA în browser (175/204 linkuri), documentație (`docs/MANUAL-UTILIZATOR.md`, `docs/PUNCTE-DESCHISE.md`). Teste: toate trec la ultima rulare completă, `alembic check` curat, build OK. Puncte deschise și de confirmat de contabilul-șef: `docs/PUNCTE-DESCHISE.md`.

## Următorii pași
1. Utilizatorul a trimis o declarație TVA12 reală (oct. 2026), RSF2 2025 corectat și capturi OSV din 1C. Nu sunt publicate (date reale; așteaptă acordul explicit al utilizatorului). Dacă acceptă: anonimizare + publicare în `docs/exemple-fisc/`, apoi sesiune pentru (a) export TVA12 XML oficial din registrele TVA și (b) verificarea că RSF2 2025 reproduce exact declarația corectată pornind de la OSV.
2. Parcurgere QA mai completă în browser (butoane Creare/Postează/Generează/Export; ~30 legături neparcurse).
3. Rapoarte/declarații lipsă: Taxe locale, TVA12, BASS/CNAS/CNAM ca declarații.
4. Utilizatorul testează local și raportează erori; remedierile se fac prin sesiuni dedicate.
5. Fișierul `.cf` 1C (>100 MB) e doar pe PC-ul utilizatorului; analiza veche: `docs/03-analiza-configuratiei-1c.md`.
