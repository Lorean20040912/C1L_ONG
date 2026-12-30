import { useCallback, useEffect, useState } from "react";
import { api, apiDownload, downloadFile } from "../../api/client";
import {
  ContractPicker,
  useContractChoices,
  whereOf,
} from "../../components/ContractPicker";
import { day, money, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { Messages } from "../admin/Messages";
import {
  printAverageNote,
  printBonusOrder,
  printHrOrder,
  printMaterialAid,
  type AverageNote,
  type BonusOrder,
  type HrPrint,
  type MaterialAidOrder,
} from "../payroll/hrPrints";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";

interface Person {
  id: string;
  full_name: string;
}
interface ContractRow {
  id: string;
  person_id: string;
  person_name: string;
  type: string;
  number: string | null;
  end_date: string | null;
}

function usePeople(base: string) {
  const [people, setPeople] = useState<Person[]>([]);
  const [contracts, setContracts] = useState<ContractRow[]>([]);
  useEffect(() => {
    api<Person[]>(`${base}/persons`)
      .then(setPeople)
      .catch(() => undefined);
    api<ContractRow[]>(`${base}/contracts`)
      .then(setContracts)
      .catch(() => undefined);
  }, [base]);
  return { people, contracts: contracts.filter((c) => c.type === "cim") };
}

const PERSON_SELECT = (
  id: string,
  value: string,
  set: (v: string) => void,
  people: Person[],
) => (
  <select id={id} value={value} onChange={(e) => set(e.target.value)}>
    <option value="">— alegeți —</option>
    {people.map((p) => (
      <option key={p.id} value={p.id}>
        {p.full_name}
      </option>
    ))}
  </select>
);

/** 9.2 Parametrii de contabilizare a salariului. */
export function SalaryParams() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}`;
  const { people } = usePeople(base);
  const [rows, setRows] = useState<
    {
      id: string;
      scope: string;
      ref_key: string;
      valid_from: string;
      expense_account: string;
      method: string;
    }[]
  >([]);
  const [f, setF] = useState({
    scope: "organization",
    ref_key: "",
    valid_from: today(),
    expense_account: "713",
  });
  const [depts, setDepts] = useState<{ id: string; name: string }[]>([]);
  const { busy, error, info, run } = useAction();
  const load = useCallback(
    async () => setRows(await api(`${base}/l5/accounting-params`)),
    [base],
  );
  useEffect(() => {
    load().catch(() => undefined);
    api<{ id: string; name: string }[]>(`${base}/departments`)
      .then(setDepts)
      .catch(() => undefined);
  }, [load, base]);
  const keyLabel = (scope: string, key: string) =>
    !key
      ? "—"
      : scope === "person"
        ? (people.find((p) => p.id === key)?.full_name ?? key)
        : scope === "department"
          ? (depts.find((d) => d.id === key)?.name ?? key)
          : key;
  const save = () =>
    run(async () => {
      await api(`${base}/l5/accounting-params`, {
        method: "PUT",
        body: { ...f, method: "accrual" },
      });
      await load();
      return "Parametrul a fost salvat";
    });
  const SCOPES: Record<string, string> = {
    income_type: "Tip de calcul",
    person: "Angajat",
    department: "Subdiviziune",
    organization: "Organizație",
  };
  return (
    <>
      <h1>Parametrii de contabilizare a salariului</h1>
      <div className="hint">
        Prioritate: tip de calcul → angajat → subdiviziune → organizație. Contul
        de cheltuială se aplică la calculul salariului (ONG: 7161/716 cu linia
        bugetară din „Linii bugetare ale salariilor”).
      </div>
      <Messages error={error} info={info} />
      {can(role, POSTING_ROLES) && (
        <div className="form">
          <label htmlFor="sp-scope">Se aplică la</label>
          <select
            id="sp-scope"
            value={f.scope}
            onChange={(e) => setF({ ...f, scope: e.target.value, ref_key: "" })}
          >
            {Object.entries(SCOPES).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
          {f.scope === "income_type" && (
            <>
              <label htmlFor="sp-ref">Tipul</label>
              <select
                id="sp-ref"
                value={f.ref_key}
                onChange={(e) => setF({ ...f, ref_key: e.target.value })}
              >
                <option value="">—</option>
                <option value="SAL">SAL — contract de muncă</option>
                <option value="PL">PL — contract civil</option>
              </select>
            </>
          )}
          {f.scope === "person" && (
            <>
              <label htmlFor="sp-p">Angajat</label>
              {PERSON_SELECT(
                "sp-p",
                f.ref_key,
                (v) => setF({ ...f, ref_key: v }),
                people,
              )}
            </>
          )}
          {f.scope === "department" && (
            <>
              <label htmlFor="sp-d">Subdiviziune</label>
              <select
                id="sp-d"
                value={f.ref_key}
                onChange={(e) => setF({ ...f, ref_key: e.target.value })}
              >
                <option value="">— alegeți —</option>
                {depts.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
            </>
          )}
          <label htmlFor="sp-from">De la data</label>
          <input
            id="sp-from"
            type="date"
            value={f.valid_from}
            onChange={(e) => setF({ ...f, valid_from: e.target.value })}
          />
          <label htmlFor="sp-acc">Cont de cheltuială</label>
          <input
            id="sp-acc"
            value={f.expense_account}
            onChange={(e) => setF({ ...f, expense_account: e.target.value })}
          />
          <button
            type="button"
            disabled={busy || (f.scope !== "organization" && !f.ref_key)}
            onClick={save}
          >
            Salvează
          </button>
        </div>
      )}
      <table>
        <thead>
          <tr>
            <th>Se aplică la</th>
            <th>Pentru</th>
            <th>De la</th>
            <th>Cont cheltuială</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>{SCOPES[r.scope]}</td>
              <td>{keyLabel(r.scope, r.ref_key)}</td>
              <td>{day(r.valid_from)}</td>
              <td>{r.expense_account}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

/** 9.3 Cadre: angajare, transfer, concediere. */
export function HrOrders() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}`;
  const { people, contracts } = usePeople(base);
  const [rows, setRows] = useState<
    {
      id: string;
      kind: string;
      number: string | null;
      order_date: string;
      person_id: string;
      position: string | null;
      gross_amount: string | null;
      cumul_kind: string | null;
      leave_compensation: string | null;
    }[]
  >([]);
  const [f, setF] = useState({
    kind: "hire",
    order_date: today(),
    person_id: "",
    contract_id: "",
    number: "",
    position: "",
    gross_amount: "",
    cumul_kind: "baza",
    external_employer: "",
    unused_leave_days: "",
    reason: "",
  });
  const { busy, error, info, run } = useAction();
  const load = useCallback(
    async () => setRows(await api(`${base}/l5/hr-orders`)),
    [base],
  );
  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);
  const nm = (id: string) =>
    people.find((p) => p.id === id)?.full_name ?? id.slice(0, 8);
  const KIND: Record<string, string> = {
    hire: "Angajare",
    transfer: "Transfer",
    dismissal: "Concediere",
  };
  const save = () =>
    run(async () => {
      const body: Record<string, unknown> = {
        kind: f.kind,
        order_date: f.order_date,
        person_id: f.person_id,
        number: f.number || null,
        reason: f.reason || null,
        position: f.position || null,
        gross_amount: f.gross_amount || null,
      };
      if (f.kind === "hire") {
        body.cumul_kind = f.cumul_kind;
        body.external_employer = f.external_employer || null;
      } else body.contract_id = f.contract_id || null;
      if (f.kind === "dismissal")
        body.unused_leave_days = f.unused_leave_days || null;
      await api(`${base}/l5/hr-orders`, { method: "POST", body });
      await load();
      return "Ordinul a fost înregistrat";
    });
  const mine = contracts.filter((c) => c.person_id === f.person_id);
  return (
    <>
      <h1>Cadre: angajare, transfer, concediere</h1>
      <Messages error={error} info={info} />
      {can(role, POSTING_ROLES) && (
        <div className="form">
          <label htmlFor="hr-kind">Ordinul</label>
          <select
            id="hr-kind"
            value={f.kind}
            onChange={(e) => setF({ ...f, kind: e.target.value })}
          >
            {Object.entries(KIND).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
          <label htmlFor="hr-date">Data</label>
          <input
            id="hr-date"
            type="date"
            value={f.order_date}
            onChange={(e) => setF({ ...f, order_date: e.target.value })}
          />
          <label htmlFor="hr-p">Angajat</label>
          {PERSON_SELECT(
            "hr-p",
            f.person_id,
            (v) => setF({ ...f, person_id: v, contract_id: "" }),
            people,
          )}
          {f.kind !== "hire" && (
            <>
              <label htmlFor="hr-c">Contract</label>
              <select
                id="hr-c"
                value={f.contract_id}
                onChange={(e) => setF({ ...f, contract_id: e.target.value })}
              >
                <option value="">— alegeți —</option>
                {mine.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.number ?? c.id.slice(0, 8)}
                    {c.end_date ? ` (până la ${day(c.end_date)})` : ""}
                  </option>
                ))}
              </select>
            </>
          )}
          <label htmlFor="hr-n">Nr. ordin</label>
          <input
            id="hr-n"
            value={f.number}
            onChange={(e) => setF({ ...f, number: e.target.value })}
          />
          {f.kind !== "dismissal" && (
            <>
              <label htmlFor="hr-pos">Funcția</label>
              <input
                id="hr-pos"
                value={f.position}
                onChange={(e) => setF({ ...f, position: e.target.value })}
              />
              <label htmlFor="hr-g">Salariul lunar (MDL)</label>
              <input
                id="hr-g"
                value={f.gross_amount}
                onChange={(e) => setF({ ...f, gross_amount: e.target.value })}
              />
            </>
          )}
          {f.kind === "hire" && (
            <>
              <label htmlFor="hr-ck">Felul angajării</label>
              <select
                id="hr-ck"
                value={f.cumul_kind}
                onChange={(e) => setF({ ...f, cumul_kind: e.target.value })}
              >
                <option value="baza">Loc de muncă de bază</option>
                <option value="intern">Cumul intern</option>
                <option value="extern">Cumul extern</option>
              </select>
              {f.cumul_kind === "extern" && (
                <>
                  <label htmlFor="hr-ex">Angajator de bază</label>
                  <input
                    id="hr-ex"
                    value={f.external_employer}
                    onChange={(e) =>
                      setF({ ...f, external_employer: e.target.value })
                    }
                  />
                </>
              )}
            </>
          )}
          {f.kind === "dismissal" && (
            <>
              <label htmlFor="hr-ul">Zile de concediu neutilizate</label>
              <input
                id="hr-ul"
                value={f.unused_leave_days}
                onChange={(e) =>
                  setF({ ...f, unused_leave_days: e.target.value })
                }
              />
              <label htmlFor="hr-r">Temei</label>
              <input
                id="hr-r"
                value={f.reason}
                onChange={(e) => setF({ ...f, reason: e.target.value })}
              />
            </>
          )}
          <button type="button" disabled={busy || !f.person_id} onClick={save}>
            Înregistrează
          </button>
        </div>
      )}
      <table>
        <thead>
          <tr>
            <th>Data</th>
            <th>Ordin</th>
            <th>Nr.</th>
            <th>Angajat</th>
            <th>Funcția</th>
            <th>Salariu</th>
            <th>Compensație concediu</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>{day(r.order_date)}</td>
              <td>
                {KIND[r.kind]}
                {r.cumul_kind ? ` (${r.cumul_kind})` : ""}
              </td>
              <td>{r.number}</td>
              <td>{nm(r.person_id)}</td>
              <td>{r.position}</td>
              <td>{r.gross_amount ? money(r.gross_amount) : ""}</td>
              <td>{r.leave_compensation ? money(r.leave_compensation) : ""}</td>
              <td>
                <button
                  type="button"
                  onClick={() =>
                    run(async () =>
                      printHrOrder(
                        await api<HrPrint>(`${base}/print/hr/order/${r.id}`),
                      ),
                    )
                  }
                >
                  Tipar (
                  {r.kind === "hire"
                    ? "T-1"
                    : r.kind === "transfer"
                      ? "T-5"
                      : "T-8"}
                  )
                </button>{" "}
                <button
                  type="button"
                  title="Descarcă ordinul în Word (.docx)"
                  onClick={() =>
                    run(() =>
                      downloadFile(
                        `${base}/print/hr-docx/order/${r.id}`,
                        "ordin.docx",
                      ),
                    )
                  }
                >
                  Word
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <details className="add">
        <summary>Salariu de la net la brut</summary>
        <NetToGross base={base} contracts={contracts} nm={nm} />
      </details>
      <details className="add">
        <summary>Certificat privind salariul (PDF)</summary>
        <SalaryCertificate base={base} people={people} />
      </details>
    </>
  );
}

/** Calculul salariului de la net la brut (1C „РасчетЗПОтОбратного”): brutul care dă exact netul dorit. */
function NetToGross({
  base,
  contracts,
  nm,
}: {
  base: string;
  contracts: { id: string; person_id: string; number: string | null }[];
  nm: (id: string) => string;
}) {
  const now = new Date();
  const [g, setG] = useState({
    contract_id: "",
    year: now.getFullYear(),
    month: now.getMonth() + 1,
    net: "",
  });
  const [res, setRes] = useState<{
    gross: string;
    cnam: string;
    income_tax: string;
    net: string;
    formula: string;
  } | null>(null);
  const { busy, error, run } = useAction();
  const calc = () =>
    run(async () => {
      setRes(
        await api(
          `${base}/contracts/${g.contract_id}/net-to-gross?year=${g.year}&month=${g.month}&net=${encodeURIComponent(g.net)}`,
        ),
      );
    });
  return (
    <>
      <Messages error={error} info={null} />
      <div className="form">
        <label htmlFor="ng-c">Contract</label>
        <select
          id="ng-c"
          value={g.contract_id}
          onChange={(e) => setG({ ...g, contract_id: e.target.value })}
        >
          <option value="">— alegeți —</option>
          {contracts.map((c) => (
            <option key={c.id} value={c.id}>
              {nm(c.person_id)} — {c.number ?? c.id.slice(0, 8)}
            </option>
          ))}
        </select>
        <label htmlFor="ng-y">Anul</label>
        <input
          id="ng-y"
          type="number"
          value={g.year}
          onChange={(e) => setG({ ...g, year: Number(e.target.value) })}
        />
        <label htmlFor="ng-m">Luna</label>
        <input
          id="ng-m"
          type="number"
          min={1}
          max={12}
          value={g.month}
          onChange={(e) => setG({ ...g, month: Number(e.target.value) })}
        />
        <label htmlFor="ng-n">Neto dorit (MDL)</label>
        <input
          id="ng-n"
          inputMode="decimal"
          value={g.net}
          onChange={(e) => setG({ ...g, net: e.target.value })}
        />
        <button
          type="button"
          disabled={busy || !g.contract_id || !g.net}
          onClick={calc}
        >
          Calculează brutul
        </button>
      </div>
      {res && (
        <p>
          Brut <b>{money(res.gross)}</b> · CNAM {money(res.cnam)} · impozit{" "}
          {money(res.income_tax)} · neto {money(res.net)}
          <br />
          <small>{res.formula}</small>
        </p>
      )}
    </>
  );
}

/** 9.4 Foaie de boală, concediu, ajutor material, fără plată. */
export function Absences() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}`;
  const [rows, setRows] = useState<
    {
      id: string;
      kind: string;
      contract_id: string;
      start_date: string;
      end_date: string;
      calendar_days: number;
      avg_daily: string | null;
      amount: string;
      employer_amount: string;
      cnas_amount: string;
    }[]
  >([]);
  const [f, setF] = useState({
    kind: "vacation",
    contract_id: "",
    start_date: today(),
    end_date: today(),
    amount: "",
    contribution_years: "",
    percent: "50",
    number: "",
    note: "",
  });
  const [preview, setPreview] = useState<string | null>(null);
  const contracts = useContractChoices(orgId, f.start_date);
  const { busy, error, info, run } = useAction();
  const load = useCallback(
    async () => setRows(await api(`${base}/l5/absences`)),
    [base],
  );
  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);
  const KIND: Record<string, string> = {
    vacation: "Concediu",
    sick: "Foaie de boală",
    material_aid: "Ajutor material",
    bonus: "Premiu",
    unpaid: "Concediu fără plată",
    absenteeism: "Absență nemotivată",
    idle: "Staționare (inactivitate)",
  };
  const body = () => ({
    kind: f.kind,
    contract_id: f.contract_id,
    start_date: f.start_date,
    end_date: oneDay ? f.start_date : f.end_date,
    amount: f.amount || null,
    number: f.number || null,
    note: f.note || null,
    contribution_years: f.contribution_years || null,
    percent: f.kind === "idle" ? f.percent || null : null,
  });
  const cn = (id: string) => {
    const c = contracts.find((x) => x.id === id);
    return c ? `${c.person_name} — ${whereOf(c)}` : id.slice(0, 8);
  };
  const oneDay = f.kind === "material_aid" || f.kind === "bonus";
  const calc = () =>
    run(async () => {
      const r = await api<{
        avg_daily: string | null;
        amount: string;
        employer_amount: string;
        cnas_amount: string;
      }>(`${base}/l5/absences/preview`, { method: "POST", body: body() });
      setPreview(
        `Media zilnică: ${r.avg_daily ? money(r.avg_daily) : "—"}; total ${money(r.amount)} (angajator ${money(r.employer_amount)}, CNAS ${money(r.cnas_amount)})`,
      );
    });
  const save = () =>
    run(async () => {
      await api(`${base}/l5/absences`, { method: "POST", body: body() });
      setPreview(null);
      await load();
      return "Documentul a fost înregistrat; se include în calculul lunii";
    });
  const del = (id: string) =>
    run(async () => {
      await api(`${base}/l5/absences/${id}`, { method: "DELETE" });
      await load();
      return "Documentul a fost șters";
    });
  return (
    <>
      <h1>Foaie de boală, concediu, ajutor material</h1>
      <div className="hint">
        Media zilnică: concediu = venit 12 luni / zile lucrate; boală = venit 12
        luni / zile calendaristice × % după stagiu; primele 3 zile le plătește
        angajatorul, restul CNAS. Recalculați luna după modificări.
      </div>
      <Messages error={error} info={info} />
      {preview && <div className="hint">{preview}</div>}
      {can(role, POSTING_ROLES) && (
        <div className="form">
          <label htmlFor="ab-k">Documentul</label>
          <select
            id="ab-k"
            value={f.kind}
            onChange={(e) => setF({ ...f, kind: e.target.value })}
          >
            {Object.entries(KIND).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
          <label htmlFor="ab-c">Contract</label>
          <ContractPicker
            id="ab-c"
            list={contracts}
            value={f.contract_id}
            onChange={(v) => setF({ ...f, contract_id: v })}
          />
          <label htmlFor="ab-n">Nr. ordinului</label>
          <input
            id="ab-n"
            value={f.number}
            onChange={(e) => setF({ ...f, number: e.target.value })}
            placeholder={
              f.kind === "bonus"
                ? "același nr. și dată = un ordin pentru mai mulți"
                : ""
            }
          />
          <label htmlFor="ab-s">{oneDay ? "Data" : "De la"}</label>
          <input
            id="ab-s"
            type="date"
            value={f.start_date}
            onChange={(e) => setF({ ...f, start_date: e.target.value })}
          />
          {!oneDay && (
            <>
              <label htmlFor="ab-e">Până la</label>
              <input
                id="ab-e"
                type="date"
                value={f.end_date}
                onChange={(e) => setF({ ...f, end_date: e.target.value })}
              />
            </>
          )}
          {oneDay && (
            <>
              <label htmlFor="ab-a">Suma</label>
              <input
                id="ab-a"
                value={f.amount}
                onChange={(e) => setF({ ...f, amount: e.target.value })}
              />
            </>
          )}
          <label htmlFor="ab-note">
            {f.kind === "bonus" ? "Motivul stimulării" : "Temei"}
          </label>
          <input
            id="ab-note"
            value={f.note}
            onChange={(e) => setF({ ...f, note: e.target.value })}
            placeholder={
              f.kind === "material_aid"
                ? "cererea angajatului nr..., din..."
                : ""
            }
          />
          {f.kind === "sick" && (
            <>
              <label htmlFor="ab-y">Stagiu de cotizare (ani)</label>
              <input
                id="ab-y"
                value={f.contribution_years}
                onChange={(e) =>
                  setF({ ...f, contribution_years: e.target.value })
                }
              />
            </>
          )}
          {f.kind === "idle" && (
            <>
              <label htmlFor="ab-p">% din salariul tarifar (min. 50)</label>
              <input
                id="ab-p"
                value={f.percent}
                onChange={(e) => setF({ ...f, percent: e.target.value })}
              />
            </>
          )}
          <button
            type="button"
            disabled={busy || !f.contract_id}
            onClick={calc}
          >
            Calculează
          </button>
          <button
            type="button"
            disabled={busy || !f.contract_id}
            onClick={save}
          >
            Înregistrează
          </button>
        </div>
      )}
      <table>
        <thead>
          <tr>
            <th>Document</th>
            <th>Angajat</th>
            <th>Perioada</th>
            <th>Zile</th>
            <th>Media zilnică</th>
            <th>Total</th>
            <th>Angajator</th>
            <th>CNAS</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>{KIND[r.kind] ?? r.kind}</td>
              <td>{cn(r.contract_id)}</td>
              <td>
                {day(r.start_date)} – {day(r.end_date)}
              </td>
              <td>{r.calendar_days}</td>
              <td className="num">{r.avg_daily ? money(r.avg_daily) : ""}</td>
              <td>{money(r.amount)}</td>
              <td>{money(r.employer_amount)}</td>
              <td>{money(r.cnas_amount)}</td>
              <td>
                {(r.kind === "vacation" || r.kind === "unpaid") && (
                  <button
                    type="button"
                    onClick={() =>
                      run(async () =>
                        printHrOrder(
                          await api<HrPrint>(`${base}/print/hr/leave/${r.id}`),
                        ),
                      )
                    }
                  >
                    Ordin (T-6)
                  </button>
                )}{" "}
                {(r.kind === "vacation" || r.kind === "unpaid") && (
                  <button
                    type="button"
                    title="Descarcă ordinul în Word (.docx)"
                    onClick={() =>
                      run(() =>
                        downloadFile(
                          `${base}/print/hr-docx/leave/${r.id}`,
                          "ordin.docx",
                        ),
                      )
                    }
                  >
                    Word
                  </button>
                )}{" "}
                {r.kind === "material_aid" && (
                  <button
                    type="button"
                    onClick={() =>
                      run(async () =>
                        printMaterialAid(
                          await api<MaterialAidOrder>(
                            `${base}/print/hr/material-aid/${r.id}`,
                          ),
                        ),
                      )
                    }
                  >
                    Ordin
                  </button>
                )}
                {r.kind === "material_aid" && (
                  <>
                    {" "}
                    <button
                      type="button"
                      title="Descarcă ordinul în Word (.docx)"
                      onClick={() =>
                        run(() =>
                          downloadFile(
                            `${base}/print/hr-docx/material-aid/${r.id}`,
                            "ordin.docx",
                          ),
                        )
                      }
                    >
                      Word
                    </button>
                  </>
                )}
                {r.kind === "bonus" && (
                  <button
                    type="button"
                    onClick={() =>
                      run(async () =>
                        printBonusOrder(
                          await api<BonusOrder>(
                            `${base}/print/hr/bonus/${r.id}`,
                          ),
                        ),
                      )
                    }
                  >
                    Ordin (T-11a)
                  </button>
                )}
                {r.kind === "bonus" && (
                  <>
                    {" "}
                    <button
                      type="button"
                      title="Descarcă ordinul în Word (.docx)"
                      onClick={() =>
                        run(() =>
                          downloadFile(
                            `${base}/print/hr-docx/bonus/${r.id}`,
                            "ordin.docx",
                          ),
                        )
                      }
                    >
                      Word
                    </button>
                  </>
                )}
                {(r.kind === "vacation" || r.kind === "sick") && (
                  <button
                    type="button"
                    onClick={() =>
                      run(async () =>
                        printAverageNote(
                          await api<AverageNote>(
                            `${base}/print/hr/average/${r.id}`,
                          ),
                        ),
                      )
                    }
                  >
                    Calculul mediei
                  </button>
                )}
                {(r.kind === "vacation" || r.kind === "sick") && (
                  <>
                    {" "}
                    <button
                      type="button"
                      title="Calculul salariului mediu în Word (.docx)"
                      onClick={() =>
                        run(() =>
                          downloadFile(
                            `${base}/print/docx/average/${r.id}`,
                            "calculul-mediei.docx",
                          ),
                        )
                      }
                    >
                      Word
                    </button>
                  </>
                )}{" "}
                {can(role, POSTING_ROLES) && (
                  <button type="button" onClick={() => del(r.id)}>
                    Șterge
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

/** 9.4.4 Foi executive (popriri). */
export function Garnishments() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}`;
  const { people } = usePeople(base);
  const [rows, setRows] = useState<
    {
      id: string;
      person_id: string;
      number: string | null;
      issuer: string | null;
      kind: string;
      method: string;
      value: string;
      max_percent: string;
      total_limit: string | null;
      withheld: string;
      valid_from: string;
    }[]
  >([]);
  const [f, setF] = useState({
    person_id: "",
    number: "",
    issuer: "",
    kind: "debt",
    method: "percent",
    value: "",
    max_percent: "50",
    total_limit: "",
    valid_from: today(),
  });
  const { busy, error, info, run } = useAction();
  const load = useCallback(
    async () => setRows(await api(`${base}/l5/garnishments`)),
    [base],
  );
  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);
  const nm = (id: string) =>
    people.find((p) => p.id === id)?.full_name ?? id.slice(0, 8);
  const save = () =>
    run(async () => {
      await api(`${base}/l5/garnishments`, {
        method: "POST",
        body: {
          ...f,
          number: f.number || null,
          issuer: f.issuer || null,
          total_limit: f.total_limit || null,
        },
      });
      await load();
      return "Foaia executivă a fost înregistrată; se aplică la borderoul lunii";
    });
  return (
    <>
      <h1>Foi executive (popriri)</h1>
      <Messages error={error} info={info} />
      {can(role, POSTING_ROLES) && (
        <details className="add" open={rows.length === 0}>
          <summary>+ Foaie executivă nouă</summary>
          <div className="form">
            <label htmlFor="g-p">Angajat</label>
            {PERSON_SELECT(
              "g-p",
              f.person_id,
              (v) => setF({ ...f, person_id: v }),
              people,
            )}
            <label htmlFor="g-n">Nr. foii</label>
            <input
              id="g-n"
              value={f.number}
              onChange={(e) => setF({ ...f, number: e.target.value })}
            />
            <label htmlFor="g-i">Emitent (executor)</label>
            <input
              id="g-i"
              value={f.issuer}
              onChange={(e) => setF({ ...f, issuer: e.target.value })}
            />
            <label htmlFor="g-k">Felul</label>
            <select
              id="g-k"
              value={f.kind}
              onChange={(e) => setF({ ...f, kind: e.target.value })}
            >
              <option value="debt">Datorie</option>
              <option value="alimony">Pensie de întreținere</option>
              <option value="fine">Amendă</option>
              <option value="union">Cotizație sindicală (% din brut)</option>
            </select>
            <label htmlFor="g-m">Reținere</label>
            <select
              id="g-m"
              value={f.method}
              onChange={(e) => setF({ ...f, method: e.target.value })}
            >
              <option value="percent">% din net</option>
              <option value="fixed">Sumă fixă lunară</option>
            </select>
            <label htmlFor="g-v">Valoarea</label>
            <input
              id="g-v"
              value={f.value}
              onChange={(e) => setF({ ...f, value: e.target.value })}
            />
            <label htmlFor="g-mp">Plafon (% din net)</label>
            <input
              id="g-mp"
              value={f.max_percent}
              onChange={(e) => setF({ ...f, max_percent: e.target.value })}
            />
            <label htmlFor="g-t">Datoria totală</label>
            <input
              id="g-t"
              value={f.total_limit}
              onChange={(e) => setF({ ...f, total_limit: e.target.value })}
            />
            <label htmlFor="g-d">De la data</label>
            <input
              id="g-d"
              type="date"
              value={f.valid_from}
              onChange={(e) => setF({ ...f, valid_from: e.target.value })}
            />
            <button
              type="button"
              disabled={busy || !f.person_id || !f.value}
              onClick={save}
            >
              Înregistrează
            </button>
          </div>
        </details>
      )}
      <table>
        <thead>
          <tr>
            <th>Angajat</th>
            <th>Nr.</th>
            <th>Emitent</th>
            <th>Felul</th>
            <th>Reținere</th>
            <th>Plafon</th>
            <th>Datorie totală</th>
            <th>Reținut</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>{nm(r.person_id)}</td>
              <td>{r.number}</td>
              <td>{r.issuer}</td>
              <td>{r.kind}</td>
              <td>{r.method === "percent" ? `${r.value}%` : money(r.value)}</td>
              <td>{r.max_percent}%</td>
              <td>{r.total_limit ? money(r.total_limit) : ""}</td>
              <td>{money(r.withheld)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

/** 9.7.1–9.7.2 Proiect salarial și conturile personale ale angajaților. */
export function SalaryProjects() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}`;
  const { people } = usePeople(base);
  const [banks, setBanks] = useState<
    {
      id: string;
      iban: string | null;
      bank_name: string | null;
      currency: string;
    }[]
  >([]);
  const [projects, setProjects] = useState<
    {
      id: string;
      name: string;
      agreement_number: string | null;
      file_format: string;
      bank_account_id: string;
    }[]
  >([]);
  const [accounts, setAccounts] = useState<
    {
      id: string;
      project_id: string;
      person_id: string;
      iban: string;
      card_number: string | null;
    }[]
  >([]);
  const [f, setF] = useState({
    name: "",
    bank_account_id: "",
    agreement_number: "",
    commission_percent: "",
  });
  const [a, setA] = useState({
    project_id: "",
    person_id: "",
    iban: "",
    card_number: "",
  });
  const { busy, error, info, run } = useAction();
  const load = useCallback(async () => {
    setProjects(await api(`${base}/l5/salary-projects`));
    setAccounts(await api(`${base}/l5/person-accounts`));
  }, [base]);
  useEffect(() => {
    load().catch(() => undefined);
    api<typeof banks>(`${base}/bank-accounts`)
      .then(setBanks)
      .catch(() => undefined);
  }, [base, load]);
  const nm = (id: string) =>
    people.find((p) => p.id === id)?.full_name ?? id.slice(0, 8);
  const mdl = banks.filter((b) => b.currency === "MDL");
  useEffect(() => {
    if (!a.project_id && projects.length === 1)
      setA((x) => ({ ...x, project_id: projects[0].id }));
  }, [a.project_id, projects]);
  useEffect(() => {
    if (!f.bank_account_id && mdl.length === 1)
      setF((x) => ({ ...x, bank_account_id: mdl[0].id }));
  }, [f.bank_account_id, mdl]);
  const editable = can(role, POSTING_ROLES);
  return (
    <>
      <h1>Proiect salarial și conturi personale</h1>
      <Messages error={error} info={info} />
      {editable && (
        <>
          <details className="add">
            <summary>+ Proiect salarial nou</summary>
            <div className="form">
              <label htmlFor="pr-n">Denumirea proiectului</label>
              <input
                id="pr-n"
                value={f.name}
                onChange={(e) => setF({ ...f, name: e.target.value })}
              />
              <label htmlFor="pr-b">Cont curent (MDL)</label>
              <select
                id="pr-b"
                value={f.bank_account_id}
                onChange={(e) =>
                  setF({ ...f, bank_account_id: e.target.value })
                }
              >
                <option value="">— alegeți —</option>
                {banks
                  .filter((b) => b.currency === "MDL")
                  .map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.bank_name ?? ""} {b.iban ?? ""}
                    </option>
                  ))}
              </select>
              <label htmlFor="pr-a">Nr. acordului</label>
              <input
                id="pr-a"
                value={f.agreement_number}
                onChange={(e) =>
                  setF({ ...f, agreement_number: e.target.value })
                }
              />
              <label htmlFor="pr-c">Comision, %</label>
              <input
                id="pr-c"
                value={f.commission_percent}
                onChange={(e) =>
                  setF({ ...f, commission_percent: e.target.value })
                }
              />
              <button
                type="button"
                disabled={busy || !f.name || !f.bank_account_id}
                onClick={() =>
                  run(async () => {
                    await api(`${base}/l5/salary-projects`, {
                      method: "POST",
                      body: {
                        name: f.name,
                        bank_account_id: f.bank_account_id,
                        agreement_number: f.agreement_number || null,
                        commission_percent: f.commission_percent || null,
                      },
                    });
                    await load();
                    return "Proiectul salarial a fost creat";
                  })
                }
              >
                Creează proiect
              </button>
            </div>
          </details>
          <details
            className="add"
            open={projects.length > 0 && accounts.length === 0}
          >
            <summary>+ Cont personal al angajatului</summary>
            <div className="form">
              <label htmlFor="pa-p">Proiect</label>
              <select
                id="pa-p"
                value={a.project_id}
                onChange={(e) => setA({ ...a, project_id: e.target.value })}
              >
                <option value="">—</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
              <label htmlFor="pa-e">Angajat</label>
              {PERSON_SELECT(
                "pa-e",
                a.person_id,
                (v) => setA({ ...a, person_id: v }),
                people,
              )}
              <label htmlFor="pa-i">IBAN cont personal</label>
              <input
                id="pa-i"
                value={a.iban}
                onChange={(e) => setA({ ...a, iban: e.target.value })}
              />
              <label htmlFor="pa-c">Nr. card</label>
              <input
                id="pa-c"
                value={a.card_number}
                onChange={(e) => setA({ ...a, card_number: e.target.value })}
              />
              <button
                type="button"
                disabled={busy || !a.project_id || !a.person_id || !a.iban}
                onClick={() =>
                  run(async () => {
                    await api(`${base}/l5/person-accounts`, {
                      method: "PUT",
                      body: { ...a, card_number: a.card_number || null },
                    });
                    await load();
                    return "Contul personal a fost salvat";
                  })
                }
              >
                Salvează cont personal
              </button>
            </div>
          </details>
        </>
      )}
      <h2>Proiecte</h2>
      <table>
        <thead>
          <tr>
            <th>Denumire</th>
            <th>Acord</th>
            <th>Format</th>
          </tr>
        </thead>
        <tbody>
          {projects.map((p) => (
            <tr key={p.id}>
              <td>{p.name}</td>
              <td>{p.agreement_number}</td>
              <td>{p.file_format}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h2>Conturi personale</h2>
      <table>
        <thead>
          <tr>
            <th>Angajat</th>
            <th>Proiect</th>
            <th>IBAN</th>
            <th>Card</th>
          </tr>
        </thead>
        <tbody>
          {accounts.map((x) => (
            <tr key={x.id}>
              <td>{nm(x.person_id)}</td>
              <td>{projects.find((p) => p.id === x.project_id)?.name}</td>
              <td>{x.iban}</td>
              <td>{x.card_number}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

interface SheetLine {
  id: string;
  person_name: string | null;
  net: string;
  garnishment: string;
  amount: string;
  status: string;
  iban: string | null;
}
interface Sheet {
  id: string;
  kind: string;
  year: number;
  month: number;
  number: string | null;
  sheet_date: string;
  status: string;
  total: string;
  note: string | null;
  lines: SheetLine[];
}
const STATUS: Record<string, string> = {
  draft: "ciornă",
  issued: "spre plată",
  paid: "plătit",
  pending: "de plătit",
  deposited: "depus",
};

/** 9.5–9.7 Borderouri de plată: casierie / bancă; îndreptare spre plată, plată, depunere, fișier pentru bancă. */
export function PaySheets({ kind }: { kind: "cash" | "bank" }) {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}`;
  const now = new Date();
  const [f, setF] = useState({
    year: now.getFullYear(),
    month: now.getMonth() + 1,
    sheet_date: today(),
    number: "",
    project_id: "",
  });
  const [projects, setProjects] = useState<{ id: string; name: string }[]>([]);
  const [sheets, setSheets] = useState<Sheet[]>([]);
  const [open, setOpen] = useState<Sheet | null>(null);
  const [payDate, setPayDate] = useState(today());
  const { busy, error, info, run } = useAction();
  const load = useCallback(
    async () =>
      setSheets(
        (await api<Sheet[]>(`${base}/l5/pay-sheets`)).filter(
          (s) => s.kind === kind,
        ),
      ),
    [base, kind],
  );
  useEffect(() => {
    load().catch(() => undefined);
    if (kind === "bank")
      api<typeof projects>(`${base}/l5/salary-projects`)
        .then(setProjects)
        .catch(() => undefined);
  }, [base, kind, load]);
  const editable = can(role, POSTING_ROLES);
  const show = (id: string) =>
    run(async () => setOpen(await api<Sheet>(`${base}/l5/pay-sheets/${id}`)));
  const act = (path: string, message: string, body: unknown = {}) =>
    run(async () => {
      const s = await api<Sheet>(`${base}/l5/pay-sheets/${open!.id}/${path}`, {
        method: "POST",
        body,
      });
      setOpen(s);
      await load();
      return message;
    });
  const create = () =>
    run(async () => {
      const s = await api<Sheet>(`${base}/l5/pay-sheets`, {
        method: "POST",
        body: {
          kind,
          year: f.year,
          month: f.month,
          sheet_date: f.sheet_date,
          number: f.number || null,
          project_id: kind === "bank" ? f.project_id || null : null,
        },
      });
      setOpen(s);
      await load();
      return "Borderoul a fost generat din calculul lunii";
    });
  const download = () =>
    run(async () =>
      apiDownload(
        `${base}/l5/pay-sheets/${open!.id}/file`,
        `salarii_${open!.year}_${open!.month}.csv`,
      ),
    );
  return (
    <>
      <h1>
        {kind === "cash"
          ? "Borderouri de plată prin casierie"
          : "Borderouri de transfer prin bancă"}
      </h1>
      <Messages error={error} info={info} />
      {editable && (
        <div className="form">
          <label htmlFor="ps-y">Anul</label>
          <input
            id="ps-y"
            type="number"
            value={f.year}
            onChange={(e) => setF({ ...f, year: Number(e.target.value) })}
          />
          <label htmlFor="ps-m">Luna</label>
          <input
            id="ps-m"
            type="number"
            min={1}
            max={12}
            value={f.month}
            onChange={(e) => setF({ ...f, month: Number(e.target.value) })}
          />
          <label htmlFor="ps-d">Data borderoului</label>
          <input
            id="ps-d"
            type="date"
            value={f.sheet_date}
            onChange={(e) => setF({ ...f, sheet_date: e.target.value })}
          />
          <label htmlFor="ps-n">Număr</label>
          <input
            id="ps-n"
            value={f.number}
            onChange={(e) => setF({ ...f, number: e.target.value })}
          />
          {kind === "bank" && (
            <>
              <label htmlFor="ps-p">Proiect salarial</label>
              <select
                id="ps-p"
                value={f.project_id}
                onChange={(e) => setF({ ...f, project_id: e.target.value })}
              >
                <option value="">—</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </>
          )}
          <button type="button" disabled={busy} onClick={create}>
            Generează borderou
          </button>
        </div>
      )}
      <table>
        <thead>
          <tr>
            <th>Luna</th>
            <th>Număr</th>
            <th>Data</th>
            <th>Total</th>
            <th>Stare</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {sheets.map((s) => (
            <tr key={s.id}>
              <td>
                {String(s.month).padStart(2, "0")}.{s.year}
              </td>
              <td>{s.number}</td>
              <td>{day(s.sheet_date)}</td>
              <td>{money(s.total)}</td>
              <td>{STATUS[s.status]}</td>
              <td>
                <button type="button" onClick={() => show(s.id)}>
                  Deschide
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {open && (
        <>
          <h2>
            Borderou {open.number ?? ""} — {String(open.month).padStart(2, "0")}
            .{open.year} ({STATUS[open.status]})
          </h2>
          {open.note && <div className="hint">{open.note}</div>}
          <table>
            <thead>
              <tr>
                <th>Angajat</th>
                <th>Net</th>
                <th>Poprire</th>
                <th>De plătit</th>
                {kind === "bank" && <th>IBAN</th>}
                <th>Stare</th>
              </tr>
            </thead>
            <tbody>
              {open.lines.map((l) => (
                <tr key={l.id}>
                  <td>{l.person_name}</td>
                  <td>{money(l.net)}</td>
                  <td>{money(l.garnishment)}</td>
                  <td>{money(l.amount)}</td>
                  {kind === "bank" && <td>{l.iban}</td>}
                  <td>{STATUS[l.status]}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {editable && (
            <div className="form">
              {open.status === "draft" && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    act("issue", "Borderoul a fost îndreptat spre plată")
                  }
                >
                  Îndreaptă spre plată
                </button>
              )}
              {open.status !== "draft" && open.status !== "paid" && (
                <>
                  <label htmlFor="ps-pd">Data plății</label>
                  <input
                    id="ps-pd"
                    type="date"
                    value={payDate}
                    onChange={(e) => setPayDate(e.target.value)}
                  />
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      act(
                        "pay",
                        kind === "cash"
                          ? "Plata a fost înregistrată (Dt 531 / Kt 241)"
                          : "Transferul a fost înregistrat (Dt 531 / Kt cont bancar)",
                        { pay_date: payDate },
                      )
                    }
                  >
                    {kind === "cash"
                      ? "Plătește (RKO)"
                      : "Înregistrează transferul"}
                  </button>
                  {kind === "cash" && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        act("deposit", "Sumele neridicate au fost depuse")
                      }
                    >
                      Depune neridicatele
                    </button>
                  )}
                </>
              )}
              {kind === "bank" && open.status !== "draft" && (
                <button type="button" onClick={download}>
                  Fișier pentru bancă
                </button>
              )}
            </div>
          )}
        </>
      )}
    </>
  );
}

/** 9.10 Rapoarte de salarii: stat de plată, contribuții, cheltuiala pe proiecte, restanțe. */
export function SalaryReports({
  report,
}: {
  report:
    | "statement"
    | "contributions"
    | "cost-by-project"
    | "unpaid"
    | "leave-balance"
    | "hired-dismissed"
    | "sick-register"
    | "exemptions"
    | "accruals"
    | "labor-cost";
}) {
  const { orgId } = useShell();
  const base = `/organizations/${orgId}`;
  const now = new Date();
  const [year, setYear] = useState(now.getFullYear());
  const [month, setMonth] = useState(now.getMonth() + 1);
  const [data, setData] = useState<
    | { rows?: Record<string, string>[]; totals?: Record<string, string> }
    | Record<string, string>[]
    | null
  >(null);
  const { busy, error, run } = useAction();
  const TITLES = {
    statement: "Stat de plată",
    contributions: "Contribuții CNAS / CNAM",
    "cost-by-project": "Salarii pe proiecte și linii bugetare",
    unpaid: "Salarii neachitate",
    "leave-balance": "Concedii rămase",
    "hired-dismissed": "Angajați și concediați",
    "sick-register": "Registrul indemnizațiilor medicale",
    exemptions: "Controlul utilizării scutirilor",
    accruals: "Analiza calculelor și reținerilor",
    "labor-cost": "Analiza cheltuielilor pentru retribuirea muncii",
  };
  const COLS: Record<string, [string, string][]> = {
    statement: [
      ["department", "Subdiviziune"],
      ["person_name", "Angajat"],
      ["gross", "Brut"],
      ["cnam", "CNAM"],
      ["income_tax", "Impozit"],
      ["net", "Net"],
      ["garnishment", "Poprire"],
      ["paid", "Plătit"],
      ["balance", "Rest"],
    ],
    contributions: [
      ["person_name", "Angajat"],
      ["cpas", "CPAS"],
      ["cnas_base", "Baza CNAS"],
      ["cnas_employer", "CNAS angajator"],
      ["cnam_employee", "CNAM angajat"],
      ["income_tax", "Impozit"],
    ],
    "cost-by-project": [
      ["grant", "Proiect"],
      ["budget_line", "Linie bugetară"],
      ["gross", "Salariu brut"],
      ["cnas", "CNAS"],
      ["total", "Total"],
    ],
    unpaid: [
      ["year", "An"],
      ["month", "Luna"],
      ["kind", "Tip"],
      ["person_name", "Angajat"],
      ["amount", "Suma"],
      ["status", "Stare"],
    ],
    "leave-balance": [
      ["person_name", "Angajat"],
      ["start_date", "Angajat din"],
      ["earned", "Zile cuvenite"],
      ["used", "Zile folosite"],
      ["balance", "Zile rămase"],
    ],
    "hired-dismissed": [
      ["order_date", "Data"],
      ["kind", "Ordin"],
      ["number", "Nr."],
      ["person_name", "Angajat"],
      ["position", "Funcția"],
      ["reason", "Temei"],
    ],
    accruals: [
      ["person_name", "Angajat"],
      ["group", "Grupa"],
      ["kind", "Tipul de calcul"],
      ["days", "Zile"],
      ["amount", "Suma"],
    ],
    "labor-cost": [
      ["account", "Cont de cheltuieli"],
      ["department", "Subdiviziune"],
      ["person_name", "Angajat"],
      ["gross", "Salariu calculat"],
      ["cnas", "Contribuția angajatorului"],
      ["total", "Total"],
    ],
    exemptions: [
      ["person_name", "Angajat"],
      ["month", "Luna"],
      ["contract", "Contract"],
      ["claimed", "Scutiri declarate"],
      ["dependents_count", "Nr. persoane întreținute"],
      ["personal", "Scutire personală (cumulat)"],
      ["dependents", "Întreținuți (cumulat)"],
      ["taxable", "Baza impozabilă"],
      ["income_tax", "Impozit"],
      ["warnings", "Avertismente"],
    ],
    "sick-register": [
      ["person_name", "Angajat"],
      ["number", "Nr. certificat"],
      ["start_date", "De la"],
      ["end_date", "Până la"],
      ["calendar_days", "Zile"],
      ["percent", "%"],
      ["employer_amount", "Angajator"],
      ["cnas_amount", "CNAS"],
      ["amount", "Total"],
    ],
  };
  const load = () =>
    run(async () =>
      setData(
        await api(
          `${base}/l5/reports/${report}${report === "unpaid" ? "" : `/${year}/${month}`}`,
        ),
      ),
    );
  useEffect(() => {
    setData(null);
  }, [report]);
  const rows = Array.isArray(data) ? data : (data?.rows ?? []);
  const totals = Array.isArray(data) ? null : data?.totals;
  return (
    <>
      <h1>{TITLES[report]}</h1>
      <Messages error={error} info={null} />
      <div className="form">
        {report !== "unpaid" && (
          <>
            <label htmlFor="sr-y">Anul</label>
            <input
              id="sr-y"
              type="number"
              value={year}
              onChange={(e) => setYear(Number(e.target.value))}
            />
            <label htmlFor="sr-m">Luna</label>
            <input
              id="sr-m"
              type="number"
              min={1}
              max={12}
              value={month}
              onChange={(e) => setMonth(Number(e.target.value))}
            />
          </>
        )}
        <button type="button" disabled={busy} onClick={load}>
          Generează
        </button>
        <button
          type="button"
          disabled={busy}
          title="Raportul în Excel (.xlsx), cu totaluri prin formule"
          onClick={() =>
            run(() =>
              downloadFile(
                `${base}/l5/reports/${report}/${year}/${month}.xlsx`,
                `${report}-${year}-${month}.xlsx`,
              ),
            )
          }
        >
          Excel
        </button>
        {report === "statement" && (
          <>
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                run(() =>
                  apiDownload(
                    `${base}/l5/reports/borderou-calcul/${year}/${month}.xlsx`,
                    `borderou-calcul-${year}-${month}.xlsx`,
                  ),
                )
              }
            >
              Borderou de calcul — Excel
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                run(() =>
                  apiDownload(
                    `${base}/l5/reports/borderou-calcul/${year}/${month}.pdf`,
                    `borderou-calcul-${year}-${month}.pdf`,
                  ),
                )
              }
            >
              Borderou de calcul — PDF
            </button>
          </>
        )}
      </div>
      {data && (
        <table>
          <thead>
            <tr>
              {COLS[report].map(([, t]) => (
                <th key={t}>{t}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                {COLS[report].map(([k]) => (
                  <td key={k}>
                    {report !== "leave-balance" &&
                    /^(gross|cnam|income_tax|net|garnishment|paid|balance|cnas.*|cnam_employee|total|amount|employer_amount)$/.test(
                      k,
                    )
                      ? money(r[k])
                      : r[k]}
                  </td>
                ))}
              </tr>
            ))}
            {totals &&
              report === "accruals" &&
              Object.entries(totals).map(([g, v]) => (
                <tr key={g}>
                  <th>Total</th>
                  <th>{g}</th>
                  <th />
                  <th />
                  <th>{money(v)}</th>
                </tr>
              ))}
            {totals && report !== "accruals" && (
              <tr>
                <th>Total</th>
                {COLS[report].slice(1).map(([k]) => (
                  <th key={k}>
                    {totals[k] !== undefined
                      ? report === "leave-balance" ||
                        report === "hired-dismissed"
                        ? totals[k]
                        : money(totals[k])
                      : ""}
                  </th>
                ))}
              </tr>
            )}
          </tbody>
        </table>
      )}
    </>
  );
}

/** Tichete de masă (1C „Calculul tichetelor de masă”): număr = zile lucrate, sumă = nominal × număr; Dt cheltuială — Kt 532.2.1. */
export function MealTickets() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}/l5`;
  const now = new Date();
  const [f, setF] = useState({
    year: now.getFullYear(),
    month: now.getMonth() + 1,
    nominal: "",
    contribution_rate: "0",
    expense_account: "713",
  });
  const [res, setRes] = useState<{
    document_id: string | null;
    total: string;
    rows: {
      person_id: string;
      name: string;
      days: number;
      tickets: number;
      amount: string;
      contribution: string;
    }[];
  } | null>(null);
  const { busy, error, info, run } = useAction();
  const go = (post: boolean) =>
    run(async () => {
      const r = await api<NonNullable<typeof res>>(`${base}/meal-tickets`, {
        method: "POST",
        body: { ...f, post },
      });
      setRes(r);
      return post ? "Calculul tichetelor a fost înregistrat" : undefined;
    });
  return (
    <>
      <h1>Tichete de masă</h1>
      <Messages error={error} info={info} />
      <div className="form">
        <label htmlFor="mt-y">Anul</label>
        <input
          id="mt-y"
          type="number"
          value={f.year}
          onChange={(e) => setF({ ...f, year: Number(e.target.value) })}
        />
        <label htmlFor="mt-m">Luna</label>
        <input
          id="mt-m"
          type="number"
          min={1}
          max={12}
          value={f.month}
          onChange={(e) => setF({ ...f, month: Number(e.target.value) })}
        />
        <label htmlFor="mt-n">Valoarea nominală (MDL)</label>
        <input
          id="mt-n"
          inputMode="decimal"
          value={f.nominal}
          onChange={(e) => setF({ ...f, nominal: e.target.value })}
        />
        <label htmlFor="mt-r">Cota contribuțiilor, % (de regulă 0)</label>
        <input
          id="mt-r"
          inputMode="decimal"
          value={f.contribution_rate}
          onChange={(e) => setF({ ...f, contribution_rate: e.target.value })}
        />
        <label htmlFor="mt-a">Contul cheltuielii</label>
        <input
          id="mt-a"
          value={f.expense_account}
          onChange={(e) => setF({ ...f, expense_account: e.target.value })}
        />
        <button
          type="button"
          disabled={busy || !f.nominal}
          onClick={() => go(false)}
        >
          Calculează
        </button>
        {can(role, POSTING_ROLES) && (
          <button
            type="button"
            disabled={busy || !f.nominal}
            onClick={() => go(true)}
          >
            Înregistrează
          </button>
        )}
      </div>
      {res && (
        <table>
          <thead>
            <tr>
              <th>Angajat</th>
              <th>Zile lucrate</th>
              <th>Tichete</th>
              <th>Suma</th>
              <th>Contribuții</th>
            </tr>
          </thead>
          <tbody>
            {res.rows.map((r) => (
              <tr key={r.person_id}>
                <td>{r.name}</td>
                <td>{r.days}</td>
                <td>{r.tickets}</td>
                <td>{money(r.amount)}</td>
                <td>{money(r.contribution)}</td>
              </tr>
            ))}
            <tr>
              <th colSpan={3}>Total</th>
              <th>{money(res.total)}</th>
              <th />
            </tr>
          </tbody>
        </table>
      )}
      <p className="footer-note">
        Cumpărarea și eliberarea tichetelor: „Documente bănești” (cont 246.1; la
        eliberare Dt 532.2.1).
      </p>
    </>
  );
}

/** Rezerva de concedii (1C „Начисление оценочных обязательств по отпускам”): metoda obligațiilor sau normativă. */
export function VacationReserve() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}/l5`;
  const now = new Date();
  const [f, setF] = useState({
    year: now.getFullYear(),
    month: now.getMonth() + 1,
    method: "obligations",
    normative_pct: "",
    days_per_year: "28",
    expense_account: "713",
  });
  type Res = {
    document_id: string | null;
    required: string;
    required_contrib: string;
    balance: string;
    balance_contrib: string;
    charge: string;
    charge_contrib: string;
    rows: {
      person_id: string;
      name: string;
      remaining_days: string;
      avg_daily: string;
      reserve: string;
      contributions: string;
    }[];
  };
  const [res, setRes] = useState<Res | null>(null);
  const { busy, error, info, run } = useAction();
  const go = (post: boolean) =>
    run(async () => {
      setRes(
        await api<Res>(`${base}/vacation-reserve`, {
          method: "POST",
          body: {
            ...f,
            normative_pct: f.normative_pct || null,
            days_per_year: Number(f.days_per_year),
            post,
          },
        }),
      );
      return post ? "Rezerva a fost înregistrată" : undefined;
    });
  const obl = f.method === "obligations";
  return (
    <>
      <h1>Rezerva de concedii</h1>
      <div className="hint">
        Metoda obligațiilor: rezerva = media zilnică × zilele de concediu rămase
        (+ CNAS); se înregistrează diferența față de soldul contului 538.1.1 /
        538.1.2. Metoda normativă: fondul de salarii al lunii × normativul %.
      </div>
      <Messages error={error} info={info} />
      <div className="form">
        <label htmlFor="vr-y">Anul</label>
        <input
          id="vr-y"
          type="number"
          value={f.year}
          onChange={(e) => setF({ ...f, year: Number(e.target.value) })}
        />
        <label htmlFor="vr-m">Luna</label>
        <input
          id="vr-m"
          type="number"
          min={1}
          max={12}
          value={f.month}
          onChange={(e) => setF({ ...f, month: Number(e.target.value) })}
        />
        <label htmlFor="vr-k">Metoda</label>
        <select
          id="vr-k"
          value={f.method}
          onChange={(e) => setF({ ...f, method: e.target.value })}
        >
          <option value="obligations">Metoda obligațiilor</option>
          <option value="normative">Metoda normativă</option>
        </select>
        {obl ? (
          <>
            <label htmlFor="vr-d">Zile de concediu pe an</label>
            <input
              id="vr-d"
              value={f.days_per_year}
              onChange={(e) => setF({ ...f, days_per_year: e.target.value })}
            />
          </>
        ) : (
          <>
            <label htmlFor="vr-n">Normativul, %</label>
            <input
              id="vr-n"
              inputMode="decimal"
              value={f.normative_pct}
              onChange={(e) => setF({ ...f, normative_pct: e.target.value })}
            />
          </>
        )}
        <label htmlFor="vr-a">Contul cheltuielii</label>
        <input
          id="vr-a"
          value={f.expense_account}
          onChange={(e) => setF({ ...f, expense_account: e.target.value })}
        />
        <button type="button" disabled={busy} onClick={() => go(false)}>
          Calculează
        </button>
        {can(role, POSTING_ROLES) && (
          <button type="button" disabled={busy} onClick={() => go(true)}>
            Înregistrează
          </button>
        )}
      </div>
      {res && (
        <>
          <table>
            <thead>
              <tr>
                <th>Angajat</th>
                {obl && (
                  <>
                    <th>Zile rămase</th>
                    <th>Media zilnică</th>
                  </>
                )}
                <th>Rezerva</th>
                <th>Contribuții</th>
              </tr>
            </thead>
            <tbody>
              {res.rows.map((r) => (
                <tr key={r.person_id}>
                  <td>{r.name}</td>
                  {obl && (
                    <>
                      <td>{r.remaining_days}</td>
                      <td>{r.avg_daily}</td>
                    </>
                  )}
                  <td>{money(r.reserve)}</td>
                  <td>{money(r.contributions)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p>
            Necesar {money(res.required)} + {money(res.required_contrib)}
            {obl && (
              <>
                {" "}
                · sold existent {money(res.balance)} +{" "}
                {money(res.balance_contrib)}
              </>
            )}{" "}
            · de înregistrat <b>{money(res.charge)}</b> +{" "}
            <b>{money(res.charge_contrib)}</b>
          </p>
        </>
      )}
    </>
  );
}

/** Acorduri la prelucrarea datelor personale (1C СогласиеНаОбработкуПерсональныхДанных, retragerea, rapoarte valabile / care expiră). */
export function PdConsents() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}`;
  const { people } = usePeople(base);
  type Row = {
    id: string;
    person_id: string;
    number: string | null;
    received_date: string;
    valid_until: string | null;
    responsible: string | null;
    revoked_date: string | null;
    has_id_document: boolean;
  };
  type Rep = {
    person_name: string;
    number: string;
    received_date: string;
    valid_until: string;
    responsible: string;
  };
  const [rows, setRows] = useState<Row[]>([]);
  const [f, setF] = useState({
    person_id: "",
    number: "",
    received_date: today(),
    valid_until: "",
    responsible: "",
    operator_address: "",
    subject_address: "",
    id_document: "",
  });
  const [q, setQ] = useState({ on: today(), start: today(), end: today() });
  const [rep, setRep] = useState<{ title: string; rows: Rep[] } | null>(null);
  const { busy, error, info, run } = useAction();
  const load = useCallback(
    async () => setRows(await api(`${base}/l5/pd-consents`)),
    [base],
  );
  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);
  const nm = (id: string) =>
    people.find((p) => p.id === id)?.full_name ?? id.slice(0, 8);
  const save = () =>
    run(async () => {
      await api(`${base}/l5/pd-consents`, {
        method: "POST",
        body: {
          ...f,
          number: f.number || null,
          valid_until: f.valid_until || null,
          responsible: f.responsible || null,
          operator_address: f.operator_address || null,
          subject_address: f.subject_address || null,
          id_document: f.id_document || null,
        },
      });
      await load();
      return "Acordul a fost înregistrat";
    });
  const revoke = (id: string) =>
    run(async () => {
      await api(`${base}/l5/pd-consents/${id}/revoke`, {
        method: "POST",
        body: { revoked_date: today() },
      });
      await load();
      return "Acordul a fost retras";
    });
  const report = (title: string, path: string) =>
    run(async () =>
      setRep({
        title,
        rows: (
          await api<{ rows: Rep[] }>(`${base}/l5/reports/pd-consents/${path}`)
        ).rows,
      }),
    );
  return (
    <>
      <h1>Acorduri la prelucrarea datelor personale</h1>
      <Messages error={error} info={info} />
      {can(role, POSTING_ROLES) && (
        <div className="form">
          <label htmlFor="pd-p">Subiectul</label>
          {PERSON_SELECT(
            "pd-p",
            f.person_id,
            (v) => setF({ ...f, person_id: v }),
            people,
          )}
          <label htmlFor="pd-n">Nr.</label>
          <input
            id="pd-n"
            value={f.number}
            onChange={(e) => setF({ ...f, number: e.target.value })}
          />
          <label htmlFor="pd-d">Data primirii</label>
          <input
            id="pd-d"
            type="date"
            value={f.received_date}
            onChange={(e) => setF({ ...f, received_date: e.target.value })}
          />
          <label htmlFor="pd-v">
            Termenul de valabilitate (gol = nelimitat)
          </label>
          <input
            id="pd-v"
            type="date"
            value={f.valid_until}
            onChange={(e) => setF({ ...f, valid_until: e.target.value })}
          />
          <label htmlFor="pd-r">Responsabil de prelucrare</label>
          <input
            id="pd-r"
            value={f.responsible}
            onChange={(e) => setF({ ...f, responsible: e.target.value })}
          />
          <label htmlFor="pd-oa">Adresa operatorului</label>
          <input
            id="pd-oa"
            value={f.operator_address}
            onChange={(e) => setF({ ...f, operator_address: e.target.value })}
          />
          <label htmlFor="pd-sa">Adresa subiectului</label>
          <input
            id="pd-sa"
            value={f.subject_address}
            onChange={(e) => setF({ ...f, subject_address: e.target.value })}
          />
          <label htmlFor="pd-id">Datele b/i</label>
          <input
            id="pd-id"
            value={f.id_document}
            onChange={(e) => setF({ ...f, id_document: e.target.value })}
          />
          <button type="button" disabled={busy || !f.person_id} onClick={save}>
            Înregistrează
          </button>
        </div>
      )}
      <table>
        <thead>
          <tr>
            <th>Subiect</th>
            <th>Nr.</th>
            <th>Primit</th>
            <th>Valabil până</th>
            <th>Responsabil</th>
            <th>Retras</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>{nm(r.person_id)}</td>
              <td>{r.number}</td>
              <td>{day(r.received_date)}</td>
              <td>{r.valid_until ? day(r.valid_until) : "nelimitat"}</td>
              <td>{r.responsible}</td>
              <td>{r.revoked_date ? day(r.revoked_date) : ""}</td>
              <td>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    run(() =>
                      apiDownload(
                        `${base}/l5/pd-consents/${r.id}/pdf`,
                        "acord-date-personale.pdf",
                      ),
                    )
                  }
                >
                  PDF
                </button>
                {!r.revoked_date && can(role, POSTING_ROLES) && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => revoke(r.id)}
                  >
                    Retrage
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <h2>Rapoarte</h2>
      <div className="bar">
        <label htmlFor="pd-on">Valabile la</label>
        <input
          id="pd-on"
          type="date"
          value={q.on}
          onChange={(e) => setQ({ ...q, on: e.target.value })}
        />
        <button
          type="button"
          disabled={busy}
          onClick={() => report("Acorduri valabile", `active?on=${q.on}`)}
        >
          Acorduri valabile
        </button>
      </div>
      <div className="bar">
        <label htmlFor="pd-s">Expiră de la</label>
        <input
          id="pd-s"
          type="date"
          value={q.start}
          onChange={(e) => setQ({ ...q, start: e.target.value })}
        />
        <label htmlFor="pd-e">până la</label>
        <input
          id="pd-e"
          type="date"
          value={q.end}
          onChange={(e) => setQ({ ...q, end: e.target.value })}
        />
        <button
          type="button"
          disabled={busy}
          onClick={() =>
            report(
              "Acorduri care expiră",
              `expiring?start=${q.start}&end=${q.end}`,
            )
          }
        >
          Acorduri care expiră
        </button>
      </div>
      {rep && (
        <>
          <h2>{rep.title}</h2>
          <table>
            <thead>
              <tr>
                <th>Subiect</th>
                <th>Nr.</th>
                <th>Primit</th>
                <th>Valabil până</th>
                <th>Responsabil</th>
              </tr>
            </thead>
            <tbody>
              {rep.rows.map((r, i) => (
                <tr key={i}>
                  <td>{r.person_name}</td>
                  <td>{r.number}</td>
                  <td>{day(r.received_date)}</td>
                  <td>
                    {r.valid_until === "nelimitat"
                      ? r.valid_until
                      : day(r.valid_until)}
                  </td>
                  <td>{r.responsible}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </>
  );
}

/** Certificat privind salariul (1C „Справка по зарплате”), PDF. */
function SalaryCertificate({
  base,
  people,
}: {
  base: string;
  people: { id: string; full_name: string }[];
}) {
  const y = new Date().getFullYear();
  const [f, setF] = useState({
    person_id: "",
    start: `${y}-01-01`,
    end: today(),
  });
  const { busy, error, run } = useAction();
  return (
    <>
      <Messages error={error} info={null} />
      <div className="form">
        <label htmlFor="sc-p">Angajat</label>
        {PERSON_SELECT(
          "sc-p",
          f.person_id,
          (v) => setF({ ...f, person_id: v }),
          people,
        )}
        <label htmlFor="sc-s">De la</label>
        <input
          id="sc-s"
          type="date"
          value={f.start}
          onChange={(e) => setF({ ...f, start: e.target.value })}
        />
        <label htmlFor="sc-e">Până la</label>
        <input
          id="sc-e"
          type="date"
          value={f.end}
          onChange={(e) => setF({ ...f, end: e.target.value })}
        />
        <button
          type="button"
          disabled={busy || !f.person_id}
          onClick={() =>
            run(() =>
              apiDownload(
                `${base}/l5/reports/salary-certificate/${f.person_id}?start=${f.start}&end=${f.end}&fmt=pdf`,
                "certificat-salariu.pdf",
              ),
            )
          }
        >
          Descarcă PDF
        </button>
      </div>
    </>
  );
}
