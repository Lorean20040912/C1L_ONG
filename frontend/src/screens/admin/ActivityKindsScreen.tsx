import { useCallback, useEffect, useState } from "react";
import { REPORT_TYPE_LABELS, type ActivityKind } from "../../api/activityKinds";
import { api } from "../../api/client";
import { Checkbox } from "../../components/Checkbox";
import { money } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { ADMIN_ROLES, can, useShell } from "../../shell/tabs";
import { useIsNgo } from "../../lib/useIsNgo";
import { Messages, ReadOnlyNote } from "./Messages";

interface Template {
  code: string;
  name: string;
  current: boolean;
}
interface Totals {
  activity_kind_id: string | null;
  code: string;
  name: string;
  income: string;
  expense: string;
  result: string;
}
interface Form {
  code: string;
  name: string;
  report_activity_type: string;
  is_active: boolean;
  is_default: boolean;
}
const EMPTY: Form = {
  code: "",
  name: "",
  report_activity_type: "",
  is_active: true,
  is_default: false,
};

/** Administrare → Setări → Genuri de activitate: nomenclatorul organizației (implicit setul formei organizatorice). */
export function ActivityKindsScreen() {
  const { orgId, role } = useShell();
  const ngo = useIsNgo(orgId);
  const [rows, setRows] = useState<ActivityKind[] | null>(null);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [template, setTemplate] = useState("");
  const [editId, setEditId] = useState<string | null>(null);
  const [form, setForm] = useState<Form>(EMPTY);
  const year = new Date().getFullYear();
  const [from, setFrom] = useState(`${year}-01-01`);
  const [to, setTo] = useState(`${year}-12-31`);
  const [totals, setTotals] = useState<Totals[] | null>(null);
  const { busy, error, info, run } = useAction();
  const editable = can(role, ADMIN_ROLES);
  const base = `/organizations/${orgId}`;

  const load = useCallback(
    () =>
      api<ActivityKind[]>(`${base}/activity-kinds`).then(setRows, () =>
        setRows([]),
      ),
    [base],
  );
  const loadTotals = useCallback(
    () =>
      api<Totals[]>(
        `${base}/reports/activity-kinds?date_from=${from}&date_to=${to}`,
      ).then(setTotals, () => setTotals([])),
    [base, from, to],
  );
  useEffect(() => {
    load();
    api<Template[]>(`${base}/activity-kinds/templates`).then((t) => {
      setTemplates(t);
      setTemplate(t.find((x) => x.current)?.code ?? "ong");
    });
  }, [load, base]);
  useEffect(() => {
    loadTotals();
  }, [loadTotals]);

  const edit = (k: ActivityKind | null) => {
    setEditId(k?.id ?? null);
    setForm(
      k
        ? {
            code: k.code,
            name: k.name,
            report_activity_type: k.report_activity_type ?? "",
            is_active: k.is_active,
            is_default: k.is_default,
          }
        : EMPTY,
    );
  };

  const save = () =>
    run(async () => {
      const body = {
        ...form,
        report_activity_type: form.report_activity_type || null,
        sort_order:
          rows?.find((r) => r.id === editId)?.sort_order ??
          (rows?.length ?? 0) + 1,
      };
      await api(
        editId ? `${base}/activity-kinds/${editId}` : `${base}/activity-kinds`,
        { method: editId ? "PUT" : "POST", body },
      );
      edit(null);
      await load();
      return "Genul de activitate a fost salvat.";
    });
  const remove = (k: ActivityKind) =>
    run(async () => {
      await api(`${base}/activity-kinds/${k.id}`, { method: "DELETE" });
      edit(null);
      await load();
      return "Genul de activitate a fost șters.";
    });
  const loadTemplate = () =>
    run(async () => {
      await api(`${base}/activity-kinds/load-template`, {
        method: "POST",
        body: { template },
      });
      await load();
      return "Genurile lipsă din set au fost adăugate.";
    });

  return (
    <>
      <h1>Genuri de activitate</h1>
      <ReadOnlyNote
        show={!editable}
        what="nomenclatorul îl gestionează contabilul-șef"
      />
      <Messages error={error} info={info} />
      <div className="hint">
        Genul de activitate se alege pe documente și pe rândurile operațiunilor
        manuale.{" "}
        {ngo
          ? "Tipul din rapoarte (ONG17 / 5-CON) se deduce din gen: destinație specială, activitate economică sau alte mijloace."
          : "Genurile servesc la analiza cheltuielilor și veniturilor pe direcții de activitate."}
      </div>
      <table className="grid">
        <thead>
          <tr>
            <th>Cod</th>
            <th>Denumire</th>
            {ngo && <th>Tipul în rapoarte</th>}
            <th>Stare</th>
          </tr>
        </thead>
        <tbody>
          {rows?.map((k) => (
            <tr
              key={k.id}
              className={editId === k.id ? "sel" : ""}
              onClick={() => editable && edit(k)}
            >
              <td>{k.code}</td>
              <td>
                {k.name}{" "}
                {k.is_default && <span className="badge ok">implicit</span>}
              </td>
              {ngo && (
                <td>
                  {k.report_activity_type
                    ? REPORT_TYPE_LABELS[k.report_activity_type]
                    : "—"}
                </td>
              )}
              <td>
                {k.is_active ? (
                  "activ"
                ) : (
                  <span className="muted">dezactivat</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {editable && (
        <details className="add" key={editId ?? "new"} open={!!editId}>
          <summary>{editId ? "Modificarea genului" : "+ Gen nou"}</summary>
          <div className="form">
            <label htmlFor="ak-code">Cod</label>
            <input
              id="ak-code"
              value={form.code}
              onChange={(e) => setForm({ ...form, code: e.target.value })}
            />
            <label htmlFor="ak-name">Denumire</label>
            <input
              id="ak-name"
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
            />
            {ngo && (
              <>
                <label htmlFor="ak-type">Tipul în rapoarte</label>
                <select
                  id="ak-type"
                  value={form.report_activity_type}
                  onChange={(e) =>
                    setForm({ ...form, report_activity_type: e.target.value })
                  }
                >
                  <option value="">— fără —</option>
                  {Object.entries(REPORT_TYPE_LABELS).map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </select>
              </>
            )}
            <Checkbox
              label="Activ"
              checked={form.is_active}
              onChange={(e) =>
                setForm({ ...form, is_active: e.target.checked })
              }
            />
            <Checkbox
              label="Implicit la documentele noi"
              checked={form.is_default}
              onChange={(e) =>
                setForm({ ...form, is_default: e.target.checked })
              }
            />
          </div>
          <div className="bar">
            <button
              className="b primary"
              onClick={save}
              disabled={busy || !form.code.trim() || !form.name.trim()}
            >
              Salvează
            </button>
            {editId && (
              <>
                <button className="b" onClick={() => edit(null)}>
                  Gen nou
                </button>
                <button
                  className="b"
                  onClick={() => remove(rows!.find((r) => r.id === editId)!)}
                  disabled={busy || rows?.find((r) => r.id === editId)?.in_use}
                >
                  Șterge
                </button>
              </>
            )}
            <span className="sp" />
            <select
              aria-label="Set de genuri"
              value={template}
              onChange={(e) => setTemplate(e.target.value)}
            >
              {templates
                .filter((t) => ngo || ["srl", "ii", "gt"].includes(t.code))
                .map((t) => (
                  <option key={t.code} value={t.code}>
                    {t.name}
                  </option>
                ))}
            </select>
            <button className="b" onClick={loadTemplate} disabled={busy}>
              Adaugă genurile setului
            </button>
          </div>
        </details>
      )}

      <h2>Rezultat pe genuri de activitate</h2>
      <div className="bar">
        <input
          className="b"
          type="date"
          aria-label="De la"
          value={from}
          onChange={(e) => setFrom(e.target.value)}
        />
        <input
          className="b"
          type="date"
          aria-label="Până la"
          value={to}
          onChange={(e) => setTo(e.target.value)}
        />
      </div>
      <table className="grid">
        <thead>
          <tr>
            <th>Gen de activitate</th>
            <th className="num">Venituri</th>
            <th className="num">Cheltuieli</th>
            <th className="num">Rezultat</th>
          </tr>
        </thead>
        <tbody>
          {totals?.map((t) => (
            <tr key={t.activity_kind_id ?? "none"}>
              <td>{t.name}</td>
              <td className="num">{money(t.income)}</td>
              <td className="num">{money(t.expense)}</td>
              <td className="num">{money(t.result)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
