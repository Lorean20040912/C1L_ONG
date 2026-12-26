import { useCallback, useEffect, useRef, useState } from "react";
import { api, downloadFile } from "../../api/client";
import { day, money } from "../../lib/format";
import { onDocumentsChanged } from "../../lib/events";
import { useAction } from "../../lib/useAction";
import {
  ADMIN_ROLES,
  POSTING_ROLES,
  can,
  newId,
  useShell,
} from "../../shell/tabs";
import { Messages } from "../admin/Messages";
import { ScannedDocuments } from "../fix6/ScannedDocuments";
import { PostingView } from "../PostingView";
import { DriveModal } from "./DriveModal";
import {
  EfacturaModal,
  PORTAL,
  canTake,
  isoDay,
  monthsAgo,
  type RemoteOut,
} from "./EfacturaModal";
import { LocalModal } from "./LocalModal";

type Side = "purchase" | "sales";
interface Row {
  id: string;
  number: string | null;
  date: string | null;
  partner: string | null;
  total: string | null;
  currency: string;
  balance?: string;
  state: string;
  state_label: string;
  source: "scan" | "efactura" | "manual";
  has_file: boolean;
  file_name?: string | null;
  is_invoice: boolean;
  efactura: string | null;
  kind_label?: string;
}
interface Hub {
  rows: Row[];
  counts: Record<string, number>;
  all: number;
  states: Record<string, string>;
  total_mdl: string;
}
interface Line {
  description: string;
  quantity: string | null;
  unit: string | null;
  unit_price: string | null;
  vat_rate: string | null;
  amount: string;
  total?: string;
}

const SOURCE: Record<Row["source"], { icon: string; label: string }> = {
  scan: { icon: "📷", label: "scanată (AI)" },
  efactura: { icon: "🧾", label: "din e-Factura" },
  manual: { icon: "✍", label: "introdusă de mână" },
};
/** starea unei facturi (la singular), pe rând */
const ONE: Record<string, string> = {
  draft: "De verificat",
  unposted: "Neînregistrată",
  posted: "Înregistrată",
  unpaid: "Neachitată",
  paid: "Achitată",
  cancelled: "Anulată",
  marked: "Marcată pentru ștergere",
};
const num = (v: string | null | undefined) =>
  v === null || v === undefined || v === "" ? "" : String(Number(v));
const PERIODS: { id: string; label: string; from: () => string }[] = [
  {
    id: "m1",
    label: "Luna aceasta",
    from: () => isoDay(new Date()).slice(0, 8) + "01",
  },
  { id: "m3", label: "3 luni", from: () => monthsAgo(3) },
  { id: "m12", label: "12 luni", from: () => monthsAgo(12) },
  { id: "all", label: "Toate", from: () => "" },
];

/** Pagina unică a facturilor: toate facturile de cumpărare (sau de vânzare), oricum au intrat — scanate, din
 *  e-Factura, din Google Drive, de mână — cu previzualizare și pașii de verificare și înregistrare alături. */
export function InvoiceHub({
  side,
  initialState = "",
}: {
  side: Side;
  initialState?: string;
}) {
  const { orgId, role, openTab } = useShell();
  const editable = can(role, POSTING_ROLES);
  const [data, setData] = useState<Hub | null>(null);
  const [state, setState] = useState(initialState);
  useEffect(() => setState(initialState), [initialState]);
  const [period, setPeriod] = useState("m12");
  const [q, setQ] = useState("");
  const [sel, setSel] = useState<string | null>(null);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [modal, setModal] = useState<"" | "drive" | "ef" | "local">("");
  const [efNew, setEfNew] = useState<number | null>(null);
  const { busy, error, info, run, setError } = useAction();
  const title =
    side === "purchase" ? "Facturi de cumpărare" : "Facturi de vânzare";
  const detailRef = useRef<HTMLDivElement>(null);

  const load = useCallback(() => {
    const qs = new URLSearchParams({ side });
    const from = PERIODS.find((p) => p.id === period)?.from() ?? "";
    if (from) qs.set("date_from", from);
    if (q.trim()) qs.set("q", q.trim());
    if (state) qs.set("state", state);
    api<Hub>(`/organizations/${orgId}/invoice-hub?${qs}`)
      .then(setData)
      .catch((e: Error) => setError(e.message));
  }, [orgId, side, period, q, state, setError]);
  useEffect(load, [load]);
  useEffect(
    () => onDocumentsChanged(side === "purchase" ? "invoices" : "sales", load),
    [load, side],
  );

  // facturile noi din e-Factura (ultimele 2 luni), separat: o eroare a portalului nu strică pagina
  useEffect(() => {
    const key = `contahub.efnew.${orgId}.${side}`;
    const cached = sessionStorage.getItem(key);
    if (cached) {
      const c = JSON.parse(cached) as { at: number; n: number };
      if (Date.now() - c.at < 10 * 60_000) {
        setEfNew(c.n);
        return;
      }
    }
    let live = true;
    api<{ configured: boolean }>(
      `/organizations/${orgId}/efactura/api-settings`,
    )
      .then((s) =>
        s.configured
          ? api<RemoteOut>(`/organizations/${orgId}/efactura/remote`, {
              method: "POST",
              body: {
                role: side === "purchase" ? "buyer" : "supplier",
                date_from: monthsAgo(2),
                date_to: isoDay(new Date()),
              },
            })
          : null,
      )
      .then((r) => {
        if (!live || !r) return;
        const n = r.rows.filter(canTake).length;
        setEfNew(n);
        sessionStorage.setItem(key, JSON.stringify({ at: Date.now(), n }));
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [orgId, side]);

  const row = data?.rows.find((r) => r.id === sel) ?? null;
  const choose = (r: Row) => {
    setSel(r.id);
    setTimeout(
      () =>
        detailRef.current?.scrollIntoView({
          behavior: "smooth",
          block: "start",
        }),
      50,
    );
  };
  const reload = () => {
    sessionStorage.removeItem(`contahub.efnew.${orgId}.${side}`);
    load();
  };
  const openForm = (r?: Row, copyFrom?: string) =>
    openTab(
      side === "purchase"
        ? {
            id: r ? `invoice:${r.id}` : newId("invoice"),
            title: r
              ? `Factură primită ${r.number ?? ""}`
              : "Factură primită (nouă)",
            kind: "invoice",
            ...(r
              ? { params: { documentId: r.id } }
              : copyFrom
                ? { params: { copyFrom } }
                : {}),
          }
        : {
            id: r ? `sales:${r.id}` : newId("sales"),
            title: r
              ? `Factură ${r.number ?? ""}`
              : "Factură de vânzare (nouă)",
            kind: "sales-invoice",
            ...(r
              ? { params: { documentId: r.id } }
              : copyFrom
                ? { params: { copyFrom } }
                : {}),
          },
    );
  const toggle = (id: string) =>
    setChecked((c) => {
      const n = new Set(c);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });

  const counts = data?.counts ?? {};
  const states = data?.states ?? {};

  return (
    <div className="hub">
      <div className="hub-head">
        <h1>{title}</h1>
        <span className="muted">
          {data
            ? `${data.rows.length} facturi · ${money(data.total_mdl)} lei`
            : ""}
        </span>
      </div>

      {editable && (
        <div className="hub-actions">
          <button className="tile primary" onClick={() => openForm()}>
            <span className="ic">＋</span>
            <b>Factură nouă</b>
            <small>completați de mână</small>
          </button>
          {side === "purchase" && (
            <button className="tile" onClick={() => setModal("local")}>
              <span className="ic">💻</span>
              <b>Din calculator</b>
              <small>fișiere sau o mapă întreagă</small>
            </button>
          )}
          <button className="tile" onClick={() => setModal("drive")}>
            <span className="ic">☁</span>
            <b>Google Drive</b>
            <small>
              {side === "purchase"
                ? "alegeți din orice mapă"
                : "salvați facturile acolo"}
            </small>
          </button>
          <button className="tile" onClick={() => setModal("ef")}>
            <span className="ic">🧾</span>
            <b>Din e-Factura</b>
            <small>
              {efNew ? (
                <span className="badge">{efNew} noi</span>
              ) : (
                "facturile noi și cele vechi"
              )}
            </small>
          </button>
          <a className="tile" href={PORTAL} target="_blank" rel="noreferrer">
            <span className="ic">✍</span>
            <b>Portalul e-Factura</b>
            <small>semnare ↗</small>
          </a>
        </div>
      )}

      {!!efNew && (
        <div className="hub-banner">
          🔔 În e-Factura{" "}
          {efNew === 1 ? "este o factură nouă" : `sunt ${efNew} facturi noi`}{" "}
          {side === "purchase" ? "primite" : "emise"}, încă nepreluate în
          program.
          <button className="b primary" onClick={() => setModal("ef")}>
            Vezi și preia
          </button>
        </div>
      )}

      <div className="hub-filters">
        <div className="chips" role="tablist" aria-label="Starea">
          <button
            className={state === "" ? "on" : ""}
            onClick={() => setState("")}
          >
            Toate <b>{data?.all ?? ""}</b>
          </button>
          {Object.entries(states).map(([k, v]) => (
            <button
              key={k}
              className={`${state === k ? "on" : ""} st-${k}`}
              onClick={() => setState(k)}
            >
              {v} <b>{counts[k] ?? 0}</b>
            </button>
          ))}
        </div>
        <span className="grow" />
        <div className="chips small" aria-label="Perioada">
          {PERIODS.map((p) => (
            <button
              key={p.id}
              className={period === p.id ? "on" : ""}
              onClick={() => setPeriod(p.id)}
            >
              {p.label}
            </button>
          ))}
        </div>
        <input
          className="search"
          placeholder="🔍 Caută: număr, partener, IDNO"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          aria-label="Caută"
        />
      </div>

      <Messages error={error} info={info} />

      <div className="hub-list">
        <table className="grid hub-grid">
          <thead>
            <tr>
              <th style={{ width: 28 }}>
                <input
                  type="checkbox"
                  aria-label="Bifează toate"
                  checked={
                    !!data?.rows.length && checked.size === data.rows.length
                  }
                  onChange={() =>
                    setChecked(
                      checked.size === (data?.rows.length ?? 0)
                        ? new Set()
                        : new Set(data?.rows.map((r) => r.id)),
                    )
                  }
                />
              </th>
              <th>Data</th>
              <th>Nr.</th>
              <th>{side === "purchase" ? "Furnizorul" : "Cumpărătorul"}</th>
              <th className="num">Suma</th>
              {side === "sales" && <th className="num">De încasat</th>}
              <th>De unde</th>
              <th>Starea</th>
            </tr>
          </thead>
          <tbody>
            {data?.rows.map((r) => (
              <tr
                key={r.id}
                className={sel === r.id ? "sel" : ""}
                onClick={() => choose(r)}
                onDoubleClick={() =>
                  (r.is_invoice || side === "sales") && openForm(r)
                }
              >
                <td onClick={(e) => e.stopPropagation()}>
                  <input
                    type="checkbox"
                    aria-label={`Bifează ${r.number ?? r.file_name ?? ""}`}
                    checked={checked.has(r.id)}
                    onChange={() => toggle(r.id)}
                  />
                </td>
                <td>{day(r.date)}</td>
                <td>
                  {r.number ?? (
                    <span className="muted">{r.file_name ?? "—"}</span>
                  )}
                </td>
                <td>{r.partner ?? <span className="muted">—</span>}</td>
                <td className="num">
                  {r.total
                    ? `${money(r.total)}${r.currency !== "MDL" ? ` ${r.currency}` : ""}`
                    : ""}
                </td>
                {side === "sales" && (
                  <td className="num">
                    {r.balance && Number(r.balance) > 0 ? money(r.balance) : ""}
                  </td>
                )}
                <td title={SOURCE[r.source].label}>
                  {SOURCE[r.source].icon}{" "}
                  <span className="muted small">{SOURCE[r.source].label}</span>
                  {r.efactura && (
                    <span className="tag">e-Factura: {r.efactura}</span>
                  )}
                </td>
                <td>
                  <span className={`pill st-${r.state}`}>
                    {ONE[r.state] ?? r.state_label}
                  </span>
                </td>
              </tr>
            ))}
            {data && !data.rows.length && (
              <tr>
                <td colSpan={8} className="empty">
                  Nu sunt facturi{state ? ` „${states[state]}”` : ""} pe
                  perioada aleasă.
                  {side === "purchase"
                    ? " Adăugați-le cu butoanele de sus: din calculator, din Google Drive sau din e-Factura."
                    : " Apăsați „Factură nouă” sau preluați-le din e-Factura."}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {checked.size > 0 && (
        <div className="hub-bulk">
          <b>{checked.size} bifate:</b>
          <button className="b" onClick={() => setModal("drive")}>
            ☁ Salvează în Google Drive
          </button>
          {side === "sales" && (
            <button
              className="b"
              disabled={busy}
              onClick={() =>
                run(async () => {
                  await downloadFile(
                    `/organizations/${orgId}/efactura/sales/export-batch`,
                    "e-factura.zip",
                    { method: "POST", body: { document_ids: [...checked] } },
                  );
                  reload();
                  return "Fișierul pentru e-Factura s-a descărcat: încărcați-l în portal și semnați facturile.";
                })
              }
            >
              🧾 Pregătește pentru e-Factura (XML)
            </button>
          )}
          {editable && (
            <DeleteButtons
              side={side}
              rows={(data?.rows ?? []).filter((r) => checked.has(r.id))}
              admin={can(role, ADMIN_ROLES)}
              onDone={() => {
                setChecked(new Set());
                setSel(null);
                reload();
              }}
              run={run}
              busy={busy}
            />
          )}
          <button className="b" onClick={() => setChecked(new Set())}>
            Debifează
          </button>
        </div>
      )}

      <div ref={detailRef}>
        {row && (
          <section className="hub-detail">
            {editable && (
              <div className="bar del-bar">
                <DeleteButtons
                  side={side}
                  rows={[row]}
                  admin={can(role, ADMIN_ROLES)}
                  onDone={() => {
                    setSel(null);
                    reload();
                  }}
                  run={run}
                  busy={busy}
                />
              </div>
            )}
            {row.state === "marked" && (
              <div className="hub-banner">
                🗑 Factura e marcată pentru ștergere: nu intră în contabilitate.
                O puteți readuce sau șterge definitiv.
              </div>
            )}
            {row.state === "marked" ? null : side === "purchase" &&
              row.has_file ? (
              <ScannedDocuments docId={row.id} onChanged={reload} />
            ) : (
              <Detail
                side={side}
                row={row}
                editable={editable}
                onOpen={() => openForm(row)}
                onCopy={() => openForm(undefined, row.id)}
                onChanged={reload}
              />
            )}
          </section>
        )}
      </div>

      {modal === "drive" && (
        <DriveModal
          onClose={() => setModal("")}
          onImported={reload}
          saveIds={[...checked]}
          canImport={side === "purchase" && editable}
        />
      )}
      {modal === "ef" && (
        <EfacturaModal
          side={side}
          onClose={() => setModal("")}
          onImported={reload}
        />
      )}
      {modal === "local" && (
        <LocalModal onClose={() => setModal("")} onImported={reload} />
      )}
    </div>
  );
}

/** Factura fără scan (din e-Factura sau de mână): datele ca pe hârtie, Dt/Kt și acțiunile. */
function Detail({
  side,
  row,
  editable,
  onOpen,
  onCopy,
  onChanged,
}: {
  side: Side;
  row: Row;
  editable: boolean;
  onOpen: () => void;
  onCopy: () => void;
  onChanged: () => void;
}) {
  const { orgId } = useShell();
  const route = side === "purchase" ? "invoices" : "sales/invoices";
  const [lines, setLines] = useState<Line[] | null>(null);
  const [posted, setPosted] = useState(
    row.state === "posted" || row.state === "paid" || row.state === "unpaid",
  );
  const { busy, error, info, run } = useAction();
  useEffect(() => {
    setLines(null);
    setPosted(
      row.state === "posted" || row.state === "paid" || row.state === "unpaid",
    );
    api<{ lines: Line[] }>(`/organizations/${orgId}/${route}/${row.id}`)
      .then((r) => setLines(r.lines))
      .catch(() => setLines([]));
  }, [orgId, route, row.id, row.state]);
  const act = (path: "post" | "unpost") =>
    run(async () => {
      await api(`/organizations/${orgId}/${route}/${row.id}/${path}`, {
        method: "POST",
      });
      setPosted(path === "post");
      onChanged();
      return path === "post"
        ? "Factura a fost înregistrată."
        : "Înregistrarea a fost anulată.";
    });
  return (
    <div className="scan-split">
      <div className="paper">
        <div className="paper-head">
          <div>
            <div className="muted small">
              {row.kind_label ??
                (side === "purchase" ? "Factură primită" : "Factură emisă")}
            </div>
            <b className="big">{row.number}</b>
            <div>din {day(row.date)}</div>
          </div>
          <span className={`pill st-${row.state}`}>
            {ONE[row.state] ?? row.state_label}
          </span>
        </div>
        <div className="paper-parts">
          <div>
            <div className="muted small">
              {side === "purchase" ? "Furnizor" : "Cumpărător"}
            </div>
            <b>{row.partner}</b>
          </div>
          <div>
            <div className="muted small">De unde</div>
            {SOURCE[row.source].icon} {SOURCE[row.source].label}
            {row.efactura && (
              <div className="muted small">e-Factura: {row.efactura}</div>
            )}
          </div>
        </div>
        <table className="grid">
          <thead>
            <tr>
              <th>Denumirea</th>
              <th className="num">Cant.</th>
              <th className="num">Preț</th>
              <th className="num">TVA %</th>
              <th className="num">Suma</th>
            </tr>
          </thead>
          <tbody>
            {(lines ?? []).map((l, i) => (
              <tr key={i}>
                <td>{l.description}</td>
                <td className="num">{num(l.quantity)}</td>
                <td className="num">{money(l.unit_price)}</td>
                <td className="num">{num(l.vat_rate)}</td>
                <td className="num">{money(l.total ?? l.amount)}</td>
              </tr>
            ))}
            {lines === null && (
              <tr>
                <td colSpan={5} className="muted">
                  Se încarcă…
                </td>
              </tr>
            )}
          </tbody>
          <tfoot>
            <tr className="total-row">
              <td colSpan={4}>Total</td>
              <td className="num">
                <b>{money(row.total)}</b>
              </td>
            </tr>
          </tfoot>
        </table>
      </div>
      <div className="scan-work">
        <ol className="stepper">
          <li className="done">
            <span>1</span>Factura e în program
          </li>
          <li className={posted ? "done" : "now"}>
            <span>2</span>Înregistrată
          </li>
          {side === "sales" && (
            <li className={row.efactura ? "done" : posted ? "now" : ""}>
              <span>3</span>În e-Factura
            </li>
          )}
        </ol>
        <Messages error={error} info={info} />
        {editable && (
          <div className="bar">
            {row.state === "marked" ||
            row.state === "cancelled" ? null : !posted ? (
              <button
                className="b primary big"
                disabled={busy}
                onClick={() => act("post")}
              >
                ✓ Înregistrează
              </button>
            ) : (
              <button
                className="b"
                disabled={busy}
                onClick={() => act("unpost")}
              >
                Anulează înregistrarea
              </button>
            )}
            <button className="b" onClick={onOpen}>
              ✎ Deschide / tipărește
            </button>
            <button className="b" onClick={onCopy}>
              ⧉ Copiază
            </button>
            {side === "sales" && (
              <a className="b" href={PORTAL} target="_blank" rel="noreferrer">
                Portalul e-Factura ↗
              </a>
            )}
          </div>
        )}
        {posted && (
          <div className="scard">
            <h3 className="step">Formulele contabile (Dt / Kt)</h3>
            <PostingView route={route} documentId={row.id} title="" compact />
          </div>
        )}
      </div>
    </div>
  );
}

/** Ștergerea, la vedere: factura neînregistrată se marchează pentru ștergere (se poate readuce), cea marcată se
 *  șterge definitiv; factura de vânzare neînregistrată se șterge direct (cea înregistrată se anulează din fișa ei). */
function DeleteButtons({
  side,
  rows,
  admin,
  onDone,
  run,
  busy,
}: {
  side: Side;
  rows: Row[];
  admin: boolean;
  onDone: () => void;
  run: (a: () => Promise<void | string>) => Promise<void>;
  busy: boolean;
}) {
  const { orgId } = useShell();
  const base = `/organizations/${orgId}`;
  const each = (list: Row[], fn: (r: Row) => Promise<unknown>, done: string) =>
    run(async () => {
      let ok = 0;
      const bad: string[] = [];
      for (const r of list) {
        try {
          await fn(r);
          ok += 1;
        } catch (e) {
          bad.push(`${r.number ?? r.file_name ?? ""}: ${(e as Error).message}`);
        }
      }
      onDone();
      if (bad.length)
        throw new Error(`${ok} ${done}. Nu s-a putut: ${bad.join("; ")}`);
      return `${ok} ${done}.`;
    });
  // „Șterge” pe o factură înregistrată: întâi se anulează formulele, apoi se marchează
  const mark = (mark: boolean) => async (r: Row) => {
    if (mark && r.state === "posted")
      await api(`${base}/invoices/${r.id}/unpost`, { method: "POST" });
    return api(`${base}/documents/${r.id}/deletion-mark`, {
      method: "POST",
      body: { mark },
    });
  };
  if (side === "sales") {
    const del = rows.filter((r) => r.state === "unposted");
    return del.length ? (
      <button
        className="b"
        disabled={busy}
        onClick={() =>
          window.confirm(
            del.length === 1
              ? "Ștergeți factura neînregistrată?"
              : `Ștergeți ${del.length} facturi neînregistrate?`,
          ) &&
          each(
            del,
            (r) => api(`${base}/sales/invoices/${r.id}`, { method: "DELETE" }),
            "facturi șterse",
          )
        }
      >
        {rows.length === 1
          ? "🗑 Șterge"
          : `🗑 Șterge neînregistratele (${del.length})`}
      </button>
    ) : null;
  }
  const can_mark = rows.filter((r) => r.state !== "marked");
  const marked = rows.filter((r) => r.state === "marked");
  return (
    <>
      {can_mark.length > 0 && (
        <button
          className="b"
          disabled={busy}
          onClick={() =>
            window.confirm(
              `Ștergeți ${can_mark.length === 1 ? "factura" : `${can_mark.length} facturi`}?` +
                (can_mark.some((r) => r.state === "posted")
                  ? " Formulele contabile se vor anula."
                  : "") +
                " Trece la „Marcate pentru ștergere” și se poate readuce de acolo.",
            ) &&
            each(can_mark, mark(true), "trecute la „Marcate pentru ștergere”")
          }
        >
          🗑 Șterge{can_mark.length > 1 ? ` (${can_mark.length})` : ""}
        </button>
      )}
      {marked.length > 0 && (
        <button
          className="b"
          disabled={busy}
          onClick={() =>
            each(
              marked,
              mark(false),
              "readuse — sunt neînregistrate: apăsați „Înregistrează” dacă trebuie",
            )
          }
        >
          ↺ Readu (scoate marcajul)
          {marked.length > 1 ? ` (${marked.length})` : ""}
        </button>
      )}
      {marked.length > 0 && admin && (
        <button
          className="b danger"
          disabled={busy}
          onClick={() =>
            window.confirm(
              `Ștergeți definitiv ${marked.length} facturi? Nu se mai pot readuce.`,
            ) &&
            run(async () => {
              const r = await api<{
                deleted: number;
                blocked: { label: string }[];
              }>(`${base}/service/marked/delete`, {
                method: "POST",
                body: { ids: marked.map((x) => `doc:${x.id}`) },
              });
              onDone();
              if (r.blocked.length)
                throw new Error(
                  `${r.deleted} șterse. Nu se pot șterge (sunt folosite): ${r.blocked.map((b) => b.label).join(", ")}`,
                );
              return `${r.deleted} facturi șterse definitiv.`;
            })
          }
        >
          Șterge definitiv{marked.length > 1 ? ` (${marked.length})` : ""}
        </button>
      )}
    </>
  );
}
