import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { EntryLine, PreviewLine } from "../api/types";
import {
  budgetLineLabel,
  grantLabel,
  useCatalogs,
} from "../catalog/useCatalogs";
import { onDocumentsChanged } from "../lib/events";
import { day, money } from "../lib/format";
import { useShell } from "../shell/tabs";

interface Row {
  date: string;
  debit: string;
  credit: string;
  amount: string;
  grant: string;
  source?: string;
  dAn: string[];
  kAn: string[];
  text?: string | null;
  currency?: string | null;
  currencyAmount?: string | null;
  quantity?: string | null;
}

/** Dt/Kt al documentului: înregistrările reale sau, dacă nu e înregistrat, previzualizarea după reguli. */
export function PostingView({
  route,
  documentId,
  title,
  compact = false,
}: {
  route: string;
  documentId: string;
  title: string;
  compact?: boolean;
}) {
  const { orgId } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const [rows, setRows] = useState<Row[] | null>(null);
  const [isPreview, setIsPreview] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    const base = `/organizations/${orgId}`;
    try {
      const doc = await api<{ is_posted: boolean | null }>(
        `${base}/${route}/${documentId}`,
      );
      if (doc.is_posted) {
        const code = new Map(catalogs.accounts.map((a) => [a.id, a.code]));
        const entries = await api<EntryLine[]>(
          `${base}/documents/${documentId}/entries`,
        );
        setRows(
          entries.map((e) => ({
            date: e.entry_date,
            debit: code.get(e.debit_account_id) ?? "?",
            credit: code.get(e.credit_account_id) ?? "?",
            amount: e.amount,
            grant: e.budget_line_id
              ? budgetLineLabel(catalogs.grants, e.budget_line_id)
              : grantLabel(catalogs.grants, e.grant_id),
            dAn: e.debit_analytics ?? [],
            kAn: e.credit_analytics ?? [],
            text: e.description,
            currency: e.currency,
            currencyAmount: e.currency_amount,
            quantity: e.quantity,
          })),
        );
        setIsPreview(false);
      } else if (route === "documents") {
        // documentele fără reguli proprii (ex. închiderea lunii) nu au previzualizare
        setRows([]);
        setIsPreview(false);
        setError("Documentul nu are înregistrări.");
      } else {
        const preview = await api<PreviewLine[]>(
          `${base}/${route}/${documentId}/preview`,
          { method: "POST" },
        );
        setRows(
          preview.map((p) => ({
            date: p.entry_date,
            debit: p.debit_account,
            credit: p.credit_account,
            amount: p.amount,
            grant: p.budget_line_id
              ? budgetLineLabel(catalogs.grants, p.budget_line_id)
              : grantLabel(catalogs.grants, p.grant_id),
            source: p.source_ref,
            dAn: p.debit_analytics ?? [],
            kAn: p.credit_analytics ?? [],
          })),
        );
        setIsPreview(true);
      }
    } catch (e) {
      setRows([]);
      setError((e as Error).message);
    }
  }, [orgId, route, documentId, catalogs]);

  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => onDocumentsChanged(route, load), [route, load]);

  const total = (rows ?? []).reduce((s, r) => s + Number(r.amount), 0);
  const showGrant = !compact || (rows ?? []).some((r) => r.grant);
  const showSource = isPreview && !compact;

  return (
    <>
      {!compact && (
        <>
          <h1>Înregistrări contabile ({title})</h1>
          <div className="bar">
            <button className="b" onClick={load}>
              Actualizează
            </button>
          </div>
        </>
      )}
      {isPreview && (
        <div className="hint">
          {compact
            ? "Așa se va înregistra (încă nu e înregistrat):"
            : "Documentul nu este înregistrat: acestea sunt înregistrările pe care le-ar genera regulile."}
        </div>
      )}
      {error && <div className="error">{error}</div>}
      {rows && rows.length > 0 && (
        <>
          <table className="grid dtkt">
            <thead>
              <tr>
                <th>Data</th>
                <th>Dt</th>
                <th>Subconto Dt</th>
                <th>Kt</th>
                <th>Subconto Kt</th>
                <th className="num">Suma</th>
                {showGrant && <th>Grant / linie</th>}
                <th>Conținut</th>
                {showSource && <th>Sursa regulii</th>}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i} style={{ verticalAlign: "top" }}>
                  <td>{day(r.date)}</td>
                  <td>
                    <b>{r.debit}</b>
                  </td>
                  <td>
                    {r.dAn.map((a) => (
                      <div key={a}>{a}</div>
                    ))}
                  </td>
                  <td>
                    <b>{r.credit}</b>
                  </td>
                  <td>
                    {r.kAn.map((a) => (
                      <div key={a}>{a}</div>
                    ))}
                  </td>
                  <td className="num">
                    {money(r.amount)}
                    {r.currency && r.currencyAmount && (
                      <div className="muted">
                        {money(r.currencyAmount)} {r.currency}
                      </div>
                    )}
                    {r.quantity && (
                      <div className="muted">cant. {r.quantity}</div>
                    )}
                  </td>
                  {showGrant && <td>{r.grant}</td>}
                  <td>{r.text}</td>
                  {showSource && <td className="muted">{r.source}</td>}
                </tr>
              ))}
            </tbody>
          </table>
          <div className="totals">
            <span>
              Total Dt = Kt: <b>{money(total)}</b>
            </span>
          </div>
        </>
      )}
    </>
  );
}
