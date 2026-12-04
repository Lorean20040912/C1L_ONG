// Definițiile rapoartelor standard L7: titlul, câmpurile de setări și valorile implicite.
// Fără importuri: se poate verifica în Node (scripts/reports.test.mjs).

export type FieldType = "date" | "account" | "grant" | "counterparty" | "select" | "text" | "year" | "month" | "check";

export interface Field {
  key: string;
  label: string;
  type: FieldType;
  options?: [string, string][];
  /** „yearStart” / „today” / „yearEnd” / „thisYear” / „thisMonth” / valoare literală */
  default?: string;
  required?: boolean;
}

export interface ReportDef {
  code: string;
  title: string;
  description: string;
  fields: Field[];
  /** rulează singur la deschidere */
  auto?: boolean;
}

const PERIOD: Field[] = [
  { key: "date_from", label: "De la", type: "date", default: "yearStart" },
  { key: "date_to", label: "Până la", type: "date", default: "today" },
];
const INDICATOR: Field = {
  key: "indicator", label: "Indicator", type: "select", default: "amount",
  options: [["amount", "Suma în lei"], ["currency", "Suma în valută"], ["quantity", "Cantitate"]],
};
const CURRENCY: Field = { key: "currency", label: "Valuta", type: "text", default: "" };
export const SUBCONTO_OPTIONS: [string, string][] = [
  ["counterparty", "Contrapartidă"], ["grant", "Proiect / grant"], ["budget_line", "Linie de buget"], ["person", "Persoană fizică"],
  ["contract", "Contract"], ["item", "Material / bun"], ["fixed_asset", "Mijloc fix"], ["bank_account", "Cont bancar"], ["financing_source", "Sursă de finanțare"],
];

export const REPORT_DEFS: ReportDef[] = [
  {
    code: "osv", title: "Balanța de verificare (OSV)", description: "Solduri inițiale, rulaje și solduri finale, cu grupare pe nivel de cont.", auto: true,
    fields: [
      ...PERIOD,
      { key: "group", label: "Gruparea", type: "select", default: "full", options: [["1", "Pe clase"], ["2", "Pe grupe (2 cifre)"], ["3", "Conturi sintetice"], ["full", "Cu subconturi"]] },
      { key: "grant_id", label: "Proiect / grant", type: "grant" },
      INDICATOR, CURRENCY,
      { key: "prefix", label: "Conturi care încep cu", type: "text" },
      { key: "hide_zero", label: "Ascunde conturile fără sold", type: "check", default: "1" },
    ],
  },
  {
    code: "osv-analytics", title: "Balanța pe conturi cu analitică", description: "Pe fiecare cont, soldurile și rulajele pe subconto (contrapartidă, grant, linie de buget ...).",
    fields: [...PERIOD, { key: "account_id", label: "Contul", type: "account" }, { key: "subconto_type", label: "Analitica", type: "select", default: "counterparty", options: SUBCONTO_OPTIONS },
      { key: "grant_id", label: "Proiect / grant", type: "grant" }, INDICATOR, CURRENCY],
  },
  {
    code: "subconto-statement", title: "Extras pe subconto", description: "Mișcările unui subconto document cu document, cu sold curent.",
    fields: [...PERIOD, { key: "subconto_type", label: "Analitica", type: "select", default: "counterparty", options: SUBCONTO_OPTIONS },
      { key: "q", label: "Denumirea / IDNO", type: "text" }, { key: "account_id", label: "Contul", type: "account" }, INDICATOR, CURRENCY],
  },
  {
    code: "journal-order", title: "Jurnal-ordin", description: "Corespondențele unui cont cu celelalte conturi, pe luni.",
    fields: [...PERIOD, { key: "account_id", label: "Contul", type: "account", required: true }, { key: "grant_id", label: "Proiect / grant", type: "grant" }],
  },
  {
    code: "document-journal", title: "Jurnal de documente", description: "Documentele perioadei cu tip, număr, contrapartidă, sumă și stare.", auto: true,
    fields: [...PERIOD,
      { key: "doc_type", label: "Tipul", type: "select", options: [["", "Toate"], ["invoice", "Factură primită"], ["payment_order", "Ordin de plată"], ["bank_statement", "Extras bancar"], ["receipt", "Chitanță / încasare"], ["act", "Act"], ["individual_payment", "Plată persoană fizică"], ["other", "Alt document"]] },
      { key: "posted", label: "Înregistrate", type: "select", options: [["", "Toate"], ["yes", "Doar înregistrate"], ["no", "Neînregistrate"]] },
      { key: "counterparty_id", label: "Contrapartida", type: "counterparty" }, { key: "q", label: "Număr / denumire", type: "text" }],
  },
  { code: "vat-purchases", title: "Cartea de achiziții", description: "Facturile primite cu TVA dedusă, pe cote, cu totaluri.", auto: true, fields: [...PERIOD, { key: "rate", label: "Cota TVA %", type: "text" }] },
  { code: "vat-sales", title: "Cartea de vânzări", description: "Facturile emise cu TVA colectată, pe cote, cu totaluri.", auto: true, fields: [...PERIOD, { key: "rate", label: "Cota TVA %", type: "text" }] },
  { code: "vat-return", title: "Decont TVA", description: "TVA colectată, dedusă și de plată / de recuperat, pe cote.", auto: true, fields: [...PERIOD] },
  { code: "local-tax", title: "Impozit pe bunuri imobiliare", description: "Impozitul anual pe clădiri și terenuri din registrul organizației, cu ratele de plată.", auto: true,
    fields: [{ key: "year", label: "Anul", type: "year", default: "thisYear" }, { key: "kind", label: "Tipul", type: "select", default: "", options: [["", "Toate"], ["building", "Clădiri"], ["land", "Terenuri"]] }] },
  { code: "bij17", title: "BIJ17 — impozit pe bunuri imobiliare (verificare)", description: "R1–R8 și anexa pe localități din obiectele cu rândul BIJ17.", auto: true, fields: [{ key: "year", label: "Anul", type: "year", default: "thisYear" }] },
  { code: "tl13", title: "TL13 — taxe locale (verificare)", description: "Darea de seamă pe trimestru: bază × cotă, înlesniri, de plătit, anexa pe localități.", auto: true,
    fields: [{ key: "year", label: "Anul", type: "year", default: "thisYear" }, { key: "quarter", label: "Trimestrul", type: "select", default: "1", options: [["1", "I"], ["2", "II"], ["3", "III"], ["4", "IV"]] }] },
  { code: "bass", title: "Declarația BASS (CNAS)", description: "Evidența nominală a contribuțiilor de asigurări sociale, cu control față de statul de plată.", auto: true,
    fields: [{ key: "year", label: "Anul", type: "year", default: "thisYear" }, { key: "month", label: "Luna", type: "month", default: "thisMonth" }] },
  { code: "cnam", title: "Declarația CNAM", description: "Primele de asigurare medicală reținute, pe persoană, cu control față de IPC21.", auto: true,
    fields: [{ key: "year", label: "Anul", type: "year", default: "thisYear" }, { key: "month", label: "Luna", type: "month", default: "thisMonth" }] },
  { code: "contributions", title: "Contribuții CNAS / CNAM", description: "CNAS, CNAM și impozit pe salarii pe luni, cu control față de IPC21.", auto: true, fields: [{ key: "year", label: "Anul", type: "year", default: "thisYear" }] },
  { code: "account-card", title: "Fișa contului", description: "Mișcările unui cont cu sold curent.", fields: [...PERIOD, { key: "account_id", label: "Contul", type: "account", required: true }, { key: "grant_id", label: "Proiect / grant", type: "grant" }, { key: "counterparty_id", label: "Contrapartida", type: "counterparty" }] },
  { code: "account-analysis", title: "Analiza contului", description: "Rulajele unui cont pe conturi corespondente.", fields: [...PERIOD, { key: "account_id", label: "Contul", type: "account", required: true }, { key: "grant_id", label: "Proiect / grant", type: "grant" }, { key: "counterparty_id", label: "Contrapartida", type: "counterparty" }] },
  { code: "general-ledger", title: "Cartea mare", description: "Sold inițial, rulaje lunare și sold final pe cont.", auto: true, fields: [...PERIOD, { key: "account_id", label: "Contul", type: "account" }, { key: "grant_id", label: "Proiect / grant", type: "grant" }] },
];

export function defOf(code: string): ReportDef | undefined {
  return REPORT_DEFS.find((d) => d.code === code);
}

export function pad(n: number): string {
  return String(n).padStart(2, "0");
}

/** Valoarea implicită a unui câmp la data `now`. */
export function defaultValue(f: Field, now = new Date()): string {
  const y = now.getFullYear();
  switch (f.default) {
    case "yearStart": return `${y}-01-01`;
    case "yearEnd": return `${y}-12-31`;
    case "today": return `${y}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
    case "thisYear": return String(y);
    case "thisMonth": return String(now.getMonth() + 1);
    default: return f.default ?? "";
  }
}

export function defaultParams(def: ReportDef, now = new Date()): Record<string, string> {
  const out: Record<string, string> = {};
  for (const f of def.fields) out[f.key] = defaultValue(f, now);
  return out;
}

/** Șirul de interogare (fără valori goale). */
export function queryString(params: Record<string, string>): string {
  return new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v !== undefined)).toString();
}

export interface Selection { count: number; sum: number; avg: number }

/** Sumarea automată a celulelor selectate (valori numerice, text cu virgulă acceptat). */
export function sumSelection(values: (string | number | null | undefined)[]): Selection {
  const nums = values.map((v) => (v === null || v === undefined || v === "" ? NaN : Number(String(v).replace(/\s/g, "").replace(",", ".")))).filter((n) => !Number.isNaN(n));
  const sum = nums.reduce((a, b) => a + b, 0);
  return { count: nums.length, sum: Math.round(sum * 100) / 100, avg: nums.length ? Math.round((sum / nums.length) * 100) / 100 : 0 };
}
