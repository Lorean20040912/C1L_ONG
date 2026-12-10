// Formularele tipărite de salarii, după machetele din 1C: pontajul lunii, Fișa personală (Anexa nr. 8),
// fluturașii (расчетный листок) și statul de plată (расчетная ведомость).
import { MONTHS, dmy, esc, num, printDoc } from "../../lib/printForm";

export interface TsCell {
  c: string;
  h: string | null;
}
export interface TsRow {
  contract_id: string;
  grant_id: string | null;
  budget_line_id: string | null;
  description: string | null;
  share: string;
  person_id: string;
  person_name: string;
  contract_number: string | null;
  position: string | null;
  grant_code: string | null;
  norm_days: number;
  norm_hours: string;
  cells: TsCell[];
  totals: { worked_hours: string; worked_days: number; by_code: Record<string, number> };
}
export interface Timesheet {
  id: string | null;
  exists: boolean;
  status: string;
  year: number;
  month: number;
  period_kind: string;
  period_label: string;
  period_from: string;
  period_to: string;
  grant_id: string | null;
  grant_code: string | null;
  grant_title: string | null;
  doc_number: string | null;
  doc_date: string;
  approver_name: string | null;
  approver_position: string | null;
  comment: string | null;
  days: { day: number; weekday: string; rest: boolean; holiday: string | null; in_period: boolean }[];
  codes: { code: string; label: string }[];
  periods: { kind: string; label: string }[];
  rows: TsRow[];
}

/** 4.8 → „4.80” (ca în modelul de pontaj); codul zilei rămâne text. */
export const cellText = (x: TsCell) => (x.h ? Number(x.h).toFixed(2) : x.c);
const hrs = (v: number | string) => Number(v).toFixed(2);

/** Persoanele pontajului, cu rândurile lor (proiectele) în ordine. */
export function byPerson(rows: TsRow[]): { person_id: string; person_name: string; rows: TsRow[] }[] {
  const out: { person_id: string; person_name: string; rows: TsRow[] }[] = [];
  for (const r of rows) {
    const p = out.find((x) => x.person_id === r.person_id) ?? (out.push({ person_id: r.person_id, person_name: r.person_name, rows: [] }), out[out.length - 1]);
    p.rows.push(r);
  }
  return out;
}

export function dayTotals(rows: TsRow[], n: number): number[] {
  return Array.from({ length: n }, (_, i) => rows.reduce((s, r) => s + Number(r.cells[i]?.h ?? 0), 0));
}

const LEGEND_LEFT = ["1-12 ore (se indică durata concretă a timpului de muncă)", "R – zile de repaus (odihnă)", "Sn – zile de sărbătoare nelucrătoare", "Ls – zile libere cu menținerea salariului", "A – absențe"];
const LEGEND_MID = ["C – concediu anual plătit", "Cn – concediu neplătit", "Cs – concediu de studii", "Cm – concediu medical", "Cc – concediul de maternitate, concediu pentru îngrijirea copilului, concediu paternal"];
const LEGEND_RIGHT = ["D – deplasare", "Dt – detașare", "Sp – perioada de suspendare a contractului individual de muncă", "Șt – șomaj tehnic", "St – staționare"];

/** „Time sheet” individual (modelul cerut de donatori, FMT Module 5): o pagină pe angajat, rândurile = proiectele. */
function fmtPage(ts: Timesheet, person: { person_name: string; rows: TsRow[] }, orgName: string, idno: string): string {
  const n = ts.days.length;
  const minRows = 7;
  const rows = person.rows;
  const empty = Math.max(0, minRows - rows.length);
  const tot = dayTotals(rows, n);
  const normH = rows.length ? Number(rows[0].norm_hours) : 0;
  const normD = rows.length ? rows[0].norm_days : 0;
  const workedH = rows.reduce((s, r) => s + Number(r.totals.worked_hours), 0);
  const workedD = new Set(rows.flatMap((r) => r.cells.map((c, i) => (Number(c.h ?? 0) > 0 || c.c === "D" || c.c === "Dt" ? i : -1)).filter((i) => i >= 0))).size;
  const dayCls = (d: Timesheet["days"][number]) => (d.rest ? ' class="rest c"' : ' class="c"');
  const head = `<tr><th class="desc">Descrierea</th><th class="nb">Număr total de ore lucrătoare</th><th class="nb">Număr total de zile lucrătoare</th>${ts.days
    .map((d) => `<th${dayCls(d)}>${d.day}</th>`)
    .join("")}<th class="nb">Număr total de ore lucrate</th><th class="nb">Număr total de zile lucrate</th></tr>`;
  const body = rows
    .map(
      (r) =>
        `<tr><td class="desc">${esc(r.description ?? "")}</td><td class="nb r">${hrs(r.norm_hours).replace(/\.00$/, ".0")}</td><td class="nb r">${r.norm_days}</td>${r.cells
          .map((c, i) => `<td${dayCls(ts.days[i])}>${esc(cellText(c))}</td>`)
          .join("")}<td class="nb r">${hrs(r.totals.worked_hours)}</td><td class="nb r">${hrs(r.totals.worked_days)}</td></tr>`,
    )
    .join("");
  const blank = Array.from({ length: empty }, () => `<tr><td class="desc">&nbsp;</td><td class="nb"></td><td class="nb"></td>${ts.days.map((d) => `<td${dayCls(d)}></td>`).join("")}<td class="nb"></td><td class="nb"></td></tr>`).join("");
  const foot = `<tr class="tot"><td class="desc"><b>Total per zi</b></td><td class="nb r">${normH ? hrs(normH).replace(/\.00$/, ".0") : ""}</td><td class="nb r">${normD || ""}</td>${tot
    .map((v, i) => `<td${dayCls(ts.days[i])}>${hrs(v)}</td>`)
    .join("")}<td class="nb r"><b>${hrs(workedH)}</b></td><td class="nb r"><b>${hrs(workedD)}</b></td></tr>`;
  const ul = (xs: string[]) => xs.map((x) => `<div>${esc(x)}</div>`).join("");
  return `<div class="page fmt">
<table class="plain hdr">
<tr><td style="width:24%"></td><td class="u">${esc(orgName)}</td></tr>
<tr><td><b>Cod fiscal</b></td><td class="u r">${esc(idno)}</td></tr>
<tr><td><b><u>TIME SHEET</u></b></td><td></td></tr>
<tr><td><b>Numele, Prenumele angajatului</b></td><td class="u">${esc(person.person_name)}</td></tr>
<tr><td><b>Perioada</b></td><td class="u">Luna, anul ${esc(MONTHS[ts.month - 1].replace(/^./, (c) => c.toUpperCase()))} ${ts.year}${ts.period_kind !== "month" ? ` (${dmy(ts.period_from)} – ${dmy(ts.period_to)})` : ""}</td></tr>
</table>
<table class="ts">${head}${body}${blank}${foot}</table>
<table class="plain sig">
<tr><td style="width:30%"><b>Semnătura angajatului: ${esc(person.person_name)}</b></td><td class="line"></td></tr>
<tr><td><b>Data: ${dmy(ts.doc_date)}</b></td><td class="line"></td></tr>
<tr><td style="padding-top:10px"><b>Aprobat:</b></td><td></td></tr>
<tr><td><b>Nume, Prenume: ${esc(ts.approver_name ?? "")}</b></td><td class="line"></td></tr>
<tr><td><b>Funcția: ${esc(ts.approver_position ?? "")}</b></td><td class="line"></td></tr>
<tr><td><b>Data: ${dmy(ts.doc_date)}</b></td><td class="line"></td></tr>
</table>
<div class="legend"><div><b>Notă - cu titlu de recomandare:</b>${ul(LEGEND_LEFT)}</div><div>${ul(LEGEND_MID)}</div><div>${ul(LEGEND_RIGHT)}</div></div>
<p class="note"><b><u>Notă:</u></b><br><b>Modelul este adaptat situațiilor în care persoana are mai multe implicări simultan/este implicată în două și mai multe proiecte simultan.</b></p>
</div>`;
}

const FMT_CSS = `<style>
.fmt{font-size:9px}.fmt .hdr td{padding:1px 4px;font-size:10px}.fmt .u{border-bottom:1px solid #000}
table.ts{table-layout:fixed;width:100%}table.ts th,table.ts td{border:1px solid #000;padding:1px 2px;font-size:8px;height:13px;overflow:hidden;white-space:nowrap}
table.ts .desc{width:24%;text-align:left;white-space:normal}table.ts .nb{width:3.6%;background:#c6d9f1;white-space:normal}
table.ts th{background:#f2f2f2;font-weight:bold}table.ts .rest{background:#d9d9d9}table.ts tr.tot td{font-weight:bold}
.fmt .sig td{padding:3px 4px;font-size:9px}.fmt .sig .line{border-bottom:1px solid #000;width:18%}
.legend{display:flex;gap:30px;font-size:8px;margin-top:8px}.legend>div{flex:1}.note{font-size:9px;color:#1f4e9c}
</style>`;

export function printTimesheetFmt(ts: Timesheet, orgName: string, idno: string, onlyPerson?: string) {
  const people = byPerson(ts.rows).filter((p) => !onlyPerson || p.person_id === onlyPerson);
  printDoc(`Time sheet ${String(ts.month).padStart(2, "0")}.${ts.year}`, FMT_CSS + people.map((p) => fmtPage(ts, p, orgName, idno)).join(""), true);
}

/** Tabelul de pontaj sumar (ca „Табель” din 1C): toți angajații, zilele pe două rânduri, totalurile pe coduri. */
export function printTimesheet(ts: Timesheet, orgName: string, idno: string) {
  const half = Math.ceil(ts.days.length / 2);
  const parts = [ts.days.slice(0, half), ts.days.slice(half)];
  const pad = (p: unknown[]) => (p.length < half ? "<td></td>" : "");
  const head = parts
    .map(
      (p, i) =>
        `<tr>${i === 0 ? '<th rowspan="2">Nr.</th><th rowspan="2">Numele, prenumele, funcția</th><th rowspan="2">Proiectul / implicarea</th>' : ""}${p
          .map((d) => `<th class="c${d.rest ? " rest" : ""}">${d.day}<br><span class="small">${d.weekday}</span></th>`)
          .join("")}${pad(p).replace("td", "th").replace("td", "th")}${i === 0 ? '<th rowspan="2">Zile<br>lucrate</th><th rowspan="2">Ore<br>lucrate</th><th rowspan="2">Alte zile<br>(cod — zile)</th>' : ""}</tr>`,
    )
    .join("");
  let n = 0;
  const body = ts.rows
    .map((r) => {
      n += 1;
      const other = Object.entries(r.totals.by_code)
        .map(([k, v]) => `${k} — ${v}`)
        .join("<br>");
      return parts
        .map(
          (p, i) =>
            `<tr>${i === 0 ? `<td rowspan="2" class="c">${n}</td><td rowspan="2">${esc(r.person_name)}${r.position ? `<br><span class="small">${esc(r.position)}</span>` : ""}</td><td rowspan="2" class="small">${esc(r.grant_code ?? "—")}${Number(r.share) !== 100 ? ` (${Number(r.share)}%)` : ""}</td>` : ""}${p
              .map((d) => `<td class="c${d.rest ? " rest" : ""}">${esc(cellText(r.cells[d.day - 1]))}</td>`)
              .join("")}${pad(p)}${i === 0 ? `<td rowspan="2" class="c">${r.totals.worked_days}</td><td rowspan="2" class="c">${hrs(r.totals.worked_hours)}</td><td rowspan="2" class="small">${other}</td>` : ""}</tr>`,
        )
        .join("");
    })
    .join("");
  printDoc(
    `Tabel de pontaj ${String(ts.month).padStart(2, "0")}.${ts.year}`,
    `<table class="plain"><tr><td><b>${esc(orgName)}</b><br>Cod fiscal ${esc(idno)}${ts.grant_code ? `<br>Proiectul: ${esc(ts.grant_code)} ${esc(ts.grant_title ?? "")}` : ""}</td><td class="r">Nr. ${esc(ts.doc_number ?? "")} din ${dmy(ts.doc_date)}</td></tr></table>
<h1>TABEL DE EVIDENȚĂ A TIMPULUI DE LUCRU</h1>
<p class="c">pentru ${ts.period_kind === "month" ? `luna ${MONTHS[ts.month - 1]} ${ts.year}` : `perioada ${dmy(ts.period_from)} – ${dmy(ts.period_to)}`}</p>
<table><thead>${head}</thead><tbody>${body}</tbody></table>
<p class="small">Orele lucrate se indică în cifre; ${ts.codes.map((c) => `<b>${esc(c.code)}</b> — ${esc(c.label)}`).join("; ")}.</p>
<div class="sign"><div>Persoana responsabilă de pontaj</div><div>Aprobat: ${esc(ts.approver_name ?? "")}${ts.approver_position ? `, ${esc(ts.approver_position)}` : ""}</div><div>Contabil-șef</div></div>`,
    true,
  );
}

export interface ScheduleMonth {
  name: string;
  year: number;
  month: number;
  week_total: string;
  days: { day: number; weekday: number; hours: string; holiday: boolean }[];
  work_days: number;
  work_hours: string;
}

export function printSchedule(s: ScheduleMonth, orgName: string) {
  const wd = ["Lu", "Ma", "Mi", "Jo", "Vi", "Sâ", "Du"];
  printDoc(
    `Grafic de lucru ${s.name}`,
    `<p><b>${esc(orgName)}</b></p><h1>GRAFICUL DE LUCRU „${esc(s.name)}”</h1><p class="c">${MONTHS[s.month - 1]} ${s.year} · ${hrs(s.week_total)} ore pe săptămână</p>
<table><tr><th>Ziua</th>${s.days.map((d) => `<th class="c${d.weekday >= 5 || d.holiday ? " rest" : ""}">${d.day}<br><span class="small">${wd[d.weekday]}</span></th>`).join("")}<th>Zile</th><th>Ore</th></tr>
<tr><td>Ore</td>${s.days.map((d) => `<td class="c${d.weekday >= 5 || d.holiday ? " rest" : ""}">${Number(d.hours) ? hrs(d.hours) : d.holiday ? "Sn" : ""}</td>`).join("")}<td class="c"><b>${s.work_days}</b></td><td class="c"><b>${hrs(s.work_hours)}</b></td></tr></table>
<div class="sign"><div>Conducătorul</div><div>Am luat cunoștință (angajatul)</div></div>`,
    true,
  );
}

export interface PersonalCard {
  year: number;
  employer: { name: string; idno: string };
  employee: { name: string; idnp: string; hired: string | null; dismissed: string | null };
  claims: { date: string; kind: string; dependents: number }[];
  monthly_exemptions: string[];
  total_exemptions: string;
  rows: {
    month: number;
    date: string;
    income: string;
    income_cum: string;
    months: number;
    exemptions: string;
    cnam_base_cum: string;
    cnam_cum: string;
    taxable_cum: string;
    tax_cum: string;
    tax: string;
  }[];
}

const ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"];

function personalCardHtml(c: PersonalCard): string {
  const line = (label: string, value: string) => `<tr><td style="width:46%">${label}</td><td><b>${esc(value)}</b></td></tr>`;
  const claims = c.claims.length
    ? c.claims.map((x) => `<tr><td>${dmy(x.date)}</td><td>${esc(x.kind)}${x.dependents ? ` (${x.dependents} pers.)` : ""}</td></tr>`).join("")
    : '<tr><td colspan="2" class="muted">—</td></tr>';
  const rows = c.rows
    .map(
      (r) =>
        `<tr><td class="c">${dmy(r.date)}</td><td class="n">${num(r.income)}</td><td class="n">${num(r.income_cum)}</td><td class="c">${r.months}</td><td class="n">${num(r.exemptions, true)}</td><td class="n">${num(r.cnam_base_cum)}</td><td class="n">${num(r.cnam_cum)}</td><td class="n">${num(r.taxable_cum)}</td><td class="n">${num(r.tax_cum)}</td><td class="n">${num(r.tax)}</td></tr>`,
    )
    .join("");
  const last = c.rows[c.rows.length - 1];
  return `<div class="page">
<p class="small r" style="max-width:420px;margin-left:auto">Anexa nr. 8 la Regulamentul cu privire la reținerea impozitului pe venit din salariu și din alte plăți efectuate de către patron în folosul angajatului, precum și din plățile achitate în folosul persoanelor fizice care nu practică activitate de întreprinzător</p>
<h1>FIȘA PERSONALĂ</h1>
<p class="c">de evidență a veniturilor sub formă de salariu și alte plăți, efectuate de către patron în folosul angajatului,<br>pe anul <b>${c.year}</b>, precum și a impozitului pe venit reținut din aceste plăți</p>
<p class="r small">în lei</p>
<h2>1. Date generale privind patronul</h2>
<table>${line("1.1. Denumirea patronului", c.employer.name)}${line("1.2. Codul fiscal al patronului", c.employer.idno)}${line("1.3. Denumirea patronului reorganizat", "")}${line("1.4. Codul fiscal al patronului reorganizat", "")}</table>
<h2>2. Date generale privind angajatul</h2>
<table>${line("2.1. Numele și prenumele", c.employee.name)}${line("2.2. Codul fiscal", c.employee.idnp)}${line("2.3. Domiciliul permanent", "")}${line("2.4. Codul fiscal al soțului (soției)", "")}${line("2.5. Data angajării la serviciu", dmy(c.employee.hired))}${line("2.6. Data concedierii din serviciu", dmy(c.employee.dismissed))}${line("2.7. Data restabilirii la serviciu", "")}</table>
<h2>3. Suma restanței la plățile salariale pentru anul precedent: ____________</h2>
<h2>4. Informația privind suma scutirilor care se acordă conform legislației pentru anul curent</h2>
<table><tr><th style="width:30%">Data prezentării Cererii privind acordarea scutirii</th><th>Scutirea</th></tr>${claims}</table>
<h2>5. Suma scutirilor aferentă fiecărei luni a anului curent</h2>
<table style="table-layout:fixed"><col style="width:22%"><tr><th>Lunile anului fiscal</th>${ROMAN.map((r) => `<th class="c">${r}</th>`).join("")}</tr>
<tr><td>Suma lunară a scutirilor</td>${c.monthly_exemptions.map((v) => `<td class="n">${num(v, true)}</td>`).join("")}</tr></table>
<h2>6. Suma totală a scutirilor pentru anul curent: <b>${num(c.total_exemptions)}</b></h2>
<h2>7. Suma restanței la plățile salariale la finele anului curent: ____________</h2>
<table><thead><tr>
<th rowspan="2">Data efectuării plății în folosul angajatului</th>
<th colspan="2">Suma venitului îndreptat spre achitare sau a plăților efectuate în folosul angajatului</th>
<th rowspan="2">Numărul de luni</th><th rowspan="2">Suma scutirilor</th>
<th rowspan="2">Suma venitului cumulativ de la care se determină primele de asigurare obligatorie de asistență medicală</th>
<th rowspan="2">Prime de asigurare obligatorie de asistență medicală</th>
<th rowspan="2">Venitul impozabil</th><th rowspan="2">Impozitul calculat din venitul impozabil</th>
<th rowspan="2">Impozitul pe venit aferent reținerii / restituirii (+/−)</th></tr>
<tr><th>curentă</th><th>cumulativ de la începutul perioadei fiscale</th></tr>
<tr>${Array.from({ length: 10 }, (_, i) => `<th class="c small">7.${i + 1}</th>`).join("")}</tr></thead>
<tbody>${rows}</tbody>
${last ? `<tfoot><tr><td><b>Total</b></td><td class="n"><b>${num(last.income_cum)}</b></td><td></td><td></td><td class="n"><b>${num(c.total_exemptions)}</b></td><td></td><td class="n"><b>${num(last.cnam_cum)}</b></td><td class="n"><b>${num(last.taxable_cum)}</b></td><td class="n"><b>${num(last.tax_cum)}</b></td><td class="n"><b>${num(last.tax_cum)}</b></td></tr></tfoot>` : ""}
</table>
<div class="sign"><div>Contabil-șef (semnătura)</div><div>Data întocmirii</div></div>
</div>`;
}

export function printPersonalCards(cards: PersonalCard[]) {
  printDoc(cards.length === 1 ? `Fișa personală ${cards[0].employee.name} ${cards[0].year}` : `Fișe personale ${cards[0]?.year ?? ""}`, cards.map(personalCardHtml).join(""));
}

export interface Payslips {
  year: number;
  month: number;
  employer: { name: string; idno: string };
  people: {
    person_name: string;
    lines: { contract: string; position: string | null; income_code: string; period: string; worked_days: number | null; worked_hours: string | null; gross: string; sick_benefit: string }[];
    gross: string;
    cnam: string;
    income_tax: string;
    exemptions: string;
    net: string;
    cnas_employer: string;
    paid: string;
    to_pay: string;
  }[];
}

export function printPayslips(d: Payslips, onlyPerson?: string) {
  const people = onlyPerson ? d.people.filter((p) => p.person_name === onlyPerson) : d.people;
  const slip = (p: Payslips["people"][number]) => `<div style="border:1px dashed #000;padding:8px;margin-bottom:10px;page-break-inside:avoid">
<table class="plain"><tr><td><b>${esc(d.employer.name)}</b></td><td class="r">FLUTURAȘ (calculul salariului) — ${MONTHS[d.month - 1]} ${d.year}</td></tr>
<tr><td colspan="2">Angajat: <b>${esc(p.person_name)}</b></td></tr></table>
<table><tr><th>Calculat</th><th>Contract / funcția</th><th>Perioada</th><th class="c">Zile</th><th class="c">Ore</th><th class="r">Suma</th></tr>
${p.lines
  .map(
    (l) =>
      `<tr><td>Salariu (${esc(l.income_code)})</td><td>${esc(l.contract)}${l.position ? ` — ${esc(l.position)}` : ""}</td><td>${esc(l.period.split(" – ").map(dmy).join(" – "))}</td><td class="c">${l.worked_days ?? ""}</td><td class="c">${esc(String(l.worked_hours ?? "").replace(".", ","))}</td><td class="n">${num(l.gross)}</td></tr>${Number(l.sick_benefit) ? `<tr><td colspan="5">Indemnizație de boală</td><td class="n">${num(l.sick_benefit)}</td></tr>` : ""}`,
  )
  .join("")}
<tr><td colspan="5"><b>Total calculat</b></td><td class="n"><b>${num(p.gross)}</b></td></tr>
<tr><th colspan="6" style="text-align:left">Reținut</th></tr>
<tr><td colspan="5">Prima de asigurare medicală (CNAM)</td><td class="n">${num(p.cnam)}</td></tr>
<tr><td colspan="5">Impozit pe venit (scutiri acordate: ${num(p.exemptions)})</td><td class="n">${num(p.income_tax)}</td></tr>
<tr><td colspan="5"><b>Total reținut</b></td><td class="n"><b>${num(Number(p.cnam) + Number(p.income_tax))}</b></td></tr>
<tr><td colspan="5"><b>Net de plată</b></td><td class="n"><b>${num(p.net)}</b></td></tr>
<tr><td colspan="5">Plătit</td><td class="n">${num(p.paid, true)}</td></tr>
<tr><td colspan="5"><b>Datoria la sfârșitul lunii</b></td><td class="n"><b>${num(p.to_pay)}</b></td></tr>
</table><p class="small muted">Contribuția CNAS a angajatorului (nu se reține din salariu): ${num(p.cnas_employer)}</p></div>`;
  printDoc(`Fluturași ${String(d.month).padStart(2, "0")}.${d.year}`, people.map(slip).join(""));
}

export interface Borderou {
  org_name: string;
  idno: string;
  year: number;
  month: number;
  title: string;
  period: string;
  rows: { name: string; cas: string; gross: string; cnam: string; exemption: string; tax: string; net: string }[];
  totals: Record<string, string>;
}

/** Borderoul de calcul în forma folosită de organizație: Salariu total · CAS 24% · brut · CNAM 9% · impozit 12% · net. */
export function printBorderou(d: Borderou, signers: { chief?: string; director?: string } = {}) {
  const tot = (r: { cas: string; gross: string }) => Number(r.cas) + Number(r.gross);
  const body = d.rows
    .map((r, i) => `<tr><td class="c">${i + 1}</td><td><i>${esc(r.name)}</i></td><td class="n">${num(tot(r))}</td><td class="n">${num(r.cas)}</td><td class="n">${num(r.gross)}</td><td class="n">${num(r.cnam)}</td><td class="n">${num(r.tax)}</td><td class="n">${num(r.net)}</td></tr>`)
    .join("");
  printDoc(
    d.title,
    `<style>.bd td,.bd th{font-size:11px;padding:4px 6px}.bd th{background:#fff;font-weight:normal}</style>
<table class="plain" style="width:50%"><tr><td class="small" style="width:40%"><b>Denumirea organizației</b></td><td style="border-bottom:1px solid #000">${esc(d.org_name)}</td></tr>
<tr><td class="small"><b>Cod fiscal</b></td><td style="border-bottom:1px solid #000">${esc(d.idno)}</td></tr></table>
<h1 style="margin-top:18px">${esc(d.title)}</h1><p class="c">${esc(d.period)}</p>
<table class="bd" style="width:80%;margin:0 auto"><thead><tr><th rowspan="2">Nr.</th><th rowspan="2" style="width:22%">Nume, prenume</th><th rowspan="2">Salariu total</th><th>Contribuții de asigurări sociale obligatorii</th><th rowspan="2">Salariu brut</th><th>Prime de asig. oblig. de asist. med achitate de angajat</th><th>Impozit pe venit din salariu</th><th rowspan="2">Salariul net spre plata</th></tr>
<tr><th class="c">24%</th><th class="c">9%</th><th class="c">12%</th></tr></thead>
<tbody>${body}</tbody><tfoot><tr><td></td><td><b>TOTAL:</b></td><td class="n"><b>${num(d.totals.total)}</b></td><td class="n"><b>${num(d.totals.cas)}</b></td><td class="n"><b>${num(d.totals.gross)}</b></td><td class="n"><b>${num(d.totals.cnam)}</b></td><td class="n"><b>${num(d.totals.tax)}</b></td><td class="n"><b>${num(d.totals.net)}</b></td></tr></tfoot></table>
<table class="plain" style="width:45%;margin-top:26px"><tr><td style="width:40%">Contabil-șef</td><td style="border-bottom:1px solid #000">${esc(signers.chief ?? "")}</td></tr>
<tr><td style="padding-top:14px">Director executiv</td><td style="border-bottom:1px solid #000">${esc(signers.director ?? "")}</td><td style="width:20%;padding-left:12px">L.Ș.</td></tr></table>`,
    true,
  );
}
export interface Statement {
  year: number;
  month: number;
  rows: { person_name: string; department: string; gross: string; cnam: string; income_tax: string; net: string; cnas_employer: string; paid: string; balance: string }[];
  totals: Record<string, string>;
}

export function printStatement(s: Statement, orgName: string, idno: string) {
  const cols: [string, string][] = [
    ["gross", "Calculat (brut)"],
    ["cnam", "CNAM reținut"],
    ["income_tax", "Impozit pe venit"],
    ["net", "Net de plată"],
    ["paid", "Plătit"],
    ["balance", "Datorie"],
    ["cnas_employer", "CNAS angajator"],
  ];
  const body = s.rows
    .map((r, i) => `<tr><td class="c">${i + 1}</td><td>${esc(r.person_name)}</td><td>${esc(r.department)}</td>${cols.map(([k]) => `<td class="n">${num((r as unknown as Record<string, string>)[k])}</td>`).join("")}<td style="width:90px"></td></tr>`)
    .join("");
  printDoc(
    `Stat de plată ${String(s.month).padStart(2, "0")}.${s.year}`,
    `<table class="plain"><tr><td><b>${esc(orgName)}</b><br>IDNO ${esc(idno)}</td></tr></table>
<h1>STAT DE PLATĂ (BORDEROU DE CALCUL) A SALARIULUI</h1><p class="c">pentru luna ${MONTHS[s.month - 1]} ${s.year}</p>
<table><thead><tr><th>Nr.</th><th>Numele, prenumele</th><th>Subdiviziunea</th>${cols.map(([, l]) => `<th>${l}</th>`).join("")}<th>Semnătura</th></tr></thead>
<tbody>${body}</tbody><tfoot><tr><td></td><td colspan="2"><b>Total</b></td>${cols.map(([k]) => `<td class="n"><b>${num(s.totals[k])}</b></td>`).join("")}<td></td></tr></tfoot></table>
<div class="sign"><div>Conducătorul</div><div>Contabil-șef</div><div>Casier / a plătit</div></div>`,
    true,
  );
}

export interface ContractPrint {
  kind: "order" | "addendum";
  number: string | null;
  date: string;
  person: string;
  position: string | null;
  start: string;
  end: string | null;
  gross: string;
  rate: string;
  schedule: string;
  parent: string | null;
  funding: { grant: string; share: string }[];
  exemptionsHere: boolean;
}

/** Ordinul de angajare / acordul adițional la CIM, din datele contractului (de semnat). */
export function printContract(c: ContractPrint, orgName: string, idno: string) {
  const title = c.kind === "addendum" ? `ACORD ADIȚIONAL nr. ${esc(c.number ?? "___")}` : `ORDIN nr. ${esc(c.number ?? "___")}-p`;
  const sub = c.kind === "addendum" ? `la contractul individual de muncă ${esc(c.parent ?? "")}` : "privind angajarea în muncă";
  const terms: [string, string][] = [
    ["Salariatul", c.person],
    ["Funcția", c.position ?? ""],
    ["Perioada", `de la ${dmy(c.start)} ${c.end ? `până la ${dmy(c.end)}` : "pe durată nedeterminată"}`],
    ["Regimul de muncă", c.schedule],
    ["Norma", `${String(Number(c.rate)).replace(".", ",")} din norma întreagă`],
    ["Salariul de funcție lunar (brut)", `${num(c.gross)} lei`],
    ["Sursa de finanțare", c.funding.map((f) => `${f.grant} — ${Number(f.share)}%`).join("; ") || "activitatea statutară"],
  ];
  if (c.kind === "addendum") terms.push(["Forma", "cumul intern (la același angajator)" + (c.exemptionsHere ? "; scutirile la impozitul pe venit se acordă la acest acord" : "")]);
  printDoc(
    `${c.kind === "addendum" ? "Acord adițional" : "Ordin de angajare"} ${c.person}`,
    `<p><b>${esc(orgName)}</b><br>Cod fiscal ${esc(idno)}</p><h1>${title}</h1><p class="c">${sub}<br>din ${dmy(c.date)}</p>
<table>${terms.map(([k, v]) => `<tr><td style="width:35%"><b>${esc(k)}</b></td><td>${esc(v)}</td></tr>`).join("")}</table>
<div class="sign"><div>Angajatorul (conducătorul)<br><br>L.Ș.</div><div>Salariatul: ${esc(c.person)}<br><br>Am luat cunoștință, data ______</div></div>`,
  );
}
