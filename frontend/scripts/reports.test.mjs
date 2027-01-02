// Teste de meniu/rutare și de listare pentru „Rapoarte”: node --experimental-strip-types --test scripts/reports.test.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const read = (f) => readFileSync(new URL(`../src/shell/${f}`, import.meta.url), "utf8");
const { REPORTS, REPORT_GROUPS, searchReports, groupReports } = await import("../src/shell/reportsCatalog.ts");

const sections = read("sections.ts");
const tabs = read("tabs.ts");
const shell = read("AppShell.tsx");

// SCREEN_LINKS: titlu → tip de ecran
const linksBody = tabs.slice(tabs.indexOf("export const SCREEN_LINKS"));
const links = {};
for (const m of linksBody.slice(0, linksBody.indexOf("};")).matchAll(/^\s+(?:"([^"]+)"|([^\s:"]+)):\s*"([\w-]+)"/gm)) links[m[1] ?? m[2]] = m[3];
const cases = new Set([...shell.matchAll(/case "([\w-]+)":/g)].map((m) => m[1]));

// secțiunea „Rapoarte” din meniu: grup → legături
const repStart = sections.indexOf('id: "rep"');
const repBlock = sections.slice(repStart, sections.indexOf('id: "cat"'));
const menu = {};
for (const m of repBlock.matchAll(/^\s+(?:"([^"]+)"|([^\s:"\[]+)):\s*\[([^\]]*)\]/gm))
  menu[m[1] ?? m[2]] = [...m[3].matchAll(/"([^"]*)"/g)].map((x) => x[1]);
delete menu.start; // butoanele mari ale paginii secțiunii, nu un grup al meniului
const top = menu.top ?? [];
const inMenu = (title) => top.includes(title) || Object.entries(menu).some(([g, l]) => g !== "top" && l.includes(title));

test("fiecare raport din catalog are ecran real și apare în meniu", () => {
  for (const r of REPORTS) {
    assert.ok(links[r.link], `„${r.link}” lipsește din SCREEN_LINKS`);
    assert.ok(cases.has(links[r.link]), `AppShell nu are ecran pentru „${links[r.link]}” (${r.code})`);
    assert.ok(inMenu(r.link), `„${r.link}” (${r.code}) lipsește din meniul Rapoarte`);
  }
});

test("codurile din catalog sunt unice și grupurile există", () => {
  assert.equal(new Set(REPORTS.map((r) => r.code)).size, REPORTS.length);
  const ids = new Set(REPORT_GROUPS.map((g) => g.id));
  for (const r of REPORTS) for (const g of r.groups) assert.ok(ids.has(g), `grup necunoscut ${g}`);
});

test("meniul Rapoarte are grupurile cerute și pagina „Toate rapoartele”", () => {
  assert.deepEqual(Object.keys(menu).filter((g) => g !== "top"), ["Salarii", "Impozite și declarații fiscale", "Taxe locale", "Financiare", "Conducător și termene", "Verificare", "Setări"]);
  assert.deepEqual(top, ["Toate rapoartele"]);
  assert.equal(links["Toate rapoartele"], "reports-hub");
  assert.ok(cases.has("reports-hub"));
});

test("linkurile vechi din meniul Rapoarte duc la aceleași ecrane", () => {
  const old = {
    "Balanța de verificare (OSV)": "trial-balance",
    "Fișa contului": "account-card",
    "Analiza contului": "account-analysis",
    "Cartea mare": "general-ledger",
    "Registru-jurnal (partidă simplă)": "simple-journal",
    IPC21: "ipc21",
    ONG17: "ong17",
    RSF2: "rsf2",
    TVA: "vat",
    "5-CON": "con5",
    "Date pentru rapoarte": "reporting-data",
    "Stat de plată": "payroll",
    "Fișa de salariu": "payroll",
    "Plăți către persoane fizice": "individual-payments",
  };
  for (const [title, kind] of Object.entries(old)) {
    assert.equal(links[title], kind, `„${title}” nu mai duce la „${kind}”`);
    assert.ok(inMenu(title), `„${title}” a dispărut din meniul Rapoarte`);
  }
});

test("căutarea după cod sau nume", () => {
  const codes = (q) => searchReports(q).map((r) => r.code);
  assert.ok(codes("IPC").includes("IPC21"));
  assert.ok(codes("ipc21").includes("IPC21"));
  assert.ok(codes("irm").includes("IRM19"));
  assert.ok(codes("bilant").includes("Bilanț"), "fără diacritice");
  assert.ok(codes("Bilanț").includes("Bilanț"));
  assert.ok(codes("state de salarii").includes("Stat de plată"));
  assert.ok(codes("tva12").includes("TVA"));
  assert.ok(codes("CNAM").includes("Contribuții CNAS / CNAM"));
  assert.ok(codes("fișa").includes("Fișa de plată"));
  assert.deepEqual(codes("zzzz-inexistent"), []);
  assert.equal(searchReports("").length, REPORTS.length);
  assert.equal(searchReports("   ").length, REPORTS.length);
});

test("listarea pe grupuri", () => {
  const g = Object.fromEntries(groupReports(REPORTS).map((x) => [x.group.id, x.reports.map((r) => r.code)]));
  for (const c of ["IPC21", "IRM19", "Stat de plată", "Fișa de plată", "Plăți PF"]) assert.ok(g.salarii.includes(c), `Salarii: ${c}`);
  for (const c of ["5-CON", "RSF2", "ONG17", "TVA"]) assert.ok(g.fiscale.includes(c), `Fiscale: ${c}`);
  // fiecare raport o singură dată pe ecran: IPC21 / IRM19 rămân doar la Salarii
  const all = Object.values(g).flat();
  assert.equal(all.length, new Set(all).size, "raport afișat de două ori");
  for (const c of ["Bilanț", "Profit și pierdere", "Cartea mare", "OSV", "Rulaje"]) assert.ok(g.financiare.includes(c), `Financiare: ${c}`);
  assert.deepEqual(g["taxe-locale"], ["Impozit pe bunuri imobiliare", "Taxe locale — obiecte impozabile"]);
  for (const c of ["Declarația BASS (CNAS)", "Declarația CNAM"]) assert.ok(g.salarii.includes(c), `BASS/CNAM: ${c}`);
  // rezultatele căutării se grupează la fel
  const found = groupReports(searchReports("IPC")).filter((x) => x.reports.length);
  assert.deepEqual(found.map((x) => x.group.id), ["salarii"]);
});

test("rapoartele cu XML au perioadă și cod pentru „ultima generare”", () => {
  for (const r of REPORTS.filter((x) => x.xml)) {
    assert.notEqual(r.period, "none", `${r.code}: XML fără perioadă`);
    assert.ok(r.lastCode, `${r.code}: fără lastCode`);
  }
  assert.deepEqual(REPORTS.filter((r) => r.xml).map((r) => r.code).sort(), ["5-CON", "IPC21", "IRM19", "ONG17", "RSF2", "TVA12"]);
});

// ───── L7: definițiile rapoartelor standard ─────
const defs = await import("../src/screens/l7/definitions.ts");

test("L7: fiecare raport L7 din meniu are definiție, cod în SCREEN_PARAMS și ecran", () => {
  const params = tabs.slice(tabs.indexOf("export const SCREEN_PARAMS"));
  for (const d of defs.REPORT_DEFS) assert.ok(d.fields.length > 0, d.code);
  for (const title of ["Balanța pe conturi cu analitică", "Extras pe subconto", "Jurnal-ordin", "Jurnal de documente", "Cartea de achiziții", "Cartea de vânzări", "Decont TVA", "Contribuții CNAS / CNAM"]) {
    assert.equal(links[title], "rpt", title);
    assert.ok(inMenu(title), `${title} lipsește din meniu`);
    const code = new RegExp(`"${title}": \\{ code: "([\\w-]+)" \\}`).exec(params)?.[1];
    assert.ok(code && defs.defOf(code), `${title}: cod necunoscut`);
  }
  assert.equal(links["Sarcinile contabilului"], "obligations");
  assert.equal(links["Panou conducător"], "dashboard");
  for (const k of ["rpt", "obligations", "dashboard"]) assert.ok(cases.has(k), k);
});

test("L7: valori implicite, șir de interogare și sumarea automată", () => {
  const p = defs.defaultParams(defs.defOf("osv"), new Date(2026, 5, 7));
  assert.equal(p.date_from, "2026-01-01");
  assert.equal(p.date_to, "2026-06-07");
  assert.equal(p.group, "full");
  assert.equal(defs.queryString({ a: "1", b: "", c: "x y" }), "a=1&c=x+y");
  assert.deepEqual(defs.sumSelection(["1 234,50", 10, null, "", "x"]), { count: 2, sum: 1244.5, avg: 622.25 });
  assert.deepEqual(defs.sumSelection([]), { count: 0, sum: 0, avg: 0 });
});

test("L7: căutarea în pagina „Toate rapoartele” găsește rapoartele noi", () => {
  assert.ok(searchReports("bass").some((r) => r.code === "Contribuții CNAS / CNAM"));
  assert.ok(searchReports("tva12").some((r) => r.code === "Decont TVA"));
  assert.ok(searchReports("termene").some((r) => r.code === "Sarcinile contabilului"));
  assert.ok(searchReports("subconto").length >= 2);
});
