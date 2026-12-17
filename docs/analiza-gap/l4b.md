# L4b — Mijloace fixe și ANM (cap. 8 din ghidul 1C): ce lipsea după `l4_0001`

Stare la început: `app/mf/service.py` are intrarea (MF / echipament / obiecte de construcție / ANM), transmiterea la instalare,
acceptarea (act de dare în exploatare, cu fond 341 la ONG), mișcarea, modernizarea, parametrii de amortizare, volumele, inventarierea (fără
înregistrări) și anularea. Nu are router, formulare tipărite, teste sau ecrane.

| Cap. 1C | Lipsește | Rezolvare L4b |
|---|---|---|
| 8.1.9 / 8.2.4 Casarea MF / ANM | nu există în `app/mf` (doar evenimentul vechi din `fix6`, fără document l4) | `mf.writeoff`: amortizarea Dt 124 / Kt 123.5, valoarea rămasă Dt 341 / Kt 123.5 (cu fond) sau Dt cheltuieli (fără fond); motive: uzură, deteriorare, deficit, ieșire (vânzare); anulare |
| 8.1.11 Inventarierea | diferențele nu generează înregistrări | excedent → fișă nouă în investiții (Dt 121.3 / Kt 617), deficit → casare (Dt 717), mutările se aplică; anularea desface documentele create |
| 8.1.7 Mișcarea | anularea nu verifică mișcările ulterioare | blocare dacă există o mișcare mai nouă |
| tipărituri | nu există | HTML pregătit pentru tipar (A4): act de dare în exploatare, act de casare, fișa MF, inventar |
| API | nu există router | `app/mf/router.py` (toate documentele, listări, anulare, tipărituri) |
| UI | nu există | ecran „Mijloace fixe (L4)” |

Reguli păstrate: 123.5 / 121.3 / 341 / 214→124 (ONG), 537, prag 12.000 lei (> 12.000), cifra de control 123 − 124 = 341 (verificată în teste după fiecare operațiune).
Conturile implicite ale excedentului (617) și deficitului (717) sunt din planul oficial 119/2013 și se pot schimba în politica contabilă (`l4_acc_surplus`, `l4_acc_deficit`).
„Transmiterea ANM” este tratată ca mișcare între subdiviziuni / responsabili (fără înregistrări); ieșirea ANM către terți se face prin casare cu motivul „ieșire”.

## Realizat (L4b)

- `app/mf/service.py`: `writeoff` (MF / ANM, cu fond 341 / cheltuială / ieșire cu venit), `close_inventory` cu înregistrarea diferențelor (excedent → `inventory_surplus`, deficit → casare), anulare pentru casare / inventar / excedent, blocarea anulării unei mișcări urmate de alta.
- `app/mf/router.py` (`/organizations/{id}/mf/...`): fișe, documente, intrări, acceptări, mișcări, modernizări, casări, parametri, volume, inventariere (linii, excedent, închidere), anulare.
- `app/mf/printing.py`: HTML A4 pentru tipar (Tipărește → Salvează ca PDF din browser; nu s-a adăugat bibliotecă PDF): act de dare în exploatare, act de casare, fișa MF, fișa de inventariere.
- Frontend: `Registrul MF și ANM`, `Documente MF și ANM`, `Inventariere MF și ANM` (secțiunea Mijloace fixe).
- Teste: `backend/tests/test_l4b.py` (intrări cu prag 12.000 / 12.000,01, casare cu fond și cifra de control 123−124=341 după fiecare operațiune, ieșire, ANM, mișcări, modernizare, inventar, API, tipărituri, izolare pe organizație).

## Rămas / observații

- Casarea făcută din ecranul vechi „Casare” (`fix6`) nu creează document `l4_documents`; pentru actul tipărit se folosește ecranul nou.
- „Regularizare 341/537”: valoarea rămasă se regularizează pe 341 (Dt 341 — Kt 123.5); nu se postează pe 537 la casare (neprevăzut în referința ONG).
- Mijloacele fixe fără fond și ANM nu setează `expense_account_id`; amortizarea lor merge pe formula din închiderea lunii.
