// Catalogul rapoartelor: sursa unică pentru pagina „Rapoarte” (carduri grupate, căutare)
// și pentru verificarea meniului (scripts/reports.test.mjs). Fără importuri: se poate rula direct în Node.
// `link` = titlul din meniu (cheia din SCREEN_LINKS, shell/tabs.ts) al ecranului care deschide raportul.

export type ReportGroupId =
  | "salarii"
  | "fiscale"
  | "taxe-locale"
  | "financiare";
export type ReportPeriod = "month" | "quarter" | "year" | "none";
/** cum se obține fișierul XML: direct din backend sau după generarea raportului salvat (ONG17, 5-CON) */
export type XmlKind = "ipc21" | "irm19" | "rsf2" | "tva12" | "tax-report";

export interface ReportGroup {
  id: ReportGroupId;
  title: string;
  /** mesaj afișat când grupul nu are încă rapoarte în aplicație */
  empty?: string;
}

export interface ReportEntry {
  /** codul oficial sau un identificator scurt: se caută și după el („IPC” găsește IPC21) */
  code: string;
  title: string;
  description: string;
  link: string;
  groups: ReportGroupId[];
  period: ReportPeriod;
  xml?: XmlKind;
  /** codul sub care apare în GET /reports/last-exports */
  lastCode?: string;
  keywords?: string[];
}

export const REPORT_GROUPS: ReportGroup[] = [
  { id: "salarii", title: "Salarii" },
  { id: "fiscale", title: "Impozite și declarații fiscale" },
  {
    id: "taxe-locale",
    title: "Taxe locale",
  },
  { id: "financiare", title: "Financiare" },
];

export const REPORTS: ReportEntry[] = [
  {
    code: "IPC21",
    title: "Declarația privind impozitul pe venit și contribuțiile (IPC21)",
    description:
      "Lunar: impozit pe venit reținut la sursă, CNAS și CNAM, pe tabele și anexă nominală.",
    link: "IPC21",
    groups: ["salarii", "fiscale"],
    period: "month",
    xml: "ipc21",
    lastCode: "IPC21",
    keywords: [
      "impozit pe venit",
      "retinut la sursa",
      "cnas",
      "cnam",
      "contributii",
      "declaratie lunara",
    ],
  },
  {
    code: "IRM19",
    title: "IRM19 — angajările lunii (rețineri la sursă)",
    description:
      "Informația despre angajările și încetările lunii, depusă împreună cu IPC21.",
    link: "IRM19",
    groups: ["salarii", "fiscale"],
    period: "month",
    xml: "irm19",
    lastCode: "IRM19",
    keywords: ["angajari", "retineri la sursa", "impozit pe venit"],
  },
  {
    code: "Stat de plată",
    title: "Statul de plată",
    description:
      "Calculul salariilor lunii: brut, CNAS, CNAM, scutiri, impozit și suma de plată pe angajat.",
    link: "Stat de plată",
    groups: ["salarii"],
    period: "month",
    keywords: ["state de salarii", "salarii", "stat salarii"],
  },
  {
    code: "Fișa de plată",
    title: "Fișele de plată (fișa de salariu)",
    description:
      "Detaliul calculului pe fiecare persoană, cu cumulul anual al impozitului.",
    link: "Fișa de salariu",
    groups: ["salarii"],
    period: "month",
    keywords: ["fise de plata", "fisa de salariu", "salariu"],
  },
  {
    code: "Plăți PF",
    title: "Plăți către persoane fizice",
    description:
      "Plățile către persoane fizice (contracte civile, burse, onorarii) cu rețineri la sursă.",
    link: "Plăți către persoane fizice",
    groups: ["salarii", "fiscale"],
    period: "none",
    keywords: [
      "persoane fizice",
      "retineri la sursa",
      "irm19",
      "onorarii",
      "contracte civile",
    ],
  },
  {
    code: "UNIF25",
    title: "UNIF25 — declarația unificată (ÎI, GȚ)",
    description:
      "Anual: impozitul pe venit din registrul-jurnal, salariile și taxele locale, într-o singură declarație.",
    link: "UNIF25",
    groups: ["fiscale"],
    period: "year",
    keywords: [
      "declaratia unificata",
      "intreprindere individuala",
      "gospodarie taraneasca",
      "impozit pe venit",
      "taxe locale",
      "unif",
    ],
  },
  {
    code: "5-CON",
    title: "5-CON — consumurile și cheltuielile ONG",
    description:
      "Trimestrial, pentru statistică; se completează din contabilitate, cu descifrarea fiecărui rând.",
    link: "5-CON",
    groups: ["fiscale"],
    period: "quarter",
    xml: "tax-report",
    lastCode: "5-CON",
    keywords: ["statistica", "cheltuieli", "trimestrial", "ong"],
  },
  {
    code: "ONG17",
    title: "ONG17 — declarația organizației necomerciale",
    description:
      "Anual: veniturile și cheltuielile organizației necomerciale, cu verificări și depunere.",
    link: "ONG17",
    groups: ["fiscale"],
    period: "year",
    xml: "tax-report",
    lastCode: "ONG17",
    keywords: [
      "organizatie necomerciala",
      "anual",
      "declaratie",
      "venituri",
      "cheltuieli",
    ],
  },
  {
    code: "RSF2",
    title: "RSF2 — situații financiare anuale",
    description:
      "Bilanț, venituri și cheltuieli, modificările surselor de finanțare; XML în formatul fiscului.",
    link: "RSF2",
    groups: ["fiscale", "financiare"],
    period: "year",
    xml: "rsf2",
    lastCode: "RSF2",
    keywords: ["situatii financiare", "raport financiar", "anual", "bilant"],
  },
  {
    code: "TVA12",
    title: "TVA12 — declarația cu privire la TVA",
    description:
      "Lunar: livrări pe cote, TVA dedusă și de plată, anexele cu facturile primite și eliberate; XML din registrele TVA.",
    link: "TVA12",
    groups: ["fiscale"],
    period: "month",
    xml: "tva12",
    lastCode: "TVA12",
    keywords: [
      "taxa pe valoarea adaugata",
      "decont tva",
      "declaratie tva",
      "facturi fiscale",
    ],
  },
  {
    code: "TVA",
    title: "TVA — jurnalul și decontul",
    description:
      "Jurnalul achizițiilor și vânzărilor, TVA colectată, dedusă și de plată, pe cote și luni.",
    link: "TVA",
    groups: ["fiscale"],
    period: "none",
    keywords: [
      "taxa pe valoarea adaugata",
      "decont tva",
      "jurnal tva",
      "tva12",
    ],
  },
  {
    code: "Bilanț",
    title: "Bilanțul (RSF2, Anexa 1)",
    description:
      "Activ și pasiv la 1 ianuarie și 31 decembrie, calculate din solduri, cu sumele de control.",
    link: "Bilanț",
    groups: ["financiare"],
    period: "year",
    keywords: ["bilant", "activ", "pasiv", "situatii financiare"],
  },
  {
    code: "Profit și pierdere",
    title: "Contul de profit și pierdere (RSF2, Anexa 2)",
    description: "Veniturile, cheltuielile și rezultatul financiar al anului.",
    link: "Cont de profit și pierdere",
    groups: ["financiare"],
    period: "year",
    keywords: [
      "profit",
      "pierdere",
      "venituri",
      "cheltuieli",
      "rezultat financiar",
      "excedent",
    ],
  },
  {
    code: "Cartea mare",
    title: "Cartea mare",
    description: "Pe fiecare cont: sold inițial, rulaje lunare, sold final.",
    link: "Cartea mare",
    groups: ["financiare"],
    period: "none",
    keywords: ["carte mare", "solduri", "conturi"],
  },
  {
    code: "OSV",
    title: "Balanța de verificare (OSV)",
    description:
      "Solduri inițiale, rulaje și solduri finale pe conturi, pentru o perioadă.",
    link: "Balanța de verificare (OSV)",
    groups: ["financiare"],
    period: "none",
    keywords: ["balanta", "balanta de verificare", "osv", "solduri", "rulaje"],
  },
  {
    code: "Rulaje",
    title: "Rulaje pe conturi",
    description: "Analiza rulajelor unui cont pe corespondențe și perioade.",
    link: "Rulaje pe conturi",
    groups: ["financiare"],
    period: "none",
    keywords: ["rulaje", "analiza contului", "corespondente"],
  },
  {
    code: "Fișa contului",
    title: "Fișa contului",
    description:
      "Mișcările unui cont, cu sold după fiecare înregistrare; export Excel.",
    link: "Fișa contului",
    groups: ["financiare"],
    period: "none",
    keywords: ["fisa contului", "cont", "registru"],
  },
];

const L7: [string, string, string, ReportGroupId[], string[]][] = [
  [
    "Balanța pe conturi cu analitică",
    "Pe fiecare cont, soldurile și rulajele pe contrapartidă, grant, linie de buget, persoană, mijloc fix.",
    "Balanța pe conturi cu analitică",
    ["financiare"],
    ["analitica", "subconto", "balanta analitica"],
  ],
  [
    "Extras pe subconto",
    "Mișcările unui subconto document cu document, cu sold curent.",
    "Extras pe subconto",
    ["financiare"],
    ["subconto", "extras", "contrapartida"],
  ],
  [
    "Jurnal-ordin",
    "Corespondențele unui cont cu celelalte conturi, pe luni.",
    "Jurnal-ordin",
    ["financiare"],
    ["jurnal ordin", "corespondente"],
  ],
  [
    "Jurnal de documente",
    "Documentele perioadei cu tip, număr, contrapartidă, sumă și stare.",
    "Jurnal de documente",
    ["financiare"],
    ["documente", "registru documente"],
  ],
  [
    "Cartea de achiziții",
    "Facturile primite cu TVA dedusă, pe cote.",
    "Cartea de achiziții",
    ["fiscale"],
    ["tva", "achizitii", "carte de achizitii"],
  ],
  [
    "Cartea de vânzări",
    "Facturile emise cu TVA colectată, pe cote.",
    "Cartea de vânzări",
    ["fiscale"],
    ["tva", "vanzari", "carte de vanzari"],
  ],
  [
    "Decont TVA",
    "TVA colectată, dedusă și de plată / de recuperat.",
    "Decont TVA",
    ["fiscale"],
    ["tva12", "decont"],
  ],
  [
    "Contribuții CNAS / CNAM",
    "CNAS, CNAM și impozit pe salarii pe luni, cu control față de IPC21.",
    "Contribuții CNAS / CNAM",
    ["salarii", "fiscale"],
    ["bass", "cnas", "cnam", "contributii", "asigurari sociale"],
  ],
  [
    "Impozit pe bunuri imobiliare",
    "Impozitul anual pe clădiri și terenuri din registrul organizației, cu ratele de plată.",
    "Impozit pe bunuri imobiliare",
    ["taxe-locale"],
    ["taxe locale", "impozit imobiliar", "cladiri", "terenuri", "primarie"],
  ],
  [
    "Taxe locale — obiecte impozabile",
    "Registrul clădirilor și terenurilor, cu valoarea impozabilă și cota consiliului local.",
    "Taxe locale — obiecte impozabile",
    ["taxe-locale"],
    ["taxe locale", "cladiri", "terenuri", "cadastru", "registru"],
  ],
  [
    "Declarația BASS (CNAS)",
    "Evidența nominală a contribuțiilor de asigurări sociale, pe lună, cu control față de statul de plată.",
    "Declarația BASS (CNAS)",
    ["salarii", "fiscale"],
    ["bass", "cnas", "asigurari sociale", "contributii"],
  ],
  [
    "Declarația CNAM",
    "Primele de asigurare medicală reținute, pe persoană, cu control față de IPC21.",
    "Declarația CNAM",
    ["salarii", "fiscale"],
    ["cnam", "asigurare medicala", "prime"],
  ],
  [
    "Panou conducător",
    "Solduri, venituri și cheltuieli, surse țintă, termene.",
    "Panou conducător",
    ["financiare"],
    ["conducator", "dashboard", "director"],
  ],
  [
    "Sarcinile contabilului",
    "Calendarul termenelor fiscale cu stare și marcare „făcut”.",
    "Sarcinile contabilului",
    ["fiscale"],
    ["termene", "calendar", "obligatii", "scadente"],
  ],
];
for (const [code, description, link, groups, keywords] of L7)
  REPORTS.push({
    code,
    title: code,
    description,
    link,
    groups,
    period: "none",
    keywords,
  });

/** fără diacritice, litere mici: „Fișa” ≈ „fisa” */
export function normalize(text: string): string {
  return text
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/ș|ş/g, "s")
    .replace(/ț|ţ/g, "t")
    .toLowerCase()
    .trim();
}

/** Rapoartele care se potrivesc cu textul căutat (nume, cod, cuvinte-cheie, descriere); fără text — toate. */
export function searchReports(
  query: string,
  reports: ReportEntry[] = REPORTS,
): ReportEntry[] {
  const words = normalize(query).split(/\s+/).filter(Boolean);
  if (words.length === 0) return reports;
  return reports.filter((r) => {
    const haystack = normalize(
      [r.code, r.title, r.description, ...(r.keywords ?? [])].join(" "),
    );
    return words.every((w) => haystack.includes(w));
  });
}

export interface GroupedReports {
  group: ReportGroup;
  reports: ReportEntry[];
}

/** Rapoartele împărțite pe grupuri, în ordinea din REPORT_GROUPS; fiecare raport apare o singură dată,
 *  în primul grup al lui (fără dubluri pe ecran). */
export function groupReports(reports: ReportEntry[]): GroupedReports[] {
  const first = (r: ReportEntry) =>
    REPORT_GROUPS.find((g) => r.groups.includes(g.id))?.id;
  return REPORT_GROUPS.map((group) => ({
    group,
    reports: reports.filter((r) => first(r) === group.id),
  }));
}
