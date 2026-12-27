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
  /** pagina secțiunii: lucrurile principale, mari, cu o explicație pe înțelesul oricui */
  start?: { link: string; icon: string; desc: string }[];
}

export const SECTIONS: Section[] = [
  { id: "home", icon: "≡", title: "Principal" },
  {
    id: "head",
    icon: "↗",
    title: "Pentru conducător",
    start: [
      {
        link: "Execuția bugetului",
        icon: "📊",
        desc: "Cât s-a cheltuit din buget, pe fiecare linie",
      },
      {
        link: "Balanța de verificare (OSV)",
        icon: "⚖",
        desc: "Soldurile și rulajele tuturor conturilor",
      },
      {
        link: "Verificarea contabilității",
        icon: "✔",
        desc: "Programul caută singur greșelile",
      },
    ],
    groups: {
      Rapoarte: [
        "Execuția bugetului",
        "Raportare la finanțator",
        "Balanța de verificare (OSV)",
        "Pachet pentru donator",
        "Verificarea contabilității",
        "Verificări contabile",
      ],
    },
  },
  {
    id: "bank",
    icon: "₿",
    title: "Bancă și casă",
    start: [
      {
        link: "Toate documentele bănești",
        icon: "💰",
        desc: "Bancă și casă într-o listă: încasări, plăți, marcare, ștergere",
      },
      {
        link: "Bancă: încasări și plăți",
        icon: "🏦",
        desc: "Toți banii intrați și ieșiți prin bancă",
      },
      {
        link: "Import extras bancar",
        icon: "⤓",
        desc: "Încărcați extrasul de la bancă: plățile se fac singure",
      },
      {
        link: "Încasări numerar",
        icon: "💵",
        desc: "Bani primiți în casă (numerar)",
      },
      {
        link: "Plăți numerar",
        icon: "💸",
        desc: "Bani dați din casă (numerar)",
      },
      {
        link: "Plăți de făcut",
        icon: "📅",
        desc: "Ce trebuie plătit și până când",
      },
      {
        link: "Registru de casă",
        icon: "📒",
        desc: "Registrul zilnic al casei, gata de tipărit",
      },
    ],
    groups: {
      Documente: [
        "Toate documentele bănești",
        "Plăți de făcut",
        "Bancă: încasări și plăți",
        "Transferuri și conversii",
        "Încasări numerar",
        "Plăți numerar",
        "Decont de avans",
        "Documente bănești (bonuri, timbre)",
        "Registratoare fiscale (Z)",
      ],
      Jurnale: [
        "Registrul documentelor bănești",
        "Registru de casă",
        "Extras de cont",
      ],
      Rapoarte: [
        "Bugete pe cheltuieli",
        "Avansuri nejustificate",
        "Mișcarea mijloacelor pe articole",
      ],
      Nomenclatoare: ["Valute", "Articole de mișcare", "Conturi bancare"],
      Servicii: ["Import extras bancar", "Export ordine de plată", "Curs BNM"],
    },
  },
  {
    id: "sales",
    icon: "⬆",
    title: "Vânzări",
    start: [
      {
        link: "Facturi de vânzare",
        icon: "🧾",
        desc: "Toate facturile emise, e-Factura și încasările lor",
      },
      {
        link: "Încasări pe cont",
        icon: "🏦",
        desc: "Banii primiți de la clienți",
      },
      {
        link: "Sold clienți",
        icon: "👥",
        desc: "Cine vă datorează bani și de când",
      },
    ],
    groups: {
      Documente: [
        "Facturi de vânzare",
        "Facturi de plată către cumpărători",
        "Prestări către mai multe contrapartide",
        "Ajustarea comercializării",
        "Vânzări prin comision",
        "Comerț cu amănuntul",
        "Încasări pe cont",
        "Încasări numerar",
        "Potrivirea încasărilor",
      ],
      Rapoarte: [
        "Sold clienți",
        "Dinamica datoriilor cumpărătorilor",
        "TVA",
        "Cartea mare",
      ],
    },
  },
  {
    id: "purch",
    icon: "⬇",
    title: "Cumpărări",
    start: [
      {
        link: "Facturi de cumpărare",
        icon: "🧾",
        desc: "Facturile primite: scanate, din e-Factura, din Google Drive",
      },
      {
        link: "Achitarea facturilor primite",
        icon: "✔",
        desc: "Ce factură e plătită și ce nu",
      },
      {
        link: "Datorii față de furnizori",
        icon: "👥",
        desc: "Cui datorați bani și de când",
      },
    ],
    groups: {
      Documente: [
        "Facturi de cumpărare",
        "Facturi de plată de la furnizori",
        "Procuri",
        "Cheltuieli suplimentare",
        "Mărfuri importate",
        "Returnări către furnizori",
        "Ajustarea intrării",
        "Achiziții prin comision",
        "Plăți către persoane fizice",
        "Servicii primite (acte)",
      ],
      Decontări: [
        "Decontări cu contrapartide",
        "Compensarea avansurilor acordate",
        "Compensarea avansurilor primite",
        "TVA pe avans primit",
        "TVA pe avans acordat",
        "Ajustarea creanței",
        "Act de verificare a decontărilor",
        "Act de inventariere a decontărilor",
        "Achitarea facturilor primite",
      ],
      Rapoarte: [
        "Datorii față de furnizori",
        "Dinamica datoriilor către furnizori",
        "Achiziții pe granturi",
      ],
    },
  },
  {
    id: "stock",
    icon: "▦",
    title: "Depozit",
    start: [
      {
        link: "Toate documentele de depozit",
        icon: "🏬",
        desc: "Toate actele de depozit într-o listă, cu starea lor",
      },
      {
        link: "Nomenclator și prețuri",
        icon: "📦",
        desc: "Lista bunurilor, unitățile și prețurile",
      },
      {
        link: "Acte de stoc (intrare / casare)",
        icon: "⇅",
        desc: "Bunuri intrate sau scoase din depozit",
      },
      {
        link: "Acte de depozit",
        icon: "🏬",
        desc: "Transferuri, inventariere, ajustări",
      },
      {
        link: "Producție",
        icon: "🏭",
        desc: "Ce s-a produs și din ce materiale",
      },
    ],
    groups: {
      Documente: [
        "Toate documentele de depozit",
        "Acte de stoc (intrare / casare)",
        "Acte de depozit",
        "OMVSD și transport",
        "Producție",
        "Distribuirea stocurilor",
      ],
      Cataloage: ["Nomenclator și prețuri", "Obiecte în exploatare"],
      Rapoarte: [
        "Costul de producție",
        "Analiza contului",
        "Verificări contabile",
      ],
    },
  },
  {
    id: "fa",
    icon: "▣",
    title: "Mijloace fixe și INM",
    start: [
      {
        link: "Registrul MF și ANM",
        icon: "📋",
        desc: "Toate mijloacele fixe într-o pagină: valoarea, uzura, operațiile",
      },
      {
        link: "Mijloace fixe (din factură)",
        icon: "🧾",
        desc: "Înregistrați un mijloc fix dintr-o factură primită",
      },

      {
        link: "Amortizare lunară",
        icon: "📉",
        desc: "Uzura lunii, calculată de program",
      },
      {
        link: "Casare",
        icon: "🗑",
        desc: "Scoaterea din uz a unui mijloc fix",
      },
    ],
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
      Rapoarte: [
        "Registrul MF și ANM",
        "Fișa mijloacelor fixe",
        "Amortizarea pe granturi",
        "Cifre de control",
      ],
    },
  },
  {
    id: "pay",
    icon: "👤",
    title: "Salarii și personal",
    start: [
      {
        link: "Salariile lunii",
        icon: "💼",
        desc: "Calculul, plata și declarațiile lunii, pas cu pas",
      },
      { link: "Persoane fizice", icon: "👤", desc: "Angajații și datele lor" },
      {
        link: "Cadre: angajare, transfer, concediere",
        icon: "📝",
        desc: "Angajare, mutare, eliberare din funcție",
      },
      {
        link: "Pontaj (tabel de pontaj)",
        icon: "🗓",
        desc: "Zilele și orele lucrate",
      },
      {
        link: "Foaie de boală, concediu, ajutor material",
        icon: "🩺",
        desc: "Concedii, boală, ajutoare",
      },
      {
        link: "Calculator salarii",
        icon: "🧮",
        desc: "Cât primește omul în mână din salariul brut",
      },
    ],
    groups: {
      Documente: [
        "Salariile lunii",
        "Angajare",
        "Cadre: angajare, transfer, concediere",
        "Pontaj (tabel de pontaj)",
        "Calcul salariu",
        "Foaie de boală, concediu, ajutor material",
        "Foi executive (popriri)",
        "Tichete de masă",
        "Rezerva de concedii",
        "Borderouri casierie",
        "Borderouri bancă",
        "Plată către persoană fizică",
        "Contracte civile",
        "Calculator salarii",
      ],
      Rapoarte: [
        "Stat de plată detaliat",
        "Fișa personală (Anexa 8)",
        "Contribuții CNAS / CNAM pe angajați",
        "Salarii pe proiecte și linii",
        "Salarii neachitate",
        "Decontări cu bugetul pe salarii",
        "Concedii rămase",
        "Angajați și concediați",
        "Registrul indemnizațiilor medicale",
        "Acorduri date personale",
        "M1 — raport trimestrial salariu",
        "M3 — raport statistic salariu",
        "Controlul utilizării scutirilor",
        "Analiza calculelor și reținerilor",
        "Analiza cheltuielilor pentru retribuirea muncii",
        "IPC21",
        "IRM19",
      ],
      Cataloage: [
        "Persoane fizice",
        "Grafice de lucru",
        "Tipuri de calcul",
        "Parametrii de contabilizare a salariului",
        "Proiect salarial și conturi personale",
      ],
    },
  },
  {
    id: "ngo",
    icon: "♡",
    title: "Granturi și ONG",
    start: [
      {
        link: "Raportare la finanțator",
        icon: "📑",
        desc: "Bugetul din Excel, raportul pe perioadă și mapele cu documente — totul într-un loc",
      },
      {
        link: "Încarcă bugetul din Excel",
        icon: "⤒",
        desc: "Pasul 1: bugetul aprobat devine liniile proiectului (verificați ce e cu roșu)",
      },
      {
        link: "Finanțare primită",
        icon: "⤓",
        desc: "Tranșele primite de la finanțatori",
      },
      {
        link: "Execuția bugetului",
        icon: "📊",
        desc: "Cât s-a cheltuit din fiecare linie, în orice zi",
      },
      {
        link: "Proiecte / granturi",
        icon: "♡",
        desc: "Datele proiectelor: cod, perioadă, cont, donatori",
      },
    ],
    groups: {
      "1. Proiecte și buget": [
        "Proiecte / granturi",
        "Încarcă bugetul din Excel",
        "Linii de buget",
        "Finanțatori",
      ],
      "2. Bani primiți și cheltuiți": [
        "Finanțare primită",
        "Intrare de finanțare",
        "Plăți pe proiect",
        "Distribuirea cheltuielilor pe proiecte",
        "Trecere / vânzare valută",
      ],
      "3. Raportare la finanțator": [
        "Raportare la finanțator",
        "Execuția bugetului",
        "Fișa pe proiecte",
      ],
      "4. Sfârșit de lună și de an": [
        "Închiderea lunii",
        "Calcul surse țintă",
        "Reevaluarea valutei",
        "Închiderea contului 537",
        "ONG17",
        "5-CON",
        "Cifre de control",
      ],
      "Mai rar folosite": [
        "Versiuni și tranșe",
        "Donatori",
        "Cursul liniei bugetare",
        "Linii bugetare pe salarii",
        "Distribuirea stocurilor",
        "Acte de stoc (intrare / casare)",
        "Pachet pentru donator",
        "Articole de cheltuieli",
        "Date pentru rapoarte",
        "Arhiva documentelor",
      ],
    },
  },
  {
    id: "ops",
    icon: "Dt",
    title: "Operațiuni",
    start: [
      {
        link: "Toate documentele",
        icon: "🗂",
        desc: "Facturi, bani, depozit într-o listă: înregistrare, ștergere, readucere",
      },
      {
        link: "Închiderea lunii",
        icon: "✅",
        desc: "La sfârșit de lună: programul face toate calculele",
      },
      {
        link: "Operațiune manuală",
        icon: "✍",
        desc: "O înregistrare Dt/Kt scrisă de mână",
      },
      {
        link: "Verificarea contabilității",
        icon: "✔",
        desc: "Programul caută singur greșelile",
      },
      {
        link: "Asistent AI",
        icon: "💬",
        desc: "Întrebați în cuvinte simple ce aveți de făcut",
      },
    ],
    groups: {
      Servicii: [
        "Toate documentele",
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
    start: [
      {
        link: "Toate rapoartele",
        icon: "▥",
        desc: "Toate rapoartele și declarațiile, într-un loc",
      },
      {
        link: "Balanța de verificare (OSV)",
        icon: "⚖",
        desc: "Soldurile și rulajele conturilor",
      },
      { link: "Bilanț", icon: "📑", desc: "Bilanțul contabil" },
      {
        link: "Sarcinile contabilului",
        icon: "📅",
        desc: "Ce declarații urmează și termenele lor",
      },
    ],
    top: ["Toate rapoartele"],
    groups: {
      Salarii: [
        "IPC21",
        "IRM19",
        "Stat de plată",
        "Fișa de salariu",
        "Contribuții CNAS / CNAM",
        "Declarația BASS (CNAS)",
        "Declarația CNAM",
        "Plăți către persoane fizice",
        "M1 — raport trimestrial salariu",
        "M3 — raport statistic salariu",
      ],
      "Impozite și declarații fiscale": [
        "TVA12",
        "TVA",
        "Cartea de achiziții",
        "Cartea de vânzări",
        "Decont TVA",
        "UNIF25",
        "ONG17",
        "5-CON",
        "RSF2",
      ],
      "Taxe locale": [
        "Impozit pe bunuri imobiliare",
        "Taxe locale — obiecte impozabile",
        "TL13 — taxe locale (XML)",
      ],
      Financiare: [
        "Bilanț",
        "Cont de profit și pierdere",
        "Costul de producție",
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
    start: [
      { link: "Contrapartide", icon: "👥", desc: "Clienții și furnizorii" },
      {
        link: "Planul de conturi",
        icon: "📚",
        desc: "Conturile contabile și subconturile",
      },
      { link: "Subdiviziuni", icon: "🏢", desc: "Secțiile și filialele" },
    ],
    groups: {
      Contabilitate: [
        "Planul de conturi",
        "Contrapartide",
        "Fișa contrapartidei",
        "Subdiviziuni",
        "Articole de cheltuieli",
        "Bugete pe cheltuieli",
      ],
      "Gospodărie țărănească": ["Gospodăria țărănească"],
    },
  },
  {
    id: "adm",
    icon: "⚙",
    title: "Administrare",
    start: [
      {
        link: "Informații despre organizație",
        icon: "🏢",
        desc: "Denumirea, IDNO, adresa, conducătorii",
      },
      {
        link: "Utilizatori și drepturi",
        icon: "🔑",
        desc: "Cine are acces și ce poate face",
      },
      {
        link: "Ștergerea obiectelor marcate",
        icon: "🗑",
        desc: "Documentele marcate pentru ștergere: vedeți-le și ștergeți-le definitiv",
      },
      {
        link: "Copie de rezervă și restabilire",
        icon: "💾",
        desc: "Salvați baza sau readuceți o copie",
      },
      {
        link: "Funcționalitate",
        icon: "⚙",
        desc: "Porniți sau opriți părți ale programului",
      },
      { link: "Import din 1C", icon: "⇄", desc: "Aduceți datele din 1C" },
    ],
    groups: {
      Organizație: [
        "Informații despre organizație",
        "Parametri de contabilizare",
        "Solduri inițiale",
        "Directoare",
      ],
      Contabilitate: [
        "Politica contabilă",
        "Reguli de înregistrare",
        "Perioade închise",
        "Conturi bancare",
      ],
      Utilizatori: [
        "Utilizatori și drepturi",
        "Drepturi pe roluri",
        "Setări personale",
      ],
      Service: [
        "Service și administrare",
        "Copie de rezervă și restabilire",
        "Observații de la testare",
      ],
      Tipar: [
        "Machete de tipar",
        "Variante de rapoarte",
        "Setări de sincronizare",
      ],
      Securitate: ["Securitatea contului", "Jurnal de audit"],
      Sarcini: ["Sarcini și termene", "Calendarul termenelor", "Notificări"],
      Setări: [
        "Surse de documente (Drive / folder)",
        "Profiluri bănci",
        "Funcționalitate",
        "Genuri de activitate",
        "Arhiva documentelor",
        "e-Factura: setări și fișiere XML",
        "Setări verificări",
      ],
      Planificare: ["Calculator salarii"],
      Migrare: ["Import din 1C"],
    },
  },
];
