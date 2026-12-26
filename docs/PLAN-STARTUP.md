# ContaHub: plan de dezvoltare, finanțare și vânzare

Este un plan de lucru, nu o promisiune. Cifrele de preț și de clienți de mai jos sunt **ipoteze de verificat** cu clienți reali, nu date.

## 1. Unde suntem

- **Ce avem:** program de contabilitate complet pentru Moldova (SRL, ÎI, GȚ, ONG):
  - plan de conturi, înregistrări, bancă și casă, salarii, IPC21, TVA, rapoarte ONG, mijloace fixe, depozit;
  - facturi scanate și recunoscute cu AI, cu legarea la nomenclator;
  - asistent AI;
  - **import din 1C:**
    - istoria completă, dintr-o copie `.zip`, verificat pe o bază reală: rulajele pe conturi au ieșit identice cu 1C;
    - registre (nomenclator, angajați, mijloace fixe) din Excel, CSV sau XML.
- **Concurentul cel mai apropiat:** Sirius Software (Chișinău), platformă de contabilitate cu AI.
  - Presa locală relatează 11 oameni, circa 360.000 € atrași, sprijin EU4Youth și planuri de extindere în România.
  - Se adresează mai ales antreprenorilor: facturi, bani pe ecran, plăți.
- **Diferența noastră** (de spus în fiecare prezentare):
  1. **Contabilitate completă, nu doar facturi și bani.** Salarii, IPC21, TVA12, ONG17, mijloace fixe și închiderea lunii sunt în același program. Contabilul poate renunța complet la 1C.
  2. **Mutarea din 1C într-o oră, nu într-o lună.** Copia de rezervă devine toată istoria, cu balanța identică. Aceasta e bariera principală care ține firmele în 1C.
  3. **ONG-uri și proiecte cu granturi:** bugete pe linii, rapoarte pentru donatori. Puțini concurenți acoperă segmentul.
  4. **Se poate instala la client (docker) sau rula în cloud.** Contează pentru firmele care nu vor datele în afara țării.

## 2. Ce lipsește ca să poți vinde (în ordinea importanței)

1. **Găzduire în cloud cu înscriere singur:**
   - fiecare firmă își creează contul, încarcă copia 1C și începe;
   - copii de rezervă zilnice;
   - domeniu și HTTPS.
2. **Plata abonamentului:** facturare lunară; la început manual, prin factură și transfer bancar.
3. **Integrări oficiale**, care cer acorduri, nu doar cod:
   - e-Factura SFS (API): există modulul, dar trebuie acces de producție de la SFS;
   - MSign și MPay: acord cu Agenția de Guvernare Electronică;
   - extrase bancare automate: acord cu fiecare bancă (MAIB, Moldindconbank, Victoriabank…) sau importul de fișiere, care există deja.
4. **Protecția datelor:** politica de confidențialitate, contractul de prelucrare a datelor (Legea 133/2011) și jurnalul de acces, care există deja.
5. **Pagina de prezentare și un demo de 2 minute**, video ca la Sirius: problemă → ecran → rezultat.

## 3. Primele 90 de zile

| Săptămâni | Ce faci | Rezultat măsurabil |
|---|---|---|
| 1–2 | Muți firma ta (CIOX) complet în ContaHub și lucrezi o lună întreagă: facturi din Drive, salarii, TVA, IPC21. Notezi tot ce te încurcă. | Prima firmă reală, o lună închisă fără 1C. |
| 2–4 | Găsești 5 contabili cunoscuți, fiecare cu 5–20 de firme. Le muți gratuit câte o firmă din 1C, în fața lor. | 5 contabili-pilot, 10–20 de firme. |
| 4–8 | Repari ce spun ei. Măsori timpul pe facturi (înainte și după) și câte firme rămân după o lună. | Cifre reale pentru investitori: ore economisite, câte firme rămân. |
| 6–10 | Pagina de prezentare, videoul demo, preț-pilot. Primele plăți, chiar mici. | Primii clienți plătitori. |
| 8–12 | Aplici la programe (secțiunea 4) cu aceste cifre. | Dosar de finanțare. |

Regula: **investitorii și juriile cumpără dovezi.** „20 de firme lucrează, 12 plătesc, contabilul X economisește 3 zile pe lună” valorează mai mult decât orice funcție nouă.

## 4. Finanțare: unde aplici

Verifică termenele pe site-ul oficial înainte de aplicare.

- **Moldova Innovation Fund (MITP, EU4Innovation East):**
  - granturi de până la 20.000 € în fază timpurie și de până la 40.000 € pentru startupuri mai mature;
  - patru runde în 24 de luni; prima s-a deschis pe 1 octombrie 2026.
  - **Prima țintă.**
- **Dreamups UpNext:** accelerator pentru startupuri cu produs funcțional (MVP); ediția a 4-a a pornit în iunie 2026. Bun pentru mentorat și investitori.
- **EBRD Star Venture:** pentru startupuri cu creștere rapidă (Moldova, Ucraina); termenul din 2026 a trecut, deci urmărește următorul apel.
- **Programele finanțate de UE și Franța** (ATIC ASCEND, Startup Moldova IGNITE etc.): incubare și accelerare.
- **UNDP BOOST:** accelerator pentru ecosistemul de inovare (Moldova, Ucraina).
- **Rezidența Moldova IT Park:** regim fiscal special pentru firmele IT. Merită pentru SRL-ul care vinde programul.

**Ordinea:** întâi un grant mic (MITP) plus primii clienți plătitori, apoi un accelerator, apoi un investitor înger sau un fond. Investitorii intră când există clienți care plătesc și cresc lunar.

## 5. Preț (ipoteză de verificat cu pilotii)

- **Firmă mică sau ÎI, fără salariați:** abonament lunar mic.
- **Firmă cu salariați, TVA, depozit:** preț mediu.
- **Contabil cu multe firme:** preț pe firmă, cu reducere de volum. **Contabilii sunt canalul principal de vânzare:** un contabil aduce 10–30 de firme.
- **Importul din 1C:** gratuit, pentru că este momentul decisiv.

Prețul final se fixează după ce întrebi pilotii cât plătesc acum pentru 1C, licențe și programator.

## 6. Echipa

Singur poți construi programul; pentru a-l vinde ai nevoie de:
- **un contabil cunoscut**, partener sau consilier (credibilitate față de alți contabili);
- **pe cineva la vânzări și suport** (telefon, instalare, mutarea din 1C).

Juriile se uită mult la echipă.

## 7. Ce construim mai departe în program

1. Ordinele de plată din 1C, ca documente, și politica contabilă din 1C. Trebuie copia `.zip` încărcată din nou.
2. Plăți spre bancă direct din program, pe mai multe conturi, și potrivirea automată a încasărilor cu facturile.
3. Bugete pe categorii de cheltuieli: înainte de plată, „încape sau nu”.
4. e-Factura: preluarea automată a facturilor primite (cu acces de producție SFS) și semnare MSign (cu acordul AGE).
5. Costul de producție: calculul costului pe produs, din materiale, salarii și regie.
6. Cloud cu înscriere și plată.

## 8. Riscuri

- **Integrările de stat și bancare depind de acorduri, nu de cod.** Cererile trebuie depuse din timp.
- **O greșeală fiscală costă încrederea.** Fiecare formular se verifică pe date reale cu un contabil înainte de lansare.
- **Datele firmelor:** copii de rezervă, criptare, acces pe roluri. Nicio bază reală în depozitul de cod.

## Surse

- [Sirius Software, sprijinit de EU4Youth (EU Neighbours East)](https://euneighbourseast.eu/ro/news/stories/sirius-software-startup-ul-moldovenesc-sprijinit-de-eu4youth-care-transforma-contabilitatea-prin-inteligenta-artificiala/)
- [Startup moldovenesc lansează o platformă AI care transformă contabilitatea (Logos Press)](https://logos-pres.md/noutati/un-startup-moldovean-a-combinat-contabilitatea-cu-inteligenta-artificiala/)
- [Moldova Innovation Fund, granturi de până la 40.000 € (StartupCafe)](https://startupcafe.ro/republica-moldova-lanseaza-un-fond-de-peste-1-milion-eur-pentru-startup-uri-tech-granturi-de-pana-la-40-000-eur-pentru-produse-si-tehnologii-noi-108082)
- [Peste 1 milion € pentru ecosistemul de inovare (Delegația UE)](https://www.eeas.europa.eu/delegations/moldova/peste-1-milion-de-euro-investiti-pentru-sprijini-dezvoltarea-ecosistemului-de-inovare-din-republica_ro)
- [Dreamups UpNext, ediția a 4-a (UMAEF)](https://umaef.org/medias/umaef-supported-upnext-accelerator-launches-fourth-edition-to-advance-moldovas-next-generation-of-tech-startups/)
- [EBRD Star Venture pentru Moldova și Ucraina](https://euneighbourseast.eu/ro/opportunities/startup-urile-din-moldova-si-ucraina-cu-potential-ridicat-de-crestere-sunt-invitate-sa-se-inscrie-in-programul-star-venture-al-berd/)
- [UNDP BOOST: Innovation Ecosystem Accelerator](https://www.undp.org/node/604481)
