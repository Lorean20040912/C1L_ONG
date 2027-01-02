import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { Person } from "../../api/payroll";
import { useCatalogs } from "../../catalog/useCatalogs";
import { day, money, parseAmount, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";
import { BudgetLineSelect } from "../BudgetLineSelect";
import { StatusIcon } from "../StatusIcon";

interface Act {
  document_id: string;
  doc_number: string | null;
  accrual_date: string;
  payment_date: string | null;
  gross: string;
  income_tax: string | null;
  net: string | null;
  is_posted: boolean | null;
}
interface ServiceContract {
  contract_id: string;
  person_name: string;
  number: string | null;
  start_date: string;
  end_date: string | null;
  amount: string;
  mode: "services" | "payroll";
  mode_label: string;
  services_from: string | null;
  patent_number: string | null;
  patent_valid_to: string | null;
  warnings: string[];
  acts: Act[];
}
interface MonthRow {
  year: number;
  month: number;
  status: "convert" | "skip" | "blocked";
  reason: string | null;
  gross: string;
  before_income_tax: string;
  before_cnam: string;
  before_cnas: string;
  before_ipc21_month: string | null;
  after_income_tax: string;
  after_ipc21_month: string | null;
}
interface ConvertOut {
  rows: MonthRow[];
  notes: string[];
  applied: boolean;
}

const STATUS: Record<MonthRow["status"], string> = {
  convert: "se mută",
  skip: "nu e nimic de mutat",
  blocked: "nu se poate",
};

/** „Contract de prestări servicii” → act → plată: ca salariu (impozit, CAS, CNAM) sau, la titularul de patentă, fără rețineri. */
export function ServiceContractsScreen() {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const base = `/organizations/${orgId}/service-contracts`;
  const [rows, setRows] = useState<ServiceContract[] | null>(null);
  const [meta, setMeta] = useState<{
    modes: Record<string, string>;
    note: string;
  } | null>(null);
  const [persons, setPersons] = useState<Person[]>([]);
  const [sel, setSel] = useState<ServiceContract | null>(null);
  const [form, setForm] = useState({
    person_id: "",
    number: "",
    start_date: today(),
    amount: "",
    budget_line_id: "",
    mode: "",
  });
  const [act, setAct] = useState({
    doc_number: "",
    act_date: today(),
    amount: "",
    payment_date: "",
  });
  const [period, setPeriod] = useState({ date_from: "", date_to: "" });
  const [plan, setPlan] = useState<ConvertOut | null>(null);
  const [modeFrom, setModeFrom] = useState("");
  const [patent, setPatent] = useState({
    patent_number: "",
    patent_valid_to: "",
  });
  const { busy, error, info, run } = useAction();
  const editable = can(role, POSTING_ROLES);
  const hasGrants = catalogs.grants.length > 0;

  const load = useCallback(() => {
    api<ServiceContract[]>(base).then(
      (r) => {
        setRows(r);
        setSel((s) =>
          s ? (r.find((x) => x.contract_id === s.contract_id) ?? null) : null,
        );
      },
      () => setRows([]),
    );
    api<{ modes: Record<string, string>; note: string }>(`${base}/meta`).then(
      setMeta,
      () => setMeta(null),
    );
    api<Person[]>(`/organizations/${orgId}/persons`).then(setPersons, () =>
      setPersons([]),
    );
  }, [base, orgId]);
  useEffect(load, [load]);

  const create = () =>
    run(async () => {
      const amount = parseAmount(form.amount);
      if (!amount) throw new Error("Indicați suma contractului");
      if (!form.mode) throw new Error("Alegeți cum se plătește contractul");
      await api(base, {
        method: "POST",
        body: { ...form, amount, budget_line_id: form.budget_line_id || null },
      });
      setForm({
        person_id: "",
        number: "",
        start_date: today(),
        amount: "",
        budget_line_id: "",
        mode: "",
      });
      load();
      return "Contractul a fost salvat.";
    });

  const addAct = (c: ServiceContract) =>
    run(async () => {
      const amount = parseAmount(act.amount);
      if (!amount) throw new Error("Indicați suma din act");
      const saved = await api<ServiceContract>(
        `${base}/${c.contract_id}/acts`,
        {
          method: "POST",
          body: {
            ...act,
            amount,
            payment_date: act.payment_date || null,
            post: true,
          },
        },
      );
      setSel(saved);
      setAct({
        doc_number: "",
        act_date: today(),
        amount: "",
        payment_date: "",
      });
      load();
      return "Actul a fost înregistrat (titular de patentă: fără rețineri, nu intră în IPC21).";
    });

  const setMode = (c: ServiceContract, mode: "services" | "payroll") =>
    run(async () => {
      const saved = await api<ServiceContract>(
        `${base}/${c.contract_id}/mode`,
        {
          method: "PUT",
          body: {
            mode,
            services_from: mode === "services" ? modeFrom || null : null,
            patent_number: patent.patent_number || null,
            patent_valid_to: patent.patent_valid_to || null,
          },
        },
      );
      setSel(saved);
      load();
      return mode === "services"
        ? "De acum contractul se plătește ca prestator cu patentă (fără rețineri)."
        : "Contractul se plătește din nou prin salarizare.";
    });

  const savePatent = (c: ServiceContract) =>
    run(async () => {
      if (!patent.patent_number || !patent.patent_valid_to)
        throw new Error(
          "Indicați numărul patentei și data până la care e valabilă",
        );
      setSel(
        await api<ServiceContract>(`${base}/${c.contract_id}/patent`, {
          method: "PUT",
          body: patent,
        }),
      );
      setPatent({ patent_number: "", patent_valid_to: "" });
      load();
      return "Patenta a fost salvată.";
    });

  const preview = (c: ServiceContract) =>
    run(async () => {
      setPlan(
        await api<ConvertOut>(`${base}/${c.contract_id}/convert/preview`, {
          method: "POST",
          body: period,
        }),
      );
    });

  const apply = (c: ServiceContract) =>
    run(async () => {
      const out = await api<ConvertOut>(`${base}/${c.contract_id}/convert`, {
        method: "POST",
        body: period,
      });
      setPlan(out);
      load();
      return "Lunile au fost mutate pe plată către titular de patentă.";
    });

  return (
    <>
      <h1>Contracte de prestări servicii</h1>
      <div className="hint">
        Pașii: <b>contract</b> → <b>act</b> (suma lunii) → <b>plată</b> (Bancă →
        Plată din cont → „Plată către persoană fizică”). Pentru fiecare contract
        alegeți cum se plătește: ca salariu (impozit 12%, CAS 24%, CNAM 9%, fără
        scutiri) sau, doar la titularul de patentă valabilă, fără rețineri.{" "}
        {meta?.note}
      </div>
      <ReadOnlyNote
        show={!editable}
        what="contractele le introduce contabilul"
      />
      <Messages error={error} info={info} />
      <table className="grid">
        <thead>
          <tr>
            <th>Persoana</th>
            <th>Nr.</th>
            <th>Perioada</th>
            <th className="num">Suma</th>
            <th>Cum se plătește</th>
            <th className="num">Acte</th>
          </tr>
        </thead>
        <tbody>
          {rows?.map((c) => (
            <tr
              key={c.contract_id}
              className={sel?.contract_id === c.contract_id ? "sel" : ""}
              onClick={() => {
                setSel(c);
                setPlan(null);
              }}
              style={{ cursor: "pointer" }}
            >
              <td>{c.person_name}</td>
              <td>{c.number}</td>
              <td>
                {day(c.start_date)} – {c.end_date ? day(c.end_date) : "…"}
              </td>
              <td className="num">{money(c.amount)}</td>
              <td>
                {c.mode === "services"
                  ? `titular de patentă din ${day(c.services_from)}${c.patent_valid_to ? ` (patenta ${c.patent_number} până la ${day(c.patent_valid_to)})` : ""}`
                  : "impozit, CAS, CNAM (ca salariu)"}
                {c.warnings.length > 0 && <span className="error"> ⚠</span>}
              </td>
              <td className="num">{c.acts.length}</td>
            </tr>
          ))}
          {rows?.length === 0 && (
            <tr>
              <td colSpan={6} className="muted">
                Nu sunt contracte civile.
              </td>
            </tr>
          )}
        </tbody>
      </table>

      {sel && (
        <div className="card" style={{ marginTop: 12 }}>
          <h2>
            {sel.person_name} — {sel.number}
          </h2>
          <div>{sel.mode_label}</div>
          {sel.warnings.map((w) => (
            <div key={w} className="hint warn">
              {w}
            </div>
          ))}
          {sel.acts.length > 0 && (
            <table className="grid">
              <thead>
                <tr>
                  <th style={{ width: 24 }} />
                  <th>Act</th>
                  <th>Data</th>
                  <th>Plătit</th>
                  <th className="num">Brut</th>
                  <th className="num">Impozit</th>
                  <th className="num">Net</th>
                </tr>
              </thead>
              <tbody>
                {sel.acts.map((a) => (
                  <tr key={a.document_id}>
                    <td>
                      <StatusIcon posted={!!a.is_posted} />
                    </td>
                    <td>{a.doc_number}</td>
                    <td>{day(a.accrual_date)}</td>
                    <td>{day(a.payment_date)}</td>
                    <td className="num">{money(a.gross)}</td>
                    <td className="num">{money(a.income_tax)}</td>
                    <td className="num">{money(a.net)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {editable && (
            <div className="bar">
              {sel.mode === "payroll" ? (
                <>
                  <label htmlFor="sm-from">
                    Plătește ca servicii începând cu (gol = de la început):{" "}
                  </label>
                  <input
                    id="sm-from"
                    type="date"
                    value={modeFrom}
                    onChange={(e) => setModeFrom(e.target.value)}
                  />
                  <label htmlFor="sm-pn">Patenta nr.: </label>
                  <input
                    id="sm-pn"
                    value={patent.patent_number}
                    onChange={(e) =>
                      setPatent({ ...patent, patent_number: e.target.value })
                    }
                  />
                  <label htmlFor="sm-pv">valabilă până la: </label>
                  <input
                    id="sm-pv"
                    type="date"
                    value={patent.patent_valid_to}
                    onChange={(e) =>
                      setPatent({ ...patent, patent_valid_to: e.target.value })
                    }
                  />
                  <button
                    className="b"
                    disabled={busy}
                    onClick={() => setMode(sel, "services")}
                  >
                    Trece pe titular de patentă
                  </button>
                </>
              ) : (
                <>
                  <label htmlFor="sp-pn">
                    Patenta (nouă / reînnoită) nr.:{" "}
                  </label>
                  <input
                    id="sp-pn"
                    value={patent.patent_number}
                    onChange={(e) =>
                      setPatent({ ...patent, patent_number: e.target.value })
                    }
                  />
                  <label htmlFor="sp-pv">valabilă până la: </label>
                  <input
                    id="sp-pv"
                    type="date"
                    value={patent.patent_valid_to}
                    onChange={(e) =>
                      setPatent({ ...patent, patent_valid_to: e.target.value })
                    }
                  />
                  <button
                    className="b"
                    disabled={busy}
                    onClick={() => savePatent(sel)}
                  >
                    Salvează patenta
                  </button>
                  <button
                    className="b"
                    disabled={busy}
                    onClick={() => setMode(sel, "payroll")}
                  >
                    Înapoi la salarizare
                  </button>
                </>
              )}
            </div>
          )}
          {editable && sel.mode === "services" && (
            <details className="add">
              <summary>+ Act nou (servicii primite)</summary>
              <div className="form">
                <label htmlFor="sa-no">Numărul actului</label>
                <input
                  id="sa-no"
                  value={act.doc_number}
                  onChange={(e) =>
                    setAct({ ...act, doc_number: e.target.value })
                  }
                />
                <label htmlFor="sa-date">Data actului</label>
                <input
                  id="sa-date"
                  type="date"
                  value={act.act_date}
                  onChange={(e) => setAct({ ...act, act_date: e.target.value })}
                />
                <label htmlFor="sa-sum">Suma brută</label>
                <input
                  id="sa-sum"
                  value={act.amount}
                  onChange={(e) => setAct({ ...act, amount: e.target.value })}
                />
                <label htmlFor="sa-pay">Data plății (dacă se știe)</label>
                <input
                  id="sa-pay"
                  type="date"
                  value={act.payment_date}
                  onChange={(e) =>
                    setAct({ ...act, payment_date: e.target.value })
                  }
                />
              </div>
              <div className="bar">
                <button
                  className="b primary"
                  disabled={busy || !act.doc_number}
                  onClick={() => addAct(sel)}
                >
                  Salvează și înregistrează
                </button>
              </div>
            </details>
          )}
          {editable && (
            <details className="add">
              <summary>
                Mută pe titular de patentă (doar dacă prestatorul are patentă
                valabilă)
              </summary>
              <div className="hint">
                Alegeți lunile. Întâi vedeți ce se schimbă (impozit, CNAM, CNAS
                și luna din IPC21); abia apoi aplicați. Lunile aduse din 1C,
                închise sau deja plătite prin ordin rămân cum sunt.
              </div>
              <div className="form">
                <label htmlFor="cv-from">De la</label>
                <input
                  id="cv-from"
                  type="date"
                  value={period.date_from}
                  onChange={(e) => {
                    setPeriod({ ...period, date_from: e.target.value });
                    setPlan(null);
                  }}
                />
                <label htmlFor="cv-to">Până la</label>
                <input
                  id="cv-to"
                  type="date"
                  value={period.date_to}
                  onChange={(e) => {
                    setPeriod({ ...period, date_to: e.target.value });
                    setPlan(null);
                  }}
                />
              </div>
              <div className="bar">
                <button
                  className="b"
                  disabled={busy || !period.date_from || !period.date_to}
                  onClick={() => preview(sel)}
                >
                  Arată ce se schimbă
                </button>
                {plan &&
                  !plan.applied &&
                  plan.rows.some((r) => r.status === "convert") && (
                    <button
                      className="b primary"
                      disabled={busy}
                      onClick={() => apply(sel)}
                    >
                      Aplică
                    </button>
                  )}
              </div>
              {plan && (
                <>
                  <table className="grid">
                    <thead>
                      <tr>
                        <th>Luna</th>
                        <th>Ce se face</th>
                        <th className="num">Brut</th>
                        <th className="num">Impozit acum</th>
                        <th className="num">CNAM acum</th>
                        <th className="num">CNAS acum</th>
                        <th>IPC21 acum</th>
                        <th className="num">Impozit după</th>
                        <th>IPC21 după</th>
                      </tr>
                    </thead>
                    <tbody>
                      {plan.rows.map((r) => (
                        <tr key={`${r.year}-${r.month}`}>
                          <td>
                            {String(r.month).padStart(2, "0")}.{r.year}
                          </td>
                          <td>
                            {STATUS[r.status]}
                            {r.reason ? `: ${r.reason}` : ""}
                          </td>
                          <td className="num">{money(r.gross)}</td>
                          <td className="num">{money(r.before_income_tax)}</td>
                          <td className="num">{money(r.before_cnam)}</td>
                          <td className="num">{money(r.before_cnas)}</td>
                          <td>{r.before_ipc21_month}</td>
                          <td className="num">{money(r.after_income_tax)}</td>
                          <td>{r.after_ipc21_month}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {plan.notes.map((n) => (
                    <div key={n} className="hint">
                      {n}
                    </div>
                  ))}
                </>
              )}
            </details>
          )}
        </div>
      )}

      {editable && (
        <details className="add">
          <summary>+ Contract nou de prestări servicii</summary>
          <div className="form">
            <label htmlFor="sc-p">Persoana (prestatorul)</label>
            <select
              id="sc-p"
              value={form.person_id}
              onChange={(e) => setForm({ ...form, person_id: e.target.value })}
            >
              <option value="">— alegeți —</option>
              {persons.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.full_name} ({p.idnp_masked})
                </option>
              ))}
            </select>
            <label htmlFor="sc-no">Numărul contractului</label>
            <input
              id="sc-no"
              value={form.number}
              onChange={(e) => setForm({ ...form, number: e.target.value })}
            />
            <label htmlFor="sc-start">De la</label>
            <input
              id="sc-start"
              type="date"
              value={form.start_date}
              onChange={(e) => setForm({ ...form, start_date: e.target.value })}
            />
            <label htmlFor="sc-sum">Suma (pe lună)</label>
            <input
              id="sc-sum"
              value={form.amount}
              onChange={(e) => setForm({ ...form, amount: e.target.value })}
            />
            {hasGrants && (
              <>
                <label>Linia de buget</label>
                <BudgetLineSelect
                  grants={catalogs.grants}
                  value={form.budget_line_id}
                  onChange={(id) => setForm({ ...form, budget_line_id: id })}
                  label="Linia de buget"
                />
              </>
            )}
            <label htmlFor="sc-mode">Cum se plătește</label>
            <select
              id="sc-mode"
              value={form.mode}
              onChange={(e) => setForm({ ...form, mode: e.target.value })}
            >
              <option value="">— alegeți (obligatoriu) —</option>
              {Object.entries(meta?.modes ?? {}).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </div>
          <div className="bar">
            <button
              className="b primary"
              disabled={busy || !form.person_id || !form.number || !form.mode}
              onClick={create}
            >
              Salvează
            </button>
          </div>
        </details>
      )}
    </>
  );
}
