import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { money } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell, type Tab } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

interface Action {
  kind: string;
  label: string;
  document_id: string;
}
interface Item {
  message: string;
  amount: string | null;
  document_id: string | null;
  doc_type: string | null;
  doc_number: string | null;
  account_id: string | null;
  suggestion: Record<string, unknown> | null;
  action: Action | null;
}
interface Check {
  code: string;
  title: string;
  description: string;
  severity: "ok" | "warning" | "error" | "info";
  count: number;
  items: Item[];
}
interface Report {
  ok: boolean;
  checks: Check[];
}
interface BookRow {
  counterparty: string;
  grant: string;
  opening: string;
  debit: string;
  credit: string;
  closing: string;
}

const MARK = { ok: "✔", warning: "⚠", error: "✖", info: "ℹ" } as const;

/** Deschide documentul sau fișa contului la care trimite rândul-problemă. */
function target(item: Item): Tab | null {
  if (item.document_id) {
    const id = item.document_id;
    const label = item.doc_number ?? "";
    if (item.doc_type === "invoice")
      return {
        id: `invoice:${id}`,
        title: `Factură primită ${label}`,
        kind: "invoice",
        params: { documentId: id },
      };
    if (item.doc_type === "payment_order")
      return {
        id: `payment:${id}`,
        title: `Ordin de plată ${label}`,
        kind: "payment",
        params: { documentId: id },
      };
    return {
      id: `dtkt:${id}`,
      title: `Dt/Kt: ${label}`,
      kind: "dtkt",
      params: { route: "documents", documentId: id },
    };
  }
  if (item.account_id)
    return {
      id: `account-card:${item.account_id}`,
      title: "Fișa contului",
      kind: "account-card",
      params: { accountId: item.account_id },
    };
  return null;
}

/** Verificări contabile (Rapoarte → Verificare): regulile contabilului-șef, fiecare cu rândurile-problemă și corecții. */
export function VerificationsScreen() {
  const { orgId, role, openTab } = useShell();
  const year = new Date().getFullYear();
  const [from, setFrom] = useState(`${year}-01-01`);
  const [to, setTo] = useState(`${year}-12-31`);
  const [data, setData] = useState<Report | null>(null);
  const [book, setBook] = useState<BookRow[] | null>(null);
  const { error, info, busy, run } = useAction();
  const base = `/organizations/${orgId}/verifications`;

  const load = useCallback(() => {
    run(async () =>
      setData(await api<Report>(`${base}?date_from=${from}&date_to=${to}`)),
    );
  }, [base, from, to, run]);
  useEffect(load, [load]);

  const fix = (a: Action) =>
    run(async () => {
      await api(`${base}/actions/fix-stock-account`, {
        method: "POST",
        body: { document_id: a.document_id },
      });
      setData(await api<Report>(`${base}?date_from=${from}&date_to=${to}`));
      return "Contul a fost corectat în act, iar actul a fost repostat.";
    });
  const showBook = () =>
    run(async () => {
      const res = await api<{ rows: BookRow[] }>(
        `${base}/payables-book?date_from=${from}&date_to=${to}`,
      );
      setBook(res.rows);
    });

  return (
    <>
      <h1>Verificări contabile</h1>
      <div className="bar">
        <input
          className="b"
          type="date"
          aria-label="De la"
          value={from}
          onChange={(e) => e.target.value && setFrom(e.target.value)}
        />
        <span className="muted">—</span>
        <input
          className="b"
          type="date"
          aria-label="Până la"
          value={to}
          onChange={(e) => e.target.value && setTo(e.target.value)}
        />
        <button className="b primary" onClick={load} disabled={busy}>
          Verifică
        </button>
        <button className="b" onClick={showBook} disabled={busy}>
          Cartea contului 521
        </button>
        <button
          className="b"
          onClick={() =>
            openTab({
              id: "verification-settings",
              title: "Setări verificări",
              kind: "verification-settings",
            })
          }
        >
          Setări
        </button>
      </div>
      <Messages error={error} info={info} />
      {data && (
        <p>
          {data.ok
            ? "Toate controalele sunt în regulă."
            : "Există constatări de verificat."}
        </p>
      )}
      {data?.checks.map((c) => (
        <section key={c.code}>
          <h3>
            {MARK[c.severity]} {c.title}
            {c.count > 0 && <span className="muted"> · {c.count}</span>}
          </h3>
          <p className="muted">{c.description}</p>
          {c.items.length > 0 && (
            <ul>
              {c.items.map((it, i) => {
                const tab = target(it);
                return (
                  <li key={i}>
                    {tab ? (
                      <button className="link" onClick={() => openTab(tab)}>
                        {it.message}
                      </button>
                    ) : (
                      it.message
                    )}
                    {it.doc_number && (
                      <span className="muted"> · {it.doc_number}</span>
                    )}
                    {it.action && can(role, POSTING_ROLES) && (
                      <>
                        {" "}
                        <button
                          className="b"
                          disabled={busy}
                          onClick={() => fix(it.action!)}
                        >
                          {it.action.label}
                        </button>
                      </>
                    )}
                    {it.suggestion?.document ===
                      "Regularizare între proiecte" && (
                      <div className="hint">
                        Propunere: Dt {String(it.suggestion.debit)} (proiectul
                        facturii) — Kt {String(it.suggestion.credit)} (proiectul
                        plății), {money(String(it.suggestion.amount))} lei
                      </div>
                    )}
                  </li>
                );
              })}
              {c.count > c.items.length && (
                <li className="muted">… și încă {c.count - c.items.length}</li>
              )}
            </ul>
          )}
        </section>
      ))}
      {book && (
        <section>
          <h2>Cartea contului 521 pe furnizori</h2>
          <table className="grid">
            <thead>
              <tr>
                <th>Contrapartidă</th>
                <th>Proiect</th>
                <th className="num">Sold inițial</th>
                <th className="num">Rulaj Dt</th>
                <th className="num">Rulaj Kt</th>
                <th className="num">Sold final</th>
              </tr>
            </thead>
            <tbody>
              {book.map((r, i) => (
                <tr key={i}>
                  <td>{r.counterparty}</td>
                  <td>{r.grant}</td>
                  <td className="num">{money(r.opening)}</td>
                  <td className="num">{money(r.debit)}</td>
                  <td className="num">{money(r.credit)}</td>
                  <td className="num">{money(r.closing)}</td>
                </tr>
              ))}
              {book.length === 0 && (
                <tr>
                  <td colSpan={6} className="muted">
                    Nu sunt mișcări pe contul 521.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </section>
      )}
    </>
  );
}
