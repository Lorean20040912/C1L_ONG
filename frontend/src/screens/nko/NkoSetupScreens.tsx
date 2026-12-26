import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import {
  budgetLineLabel,
  grantLabel,
  useCatalogs,
} from "../../catalog/useCatalogs";
import { day, money } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { Messages, ReadOnlyNote } from "../admin/Messages";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";

interface Rate {
  id: string;
  valid_from: string;
  rate: string;
}

/** Cursul istoric al liniei bugetare (valabil de la o dată): la închiderea 537 valuta se calculează cu acest curs. */
export function BudgetLineRatesScreen() {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const [grantId, setGrantId] = useState("");
  const [lineId, setLineId] = useState("");
  const [rates, setRates] = useState<Rate[]>([]);
  const [from, setFrom] = useState(new Date().toISOString().slice(0, 10));
  const [rate, setRate] = useState("");
  const { error, info, run, setError } = useAction();
  const editable = can(role, POSTING_ROLES);
  const grant = catalogs.grants.find((g) => g.id === grantId);
  const url = `/organizations/${orgId}/nko/budget-lines/${lineId}/rates`;

  const load = useCallback(() => {
    if (!lineId) return setRates([]);
    api<Rate[]>(url)
      .then(setRates)
      .catch((e: Error) => setError(e.message));
  }, [lineId, url, setError]);
  useEffect(load, [load]);

  const save = () =>
    run(async () => {
      await api(url, { method: "PUT", body: { valid_from: from, rate } });
      setRate("");
      load();
      return "Cursul a fost salvat.";
    });
  const remove = (r: Rate) =>
    run(async () => {
      await api(`${url}/${r.id}`, { method: "DELETE" });
      load();
      return "Cursul a fost șters.";
    });

  return (
    <>
      <h1>Cursul liniei bugetare</h1>
      <ReadOnlyNote show={!editable} what="cursurile le introduce contabilul" />
      <Messages error={error} info={info} />
      <div className="toolbar">
        <label>
          Proiect
          <select
            value={grantId}
            onChange={(e) => {
              setGrantId(e.target.value);
              setLineId("");
            }}
          >
            <option value="">—</option>
            {catalogs.grants.map((g) => (
              <option key={g.id} value={g.id}>
                {grantLabel(catalogs.grants, g.id)} ({g.currency ?? "MDL"})
              </option>
            ))}
          </select>
        </label>
        <label>
          Linia bugetară
          <select value={lineId} onChange={(e) => setLineId(e.target.value)}>
            <option value="">—</option>
            {(grant?.budget_lines ?? []).map((l) => (
              <option key={l.id} value={l.id}>
                {l.code} {l.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      {lineId && (
        <>
          {editable && (
            <div className="toolbar">
              <label>
                Valabil de la{" "}
                <input
                  type="date"
                  value={from}
                  onChange={(e) => setFrom(e.target.value)}
                />
              </label>
              <label>
                Curs{" "}
                <input
                  value={rate}
                  inputMode="decimal"
                  onChange={(e) => setRate(e.target.value)}
                />
              </label>
              <button onClick={save} disabled={!rate}>
                Salvează cursul
              </button>
            </div>
          )}
          <table className="grid">
            <thead>
              <tr>
                <th>Valabil de la</th>
                <th className="num">Curs</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rates.map((r) => (
                <tr key={r.id}>
                  <td>{day(r.valid_from)}</td>
                  <td className="num">{r.rate}</td>
                  <td>
                    {editable && (
                      <button onClick={() => remove(r)}>Șterge</button>
                    )}
                  </td>
                </tr>
              ))}
              {rates.length === 0 && (
                <tr>
                  <td colSpan={3}>
                    Nu există cursuri istorice; se folosește cursul BNM la data
                    operațiunii.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </>
      )}
    </>
  );
}

interface PayrollLine {
  id: string;
  scope: string;
  ref_key: string;
  budget_line_id: string;
  valid_from: string;
}
const SCOPES: [string, string, string][] = [
  ["income_type", "Tip de calcul", "codul venitului (ex. SAL)"],
  ["person", "Angajat", "id-ul persoanei"],
  ["department", "Subdiviziune", "id-ul subdiviziunii"],
  ["organization", "Organizație", ""],
  ["department_line", "Subdiviziune–linie", "id-ul subdiviziunii"],
];

/** Linia bugetară a salariilor, în ordinea priorității: tip de calcul → angajat → subdiviziune → organizație. */
export function PayrollBudgetLinesScreen() {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const base = `/organizations/${orgId}/nko/payroll-budget-lines`;
  const [rows, setRows] = useState<PayrollLine[]>([]);
  const [scope, setScope] = useState("organization");
  const [refKey, setRefKey] = useState("");
  const [lineId, setLineId] = useState("");
  const [from, setFrom] = useState(new Date().toISOString().slice(0, 10));
  const { error, info, run, setError } = useAction();
  const editable = can(role, POSTING_ROLES);
  const hint = SCOPES.find((s) => s[0] === scope)?.[2] ?? "";
  const [people, setPeople] = useState<{ id: string; full_name: string }[]>([]);
  const [depts, setDepts] = useState<{ id: string; name: string }[]>([]);
  useEffect(() => {
    api<{ id: string; full_name: string }[]>(`/organizations/${orgId}/persons`)
      .then(setPeople)
      .catch(() => undefined);
    api<{ id: string; name: string }[]>(`/organizations/${orgId}/departments`)
      .then(setDepts)
      .catch(() => undefined);
  }, [orgId]);
  const isDept = scope === "department" || scope === "department_line";
  const keyLabel = (sc: string, k: string) =>
    sc === "person"
      ? (people.find((p) => p.id === k)?.full_name ?? k)
      : sc === "department" || sc === "department_line"
        ? (depts.find((d) => d.id === k)?.name ?? k)
        : k;

  const load = useCallback(() => {
    api<PayrollLine[]>(base)
      .then(setRows)
      .catch((e: Error) => setError(e.message));
  }, [base, setError]);
  useEffect(load, [load]);

  const save = () =>
    run(async () => {
      await api(base, {
        method: "PUT",
        body: {
          scope,
          ref_key: scope === "organization" ? "" : refKey,
          budget_line_id: lineId,
          valid_from: from,
        },
      });
      load();
      return "Linia salariilor a fost salvată.";
    });
  const remove = (r: PayrollLine) =>
    run(async () => {
      await api(`${base}/${r.id}`, { method: "DELETE" });
      load();
      return "Rândul a fost șters.";
    });

  return (
    <>
      <h1>Linii bugetare pe salarii</h1>
      <ReadOnlyNote show={!editable} what="liniile le setează contabilul" />
      <Messages error={error} info={info} />
      <p className="muted">
        Se aplică la contractele fără repartizare pe granturi. Prioritate: tip
        de calcul → angajat → subdiviziune → organizație.
      </p>
      {editable && (
        <div className="toolbar">
          <label>
            Se aplică la
            <select
              value={scope}
              onChange={(e) => {
                setScope(e.target.value);
                setRefKey("");
              }}
            >
              {SCOPES.map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          {scope === "income_type" && (
            <label>
              Codul{" "}
              <input
                value={refKey}
                placeholder={hint}
                onChange={(e) => setRefKey(e.target.value)}
              />
            </label>
          )}
          {scope === "person" && (
            <label>
              Angajat
              <select
                value={refKey}
                onChange={(e) => setRefKey(e.target.value)}
              >
                <option value="">— alegeți —</option>
                {people.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.full_name}
                  </option>
                ))}
              </select>
            </label>
          )}
          {isDept && (
            <label>
              Subdiviziune
              <select
                value={refKey}
                onChange={(e) => setRefKey(e.target.value)}
              >
                <option value="">— alegeți —</option>
                {depts.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label>
            Linia bugetară
            <select value={lineId} onChange={(e) => setLineId(e.target.value)}>
              <option value="">—</option>
              {catalogs.grants.flatMap((g) =>
                g.budget_lines.map((l) => (
                  <option key={l.id} value={l.id}>
                    {g.code} / {l.code} {l.name}
                  </option>
                )),
              )}
            </select>
          </label>
          <label>
            De la{" "}
            <input
              type="date"
              value={from}
              onChange={(e) => setFrom(e.target.value)}
            />
          </label>
          <button
            onClick={save}
            disabled={!lineId || (scope !== "organization" && !refKey)}
          >
            Salvează
          </button>
        </div>
      )}
      <table className="grid">
        <thead>
          <tr>
            <th>Se aplică la</th>
            <th>Pentru</th>
            <th>Linia bugetară</th>
            <th>De la</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>{SCOPES.find((s) => s[0] === r.scope)?.[1] ?? r.scope}</td>
              <td>{keyLabel(r.scope, r.ref_key) || "—"}</td>
              <td>{budgetLineLabel(catalogs.grants, r.budget_line_id)}</td>
              <td>{day(r.valid_from)}</td>
              <td>
                {editable && <button onClick={() => remove(r)}>Șterge</button>}
              </td>
            </tr>
          ))}
          {rows.length === 0 && (
            <tr>
              <td colSpan={5}>Nu există linii definite.</td>
            </tr>
          )}
        </tbody>
      </table>
    </>
  );
}

interface PaymentRow {
  document_id: string;
  doc_number: string | null;
  doc_date: string;
  amount: string | null;
  purpose: string | null;
  beneficiary_name: string | null;
  grant_id: string | null;
  budget_line_id: string | null;
}

/** Plățile de ieșire marcate „Cheltuieli pe proiect” (metoda de casă): intră în registrul de casă al proiectului. */
export function PaymentProjectScreen() {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const base = `/organizations/${orgId}/nko`;
  const [rows, setRows] = useState<PaymentRow[]>([]);
  const [marked, setMarked] = useState("");
  const [edit, setEdit] = useState<
    Record<string, { grant: string; line: string }>
  >({});
  const { error, info, run, setError } = useAction();
  const editable = can(role, POSTING_ROLES);

  const load = useCallback(() => {
    api<PaymentRow[]>(`${base}/payments${marked ? `?marked=${marked}` : ""}`)
      .then(setRows)
      .catch((e: Error) => setError(e.message));
  }, [base, marked, setError]);
  useEffect(load, [load]);

  const choice = (r: PaymentRow) =>
    edit[r.document_id] ?? {
      grant: r.grant_id ?? "",
      line: r.budget_line_id ?? "",
    };
  const save = (r: PaymentRow) =>
    run(async () => {
      const c = choice(r);
      await api(`${base}/payments/${r.document_id}/project`, {
        method: "PUT",
        body: { grant_id: c.grant || null, budget_line_id: c.line || null },
      });
      setEdit((e) => {
        const { [r.document_id]: _drop, ...rest } = e;
        return rest;
      });
      load();
      return c.grant
        ? "Plata a fost marcată pe proiect."
        : "Marcajul a fost scos.";
    });

  return (
    <>
      <h1>Plăți pe proiect</h1>
      <ReadOnlyNote show={!editable} what="marcarea o face contabilul" />
      <Messages error={error} info={info} />
      <div className="toolbar">
        <label>
          Arată
          <select value={marked} onChange={(e) => setMarked(e.target.value)}>
            <option value="">toate plățile de ieșire</option>
            <option value="false">nemarcate</option>
            <option value="true">marcate pe proiect</option>
          </select>
        </label>
      </div>
      <table className="grid">
        <thead>
          <tr>
            <th>Nr.</th>
            <th>Data</th>
            <th>Beneficiar / scop</th>
            <th className="num">Suma</th>
            <th>Proiect</th>
            <th>Linia bugetară</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const c = choice(r);
            const grant = catalogs.grants.find((g) => g.id === c.grant);
            return (
              <tr key={r.document_id}>
                <td>{r.doc_number}</td>
                <td>{day(r.doc_date)}</td>
                <td>
                  {r.beneficiary_name} {r.purpose}
                </td>
                <td className="num">{r.amount ? money(r.amount) : ""}</td>
                <td>
                  <select
                    disabled={!editable}
                    value={c.grant}
                    onChange={(e) =>
                      setEdit({
                        ...edit,
                        [r.document_id]: { grant: e.target.value, line: "" },
                      })
                    }
                  >
                    <option value="">—</option>
                    {catalogs.grants.map((g) => (
                      <option key={g.id} value={g.id}>
                        {g.code} {g.title}
                      </option>
                    ))}
                  </select>
                </td>
                <td>
                  <select
                    disabled={!editable || !c.grant}
                    value={c.line}
                    onChange={(e) =>
                      setEdit({
                        ...edit,
                        [r.document_id]: { ...c, line: e.target.value },
                      })
                    }
                  >
                    <option value="">—</option>
                    {(grant?.budget_lines ?? []).map((l) => (
                      <option key={l.id} value={l.id}>
                        {l.code} {l.name}
                      </option>
                    ))}
                  </select>
                </td>
                <td>
                  {editable && edit[r.document_id] && (
                    <button onClick={() => save(r)}>Salvează</button>
                  )}
                </td>
              </tr>
            );
          })}
          {rows.length === 0 && (
            <tr>
              <td colSpan={7}>Nu există plăți.</td>
            </tr>
          )}
        </tbody>
      </table>
    </>
  );
}
