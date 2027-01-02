// Tipar de formulare (ca „Imprimare” din 1C): pagina se deschide într-o fereastră nouă, cu butoanele Tipărește / Închide.

export const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

/** 12345.6 → „12 345,60”; gol pentru zero dacă `blankZero`. */
export function num(v: unknown, blankZero = false): string {
  const n = Number(v ?? 0);
  if (!Number.isFinite(n) || (blankZero && n === 0)) return "";
  return n.toLocaleString("ro-MD", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).replace(/ /g, " ");
}

export function dmy(iso: string | null | undefined): string {
  if (!iso) return "";
  const [y, m, d] = iso.slice(0, 10).split("-");
  return `${d}.${m}.${y}`;
}

export const MONTHS = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie"];

const CSS = `
body{font:11px Arial,sans-serif;margin:14px;color:#000}
h1{font-size:15px;text-align:center;margin:6px 0 2px}h2{font-size:12px;margin:12px 0 4px}
.c{text-align:center}.r{text-align:right}.small{font-size:9px}.muted{color:#444}
table{border-collapse:collapse;width:100%;margin:4px 0}
th,td{border:1px solid #000;padding:2px 4px;vertical-align:top}
th{font-weight:normal;background:#f2f2f2}
table.plain td,table.plain th{border:0;padding:1px 4px}
td.n{text-align:right;white-space:nowrap}
.rest{background:#f3f3f3}
.sign{margin-top:22px;display:flex;justify-content:space-between;gap:30px}
.sign div{flex:1;border-top:1px solid #000;padding-top:2px;text-align:center;font-size:9px}
.bar{margin-bottom:10px}.page{page-break-after:always}.page:last-child{page-break-after:auto}
@media print{.bar{display:none}body{margin:0}}
@page{size:auto;margin:10mm}
`;

/** Deschide formularul; `landscape` pentru tabele late (pontaj, stat de plată). */
export function printDoc(title: string, body: string, landscape = false): void {
  const w = window.open("", "_blank");
  if (!w) {
    window.alert("Browserul a blocat fereastra de tipar; permiteți ferestrele pop-up pentru ContaHub.");
    return;
  }
  w.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>${esc(title)}</title>
<style>${CSS}${landscape ? "@page{size:landscape}" : ""}</style></head><body>
<div class="bar"><button onclick="print()">Tipărește</button> <button onclick="close()">Închide</button></div>${body}</body></html>`);
  w.document.close();
}
