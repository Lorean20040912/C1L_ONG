import { useState } from "react";
import { api } from "../../api/client";
import { useActivityKinds } from "../../api/activityKinds";
import type { Grant } from "../../api/types";
import { parseAmount, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { Messages } from "../admin/Messages";

interface Out {
  doc_number: string;
  lines: {
    debit: string;
    credit: string;
    amount: string;
    description: string;
  }[];
}

/** „Mută o cheltuială pe alt proiect”: document separat (MUT-…), documentul inițial rămâne cum e; venitul se mută odată cu ea. */
export function TransferExpense({
  orgId,
  grant,
  grants,
}: {
  orgId: string;
  grant: Grant;
  grants: Grant[];
}) {
  const { kinds } = useActivityKinds(orgId);
  const economic = kinds.filter((k) => k.report_activity_type === "economic");
  const [f, setF] = useState({
    doc_date: today(),
    amount: "",
    from_line: "",
    to_grant: "",
    to_line: "",
    kind: "",
    reason: "",
  });
  const [out, setOut] = useState<Out | null>(null);
  const { busy, error, info, run } = useAction();
  const target = grants.find((g) => g.id === f.to_grant);
  const save = () =>
    run(async () => {
      const amount = parseAmount(f.amount);
      if (!amount) throw new Error("Indicați suma");
      if (f.reason.trim().length < 3)
        throw new Error(
          "Scrieți motivul (apare în conținutul înregistrărilor)",
        );
      const r = await api<Out>(
        `/organizations/${orgId}/grants/transfer-expense`,
        {
          method: "POST",
          body: {
            doc_date: f.doc_date,
            amount,
            from_grant_id: grant.id,
            from_budget_line_id: f.from_line || null,
            to_grant_id: f.to_grant || null,
            to_budget_line_id: f.to_grant ? f.to_line || null : null,
            to_activity_kind_id: !f.to_grant ? f.kind || null : null,
            reason: f.reason,
          },
        },
      );
      setOut(r);
      setF({ ...f, amount: "", reason: "" });
      return `Documentul ${r.doc_number} a fost înregistrat.`;
    });
  return (
    <details className="add">
      <summary>
        Mută o cheltuială de pe {grant.code} pe alt proiect / pe sursele proprii
      </summary>
      <div className="hint">
        Se face un document separat (MUT-…); documentul inițial nu se modifică.
        Venitul aferent (616) se micșorează pe {grant.code} și, dacă destinația
        e un proiect, crește acolo. Pe sursele proprii cheltuiala trece pe 718.
      </div>
      <Messages error={error} info={info} />
      <div className="form">
        <label htmlFor="te-date">Data</label>
        <input
          id="te-date"
          type="date"
          value={f.doc_date}
          onChange={(e) => setF({ ...f, doc_date: e.target.value })}
        />
        <label htmlFor="te-amount">Suma, lei</label>
        <input
          id="te-amount"
          value={f.amount}
          onChange={(e) => setF({ ...f, amount: e.target.value })}
        />
        <label htmlFor="te-from">De pe linia</label>
        <select
          id="te-from"
          value={f.from_line}
          onChange={(e) => setF({ ...f, from_line: e.target.value })}
        >
          <option value="">— fără linie —</option>
          {grant.budget_lines.map((l) => (
            <option key={l.id} value={l.id}>
              {l.code} {l.name}
            </option>
          ))}
        </select>
        <label htmlFor="te-to">Pe proiectul</label>
        <select
          id="te-to"
          value={f.to_grant}
          onChange={(e) =>
            setF({ ...f, to_grant: e.target.value, to_line: "" })
          }
        >
          <option value="">
            Surse proprii (activitatea economică / alte surse)
          </option>
          {grants.map((g) => (
            <option key={g.id} value={g.id}>
              {g.code} {g.title}
            </option>
          ))}
        </select>
        {target ? (
          <>
            <label htmlFor="te-line">Linia</label>
            <select
              id="te-line"
              value={f.to_line}
              onChange={(e) => setF({ ...f, to_line: e.target.value })}
            >
              <option value="">— fără linie —</option>
              {target.budget_lines.map((l) => (
                <option key={l.id} value={l.id}>
                  {l.code} {l.name}
                </option>
              ))}
            </select>
          </>
        ) : (
          economic.length > 0 && (
            <>
              <label htmlFor="te-kind">Genul de activitate</label>
              <select
                id="te-kind"
                value={f.kind}
                onChange={(e) => setF({ ...f, kind: e.target.value })}
              >
                <option value="">— nespecificat —</option>
                {economic.map((k) => (
                  <option key={k.id} value={k.id}>
                    {k.name}
                  </option>
                ))}
              </select>
            </>
          )
        )}
        <label htmlFor="te-reason">Motivul</label>
        <input
          id="te-reason"
          value={f.reason}
          onChange={(e) => setF({ ...f, reason: e.target.value })}
        />
      </div>
      <div className="bar">
        <button className="b primary" disabled={busy} onClick={save}>
          Înregistrează mutarea
        </button>
      </div>
      {out && (
        <table className="grid">
          <thead>
            <tr>
              <th>Dt</th>
              <th>Kt</th>
              <th className="num">Suma</th>
              <th>Conținut</th>
            </tr>
          </thead>
          <tbody>
            {out.lines.map((l, i) => (
              <tr key={i}>
                <td>{l.debit}</td>
                <td>{l.credit}</td>
                <td className="num">{l.amount}</td>
                <td>{l.description}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </details>
  );
}
