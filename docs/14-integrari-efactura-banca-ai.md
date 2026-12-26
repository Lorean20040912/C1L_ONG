# Integrări: e-Factura API, banca (maib), asistentul AI

## e-Factura (SFS) — API semi-automatizat

Sursa: ghidul oficial SFS „Ghid_integrare_Semi_Automatizata.pdf” (efactura.sfs.md).

- Transport: SOAP 1.1 (WCF, basicHttpBinding), HTTPS + WS-Security UsernameToken.
- Test: `https://api-test.fisc.md/Service.svc`; producție: `https://api.fisc.md/Service.svc`.
- Formatul XML este cel al SFS (`<Documents><Document><SupplierInfo>…<Merchandises><Row …/>`), nu UBL;
  aplicația citește ambele (`app/efactura/sfs.py`, `service.parse_any`).
- Semnarea, anularea și refuzul se fac manual în portal (regimul semi-automatizat).

Pași:
1. Directorul intră în e-Factura → Setări → Utilizatorii companiei → „CREEAZĂ UN UTILIZATOR API”.
2. În ContaHub: e-Factura → „Legătura API cu e-Factura”: utilizatorul, parola, mediul „test”.
3. „Preia acum” — facturile primite (rol cumpărător) se importă; conturile se aleg după regula furnizorului
   (`app/autopost`); cele nesigure apar în „De verificat”.
4. După proba pe test, mediul „producție”. Preluarea zilnică rulează în worker (`app/efactura/sync.py`).

De verificat la prima conexiune reală: spațiile de nume SOAP (`EfacturaClient(service_ns=…, data_ns=…)`)
după WSDL-ul `…/Service.svc?wsdl` — gazda de test nu răspunde din afara Moldovei (proba se face de pe un
server/calculator din MD).

## Banca (maib)

- API-ul de extrase nu este public. Variante:
  1. Open Banking maib (Berlin Group NextGenPSD2) — doar pentru furnizori terți licențiați (TPP, BNM).
  2. Integrarea directă maib business cu sistemul contabil — prin chestionarul băncii și contract.
- Până atunci: importul fișierului de extras (`app/bank`, formatele din `docs/09-schimb-banci.md`).
- Când apare contractul: un adaptor care aduce rândurile în același `BankTransaction` (cheia `dedup_key`),
  restul (potrivirea, înregistrarea) rămâne neschimbat.

## Asistentul AI și citirea documentelor

- Asistentul (butonul „Asistent” din colțul paginii, pe orice ecran): Claude sau Gemini.
  `ASSISTANT_PROVIDER` = anthropic | gemini; gol — Claude dacă are cheie, altfel Gemini (`GEMINI_API_KEY`,
  `GEMINI_MODEL`, implicit gemini-3.5-flash-lite). Starea: `GET /assistant/status`.
- Citirea facturilor scanate: `AI_PROVIDER` = anthropic | azure_openai | azure_docint (Azure Document
  Intelligence: `AZURE_DOCINT_ENDPOINT`, `AZURE_DOCINT_KEY`).
- Cheile stau doar în `.env` / secretele mediului, niciodată în depozit.
