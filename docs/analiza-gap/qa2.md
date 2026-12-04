# QA 2 în browser (Chromium + Playwright, cont demo, 1440×900)

Stivă locală fără Docker: PostgreSQL + Redis + uvicorn + vite. Ramura `lot/qa-browser-2` (pornită din `feature/schelet-aplicatie`, cu TVA12/RSF2 integrate).

## Verificat
- Toate legăturile din meniu ale profilului ONG (inclusiv cele neparcurse în QA 1 și ecranul nou TVA12): niciun ecran gol sau „în lucru”, fără depășire orizontală, fără excepții JS, fără avertismente React (în afară de avertismentele informative React Router v7). „Depozit” e ascuns de profilul ONG.
- Pe ~200 de ecrane s-au apăsat automat toate butoanele (Creare, Deschide, Înregistrează, Anulează înregistrarea, Generează, Previzualizare, Export Excel/XML/PDF etc.), cu excepția celor distructive (Șterge, Restabilește, Convoluție); dialogurile de confirmare au fost refuzate. Rețeaua, consola și erorile paginii au fost înregistrate.
- Pe baza demonstrativă nu există documente de postat, deci fluxurile Postează/Anulează au fost verificate doar pe formulare goale (validare), nu cap-coadă; acestea sunt acoperite de testele backend.

## Defecte găsite și reparate
1. `python-multipart` lipsea din `requirements.txt` — API-ul nu pornea.
2. `reportlab` lipsea din `requirements.txt`, iar imaginea Docker nu avea fontul DejaVu — exporturile PDF (OSV, Cartea mare, Contribuții) dădeau 500. Adăugate dependența și `fonts-dejavu-core`.
3. Export Excel „Contribuții CNAS / CNAM”: titlul foii conținea „/” (interzis în Excel) → 500. Caracterele interzise se înlocuiesc; test nou în `tests/test_l7.py`.
4. `POST service/heartbeat`: două bătăi simultane ale aceleiași sesiuni dădeau 500 (conflict pe cheia unică `session_key`). Tratat prin rezolvarea conflictului.
După reparații, cele 4 exporturi răspund 200.

## Rămas / observații
- 422 la apăsarea „Adaugă valuta”, „Generează fișa” (inventariere), „Generează borderou”, „Salvează corecția” (reguli) pe formulare necompletate: validare normală; nu s-a verificat fiecare mesaj afișat utilizatorului.
- 502 la „Descarcă de la BNM”: lipsește accesul la internet din mediul de test (nu e defect).
- Fluxurile cap-coadă cu date (factură → postare → anulare → export) pe date reale nu s-au reluat în browser.
- Nu s-au făcut capturi de ecran.
