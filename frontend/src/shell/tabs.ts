import { createContext, useContext } from "react";
import type { UserRole } from "../api/types";

export type TabKind =
  | "home"
  | "section"
  | "placeholder"
  | "invoice-list"
  | "purchase-hub"
  | "money-hub"
  | "stock-hub"
  | "all-docs-hub"
  | "sales-hub"
  | "invoice"
  | "payment-list"
  | "payment"
  | "dtkt"
  | "budget"
  | "month-close"
  | "fixed-assets"
  | "grants"
  | "policy"
  | "rules"
  | "bank-accounts"
  | "bank-import"
  | "payment-export"
  | "to-pay"
  | "cost-budgets"
  | "production-cost"
  | "salary-month"
  | "receipt-matching"
  | "feedback"
  | "exchange-rates"
  | "members"
  | "periods"
  | "accounts"
  | "trial-balance"
  | "manual"
  | "persons"
  | "contracts"
  | "payroll"
  | "individual-payments"
  | "ipc21"
  | "irm19"
  | "local-tax-objects"
  | "tl13"
  | "ong17"
  | "rsf2"
  | "tva12"
  | "unif25"
  | "con5"
  | "account-card"
  | "account-analysis"
  | "cost-items"
  | "reporting-data"
  | "features"
  | "activity-kinds"
  | "economic-activity"
  | "storage"
  | "simple-journal"
  | "gt-household"
  | "donors"
  | "grant-advanced"
  | "stock-distribution"
  | "nko-statement"
  | "nko-distribution"
  | "nko-closing"
  | "nko-rates"
  | "nko-payroll-lines"
  | "nko-payments"
  | "nko-accrual"
  | "donations"
  | "service-contracts"
  | "cpas-fill"
  | "arrange-docs"
  | "security"
  | "audit"
  | "tasks"
  | "notifications"
  | "deadline-calendar"
  | "onec-import"
  | "efactura"
  | "assistant"
  | "review"
  | "salary-calculator"
  | "tax-settlements"
  | "timesheet"
  | "personal-card"
  | "work-schedules"
  | "it-park"
  | "asset-invoice"
  | "commissioning"
  | "writeoff"
  | "grant-depreciation"
  | "grant-purchases"
  | "funding"
  | "donor-package"
  | "donor-hub"
  | "calc-types"
  | "period-adjustments"
  | "l5-params"
  | "l5-hr"
  | "l5-absences"
  | "l5-garnish"
  | "l5-meal"
  | "l5-reserve"
  | "l5-projects"
  | "l5-sheets-cash"
  | "l5-sheets-bank"
  | "l5-rep-statement"
  | "l5-rep-contrib"
  | "l5-rep-cost"
  | "l5-rep-unpaid"
  | "l5-rep-leave"
  | "l5-rep-hired"
  | "l5-rep-sick"
  | "l5-m3"
  | "l5-m1"
  | "debt-dyn-customers"
  | "debt-dyn-suppliers"
  | "l5-pd"
  | "l5-rep-exempt"
  | "l5-rep-accruals"
  | "l5-rep-laborcost"
  | "l6-operations"
  | "l6-vat"
  | "l6-writeoff"
  | "l6-year"
  | "counterparties"
  | "l2-docs"
  | "l2-settlements"
  | "l2-counterparty"
  | "l2-efactura"
  | "departments"
  | "doc-sources"
  | "bank-profiles"
  | "scans"
  | "bank-receipts"
  | "currencies"
  | "cash-flow-items"
  | "cash-book"
  | "money-register"
  | "bank-statement"
  | "advances-outstanding"
  | "money-docs"
  | "fiscal-registers"
  | "cash-flow-report"
  | "bank-transfers"
  | "bank-payments"
  | "cash-receipts"
  | "cash-payments"
  | "advance-reports"
  | "service-acts"
  | "received-invoices"
  | "supplier-debts"
  | "treasury-doc"
  | "sales-invoices"
  | "sales-invoice"
  | "customer-balances"
  | "vat"
  | "general-ledger"
  | "accounting-check"
  | "reports-hub"
  | "funders"
  | "funding-receipt"
  | "currency-sale"
  | "revaluation"
  | "commissioning-act"
  | "mf-register"
  | "mf-docs"
  | "mf-inventory"
  | "mf-inventory-doc"
  | "mf-doc"
  | "fund-formation"
  | "monthly-amortization"
  | "control-figures"
  | "stock-docs"
  | "depozit-docs"
  | "depozit-omvsd"
  | "depozit-productie"
  | "depozit-nomenclator"
  | "depozit-assets"
  | "verifications"
  | "verification-settings"
  | "rpt"
  | "obligations"
  | "dashboard"
  | "org-info"
  | "chart"
  | "opening-balances"
  | "personal-settings"
  | "service"
  | "rights"
  | "directories"
  | "print-templates"
  | "report-variants"
  | "sync-settings";

export interface Tab {
  id: string;
  title: string;
  kind: TabKind;
  fixed?: boolean;
  dirty?: boolean;
  /** cheia de randare, fixată la deschidere: id-ul se poate schimba (document nou salvat),
   * dar ecranul nu trebuie remontat în mijlocul unei operații */
  key?: string;
  /** parametrii ecranului: id-ul documentului, secțiunea etc. */
  params?: Record<string, string>;
}

export interface ShellApi {
  orgId: string;
  /** rolul utilizatorului în organizația curentă (pentru a arăta doar acțiunile permise) */
  role: UserRole | undefined;
  /** `side`: fila se deschide alături (ecran împărțit), nu în locul celei curente */
  openTab: (tab: Tab, opts?: { side?: boolean }) => void;
  closeTab: (id: string, options?: { force?: boolean }) => void;
  updateTab: (id: string, patch: Partial<Tab>) => void;
}

export const ShellContext = createContext<ShellApi | null>(null);

export function useShell(): ShellApi {
  const ctx = useContext(ShellContext);
  if (!ctx) throw new Error("useShell în afara AppShell");
  return ctx;
}

// linkurile din panourile secțiunilor care au deja ecran
export const SCREEN_LINKS: Record<string, TabKind> = {
  "Informații despre organizație": "org-info",
  "Parametri de contabilizare": "org-info",
  "Solduri inițiale": "opening-balances",
  "Setări personale": "personal-settings",
  "Service și administrare": "service",
  "Ștergerea obiectelor marcate": "service",
  "Căutarea duplicatelor": "service",
  "Data interzicerii modificării": "service",
  "Copie de rezervă și restabilire": "service",
  "Verificarea integrității": "service",
  "Sarcini de fundal": "service",
  "Utilizatori activi": "service",
  "Blocarea activității": "service",
  "Convoluția bazei": "service",
  "Drepturi pe roluri": "rights",
  Directoare: "directories",
  "Machete de tipar": "print-templates",
  "Variante de rapoarte": "report-variants",
  "Setări de sincronizare": "sync-settings",
  "Facturi de cumpărare": "purchase-hub",
  "Facturi de vânzare": "sales-hub",
  "Toate documentele bănești": "money-hub",
  "Toate documentele de depozit": "stock-hub",
  "Toate documentele": "all-docs-hub",
  "Achitarea facturilor primite": "received-invoices",
  "e-Factura: setări și fișiere XML": "efactura",
  // denumirile vechi duc la paginile noi
  "Facturi primite": "purchase-hub",
  "Ordine de plată": "payment-list",
  "Bancă: încasări și plăți": "payment-list",
  "Execuția bugetului": "budget",
  "Închiderea lunii": "month-close",
  "Fișa mijloacelor fixe": "mf-register",
  "Proiecte / granturi": "grants",
  "Linii de buget": "grants",
  "Politica contabilă": "policy",
  "Reguli de înregistrare": "rules",
  "Conturi bancare": "bank-accounts",
  "Import extras bancar": "bank-import",
  "Export ordine de plată": "payment-export",
  "Plăți de făcut": "to-pay",
  "Bugete pe cheltuieli": "cost-budgets",
  "Costul de producție": "production-cost",
  "Salariile lunii": "salary-month",
  "Potrivirea încasărilor": "receipt-matching",
  "Observații de la testare": "feedback",
  "Curs BNM": "exchange-rates",
  "Utilizatori și drepturi": "members",
  "Perioade închise": "periods",
  "Planul de conturi": "chart",
  "Balanța de verificare (OSV)": "trial-balance",
  "Operațiune manuală": "manual",
  "Persoane fizice": "persons",
  Angajare: "contracts",
  "Contracte civile": "contracts",
  "Cereri de scutire": "contracts",
  "Calcul salariu": "payroll",
  "Stat de plată": "payroll",
  "Fișa de salariu": "payroll",
  "Plată către persoană fizică": "individual-payments",
  "Plăți către persoane fizice": "individual-payments",
  IPC21: "ipc21",
  "Taxe locale — obiecte impozabile": "local-tax-objects",
  "TL13 — taxe locale (XML)": "tl13",
  "Impozit pe bunuri imobiliare": "rpt",
  "Declarația BASS (CNAS)": "rpt",
  "Declarația CNAM": "rpt",
  ONG17: "ong17",
  RSF2: "rsf2",
  TVA12: "tva12",
  UNIF25: "unif25",
  "5-CON": "con5",
  "Fișa contului": "account-card",
  "Analiza contului": "account-analysis",
  "Articole de cheltuieli": "cost-items",
  "Date pentru rapoarte": "reporting-data",
  Funcționalitate: "features",
  "Genuri de activitate": "activity-kinds",
  "Activitate economică": "economic-activity",
  "Stocare externă": "storage",
  "Arhiva documentelor": "storage",
  "Registru-jurnal (partidă simplă)": "simple-journal",
  "Gospodăria țărănească": "gt-household",
  Donatori: "donors",
  "Versiuni și tranșe": "grant-advanced",
  "Distribuirea stocurilor": "stock-distribution",
  "Fișa pe proiecte": "nko-statement",
  "Distribuirea cheltuielilor pe proiecte": "nko-distribution",
  "Închiderea contului 537": "nko-closing",
  "Cursul liniei bugetare": "nko-rates",
  "Linii bugetare pe salarii": "nko-payroll-lines",
  "Plăți pe proiect": "nko-payments",
  "Calcul surse țintă": "nko-accrual",
  Donații: "donations",
  "Contract de prestări servicii": "service-contracts",
  "Completează CPAS automat": "cpas-fill",
  "Aranjează documentele în Drive": "arrange-docs",
  "Repartizarea cheltuielilor": "month-close",
  "Securitatea contului": "security",
  "Jurnal de audit": "audit",
  "Sarcini și termene": "tasks",
  Notificări: "notifications",
  "Calendarul termenelor": "deadline-calendar",
  "Import din 1C": "onec-import",
  "e-Factura": "purchase-hub",
  "Asistent AI": "assistant",
  "De verificat": "review",
  "Calculator salarii": "salary-calculator",
  "Decontări cu bugetul pe salarii": "tax-settlements",
  "Pontaj (tabel de pontaj)": "timesheet",
  "Fișa personală (Anexa 8)": "personal-card",
  "Grafice de lucru": "work-schedules",
  "IT Park": "it-park",
  "Mijloace fixe (din factură)": "asset-invoice",
  "Punere în funcțiune": "commissioning",
  Casare: "writeoff",
  "Amortizarea pe granturi": "grant-depreciation",
  "Achiziții pe granturi": "grant-purchases",
  "Finanțare primită": "funding",
  "Pachet pentru donator": "donor-package",
  "Raportare la finanțator": "donor-hub",
  "Încarcă bugetul din Excel": "donor-hub",
  "Tipuri de calcul": "calc-types",
  "Ajustarea perioadei": "period-adjustments",
  "Parametrii de contabilizare a salariului": "l5-params",
  "Cadre: angajare, transfer, concediere": "l5-hr",
  "Foaie de boală, concediu, ajutor material": "l5-absences",
  "Foi executive (popriri)": "l5-garnish",
  "Tichete de masă": "l5-meal",
  "Rezerva de concedii": "l5-reserve",
  "Proiect salarial și conturi personale": "l5-projects",
  "Borderouri casierie": "l5-sheets-cash",
  "Borderouri bancă": "l5-sheets-bank",
  "Stat de plată detaliat": "l5-rep-statement",
  "Contribuții CNAS / CNAM pe angajați": "l5-rep-contrib",
  "Salarii pe proiecte și linii": "l5-rep-cost",
  "Salarii neachitate": "l5-rep-unpaid",
  "Concedii rămase": "l5-rep-leave",
  "Angajați și concediați": "l5-rep-hired",
  "Registrul indemnizațiilor medicale": "l5-rep-sick",
  "Acorduri date personale": "l5-pd",
  "M1 — raport trimestrial salariu": "l5-m1",
  "M3 — raport statistic salariu": "l5-m3",
  "Controlul utilizării scutirilor": "l5-rep-exempt",
  "Analiza calculelor și reținerilor": "l5-rep-accruals",
  "Analiza cheltuielilor pentru retribuirea muncii": "l5-rep-laborcost",
  "Operațiuni manuale și șabloane": "l6-operations",
  "Contabilizarea fiscală TVA": "l6-vat",
  "Casări liniare (OMVSD, anvelope, ANM)": "l6-writeoff",
  "Închiderea anului": "l6-year",
  Contrapartide: "counterparties",
  "Decontări cu contrapartide": "l2-settlements",
  "Fișa contrapartidei": "l2-counterparty",
  "e-Factura emise": "sales-hub",
  "Compensarea avansurilor acordate": "l2-docs",
  "Compensarea avansurilor primite": "l2-docs",
  "TVA pe avans primit": "l2-docs",
  "TVA pe avans acordat": "l2-docs",
  "Ajustarea creanței": "l2-docs",
  "Act de verificare a decontărilor": "l2-docs",
  "Act de inventariere a decontărilor": "l2-docs",
  "Facturi de plată de la furnizori": "l2-docs",
  Procuri: "l2-docs",
  "Cheltuieli suplimentare": "l2-docs",
  "Mărfuri importate": "l2-docs",
  "Returnări către furnizori": "l2-docs",
  "Ajustarea intrării": "l2-docs",
  "Achiziții prin comision": "l2-docs",
  "Facturi de plată către cumpărători": "l2-docs",
  "Prestări către mai multe contrapartide": "l2-docs",
  "Ajustarea comercializării": "l2-docs",
  "Vânzări prin comision": "l2-docs",
  "Comerț cu amănuntul": "l2-docs",
  Subdiviziuni: "departments",
  "Surse de documente (Drive / folder)": "doc-sources",
  "Profiluri bănci": "bank-profiles",
  "Documente scanate (AI)": "purchase-hub",
  "Încasări pe cont": "bank-receipts",
  Valute: "currencies",
  "Articole de mișcare": "cash-flow-items",
  "Registru de casă": "cash-book",
  "Registrul documentelor bănești": "money-register",
  "Extras de cont": "bank-statement",
  "Avansuri nejustificate": "advances-outstanding",
  "Documente bănești (bonuri, timbre)": "money-docs",
  "Registratoare fiscale (Z)": "fiscal-registers",
  "Mișcarea mijloacelor pe articole": "cash-flow-report",
  "Transferuri și conversii": "bank-transfers",
  "Plăți din cont": "bank-payments",
  "Încasări numerar": "cash-receipts",
  "Plăți numerar": "cash-payments",
  "Decont de avans": "advance-reports",
  "Servicii primite (acte)": "service-acts",
  "Facturi fiscale primite": "purchase-hub",
  "Datorii față de furnizori": "supplier-debts",
  "Dinamica datoriilor cumpărătorilor": "debt-dyn-customers",
  "Dinamica datoriilor către furnizori": "debt-dyn-suppliers",
  "Facturi emise": "sales-hub",
  "Sold clienți": "customer-balances",
  TVA: "vat",
  "Cartea mare": "general-ledger",
  "Verificarea contabilității": "accounting-check",
  "Acte de stoc (intrare / casare)": "stock-docs",
  "Acte de depozit": "depozit-docs",
  "OMVSD și transport": "depozit-omvsd",
  Producție: "depozit-productie",
  "Nomenclator și prețuri": "depozit-nomenclator",
  "Obiecte în exploatare": "depozit-assets",
  "Verificări contabile": "verifications",
  "Setări verificări": "verification-settings",
  "Toate rapoartele": "reports-hub",
  Finanțatori: "funders",
  "Intrare de finanțare": "funding-receipt",
  "Trecere / vânzare valută": "currency-sale",
  "Reevaluarea valutei": "revaluation",
  "Act de dare în exploatare": "commissioning-act",
  "Registrul MF și ANM": "mf-register",
  "Mijloace fixe": "mf-register",
  "Documente MF și ANM": "mf-docs",
  "Inventariere MF și ANM": "mf-inventory",
  "Formare fond de imobilizări": "fund-formation",
  "Amortizare lunară": "monthly-amortization",
  "Cifre de control": "control-figures",
  IRM19: "irm19",
  "CNAM / CNAS": "payroll",
  Bilanț: "rsf2",
  "Cont de profit și pierdere": "rsf2",
  "Rulaje pe conturi": "account-analysis",
  "Balanța pe conturi cu analitică": "rpt",
  "Extras pe subconto": "rpt",
  "Jurnal-ordin": "rpt",
  "Jurnal de documente": "rpt",
  "Cartea de achiziții": "rpt",
  "Cartea de vânzări": "rpt",
  "Decont TVA": "rpt",
  "Contribuții CNAS / CNAM": "rpt",
  "Sarcinile contabilului": "obligations",
  "Panou conducător": "dashboard",
};

// parametrii cu care se deschide ecranul unei legături (același ecran, secțiuni diferite)
export const SCREEN_PARAMS: Record<string, Record<string, string>> = {
  "Încarcă bugetul din Excel": { tab: "budget" },
  "Compensarea avansurilor acordate": { kind: "advance_offset_given" },
  "Compensarea avansurilor primite": { kind: "advance_offset_received" },
  "TVA pe avans primit": { kind: "vat_advance_received" },
  "TVA pe avans acordat": { kind: "vat_advance_given" },
  "Ajustarea creanței": { kind: "receivable_adjustment" },
  "Act de verificare a decontărilor": { kind: "reconciliation_act" },
  "Act de inventariere a decontărilor": { kind: "inventory_act" },
  "Facturi de plată de la furnizori": { kind: "payment_invoice_in" },
  Procuri: { kind: "power_of_attorney" },
  "Cheltuieli suplimentare": { kind: "additional_costs" },
  "Mărfuri importate": { kind: "import_goods" },
  "Returnări către furnizori": { kind: "supplier_return" },
  "Ajustarea intrării": { kind: "intake_adjustment" },
  "Achiziții prin comision": { kind: "commission_purchase" },
  "Facturi de plată către cumpărători": { kind: "payment_invoice_out" },
  "Prestări către mai multe contrapartide": { kind: "multi_service_sale" },
  "Ajustarea comercializării": { kind: "sales_adjustment" },
  "Vânzări prin comision": { kind: "commission_sale" },
  "Comerț cu amănuntul": { kind: "retail_sale" },
  "Parametri de contabilizare": { section: "params" },
  "Ștergerea obiectelor marcate": { tab: "marked" },
  "Căutarea duplicatelor": { tab: "duplicates" },
  "Data interzicerii modificării": { tab: "ban" },
  "Copie de rezervă și restabilire": { tab: "backup" },
  "Verificarea integrității": { tab: "integrity" },
  "Sarcini de fundal": { tab: "jobs" },
  "Utilizatori activi": { tab: "active" },
  "Blocarea activității": { tab: "lock" },
  "Convoluția bazei": { tab: "convolution" },
  Bilanț: { section: "table2" },
  "Cont de profit și pierdere": { section: "table3" },
  "Balanța pe conturi cu analitică": { code: "osv-analytics" },
  "Extras pe subconto": { code: "subconto-statement" },
  "Jurnal-ordin": { code: "journal-order" },
  "Jurnal de documente": { code: "document-journal" },
  "Cartea de achiziții": { code: "vat-purchases" },
  "Cartea de vânzări": { code: "vat-sales" },
  "Decont TVA": { code: "vat-return" },
  "Contribuții CNAS / CNAM": { code: "contributions" },
  "Impozit pe bunuri imobiliare": { code: "local-tax" },
  "Declarația BASS (CNAS)": { code: "bass" },
  "Declarația CNAM": { code: "cnam" },
};

/** Fila pentru o legătură din meniu / card; fără ecran — „în lucru”. */
export function tabForLink(title: string, scope = "meniu"): Tab {
  const kind = SCREEN_LINKS[title];
  if (kind === "manual") return { id: newId("manual"), title, kind };
  if (!kind)
    return { id: `screen:${scope}:${title}`, title, kind: "placeholder" };
  const params = SCREEN_PARAMS[title];
  return params
    ? { id: `${kind}:${Object.values(params).join(":")}`, title, kind, params }
    : { id: kind, title, kind };
}

export const ADMIN_ROLES: UserRole[] = ["admin", "chief_accountant"];
export const POSTING_ROLES: UserRole[] = [
  "admin",
  "chief_accountant",
  "accountant",
];

export function can(role: UserRole | undefined, roles: UserRole[]): boolean {
  return role !== undefined && roles.includes(role);
}

let counter = 0;
export function newId(prefix: string): string {
  counter += 1;
  return `${prefix}:new:${counter}`;
}
