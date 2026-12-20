import { useEffect, useState } from "react";
import { api } from "../../api/client";
import type { BankFormat, BankImport, BankPostResult } from "../../api/types";
import { useCatalogs } from "../../catalog/useCatalogs";
import { useAction } from "../../lib/useAction";
import { day, money } from "../../lib/format";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";
import { Checkbox } from "../../components/Checkbox";
import type { PayOp } from "../PaymentForm";

const MATCH: Record<string, string> = {
  exported_order: "ordin exportat",
  new_draft: "ciornă nouă",
};

interface FileReport {
  index: number;
  file_name: string | null;
  status:
    | "imported"
    | "partial"
    | "duplicate_file"
    | "duplicate_rows"
    | "error";
  rows_total: number;
  rows_created: number;
  rows_duplicate: number;
  rows_failed: number;
  errors: unknown[];
  date_from: string | null;
  date_to: string | null;
  opening_balance: string | null;
  closing_balance: string | null;
  balance_checked: boolean;
  warnings: string[];
  message: string | null;
}
interface BatchResult {
  dry_run: boolean;
  files: number;
  imported: number;
  duplicates: number;
  failed: number;
  rows_created: number;
  reports: FileReport[];
}
const FILE_STATUS: Record<FileReport["status"], string> = {
  imported: "importat",
  partial: "importat cu erori",
  duplicate_file: "fișier duplicat",
  duplicate_rows: "rânduri existente",
  error: "eroare",
};

function toBase64(buf: ArrayBuffer): string {
  let s = "";
  const bytes = new Uint8Array(buf);
  for (let i = 0; i < bytes.length; i += 0x8000)
    s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

/** Importul extrasului bancar: previzualizare (dry_run), apoi import propriu-zis. */
export function BankImportScreen() {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const [formats, setFormats] = useState<BankFormat[]>([]);
  const [history, setHistory] = useState<BankImport[]>([]);
  const [accountId, setAccountId] = useState("");
  const [formatId, setFormatId] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [batchFiles, setBatchFiles] = useState<File[]>([]);
  const [batch, setBatch] = useState<BatchResult | null>(null);
  const [result, setResult] = useState<BankImport | null>(null);
  const [choice, setChoice] = useState<
    Record<
      string,
      { grant?: string; cp?: string; rate?: string; op?: string; acc?: string }
    >
  >({});
  const [ops, setOps] = useState<Record<string, PayOp[]>>({});
  const [picked, setPicked] = useState<Record<string, boolean>>({});
  const { busy, error, info, run } = useAction();
  const allowed = can(role, POSTING_ROLES);

  const loadHistory = () =>
    api<BankImport[]>(`/organizations/${orgId}/bank-imports`)
      .then(setHistory)
      .catch(() => {});
  useEffect(() => {
    api<BankFormat[]>(
      `/organizations/${orgId}/bank-formats?direction=import_statement`,
    )
      .then(setFormats)
      .catch(() => {});
    loadHistory();
    api<Record<string, PayOp[]>>(
      `/organizations/${orgId}/payment-orders/operations`,
    )
      .then(setOps)
      .catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orgId]);

  const send = (dryRun: boolean) =>
    run(async () => {
      if (!accountId || !formatId || !file)
        throw new Error("Alegeți contul, formatul băncii și fișierul");
      const res = await api<BankImport>(
        `/organizations/${orgId}/bank-imports`,
        {
          method: "POST",
          body: {
            bank_account_id: accountId,
            format_id: formatId,
            file_name: file.name,
            content_base64: toBase64(await file.arrayBuffer()),
            dry_run: dryRun,
          },
        },
      );
      setResult(res);
      if (!dryRun) loadHistory();
      return dryRun
        ? `Previzualizare: ${res.rows_created} rânduri noi, ${res.rows_skipped} duplicate.`
        : `Importat: ${res.rows_created} rânduri noi, ${res.rows_skipped} sărite (duplicate), ${res.rows_failed} cu erori.`;
    });

  const sendBatch = (dryRun: boolean) =>
    run(async () => {
      if (!accountId || !formatId || batchFiles.length === 0)
        throw new Error("Alegeți contul, formatul băncii și fișierele");
      const files = await Promise.all(
        batchFiles.map(async (f) => ({
          file_name: f.name,
          content_base64: toBase64(await f.arrayBuffer()),
        })),
      );
      const res = await api<BatchResult>(
        `/organizations/${orgId}/bank-imports/batch`,
        {
          method: "POST",
          body: {
            bank_account_id: accountId,
            format_id: formatId,
            files,
            dry_run: dryRun,
          },
        },
      );
      setBatch(res);
      if (!dryRun) loadHistory();
      return `${dryRun ? "Previzualizare lot" : "Lot importat"}: ${res.imported} fișiere importate, ${res.duplicates} duplicate, ${res.failed} cu erori; ${res.rows_created} rânduri noi.`;
    });

  const open = (id: string) =>
    run(async () => {
      const res = await api<BankImport>(
        `/organizations/${orgId}/bank-imports/${id}`,
      );
      setResult(res);
      setChoice({});
      setPicked({});
    });

  const act = (kind: "post" | "unpost") =>
    run(async () => {
      if (!result) return;
      const ids = result.transactions
        .filter((t) => picked[t.id] && t.is_posted === (kind === "unpost"))
        .map((t) => t.id);
      if (ids.length === 0)
        throw new Error(
          kind === "post"
            ? "Bifați rândurile de înregistrat"
            : "Bifați rândurile înregistrate",
        );
      const body =
        kind === "post"
          ? {
              items: ids.map((id) => ({
                transaction_id: id,
                grant_id: choice[id]?.grant || null,
                counterparty_id: choice[id]?.cp || null,
                exchange_rate: choice[id]?.rate ? choice[id]!.rate : null,
                operation: choice[id]?.op || null,
                account_id: choice[id]?.acc || null,
              })),
            }
          : { transaction_ids: ids };
      const out = await api<BankPostResult[]>(
        `/organizations/${orgId}/bank-imports/${result.id}/${kind}`,
        {
          method: "POST",
          body,
        },
      );
      const failed = out.filter((r) => !r.ok);
      const fresh = await api<BankImport>(
        `/organizations/${orgId}/bank-imports/${result.id}`,
      );
      setResult(fresh);
      setPicked({});
      if (failed.length) throw new Error(failed.map((f) => f.error).join("; "));
      return `${out.length} rânduri ${kind === "post" ? "înregistrate" : "anulate"}.`;
    });

  const saved = result && !result.dry_run;
  return (
    <>
      <h1>Import extras bancar</h1>
      <Messages error={error} info={info} />
      {allowed && (
        <div className="form">
          <label htmlFor="i-acc">Cont bancar</label>
          <select
            id="i-acc"
            value={accountId}
            onChange={(e) => setAccountId(e.target.value)}
          >
            <option value="" />
            {catalogs.bankAccounts.map((b) => (
              <option key={b.id} value={b.id}>
                {b.iban} {b.bank_name ?? ""}
              </option>
            ))}
          </select>
          <label htmlFor="i-fmt">Format</label>
          <select
            id="i-fmt"
            value={formatId}
            onChange={(e) => setFormatId(e.target.value)}
          >
            <option value="" />
            {formats.map((f) => (
              <option key={f.id} value={f.id}>
                {f.bank_name} ({f.file_type})
              </option>
            ))}
          </select>
          <label htmlFor="i-file">Fișier</label>
          <input
            id="i-file"
            type="file"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
          <div className="bar">
            <button className="b" disabled={busy} onClick={() => send(true)}>
              Previzualizare
            </button>
            <button
              className="b primary"
              disabled={busy}
              onClick={() => send(false)}
            >
              Importă
            </button>
          </div>
          <label htmlFor="i-files">Lot de fișiere (mai multe luni)</label>
          <input
            id="i-files"
            type="file"
            multiple
            onChange={(e) => setBatchFiles(Array.from(e.target.files ?? []))}
          />
          <div className="bar">
            <button
              className="b"
              disabled={busy}
              onClick={() => sendBatch(true)}
            >
              Previzualizare lot
            </button>
            <button
              className="b primary"
              disabled={busy}
              onClick={() => sendBatch(false)}
            >
              Importă lotul
            </button>
          </div>
        </div>
      )}
      {batch && (
        <section>
          <h2>{batch.dry_run ? "Previzualizare lot" : "Raportul lotului"}</h2>
          <table className="grid">
            <thead>
              <tr>
                <th>Fișier</th>
                <th>Stare</th>
                <th>Perioada</th>
                <th className="num">Rânduri</th>
                <th className="num">Noi</th>
                <th className="num">Duplicate</th>
                <th className="num">Erori</th>
                <th className="num">Sold inițial</th>
                <th className="num">Sold final</th>
                <th>Observații</th>
              </tr>
            </thead>
            <tbody>
              {batch.reports.map((r) => (
                <tr key={r.index}>
                  <td>{r.file_name}</td>
                  <td>{FILE_STATUS[r.status]}</td>
                  <td>
                    {r.date_from
                      ? `${day(r.date_from)} – ${day(r.date_to)}`
                      : ""}
                  </td>
                  <td className="num">{r.rows_total}</td>
                  <td className="num">{r.rows_created}</td>
                  <td className="num">{r.rows_duplicate}</td>
                  <td className="num">{r.rows_failed}</td>
                  <td className="num">
                    {r.opening_balance ? money(r.opening_balance) : ""}
                  </td>
                  <td className="num">
                    {r.closing_balance ? money(r.closing_balance) : ""}
                  </td>
                  <td
                    className={
                      r.status === "error" || r.warnings.length
                        ? "error"
                        : "muted"
                    }
                  >
                    {[
                      r.message,
                      ...r.warnings,
                      ...r.errors.map((e) =>
                        typeof e === "string" ? e : JSON.stringify(e),
                      ),
                    ]
                      .filter(Boolean)
                      .join("; ")}
                    {r.balance_checked &&
                      r.status !== "error" &&
                      !r.warnings.length &&
                      " sold controlat ✔"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
      {result && (
        <section>
          <h2>{result.dry_run ? "Previzualizare" : "Rezultat"}</h2>
          {result.errors.length > 0 && (
            <div className="error">
              {result.errors
                .map((e) => (typeof e === "string" ? e : JSON.stringify(e)))
                .join("; ")}
            </div>
          )}
          <table className="grid">
            <thead>
              <tr>
                {saved && allowed && (
                  <th>
                    <Checkbox
                      aria-label="Bifează toate rândurile"
                      title="Bifează toate"
                      checked={
                        result.transactions.length > 0 &&
                        result.transactions.every((t) => picked[t.id])
                      }
                      onChange={(e) =>
                        setPicked(
                          Object.fromEntries(
                            result.transactions.map((t) => [
                              t.id,
                              e.target.checked,
                            ]),
                          ),
                        )
                      }
                    />
                  </th>
                )}
                <th>Data</th>
                <th>Nr.</th>
                <th>D/C</th>
                <th title="Numele plătitorului / beneficiarului, așa cum e scris în extras">
                  Din extras
                </th>
                <th className="num">Suma</th>
                <th>Valuta</th>
                <th>Destinația</th>
                {!saved && <th>Potrivire</th>}
                {saved && allowed && (
                  <>
                    <th>Operațiunea</th>
                    <th title="Contul corespondent: se completează singur după operațiune; îl puteți schimba">
                      Cont corespondent
                    </th>
                    <th>Dt</th>
                    <th>Kt</th>
                    <th title="Firma sau persoana din catalogul programului căreia i se atribuie plata (subcontoul). Se găsește singură după IDNO / IBAN; dacă lipsește, alegeți-o">
                      Contrapartida (catalog) ⓘ
                    </th>
                    {catalogs.grants.length > 0 && <th>Grant</th>}
                    <th>Curs</th>
                    <th>Stare</th>
                  </>
                )}
              </tr>
            </thead>
            <tbody>
              {result.transactions.map((t) => (
                <tr key={t.id}>
                  {saved && allowed && (
                    <td>
                      <Checkbox
                        aria-label="Alege rândul"
                        checked={!!picked[t.id]}
                        onChange={(e) =>
                          setPicked({ ...picked, [t.id]: e.target.checked })
                        }
                      />
                    </td>
                  )}
                  <td>{day(t.tx_date)}</td>
                  <td>{t.doc_number}</td>
                  <td>{t.direction === "outgoing" ? "Plată" : "Încasare"}</td>
                  <td>{t.counterparty_name}</td>
                  <td className="num">{money(t.amount)}</td>
                  <td>{t.currency}</td>
                  <td>{t.purpose}</td>
                  {!saved && (
                    <td>{t.match ? (MATCH[t.match] ?? t.match) : ""}</td>
                  )}
                  {saved && allowed && (
                    <>
                      <td>
                        <select
                          aria-label="Operațiunea"
                          disabled={t.is_posted}
                          value={choice[t.id]?.op ?? t.operation ?? ""}
                          onChange={(e) =>
                            setChoice({
                              ...choice,
                              [t.id]: {
                                ...choice[t.id],
                                op: e.target.value,
                                acc: "",
                              },
                            })
                          }
                        >
                          {!t.operation && (
                            <option value="">
                              furnizor / tranșă (implicit)
                            </option>
                          )}
                          {(ops[t.direction] ?? []).map((o) => (
                            <option key={o.code} value={o.code}>
                              {o.label}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td>
                        {(() => {
                          const code = choice[t.id]?.op ?? t.operation ?? "";
                          const op = (ops[t.direction] ?? []).find(
                            (o) => o.code === code,
                          );
                          if (!op?.explicit)
                            return <span className="muted">după regulă</span>;
                          const def =
                            catalogs.accounts.find(
                              (a) => a.code === op.default_account,
                            )?.id ?? "";
                          const changedOp =
                            choice[t.id]?.op !== undefined &&
                            choice[t.id]?.op !== t.operation;
                          return (
                            <select
                              aria-label="Cont corespondent"
                              disabled={t.is_posted}
                              value={
                                choice[t.id]?.acc ||
                                (changedOp ? def : t.account_id || def)
                              }
                              onChange={(e) =>
                                setChoice({
                                  ...choice,
                                  [t.id]: {
                                    ...choice[t.id],
                                    acc: e.target.value,
                                  },
                                })
                              }
                            >
                              <option value="">—</option>
                              {catalogs.accounts
                                .filter((a) => !a.is_group)
                                .map((a) => (
                                  <option key={a.id} value={a.id}>
                                    {a.code} {a.name}
                                  </option>
                                ))}
                            </select>
                          );
                        })()}
                      </td>
                      <td>
                        <b>
                          {choice[t.id]?.op || choice[t.id]?.acc
                            ? "…"
                            : t.debit_account}
                        </b>
                      </td>
                      <td>
                        <b>
                          {choice[t.id]?.op || choice[t.id]?.acc
                            ? "…"
                            : t.credit_account}
                        </b>
                        {t.posting_error && !t.is_posted && (
                          <div className="bad" title={t.posting_error}>
                            ⚠ {t.posting_error}
                          </div>
                        )}
                      </td>
                      <td>
                        <select
                          aria-label="Contrapartidă"
                          disabled={t.is_posted}
                          value={choice[t.id]?.cp ?? t.counterparty_id ?? ""}
                          onChange={(e) =>
                            setChoice({
                              ...choice,
                              [t.id]: { ...choice[t.id], cp: e.target.value },
                            })
                          }
                        >
                          <option value="" />
                          {catalogs.counterparties.map((c) => (
                            <option key={c.id} value={c.id}>
                              {c.name}
                            </option>
                          ))}
                        </select>
                      </td>
                      {catalogs.grants.length > 0 && (
                        <td>
                          <select
                            aria-label="Grant"
                            disabled={t.is_posted}
                            value={choice[t.id]?.grant ?? t.grant_id ?? ""}
                            onChange={(e) =>
                              setChoice({
                                ...choice,
                                [t.id]: {
                                  ...choice[t.id],
                                  grant: e.target.value,
                                },
                              })
                            }
                          >
                            <option value="" />
                            {catalogs.grants.map((g) => (
                              <option key={g.id} value={g.id}>
                                {g.code}
                              </option>
                            ))}
                          </select>
                        </td>
                      )}
                      <td>
                        {t.currency && t.currency !== "MDL" && !t.is_posted && (
                          <input
                            aria-label="Curs BNM"
                            size={7}
                            placeholder="curs BNM"
                            value={choice[t.id]?.rate ?? ""}
                            onChange={(e) =>
                              setChoice({
                                ...choice,
                                [t.id]: {
                                  ...choice[t.id],
                                  rate: e.target.value,
                                },
                              })
                            }
                          />
                        )}
                      </td>
                      <td>{t.is_posted ? "înregistrat" : "ciornă"}</td>
                    </>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
          {saved && allowed && (
            <div className="bar">
              <button
                className="b primary"
                disabled={busy}
                onClick={() => act("post")}
              >
                Înregistrează rândurile bifate
              </button>
              <button
                className="b"
                disabled={busy}
                onClick={() => act("unpost")}
              >
                Anulează înregistrarea
              </button>
            </div>
          )}
        </section>
      )}
      <section>
        <h2>Importuri anterioare</h2>
        <table className="grid">
          <thead>
            <tr>
              <th>Data</th>
              <th>Fișier</th>
              <th className="num">Total</th>
              <th className="num">Create</th>
              <th className="num">Duplicate</th>
              <th className="num">Erori</th>
            </tr>
          </thead>
          <tbody>
            {history.map((h) => (
              <tr key={h.id}>
                <td>{day(h.imported_at)}</td>
                <td>
                  <button className="link" onClick={() => open(h.id)}>
                    {h.file_name ?? "extras"}
                  </button>
                </td>
                <td className="num">{h.rows_total}</td>
                <td className="num">{h.rows_created}</td>
                <td className="num">{h.rows_skipped}</td>
                <td className="num">{h.rows_failed}</td>
              </tr>
            ))}
            {history.length === 0 && (
              <tr>
                <td colSpan={6} className="muted">
                  Nu sunt importuri.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </section>
    </>
  );
}
