// Secțiunile din stânga și panourile lor de navigare (după design/prototip.html).
// Linkurile sunt deocamdată doar navigare: ecranele vin odată cu modulele lor.

export interface Section {
  id: string;
  icon: string;
  title: string;
  /** legături afișate deasupra grupurilor (ex. „Toate rapoartele”) */
  top?: string[];
  /** grupuri pliabile; un grup fără legături se afișează gol, cu o notă */
  groups?: Record<string, string[]>;
}

export const SECTIONS: Section[] = [
  { id: "home", icon: "≡", title: "Principal" },
  {
    id: "head",
    icon: "↗",
    title: "Conducătorului",
    groups: {
      Rapoarte: ["Execuția bugetului", "Balanța de verificare (OSV)", "Pachet pentru donator", "Verificarea contabilității", "Verificări contabile"],
    },
  },
  {
    id: "bank",
    icon: "₿",
    title: "Bancă și casă",
    groups: {
      Documente: ["Ordine de plată", "Încasări pe cont", "Plăți din cont", "Transferuri și conversii", "Încasări numerar", "Plăți numerar", "Decont de avans", "Documente bănești (bonuri, timbre)", "Registratoare fiscale (Z)"],
      Jurnale: ["Registrul documentelor bănești", "Registru de casă", "Extras de cont"],
      Rapoarte: ["Avansuri nejustificate", "Mișcarea mijloacelor pe articole"],
      Nomenclatoare: ["Valute", "Articole de mișcare", "Conturi bancare"],
      Servicii: ["Import extras bancar", "Export ordine de plată", "e-Factura", "Curs BNM"],
    },
  },
  {
    id: "sales",
    icon: "⬆",
    title: "Vânzări",
    groups: {
      Documente: ["Facturi emise", "Facturi de plată către cumpărători", "Prestări către mai multe contrapartide", "Ajustarea comercializării", "Vânzări prin comision", "Comerț cu amănuntul", "Încasări pe cont", "Încasări numerar"],
      Rapoarte: ["Sold clienți", "Dinamica datoriilor cumpărătorilor", "TVA", "Cartea mare"],
      "e-Factura": ["e-Factura emise"],
    },
  },
  {
    id: "purch",
    icon: "⬇",
    title: "Achiziții",
    groups: {
      Documente: ["Facturi primite", "Facturi de plată de la furnizori", "Procuri", "Cheltuieli suplimentare", "Mărfuri importate", "Returnări către furnizori", "Ajustarea intrării", "Achiziții prin comision", "Plăți către persoane fizice", "Servicii primite (acte)"],
      Decontări: ["Decontări cu contrapartide", "Compensarea avansurilor acordate", "Compensarea avansurilor primite", "TVA pe avans primit", "TVA pe avans acordat", "Ajustarea creanței", "Act de verificare a decontărilor", "Act de inventariere a decontărilor"],
      Jurnale: ["Documente scanate (AI)", "Facturi fiscale primite"],
      Rapoarte: ["Datorii față de furnizori", "Dinamica datoriilor către furnizori", "Achiziții pe granturi"],
    },
  },
  {
    id: "stock",
    icon: "▦",
    title: "Depozit",
    groups: {
      Documente: ["Acte de stoc (intrare / casare)", "Acte de depozit", "OMVSD și transport", "Producție", "Distribuirea stocurilor"],
      Cataloage: ["Nomenclator și prețuri", "Obiecte în exploatare"],
      Rapoarte: ["Analiza contului", "Verificări contabile"] },
  },
  {
    id: "fa",
    icon: "▣",
    title: "Mijloace fixe și INM",
    groups: {
      Documente: [
        "Mijloace fixe (din factură)",
        "Act de dare în exploatare",
        "Formare fond de imobilizări",
        "Amortizare lunară",
        "Punere în funcțiune",
        "Casare",
        "Documente MF și ANM",
        "Inventariere MF și ANM",
      ],
      Servicii: ["Închiderea lunii"],
      Rapoarte: ["Registrul MF și ANM", "Fișa mijloacelor fixe", "Amortizarea pe granturi", "Cifre de control"],
    },
  },
  {
    id: "pay",
    icon: "👤",
    title: "Salarii și personal",
    groups: {
      Documente: [
        "Angajare", "Cadre: angajare, transfer, concediere", "Pontaj (tabel de pontaj)", "Calcul salariu", "Foaie de boală, concediu, ajutor material",
        "Foi executive (popriri)", "Tichete de masă", "Rezerva de concedii", "Borderouri casierie", "Borderouri bancă", "Plată către persoană fizică", "Contracte civile", "Cereri de scutire", "Calculator salarii",
      ],
      Rapoarte: [
        "Stat de plată", "Stat de plată detaliat", "Fișa personală (Anexa 8)", "Fișa de salariu", "Contribuții CNAS / CNAM pe angajați", "Salarii pe proiecte și linii",
        "Salarii neachitate", "Decontări cu bugetul pe salarii", "Concedii rămase", "Angajați și concediați", "Registrul indemnizațiilor medicale", "Acorduri date personale", "M1 — raport trimestrial salariu", "M3 — raport statistic salariu", "Controlul utilizării scutirilor", "Analiza calculelor și reținerilor", "Analiza cheltuielilor pentru retribuirea muncii", "IPC21", "IRM19",
      ],
      Cataloage: ["Persoane fizice", "Grafice de lucru", "Tipuri de calcul", "Parametrii de contabilizare a salariului", "Proiect salarial și conturi personale"],
    },
  },
  {
    id: "ngo",
    icon: "♡",
    title: "Granturi și ONG",
    groups: {
      Granturi: ["Proiecte / granturi", "Linii de buget", "Cursul liniei bugetare", "Linii bugetare pe salarii", "Versiuni și tranșe", "Donatori", "Finanțatori"],
      Documente: [
        "Finanțare primită",
        "Intrare de finanțare",
        "Trecere / vânzare valută",
        "Reevaluarea valutei",
        "Acte de stoc (intrare / casare)",
        "Distribuirea stocurilor",
        "Repartizarea cheltuielilor",
        "Calcul surse țintă",
        "Distribuirea cheltuielilor pe proiecte",
        "Închiderea contului 537",
        "Plăți pe proiect",
      ],
      Rapoarte: ["Fișa pe proiecte", "Execuția bugetului", "Pachet pentru donator", "5-CON", "ONG17", "Cifre de control"],
      Setări: ["Articole de cheltuieli", "Date pentru rapoarte"],
    },
  },
  {
    id: "ops",
    icon: "Dt",
    title: "Operațiuni",
    groups: {
      Servicii: [
        "Închiderea lunii",
        "Închiderea anului",
        "Operațiune manuală",
        "Operațiuni manuale și șabloane",
        "Contabilizarea fiscală TVA",
        "Casări liniare (OMVSD, anvelope, ANM)",
        "Ajustarea perioadei",
        "Asistent AI",
        "De verificat",
        "IT Park",
      ],
      Rapoarte: ["Verificarea contabilității", "Verificări contabile"],
    },
  },
  {
    id: "rep",
    icon: "▥",
    title: "Rapoarte",
    top: ["Toate rapoartele"],
    groups: {
      Salarii: ["IPC21", "IRM19", "Stat de plată", "Fișa de salariu", "CNAM / CNAS", "Contribuții CNAS / CNAM", "Declarația BASS (CNAS)", "Declarația CNAM", "Plăți către persoane fizice"],
      "Impozite și declarații fiscale": ["IPC21", "IRM19", "5-CON", "ONG17", "RSF2", "TVA12", "TVA", "Cartea de achiziții", "Cartea de vânzări", "TVA12", "Decont TVA", "Declarația BASS (CNAS)", "Declarația CNAM"],
      "Taxe locale": ["Impozit pe bunuri imobiliare", "Taxe locale — obiecte impozabile", "TL13 — taxe locale (XML)"],
      Financiare: [
        "Bilanț",
        "Cont de profit și pierdere",
        "Cartea mare",
        "Balanța de verificare (OSV)",
        "Rulaje pe conturi",
        "Fișa contului",
        "Analiza contului",
        "Balanța pe conturi cu analitică",
        "Extras pe subconto",
        "Jurnal-ordin",
        "Jurnal de documente",
        "Registru-jurnal (partidă simplă)",
        "Gospodăria țărănească",
      ],
      "Conducător și termene": ["Panou conducător", "Sarcinile contabilului"],
      Verificare: ["Verificări contabile", "Verificarea contabilității"],
      Setări: ["Date pentru rapoarte", "Setări verificări"],
    },
  },
  {
    id: "cat",
    icon: "☰",
    title: "Cataloage",
    groups: { Contabilitate: ["Planul de conturi", "Contrapartide", "Fișa contrapartidei", "Subdiviziuni", "Articole de cheltuieli"] },
  },
  {
    id: "adm",
    icon: "⚙",
    title: "Administrare",
    groups: {
      Organizație: ["Informații despre organizație", "Parametri de contabilizare", "Solduri inițiale", "Directoare"],
      Contabilitate: ["Politica contabilă", "Reguli de înregistrare", "Perioade închise", "Conturi bancare"],
      Utilizatori: ["Utilizatori și drepturi", "Drepturi pe roluri", "Setări personale", "Utilizatori activi", "Blocarea activității"],
      Service: ["Service și administrare", "Ștergerea obiectelor marcate", "Căutarea duplicatelor", "Data interzicerii modificării", "Copie de rezervă și restabilire", "Verificarea integrității", "Sarcini de fundal", "Convoluția bazei"],
      Tipar: ["Machete de tipar", "Variante de rapoarte", "Setări de sincronizare"],
      Securitate: ["Securitatea contului", "Jurnal de audit"],
      Sarcini: ["Sarcini și termene", "Calendarul termenelor", "Notificări"],
      Setări: ["Surse de documente (Drive / folder)", "Profiluri bănci", "Funcționalitate", "Genuri de activitate", "Stocare externă", "Setări verificări"],
      Planificare: ["Calculator salarii"],
      Migrare: ["Import din 1C"],
    },
  },
];
