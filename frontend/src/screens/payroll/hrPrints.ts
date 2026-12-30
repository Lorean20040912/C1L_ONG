import { MONTHS, esc, printDoc } from "../../lib/printForm";

// Ordinele de personal în forma din 1C („Печать кадровых приказов”, varianta română): T-1, T-5, T-6, T-8.

interface Money {
  amount: string;
  lei: string;
  bani: string;
}
interface Job {
  department: string;
  position: string;
  salary: Money;
  contract_number: string;
  contract_date: string | null;
  end_date?: string | null;
  parent_number?: string | null;
}
interface Head {
  org_name: string;
  idno: string;
  director_name: string;
  director_position: string;
  number: string;
  doc_date: string;
  person: string;
  tab_number: string;
}
export type HireOrder = Head &
  Job & {
    form: "T-1";
    start_date: string;
    conditions: string;
    allowance: string;
    probation_months: string;
  };
export type TransferOrder = Head & {
  form: "T-5";
  start_date: string;
  kind_label: string;
  old: Job;
  new: Job;
  salary: Money;
  allowance: string;
  reason: string;
};
export type DismissalOrder = Head &
  Job & {
    form: "T-8";
    dismissal_date: string;
    unused_leave_days: string;
    reason: string;
  };
interface Leave {
  label: string;
  days: number;
  from: string;
  to: string;
}
export type LeaveOrder = Head &
  Job & {
    form: "T-6";
    work_from: string;
    work_to: string;
    main: Leave | null;
    extra: Leave | null;
    total: Leave;
    reason: string;
  };
export type HrPrint = HireOrder | TransferOrder | DismissalOrder | LeaveOrder;

/** „10 martie 2026” (ca formatul românesc al machetei 1C). */
const long = (s: string | null | undefined) => {
  if (!s) return "";
  const [y, m, d] = s.split("-");
  return `${d} ${MONTHS[Number(m) - 1]} ${y}`;
};
const dd = (s: string | null | undefined) =>
  s ? s.split("-").reverse().join(".") : "";
/** „”10” martie 2026” — ca în machetă: ziua între ghilimele, luna și anul după. */
const quoted = (s: string | null | undefined) => {
  if (!s) return "”____” _____________ 20___";
  const [y, m, d] = s.split("-");
  return `”${d}” ${MONTHS[Number(m) - 1]} ${y}`;
};

/** Câmp completat, subliniat, cu explicația mică dedesubt (ca în formularele unificate). */
const field = (value: string, caption: string, style = "") =>
  `<div class="fld" style="${style}"><div class="v">${esc(value) || "&nbsp;"}</div><div class="cap">${esc(caption)}</div></div>`;

const CSS = `<style>
.hr{font-family:Verdana,Arial,sans-serif;font-size:11px;max-width:760px;margin:0 auto}.hr table{width:auto;border-collapse:collapse}.hr .hsign .fld{border:0}
.hr .top{display:flex;justify-content:space-between;align-items:flex-end;margin-bottom:6px}
.hr .org{flex:1;margin-right:20px}.hr .org .v{font-weight:bold}
.hr .codes td{border:1px solid #000;padding:2px 8px;text-align:center;font-size:10px}
.hr .docno{display:flex;justify-content:flex-end;margin:14px 0 4px}
.hr .docno table td{border:1px solid #000;padding:3px 10px;text-align:center;font-size:10px}
.hr .docno table tr:last-child td{font-weight:bold;font-size:12px}
.hr h2{text-align:center;font-size:14px;margin:6px 0 0}.hr .sub{text-align:center;margin:0 0 12px}
.hr .fld{margin:6px 0}.hr .fld .v{border-bottom:1px solid #000;min-height:16px;padding:0 4px;text-align:center;font-weight:bold}
.hr .fld .cap{font-size:8px;text-align:center;color:#333}
.hr .row{display:flex;gap:10px;align-items:flex-end}.hr .row>.lbl{white-space:nowrap;padding-bottom:12px}
.hr .grid2 td{border:1px solid #000;padding:2px 8px;text-align:center;font-size:10px}
.hr .money .v{text-align:left}
.hr .hsign{display:flex;gap:12px;margin-top:22px;align-items:flex-end}.hr .hsign>.lbl{white-space:nowrap;padding-bottom:12px;font-weight:bold}
.hr .hsign .fld{flex:1}.hr p{margin:6px 0}
</style>`;

function header(d: Head, title: string, sub: string) {
  return `<div class="top"><div class="org">${field(d.org_name, "denumirea organizației")}</div>
<table class="codes"><tr><td>Cod fiscal</td></tr><tr><td><b>${esc(d.idno)}</b></td></tr></table></div>
<div class="docno"><table><tr><td>Numărul<br>documentului</td><td>Data întocmirii</td></tr><tr><td>${esc(d.number)}</td><td>${dd(d.doc_date)}</td></tr></table></div>
<h2>${title}</h2><p class="sub">(dispoziție)<br>${sub}</p>`;
}

function personRow(d: Head) {
  return `<div class="row"><div style="flex:1">${field(d.person, "numele, prenumele, patronimicul")}</div>
<table class="grid2" style="margin-bottom:12px"><tr><td>Numărul tabelar</td></tr><tr><td style="height:16px">${esc(d.tab_number)}</td></tr></table></div>`;
}

function footer(d: Head) {
  return `<div class="hsign"><div class="lbl">Conducătorul organizaţiei</div>${field(d.director_position, "funcţia")}${field("", "semnătura personală")}${field(d.director_name, "descifrarea semnăturii")}</div>
<div class="hsign"><div class="lbl">Cu ordinul (dispoziția)<br>angajatul a făcut cunoștință</div>${field("", "semnătura personală")}${field(quoted(null), "")}</div>`;
}

const salary = (
  m: Money,
  allowance: string,
  label = "cu rata tarifară (salariu)",
) =>
  `<div class="row money"><div class="lbl">${label}</div><div style="flex:1">${field(`${m.lei} lei ${m.bani} bani`, "cu cifre")}</div></div>
<div class="row money"><div class="lbl">adaos</div><div style="flex:1">${field(allowance, "")}</div></div>`;

function t1(d: HireOrder) {
  return `${header(d, "ORDIN", "privind angajarea salariatului la muncă")}
<div class="row"><div class="lbl"><b>Încadrare</b></div><div style="flex:1"></div>
<table class="grid2"><tr><td></td><td>Data</td></tr><tr><td>cu</td><td>${dd(d.start_date)}</td></tr><tr><td>până la</td><td>${dd(d.end_date ?? null)}</td></tr></table></div>
${personRow(d)}
<div class="row"><div class="lbl">la</div><div style="flex:1">${field(d.department, "subdiviziune structurală")}</div></div>
${field(d.position, "funcția (specialitatea, profesia), grad, clasa (categoria) de calificare")}
${field(d.conditions + (d.parent_number ? `; acord adițional la contractul individual de muncă ${d.parent_number}` : ""), "condiții de angajare la muncă, natura lucrului")}
${salary(d.salary, d.allowance)}
<div class="row"><div class="lbl">cu perioada de probă</div><div style="width:80px">${field(d.probation_months, "")}</div><div class="lbl">lună (luni)</div></div>
<div class="row"><div class="lbl"><b>Motiv:</b> Contractul de muncă de la</div><div style="flex:1">${field(quoted(d.contract_date), "")}</div><div class="lbl">Nr.</div><div style="width:120px">${field(d.contract_number, "")}</div></div>
${footer(d)}`;
}

function t5(d: TransferOrder) {
  return `${header(d, "ORDINUL", "privind transferarea angajatului la un alt lucru")}
<div class="row"><div class="lbl"><b>Transfer la un alt loc de muncă</b></div><div style="flex:1"></div>
<table class="grid2"><tr><td></td><td>Data</td></tr><tr><td>cu</td><td>${dd(d.start_date)}</td></tr></table></div>
${personRow(d)}
${field(d.kind_label, "tipul de transfer (permanent, temporar)")}
<div class="row"><div class="lbl">Fostul loc de muncă</div><div style="flex:1">${field(d.old.department, "subdiviziune structurală")}</div></div>
${field(d.old.position, "funcția (specialitatea, profesia), grad, clasa (categoria) de calificare")}
${field(d.reason, "motivul transferului")}
<div class="row"><div class="lbl">Un loc de muncă nou</div><div style="flex:1">${field(d.new.department, "subdiviziune structurală")}</div></div>
${field(d.new.position, "funcția (specialitatea, profesia), grad, clasa (categoria) de calificare")}
${salary(d.salary, d.allowance, "rata tarifară (salariu)")}
<div class="row"><div class="lbl"><b>Motiv:</b></div><div style="flex:1">${field("", "cerere, certificat medical și etc.")}</div></div>
<div class="row"><div class="lbl">Modificarea la contractul de muncă din</div><div style="flex:1">${field(quoted(d.old.contract_date), "")}</div><div class="lbl">Nr.</div><div style="width:120px">${field(d.old.contract_number, "")}</div></div>
${footer(d)}`;
}

function t8(d: DismissalOrder) {
  return `${header(d, "ORDINUL", "privind încetarea (desfacerea) contractului de muncă cu angajatul")}
<div class="row"><div class="lbl"><b>De a rezilia contractul de muncă de la</b></div><div style="flex:1">${field(quoted(d.contract_date), "")}</div><div class="lbl">nr.</div><div style="width:110px">${field(d.contract_number, "")}</div></div>
<div class="row"><div class="lbl"><b>concediere</b></div><div style="flex:1">${field(quoted(d.dismissal_date), "(ștergeți ce este inutil)")}</div></div>
${personRow(d)}
${field(d.department, "subdiviziune structurală")}
${field(d.position, "funcția (specialitatea, profesia), grad, clasa (categoria) de calificare")}
<div class="row"><div class="lbl">1.</div><div style="flex:1">${field(d.reason, "motiv de încetare (reziliere) a contractului de muncă (concediere), articolul CM RM")}</div></div>
<p>2. Soldul concediului neutilizat constituie <b>${esc(d.unused_leave_days)}</b> zile.</p>
<p>3. Calculul salariului va fi efectuat de către serviciul contabil în conformitate cu legislația în vigoare.</p>
<p>4. Ordinul dat se aduce la cunoștință persoanei cointeresate.</p>
<div class="row"><div class="lbl"><b>Motiv (document,<br>număr, data):</b></div><div style="flex:1">${field("", "cererea angajatului, nota de serviciu, certificat medical și etc.")}</div></div>
${footer(d)}`;
}

function t6(d: LeaveOrder) {
  const line = (l: Leave | null, label: string) =>
    `<div class="row"><div class="lbl">pe</div><div style="width:60px">${field(l ? String(l.days) : "", "")}</div><div class="lbl">zile calendaristice cu</div><div style="flex:1">${field(l ? quoted(l.from) : "", "")}</div><div class="lbl">până la</div><div style="flex:1">${field(l ? quoted(l.to) : "", "")}</div></div>${label}`;
  return `${header(d, "ORDINUL", "de acordare a concediului")}
<p><b>Pentru a oferi o concediu</b></p>
${personRow(d)}
${field(d.department, "subdiviziune structurală")}
${field(d.position, "funcția (specialitatea, profesia)")}
<div class="row"><div class="lbl">pentru perioada de muncă din</div><div style="flex:1">${field(long(d.work_from), "")}</div><div class="lbl">până la</div><div style="flex:1">${field(long(d.work_to), "")}</div></div>
<p><b>A.</b> ${esc(d.main?.label ?? "Concediu de odihnă anual plătit")}</p>${line(d.main, "")}
<p>și (sau)</p>
<div class="row"><div class="lbl"><b>B.</b></div><div style="flex:1">${field(d.extra?.label ?? "", "Concediu anual adaugator platit, de studii, fara pastrarea salariului si altele (specificatii)")}</div></div>${line(d.extra, "")}
<p><b>V. Total concediu pe</b></p>${line(d.total, "")}
<div class="row"><div class="lbl"><b>Motiv:</b></div><div style="flex:1">${field(d.reason, "")}</div></div>
${footer(d)}`;
}

const TITLES = {
  "T-1": "Ordin de angajare",
  "T-5": "Ordin de transferare",
  "T-6": "Ordin de acordare a concediului",
  "T-8": "Ordin de concediere",
};

export function printHrOrder(d: HrPrint) {
  const body =
    d.form === "T-1"
      ? t1(d)
      : d.form === "T-5"
        ? t5(d)
        : d.form === "T-8"
          ? t8(d)
          : t6(d);
  printDoc(
    `${TITLES[d.form]} ${d.number} ${d.person}`,
    `${CSS}<div class="hr">${body}</div>`,
  );
}

export interface AverageNote {
  org_name: string;
  idno: string;
  kind: "vacation" | "sick";
  number: string;
  doc_date: string;
  person: string;
  period_from: string;
  period_to: string;
  days: number;
  holidays_in: number;
  paid_days: number;
  months: {
    year: number;
    month: number;
    worked: string;
    norm: string;
    calendar: number;
    holidays: number;
    gross: string;
  }[];
  source: string;
  base_total: string;
  base_days: string;
  avg_daily: string;
  percent: string;
  amount: string;
  employer_amount: string;
  cnas_amount: string;
  contract_gross: string;
  chief_accountant: string;
  split_1c?: { avg: string; total: string } | null;
}

const n2 = (v: string | number) =>
  Number(v).toLocaleString("ro-MD", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });

/** „Calculul salariului mediu” (1C: Расчет среднего заработка, varianta română) la concediu și foaia de boală. */
export function printAverageNote(d: AverageNote) {
  const sick = d.kind === "sick";
  const tot = d.months.reduce(
    (s, m) => ({
      worked: s.worked + Number(m.worked),
      norm: s.norm + Number(m.norm),
      cal: s.cal + m.calendar,
      hol: s.hol + m.holidays,
      gross: s.gross + Number(m.gross),
    }),
    { worked: 0, norm: 0, cal: 0, hol: 0, gross: 0 },
  );
  const rows = d.months
    .map(
      (m) =>
        `<tr><td>${MONTHS[m.month - 1]} ${m.year}</td><td class="n">${m.worked}</td><td class="n">${m.norm}</td><td class="n">${m.calendar}</td><td class="n">${m.holidays}</td><td class="n">${n2(m.gross)}</td></tr>`,
    )
    .join("");
  const perWork = tot.worked ? tot.gross / tot.worked : 0;
  const formula =
    d.source === "contract"
      ? `<p>Fără venituri calculate în ultimele 12 luni: salariul din contract ${n2(d.contract_gross)} / ${d.base_days} zile calendaristice (fără sărbători) = <b>${n2(d.avg_daily)}</b></p>`
      : `<p>Salariul mediu p/u o zi de lucru: (Salariu calculat) / (zile lucrate) = ${n2(tot.gross)} / ${tot.worked} = <b>${n2(perWork)}</b></p>
<p>Salariu mediu p/u o zi calendaristică: (Salariu mediu p/u o zi de lucru) × (zile conform grafic) / (zile calendaristice − zile de sărbătoare) = ${n2(perWork)} × ${tot.norm} / (${tot.cal} − ${tot.hol}) = <b>${n2(d.avg_daily)}</b></p>`;
  const result = sick
    ? `<p>Procentul indemnizației (după stagiul de cotizare): <b>${d.percent}%</b>; indemnizația zilnică = ${n2(d.avg_daily)} × ${d.percent}% = <b>${n2((Number(d.avg_daily) * Number(d.percent)) / 100)}</b></p>
<p>Durata: <b>${d.days}</b> zile calendaristice. <b>Suma calculată: ${n2(d.amount)}</b> lei, din care angajatorul ${n2(d.employer_amount)}, CNAS ${n2(d.cnas_amount)}.</p>`
    : `<p>Numărul zilelor de sărbătoare în perioada de concediu: <b>${d.holidays_in}</b></p><p>Durata concediului: <b>${d.paid_days}</b> zile</p>
${
  d.split_1c
    ? `<p>Concediul calculat în 1C: ${n2(d.split_1c.avg)} × ${d.paid_days} = ${n2(d.split_1c.total)} lei, împărțit pe locurile de muncă după venitul fiecăruia; <b>partea acestui loc de muncă: ${n2(d.amount)}</b> lei</p>`
    : `<p><b>Suma calculată: ${n2(d.amount)}</b> lei = (Salariu mediu p/u 1 zi calendaristică) × (Zile) = ${n2(d.avg_daily)} × ${d.paid_days}</p>`
}`;
  printDoc(
    `Calculul salariului mediu ${d.person}`,
    `<table class="plain"><tr><td style="width:22%"><b>Întreprinderea:</b></td><td>${esc(d.org_name)}</td></tr><tr><td><b>Codul fiscal:</b></td><td>${esc(d.idno)}</td></tr></table>
<h1>${sick ? "Calcularea indemnizației pentru incapacitate temporară de muncă" : "Calcularea concediului de odihnă"}</h1>
<p class="c">colaborator <b>${esc(d.person)}</b><br>de la ${long(d.doc_date)}${d.number ? `, nr. ${esc(d.number)}` : ""}<br>Perioada: ${long(d.period_from)} - ${long(d.period_to)}</p>
<table><thead><tr><th>Perioada</th><th>Zile lucrate</th><th>Zile conform grafic</th><th>Zile calendaristice</th><th>Zilele de sărbătoare</th><th>Salariu calculat</th></tr></thead>
<tbody>${rows || `<tr><td colspan="6" class="c muted">fără venituri calculate în ultimele 12 luni</td></tr>`}</tbody>
<tfoot><tr><td><b>Total</b></td><td class="n"><b>${tot.worked}</b></td><td class="n"><b>${tot.norm}</b></td><td class="n"><b>${tot.cal}</b></td><td class="n"><b>${tot.hol}</b></td><td class="n"><b>${n2(tot.gross)}</b></td></tr></tfoot></table>
${formula}${result}
<p style="margin-top:30px">Contabil /______________/ ${esc(d.chief_accountant)}</p>`,
  );
}

interface OrgHead {
  org_name: string;
  idno: string;
  director_name: string;
  director_position: string;
  number: string;
  doc_date: string;
}
export type MaterialAidOrder = OrgHead & {
  person: string;
  tab_number: string;
  department: string;
  position: string;
  amount: string;
  amount_words: string;
  reason: string;
};
export type BonusOrder = OrgHead & {
  motive: string;
  kind_label: string;
  rows: {
    person: string;
    tab_number: string;
    department: string;
    position: string;
    amount: string;
  }[];
  total: string;
  reason: string;
};

const lei = (v: string) =>
  Number(v).toLocaleString("ro-MD", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });

/** „Ordinul privind plata ajutorului material” (1C: ПриказОВыплатеМатериальнойПомощи, varianta română). */
export function printMaterialAid(d: MaterialAidOrder) {
  const who = [d.department, d.position].filter(Boolean).join(" / ");
  printDoc(
    `Ordin ajutor material ${d.person}`,
    `${CSS}<div class="hr"><p style="text-align:center;font-weight:bold">${esc(d.org_name)}<br><span style="font-weight:normal">Cod fiscal ${esc(d.idno)}</span></p>
<h2 style="margin-top:20px">ORDINUL</h2><p class="sub">Nr ${esc(d.number)} ${long(d.doc_date)}<br><b>privind plata ajutorului material</b></p>
<p style="margin-top:18px;line-height:1.7">De a achita ajutorul material de singură dată <b>${esc(d.person)}</b>${d.tab_number ? ` (nr. tabelar ${esc(d.tab_number)})` : ""}${who ? ` (${esc(who)})` : ""} în suma de <b>${lei(d.amount)}</b> lei (${esc(d.amount_words)}).</p>
<p>Bază: ${esc(d.reason) || "______________________________"}</p>
${footer({ ...d, person: d.person, tab_number: d.tab_number })}</div>`,
  );
}

/** „Ordinul privind stimulentele angajaților” (T-11a): toți angajații premiați prin același ordin. */
export function printBonusOrder(d: BonusOrder) {
  const rows = d.rows
    .map(
      (r) =>
        `<tr><td>${esc(r.person)}</td><td class="c">${esc(r.tab_number)}</td><td>${esc(r.department)}</td><td>${esc(r.position)}</td><td class="n">${lei(r.amount)}</td><td></td></tr>`,
    )
    .join("");
  printDoc(
    `Ordin privind stimulentele ${d.number}`,
    `${CSS}<style>.hr .t11 td,.hr .t11 th{border:1px solid #000;padding:3px 5px;font-size:10px}.hr .t11{width:100%}.hr .t11 th{font-weight:normal}.hr .t11 .n{text-align:right}.hr .t11 .c{text-align:center}</style>
<div class="hr">${header(d as unknown as Head, "ORDINUL", "privind stimulentele angajaților")}
${field(d.motive, "motiv de stimulare")}
${field(d.kind_label, "tip de recompensă (recunoștință, cadou valoros, primă etc. - specificați)")}
<table class="t11"><thead><tr><th>Numele, prenumele, patronimicul</th><th>Numărul tabelar</th><th>Subdiviziune structurală</th><th>Funcția (specialitatea, profesia)</th><th>Suma, lei</th><th>Angajatul a făcut cunoștința cu ordinul (dispoziția).<br>Semnătura personală a angajatului.</th></tr>
<tr>${[1, 2, 3, 4, 5, 6].map((i) => `<th class="c">${i}</th>`).join("")}</tr></thead><tbody>${rows}</tbody>
<tfoot><tr><td colspan="4"><b>Total</b></td><td class="n"><b>${lei(d.total)}</b></td><td></td></tr></tfoot></table>
<div class="row"><div class="lbl"><b>Motiv:</b></div><div style="flex:1">${field(d.reason, "")}</div></div>
<div class="hsign"><div class="lbl">Conducătorul organizaţiei</div>${field(d.director_position, "funcţia")}${field("", "semnătura personală")}${field(d.director_name, "descifrarea semnăturii")}</div></div>`,
    true,
  );
}
