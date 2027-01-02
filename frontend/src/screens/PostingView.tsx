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
import { POSTING_ROLES, can, useShell } from "../shell/tabs";

interface Row {
  id?: number; // rândul înregistrat (corectarea după înregistrare)
  key?: string | null; // rândul generat (corectarea înainte de înregistrare, la facturi)
  manual?: boolean;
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
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const [rows, setRows] = useState<Row[] | null>(null);
  // corectarea manuală: Dt, Kt, conținutul (și suma, după înregistrare); rândurile corectate au semnul ✎
  const [edit, setEdit] = useState<Row[] | null>(null);
  const [saving, setSaving] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const editable = can(role, POSTING_ROLES);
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
            id: e.id,
            manual: e.manual,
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
            key: p.key,
            manual: p.manual,
            text: p.description,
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

  // înainte de înregistrare se corectează doar factura (formulele ei se refac din rânduri); după, orice document
  const canEdit =
    editable &&
    !!rows?.length &&
    (isPreview ? route === "invoices" && rows.every((r) => r.key) : true);
  const anyManual = (rows ?? []).some((r) => r.manual);
  const setCell = (i: number, patch: Partial<Row>) =>
    setEdit(
      (cur) => cur && cur.map((r, j) => (j === i ? { ...r, ...patch } : r)),
    );
  const save = async () => {
    if (!edit) return;
    setSaving(true);
    setError(null);
    try {
      const base = `/organizations/${orgId}`;
      if (isPreview) {
        await api(`${base}/invoices/${documentId}/manual-entries`, {
          method: "PUT",
          body: {
            rows: edit.map((r) => ({
              key: r.key,
              dt: r.debit,
              kt: r.credit,
              text: r.text ?? "",
            })),
          },
        });
      } else {
        await api(`${base}/documents/${documentId}/entries`, {
          method: "PUT",
          body: {
            lines: edit.map((r) => ({
              debit: r.debit.trim(),
              credit: r.credit.trim(),
              amount: r.amount,
              description: r.text || null,
              source_id: r.id ?? null,
            })),
          },
        });
      }
      setEdit(null);
      setNote("Formulele corectate au fost salvate.");
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };
  const backToRules = async () => {
    if (
      !window.confirm(
        "Reveniți la formulele după reguli? Corectările manuale se șterg.",
      )
    )
      return;
    try {
      await api(
        `/organizations/${orgId}/invoices/${documentId}/manual-entries`,
        {
          method: "PUT",
          body: { rows: null },
        },
      );
      setEdit(null);
      setNote("Formulele s-au refăcut după reguli.");
      await load();
    } catch (e) {
      setError((e as Error).message);
    }
  };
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
      {note && !error && <div className="ok small">{note}</div>}
      {canEdit && (
        <div className="bar posting-edit-bar">
          <label title="Corectați de mână conturile Dt / Kt și conținutul rândurilor">
            <input
              type="checkbox"
              checked={edit !== null}
              onChange={(e) => {
                setNote(null);
                setEdit(
                  e.target.checked ? (rows ?? []).map((r) => ({ ...r })) : null,
                );
              }}
            />{" "}
            ✎ Corectez formulele de mână
          </label>
          {edit && (
            <>
              <button className="b primary" disabled={saving} onClick={save}>
                Salvează formulele
              </button>
              {!isPreview && (
                <button
                  className="b"
                  onClick={() =>
                    setEdit((cur) => [
                      ...(cur ?? []),
                      {
                        date: rows?.[0]?.date ?? "",
                        debit: "",
                        credit: "",
                        amount: "",
                        grant: "",
                        dAn: [],
                        kAn: [],
                        text: "",
                      },
                    ])
                  }
                >
                  + Rând
                </button>
              )}
              <span className="muted small">
                {isPreview
                  ? "Suma vine din rândul facturii. Dacă schimbați apoi rândul facturii, corectarea nu se mai aplică și vedeți din nou formula după reguli."
                  : "Corectarea rescrie înregistrările documentului. Dacă îl reînregistrați din ecranul lui, formulele se refac după reguli."}
              </span>
            </>
          )}
          {!edit && isPreview && anyManual && (
            <button className="b" onClick={backToRules}>
              ↺ Revino la formulele după reguli
            </button>
          )}
        </div>
      )}
      <datalist id="posting-accounts">
        {edit &&
          catalogs.accounts
            .filter((a) => !a.is_group)
            .map((a) => (
              <option key={a.id} value={a.code}>
                {a.name}
              </option>
            ))}
      </datalist>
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
              {(edit ?? rows).map((r, i) => (
                <tr
                  key={i}
                  style={{ verticalAlign: "top" }}
                  className={r.manual ? "manual-row" : undefined}
                >
                  <td>
                    {day(r.date)}
                    {r.manual && (
                      <span
                        className="manual-mark"
                        title="Formulă corectată de mână"
                      >
                        {" "}
                        ✎
                      </span>
                    )}
                  </td>
                  <td>
                    {edit ? (
                      <input
                        className="acc-in"
                        list="posting-accounts"
                        aria-label={`Dt rând ${i + 1}`}
                        value={r.debit}
                        onChange={(e) => setCell(i, { debit: e.target.value })}
                      />
                    ) : (
                      <b>{r.debit}</b>
                    )}
                  </td>
                  <td>
                    {r.dAn.map((a) => (
                      <div key={a}>{a}</div>
                    ))}
                  </td>
                  <td>
                    {edit ? (
                      <input
                        className="acc-in"
                        list="posting-accounts"
                        aria-label={`Kt rând ${i + 1}`}
                        value={r.credit}
                        onChange={(e) => setCell(i, { credit: e.target.value })}
                      />
                    ) : (
                      <b>{r.credit}</b>
                    )}
                  </td>
                  <td>
                    {r.kAn.map((a) => (
                      <div key={a}>{a}</div>
                    ))}
                  </td>
                  <td className="num">
                    {edit && !isPreview ? (
                      <input
                        className="num-in"
                        inputMode="decimal"
                        aria-label={`Suma rând ${i + 1}`}
                        value={r.amount}
                        onChange={(e) =>
                          setCell(i, {
                            amount: e.target.value.replace(",", "."),
                          })
                        }
                      />
                    ) : (
                      money(r.amount)
                    )}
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
                  <td>
                    {edit ? (
                      <span className="edit-text">
                        <input
                          aria-label={`Conținut rând ${i + 1}`}
                          value={r.text ?? ""}
                          onChange={(e) => setCell(i, { text: e.target.value })}
                        />
                        {!isPreview && (
                          <button
                            className="b small"
                            title="Șterge rândul"
                            onClick={() =>
                              setEdit(
                                (cur) => cur && cur.filter((_, j) => j !== i),
                              )
                            }
                          >
                            ×
                          </button>
                        )}
                      </span>
                    ) : (
                      r.text
                    )}
                  </td>
                  {showSource && <td className="muted">{r.source}</td>}
                </tr>
              ))}
            </tbody>
          </table>
          <div className="totals">
            <span>
              Total Dt = Kt:{" "}
              <b>
                {money(
                  edit
                    ? edit.reduce((s, r) => s + Number(r.amount || 0), 0)
                    : total,
                )}
              </b>
              {anyManual && !edit && (
                <span className="muted"> · ✎ rândurile corectate de mână</span>
              )}
            </span>
          </div>
        </>
      )}
    </>
  );
}
