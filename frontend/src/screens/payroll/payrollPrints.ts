// Formularele tipărite de salarii, după machetele din 1C: pontajul lunii, Fișa personală (Anexa nr. 8),
// fluturașii (расчетный листок) și statul de plată (расчетная ведомость).
import { MONTHS, dmy, esc, num, printDoc } from "../../lib/printForm";

export interface TsCell {
  c: string;
  h: string | null;
}
export interface TsRow {
  contract_id: string;
  person_name: string;
  contract_number: string | null;
  position: string | null;
  hours_per_day: string;
  cells: TsCell[];
  totals: { worked_days: number; worked_hours: string; by_code: Record<string, number> };
}
export interface Timesheet {
  year: number;
  month: number;
  exists: boolean;
  doc_number: string | null;
  doc_date: string;
  status: string;
  days: { day: number; weekday: string; rest: boolean; holiday: string | null }[];
  codes: { code: string; label: string; work: boolean }[];
  rows: TsRow[];
}

const cellText = (x: TsCell) => (x.c ? `${x.c}${x.h ? " " + String(x.h).replace(".", ",") : ""}` : "");

export function totalsText(t: TsRow["totals"]): string {
  const parts = Object.entries(t.by_code).map(([k, v]) => `${k} ${v} z.`);
  return `${parts.join(", ")}${Number(t.worked_hours) ? ` · ${String(t.worked_hours).replace(".", ",")} ore` : ""}`;
}

export function printTimesheet(ts: Timesheet, orgName: string, idno: string) {
  const half = Math.ceil(ts.days.length / 2);
  const parts = [ts.days.slice(0, half), ts.days.slice(half)];
  const head = parts
    .map(
      (p, i) =>
        `<tr>${i === 0 ? '<th rowspan="2">Nr.</th><th rowspan="2">Numele, prenumele<br>funcția</th><th rowspan="2">Tabel nr.<br>(contract)</th>' : ""}${p
          .map((d) => `<th class="c${d.rest ? " rest" : ""}">${d.day}<br><span class="small">${d.weekday}</span></th>`)
          .join("")}${i === 0 ? '<th rowspan="2">Zile<br>lucrate</th><th rowspan="2">Ore<br>lucrate</th><th rowspan="2">Absențe<br>(cod — zile)</th>' : ""}</tr>`,
    )
    .join("");
  const body = ts.rows
    .map((r, n) => {
      const abs = Object.entries(r.totals.by_code)
        .filter(([k]) => !ts.codes.find((c) => c.code === k)?.work)
        .map(([k, v]) => `${k} — ${v}`)
        .join("<br>");
      return parts
        .map(
          (p, i) =>
            `<tr>${i === 0 ? `<td rowspan="2" class="c">${n + 1}</td><td rowspan="2">${esc(r.person_name)}${r.position ? `<br><span class="small">${esc(r.position)}</span>` : ""}</td><td rowspan="2">${esc(r.contract_number ?? "")}</td>` : ""}${p
              .map((d) => `<td class="c${d.rest ? " rest" : ""}">${esc(cellText(r.cells[d.day - 1]))}</td>`)
              .join("")}${i === 0 ? `<td rowspan="2" class="c">${r.totals.worked_days}</td><td rowspan="2" class="c">${esc(String(r.totals.worked_hours).replace(".", ","))}</td><td rowspan="2">${abs}</td>` : ""}</tr>`,
        )
        .join("");
    })
    .join("");
  const legend = ts.codes.map((c) => `<b>${esc(c.code)}</b> — ${esc(c.label)}`).join("; ");
  printDoc(
    `Pontaj ${String(ts.month).padStart(2, "0")}.${ts.year}`,
    `<table class="plain"><tr><td><b>${esc(orgName)}</b><br>IDNO ${esc(idno)}</td><td class="r">Nr. ${esc(ts.doc_number ?? "")} din ${dmy(ts.doc_date)}</td></tr></table>
<h1>TABEL DE EVIDENȚĂ A TIMPULUI DE LUCRU</h1>
<p class="c">pentru luna ${MONTHS[ts.month - 1]} ${ts.year}</p>
<table><thead>${head}</thead><tbody>${body}</tbody></table>
<p class="small">${legend}</p>
<div class="sign"><div>Persoana responsabilă de pontaj</div><div>Conducătorul subdiviziunii</div><div>Contabil-șef</div></div>`,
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
