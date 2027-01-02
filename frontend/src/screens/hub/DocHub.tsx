import {
  KeysHint,
  SEP,
  listKeyDown,
  useRowMenu,
  type MenuItem,
} from "../../components/ListKit";
import { basedOn, type BaseKind } from "../../components/basedOn";
import {
  PeriodPicker,
  period,
  type Period,
} from "../../components/PeriodPicker";
import { useCallback, useEffect, useState } from "react";
import { api, openFile } from "../../api/client";
import { day, money } from "../../lib/format";
import { onDocumentsChanged, notifyDocumentsChanged } from "../../lib/events";
import { useAction } from "../../lib/useAction";
import {
  ADMIN_ROLES,
  POSTING_ROLES,
  can,
  newId,
  tabForLink,
  useShell,
  type Tab,
} from "../../shell/tabs";
import { Messages } from "../admin/Messages";
import { PostingView } from "../PostingView";

export type Area = "money" | "stock" | "all";
interface Row {
  id: string;
  op_id: string; // identificatorul pe care îl cere ruta de înregistrare (actele de depozit au unul propriu)
  number: string | null;
  date: string | null;
  partner: string | null;
  partner_id?: string | null;
  amount: string | null;
  currency: string;
  posted: boolean;
  marked: boolean;
  state: "unposted" | "posted" | "marked";
  kind: string;
  kind_label: string;
  article?: string | null;
  operation?: string | null;
  direction: "in" | "out" | "move";
  purpose: string | null;
  route: string | null;
  delete: "mark" | "direct" | null;
  print: string | null;
  open: { kind: Tab["kind"]; params: Record<string, string>; screen?: string };
}
interface Hub {
  rows: Row[];
  counts: Record<string, number>;
  all: number;
  states: Record<string, string>;
  kinds: Record<string, { label: string; n: number }>;
  total_in: string;
  total_out: string;
  truncated: boolean;
}
interface TileDef {
  icon: string;
  title: string;
  desc: string;
  tab: () => Tab;
}

const ONE: Record<Row["state"], string> = {
  unposted: "Neînregistrat",
  posted: "Înregistrat",
  marked: "Marcat pentru ștergere",
};
const docs = (n: number) => (n === 1 ? "1 document" : `${n} documente`);
const tr = (kind: string, title: string): Tab => ({
  id: newId("tr"),
  title,
  kind: "treasury-doc",
  params: { kind },
});

const CONFIG: Record<
  Area,
  { title: string; tiles: TileDef[]; inOut: boolean; empty: string }
> = {
  money: {
    title: "Bancă și casă",
    inOut: true,
    empty:
      "Nu sunt documente bănești pe perioada aleasă. Începeți cu „Import extras bancar” sau cu un buton de sus.",
    tiles: [
      {
        icon: "⤓",
        title: "Import extras bancar",
        desc: "plățile se fac singure din extras",
        tab: () => tabForLink("Import extras bancar"),
      },
      {
        icon: "🏦",
        title: "Încasare pe cont",
        desc: "bani intrați în bancă",
        tab: () => ({
          id: newId("payment"),
          title: "Încasare (nouă)",
          kind: "payment",
          params: { direction: "incoming" },
        }),
      },
      {
        icon: "🏦",
        title: "Plată din cont",
        desc: "bani plătiți din bancă",
        tab: () => ({
          id: newId("payment"),
          title: "Plată (nouă)",
          kind: "payment",
          params: { direction: "outgoing" },
        }),
      },
      {
        icon: "💵",
        title: "Încasare numerar",
        desc: "bani primiți în casă",
        tab: () => tr("cash_receipt", "Încasare în numerar (nouă)"),
      },
      {
        icon: "💸",
        title: "Plată numerar",
        desc: "bani dați din casă",
        tab: () => tr("cash_payment", "Plată în numerar (nouă)"),
      },
      {
        icon: "⇄",
        title: "Transfer între conturi",
        desc: "conversie valutară, depunere",
        tab: () => tr("bank_transfer", "Transfer (nou)"),
      },
      {
        icon: "🧾",
        title: "Decont de avans",
        desc: "cheltuielile unui angajat",
        tab: () => tr("advance_report", "Decont de avans (nou)"),
      },
      {
        icon: "📅",
        title: "Plăți de făcut",
        desc: "ce trebuie plătit și când",
        tab: () => tabForLink("Plăți de făcut"),
      },
    ],
  },
  all: {
    title: "Toate documentele",
    inOut: false,
    empty: "Nu sunt documente pe perioada aleasă.",
    tiles: [
      {
        icon: "✍",
        title: "Operațiune manuală",
        desc: "o înregistrare Dt/Kt scrisă de mână",
        tab: () => tabForLink("Operațiune manuală"),
      },
      {
        icon: "✅",
        title: "Închiderea lunii",
        desc: "toate calculele de sfârșit de lună",
        tab: () => tabForLink("Închiderea lunii"),
      },
      {
        icon: "✔",
        title: "Verificarea contabilității",
        desc: "programul caută greșelile",
        tab: () => tabForLink("Verificarea contabilității"),
      },
      {
        icon: "📒",
        title: "Operații manuale și șabloane",
        desc: "lista operațiilor scrise de mână",
        tab: () => tabForLink("Operațiuni manuale și șabloane"),
      },
    ],
  },
  stock: {
    title: "Depozit — documente",
    inOut: false,
    empty:
      "Nu sunt documente de depozit pe perioada aleasă. Bunurile intră de obicei din facturile de cumpărare.",
    tiles: [
      {
        icon: "⇅",
        title: "Intrare / casare",
        desc: "bunuri intrate sau scoase",
        tab: () => tabForLink("Acte de stoc (intrare / casare)"),
      },
      {
        icon: "🏬",
        title: "Acte de depozit",
        desc: "mișcare, inventariere, ambalaje",
        tab: () => tabForLink("Acte de depozit"),
      },
      {
        icon: "🛠",
        title: "OMVSD și transport",
        desc: "obiecte de mică valoare, foi de parcurs",
        tab: () => tabForLink("OMVSD și transport"),
      },
      {
        icon: "🏭",
        title: "Producție",
        desc: "rapoarte de producție, costuri",
        tab: () => tabForLink("Producție"),
      },
      {
        icon: "📦",
        title: "Nomenclator și prețuri",
        desc: "lista bunurilor",
        tab: () => tabForLink("Nomenclator și prețuri"),
      },
    ],
  },
};

/** Pagina universală a unei secțiuni: toate documentele ei, stările cu numere, căutarea, detaliul cu Dt/Kt și
 *  acțiunile — înregistrare, marcare pentru ștergere, ștergere definitivă — în același loc. */
export function DocHub({ area }: { area: Area }) {
  const shell = useShell();
  const { orgId, role, openTab } = shell;
  const cfg = CONFIG[area];
  const editable = can(role, POSTING_ROLES);
  const admin = can(role, ADMIN_ROLES);
  const [data, setData] = useState<Hub | null>(null);
  const [state, setState] = useState("");
  const [kind, setKind] = useState("");
  const [range, setRange] = useState<Period>(() => period("m3"));
  const [q, setQ] = useState("");
  const [sel, setSel] = useState<string | null>(null);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const { busy, error, info, run, setError } = useAction();
  const base = `/organizations/${orgId}`;

  const load = useCallback(() => {
    const qs = new URLSearchParams({ area });
    if (range.from) qs.set("date_from", range.from);
    if (range.to) qs.set("date_to", range.to);
    if (q.trim()) qs.set("q", q.trim());
    if (state) qs.set("state", state);
    if (kind) qs.set("kind", kind);
    api<Hub>(`${base}/doc-hub?${qs}`)
      .then(setData)
      .catch((e: Error) => setError(e.message));
  }, [base, area, range, q, state, kind, setError]);
  useEffect(load, [load]);
  useEffect(() => {
    const offs = [
      "treasury",
      "payment-orders",
      "stocks",
      "depozit",
      "invoices",
      "sales",
    ].map((r) => onDocumentsChanged(r, load));
    return () => offs.forEach((f) => f());
  }, [load]);

  const rows = data?.rows ?? [];
  const row = rows.find((r) => r.id === sel) ?? null;
  const picked = rows.filter((r) => checked.has(r.id));
  // documentele cu fișă proprie se deschid în fila lor; actele de depozit — în ecranul lor, cu rândul evidențiat
  const openRow = (r: Row) =>
    openTab(
      r.open.screen
        ? {
            id: r.open.kind,
            title: r.open.screen,
            kind: r.open.kind,
            params: r.open.params,
          }
        : {
            id: `${r.open.kind}:${r.id}`,
            title: `${r.kind_label} ${r.number ?? ""}`.trim(),
            kind: r.open.kind,
            params: r.open.params,
          },
    );

  // aceeași acțiune pe mai multe documente: fiecare pe calea lui, cu rezultatul pe rând
  const bulk = (list: Row[], what: "post" | "unpost" | "mark" | "unmark") =>
    run(async () => {
      let ok = 0;
      const bad: string[] = [];
      for (const r of list) {
        try {
          if (what === "mark" && r.delete === "direct") {
            // factura de vânzare neînregistrată se șterge pe loc (numărul nu e încă în registru)
            await api(`${base}/${r.route}/${r.id}`, { method: "DELETE" });
            ok += 1;
            continue;
          }
          if (what === "mark" && r.posted) {
            // „Șterge” pe un document înregistrat: întâi se scot formulele, apoi se marchează
            await api(`${base}/${r.route}/${r.op_id}/unpost`, {
              method: "POST",
            });
          }
          if (what === "mark" || what === "unmark")
            await api(`${base}/documents/${r.id}/deletion-mark`, {
              method: "POST",
              body: { mark: what === "mark" },
            });
          else
            await api(`${base}/${r.route}/${r.op_id}/${what}`, {
              method: "POST",
            });
          ok += 1;
        } catch (e) {
          bad.push(`${r.number ?? r.kind_label}: ${(e as Error).message}`);
        }
      }
      setChecked(new Set());
      [
        "treasury",
        "payment-orders",
        "stocks",
        "depozit",
        "invoices",
        "sales",
      ].forEach((x) => notifyDocumentsChanged(x));
      load();
      const one = ok === 1;
      const done = {
        post: one ? "înregistrat" : "înregistrate",
        unpost: "cu înregistrarea anulată",
        mark: one ? "marcat pentru ștergere" : "marcate pentru ștergere",
        unmark: one
          ? "readus — e neînregistrat: apăsați „Înregistrează” dacă trebuie"
          : "readuse — sunt neînregistrate: apăsați „Înregistrează” dacă trebuie",
      }[what];
      if (bad.length)
        throw new Error(`${ok} reușite. Nu s-a putut: ${bad.join("; ")}`);
      return `${docs(ok)} ${done}.`;
    });
  // ștergerea obișnuită: documentul merge la „Marcate pentru ștergere”, de unde se poate readuce
  const remove = (all: Row[]) => {
    const list = all.filter((r) => r.delete);
    if (!list.length) return;
    const posted = list.filter((r) => r.posted).length;
    if (
      window.confirm(
        `Ștergeți ${list.length === 1 ? "documentul" : `${list.length} documente`}?` +
          (posted ? " Formulele contabile se vor anula." : "") +
          (list.every((r) => r.delete === "direct")
            ? " Se șterge definitiv."
            : " Documentul trece la „Marcate pentru ștergere” și se poate readuce de acolo" +
              (posted ? " (ca neînregistrat)." : ".")),
      )
    )
      bulk(list, "mark");
  };
  const purge = (list: Row[]) =>
    run(async () => {
      if (
        !window.confirm(
          `Ștergeți definitiv ${list.length === 1 ? "documentul" : docs(list.length)}? Nu se mai poate readuce.`,
        )
      )
        return;
      const r = await api<{ deleted: number; blocked: { label: string }[] }>(
        `${base}/service/marked/delete`,
        { method: "POST", body: { ids: list.map((x) => `doc:${x.id}`) } },
      );
      setChecked(new Set());
      setSel(null);
      load();
      if (r.blocked.length)
        throw new Error(
          `${r.deleted} șterse. Nu se pot șterge (sunt folosite în altă parte): ${r.blocked.map((b) => b.label).join(", ")}`,
        );
      return `${docs(r.deleted)} ${r.deleted === 1 ? "șters" : "șterse"} definitiv.`;
    });

  const counts = data?.counts ?? {};
  const kinds = Object.entries(data?.kinds ?? {});

  // meniul de la click-dreapta și tastele: acțiunile documentului ales, ca în 1C
  const rmenu = useRowMenu();
  const baseKind = (r: Row): BaseKind =>
    r.open.kind === "invoice"
      ? "purchase"
      : r.open.kind === "sales-invoice"
        ? "sales"
        : (
              [
                "bank_payment",
                "bank_receipt",
                "cash_payment",
                "cash_receipt",
              ] as string[]
            ).includes(r.kind)
          ? (r.kind as BaseKind)
          : "other";
  // Del / meniul: pe documentele bifate dacă rândul ales e printre ele, altfel doar pe rândul ales
  const targets = (r: Row) =>
    checked.has(r.id) && checked.size > 1 ? picked : [r];
  const newItems = (): MenuItem[] =>
    cfg.tiles.map((t) => ({
      icon: t.icon,
      label: t.title,
      run: () => openTab(t.tab()),
    }));
  const itemsFor = (r: Row): (MenuItem | false)[] => {
    const many = checked.size > 1 && checked.has(r.id);
    const list = many ? picked : [r];
    const n = many ? ` (${list.length})` : "";
    return [
      !many && {
        icon: "📂",
        label: "Deschide",
        key: "Enter",
        run: () => openRow(r),
      },
      editable && {
        icon: "＋",
        label: "Document nou",
        key: "Ins",
        sub: newItems(),
      },
      SEP,
      editable &&
        !!r.route &&
        list.some((x) => !x.posted && !x.marked) && {
          icon: "✓",
          label: `Înregistrează${n}`,
          key: "Ctrl+Enter",
          run: () =>
            bulk(
              list.filter((x) => !x.posted && !x.marked),
              "post",
            ),
        },
      editable &&
        !!r.route &&
        list.some((x) => x.posted) && {
          icon: "↶",
          label: `Anulează înregistrarea${n}`,
          key: "Ctrl+⌫",
          run: () =>
            bulk(
              list.filter((x) => x.posted),
              "unpost",
            ),
        },
      !many && {
        icon: "Dt",
        label: "Formulele (Dt/Kt)",
        run: () => setSel(r.id),
      },
      SEP,
      editable &&
        !many && {
          icon: "⇢",
          label: "Creează pe baza",
          sub: basedOn(
            {
              kind: baseKind(r),
              id: r.id,
              number: r.number,
              date: r.date,
              partnerId: r.partner_id ?? null,
              currency: r.currency,
              amount: r.amount,
              copy: r.open.kind === "payment",
            },
            openTab,
          ),
        },
      !many &&
        !!r.print && {
          icon: "🖨",
          label: "Tipărește",
          run: () =>
            void run(async () => void (await openFile(`${base}/${r.print}`))),
        },
      !many && {
        icon: "⧉",
        label: "Copiază numărul și suma",
        run: () =>
          void navigator.clipboard?.writeText(
            `${r.kind_label} nr. ${r.number ?? ""} din ${day(r.date)}, ${r.partner ?? ""}, ${money(r.amount)} ${r.currency}`,
          ),
      },
      SEP,
      editable &&
        list.some((x) => !x.marked && x.delete) && {
          icon: "🗑",
          label: `Șterge (marchează pentru ștergere)${n}`,
          key: "Del",
          danger: true,
          run: () => remove(list.filter((x) => !x.marked)),
        },
      editable &&
        list.some((x) => x.marked) && {
          icon: "↺",
          label: `Readu (scoate marcajul)${n}`,
          key: "Del",
          run: () =>
            bulk(
              list.filter((x) => x.marked),
              "unmark",
            ),
        },
      editable &&
        can(role, ADMIN_ROLES) &&
        list.some((x) => x.marked) && {
          icon: "✖",
          label: `Șterge definitiv${n}`,
          danger: true,
          run: () => purge(list.filter((x) => x.marked)),
        },
    ];
  };
  const keys = listKeyDown({
    ids: rows.map((r) => r.id),
    sel,
    setSel,
    open: () => row && openRow(row),
    remove: () => {
      if (!editable || !row) return;
      const list = targets(row);
      if (list.every((x) => x.marked)) bulk(list, "unmark");
      else remove(list.filter((x) => !x.marked));
    },
    toggle: () =>
      row &&
      setChecked((c) => {
        const n = new Set(c);
        if (n.has(row.id)) n.delete(row.id);
        else n.add(row.id);
        return n;
      }),
    checkAll: () => setChecked(new Set(rows.map((r) => r.id))),
    insert: editable ? () => rmenu.show(260, 260, newItems()) : undefined,
    copy:
      editable && row && row.open.kind === "payment"
        ? () =>
            openTab({
              id: newId("payment"),
              title: "Plată (nouă)",
              kind: "payment",
              params: { copyFrom: row.id },
            })
        : undefined,
    post: () =>
      editable &&
      row?.route &&
      !row.posted &&
      !row.marked &&
      bulk([row], "post"),
    unpost: () => editable && row?.route && row.posted && bulk([row], "unpost"),
    menu: (x, y) => row && rmenu.show(x, y, itemsFor(row)),
  });

  return (
    <div className="hub">
      <div className="hub-head">
        <h1>{cfg.title}</h1>
        <span className="muted">
          {data
            ? cfg.inOut
              ? `${rows.length} documente · intrări ${money(data.total_in)} · ieșiri ${money(data.total_out)} lei`
              : `${rows.length} documente`
            : ""}
        </span>
      </div>
      {editable && (
        <div className="hub-actions">
          {cfg.tiles.map((t) => (
            <button
              key={t.title}
              className="tile"
              onClick={() => openTab(t.tab())}
            >
              <span className="ic">{t.icon}</span>
              <b>{t.title}</b>
              <small>{t.desc}</small>
            </button>
          ))}
        </div>
      )}

      <div className="hub-filters">
        <div className="chips" aria-label="Starea">
          <button
            className={state === "" ? "on" : ""}
            onClick={() => setState("")}
          >
            Toate <b>{data?.all ?? ""}</b>
          </button>
          {Object.entries(data?.states ?? {}).map(([k, v]) => (
            <button
              key={k}
              className={`${state === k ? "on" : ""} st-${k}`}
              onClick={() => setState(k)}
            >
              {k === "marked" ? "🗑 " : ""}
              {v} <b>{counts[k] ?? 0}</b>
            </button>
          ))}
        </div>
        {kinds.length > 1 && (
          <select
            value={kind}
            onChange={(e) => setKind(e.target.value)}
            aria-label="Tipul documentului"
          >
            <option value="">toate tipurile</option>
            {kinds.map(([k, v]) => (
              <option key={k} value={k}>
                {v.label} ({v.n})
              </option>
            ))}
          </select>
        )}
        <span className="grow" />
        <PeriodPicker value={range} onChange={setRange} />
        <input
          className="search"
          placeholder="🔍 Caută: număr, partener, destinație"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          aria-label="Caută"
        />
      </div>
      {state === "marked" && (
        <div className="hub-banner">
          🗑 Aici sunt documentele marcate pentru ștergere. Le puteți readuce
          („Scoate marcajul”) sau șterge definitiv.
        </div>
      )}
      <Messages error={error} info={info} />

      <div className="hub-list" tabIndex={0} onKeyDown={keys}>
        {rmenu.node}
        <table className="grid hub-grid">
          <thead>
            <tr>
              <th style={{ width: 28 }}>
                <input
                  type="checkbox"
                  aria-label="Bifează toate"
                  checked={!!rows.length && checked.size === rows.length}
                  onChange={() =>
                    setChecked(
                      checked.size === rows.length
                        ? new Set()
                        : new Set(rows.map((r) => r.id)),
                    )
                  }
                />
              </th>
              <th>Data</th>
              <th>Nr.</th>
              <th>Tipul</th>
              <th>Partener / persoană</th>
              {cfg.inOut ? (
                <>
                  <th className="num">Intrare</th>
                  <th className="num">Ieșire</th>
                </>
              ) : (
                <th className="num">Suma</th>
              )}
              <th>Starea</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const amt = r.amount
                ? `${money(r.amount)}${r.currency !== "MDL" ? ` ${r.currency}` : ""}`
                : "";
              return (
                <tr
                  key={r.id}
                  className={`${sel === r.id ? "sel" : ""}${r.marked ? " marked" : ""}`}
                  data-row={r.id}
                  onClick={() => setSel(r.id)}
                  onDoubleClick={() => openRow(r)}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    setSel(r.id);
                    rmenu.show(e.clientX, e.clientY, itemsFor(r));
                  }}
                >
                  <td onClick={(e) => e.stopPropagation()}>
                    <input
                      type="checkbox"
                      aria-label={`Bifează ${r.number ?? ""}`}
                      checked={checked.has(r.id)}
                      onChange={() =>
                        setChecked((c) => {
                          const n = new Set(c);
                          if (n.has(r.id)) n.delete(r.id);
                          else n.add(r.id);
                          return n;
                        })
                      }
                    />
                  </td>
                  <td>{day(r.date)}</td>
                  <td>{r.number}</td>
                  <td>
                    {r.kind_label}
                    {r.operation && (
                      <div className="muted small">{r.operation}</div>
                    )}
                    {r.article && (
                      <div
                        className="muted small"
                        title="Articolul de mișcare a mijloacelor bănești"
                      >
                        art.: {r.article}
                      </div>
                    )}
                  </td>
                  <td>
                    {r.partner ?? <span className="muted">—</span>}
                    {r.purpose && (
                      <div className="muted small ellipsis">{r.purpose}</div>
                    )}
                  </td>
                  {cfg.inOut ? (
                    <>
                      <td className="num in">
                        {r.direction === "in" ? amt : ""}
                      </td>
                      <td className="num out">
                        {r.direction === "out" ? (
                          amt
                        ) : r.direction === "move" ? (
                          <span className="muted">{amt}</span>
                        ) : (
                          ""
                        )}
                      </td>
                    </>
                  ) : (
                    <td className="num">{amt}</td>
                  )}
                  <td>
                    <span className={`pill st-${r.state}`}>{ONE[r.state]}</span>
                  </td>
                </tr>
              );
            })}
            {data && !rows.length && (
              <tr>
                <td colSpan={8} className="empty">
                  {state === "marked"
                    ? "Nu sunt documente marcate pentru ștergere."
                    : cfg.empty}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {!!rows.length && <KeysHint />}
      {data?.truncated && (
        <p className="muted">
          Se arată primele 1000; alegeți o perioadă mai scurtă.
        </p>
      )}

      {editable && picked.length > 0 && (
        <div className="hub-bulk">
          <b>{picked.length} bifate:</b>
          {picked.some((r) => r.route && !r.posted && !r.marked) && (
            <button
              className="b"
              disabled={busy}
              onClick={() =>
                bulk(
                  picked.filter((r) => r.route && !r.posted && !r.marked),
                  "post",
                )
              }
            >
              ✓ Înregistrează
            </button>
          )}
          {picked.some((r) => r.route && r.posted) && (
            <button
              className="b"
              disabled={busy}
              onClick={() =>
                bulk(
                  picked.filter((r) => r.route && r.posted),
                  "unpost",
                )
              }
            >
              Anulează înregistrarea
            </button>
          )}
          {picked.some((r) => !r.marked && r.delete) && (
            <button
              className="b"
              disabled={busy}
              onClick={() => remove(picked.filter((r) => !r.marked))}
            >
              🗑 Șterge
            </button>
          )}
          {picked.some((r) => r.marked) && (
            <>
              <button
                className="b"
                disabled={busy}
                onClick={() =>
                  bulk(
                    picked.filter((r) => r.marked),
                    "unmark",
                  )
                }
              >
                ↺ Scoate marcajul
              </button>
              {admin && (
                <button
                  className="b danger"
                  disabled={busy}
                  onClick={() => purge(picked.filter((r) => r.marked))}
                >
                  Șterge definitiv
                </button>
              )}
            </>
          )}
          <button className="b" onClick={() => setChecked(new Set())}>
            Debifează
          </button>
        </div>
      )}

      {row && (
        <section className="hub-detail">
          <div className="scan-split">
            <div className="paper">
              <div className="paper-head">
                <div>
                  <div className="muted small">{row.kind_label}</div>
                  <b className="big">{row.number}</b>
                  <div>din {day(row.date)}</div>
                </div>
                <span className={`pill st-${row.state}`}>{ONE[row.state]}</span>
              </div>
              <div className="paper-parts">
                <div>
                  <div className="muted small">Partener / persoană</div>
                  <b>{row.partner ?? "—"}</b>
                </div>
                <div>
                  <div className="muted small">Suma</div>
                  <b className="big">
                    {money(row.amount)} {row.currency}
                  </b>
                </div>
              </div>
              {row.operation && (
                <p>
                  <span className="muted small">Operațiunea: </span>
                  {row.operation}
                </p>
              )}
              {row.purpose && (
                <p>
                  <span className="muted small">Destinația: </span>
                  {row.purpose}
                </p>
              )}
            </div>
            <div className="scan-work">
              {editable && (
                <div className="bar">
                  {row.route && !row.posted && !row.marked && (
                    <button
                      className="b primary big"
                      disabled={busy}
                      onClick={() => bulk([row], "post")}
                    >
                      ✓ Înregistrează
                    </button>
                  )}
                  <button className="b" onClick={() => openRow(row)}>
                    ✎ Deschide
                  </button>
                  {row.print && (
                    <button
                      className="b"
                      onClick={() =>
                        run(async () => {
                          await openFile(`${base}/${row.print}`);
                        })
                      }
                    >
                      🖨 Tipărește
                    </button>
                  )}
                  {row.route && row.posted && (
                    <button
                      className="b"
                      disabled={busy}
                      onClick={() => bulk([row], "unpost")}
                    >
                      Anulează înregistrarea
                    </button>
                  )}
                  {!row.marked && row.delete && (
                    <button
                      className="b"
                      disabled={busy}
                      onClick={() => remove([row])}
                    >
                      🗑 Șterge
                    </button>
                  )}
                  {row.marked && (
                    <button
                      className="b"
                      disabled={busy}
                      onClick={() => bulk([row], "unmark")}
                    >
                      ↺ Scoate marcajul
                    </button>
                  )}
                  {row.marked && admin && (
                    <button
                      className="b danger"
                      disabled={busy}
                      onClick={() => purge([row])}
                    >
                      Șterge definitiv
                    </button>
                  )}
                </div>
              )}
              {editable && !row.delete && !row.marked && (
                <p className="muted small">
                  {row.kind === "sales"
                    ? "Factura de vânzare înregistrată nu se șterge: se anulează din fișa ei („Deschide” → „Anulează”), iar numărul rămâne în registru."
                    : "Documentul înregistrat se anulează din fișa lui („Deschide”); după anulare îl puteți șterge."}
                </p>
              )}
              {row.posted ? (
                <div className="scard">
                  <h3 className="step">Formulele contabile (Dt / Kt)</h3>
                  <PostingView
                    route={
                      row.op_id === row.id
                        ? (row.route ?? "documents")
                        : "documents"
                    }
                    documentId={row.id}
                    title=""
                    compact
                  />
                </div>
              ) : (
                <p className="muted big-note">
                  {row.marked
                    ? "Documentul e marcat pentru ștergere: nu intră în contabilitate."
                    : "Documentul nu e înregistrat încă: verificați-l și apăsați „Înregistrează”."}
                </p>
              )}
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
