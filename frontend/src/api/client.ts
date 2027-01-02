// Clientul HTTP: adaugă jetonul de acces și îl reînnoiește o dată la 401.

const BASE = "/api";
const ACCESS = "contahub.access";
const REFRESH = "contahub.refresh";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export interface TokenPair {
  access_token: string;
  refresh_token: string;
}

function read(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function saveTokens(tokens: TokenPair | null): void {
  try {
    if (tokens) {
      localStorage.setItem(ACCESS, tokens.access_token);
      localStorage.setItem(REFRESH, tokens.refresh_token);
    } else {
      localStorage.removeItem(ACCESS);
      localStorage.removeItem(REFRESH);
    }
  } catch {
    // stocare indisponibilă (mod privat) — sesiunea ține până la reîncărcare
  }
}

export function hasTokens(): boolean {
  return read(REFRESH) !== null;
}

interface ValidationItem {
  type?: string;
  loc?: (string | number)[];
  msg: string;
  ctx?: Record<string, unknown>;
}

/** Denumirile câmpurilor în română (numele tehnice nu se arată utilizatorului). */
const FIELD: Record<string, string> = {
  amount: "Suma",
  doc_date: "Data",
  entry_date: "Data",
  doc_number: "Numărul",
  number: "Numărul",
  code: "Codul",
  name: "Denumirea",
  title: "Denumirea",
  full_name: "Numele",
  grant_id: "Proiectul",
  kind: "Tipul",
  year: "Anul",
  month: "Luna",
  currency: "Valuta",
  status: "Starea",
  date_from: "Data de început",
  date_to: "Data de sfârșit",
  period_from: "Data de început",
  period_to: "Data de sfârșit",
  start_date: "Data începerii",
  end_date: "Data încheierii",
  account_id: "Contul",
  account: "Contul",
  debit_account: "Contul debitor",
  credit_account: "Contul creditor",
  debit: "Debit",
  credit: "Credit",
  person_id: "Persoana",
  employee_id: "Angajatul",
  counterparty_id: "Partenerul",
  counterparty: "Partenerul",
  description: "Conținutul",
  budget_line_id: "Linia de buget",
  bank_account_id: "Contul bancar",
  valid_from: "Valabil de la",
  label: "Denumirea",
  note: "Nota",
  funder_id: "Finanțatorul",
  vat: "TVA",
  vat_rate: "Cota TVA",
  rate: "Cota",
  idno: "IDNO",
  idnp: "IDNP",
  fixed_asset_id: "Mijlocul fix",
  asset_id: "Mijlocul fix",
  purpose: "Destinația plății",
  series: "Seria",
  unit: "Unitatea de măsură",
  quantity: "Cantitatea",
  qty: "Cantitatea",
  price: "Prețul",
  unit_price: "Prețul",
  method: "Metoda",
  inventory_no: "Numărul de inventar",
  due_date: "Scadența",
  issue_date: "Data emiterii",
  cost_item_id: "Articolul de cheltuieli",
  contract_id: "Contractul",
  address: "Adresa",
  iban: "IBAN",
  department_id: "Subdiviziunea",
  item_id: "Articolul",
  warehouse_id: "Depozitul",
  lines: "Rândurile",
  rows: "Rândurile",
  email: "E-mailul",
  password: "Parola",
  operation: "Operațiunea",
  operation_type: "Tipul operațiunii",
  gross: "Suma brută",
  net: "Suma netă",
  base: "Baza",
  funding: "Finanțarea",
  share_percent: "Cota, %",
  valid_until: "Valabil până la",
  person_name: "Persoana",
  period: "Perioada",
  salary: "Salariul",
  position: "Funcția",
  hire_date: "Data angajării",
};

const fieldName = (x: string) =>
  FIELD[x] ?? x.replace(/_id$/, "").replace(/_/g, " ");

/** Mesaj de validare FastAPI/pydantic în română, cu numele câmpului (fără prefixul „body”). */
function validationMessage(d: ValidationItem): string {
  const where = (d.loc ?? [])
    .filter((x) => x !== "body" && x !== "query")
    .map((x) => (typeof x === "number" ? `rândul ${x + 1}` : fieldName(x)))
    .join(" · ");
  const c = d.ctx ?? {};
  const t = d.type ?? "";
  let what: string;
  if (t === "missing") what = "este obligatoriu";
  else if (t === "greater_than") what = `trebuie să fie mai mare ca ${c.gt}`;
  else if (t === "greater_than_equal")
    what = `trebuie să fie cel puțin ${c.ge}`;
  else if (t === "less_than") what = `trebuie să fie mai mic ca ${c.lt}`;
  else if (t === "less_than_equal") what = `trebuie să fie cel mult ${c.le}`;
  else if (t === "string_too_short")
    what =
      Number(c.min_length) <= 1
        ? "nu poate fi gol"
        : `trebuie să aibă cel puțin ${c.min_length} caractere`;
  else if (t === "string_too_long")
    what = `trebuie să aibă cel mult ${c.max_length} caractere`;
  else if (t === "too_short") what = "trebuie să conțină cel puțin un element";
  else if (t === "uuid_parsing")
    what = "are o valoare nevalidă (alegeți din listă)";
  else if (t.startsWith("date") || t.includes("datetime"))
    what = "nu este o dată validă";
  else if (t === "enum" || t === "literal_error")
    what = "are o valoare nepermisă";
  else if (
    t.startsWith("int") ||
    t.startsWith("float") ||
    t.startsWith("decimal") ||
    t.includes("number")
  )
    what = "nu este un număr valid";
  else if (t === "string_pattern_mismatch") what = "are un format nevalid";
  else what = "este nevalid";
  return where ? `${where}: ${what}` : what[0].toUpperCase() + what.slice(1);
}

async function errorMessage(res: Response): Promise<string> {
  try {
    const body = await res.json();
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail))
      return body.detail.map(validationMessage).join("; ");
  } catch {
    // răspuns fără JSON
  }
  if (res.status >= 500)
    return `Eroare internă a serverului (${res.status}). Încercați din nou; dacă se repetă, trimiteți administratorului ce ați făcut.`;
  if (res.status === 403) return "Nu aveți drept pentru această operațiune.";
  if (res.status === 404)
    return "Înregistrarea nu a fost găsită (poate a fost ștearsă).";
  return `Eroare ${res.status}`;
}

let refreshing: Promise<boolean> | null = null;

async function refreshTokens(): Promise<boolean> {
  const refresh_token = read(REFRESH);
  if (!refresh_token) return false;
  const res = await fetch(`${BASE}/auth/refresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token }),
  });
  if (!res.ok) {
    saveTokens(null);
    return false;
  }
  saveTokens(await res.json());
  return true;
}

export async function api<T>(
  path: string,
  options: { method?: string; body?: unknown } = {},
): Promise<T> {
  const send = () => {
    const headers: Record<string, string> = {};
    const token = read(ACCESS);
    if (token) headers.Authorization = `Bearer ${token}`;
    const form = options.body instanceof FormData; // fișier mare (copia bazei 1C): multipart, fără JSON
    if (options.body !== undefined && !form)
      headers["Content-Type"] = "application/json";
    return fetch(`${BASE}${path}`, {
      method: options.method ?? "GET",
      headers,
      body:
        options.body === undefined
          ? undefined
          : form
            ? (options.body as FormData)
            : JSON.stringify(options.body),
    });
  };

  let res = await send();
  if (res.status === 401 && !path.startsWith("/auth/")) {
    refreshing ??= refreshTokens().finally(() => (refreshing = null));
    if (await refreshing) res = await send();
  }
  if (!res.ok) throw new ApiError(res.status, await errorMessage(res));
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

/** Descarcă un fișier generat de API (ex. XML-ul IPC21), cu jetonul de acces. */
export async function apiDownload(
  path: string,
  fileName: string,
  method = "GET",
): Promise<void> {
  const send = () => {
    const token = read(ACCESS);
    return fetch(`${BASE}${path}`, {
      method,
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
  };
  let res = await send();
  if (res.status === 401) {
    refreshing ??= refreshTokens().finally(() => (refreshing = null));
    if (await refreshing) res = await send();
  }
  if (!res.ok) throw new ApiError(res.status, await errorMessage(res));
  await saveBlob(await res.blob(), fileName);
}

export const download = apiDownload;

/** Descarcă un fișier (cu jetonul de acces); numele vine din Content-Disposition. */
export async function downloadFile(
  path: string,
  fallbackName: string,
  options: { method?: string; body?: unknown } = {},
): Promise<void> {
  const send = () => {
    const token = read(ACCESS);
    const headers: Record<string, string> = token
      ? { Authorization: `Bearer ${token}` }
      : {};
    if (options.body !== undefined)
      headers["Content-Type"] = "application/json";
    return fetch(`${BASE}${path}`, {
      method: options.method ?? "GET",
      headers,
      body:
        options.body === undefined ? undefined : JSON.stringify(options.body),
    });
  };
  let res = await send();
  if (res.status === 401) {
    refreshing ??= refreshTokens().finally(() => (refreshing = null));
    if (await refreshing) res = await send();
  }
  if (!res.ok) throw new ApiError(res.status, await errorMessage(res));
  const cd = res.headers.get("Content-Disposition") ?? "";
  const utf = /filename\*=UTF-8''([^;]+)/i.exec(cd);
  const match = /filename="?([^";]+)"?/.exec(cd);
  let name = match?.[1] ?? fallbackName;
  if (utf) {
    try {
      name = decodeURIComponent(utf[1]);
    } catch {
      /* rămâne numele simplu */
    }
  }
  await saveBlob(await res.blob(), name);
}

/** Descărcarea simplă în mapa „Descărcări” a browserului. */
export function browserDownload(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

type SaveHandler = (blob: Blob, name: string) => Promise<void>;
let saveHandler: SaveHandler | null = null;
/** Fereastra „Unde salvez?” (calculator / Google Drive) se înregistrează aici din AppShell. */
export function setSaveHandler(h: SaveHandler | null): void {
  saveHandler = h;
}
/** Orice fișier făcut de program trece pe aici: utilizatorul alege unde îl salvează. */
export async function saveBlob(blob: Blob, name: string): Promise<void> {
  if (saveHandler) return saveHandler(blob, name);
  browserDownload(blob, name);
}

/** Deschide un fișier protejat (ex. un scan) într-o filă nouă a browserului, cu jetonul de acces. */
/** Fișierul de la API ca adresă locală (blob:), pentru afișare în pagină; adresa se eliberează cu URL.revokeObjectURL. */
export async function fileUrl(
  path: string,
): Promise<{ url: string; type: string }> {
  const send = () => {
    const token = read(ACCESS);
    return fetch(`${BASE}${path}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
  };
  let res = await send();
  if (res.status === 401) {
    refreshing ??= refreshTokens().finally(() => (refreshing = null));
    if (await refreshing) res = await send();
  }
  if (!res.ok) throw new ApiError(res.status, await errorMessage(res));
  const blob = await res.blob();
  return { url: URL.createObjectURL(blob), type: blob.type };
}

export async function openFile(path: string): Promise<void> {
  const send = () => {
    const token = read(ACCESS);
    return fetch(`${BASE}${path}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
  };
  let res = await send();
  if (res.status === 401) {
    refreshing ??= refreshTokens().finally(() => (refreshing = null));
    if (await refreshing) res = await send();
  }
  if (!res.ok) throw new ApiError(res.status, await errorMessage(res));
  const url = URL.createObjectURL(await res.blob());
  window.open(url, "_blank", "noopener");
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}
