import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { day, money, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { Messages } from "../admin/Messages";
import { POSTING_ROLES, ADMIN_ROLES, can, useShell } from "../../shell/tabs";
import { useIsNgo } from "../../lib/useIsNgo";

interface Op {
  id: string;
  kind: string;
  doc_date: string;
  amount: string;
  status: string;
  storno_of_id: string | null;
  basis: string | null;
  note: string | null;
}
interface Template {
  id: string;
  name: string;
  lines: {
    debit: string;
    credit: string;
    amount?: string | null;
    description?: string | null;
  }[];
  is_active: boolean;
}

/** Operațiuni introduse manual, stornare, operațiuni tipizate (șabloane), certificate-decontări (1C 10.1, 10.3.12). */
export function ManualOperations() {
  const { orgId, role } = useShell();
  const isNgo = useIsNgo(orgId);
  const base = `/organizations/${orgId}`;
  const [ops, setOps] = useState<Op[]>([]);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [form, setForm] = useState({
    kind: "manual",
    doc_date: today(),
    debit: "",
    credit: "",
    amount: "",
    note: "",
    basis: "",
    department_id: "",
  });
  const [departments, setDepartments] = useState<
    { id: string; name: string }[]
  >([]);
  useEffect(() => {
    api<{ id: string; name: string }[]>(
      `/organizations/${orgId}/departments`,
    ).then(setDepartments, () => setDepartments([]));
  }, [orgId]);
  const [tpl, setTpl] = useState({
    name: "",
    debit: "",
    credit: "",
    amount: "",
  });
  const { busy, error, info, run } = useAction();
  const editable = can(role, POSTING_ROLES);

  const load = useCallback(async () => {
    setOps(await api<Op[]>(`${base}/manual-operations`));
    setTemplates(await api<Template[]>(`${base}/operation-templates`));
  }, [base]);
  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);

  const create = () =>
    run(async () => {
      await api(`${base}/manual-operations`, {
        method: "POST",
        body: {
          kind: form.kind,
          doc_date: form.doc_date,
          note: form.note || null,
          basis: form.basis || null,
          lines: [
            {
              debit: form.debit,
              credit: form.credit,
              amount: form.amount,
              department_id: form.department_id || null,
            },
          ],
        },
      });
      await load();
      return "Operațiunea a fost înregistrată";
    });
  const act = (id: string, action: "storno" | "cancel") =>
    run(async () => {
      await api(`${base}/manual-operations/${id}/${action}`, {
        method: "POST",
        body: {},
      });
      await load();
      return action === "storno"
        ? "Document de stornare creat"
        : "Operațiunea a fost anulată";
    });
  const saveTemplate = () =>
    run(async () => {
      await api(`${base}/operation-templates`, {
        method: "POST",
        body: {
          name: tpl.name,
          lines: [
            {
              debit: tpl.debit,
              credit: tpl.credit,
              amount: tpl.amount || null,
            },
          ],
        },
      });
      setTpl({ name: "", debit: "", credit: "", amount: "" });
      await load();
    });
  const apply = (t: Template) => {
    const needsAmount = t.lines.some((l) => !l.amount);
    const amount = needsAmount ? window.prompt("Suma operațiunii") : null;
    if (needsAmount && !amount) return;
    return run(async () => {
      await api(`${base}/operation-templates/${t.id}/apply`, {
        method: "POST",
        body: { doc_date: today(), amount },
      });
      await load();
      return "Operațiune creată din șablon";
    });
  };

  return (
    <>
      <h1>Operațiuni manuale, șabloane și certificate-decontări</h1>
      <Messages error={error} info={info} />
      {editable && (
        <details className="add">
          <summary>+ Operațiune nouă</summary>
          <div className="form">
            <label htmlFor="mo-kind">Tipul</label>
            <select
              id="mo-kind"
              value={form.kind}
              onChange={(e) => setForm({ ...form, kind: e.target.value })}
            >
              <option value="manual">Operațiune manuală</option>
              <option value="vat">Operațiune manuală TVA</option>
              <option value="certificate">Certificat-decontare</option>
            </select>
            <label htmlFor="mo-date">Data</label>
            <input
              id="mo-date"
              type="date"
              value={form.doc_date}
              onChange={(e) => setForm({ ...form, doc_date: e.target.value })}
            />
            <label htmlFor="mo-d">Debit (cont)</label>
            <input
              id="mo-d"
              value={form.debit}
              onChange={(e) => setForm({ ...form, debit: e.target.value })}
            />
            <label htmlFor="mo-k">Credit (cont)</label>
            <input
              id="mo-k"
              value={form.credit}
              onChange={(e) => setForm({ ...form, credit: e.target.value })}
            />
            <label htmlFor="mo-a">Suma</label>
            <input
              id="mo-a"
              value={form.amount}
              onChange={(e) => setForm({ ...form, amount: e.target.value })}
            />
            {departments.length > 0 && (
              <>
                <label
                  htmlFor="mo-dep"
                  title="Locul de cost (secția / comanda) pentru 811, 812, 821"
                >
                  Subdiviziune / comandă
                </label>
                <select
                  id="mo-dep"
                  value={form.department_id}
                  onChange={(e) =>
                    setForm({ ...form, department_id: e.target.value })
                  }
                >
                  <option value="">—</option>
                  {departments.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name}
                    </option>
                  ))}
                </select>
              </>
            )}
            <label htmlFor="mo-b">Temei (certificat)</label>
            <input
              id="mo-b"
              value={form.basis}
              onChange={(e) => setForm({ ...form, basis: e.target.value })}
            />
            <button
              type="button"
              disabled={busy || !form.debit || !form.credit || !form.amount}
              onClick={create}
            >
              Înregistrează
            </button>
          </div>
        </details>
      )}
      <table>
        <thead>
          <tr>
            <th>Data</th>
            <th>Tipul</th>
            <th>Suma</th>
            <th>Stare</th>
            <th>Notă / temei</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {ops.map((o) => (
            <tr key={o.id}>
              <td>{day(o.doc_date)}</td>
              <td>{o.kind}</td>
              <td>{money(o.amount)}</td>
              <td>{o.status === "posted" ? "înregistrată" : "anulată"}</td>
              <td>{o.basis ?? o.note ?? ""}</td>
              <td>
                {editable && o.status === "posted" && (
                  <>
                    {o.kind !== "storno" && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => act(o.id, "storno")}
                      >
                        Stornează
                      </button>
                    )}{" "}
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => act(o.id, "cancel")}
                    >
                      Anulează
                    </button>
                  </>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <h2>Operațiuni tipizate (șabloane)</h2>
      {editable && (
        <details className="add">
          <summary>+ Șablon nou</summary>
          <div className="form">
            <label htmlFor="tp-n">Denumire</label>
            <input
              id="tp-n"
              value={tpl.name}
              onChange={(e) => setTpl({ ...tpl, name: e.target.value })}
            />
            <label htmlFor="tp-d">Debit</label>
            <input
              id="tp-d"
              value={tpl.debit}
              onChange={(e) => setTpl({ ...tpl, debit: e.target.value })}
            />
            <label htmlFor="tp-k">Credit</label>
            <input
              id="tp-k"
              value={tpl.credit}
              onChange={(e) => setTpl({ ...tpl, credit: e.target.value })}
            />
            <label htmlFor="tp-a">Suma fixă (opțional)</label>
            <input
              id="tp-a"
              value={tpl.amount}
              onChange={(e) => setTpl({ ...tpl, amount: e.target.value })}
            />
            <button
              type="button"
              disabled={busy || !tpl.name || !tpl.debit || !tpl.credit}
              onClick={saveTemplate}
            >
              Salvează șablonul
            </button>
            {isNgo && (
              <button
                type="button"
                disabled={busy}
                onClick={() =>
                  run(async () => {
                    await api(`${base}/operation-templates/load-ong`, {
                      method: "POST",
                    });
                    await load();
                    return "Șabloanele ONG au fost adăugate";
                  })
                }
              >
                Încarcă șabloanele ONG (neutilizate, dobânzi, curs)
              </button>
            )}
          </div>
        </details>
      )}
      <ul>
        {templates
          .filter((t) => t.is_active)
          .map((t) => (
            <li key={t.id}>
              {t.name}:{" "}
              {t.lines.map((l) => `Dt ${l.debit} — Kt ${l.credit}`).join("; ")}{" "}
              {editable && (
                <button type="button" disabled={busy} onClick={() => apply(t)}>
                  Aplică
                </button>
              )}
            </li>
          ))}
      </ul>
    </>
  );
}

interface VatInv {
  id: string;
  direction: string;
  kind: string;
  series: string | null;
  number: string;
  issue_date: string;
  base: string;
  vat_rate: string;
  vat_amount: string;
  tax_period?: string | null;
  status: string;
}
type Settlement = Record<string, string | boolean | number>;

/** Contabilizarea fiscală TVA: facturi fiscale primite/emise, avansuri, proporția, reglementare (1C 10.2). */
export function VatAccounting() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}`;
  const [rows, setRows] = useState<VatInv[]>([]);
  const [period, setPeriod] = useState(today().slice(0, 7));
  const [sett, setSett] = useState<Settlement | null>(null);
  const [form, setForm] = useState({
    direction: "issued",
    kind: "regular",
    number: "",
    issue_date: today(),
    base: "",
    vat_rate: "20",
    common_use: false,
    tax_period: "",
  });
  const { busy, error, info, run } = useAction();
  const editable = can(role, POSTING_ROLES);
  const [year, month] = period.split("-").map(Number);

  const load = useCallback(async () => {
    setRows(
      await api<VatInv[]>(`${base}/vat/invoices?year=${year}&month=${month}`),
    );
    setSett(await api<Settlement>(`${base}/vat/settlement/${year}/${month}`));
  }, [base, year, month]);
  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);

  const create = () =>
    run(async () => {
      await api(`${base}/vat/invoices?post=true`, {
        method: "POST",
        body: {
          ...form,
          base: form.base,
          tax_period: form.tax_period ? `${form.tax_period}-01` : null,
        },
      });
      await load();
      return "Factura fiscală a fost înregistrată";
    });
  const settle = (action: "close" | "reopen") =>
    run(async () => {
      await api(`${base}/vat/settlement/${year}/${month}/${action}`, {
        method: "POST",
      });
      await load();
      return action === "close"
        ? "Reglementarea TVA a lunii este închisă"
        : "Reglementarea a fost redeschisă";
    });

  return (
    <>
      <h1>Contabilizarea fiscală TVA</h1>
      <Messages error={error} info={info} />
      <div className="bar">
        <input
          type="month"
          value={period}
          onChange={(e) => setPeriod(e.target.value)}
          aria-label="Luna"
        />
      </div>
      {editable && (
        <div className="form">
          <label htmlFor="vt-dir">Direcția</label>
          <select
            id="vt-dir"
            value={form.direction}
            onChange={(e) => setForm({ ...form, direction: e.target.value })}
          >
            <option value="issued">Factură fiscală emisă</option>
            <option value="received">Factură fiscală primită</option>
          </select>
          <label htmlFor="vt-kind">Tipul</label>
          <select
            id="vt-kind"
            value={form.kind}
            onChange={(e) => setForm({ ...form, kind: e.target.value })}
          >
            <option value="regular">Livrare / achiziție impozabilă</option>
            <option value="exempt">Livrare neimpozabilă</option>
            <option value="advance">TVA pe avans</option>
            <option value="advance_applied">Stingerea avansului</option>
          </select>
          <label htmlFor="vt-nr">Număr</label>
          <input
            id="vt-nr"
            value={form.number}
            onChange={(e) => setForm({ ...form, number: e.target.value })}
          />
          <label htmlFor="vt-date">Data</label>
          <input
            id="vt-date"
            type="date"
            value={form.issue_date}
            onChange={(e) => setForm({ ...form, issue_date: e.target.value })}
          />
          <label htmlFor="vt-base">Baza (la avans: suma cu TVA)</label>
          <input
            id="vt-base"
            value={form.base}
            onChange={(e) => setForm({ ...form, base: e.target.value })}
          />
          <label htmlFor="vt-rate">Cota TVA %</label>
          <input
            id="vt-rate"
            value={form.vat_rate}
            onChange={(e) => setForm({ ...form, vat_rate: e.target.value })}
          />
          <label htmlFor="vt-tp">
            Luna declarației TVA12 (dacă diferă de data facturii)
          </label>
          <input
            id="vt-tp"
            type="month"
            value={form.tax_period}
            onChange={(e) => setForm({ ...form, tax_period: e.target.value })}
          />
          <label htmlFor="vt-cu">Folosire mixtă (proporție)</label>
          <input
            id="vt-cu"
            type="checkbox"
            checked={form.common_use}
            onChange={(e) => setForm({ ...form, common_use: e.target.checked })}
          />
          <button
            type="button"
            disabled={busy || !form.number || !form.base}
            onClick={create}
          >
            Înregistrează
          </button>
        </div>
      )}
      <table>
        <thead>
          <tr>
            <th>Data</th>
            <th>Direcția</th>
            <th>Tipul</th>
            <th>Nr.</th>
            <th>Baza</th>
            <th>Cota</th>
            <th>TVA</th>
            <th>Luna declarației</th>
            <th>Stare</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>{day(r.issue_date)}</td>
              <td>{r.direction === "issued" ? "emisă" : "primită"}</td>
              <td>{r.kind}</td>
              <td>
                {r.series ?? ""}
                {r.number}
              </td>
              <td>{money(r.base)}</td>
              <td>{r.vat_rate}%</td>
              <td>{money(r.vat_amount)}</td>
              <td>{r.tax_period ? r.tax_period.slice(0, 7) : ""}</td>
              <td>{r.status}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {sett && (
        <>
          <h2>
            Reglementare și pregătirea raportării —{" "}
            {String(month).padStart(2, "0")}.{year}
          </h2>
          <table>
            <tbody>
              <tr>
                <td>TVA colectată</td>
                <td>{money(String(sett.collected))}</td>
              </tr>
              <tr>
                <td>TVA dedusă</td>
                <td>{money(String(sett.deductible))}</td>
              </tr>
              <tr>
                <td>Proporția livrărilor impozabile</td>
                <td>{String(sett.ratio)}</td>
              </tr>
              <tr>
                <td>TVA nedeductibilă (proporție)</td>
                <td>{money(String(sett.nondeductible))}</td>
              </tr>
              <tr>
                <td>Report din luna anterioară</td>
                <td>{money(String(sett.carry_in))}</td>
              </tr>
              <tr>
                <td>
                  <b>De plată la buget</b>
                </td>
                <td>
                  <b>{money(String(sett.payable))}</b>
                </td>
              </tr>
              <tr>
                <td>De reportat</td>
                <td>{money(String(sett.carry_out))}</td>
              </tr>
            </tbody>
          </table>
          {editable && (
            <button
              type="button"
              disabled={busy}
              onClick={() => settle(sett.closed ? "reopen" : "close")}
            >
              {sett.closed
                ? "Redeschide reglementarea"
                : "Închide reglementarea TVA"}
            </button>
          )}
        </>
      )}
    </>
  );
}

interface Item {
  id: string;
  kind: string;
  name: string;
  cost: string;
  start_date: string;
  months: number;
  asset_account: string;
  expense_account: string;
  is_active: boolean;
}
const KIND_LABEL: Record<string, string> = {
  omvsd: "OMVSD (casare liniară)",
  tire: "Anvelope / baterii",
  anm: "Active nemateriale (ANM)",
  deferred: "Cheltuieli anticipate",
};

/** Obiectele casate liniar lunar de asistentul „Închiderea lunii” (1C 10.3.4–10.3.8). */
export function WriteoffItems() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}/writeoff-items`;
  const [items, setItems] = useState<Item[]>([]);
  const [form, setForm] = useState({
    kind: "omvsd",
    name: "",
    cost: "",
    start_date: today(),
    months: "12",
    asset_account: "214",
    expense_account: "713",
  });
  const { busy, error, run } = useAction();
  const editable = can(role, POSTING_ROLES);
  const load = useCallback(
    async () => setItems(await api<Item[]>(base)),
    [base],
  );
  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);
  const add = () =>
    run(async () => {
      await api(base, {
        method: "POST",
        body: { ...form, months: Number(form.months) },
      });
      setForm({ ...form, name: "", cost: "" });
      await load();
    });
  const remove = (id: string) =>
    run(async () => {
      await api(`${base}/${id}`, { method: "DELETE" });
      await load();
    });
  return (
    <>
      <h1>
        Casări și amortizări liniare (OMVSD, anvelope, ANM, cheltuieli
        anticipate)
      </h1>
      <Messages error={error} info={null} />
      {editable && (
        <div className="form">
          <label htmlFor="wo-kind">Tipul</label>
          <select
            id="wo-kind"
            value={form.kind}
            onChange={(e) => setForm({ ...form, kind: e.target.value })}
          >
            {Object.entries(KIND_LABEL).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
          <label htmlFor="wo-n">Denumire</label>
          <input
            id="wo-n"
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
          />
          <label htmlFor="wo-c">Costul</label>
          <input
            id="wo-c"
            value={form.cost}
            onChange={(e) => setForm({ ...form, cost: e.target.value })}
          />
          <label htmlFor="wo-s">Punere în folosință</label>
          <input
            id="wo-s"
            type="date"
            value={form.start_date}
            onChange={(e) => setForm({ ...form, start_date: e.target.value })}
          />
          <label htmlFor="wo-m">Luni</label>
          <input
            id="wo-m"
            value={form.months}
            onChange={(e) => setForm({ ...form, months: e.target.value })}
          />
          <label htmlFor="wo-k">Cont creditat</label>
          <input
            id="wo-k"
            value={form.asset_account}
            onChange={(e) =>
              setForm({ ...form, asset_account: e.target.value })
            }
          />
          <label htmlFor="wo-d">Cont cheltuială</label>
          <input
            id="wo-d"
            value={form.expense_account}
            onChange={(e) =>
              setForm({ ...form, expense_account: e.target.value })
            }
          />
          <button
            type="button"
            disabled={busy || !form.name || !form.cost}
            onClick={add}
          >
            Adaugă
          </button>
        </div>
      )}
      <table>
        <thead>
          <tr>
            <th>Tipul</th>
            <th>Denumire</th>
            <th>Cost</th>
            <th>De la</th>
            <th>Luni</th>
            <th>Dt / Kt</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {items
            .filter((i) => i.is_active)
            .map((i) => (
              <tr key={i.id}>
                <td>{KIND_LABEL[i.kind]}</td>
                <td>{i.name}</td>
                <td>{money(i.cost)}</td>
                <td>{day(i.start_date)}</td>
                <td>{i.months}</td>
                <td>
                  {i.expense_account} / {i.asset_account}
                </td>
                <td>
                  {editable && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => remove(i.id)}
                    >
                      Dezactivează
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

interface YearState {
  year: number;
  status: string | null;
  result: { result: string; target: string; kind: string } | null;
  errors: string[];
}

/** Închiderea anului / reformarea bilanțului (1C 10.3.11). */
export function YearClose() {
  const { orgId, role } = useShell();
  const [year, setYear] = useState(new Date().getFullYear() - 1);
  const [state, setState] = useState<YearState | null>(null);
  const { busy, error, run } = useAction();
  const base = `/organizations/${orgId}/year-close/${year}`;
  const load = useCallback(
    async () => setState(await api<YearState>(base)),
    [base],
  );
  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);
  const act = (a: "run" | "revert") =>
    run(async () => {
      setState(await api<YearState>(`${base}/${a}`, { method: "POST" }));
    });
  const done = state?.status === "done";
  return (
    <>
      <h1>Închiderea anului / reformarea bilanțului</h1>
      <Messages error={error} info={null} />
      <div className="bar">
        <label htmlFor="yc-year">Anul</label>
        <input
          id="yc-year"
          type="number"
          value={year}
          onChange={(e) => setYear(Number(e.target.value))}
          style={{ width: 90 }}
        />
      </div>
      {state?.errors.map((e) => (
        <div className="error" key={e}>
          {e}
        </div>
      ))}
      {state?.result && (
        <p>
          Rezultatul net al anului ({state.result.kind}):{" "}
          <b>{money(state.result.result)}</b>; se trece din 336 în{" "}
          {state.result.target}.
        </p>
      )}
      <p>{done ? "Anul este închis." : "Anul nu este închis."}</p>
      {can(role, ADMIN_ROLES) && (
        <button
          type="button"
          className={done ? "b" : "b primary"}
          disabled={busy || (!done && (state?.errors.length ?? 0) > 0)}
          onClick={() => act(done ? "revert" : "run")}
        >
          {done ? "Anulează închiderea anului" : "Închide anul"}
        </button>
      )}
    </>
  );
}
