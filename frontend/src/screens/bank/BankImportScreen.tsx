import { AccountOptions, SubaccountHint } from "../../lib/accountOptions";
import { accountByCode } from "../../lib/invoiceNumber";
import { Fragment, useEffect, useState } from "react";
import { api } from "../../api/client";
import type {
  BankFormat,
  BankImport,
  BankPostResult,
  BankTransaction,
} from "../../api/types";
import { useCatalogs } from "../../catalog/useCatalogs";
import { useAction } from "../../lib/useAction";
import { day, money } from "../../lib/format";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";
import { Checkbox } from "../../components/Checkbox";
import type { PayOp } from "../PaymentForm";

const MATCH: Record<string, string> = {
  exported_order: "ordin exportat",
  existing_order: "deja înregistrată",
  corrected_order: "din 1C, suma corectată după extras",
  onec_year: "an ținut în 1C",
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

  // un singur cont / o singură bancă: se aleg singure; altfel se ține minte formatul folosit ultima dată pe cont
  useEffect(() => {
    if (!accountId && catalogs.bankAccounts.length === 1)
      setAccountId(catalogs.bankAccounts[0].id);
  }, [catalogs.bankAccounts, accountId]);
  useEffect(() => {
    if (formatId || !formats.length) return;
    const last = accountId
      ? localStorage.getItem(`contahub.bankfmt.${accountId}`)
      : null;
    if (last && formats.some((f) => f.id === last)) setFormatId(last);
    else if (formats.length === 1) setFormatId(formats[0].id);
  }, [formats, accountId, formatId]);
  useEffect(() => {
    if (accountId && formatId)
      localStorage.setItem(`contahub.bankfmt.${accountId}`, formatId);
  }, [accountId, formatId]);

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
      setChoice({});
      setPicked({});
      if (!dryRun) {
        loadHistory();
        // rândurile rămân ciorne: se arată imediat, gata de verificat
        if (res.id && !res.dry_run)
          setResult(
            await api<BankImport>(
              `/organizations/${orgId}/bank-imports/${res.id}`,
            ),
          );
      }
      return dryRun
        ? `Fișierul se citește bine: ${res.rows_created} rânduri noi, ${res.rows_skipped} existau deja. Nimic nu s-a salvat.`
        : `Extrasul e încărcat: ${res.rows_created} rânduri noi${res.rows_skipped ? `, ${res.rows_skipped} existau deja` : ""}${res.rows_failed ? `, ${res.rows_failed} cu erori` : ""}. Verificați-le mai jos.`;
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

  const act = (kind: "post" | "unpost", only?: string[]) =>
    run(async () => {
      if (!result) return;
      const ids = result.transactions
        .filter(
          (t) =>
            (only ? only.includes(t.id) : picked[t.id]) &&
            t.is_posted === (kind === "unpost"),
        )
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
      if (kind === "post") {
        const okIds = new Set(
          out.filter((r) => r.ok).map((r) => r.transaction_id),
        );
        setChoice((c) =>
          Object.fromEntries(Object.entries(c).filter(([k]) => !okIds.has(k))),
        );
      }
      if (failed.length) throw new Error(failed.map((f) => f.error).join("; "));
      const n = out.length - failed.length;
      return `${n === 1 ? "1 rând" : `${n} rânduri`} ${kind === "post" ? (n === 1 ? "înregistrat" : "înregistrate") : "cu înregistrarea anulată"}.`;
    });
  const postIds = (ids: string[]) => act("post", ids);

  const saved = result && !result.dry_run;
  return (
    <>
      <h1>Import extras bancar</h1>
      <ol className="import-steps">
        <li className={result || batch ? "done" : "now"}>
          <span>1</span>Alegeți contul și fișierul
        </li>
        <li className={saved ? "now" : ""}>
          <span>2</span>Verificați rândurile (corectați ce e cu ⚠)
        </li>
        <li
          className={
            saved && result.transactions.every((t) => t.is_posted) ? "done" : ""
          }
        >
          <span>3</span>Înregistrați
        </li>
      </ol>
      <Messages error={error} info={info} />
      {allowed && (
        <div className="form import-form">
          <label htmlFor="i-acc">Contul bancar</label>
          <select
            id="i-acc"
            value={accountId}
            onChange={(e) => setAccountId(e.target.value)}
          >
            <option value="">— alegeți —</option>
            {catalogs.bankAccounts.map((b) => (
              <option key={b.id} value={b.id}>
                {b.bank_name ?? ""} {b.iban} ({b.currency})
              </option>
            ))}
          </select>
          <label htmlFor="i-fmt">Banca (formatul fișierului)</label>
          <select
            id="i-fmt"
            value={formatId}
            onChange={(e) => setFormatId(e.target.value)}
          >
            <option value="">— alegeți —</option>
            {formats.map((f) => (
              <option key={f.id} value={f.id}>
                {f.bank_name} ({f.file_type})
              </option>
            ))}
          </select>
          <label htmlFor="i-file">
            Fișierul extrasului (unul sau mai multe)
          </label>
          <input
            id="i-file"
            type="file"
            multiple
            onChange={(e) => {
              const fs = Array.from(e.target.files ?? []);
              setFile(fs.length === 1 ? fs[0] : null);
              setBatchFiles(fs.length > 1 ? fs : []);
            }}
          />
          <div className="bar full">
            <button
              className="b primary big"
              disabled={
                busy ||
                !accountId ||
                !formatId ||
                (!file && batchFiles.length === 0)
              }
              onClick={() =>
                batchFiles.length > 1 ? sendBatch(false) : send(false)
              }
            >
              ⤓ Încarcă extrasul și arată rândurile
            </button>
            <button
              className="b"
              disabled={busy}
              title="Citește fișierul fără să salveze nimic: vedeți ce ar intra"
              onClick={() =>
                batchFiles.length > 1 ? sendBatch(true) : send(true)
              }
            >
              Doar verifică fișierul
            </button>
            <span className="muted small">
              Rândurile intră ca ciorne: nimic nu ajunge în contabilitate până
              nu apăsați „Înregistrează”. Același extras încărcat a doua oară nu
              se dublează.
            </span>
          </div>
        </div>
      )}
      {batch && (
        <section>
          <h2>
            {batch.dry_run ? "Verificarea fișierelor" : "Fișierele încărcate"}
          </h2>
          <table className="grid">
            <thead>
              <tr>
                <th>Fișier</th>
                <th>Stare</th>
                <th>Perioada</th>
                <th className="num">Rânduri</th>
                <th className="num">Noi</th>
                <th className="num">Existau deja</th>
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
          {!batch.dry_run && (
            <p className="muted">
              Deschideți fiecare extras din „Importuri anterioare” de mai jos ca
              să-i verificați și înregistrați rândurile.
            </p>
          )}
        </section>
      )}
      {result && (
        <Review
          result={result}
          saved={!!saved}
          allowed={allowed}
          busy={busy}
          ops={ops}
          choice={choice}
          setChoice={setChoice}
          picked={picked}
          setPicked={setPicked}
          post={postIds}
          unpost={(ids) => act("unpost", ids)}
        />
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

type Choice = {
  grant?: string;
  cp?: string;
  rate?: string;
  op?: string;
  acc?: string;
};
type Filter = "all" | "check" | "ready" | "posted";

/** Verificarea extrasului: sumar, filtre, rânduri scurte și corectarea rândului ales chiar sub el. */
function Review({
  result,
  saved,
  allowed,
  busy,
  ops,
  choice,
  setChoice,
  picked,
  setPicked,
  post,
  unpost,
}: {
  result: BankImport;
  saved: boolean;
  allowed: boolean;
  busy: boolean;
  ops: Record<string, PayOp[]>;
  choice: Record<string, Choice>;
  setChoice: (c: Record<string, Choice>) => void;
  picked: Record<string, boolean>;
  setPicked: (p: Record<string, boolean>) => void;
  post: (ids: string[]) => Promise<void>;
  unpost: (ids: string[]) => Promise<void>;
}) {
  const { orgId } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const [filter, setFilter] = useState<Filter>("all");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const tx = result.transactions;
  const cpName = (id: string | null | undefined) =>
    catalogs.counterparties.find((c) => c.id === id)?.name;
  const changed = (t: BankTransaction) => {
    const c = choice[t.id];
    return !!c && Object.values(c).some((v) => v !== undefined && v !== "");
  };
  // partenerul lipsă se cere doar unde operația are nevoie de el (furnizor, client, avans etc.)
  const needsCp = (t: BankTransaction) => {
    const code = choice[t.id]?.op ?? t.operation ?? "";
    const op = (ops[t.direction] ?? []).find((o) => o.code === code);
    return code === "" || !!op?.needs.includes("counterparty");
  };
  const noCp = (t: BankTransaction) =>
    needsCp(t) && !(choice[t.id]?.cp ?? t.counterparty_id);
  const isCheck = (t: BankTransaction) =>
    !t.is_posted &&
    (noCp(t) ||
      (!changed(t) &&
        (!!t.posting_error || !t.debit_account || !t.credit_account)));
  const isReady = (t: BankTransaction) => !t.is_posted && !isCheck(t);
  const count = {
    all: tx.length,
    check: tx.filter(isCheck).length,
    ready: tx.filter(isReady).length,
    posted: tx.filter((t) => t.is_posted).length,
  };
  const sum = (dir: string) =>
    String(
      tx
        .filter((t) => t.direction === dir)
        .reduce((s, t) => s + Number(t.amount || 0), 0),
    );
  const norm = (x: string | null | undefined) =>
    (x ?? "")
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase();
  const shown = tx.filter(
    (t) =>
      (filter === "all" ||
        (filter === "check" && isCheck(t)) ||
        (filter === "ready" && isReady(t)) ||
        (filter === "posted" && t.is_posted)) &&
      (!q.trim() ||
        norm(
          `${t.doc_number} ${t.counterparty_name} ${cpName(t.counterparty_id)} ${t.purpose} ${t.amount}`,
        ).includes(norm(q.trim()))),
  );
  const set = (id: string, patch: Choice) =>
    setChoice({ ...choice, [id]: { ...choice[id], ...patch } });
  const next = (id: string) => {
    const i = shown.findIndex((t) => t.id === id);
    const n = shown.slice(i + 1).find((t) => !t.is_posted);
    setOpen(n?.id ?? null);
  };
  const ready = tx.filter(isReady).map((t) => t.id);
  const pickedIds = tx.filter((t) => picked[t.id]).map((t) => t.id);

  if (!saved)
    return (
      <section>
        <h2>Ce conține fișierul (nimic nu s-a salvat)</h2>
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
              <th>Data</th>
              <th>Nr.</th>
              <th>Partener (din extras)</th>
              <th>Destinația</th>
              <th className="num">Încasare</th>
              <th className="num">Plată</th>
              <th>Legătura găsită</th>
            </tr>
          </thead>
          <tbody>
            {tx.map((t) => (
              <tr key={t.id}>
                <td>{day(t.tx_date)}</td>
                <td>{t.doc_number}</td>
                <td>{t.counterparty_name}</td>
                <td className="ellipsis" title={t.purpose ?? ""}>
                  {t.purpose}
                </td>
                <td className="num in">
                  {t.direction === "incoming" ? money(t.amount) : ""}
                </td>
                <td className="num out">
                  {t.direction === "outgoing" ? money(t.amount) : ""}
                </td>
                <td className="muted">
                  {t.match ? (MATCH[t.match] ?? t.match) : ""}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    );

  return (
    <section className="bank-review">
      <h2>
        {result.file_name ?? "Extras"}{" "}
        <span className="muted small">— verificați și înregistrați</span>
      </h2>
      {result.errors.length > 0 && (
        <div className="error">
          Rânduri care nu s-au putut citi:{" "}
          {result.errors
            .map((e) => (typeof e === "string" ? e : JSON.stringify(e)))
            .join("; ")}
        </div>
      )}
      <div className="review-sum">
        <div>
          <small>Rânduri</small>
          <b>{tx.length}</b>
        </div>
        <div>
          <small>Încasări</small>
          <b className="in">{money(sum("incoming"))}</b>
        </div>
        <div>
          <small>Plăți</small>
          <b className="out">{money(sum("outgoing"))}</b>
        </div>
        <div className={count.check ? "warn" : ""}>
          <small>De verificat</small>
          <b>{count.check}</b>
        </div>
        <div>
          <small>Gata de înregistrat</small>
          <b>{count.ready}</b>
        </div>
        <div>
          <small>Înregistrate</small>
          <b>{count.posted}</b>
        </div>
      </div>
      <div className="hub-filters">
        <div className="chips">
          {(
            [
              ["all", "Toate"],
              ["check", "⚠ De verificat"],
              ["ready", "✓ Gata"],
              ["posted", "Înregistrate"],
            ] as [Filter, string][]
          ).map(([k, l]) => (
            <button
              key={k}
              className={filter === k ? "on" : ""}
              onClick={() => setFilter(k)}
            >
              {l} <b>{count[k]}</b>
            </button>
          ))}
        </div>
        <span className="grow" />
        <input
          className="search"
          placeholder="🔍 Caută: partener, destinație, sumă"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          aria-label="Caută în extras"
        />
      </div>
      {allowed && (
        <div className="bar">
          <button
            className="b primary big"
            disabled={busy || !ready.length}
            onClick={() => post(ready)}
          >
            ✓ Înregistrează toate cele gata ({ready.length})
          </button>
          {pickedIds.length > 0 && (
            <>
              <button
                className="b"
                disabled={busy}
                onClick={() => post(pickedIds)}
              >
                Înregistrează bifatele ({pickedIds.length})
              </button>
              <button
                className="b"
                disabled={busy}
                onClick={() => unpost(pickedIds)}
              >
                Anulează înregistrarea bifatelor
              </button>
            </>
          )}
          <span className="muted small">
            Apăsați pe un rând ca să-l vedeți întreg și să-l corectați.
          </span>
        </div>
      )}
      <table className="grid hub-grid review-grid">
        <thead>
          <tr>
            {allowed && (
              <th style={{ width: 28 }}>
                <Checkbox
                  aria-label="Bifează toate rândurile afișate"
                  checked={shown.length > 0 && shown.every((t) => picked[t.id])}
                  onChange={(e) =>
                    setPicked({
                      ...picked,
                      ...Object.fromEntries(
                        shown.map((t) => [t.id, e.target.checked]),
                      ),
                    })
                  }
                />
              </th>
            )}
            <th>Data</th>
            <th>Partener</th>
            <th>Destinația plății</th>
            <th className="num">Încasare</th>
            <th className="num">Plată</th>
            <th>Formula</th>
            <th>Starea</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((t) => {
            const name = cpName(choice[t.id]?.cp ?? t.counterparty_id);
            const st = t.is_posted
              ? ["posted", "Înregistrat"]
              : changed(t)
                ? ["draft", "Corectat"]
                : isCheck(t)
                  ? ["marked", "⚠ De verificat"]
                  : ["ready", "✓ Gata"];
            return (
              <Fragment key={t.id}>
                <tr
                  className={`${open === t.id ? "sel" : ""} ${isCheck(t) ? "row-warn" : ""}`}
                  onClick={() => setOpen(open === t.id ? null : t.id)}
                >
                  {allowed && (
                    <td onClick={(e) => e.stopPropagation()}>
                      <Checkbox
                        aria-label="Alege rândul"
                        checked={!!picked[t.id]}
                        onChange={(e) =>
                          setPicked({ ...picked, [t.id]: e.target.checked })
                        }
                      />
                    </td>
                  )}
                  <td>
                    {day(t.tx_date)}
                    {t.doc_number && (
                      <div className="muted small">nr. {t.doc_number}</div>
                    )}
                  </td>
                  <td>
                    {name ? (
                      <b>{name}</b>
                    ) : !needsCp(t) ? (
                      <span className="muted">
                        {t.counterparty_name || "—"}
                      </span>
                    ) : (
                      <span className="error-text">
                        ⚠ {t.counterparty_name || "fără nume"}
                      </span>
                    )}
                    {name &&
                      t.counterparty_name &&
                      norm(name) !== norm(t.counterparty_name) && (
                        <div className="muted small">
                          în extras: {t.counterparty_name}
                        </div>
                      )}
                  </td>
                  <td className="ellipsis" title={t.purpose ?? ""}>
                    {t.purpose}
                  </td>
                  <td className="num in">
                    {t.direction === "incoming" ? money(t.amount) : ""}
                    {t.direction === "incoming" &&
                    t.currency &&
                    t.currency !== "MDL"
                      ? ` ${t.currency}`
                      : ""}
                  </td>
                  <td className="num out">
                    {t.direction === "outgoing" ? money(t.amount) : ""}
                    {t.direction === "outgoing" &&
                    t.currency &&
                    t.currency !== "MDL"
                      ? ` ${t.currency}`
                      : ""}
                  </td>
                  <td>
                    {changed(t) ? (
                      <span className="muted small">
                        se calculează la înregistrare
                      </span>
                    ) : t.debit_account && t.credit_account ? (
                      <b>
                        Dt {t.debit_account} → Kt {t.credit_account}
                      </b>
                    ) : (
                      <span className="muted">—</span>
                    )}
                    {t.posting_error && !t.is_posted && !changed(t) && (
                      <div className="error-text small">
                        ⚠ {t.posting_error}
                      </div>
                    )}
                  </td>
                  <td>
                    <span className={`pill st-${st[0]}`}>{st[1]}</span>
                  </td>
                </tr>
                {open === t.id && (
                  <tr className="review-edit">
                    <td colSpan={allowed ? 8 : 7}>
                      <Editor
                        t={t}
                        c={choice[t.id] ?? {}}
                        ops={ops[t.direction] ?? []}
                        allowed={allowed}
                        busy={busy}
                        set={(patch) => set(t.id, patch)}
                        reset={() => {
                          const n = { ...choice };
                          delete n[t.id];
                          setChoice(n);
                        }}
                        post={async () => {
                          await post([t.id]);
                          next(t.id);
                        }}
                        unpost={() => unpost([t.id])}
                        skip={() => next(t.id)}
                      />
                    </td>
                  </tr>
                )}
              </Fragment>
            );
          })}
          {!shown.length && (
            <tr>
              <td colSpan={8} className="empty">
                {filter === "check"
                  ? "Nimic de verificat. 👍"
                  : "Nu sunt rânduri."}
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </section>
  );
}

function Editor({
  t,
  c,
  ops,
  allowed,
  busy,
  set,
  reset,
  post,
  unpost,
  skip,
}: {
  t: BankTransaction;
  c: Choice;
  ops: PayOp[];
  allowed: boolean;
  busy: boolean;
  set: (p: Choice) => void;
  reset: () => void;
  post: () => Promise<void>;
  unpost: () => Promise<void>;
  skip: () => void;
}) {
  const { orgId } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const code = c.op ?? t.operation ?? "";
  const op = ops.find((o) => o.code === code);
  const def = accountByCode(catalogs.accounts, op?.default_account)?.id ?? "";
  const changedOp = c.op !== undefined && c.op !== t.operation;
  const ro = !allowed || t.is_posted;
  return (
    <div className="review-editor">
      <div className="review-info">
        <div>
          <small>
            {t.direction === "outgoing" ? "Plată" : "Încasare"} din{" "}
            {day(t.tx_date)}
          </small>
          <br />
          <b className="big">
            {money(t.amount)} {t.currency ?? "MDL"}
          </b>
        </div>
        <div>
          <small>Partenerul, cum e scris în extras</small>
          <div>{t.counterparty_name || "—"}</div>
          {t.counterparty_iban && (
            <div className="muted small">IBAN {t.counterparty_iban}</div>
          )}
        </div>
        <div className="grow">
          <small>Destinația plății (tot textul)</small>
          <div>{t.purpose || "—"}</div>
        </div>
      </div>
      <div className="review-fields">
        <label>
          Ce fel de plată e
          <select
            value={code}
            disabled={ro}
            onChange={(e) => set({ op: e.target.value, acc: "" })}
          >
            {!t.operation && (
              <option value="">furnizor / client (obișnuit)</option>
            )}
            {ops.map((o) => (
              <option key={o.code} value={o.code}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Partenerul din catalog
          <select
            value={c.cp ?? t.counterparty_id ?? ""}
            disabled={ro}
            onChange={(e) => set({ cp: e.target.value })}
          >
            <option value="">— alegeți —</option>
            {catalogs.counterparties.map((x) => (
              <option key={x.id} value={x.id}>
                {x.name}
              </option>
            ))}
          </select>
        </label>
        {op?.explicit && (
          <label>
            Contul corespondent
            <select
              value={c.acc || (changedOp ? def : t.account_id || def)}
              disabled={ro}
              onChange={(e) => set({ acc: e.target.value })}
            >
              <option value="">—</option>
              <AccountOptions accounts={catalogs.accounts} />
            </select>
            <SubaccountHint
              accounts={catalogs.accounts}
              id={c.acc || (changedOp ? def : t.account_id || def)}
            />
          </label>
        )}
        {catalogs.grants.length > 0 && (
          <label>
            Grantul
            <select
              value={c.grant ?? t.grant_id ?? ""}
              disabled={ro}
              onChange={(e) => set({ grant: e.target.value })}
            >
              <option value="" />
              {catalogs.grants.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.code}
                </option>
              ))}
            </select>
          </label>
        )}
        {t.currency && t.currency !== "MDL" && (
          <label>
            Cursul BNM
            <input
              placeholder="ex. 19,2500"
              value={c.rate ?? ""}
              disabled={ro}
              onChange={(e) => set({ rate: e.target.value.replace(",", ".") })}
            />
          </label>
        )}
      </div>
      {t.posting_error && !t.is_posted && (
        <p className="error-text">⚠ {t.posting_error}</p>
      )}
      {allowed && (
        <div className="bar">
          {!t.is_posted ? (
            <button className="b primary big" disabled={busy} onClick={post}>
              ✓ Înregistrează rândul și treci la următorul
            </button>
          ) : (
            <button className="b" disabled={busy} onClick={unpost}>
              Anulează înregistrarea
            </button>
          )}
          <button className="b" onClick={skip}>
            Următorul ▸
          </button>
          {!t.is_posted && Object.keys(c).length > 0 && (
            <button className="b" onClick={reset}>
              ↺ Renunță la corecturi
            </button>
          )}
        </div>
      )}
    </div>
  );
}
