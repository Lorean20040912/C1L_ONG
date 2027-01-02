import { useCallback, useEffect, useState } from "react";
import type { ActivityKind } from "../../api/activityKinds";
import { api } from "../../api/client";
import { money } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { ADMIN_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "./Messages";

interface Totals {
  activity_kind_id: string | null;
  income: string;
  expense: string;
  result: string;
}

/** Codul subdiviziunii din denumire: litere mari, fără diacritice, unic în organizație. */
function codeOf(name: string, taken: Set<string>): string {
  const plain =
    name
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "")
      .toUpperCase()
      .replace(/[^A-Z0-9]+/g, "_")
      .replace(/^_|_$/g, "")
      .slice(0, 26) || "SUBDIV";
  let code = plain;
  for (let i = 2; taken.has(code); i++) code = `${plain}_${i}`;
  return code;
}

/** Granturi și ONG → Activitate economică: subdiviziunile activității economice (ex. CUIB), cu veniturile,
 *  cheltuielile și rezultatul fiecăreia. Sunt genuri de activitate „economică”: se aleg pe documente
 *  și intră în ONG17 la activitatea economică. */
export function EconomicActivityScreen() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}`;
  const editable = can(role, ADMIN_ROLES);
  const [all, setAll] = useState<ActivityKind[] | null>(null);
  const [totals, setTotals] = useState<Totals[]>([]);
  const [name, setName] = useState("");
  const [rename, setRename] = useState<Record<string, string>>({});
  const year = new Date().getFullYear();
  const [from, setFrom] = useState(`${year}-01-01`);
  const [to, setTo] = useState(`${year}-12-31`);
  const { busy, error, info, run } = useAction();

  const load = useCallback(
    () =>
      api<ActivityKind[]>(`${base}/activity-kinds`).then(setAll, () =>
        setAll([]),
      ),
    [base],
  );
  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    api<Totals[]>(
      `${base}/reports/activity-kinds?date_from=${from}&date_to=${to}`,
    ).then(setTotals, () => setTotals([]));
  }, [base, from, to, all]);

  const rows = (all ?? []).filter((k) => k.report_activity_type === "economic");
  const sum = (id: string) =>
    totals.find((t) => t.activity_kind_id === id) ?? {
      income: "0",
      expense: "0",
      result: "0",
    };
  const put = (k: ActivityKind, patch: Partial<ActivityKind>) =>
    api(`${base}/activity-kinds/${k.id}`, {
      method: "PUT",
      body: {
        code: k.code,
        name: k.name,
        report_activity_type: "economic",
        is_active: k.is_active,
        is_default: k.is_default,
        sort_order: k.sort_order,
        ...patch,
      },
    });
  const add = () =>
    run(async () => {
      const n = name.trim();
      if (!n) throw new Error("Scrieți denumirea subdiviziunii");
      await api(`${base}/activity-kinds`, {
        method: "POST",
        body: {
          code: codeOf(n, new Set((all ?? []).map((k) => k.code))),
          name: n,
          report_activity_type: "economic",
          is_active: true,
          is_default: false,
          sort_order: (all?.length ?? 0) + 1,
        },
      });
      setName("");
      await load();
      return `Subdiviziunea „${n}” a fost adăugată.`;
    });
  const saveName = (k: ActivityKind) =>
    run(async () => {
      const n = (rename[k.id] ?? "").trim();
      if (!n || n === k.name) return "";
      await put(k, { name: n });
      setRename(({ [k.id]: _, ...r }) => r);
      await load();
      return "Denumirea a fost salvată.";
    });
  const toggle = (k: ActivityKind) =>
    run(async () => {
      await put(k, { is_active: !k.is_active });
      await load();
      return k.is_active
        ? `„${k.name}” nu mai apare pe documentele noi.`
        : `„${k.name}” apare din nou pe documente.`;
    });

  const tot = rows.reduce(
    (a, k) => {
      const t = sum(k.id);
      return {
        income: a.income + Number(t.income),
        expense: a.expense + Number(t.expense),
        result: a.result + Number(t.result),
      };
    },
    { income: 0, expense: 0, result: 0 },
  );

  return (
    <>
      <h1>Activitate economică</h1>
      <ReadOnlyNote
        show={!editable}
        what="subdiviziunile le adaugă contabilul-șef"
      />
      <Messages error={error} info={info} />
      <div className="hint">
        Aici sunt subdiviziunile activității economice a organizației (de
        exemplu CUIB) — separat de granturi. Subdiviziunea se alege pe facturi,
        plăți și operațiuni, la „Genul de activitate”; veniturile și
        cheltuielile ei intră în ONG17 la activitatea economică.
      </div>
      {editable && (
        <div className="row" style={{ gap: 8, margin: "8px 0" }}>
          <input
            placeholder="Denumirea subdiviziunii, ex. CUIB"
            value={name}
            maxLength={200}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && void add()}
          />
          <button
            className="b primary"
            disabled={busy}
            onClick={() => void add()}
          >
            + Adaugă subdiviziunea
          </button>
        </div>
      )}
      <div className="row" style={{ gap: 8, margin: "8px 0" }}>
        <span>Perioada:</span>
        <input
          type="date"
          aria-label="De la"
          value={from}
          onChange={(e) => setFrom(e.target.value)}
        />
        <input
          type="date"
          aria-label="Până la"
          value={to}
          onChange={(e) => setTo(e.target.value)}
        />
      </div>
      {all && !rows.length ? (
        <p className="muted">
          Încă nu e nicio subdiviziune. Scrieți denumirea mai sus și apăsați
          „Adaugă”.
        </p>
      ) : (
        <table className="grid">
          <thead>
            <tr>
              <th>Subdiviziunea</th>
              <th className="num">Venituri</th>
              <th className="num">Cheltuieli</th>
              <th className="num">Rezultat</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map((k) => {
              const t = sum(k.id);
              return (
                <tr key={k.id} className={k.is_active ? "" : "muted"}>
                  <td>
                    {editable ? (
                      <input
                        value={rename[k.id] ?? k.name}
                        onChange={(e) =>
                          setRename((r) => ({ ...r, [k.id]: e.target.value }))
                        }
                        onBlur={() => void saveName(k)}
                        onKeyDown={(e) =>
                          e.key === "Enter" &&
                          (e.target as HTMLInputElement).blur()
                        }
                      />
                    ) : (
                      k.name
                    )}
                  </td>
                  <td className="num">{money(t.income)}</td>
                  <td className="num">{money(t.expense)}</td>
                  <td className="num">{money(t.result)}</td>
                  <td>
                    {editable && (
                      <button
                        className="b"
                        disabled={busy}
                        onClick={() => void toggle(k)}
                      >
                        {k.is_active ? "Nu mai folosi" : "Folosește din nou"}
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
          {rows.length > 1 && (
            <tfoot>
              <tr>
                <th>Total</th>
                <th className="num">{money(tot.income)}</th>
                <th className="num">{money(tot.expense)}</th>
                <th className="num">{money(tot.result)}</th>
                <th />
              </tr>
            </tfoot>
          )}
        </table>
      )}
    </>
  );
}
