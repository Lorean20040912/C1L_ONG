import {
  Fragment,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { api, downloadFile, fileUrl } from "../../api/client";
import { FilePick, type Picked } from "../../components/FilePick";
import { day, money } from "../../lib/format";
import { useShell } from "../../shell/tabs";
import { TrancheChips, TrancheRates, type TrancheRow } from "./TrancheRates";
import { DocsPane } from "./DocsPane";
import { OriginalSheet } from "./OriginalSheet";
import { SheetGrid, type PSheet } from "./SheetGrid";
import { Splitters, columns } from "../../shell/split";

/* ───────────── tipuri ───────────── */

interface Flag {
  field: string;
  msg: string;
}
type Tranche = TrancheRow;
interface Period {
  no: number;
  start: string;
  end: string;
  label: string;
}
interface GrantOv {
  id: string;
  code: string;
  title: string;
  currency: string;
  total: string;
  start: string | null;
  end: string | null;
  closed: boolean;
  lines: number;
  planned: string;
  spent: string;
  periods: Period[];
  tranches: Tranche[];
  reports: {
    id: string;
    number: number;
    period_start: string;
    period_end: string;
    status: string;
  }[];
}
interface PLine {
  code: string;
  name: string;
  kind: string;
  level?: number;
  unit?: string | null;
  qty?: string | null;
  unit_cost?: string | null;
  donor?: string;
  own?: string;
  other?: string;
  total?: string;
  periods?: string[];
  spec?: string | null;
  flags: Flag[];
  row?: number;
}
interface Parsed {
  meta: {
    title: string | null;
    currency: string | null;
    start: string | null;
    end: string | null;
    sheet: string;
  };
  periods: Period[];
  lines: PLine[];
  checks: { ok: boolean; msg: string; label: string }[];
  totals: Record<string, string>;
  unsure: number;
  file_name: string;
  match_grant_id: string | null;
  original?: PSheet | null;
}
interface Row {
  id: string;
  budget_line_id: string | null;
  code: string | null;
  pay_date: string | null;
  pay_doc: string | null;
  docs_text: string | null;
  payee: string | null;
  description: string | null;
  amount_mdl: string;
  rate: string | null;
  amount_eur: string | null;
  tranche_no: number | null;
  rate_mode?: "tranche" | "rate" | null;
  kind: string | null;
  edited: boolean;
  excluded: boolean;
  manual: boolean;
  doc_ids: string[];
  flags: Flag[];
  files: { id: string; name: string }[];
}
interface SumLine {
  id: string;
  code: string;
  name: string;
  parent_id: string | null;
  is_group: boolean;
  planned: string;
  prev: string;
  this_mdl: string;
  this: string;
  total: string;
  left: string;
  percent: number | null;
  over: boolean;
}
interface View {
  report: {
    id: string;
    number: number;
    period_start: string;
    period_end: string;
    report_date: string | null;
    status: string;
    template_name: string | null;
  };
  grant: {
    id: string;
    code: string;
    title: string;
    currency: string;
    periods: Period[];
  };
  summary: SumLine[];
  rows: Row[];
  files: {
    id: string;
    name: string;
    row_id: string | null;
    budget_line_id: string | null;
  }[];
  tranches: Tranche[];
  money: Record<string, string>;
  check: { no_line: number; unsure: number; no_rate: number; over: number };
  imported?: boolean;
}

/** „15 000,50” / „15.000,50” / „15000.50” → număr (contabilii scriu cu virgulă; punctul e de mii când e și virgulă). */
const dec = (v: string | null | undefined): string => {
  const t = (v ?? "").replace(/[\s\u00a0]/g, "");
  return t.includes(",") ? t.replace(/\./g, "").replace(",", ".") : t;
};
const n = (v: string | number | null | undefined) =>
  Number(typeof v === "number" ? v : dec(v ?? "0")) || 0;
const KIND_TXT: Record<string, string> = {
  salary: "salariu",
  income_tax: "impozit",
  cnas: "CNAS",
  cnam: "CNAM",
  invoice: "factură",
  payment: "plată",
  manual: "de mână",
};

/* ───────────── ecranul principal ───────────── */

/** ONG → Raportare la finanțator: proiectul, bugetul din Excel, rapoartele pe perioade și mapele confirmative. */
export function DonorHub({ startTab }: { startTab?: string }) {
  const { orgId } = useShell();
  const base = `/organizations/${orgId}/donor`;
  const [grants, setGrants] = useState<GrantOv[] | null>(null);
  const [sel, setSel] = useState<string | null>(() =>
    localStorage.getItem(`contahub.donor.grant.${orgId}`),
  );
  const [tab, setTab] = useState<"budget" | "reports" | "money">(
    startTab === "budget" ? "budget" : "reports",
  );
  const [newBudget, setNewBudget] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(
    () =>
      api<GrantOv[]>(`${base}/grants`)
        .then(setGrants)
        .catch((e: Error) => setErr(e.message)),
    [base],
  );
  useEffect(() => {
    void load();
  }, [load]);
  const g = grants?.find((x) => x.id === sel) ?? null;
  useEffect(() => {
    if (grants && !g && grants.length) {
      const first = grants.find((x) => !x.closed) ?? grants[0];
      setSel(first.id);
    }
  }, [grants, g]);
  const pick = (id: string) => {
    setSel(id);
    setNewBudget(false);
    localStorage.setItem(`contahub.donor.grant.${orgId}`, id);
  };

  return (
    <div className="screen donor">
      <div className="donor-head">
        <h1>Raportare la finanțator</h1>
        <span className="muted">
          Bugetul proiectului → plățile pe linii → raportul în forma
          finanțatorului și mapele cu documente
        </span>
      </div>
      {err && <div className="msg error">{err}</div>}
      <div className="donor-layout">
        <aside className="donor-list">
          {grants?.map((x) => {
            const pct = n(x.planned)
              ? Math.min(100, (n(x.spent) * 100) / n(x.planned))
              : 0;
            return (
              <button
                key={x.id}
                className={`donor-card${x.id === sel && !newBudget ? " on" : ""}${x.closed ? " closed" : ""}`}
                onClick={() => pick(x.id)}
              >
                <b>{x.code}</b>
                <span className="t">{x.title}</span>
                <span className="bar-pct">
                  <i style={{ width: `${pct}%` }} />
                </span>
                <span className="muted small">
                  {x.lines
                    ? `${money(x.spent)} din ${money(x.planned)} ${x.currency}`
                    : "fără buget încă"}
                  {x.reports.length ? ` · ${x.reports.length} rapoarte` : ""}
                </span>
              </button>
            );
          })}
          <button
            className={`donor-card add${newBudget ? " on" : ""}`}
            onClick={() => setNewBudget(true)}
          >
            ＋ Proiect nou din bugetul Excel
          </button>
        </aside>
        <main className="donor-main">
          {newBudget ? (
            <BudgetImport
              orgId={orgId}
              grants={grants ?? []}
              onDone={(id) => {
                void load().then(() => pick(id));
                setTab("budget");
              }}
            />
          ) : g ? (
            <>
              <div className="donor-title">
                <h2>
                  {g.code} <span className="muted">{g.title}</span>
                </h2>
                <span className="muted">
                  {day(g.start)} – {day(g.end)} · {g.currency}
                </span>
              </div>
              <nav className="steps-tabs">
                <button
                  className={tab === "budget" ? "on" : ""}
                  onClick={() => setTab("budget")}
                >
                  ① Bugetul{" "}
                  {!g.lines && <span className="dot-red">de încărcat</span>}
                </button>
                <button
                  className={tab === "reports" ? "on" : ""}
                  onClick={() => setTab("reports")}
                >
                  ② Rapoartele {g.reports.length ? `(${g.reports.length})` : ""}
                </button>
                <button
                  className={tab === "money" ? "on" : ""}
                  onClick={() => setTab("money")}
                >
                  ③ Tranșele și cursul
                </button>
              </nav>
              {tab === "budget" && (
                <BudgetTab
                  orgId={orgId}
                  grant={g}
                  grants={grants ?? []}
                  onChanged={load}
                />
              )}
              {tab === "reports" && (
                <ReportsTab orgId={orgId} grant={g} onChanged={load} />
              )}
              {tab === "money" && (
                <TranchesTab orgId={orgId} grant={g} onChanged={load} />
              )}
            </>
          ) : (
            grants && (
              <div className="empty-big">
                <p>Nu aveți încă proiecte.</p>
                <button
                  className="b primary"
                  onClick={() => setNewBudget(true)}
                >
                  ＋ Încarcă bugetul din Excel
                </button>
              </div>
            )
          )}
        </main>
      </div>
    </div>
  );
}

/* ───────────── ① bugetul ───────────── */

interface ExistingLine {
  id: string;
  code: string;
  name: string;
  parent_id: string | null;
  planned_amount: string;
  cofinancing_amount: string | null;
  unit: string | null;
  quantity: string | null;
  unit_cost: string | null;
  in_use: boolean;
}

function BudgetTab({
  orgId,
  grant,
  grants,
  onChanged,
}: {
  orgId: string;
  grant: GrantOv;
  grants: GrantOv[];
  onChanged: () => void;
}) {
  const [lines, setLines] = useState<ExistingLine[] | null>(null);
  const [importing, setImporting] = useState(false);
  const load = useCallback(
    () =>
      api<ExistingLine[]>(
        `/organizations/${orgId}/grants/${grant.id}/budget-lines`,
      ).then((l) => {
        setLines(l);
        if (!l.length) setImporting(true);
      }),
    [orgId, grant.id],
  );
  useEffect(() => {
    setImporting(false);
    void load();
  }, [load]);
  if (importing)
    return (
      <BudgetImport
        orgId={orgId}
        grants={grants}
        grantId={grant.id}
        onCancel={lines?.length ? () => setImporting(false) : undefined}
        onDone={() => {
          setImporting(false);
          void load();
          onChanged();
        }}
      />
    );
  const kids = new Set(lines?.map((l) => l.parent_id));
  const total = (lines ?? [])
    .filter((l) => !kids.has(l.id))
    .reduce((s, l) => s + n(l.planned_amount), 0);
  return (
    <div>
      <div className="bar">
        <button className="b primary" onClick={() => setImporting(true)}>
          ⤒ Încarcă din nou bugetul din Excel
        </button>
        <span className="muted">
          Liniile cu același cod se actualizează; cele folosite în contabilitate
          nu se șterg.
        </span>
      </div>
      <table className="grid donor-budget">
        <thead>
          <tr>
            <th>Cod</th>
            <th>Linia de buget</th>
            <th>U/M</th>
            <th className="num">Cant.</th>
            <th className="num">Cost unitar</th>
            <th className="num">De la finanțator</th>
            <th className="num">Alte surse</th>
          </tr>
        </thead>
        <tbody>
          {lines?.map((l) => (
            <tr key={l.id} className={kids.has(l.id) ? "grp" : ""}>
              <td>{l.code}</td>
              <td>
                {l.name}
                {l.in_use && <span className="tag">folosită</span>}
              </td>
              <td>{l.unit}</td>
              <td className="num">{l.quantity ? n(l.quantity) : ""}</td>
              <td className="num">{money(l.unit_cost)}</td>
              <td className="num">{money(l.planned_amount)}</td>
              <td className="num">
                {n(l.cofinancing_amount) ? money(l.cofinancing_amount) : ""}
              </td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <td colSpan={5}>Total de la finanțator</td>
            <td className="num">
              <b>{money(total)}</b>
            </td>
            <td />
          </tr>
        </tfoot>
      </table>
    </div>
  );
}

function lineFlags(l: PLine, periods: number, server: Flag[]): Flag[] {
  if (l.kind !== "line") return [];
  const out = server.filter(
    (f) => f.field === "code" || f.field === "name" || f.field === "donor",
  );
  const donor = n(l.donor),
    own = n(l.own),
    other = n(l.other),
    total = n(l.total);
  if (Math.abs(donor + own + other - total) > 0.5)
    out.push({
      field: "total",
      msg: `Surse ${money(donor + own + other)} ≠ total ${money(total)}`,
    });
  if (l.qty && l.unit_cost) {
    const p = n(l.qty) * n(l.unit_cost);
    if (Math.abs(p - total) > 0.5 && Math.abs(p - donor) > 0.5)
      out.push({
        field: "unit_cost",
        msg: `Cantitate × cost = ${money(p)}, totalul e ${money(total)}`,
      });
  }
  if (periods) {
    const s = (l.periods ?? []).reduce((a, x) => a + n(x), 0);
    if (Math.abs(s - donor) > 0.5 && Math.abs(s - total) > 0.5)
      out.push({
        field: "periods",
        msg: `Pe perioade ${money(s)} ≠ de la finanțator ${money(donor)}`,
      });
  }
  return out;
}

/** Încărcarea bugetului: fișierul (calculator / Drive) → tabelul cu roșu unde programul nu e sigur → salvare. */
function BudgetImport({
  orgId,
  grants,
  grantId,
  onDone,
  onCancel,
}: {
  orgId: string;
  grants: GrantOv[];
  grantId?: string;
  onDone: (grantId: string) => void;
  onCancel?: () => void;
}) {
  const base = `/organizations/${orgId}/donor`;
  const [busy, setBusy] = useState(false);
  const [scope, setScope] = useState<"donor" | "all">("donor");
  const [side, setSide] = useState(true); // originalul alături
  const [pick, setPick] = useState<number | null>(null); // rândul din foaia originală
  const [err, setErr] = useState<string | null>(null);
  const [p, setP] = useState<Parsed | null>(null);
  const [lines, setLines] = useState<PLine[]>([]);
  const [server, setServer] = useState<Flag[][]>([]);
  const [target, setTarget] = useState<string>(grantId ?? "");
  const [ng, setNg] = useState({
    code: "",
    title: "",
    currency: "EUR",
    start: "",
    end: "",
  });
  const [onlyBad, setOnlyBad] = useState(false);
  const [old, setOld] = useState<ExistingLine[] | null>(null);
  useEffect(() => {
    if (!target) return setOld(null);
    api<ExistingLine[]>(`/organizations/${orgId}/grants/${target}/budget-lines`)
      .then(setOld)
      .catch(() => setOld(null));
  }, [orgId, target]);

  const parse = async (f: Picked) => {
    setBusy(true);
    setErr(null);
    try {
      const d = await api<Parsed>(`${base}/budget/parse`, {
        method: "POST",
        body: f,
      });
      setP(d);
      setLines(d.lines.map((l) => ({ ...l })));
      setServer(d.lines.map((l) => l.flags));
      if (!grantId) setTarget(d.match_grant_id ?? "");
      setNg({
        code: "",
        title: d.meta.title ?? "",
        currency: d.meta.currency ?? "EUR",
        start: d.meta.start ?? "",
        end: d.meta.end ?? "",
      });
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const periods = p?.periods.length ?? 0;
  const flags = useMemo(
    () => lines.map((l, i) => lineFlags(l, periods, server[i] ?? [])),
    [lines, server, periods],
  );
  const bad = flags.filter((f) => f.length).length;
  const set = (i: number, patch: Partial<PLine>, field: string) => {
    setLines((ls) => ls.map((l, k) => (k === i ? { ...l, ...patch } : l)));
    setServer((s) =>
      s.map((f, k) => (k === i ? f.filter((x) => x.field !== field) : f)),
    );
  };
  const setPer = (i: number, k: number, v: string) => {
    const per = [...(lines[i].periods ?? [])];
    per[k] = v;
    set(i, { periods: per }, "periods");
  };
  const totals = lines
    .filter((l) => l.kind === "line")
    .reduce(
      (a, l) => ({ donor: a.donor + n(l.donor), total: a.total + n(l.total) }),
      { donor: 0, total: 0 },
    );
  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      const body = {
        grant_id: target || null,
        new_grant: target ? null : { ...ng },
        periods: p?.periods ?? [],
        scope,
        lines: lines.map((l) => ({
          code: l.code,
          name: l.name,
          kind: l.kind,
          unit: l.unit ?? null,
          qty: dec(l.qty) || null,
          unit_cost: dec(l.unit_cost) || null,
          donor: dec(l.donor) || "0",
          own: dec(l.own) || "0",
          other: dec(l.other) || "0",
          periods: (l.periods ?? []).map((x) => dec(x)),
          spec: l.spec ?? null,
        })),
      };
      const r = await api<{
        grant_id: string;
        created: number;
        updated: number;
        kept_old: string[];
      }>(`${base}/budget/apply`, { method: "POST", body });
      onDone(r.grant_id);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const cls = (i: number, field: string) =>
    flags[i]?.some((f) => f.field === field) ? "bad" : "";
  const tip = (i: number, field: string) =>
    flags[i]
      ?.filter((f) => f.field === field)
      .map((f) => f.msg)
      .join("\n") || undefined;

  return (
    <div className="budget-import">
      <div className="bar">
        <h3 style={{ margin: 0 }}>Bugetul din Excel</h3>
        {onCancel && (
          <button className="b" onClick={onCancel}>
            ← Înapoi la buget
          </button>
        )}
      </div>
      {!p && (
        <>
          <FilePick
            orgId={orgId}
            accept=".xlsx,.xlsm"
            label="Bugetul aprobat de finanțator (Excel)"
            disabled={busy}
            onPick={(f) => void parse(f[0])}
          />
          <p className="muted">
            Programul găsește singur tabelul „Buget detaliat”: codurile,
            denumirile, cantitățile, costurile, sursele și împărțirea pe
            perioade. Ce nu e sigur iese cu roșu.
          </p>
        </>
      )}
      {busy && <p className="muted">Se citește…</p>}
      {err && <div className="msg error">{err}</div>}
      {p && (
        <>
          <div className="check-strip">
            <span className="chip">
              📄 {p.file_name} · foaia „{p.meta.sheet}”
            </span>
            <span className={`chip ${bad ? "red" : "green"}`}>
              {bad
                ? `⚠ ${bad} linii de verificat`
                : "✓ Toate liniile par corecte"}
            </span>
            {p.checks
              .filter((c) => !c.ok)
              .map((c) => (
                <span key={c.label} className="chip red" title={c.msg}>
                  ⚠ {c.msg}
                </span>
              ))}
            {p.checks.some((c) => c.ok) && (
              <span className="chip green">
                ✓ {p.checks.filter((c) => c.ok).length} subtotaluri se potrivesc
              </span>
            )}
            <label className="chip">
              <input
                type="checkbox"
                checked={onlyBad}
                onChange={(e) => setOnlyBad(e.target.checked)}
              />{" "}
              doar cele de verificat
            </label>
            {p.original && (
              <label className="chip">
                <input
                  type="checkbox"
                  checked={side}
                  onChange={(e) => setSide(e.target.checked)}
                />{" "}
                originalul alături
              </label>
            )}
            <button className="b" onClick={() => setP(null)}>
              Alt fișier
            </button>
          </div>
          <div className={side && p.original ? "budget-split" : ""}>
            <div className="table-scroll">
              <table className="grid edit budget-edit">
                <thead>
                  <tr>
                    <th>Cod</th>
                    <th>Denumirea liniei</th>
                    <th>U/M</th>
                    <th className="num">Cant.</th>
                    <th className="num">Cost unitar</th>
                    <th className="num">Finanțator</th>
                    <th className="num">Proprie</th>
                    <th className="num">Alți donatori</th>
                    <th className="num">Total</th>
                    {p.periods.map((x) => (
                      <th key={x.no} className="num" title={x.label}>
                        Perioada {x.no}
                        <br />
                        <span className="muted small">{x.label}</span>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {lines.map((l, i) =>
                    onlyBad && !flags[i].length ? null : l.kind !== "line" ? (
                      <tr
                        key={i}
                        id={`bl-${i}`}
                        className={`grp${l.row && l.row === pick ? " pick" : ""}`}
                        onFocusCapture={() => setPick(l.row ?? null)}
                        onClick={() => setPick(l.row ?? null)}
                      >
                        <td>
                          <input
                            value={l.code}
                            onChange={(e) =>
                              set(i, { code: e.target.value }, "code")
                            }
                          />
                        </td>
                        <td colSpan={4}>
                          <input
                            value={l.name}
                            onChange={(e) =>
                              set(i, { name: e.target.value }, "name")
                            }
                          />
                        </td>
                        <td className="num">
                          {money(
                            lines
                              .filter(
                                (x) =>
                                  x.kind === "line" &&
                                  x.code.startsWith(l.code + "."),
                              )
                              .reduce((a, x) => a + n(x.donor), 0),
                          )}
                        </td>
                        <td colSpan={3 + p.periods.length} />
                      </tr>
                    ) : (
                      <tr
                        key={i}
                        id={`bl-${i}`}
                        className={`${flags[i].length ? "row-bad" : ""}${l.row && l.row === pick ? " pick" : ""}`}
                        onFocusCapture={() => setPick(l.row ?? null)}
                        onClick={() => setPick(l.row ?? null)}
                      >
                        <td className={cls(i, "code")} title={tip(i, "code")}>
                          <input
                            value={l.code}
                            onChange={(e) =>
                              set(i, { code: e.target.value }, "code")
                            }
                          />
                        </td>
                        <td
                          className={cls(i, "name")}
                          title={tip(i, "name") ?? l.spec ?? undefined}
                        >
                          <input
                            value={l.name}
                            onChange={(e) =>
                              set(i, { name: e.target.value }, "name")
                            }
                          />
                        </td>
                        <td>
                          <input
                            className="short"
                            value={l.unit ?? ""}
                            onChange={(e) =>
                              set(i, { unit: e.target.value }, "unit")
                            }
                          />
                        </td>
                        <td className="num">
                          <input
                            className="short"
                            value={l.qty ?? ""}
                            onChange={(e) =>
                              set(i, { qty: e.target.value }, "qty")
                            }
                          />
                        </td>
                        <td
                          className={`num ${cls(i, "unit_cost")}`}
                          title={tip(i, "unit_cost")}
                        >
                          <input
                            className="short"
                            value={l.unit_cost ?? ""}
                            onChange={(e) =>
                              set(i, { unit_cost: e.target.value }, "unit_cost")
                            }
                          />
                        </td>
                        <td
                          className={`num ${cls(i, "donor")}`}
                          title={tip(i, "donor")}
                        >
                          <input
                            className="short"
                            value={l.donor ?? ""}
                            onChange={(e) =>
                              set(i, { donor: e.target.value }, "donor")
                            }
                          />
                        </td>
                        <td className="num">
                          <input
                            className="short"
                            value={l.own ?? ""}
                            onChange={(e) =>
                              set(i, { own: e.target.value }, "own")
                            }
                          />
                        </td>
                        <td className="num">
                          <input
                            className="short"
                            value={l.other ?? ""}
                            onChange={(e) =>
                              set(i, { other: e.target.value }, "other")
                            }
                          />
                        </td>
                        <td
                          className={`num ${cls(i, "total")}`}
                          title={tip(i, "total")}
                        >
                          <input
                            className="short"
                            value={l.total ?? ""}
                            onChange={(e) =>
                              set(i, { total: e.target.value }, "total")
                            }
                          />
                        </td>
                        {p.periods.map((x, k) => (
                          <td
                            key={x.no}
                            className={`num ${cls(i, "periods")}`}
                            title={tip(i, "periods")}
                          >
                            <input
                              className="short"
                              value={l.periods?.[k] ?? ""}
                              onChange={(e) => setPer(i, k, e.target.value)}
                            />
                          </td>
                        ))}
                      </tr>
                    ),
                  )}
                </tbody>
                <tfoot>
                  <tr>
                    <td colSpan={5}>Total</td>
                    <td className="num">
                      <b>{money(totals.donor)}</b>
                    </td>
                    <td colSpan={2} />
                    <td className="num">
                      <b>{money(totals.total)}</b>
                    </td>
                    {p.periods.map((x, k) => (
                      <td key={x.no} className="num">
                        {money(
                          lines
                            .filter((l) => l.kind === "line")
                            .reduce((a, l) => a + n(l.periods?.[k]), 0),
                        )}
                      </td>
                    ))}
                  </tr>
                </tfoot>
              </table>
            </div>
            {side && p.original && (
              <OriginalSheet
                sheet={p.original}
                row={pick}
                onRow={(r) => {
                  setPick(r);
                  const i = lines.findIndex((l) => l.row === r);
                  if (i >= 0) {
                    const tr = document.getElementById(`bl-${i}`);
                    const box = tr?.closest<HTMLElement>(".table-scroll");
                    if (tr && box)
                      box.scrollTop = tr.offsetTop - box.clientHeight / 2;
                  }
                }}
              />
            )}
          </div>
          {bad > 0 && (
            <ul className="bad-list">
              {lines.map((l, i) =>
                flags[i].length ? (
                  <li key={i}>
                    <b>{l.code || "fără cod"}</b> {l.name.slice(0, 60)}:{" "}
                    {flags[i].map((f) => f.msg).join("; ")}
                  </li>
                ) : null,
              )}
            </ul>
          )}
          {old && old.length > 0 && <BudgetDiff old={old} lines={lines} />}
          <div className="save-box">
            {!grantId && (
              <label>
                Bugetul merge în:{" "}
                <select
                  value={target}
                  onChange={(e) => setTarget(e.target.value)}
                >
                  <option value="">＋ proiect nou</option>
                  {grants.map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.code} — {g.title}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {!target && (
              <div className="ng-form">
                <input
                  placeholder="Codul (ex. contractul de grant)"
                  value={ng.code}
                  onChange={(e) => setNg({ ...ng, code: e.target.value })}
                />
                <input
                  placeholder="Denumirea proiectului"
                  value={ng.title}
                  onChange={(e) => setNg({ ...ng, title: e.target.value })}
                  style={{ flex: 2 }}
                />
                <select
                  value={ng.currency}
                  onChange={(e) => setNg({ ...ng, currency: e.target.value })}
                >
                  {["EUR", "USD", "MDL", "RON"].map((c) => (
                    <option key={c}>{c}</option>
                  ))}
                </select>
                <input
                  type="date"
                  value={ng.start}
                  onChange={(e) => setNg({ ...ng, start: e.target.value })}
                />
                <input
                  type="date"
                  value={ng.end}
                  onChange={(e) => setNg({ ...ng, end: e.target.value })}
                />
              </div>
            )}
            <select
              value={scope}
              onChange={(e) => setScope(e.target.value as "donor" | "all")}
              title="Ce intră în planul proiectului, în execuția pe linii și în rapoarte"
            >
              <option value="donor">
                Doar partea finanțatorului ({totals.donor.toFixed(2)})
              </option>
              <option value="all">
                Tot bugetul, cu celelalte surse ({totals.total.toFixed(2)})
              </option>
            </select>
            <button
              className="b primary"
              disabled={
                busy ||
                (!target && (!ng.code || !ng.title || !ng.start || !ng.end))
              }
              onClick={() => void save()}
            >
              ✓ Salvează bugetul în proiect
            </button>
            {bad > 0 && (
              <span className="warn">
                Mai sunt {bad} linii cu roșu — se poate salva și așa.
              </span>
            )}
          </div>
        </>
      )}
    </div>
  );
}

/* ───────────── ② rapoartele ───────────── */

/** Bugetul încărcat din nou: ce se schimbă față de liniile din program (bugetul vechi rămâne în istoric). */
function BudgetDiff({ old, lines }: { old: ExistingLine[]; lines: PLine[] }) {
  const norm = (c: string) => c.trim().replace(/\.+$/, "");
  const before = new Map(old.map((l) => [norm(l.code), l]));
  const after = new Map(
    lines.filter((l) => l.kind === "line").map((l) => [norm(l.code), l]),
  );
  const leafOld = old.filter((l) => !old.some((o) => o.parent_id === l.id));
  const added = [...after.keys()].filter((c) => !before.has(c));
  const changed = [...after.entries()].filter(
    ([c, l]) =>
      before.has(c) &&
      Math.abs(n(before.get(c)!.planned_amount) - n(l.donor)) > 0.004,
  );
  const gone = leafOld.filter((l) => !after.has(norm(l.code)));
  if (!added.length && !changed.length && !gone.length)
    return (
      <div className="msg">
        Sumele și liniile sunt aceleași ca în bugetul din program.
      </div>
    );
  return (
    <div className="budget-diff">
      <b>Ce se schimbă față de bugetul din program</b>
      {changed.length > 0 && (
        <div>
          <span className="chip">✎ {changed.length} sume schimbate</span>{" "}
          {changed.map(([c, l]) => (
            <span key={c} className="diff-item">
              {c}: {money(before.get(c)!.planned_amount)} →{" "}
              <b>{money(l.donor)}</b>
            </span>
          ))}
        </div>
      )}
      {added.length > 0 && (
        <div>
          <span className="chip green">＋ {added.length} linii noi</span>{" "}
          {added.map((c) => (
            <span key={c} className="diff-item">
              {c} {after.get(c)!.name.slice(0, 40)}
            </span>
          ))}
        </div>
      )}
      {gone.length > 0 && (
        <div>
          <span className="chip red">
            − {gone.length} linii lipsesc din fișier
          </span>{" "}
          {gone.map((l) => (
            <span key={l.id} className="diff-item">
              {l.code} {l.name.slice(0, 40)}
              {l.in_use ? " (folosită — rămâne)" : " (rămâne în program)"}
            </span>
          ))}
        </div>
      )}
      <span className="muted">
        Bugetul de dinainte se păstrează în Administrare → Jurnal de audit.
      </span>
    </div>
  );
}

function nextPeriod(g: GrantOv): { start: string; end: string } {
  const used = new Set(g.reports.map((r) => r.period_start));
  const p = g.periods.find((x) => !used.has(x.start));
  if (p) return { start: p.start, end: p.end };
  const last = g.reports[g.reports.length - 1];
  if (last) {
    const d = new Date(last.period_end);
    d.setDate(d.getDate() + 1);
    return { start: d.toISOString().slice(0, 10), end: g.end ?? "" };
  }
  return { start: g.start ?? "", end: g.end ?? "" };
}

function ReportsTab({
  orgId,
  grant,
  onChanged,
}: {
  orgId: string;
  grant: GrantOv;
  onChanged: () => void;
}) {
  const base = `/organizations/${orgId}/donor`;
  const [open, setOpen] = useState<string | null>(
    grant.reports[grant.reports.length - 1]?.id ?? null,
  );
  const [form, setForm] = useState<{ start: string; end: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);
  useEffect(
    () => setOpen(grant.reports[grant.reports.length - 1]?.id ?? null),
    [grant.id],
  ); // eslint-disable-line react-hooks/exhaustive-deps
  const create = async () => {
    if (!form) return;
    setErr(null);
    try {
      const v = await api<View>(`${base}/grants/${grant.id}/reports`, {
        method: "POST",
        body: { period_start: form.start, period_end: form.end },
      });
      setForm(null);
      setOpen(v.report.id);
      onChanged();
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  return (
    <div>
      <div className="report-strip">
        {grant.reports.map((r) => (
          <button
            key={r.id}
            className={`rep-pill${open === r.id ? " on" : ""}`}
            onClick={() => setOpen(r.id)}
          >
            <b>Raport nr. {r.number}</b>
            <span>
              {day(r.period_start)} – {day(r.period_end)}
            </span>
            <span className={`st ${r.status}`}>
              {r.status === "draft"
                ? "în lucru"
                : r.status === "sent"
                  ? "trimis"
                  : "aprobat"}
            </span>
          </button>
        ))}
        <button
          className="rep-pill add"
          onClick={() => setForm(nextPeriod(grant))}
          disabled={!grant.lines}
        >
          ＋ Raport nou
        </button>
        <button
          className="rep-pill add"
          onClick={() => setImporting(true)}
          disabled={!grant.lines}
          title="Proiect început înainte de program: rapoartele deja trimise, citite din formularul completat"
        >
          📥 Preia rapoartele deja depuse
        </button>
      </div>
      {importing && (
        <ImportPrior
          orgId={orgId}
          grant={grant}
          onClose={() => setImporting(false)}
          onDone={(id) => {
            setImporting(false);
            setOpen(id);
            onChanged();
          }}
        />
      )}
      {!grant.lines && (
        <div className="msg">Întâi încărcați bugetul (fila ① Bugetul).</div>
      )}
      {form && (
        <div className="new-report">
          Perioada raportului:
          <input
            type="date"
            value={form.start}
            onChange={(e) => setForm({ ...form, start: e.target.value })}
          />
          –
          <input
            type="date"
            value={form.end}
            onChange={(e) => setForm({ ...form, end: e.target.value })}
          />
          {grant.periods.length > 0 && (
            <select
              value=""
              onChange={(e) => {
                const p = grant.periods.find(
                  (x) => String(x.no) === e.target.value,
                );
                if (p) setForm({ start: p.start, end: p.end });
              }}
            >
              <option value="">din buget…</option>
              {grant.periods.map((x) => (
                <option key={x.no} value={x.no}>
                  Perioada {x.no}: {x.label}
                </option>
              ))}
            </select>
          )}
          <button className="b primary" onClick={() => void create()}>
            Fă raportul
          </button>
          <button className="b" onClick={() => setForm(null)}>
            Renunță
          </button>
          <span className="muted">
            Programul adună singur plățile din perioadă pe linii de buget.
          </span>
        </div>
      )}
      {err && <div className="msg error">{err}</div>}
      {open && (
        <ReportEditor
          key={open}
          orgId={orgId}
          reportId={open}
          onChanged={onChanged}
          onDeleted={() => {
            setOpen(null);
            onChanged();
          }}
        />
      )}
    </div>
  );
}

function ReportEditor({
  orgId,
  reportId,
  onChanged,
  onDeleted,
}: {
  orgId: string;
  reportId: string;
  onChanged: () => void;
  onDeleted: () => void;
}) {
  const base = `/organizations/${orgId}/donor`;
  const [v, setV] = useState<View | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [pane, setPane] = useState<
    "lines" | "rows" | "folders" | "money" | "excel" | "adv" | "ledger"
  >("rows");
  // „adv” = tabelul de avansuri și datorii
  const [filter, setFilter] = useState<"all" | "bad" | "noline">("all");
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [rates, setRates] = useState(false);
  // ecranul dublu: raportul în stânga, documentele confirmative în dreapta
  const [docs, setDocs] = useState(
    () => localStorage.getItem("contahub.report.docs") === "1",
  );
  const [dfr, setDfr] = useState<number[]>(() => {
    try {
      const v = JSON.parse(
        localStorage.getItem("contahub.report.docsfr") ?? "",
      );
      return Array.isArray(v) && v.length === 2 ? v : [3, 2];
    } catch {
      return [3, 2];
    }
  });
  const [sel, setSel] = useState<string | null>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    localStorage.setItem("contahub.report.docs", docs ? "1" : "0");
  }, [docs]);
  const [preview, setPreview] = useState<{
    url: string;
    type: string;
    name: string;
  } | null>(null);
  const call = async (p: Promise<View>, msg?: string) => {
    setBusy(true);
    setErr(null);
    try {
      setV(await p);
      if (msg) setInfo(msg);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  useEffect(() => {
    void call(api<View>(`${base}/reports/${reportId}`));
  }, [base, reportId]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!v)
    return err ? (
      <div className="msg error">{err}</div>
    ) : (
      <p className="muted">Se încarcă…</p>
    );
  const cur = v.grant.currency;
  const fx = cur !== "MDL";
  const leafLines = v.summary.filter((s) => !s.is_group);
  const lineName = (id: string | null) => {
    const s = v.summary.find((x) => x.id === id);
    return s ? `${s.code} ${s.name}` : "";
  };
  const patch = (ids: string[], changes: Record<string, unknown>) =>
    call(
      api<View>(`${base}/rows`, { method: "PATCH", body: { ids, changes } }),
    );
  const rows = v.rows.filter((r) =>
    filter === "bad"
      ? !r.excluded && r.flags.length
      : filter === "noline"
        ? !r.excluded && !r.budget_line_id
        : true,
  );
  const groups: { line: SumLine | null; rows: Row[] }[] = [];
  for (const r of rows) {
    const line = v.summary.find((s) => s.id === r.budget_line_id) ?? null;
    const g = groups.find((x) => (x.line?.id ?? null) === (line?.id ?? null));
    if (g) g.rows.push(r);
    else groups.push({ line, rows: [r] });
  }
  const bad = (r: Row, f: string) =>
    r.flags.some((x) => x.field === f) ? "bad" : "";
  const tip = (r: Row, f: string) =>
    r.flags
      .filter((x) => x.field === f)
      .map((x) => x.msg)
      .join("\n") || undefined;
  const showDoc = async (docId: string, name: string) => {
    try {
      const f = await fileUrl(`${base}/documents/${docId}/original`);
      setPreview({ ...f, name });
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const addFile = (
    files: Picked[],
    extra: { row_id?: string; budget_line_id?: string },
  ) =>
    call(
      (async () => {
        let last: View | null = null;
        for (const f of files)
          last = await api<View>(`${base}/reports/${reportId}/files`, {
            method: "POST",
            body: { ...f, ...extra },
          });
        return last as View;
      })(),
      "Fișierul a fost adăugat",
    );
  const totalThis = v.rows
    .filter((r) => !r.excluded)
    .reduce((a, r) => a + n(r.amount_mdl), 0);
  const c = v.check;

  return (
    <div
      ref={wrapRef}
      className={`report-wrap${docs ? " with-docs" : ""}`}
      style={docs ? { gridTemplateColumns: columns(dfr) } : undefined}
    >
      <div className="report-ed">
        <div className="report-head">
          <div>
            <h3>
              Raport nr. {v.report.number} · {day(v.report.period_start)} –{" "}
              {day(v.report.period_end)}
            </h3>
            <TrancheChips
              tranches={v.tranches}
              currency={cur}
              onOpen={() => setRates(true)}
            />
            {rates && (
              <div className="modal-back" onClick={() => setRates(false)}>
                <div className="hub-modal" onClick={(e) => e.stopPropagation()}>
                  <div className="modal-head">
                    <h2>Tranșele și cursul — {v.grant.code}</h2>
                    <button className="b" onClick={() => setRates(false)}>
                      ✕
                    </button>
                  </div>
                  <div style={{ padding: "8px 16px 16px" }}>
                    <TrancheRates
                      orgId={orgId}
                      grantId={v.grant.id}
                      onChanged={() => {
                        void call(api<View>(`${base}/reports/${reportId}`));
                        onChanged();
                      }}
                    />
                  </div>
                </div>
              </div>
            )}
            {v.imported && (
              <span
                className="tag"
                title="Raportul a fost citit din formularul depus: se corectează aici, nu se reface din contabilitate"
              >
                📥 preluat din formular
              </span>
            )}
            <span className="rep-meta">
              Data raportului{" "}
              <input
                type="date"
                value={v.report.report_date ?? ""}
                onChange={(e) =>
                  void call(
                    api<View>(`${base}/reports/${reportId}`, {
                      method: "PATCH",
                      body: { report_date: e.target.value },
                    }),
                  )
                }
              />{" "}
              Starea{" "}
              <select
                value={v.report.status}
                onChange={(e) => {
                  void call(
                    api<View>(`${base}/reports/${reportId}`, {
                      method: "PATCH",
                      body: { status: e.target.value },
                    }),
                  );
                  onChanged();
                }}
              >
                <option value="draft">în lucru</option>
                <option value="sent">trimis</option>
                <option value="approved">aprobat</option>
              </select>
            </span>
          </div>
          <div className="report-actions">
            <button
              className="b"
              disabled={busy || v.imported}
              title={
                v.imported
                  ? "Raport preluat din formularul depus — nu se reface din contabilitate"
                  : "Preia din nou plățile din contabilitate; ce ați schimbat de mână rămâne"
              }
              onClick={() =>
                void call(
                  api<View>(`${base}/reports/${reportId}/regenerate`, {
                    method: "POST",
                  }),
                  "Plățile au fost preluate din nou",
                )
              }
            >
              ⟳ Preia din nou plățile
            </button>
            <button
              className="b primary"
              disabled={busy}
              onClick={async () => {
                try {
                  const nt = await api<{ notes: string[]; file_name: string }>(
                    `${base}/reports/${reportId}/export-notes`,
                  );
                  await downloadFile(
                    `${base}/reports/${reportId}/export`,
                    nt.file_name,
                  );
                  setInfo(
                    nt.notes.length
                      ? nt.notes.join(" · ")
                      : "Raportul Excel a fost descărcat",
                  );
                } catch (e) {
                  setErr((e as Error).message);
                }
              }}
            >
              ⬇ Raportul Excel
            </button>
            <button
              className={`b${docs ? " on" : ""}`}
              title="Ecran dublu: raportul într-o parte, documentele confirmative în cealaltă"
              onClick={() => {
                setDocs(!docs);
                if (!docs && !sel) {
                  const first = v.rows.find((r) => !r.excluded);
                  if (first) setSel(first.id);
                }
              }}
            >
              {docs ? "◧ Închide documentele" : "◨ Documente alături"}
            </button>
            <button
              className="b"
              disabled={busy}
              onClick={() =>
                void downloadFile(
                  `${base}/reports/${reportId}/archive.zip`,
                  "raport.zip",
                ).catch((e: Error) => setErr(e.message))
              }
            >
              🗂 Mapele (ZIP)
            </button>
            <button
              className="b"
              disabled={busy}
              title="Pune mapele și raportul în arhiva aleasă (Google Drive sau mapa de pe calculator)"
              onClick={async () => {
                setBusy(true);
                try {
                  const r = await api<{
                    uploaded: number;
                    missing: string[];
                    errors: string[];
                    folder: string;
                  }>(`${base}/reports/${reportId}/archive`, { method: "POST" });
                  setInfo(
                    `În arhivă: ${r.uploaded} fișiere în „${r.folder}”` +
                      (r.missing.length
                        ? ` · lipsesc ${r.missing.length}`
                        : "") +
                      (r.errors.length
                        ? ` · erori: ${r.errors.slice(0, 3).join("; ")}`
                        : ""),
                  );
                } catch (e) {
                  setErr((e as Error).message);
                } finally {
                  setBusy(false);
                }
              }}
            >
              ☁ Pune în arhivă
            </button>
          </div>
        </div>
        <TemplateBox
          orgId={orgId}
          reportId={reportId}
          name={v.report.template_name}
          onChanged={(nm) =>
            setV({ ...v, report: { ...v.report, template_name: nm } })
          }
        />
        {err && <div className="msg error">{err}</div>}
        {info && (
          <div className="msg ok" onClick={() => setInfo(null)}>
            {info}
          </div>
        )}
        <div className="rep-summary">
          <div className="rep-total">
            <b>{v.rows.filter((r) => !r.excluded).length}</b> plăți
            <span className="sep" />
            <b>{money(totalThis)}</b> MDL
            {fx && (
              <>
                <span className="sep" />
                <b>{money(v.money.spent_eur)}</b> {cur}
              </>
            )}
          </div>
          {!c.no_line && !c.unsure && !c.no_rate && !c.over ? (
            <div className="verify ok">✓ Totul e în ordine</div>
          ) : (
            <div className="verify">
              <div className="verify-title">De verificat</div>
              {c.no_line > 0 && (
                <div className="verify-row">
                  <span className="n">{c.no_line}</span>
                  <span>
                    plăți nu au linie de buget — alegeți linia la fiecare
                  </span>
                  <button
                    className={`b${filter === "noline" ? " on" : ""}`}
                    onClick={() => {
                      setPane("rows");
                      setFilter(filter === "noline" ? "all" : "noline");
                    }}
                  >
                    {filter === "noline" ? "Arată toate" : "Arată-le"}
                  </button>
                </div>
              )}
              {c.unsure > 0 && (
                <div className="verify-row">
                  <span className="n">{c.unsure}</span>
                  <span>
                    plăți cu roșu — linia e ghicită, suma e negativă sau data nu
                    s-a citit; verificați-le cu documentul
                  </span>
                  <button
                    className={`b${filter === "bad" ? " on" : ""}`}
                    onClick={() => {
                      setPane("rows");
                      setFilter(filter === "bad" ? "all" : "bad");
                    }}
                  >
                    {filter === "bad" ? "Arată toate" : "Arată-le"}
                  </button>
                </div>
              )}
              {c.no_rate > 0 && (
                <div className="verify-row">
                  <span className="n">{c.no_rate}</span>
                  <span>
                    plăți fără curs — tranșa lor nu are curs; scrieți cursul sau
                    suma primită în lei
                  </span>
                  <button className="b" onClick={() => setRates(true)}>
                    Tranșele
                  </button>
                </div>
              )}
              {c.over > 0 && (
                <div className="verify-row">
                  <span className="n">{c.over}</span>
                  <span>
                    {c.over === 1 ? "linie cheltuită" : "linii cheltuite"} peste
                    suma din buget
                  </span>
                  <button className="b" onClick={() => setPane("lines")}>
                    Vezi liniile
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
        <nav className="pane-tabs">
          <button
            className={pane === "rows" ? "on" : ""}
            onClick={() => setPane("rows")}
          >
            Plățile
          </button>
          <button
            className={pane === "lines" ? "on" : ""}
            onClick={() => setPane("lines")}
          >
            Pe linii de buget
          </button>
          <button
            className={pane === "folders" ? "on" : ""}
            onClick={() => setPane("folders")}
          >
            Mapele cu documente
          </button>
          <button
            className={pane === "money" ? "on" : ""}
            onClick={() => setPane("money")}
          >
            Bani primiți și sold
          </button>
          <button
            className={pane === "adv" ? "on" : ""}
            onClick={() => setPane("adv")}
          >
            Avansuri și datorii
          </button>
          <button
            className={pane === "ledger" ? "on" : ""}
            onClick={() => setPane("ledger")}
          >
            În contabilitate
          </button>
          <button
            className={pane === "excel" ? "on" : ""}
            onClick={() => setPane("excel")}
          >
            Foaia raportului
          </button>
          <span style={{ flex: 1 }} />
          <button
            className="b danger-link"
            onClick={async () => {
              if (
                !window.confirm(
                  `Ștergeți raportul nr. ${v.report.number}? Plățile din contabilitate rămân.`,
                )
              )
                return;
              await api(`${base}/reports/${reportId}`, { method: "DELETE" });
              onDeleted();
            }}
          >
            Șterge raportul
          </button>
        </nav>

        {pane === "rows" && (
          <>
            {checked.size > 0 && (
              <div className="bulk-bar">
                <b>{checked.size} bifate:</b>
                <select
                  value=""
                  onChange={(e) => {
                    if (!e.target.value) return;
                    void patch([...checked], {
                      budget_line_id: e.target.value,
                    });
                    setChecked(new Set());
                  }}
                >
                  <option value="">mută pe linia…</option>
                  {leafLines.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.code} {s.name}
                    </option>
                  ))}
                </select>
                <button
                  className="b"
                  onClick={() => {
                    void patch([...checked], { excluded: true });
                    setChecked(new Set());
                  }}
                >
                  Scoate din raport
                </button>
                <button
                  className="b"
                  onClick={() => {
                    void patch([...checked], { excluded: false });
                    setChecked(new Set());
                  }}
                >
                  Readu în raport
                </button>
                <button
                  className="b"
                  onClick={() => {
                    void patch([...checked], { reset: true });
                    setChecked(new Set());
                  }}
                >
                  ↺ Ca în contabilitate
                </button>
                <button className="b" onClick={() => setChecked(new Set())}>
                  Renunță
                </button>
              </div>
            )}
            <div className="table-scroll">
              <table className="grid edit report-rows">
                <thead>
                  <tr>
                    <th>
                      <input
                        type="checkbox"
                        checked={
                          rows.length > 0 &&
                          rows.every((r) => checked.has(r.id))
                        }
                        onChange={(e) =>
                          setChecked(
                            e.target.checked
                              ? new Set(rows.map((r) => r.id))
                              : new Set(),
                          )
                        }
                      />
                    </th>
                    <th>Data plății</th>
                    <th>Nr. doc. plată</th>
                    <th>Documente confirmative</th>
                    <th>Destinatarul</th>
                    <th>Descrierea</th>
                    <th className="num">MDL</th>
                    {fx && <th className="num">Curs</th>}
                    {fx && <th className="num">{cur}</th>}
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {groups.map((g) => (
                    <Fragment key={g.line?.id ?? "none"}>
                      <tr className={`line-head${g.line ? "" : " none"}`}>
                        <td colSpan={6}>
                          {g.line ? (
                            <>
                              <b>{g.line.code}</b> {g.line.name}
                              <span className="muted">
                                {" "}
                                · buget {money(g.line.planned)} {cur} · cheltuit
                                total {money(g.line.total)} (
                                {g.line.percent ?? 0}
                                %)
                              </span>
                              {g.line.over && (
                                <span className="tag red">peste buget</span>
                              )}
                            </>
                          ) : (
                            <b>
                              ⚠ Fără linie de buget — alegeți linia pentru
                              fiecare plată
                            </b>
                          )}
                        </td>
                        <td className="num">
                          <b>
                            {money(
                              g.rows
                                .filter((r) => !r.excluded)
                                .reduce((a, r) => a + n(r.amount_mdl), 0),
                            )}
                          </b>
                        </td>
                        {fx && <td />}
                        {fx && (
                          <td className="num">
                            <b>
                              {money(
                                g.rows
                                  .filter((r) => !r.excluded)
                                  .reduce((a, r) => a + n(r.amount_eur), 0),
                              )}
                            </b>
                          </td>
                        )}
                        <td>
                          {g.line && (
                            <FilePick
                              compact
                              orgId={orgId}
                              multiple
                              onPick={(f) =>
                                void addFile(f, { budget_line_id: g.line!.id })
                              }
                            />
                          )}
                        </td>
                      </tr>
                      {g.rows.map((r) => (
                        <tr
                          key={r.id}
                          className={`${r.excluded ? "excluded" : ""}${r.flags.length && !r.excluded ? " row-bad" : ""}${docs && sel === r.id ? " row-sel" : ""}`}
                          onClick={docs ? () => setSel(r.id) : undefined}
                        >
                          <td>
                            <input
                              type="checkbox"
                              checked={checked.has(r.id)}
                              onChange={(e) => {
                                const s = new Set(checked);
                                if (e.target.checked) s.add(r.id);
                                else s.delete(r.id);
                                setChecked(s);
                              }}
                            />
                          </td>
                          <td
                            className={bad(r, "pay_date")}
                            title={tip(r, "pay_date")}
                          >
                            <Cell
                              type="date"
                              value={r.pay_date}
                              onSave={(x) =>
                                void patch([r.id], { pay_date: x || null })
                              }
                            />
                          </td>
                          <td>
                            <Cell
                              value={r.pay_doc}
                              onSave={(x) => void patch([r.id], { pay_doc: x })}
                            />
                          </td>
                          <td
                            className={bad(r, "docs_text")}
                            title={tip(r, "docs_text")}
                          >
                            <Cell
                              value={r.docs_text}
                              area
                              onSave={(x) =>
                                void patch([r.id], { docs_text: x })
                              }
                            />
                            <div className="doc-links">
                              {r.doc_ids.map((d, k) => (
                                <button
                                  key={d}
                                  className="link"
                                  onClick={() =>
                                    docs
                                      ? setSel(r.id)
                                      : void showDoc(
                                          d,
                                          `${r.pay_doc ?? ""} (${k + 1})`,
                                        )
                                  }
                                >
                                  👁{" "}
                                  {k === r.doc_ids.length - 1 &&
                                  r.doc_ids.length > 1
                                    ? "ordinul"
                                    : r.kind === "invoice" && k === 0
                                      ? "factura"
                                      : "documentul"}
                                </button>
                              ))}
                              {r.files.map((f) => (
                                <span key={f.id} className="file-chip">
                                  📎 {f.name}
                                  <button
                                    className="link"
                                    title="Scoate fișierul"
                                    onClick={() =>
                                      void call(
                                        api<View>(`${base}/files/${f.id}`, {
                                          method: "DELETE",
                                        }),
                                      )
                                    }
                                  >
                                    ×
                                  </button>
                                </span>
                              ))}
                            </div>
                          </td>
                          <td>
                            <Cell
                              value={r.payee}
                              onSave={(x) => void patch([r.id], { payee: x })}
                            />
                          </td>
                          <td
                            className={
                              bad(r, "budget_line_id") || bad(r, "over")
                            }
                            title={tip(r, "budget_line_id") ?? tip(r, "over")}
                          >
                            <Cell
                              value={r.description}
                              area
                              onSave={(x) =>
                                void patch([r.id], { description: x })
                              }
                            />
                            <select
                              className={`line-sel${r.budget_line_id ? "" : " bad"}`}
                              value={r.budget_line_id ?? ""}
                              onChange={(e) =>
                                void patch([r.id], {
                                  budget_line_id: e.target.value || null,
                                })
                              }
                              title={lineName(r.budget_line_id)}
                            >
                              <option value="">— alegeți linia —</option>
                              {leafLines.map((s) => (
                                <option key={s.id} value={s.id}>
                                  {s.code} {s.name}
                                </option>
                              ))}
                            </select>
                            {r.kind && (
                              <span className="tag">
                                {KIND_TXT[r.kind] ?? r.kind}
                              </span>
                            )}
                            {r.edited && !r.manual && (
                              <span
                                className="tag"
                                title="Schimbat de mână — regenerarea nu-l atinge"
                              >
                                ✎
                              </span>
                            )}
                          </td>
                          <td
                            className={`num ${bad(r, "amount_mdl")}`}
                            title={tip(r, "amount_mdl")}
                          >
                            <Cell
                              num
                              value={r.amount_mdl}
                              onSave={(x) =>
                                void patch([r.id], {
                                  amount_mdl: dec(x) || "0",
                                })
                              }
                            />
                          </td>
                          {fx && (
                            <>
                              <td
                                className={`num ${bad(r, "rate")}${r.rate ? "" : " bad"}`}
                                title={
                                  tip(r, "rate") ??
                                  (r.tranche_no
                                    ? `tranșa ${r.tranche_no}`
                                    : undefined)
                                }
                              >
                                <div className="rate-row">
                                  <select
                                    className={`tr-pick${r.rate_mode === "tranche" ? " on" : ""}`}
                                    value={
                                      r.rate_mode === "tranche"
                                        ? String(r.tranche_no ?? "")
                                        : ""
                                    }
                                    title={
                                      r.rate_mode === "tranche"
                                        ? `Tranșa aleasă de mână: #${r.tranche_no} — cursul o urmează`
                                        : `Automat: tranșele în ordine${r.tranche_no ? ` (acum #${r.tranche_no})` : ""}`
                                    }
                                    onChange={(e) =>
                                      void patch([r.id], {
                                        tranche_no: e.target.value
                                          ? Number(e.target.value)
                                          : null,
                                      })
                                    }
                                  >
                                    <option value="">
                                      {r.tranche_no
                                        ? `#${r.tranche_no}`
                                        : "auto"}
                                    </option>
                                    {v.tranches.map((t) => (
                                      <option key={t.id} value={t.number}>
                                        #{t.number}
                                        {t.rate
                                          ? ` · ${t.rate.replace(/0+$/, "").replace(/\.$/, "")}`
                                          : ""}
                                      </option>
                                    ))}
                                  </select>
                                  <Cell
                                    num
                                    value={r.rate}
                                    onSave={(x) =>
                                      void patch([r.id], {
                                        rate: dec(x) || null,
                                      })
                                    }
                                  />
                                  {r.rate_mode === "rate" && (
                                    <span
                                      className="hand"
                                      title="Curs scris de mână — rămâne și când se schimbă tranșa. Clic: înapoi la cursul tranșei"
                                      onClick={() =>
                                        void patch([r.id], { rate: null })
                                      }
                                    >
                                      ✎
                                    </span>
                                  )}
                                </div>
                              </td>
                              <td className="num">{money(r.amount_eur)}</td>
                            </>
                          )}
                          <td className="row-act">
                            <FilePick
                              compact
                              orgId={orgId}
                              multiple
                              onPick={(f) => void addFile(f, { row_id: r.id })}
                            />
                            {r.excluded ? (
                              <button
                                className="link"
                                onClick={() =>
                                  void patch([r.id], { excluded: false })
                                }
                              >
                                readu
                              </button>
                            ) : (
                              <button
                                className="link"
                                title={
                                  r.manual
                                    ? "Șterge rândul"
                                    : "Scoate din raport (rămâne în contabilitate)"
                                }
                                onClick={() =>
                                  void call(
                                    api<View>(`${base}/rows/${r.id}`, {
                                      method: "DELETE",
                                    }),
                                  )
                                }
                              >
                                {r.manual ? "șterge" : "scoate"}
                              </button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </Fragment>
                  ))}
                </tbody>
              </table>
            </div>
            <button
              className="b"
              onClick={() =>
                void call(
                  api<View>(`${base}/reports/${reportId}/rows`, {
                    method: "POST",
                    body: {
                      pay_date: v.report.period_end,
                      amount_mdl: "0",
                      description: "",
                    },
                  }),
                )
              }
            >
              ＋ Adaugă o plată de mână
            </button>
          </>
        )}

        {pane === "lines" && (
          <table className="grid report-lines">
            <thead>
              <tr>
                <th>Cod</th>
                <th>Linia de buget</th>
                <th className="num">Buget, {cur}</th>
                <th className="num">Anterior</th>
                <th className="num">Acest raport, MDL</th>
                <th className="num">Acest raport, {cur}</th>
                <th className="num">Total cheltuit</th>
                <th className="num">Rămas</th>
                <th>Folosit</th>
              </tr>
            </thead>
            <tbody>
              {v.summary.map((s) => (
                <tr
                  key={s.id}
                  className={`${s.is_group ? "grp" : ""}${s.over ? " over-row" : ""}`}
                >
                  <td>{s.code}</td>
                  <td>{s.name}</td>
                  <td className="num">{money(s.planned)}</td>
                  <td className="num">{money(s.prev)}</td>
                  <td className="num">{money(s.this_mdl)}</td>
                  <td className="num">{money(s.this)}</td>
                  <td className="num">{money(s.total)}</td>
                  <td className={`num${n(s.left) < 0 ? " neg" : ""}`}>
                    {money(s.left)}
                  </td>
                  <td>
                    <span className={`bar-pct${s.over ? " over" : ""}`}>
                      <i
                        style={{ width: `${Math.min(100, s.percent ?? 0)}%` }}
                      />
                    </span>{" "}
                    {s.percent ?? 0}%
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        {pane === "folders" && (
          <FoldersPane
            orgId={orgId}
            reportId={reportId}
            stamp={v}
            onAdd={(f, rowId) =>
              void addFile(f, rowId ? { row_id: rowId } : {})
            }
            onShow={showDoc}
          />
        )}

        {pane === "ledger" && (
          <LedgerPane orgId={orgId} reportId={reportId} grantId={v.grant.id} />
        )}

        {pane === "adv" && (
          <AdvancesPane
            orgId={orgId}
            reportId={reportId}
            tranches={
              [
                ...new Set(v.rows.map((r) => r.tranche_no).filter((x) => x)),
              ] as number[]
            }
            lines={leafLines}
            onSaved={() =>
              void call(
                api<View>(`${base}/reports/${reportId}`),
                "Tabelul a fost salvat",
              )
            }
          />
        )}

        {pane === "excel" && (
          <SheetGrid
            orgId={orgId}
            reportId={reportId}
            stamp={v}
            onChanged={() =>
              void call(api<View>(`${base}/reports/${reportId}`))
            }
            onRow={docs ? setSel : undefined}
          />
        )}

        {pane === "money" && (
          <div className="money-box">
            <div className="kpis">
              <div>
                <span>Primit de la finanțator</span>
                <b>{money(v.money.received_mdl)} MDL</b>
              </div>
              <div>
                <span>Cheltuit în rapoartele anterioare</span>
                <b>{money(v.money.spent_before_mdl)} MDL</b>
              </div>
              <div>
                <span>Cheltuit în acest raport</span>
                <b>{money(v.money.spent_mdl)} MDL</b>
              </div>
              <div className={n(v.money.balance_mdl) < 0 ? "neg" : ""}>
                <span>Sold la sfârșitul perioadei</span>
                <b>{money(v.money.balance_mdl)} MDL</b>
              </div>
            </div>
            <p className="muted">
              Comparați soldul cu extrasul bancar al contului proiectului la{" "}
              {day(v.report.period_end)}. Cursul fiecărei plăți vine din tranșa
              din care s-a plătit (prima tranșă se consumă întâi); tranșele și
              cursurile se schimbă la fila ③.
            </p>
          </div>
        )}

        {preview && (
          <div
            className="modal-back"
            onClick={() => {
              URL.revokeObjectURL(preview.url);
              setPreview(null);
            }}
          >
            <div
              className="hub-modal wide"
              onClick={(e) => e.stopPropagation()}
            >
              <header className="modal-head">
                <h2>{preview.name}</h2>
                <button
                  className="b"
                  onClick={() => {
                    URL.revokeObjectURL(preview.url);
                    setPreview(null);
                  }}
                >
                  ×
                </button>
              </header>
              {preview.type.startsWith("image/") ? (
                <img
                  src={preview.url}
                  alt=""
                  style={{ maxWidth: "100%", overflow: "auto" }}
                />
              ) : (
                <iframe
                  title="doc"
                  src={preview.url}
                  style={{ flex: 1, border: 0 }}
                />
              )}
            </div>
          </div>
        )}
      </div>
      {docs && (
        <Splitters
          fr={dfr}
          container={wrapRef}
          onChange={(x, done) => {
            setDfr(x);
            if (done)
              localStorage.setItem("contahub.report.docsfr", JSON.stringify(x));
          }}
        />
      )}
      {docs && (
        <DocsPane
          orgId={orgId}
          rows={v.rows}
          sel={sel}
          setSel={setSel}
          lineName={(code) => {
            const l = v.summary.find((x) => x.code === code);
            return l ? `${l.code} ${l.name}` : "fără linie de buget";
          }}
          onAttach={async (files, rowId) => {
            await addFile(files, { row_id: rowId });
          }}
        />
      )}
    </div>
  );
}

/** Celulă editabilă: arată textul, la clic devine câmp; salvează la Enter / la ieșire. */
function Cell({
  value,
  onSave,
  type,
  num,
  area,
}: {
  value: string | null;
  onSave: (v: string) => void;
  type?: string;
  num?: boolean;
  area?: boolean;
}) {
  const [edit, setEdit] = useState(false);
  const [val, setVal] = useState(value ?? "");
  useEffect(() => setVal(value ?? ""), [value]);
  const done = () => {
    setEdit(false);
    if (val !== (value ?? "")) onSave(val);
  };
  if (!edit)
    return (
      <span
        className={`cell-view${value ? "" : " empty"}`}
        onClick={() => setEdit(true)}
        tabIndex={0}
        onFocus={() => setEdit(true)}
      >
        {type === "date"
          ? day(value) || "—"
          : num
            ? value
              ? money(value)
              : "—"
            : value || "—"}
      </span>
    );
  return area ? (
    <textarea
      autoFocus
      value={val}
      rows={3}
      onChange={(e) => setVal(e.target.value)}
      onBlur={done}
      onKeyDown={(e) => e.key === "Escape" && setEdit(false)}
    />
  ) : (
    <input
      autoFocus
      type={type ?? "text"}
      value={val}
      onChange={(e) => setVal(e.target.value)}
      onBlur={done}
      onKeyDown={(e) => {
        if (e.key === "Enter") done();
        if (e.key === "Escape") setEdit(false);
      }}
    />
  );
}

/** Formularul finanțatorului: îl încărcați o dată, programul îl completează la fiecare raport. */
function TemplateBox({
  orgId,
  reportId,
  name,
  onChanged,
}: {
  orgId: string;
  reportId: string;
  name: string | null;
  onChanged: (n: string | null) => void;
}) {
  const base = `/organizations/${orgId}/donor/reports/${reportId}/template`;
  const [info, setInfo] = useState<{
    sheets: {
      sheet: string;
      blocks: number;
      slots: number;
      for_this: boolean;
    }[];
    lines_without_block: string[];
    this_report_sheet: boolean;
  } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (name && open)
      api<typeof info>(base)
        .then(setInfo)
        .catch(() => undefined);
  }, [base, name, open]);
  return (
    <div className="template-box">
      <span>
        📄 Formularul finanțatorului:{" "}
        {name ? (
          <b>{name}</b>
        ) : (
          <span className="muted">
            neîncărcat — raportul se face în forma programului
          </span>
        )}
      </span>
      <FilePick
        compact
        orgId={orgId}
        accept=".xlsx,.xlsm"
        onPick={async (f) => {
          setErr(null);
          try {
            const r = await api<
              NonNullable<typeof info> & { template_name: string }
            >(base, { method: "PUT", body: f[0] });
            setInfo(r);
            setOpen(true);
            onChanged(r.template_name);
          } catch (e) {
            setErr((e as Error).message);
          }
        }}
      />
      {name && (
        <>
          <button className="link" onClick={() => setOpen(!open)}>
            {open ? "ascunde" : "ce a găsit programul"}
          </button>
          <button
            className="link"
            onClick={async () => {
              await api(base, { method: "DELETE" });
              onChanged(null);
              setInfo(null);
            }}
          >
            scoate
          </button>
        </>
      )}
      {err && <div className="msg error">{err}</div>}
      {open && info && (
        <div className="template-info">
          <ul className="plain">
            {info.sheets.map((s) => (
              <li key={s.sheet}>
                <span className={s.for_this ? "ok" : "muted"}>
                  {s.for_this ? "✓" : "·"}
                </span>{" "}
                foaia „{s.sheet}”: {s.blocks} linii, {s.slots} rânduri libere
                {s.for_this ? " — aici intră acest raport" : ""}
              </li>
            ))}
          </ul>
          {!info.this_report_sheet && (
            <div className="verify-row">
              <span className="n">!</span>
              <span>
                Foaia pentru acest raport lipsește — o fac după foaia raportului
                anterior
              </span>
            </div>
          )}
          {info.lines_without_block.length > 0 && (
            <div className="verify-row">
              <span className="n">{info.lines_without_block.length}</span>
              <span>
                linii nu au loc în formular (
                {info.lines_without_block.join(", ")}) — dacă au plăți, ele merg
                în foaia „Neplasate”
              </span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

interface FolderItem {
  path: string[];
  name: string | null;
  doc_id?: string;
  file_id?: string;
  borderou?: string;
  row_id?: string;
  missing: boolean;
}

function FoldersPane({
  orgId,
  reportId,
  stamp,
  onAdd,
  onShow,
}: {
  orgId: string;
  reportId: string;
  stamp: unknown;
  onAdd: (f: Picked[], rowId?: string) => void;
  onShow: (docId: string, name: string) => void;
}) {
  const [d, setD] = useState<{
    root: string;
    items: FolderItem[];
    missing: number;
  } | null>(null);
  const [closed, setClosed] = useState<Set<string>>(new Set());
  useEffect(() => {
    api<typeof d>(`/organizations/${orgId}/donor/reports/${reportId}/folders`)
      .then(setD)
      .catch(() => undefined);
  }, [orgId, reportId, stamp]);
  if (!d) return <p className="muted">Se încarcă…</p>;
  const tree: Record<string, FolderItem[]> = {};
  for (const it of d.items) {
    // fiecare mapă-părinte apare în arbore, chiar dacă are doar submape (categorie → persoană → lună)
    for (let k = 1; k <= it.path.length; k++)
      tree[it.path.slice(0, k).join("/")] ??= [];
    tree[it.path.join("/")].push(it);
  }
  const cmp = (a: string, b: string) => {
    const x = a.split("/"),
      y = b.split("/");
    for (let k = 0; k < Math.min(x.length, y.length); k++) {
      const c = x[k].localeCompare(y[k], "ro", { numeric: true });
      if (c) return c;
    }
    return x.length - y.length;
  };
  const folders = Object.keys(tree).sort(cmp);
  return (
    <div className="folders">
      <div className="bar">
        <b>📁 {d.root}</b>
        {d.missing > 0 ? (
          <span className="chip red">⚠ {d.missing} documente lipsă</span>
        ) : (
          <span className="chip green">✓ Toate documentele au original</span>
        )}
        <span style={{ flex: 1 }} />
        <span className="muted">Adaugă în „0. Documente adiționale”:</span>
        <FilePick compact orgId={orgId} multiple onPick={(f) => onAdd(f)} />
      </div>
      <ul className="tree">
        {folders.map((f) => {
          const depth = f.split("/").length - 1;
          const hidden = [...closed].some((c) => f.startsWith(c + "/"));
          if (hidden) return null;
          const files = tree[f].filter((x) => x.name);
          return (
            <li key={f} style={{ paddingLeft: depth * 18 }}>
              <button
                className="link folder"
                onClick={() => {
                  const s = new Set(closed);
                  if (s.has(f)) s.delete(f);
                  else s.add(f);
                  setClosed(s);
                }}
              >
                {closed.has(f) ? "▸" : "▾"} 📁 {f.split("/").pop()}
              </button>
              {!closed.has(f) && (
                <ul>
                  {files.map((x) => (
                    <li key={x.name} className={x.missing ? "missing" : ""}>
                      {x.missing ? "⚠" : x.borderou ? "🧾" : "📄"}{" "}
                      {x.doc_id && !x.missing ? (
                        <button
                          className="link"
                          onClick={() => onShow(x.doc_id!, x.name!)}
                        >
                          {x.name}
                        </button>
                      ) : (
                        x.name
                      )}
                      {x.missing && x.row_id && (
                        <span className="attach-here">
                          — atașați documentele:
                          <FilePick
                            compact
                            orgId={orgId}
                            multiple
                            onPick={(f) => onAdd(f, x.row_id)}
                          />
                        </span>
                      )}
                      {x.missing && !x.row_id && (
                        <span className="muted">
                          {" "}
                          — lipsește scanul; atașați-l la rândul din „Plățile”
                        </span>
                      )}
                    </li>
                  ))}
                  {!files.length &&
                    !folders.some((o) => o.startsWith(f + "/")) && (
                      <li className="muted">goală</li>
                    )}
                </ul>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/* ───────────── ③ tranșele ───────────── */

function TranchesTab({
  orgId,
  grant,
  onChanged,
}: {
  orgId: string;
  grant: GrantOv;
  onChanged: () => void;
}) {
  return (
    <TrancheRates orgId={orgId} grantId={grant.id} onChanged={onChanged} />
  );
}

/* ───────────── rapoartele deja depuse ───────────── */

interface PriorRow {
  code: string | null;
  block: string;
  budget_line_id: string | null;
  pay_date: string | null;
  pay_doc: string | null;
  docs_text: string | null;
  payee: string | null;
  description: string | null;
  amount_mdl: string;
  rate: string | null;
  tranche_no: number | null;
  sheet: string;
  excel_row: number;
  flags: Flag[];
}
interface PriorRep {
  number: number;
  period_start: string | null;
  period_end: string | null;
  report_date: string | null;
  sheets: {
    name: string;
    transfer: number | null;
    rate: string | null;
    total_mdl?: string;
    total_eur?: string | null;
  }[];
  rows: PriorRow[];
  advances: Record<string, unknown>[];
  notes: string[];
  total_mdl: string;
  exists_id: string | null;
  replace?: boolean;
}

/** Proiect început înainte de program: rapoartele trimise deja se citesc din formularul completat, se verifică
 * (roșu = de verificat: linia ghicită într-un bloc cu mai multe linii, sume negative, date necitite) și se salvează. */
function ImportPrior({
  orgId,
  grant,
  onClose,
  onDone,
}: {
  orgId: string;
  grant: GrantOv;
  onClose: () => void;
  onDone: (reportId: string) => void;
}) {
  const base = `/organizations/${orgId}/donor`;
  const [file, setFile] = useState<Picked | null>(null);
  const [reps, setReps] = useState<PriorRep[] | null>(null);
  const [lines, setLines] = useState<
    { id: string; code: string; name: string }[]
  >([]);
  const [only, setOnly] = useState(true);
  const [originals, setOriginals] = useState<Record<string, PSheet>>({});
  const [side, setSide] = useState(true); // originalul alături
  const [pick, setPick] = useState<{
    rep: number;
    sheet: string;
    row: number | null;
  } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<{ id: string; code: string; name: string }[]>(
      `/organizations/${orgId}/grants/${grant.id}/budget-lines`,
    )
      .then(setLines)
      .catch(() => setLines([]));
  }, [orgId, grant.id]);
  const parse = async (f: Picked) => {
    setErr(null);
    setBusy(true);
    try {
      const d = await api<{
        reports: PriorRep[];
        originals?: Record<string, PSheet>;
      }>(`${base}/grants/${grant.id}/reports/import/parse`, {
        method: "POST",
        body: f,
      });
      setFile(f);
      setReps(d.reports.map((r) => ({ ...r, replace: false })));
      setOriginals(d.originals ?? {});
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const setRep = (i: number, ch: Partial<PriorRep>) =>
    setReps((rs) => rs && rs.map((r, k) => (k === i ? { ...r, ...ch } : r)));
  const setRow = (i: number, j: number, ch: Partial<PriorRow>) =>
    setReps(
      (rs) =>
        rs &&
        rs.map((r, k) =>
          k === i
            ? {
                ...r,
                rows: r.rows.map((x, m) =>
                  m === j
                    ? {
                        ...x,
                        ...ch,
                        flags: x.flags.filter(
                          (f) => !Object.keys(ch).includes(f.field),
                        ),
                      }
                    : x,
                ),
              }
            : r,
        ),
    );
  const apply = async () => {
    if (!reps || !file) return;
    setErr(null);
    setBusy(true);
    try {
      const d = await api<{
        reports: { id: string; number: number }[];
        staff?: { person: string; line: string; from: string }[];
      }>(`${base}/grants/${grant.id}/reports/import/apply`, {
        method: "POST",
        body: {
          file,
          reports: reps.map((r) => ({
            number: r.number,
            period_start: r.period_start,
            period_end: r.period_end,
            report_date: r.report_date,
            replace: !!r.replace,
            advances: r.advances,
            rows: r.rows.map((x) => ({
              budget_line_id: x.budget_line_id,
              pay_date: x.pay_date,
              pay_doc: x.pay_doc,
              docs_text: x.docs_text,
              payee: x.payee,
              description: x.description,
              amount_mdl: dec(x.amount_mdl),
              rate: x.rate,
              tranche_no: x.tranche_no,
            })),
          })),
        },
      });
      if (d.staff?.length)
        window.alert(
          "Contractele trecute pe liniile proiectului, după raport:\n" +
            d.staff
              .map(
                (x) =>
                  `${x.person} — linia ${x.line} din ${x.from.split("-").reverse().join(".")}`,
              )
              .join("\n"),
        );
      onDone(d.reports[d.reports.length - 1].id);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const fx = grant.currency !== "MDL";
  return (
    <div className="import-prior">
      <div className="bar">
        <b>📥 Rapoartele deja depuse</b>
        <span className="muted">
          Încărcați formularul finanțatorului completat (cu foile „#1 Raport”,
          „#2 Raport”…). Programul citește plățile, cursul, perioada și tabelul
          de avansuri; formularul rămâne pentru rapoartele următoare.
        </span>
        <span style={{ flex: 1 }} />
        <button className="b" onClick={onClose}>
          Închide
        </button>
      </div>
      {!reps && (
        <FilePick
          orgId={orgId}
          accept=".xlsx,.xlsm"
          onPick={(f) => void parse(f[0])}
          disabled={busy}
          label="Formularul completat (Excel)"
        />
      )}
      {err && <div className="msg error">{err}</div>}
      {reps && (
        <>
          <label className="muted">
            <input
              type="checkbox"
              checked={only}
              onChange={(e) => setOnly(e.target.checked)}
            />{" "}
            arată doar rândurile de verificat (roșii)
          </label>
          {Object.keys(originals).length > 0 && (
            <label className="muted" style={{ marginLeft: 16 }}>
              <input
                type="checkbox"
                checked={side}
                onChange={(e) => setSide(e.target.checked)}
              />{" "}
              originalul alături (clic pe un rând arată unde e în formular)
            </label>
          )}
          {reps.map((r, i) => {
            const fileTotal = r.sheets.reduce(
              (a, s) => a + n(s.total_mdl ?? "0"),
              0,
            );
            const ours = r.rows.reduce((a, x) => a + n(x.amount_mdl), 0);
            const same = Math.abs(fileTotal - ours) < 0.005;
            const red = r.rows.filter((x) => x.flags.length).length;
            return (
              <div key={r.number} className="prior-rep">
                <div className="prior-head">
                  <b>Raport nr. {r.number}</b>
                  <input
                    type="date"
                    value={r.period_start ?? ""}
                    className={r.period_start ? "" : "bad"}
                    onChange={(e) =>
                      setRep(i, { period_start: e.target.value })
                    }
                  />
                  –
                  <input
                    type="date"
                    value={r.period_end ?? ""}
                    className={r.period_end ? "" : "bad"}
                    onChange={(e) => setRep(i, { period_end: e.target.value })}
                  />
                  <span className="muted">
                    {r.sheets
                      .map(
                        (s) =>
                          `${s.name.trim()}${s.rate && fx ? ` · curs ${s.rate}` : ""}`,
                      )
                      .join(" · ")}
                  </span>
                  <span className={`chip ${same ? "green" : "red"}`}>
                    {r.rows.length} plăți · {money(ours)} lei
                    {same
                      ? " = „TOTAL Raport” din fișier"
                      : ` ≠ fișier ${money(fileTotal)}`}
                  </span>
                  {red > 0 && (
                    <span className="chip red">⚠ {red} de verificat</span>
                  )}
                  <span className="chip">
                    {r.advances.length} rânduri de avansuri
                  </span>
                  {r.exists_id && (
                    <label className="chip red">
                      <input
                        type="checkbox"
                        checked={!!r.replace}
                        onChange={(e) =>
                          setRep(i, { replace: e.target.checked })
                        }
                      />{" "}
                      există deja în program — înlocuiește
                    </label>
                  )}
                </div>
                {r.notes.map((x) => (
                  <div key={x} className="msg">
                    {x}
                  </div>
                ))}
                <div
                  className={
                    side && Object.keys(originals).length ? "budget-split" : ""
                  }
                >
                  <div className="table-scroll">
                    <table className="grid prior-rows">
                      <thead>
                        <tr>
                          <th>Linia de buget</th>
                          <th>Data</th>
                          <th>Nr. plată</th>
                          <th>Destinatar</th>
                          <th>Descriere</th>
                          <th className="num">MDL</th>
                          {fx && <th className="num">Curs</th>}
                          <th>Foaia / rândul</th>
                        </tr>
                      </thead>
                      <tbody>
                        {r.rows.map((x, j) =>
                          only && !x.flags.length ? null : (
                            <tr
                              key={j}
                              id={`pr-${i}-${j}`}
                              className={`${x.flags.length ? "warn" : ""}${pick?.rep === i && pick.sheet === x.sheet && pick.row === x.excel_row ? " pick" : ""}`}
                              onFocusCapture={() =>
                                setPick({
                                  rep: i,
                                  sheet: x.sheet,
                                  row: x.excel_row,
                                })
                              }
                              onClick={() =>
                                setPick({
                                  rep: i,
                                  sheet: x.sheet,
                                  row: x.excel_row,
                                })
                              }
                            >
                              <td
                                className={
                                  x.flags.some(
                                    (f) => f.field === "budget_line_id",
                                  )
                                    ? "bad"
                                    : ""
                                }
                                title={x.flags.map((f) => f.msg).join("\n")}
                              >
                                <select
                                  value={x.budget_line_id ?? ""}
                                  onChange={(e) =>
                                    setRow(i, j, {
                                      budget_line_id: e.target.value || null,
                                    })
                                  }
                                >
                                  <option value="">— alegeți —</option>
                                  {lines.map((l) => (
                                    <option key={l.id} value={l.id}>
                                      {l.code} {l.name.slice(0, 50)}
                                    </option>
                                  ))}
                                </select>
                              </td>
                              <td
                                className={
                                  x.flags.some((f) => f.field === "pay_date")
                                    ? "bad"
                                    : ""
                                }
                              >
                                <input
                                  type="date"
                                  value={x.pay_date ?? ""}
                                  onChange={(e) =>
                                    setRow(i, j, { pay_date: e.target.value })
                                  }
                                />
                              </td>
                              <td>{x.pay_doc}</td>
                              <td>{x.payee}</td>
                              <td title={x.docs_text ?? undefined}>
                                {x.description}
                              </td>
                              <td
                                className={`num${x.flags.some((f) => f.field === "amount_mdl") ? " bad" : ""}`}
                              >
                                <input
                                  className="inline-num"
                                  value={x.amount_mdl}
                                  onChange={(e) =>
                                    setRow(i, j, { amount_mdl: e.target.value })
                                  }
                                />
                              </td>
                              {fx && <td className="num">{x.rate}</td>}
                              <td className="muted">
                                {x.sheet.trim()} / {x.excel_row}
                              </td>
                            </tr>
                          ),
                        )}
                      </tbody>
                    </table>
                  </div>
                  {side &&
                    (() => {
                      const names = [
                        ...new Set(r.rows.map((x) => x.sheet)),
                      ].filter((nm) => originals[nm]);
                      const cur =
                        pick?.rep === i && originals[pick.sheet]
                          ? pick.sheet
                          : names[0];
                      if (!cur) return null;
                      return (
                        <div>
                          {names.length > 1 && (
                            <div className="sheet-tabs">
                              {names.map((nm) => (
                                <button
                                  key={nm}
                                  className={`b${nm === cur ? " on" : ""}`}
                                  onClick={() =>
                                    setPick({ rep: i, sheet: nm, row: null })
                                  }
                                >
                                  {nm.trim()}
                                </button>
                              ))}
                            </div>
                          )}
                          <OriginalSheet
                            sheet={originals[cur]}
                            row={
                              pick?.rep === i && pick.sheet === cur
                                ? pick.row
                                : null
                            }
                            onRow={(row) => {
                              setPick({ rep: i, sheet: cur, row });
                              const j = r.rows.findIndex(
                                (x) => x.sheet === cur && x.excel_row === row,
                              );
                              if (j >= 0) {
                                if (only && !r.rows[j].flags.length)
                                  setOnly(false);
                                setTimeout(() => {
                                  const tr = document.getElementById(
                                    `pr-${i}-${j}`,
                                  );
                                  const box =
                                    tr?.closest<HTMLElement>(".table-scroll");
                                  if (tr && box)
                                    box.scrollTop =
                                      tr.offsetTop - box.clientHeight / 2;
                                }, 50);
                              }
                            }}
                          />
                        </div>
                      );
                    })()}
                </div>
              </div>
            );
          })}
          <div className="bar">
            <button
              className="b primary"
              disabled={
                busy ||
                reps.some(
                  (r) =>
                    !r.period_start ||
                    !r.period_end ||
                    (r.exists_id && !r.replace),
                )
              }
              onClick={() => void apply()}
            >
              Salvează rapoartele în program
            </button>
            <button className="b" onClick={() => setReps(null)}>
              Alt fișier
            </button>
          </div>
        </>
      )}
    </div>
  );
}

/* ───────────── avansuri acordate și angajamente ───────────── */

interface Adv {
  id: string;
  section: "unrecognized" | "advance" | "commitment";
  code: string | null;
  pay_date: string | null;
  pay_doc: string | null;
  description: string | null;
  payee: string | null;
  opening: string;
  paid: string;
  recognized: string;
  closing?: string;
  tranche_no: number | null;
  flags?: Flag[];
  carried?: boolean;
  suggested?: boolean;
}
const ADV_SECTIONS: { key: Adv["section"]; title: string; hint: string }[] = [
  {
    key: "unrecognized",
    title: "Plăți-cheltuieli nerecunoscute",
    hint: "s-a plătit mai mult decât s-a trecut în raport (ex. factura plătită integral, raportată parțial)",
  },
  {
    key: "advance",
    title: "Avansuri acordate",
    hint: "plătit înainte, marfa sau serviciul vine mai târziu (combustibil, avans la furnizor)",
  },
  {
    key: "commitment",
    title: "Angajamente (datorii)",
    hint: "cheltuieli trecute în raport, dar neplătite la sfârșitul perioadei (salariul, impozitele lunii)",
  },
];

type LedgerPlan = {
  document_id: string | null;
  moves: {
    row_id: string;
    kind: "move" | "advance";
    amount: string;
    date: string;
    line: string | null;
    from_grant: string | null;
    account: string | null;
  }[];
  exceptions: {
    row_id: string;
    pay_date: string | null;
    pay_doc: string | null;
    description: string | null;
    amount: string;
    reason: string;
  }[];
};

/** Raportul în contabilitate: cheltuielile plătite din proiect, dar ținute pe alt proiect / altă linie sau rămase
 * ca avans, se mută pe proiectul și linia din raport (un document separat, refăcut la fiecare aplicare). */
function LedgerPane({
  orgId,
  reportId,
  grantId,
}: {
  orgId: string;
  reportId: string;
  grantId: string;
}) {
  const url = `/organizations/${orgId}/donor/reports/${reportId}/ledger`;
  const afterUrl = `/organizations/${orgId}/donor/grants/${grantId}/after-end`;
  const [after, setAfter] = useState<{
    moves: { date: string; amount: string; to_grant: string }[];
    exceptions: { date: string; amount: string; reason: string }[];
  } | null>(null);
  const [plan, setPlan] = useState<LedgerPlan | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<LedgerPlan>(url)
      .then(setPlan)
      .catch((e: Error) => setErr(e.message));
    api<typeof after>(afterUrl)
      .then(setAfter)
      .catch(() => setAfter(null));
  }, [url, afterUrl]);
  const runAfter = async () => {
    setErr(null);
    setBusy(true);
    try {
      const p = await api<NonNullable<typeof after>>(afterUrl, {
        method: "POST",
      });
      setAfter(p);
      setDone(
        `Înregistrat: ${p.moves.length} mutări după sfârșitul proiectului`,
      );
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const run = async () => {
    setErr(null);
    setBusy(true);
    try {
      const p = await api<LedgerPlan>(url, { method: "POST" });
      setPlan(p);
      setDone(
        p.moves.length
          ? `Înregistrat: ${p.moves.length} mutări`
          : "Nimic de mutat",
      );
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  if (err) return <div className="msg error">{err}</div>;
  if (!plan) return <p className="muted">Se încarcă…</p>;
  const sum = (xs: { amount: string }[]) =>
    xs.reduce((a, x) => a + Number(x.amount), 0).toFixed(2);
  return (
    <div>
      <p className="muted">
        Cheltuielile din raport care în contabilitate stau pe alt proiect, pe
        altă linie sau ca avans (plată fără factură) trec pe proiectul și linia
        din raport, cu venitul lor. Documentele existente nu se schimbă.
      </p>
      {done && <div className="msg ok">{done}</div>}
      <h4>
        De mutat: {plan.moves.length} ({sum(plan.moves)} lei)
      </h4>
      {plan.moves.length > 0 && (
        <table className="grid">
          <thead>
            <tr>
              <th>Data</th>
              <th>Ce</th>
              <th>De pe</th>
              <th>Pe linia</th>
              <th className="num">Suma</th>
            </tr>
          </thead>
          <tbody>
            {plan.moves.map((m, i) => (
              <tr key={i}>
                <td>{m.date}</td>
                <td>
                  {m.kind === "advance" ? "Avans → cheltuială" : "Mutare"}
                </td>
                <td>
                  {m.kind === "advance"
                    ? m.account
                    : (m.from_grant ?? "fără proiect")}
                </td>
                <td>{m.line ?? "—"}</td>
                <td className="num">{m.amount}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <h4>
        Rămân de verificat: {plan.exceptions.length} ({sum(plan.exceptions)}{" "}
        lei)
      </h4>
      {plan.exceptions.length > 0 && (
        <table className="grid">
          <thead>
            <tr>
              <th>Data</th>
              <th>Ordin</th>
              <th>Descriere</th>
              <th className="num">Suma</th>
              <th>De ce</th>
            </tr>
          </thead>
          <tbody>
            {plan.exceptions.map((x) => (
              <tr key={x.row_id}>
                <td>{x.pay_date ?? "—"}</td>
                <td>{x.pay_doc ?? "—"}</td>
                <td>{x.description}</td>
                <td className="num">{x.amount}</td>
                <td>{x.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="row-actions">
        <button
          className="b primary"
          disabled={busy || plan.moves.length === 0}
          onClick={() => void run()}
        >
          Înregistrează mutările
        </button>
      </div>
      {after && after.moves.length + after.exceptions.length > 0 && (
        <>
          <h4>
            După sfârșitul proiectului: {after.moves.length} mutări (
            {sum(after.moves)} lei) pe proiectul contului din care s-a plătit
          </h4>
          <p className="muted">
            Cheltuielile rămase pe acest proiect după data lui de sfârșit (ex.
            salariile lăsate în 1C pe proiectul vechi). Linia de buget se alege
            apoi în raportul proiectului nou.
            {after.exceptions.length > 0 &&
              ` Rămân de ales: ${after.exceptions.length} (${sum(after.exceptions)} lei).`}
          </p>
          <div className="row-actions">
            <button
              className="b"
              disabled={busy || after.moves.length === 0}
              onClick={() => void runAfter()}
            >
              Mută cheltuielile de după sfârșit
            </button>
          </div>
        </>
      )}
    </div>
  );
}

/** Tabelul de avansuri acordate și angajamente: sold inițial + plăți − recunoaștere = sold final, pe trei secțiuni.
 * Soldurile inițiale vin din raportul anterior; datoriile din salarii se pot propune din contabilitate. */
function AdvancesPane({
  orgId,
  reportId,
  tranches,
  lines,
  onSaved,
}: {
  orgId: string;
  reportId: string;
  tranches: number[];
  lines: SumLine[];
  onSaved: () => void;
}) {
  const url = `/organizations/${orgId}/donor/reports/${reportId}/advances`;
  const [rows, setRows] = useState<Adv[] | null>(null);
  const [carry, setCarry] = useState<Adv[]>([]);
  const [suggest, setSuggest] = useState<Adv[]>([]);
  const [dirty, setDirty] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api<{ advances: Adv[]; carry: Adv[]; suggest: Adv[] }>(url)
      .then((d) => {
        setRows(d.advances);
        setCarry(d.carry);
        setSuggest(d.suggest);
      })
      .catch((e: Error) => setErr(e.message));
  }, [url]);
  if (err) return <div className="msg error">{err}</div>;
  if (!rows) return <p className="muted">Se încarcă…</p>;
  const closing = (a: Adv) => n(a.opening) + n(a.paid) - n(a.recognized);
  const upd = (id: string, ch: Partial<Adv>) => {
    setRows((rs) => rs && rs.map((a) => (a.id === id ? { ...a, ...ch } : a)));
    setDirty(true);
  };
  const add = (list: Adv[]) => {
    setRows((rs) => [...(rs ?? []), ...list]);
    setDirty(true);
  };
  const save = async () => {
    setErr(null);
    try {
      const d = await api<{ advances: Adv[] }>(url, {
        method: "PUT",
        body: {
          advances: rows.map((a) => ({
            ...a,
            opening: dec(a.opening),
            paid: dec(a.paid),
            recognized: dec(a.recognized),
          })),
        },
      });
      setRows(d.advances);
      setDirty(false);
      onSaved();
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const blank = (section: Adv["section"]): Adv => ({
    id: crypto.randomUUID(),
    section,
    code: null,
    pay_date: null,
    pay_doc: null,
    description: "",
    payee: "",
    opening: "0",
    paid: "0",
    recognized: "0",
    tranche_no: tranches[0] ?? null,
  });
  const fresh = carry.filter(
    (c) =>
      !rows.some(
        (r) => r.description === c.description && n(r.opening) === n(c.opening),
      ),
  );
  return (
    <div className="adv-pane">
      <div className="bar">
        <button
          className="b"
          disabled={!fresh.length}
          title="Soldurile finale nenule din raportul anterior devin soldurile inițiale"
          onClick={() => add(fresh)}
        >
          ↧ Soldurile din raportul anterior ({fresh.length})
        </button>
        <button
          className="b"
          disabled={!suggest.length}
          title="Salariul și impozitele lunilor din perioadă, calculate dar neplătite până la sfârșitul ei"
          onClick={() => {
            add(suggest);
            setSuggest([]);
          }}
        >
          ＋ Datoriile din salarii ({suggest.length})
        </button>
        <span style={{ flex: 1 }} />
        <button
          className="b primary"
          disabled={!dirty}
          onClick={() => void save()}
        >
          Salvează tabelul
        </button>
      </div>
      <datalist id="adv-codes">
        {lines.map((l) => (
          <option key={l.id} value={l.code}>
            {l.name}
          </option>
        ))}
      </datalist>
      {ADV_SECTIONS.map((sec) => {
        const list = rows.filter((a) => a.section === sec.key);
        const tot = (k: "opening" | "paid" | "recognized") =>
          list.reduce((s, a) => s + n(a[k]), 0);
        return (
          <div key={sec.key} className="adv-sec">
            <h4>
              {sec.title} <span className="muted">— {sec.hint}</span>
            </h4>
            <div className="table-scroll">
              <table className="grid adv-grid">
                <colgroup>
                  <col style={{ width: 100 }} />
                  <col style={{ width: 128 }} />
                  <col style={{ width: 70 }} />
                  <col />
                  <col style={{ width: 130 }} />
                  {tranches.length > 1 && <col style={{ width: 60 }} />}
                  <col style={{ width: 92 }} />
                  <col style={{ width: 92 }} />
                  <col style={{ width: 92 }} />
                  <col style={{ width: 92 }} />
                  <col style={{ width: 30 }} />
                </colgroup>
                <thead>
                  <tr>
                    <th>Linia</th>
                    <th>Data plății</th>
                    <th>Nr. doc.</th>
                    <th>Descrierea</th>
                    <th>Destinatar</th>
                    {tranches.length > 1 && <th>Tranșa</th>}
                    <th className="num">Sold inițial</th>
                    <th className="num">Plăți</th>
                    <th className="num">Recunoscut</th>
                    <th className="num">Sold final</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {list.map((a) => (
                    <tr
                      key={a.id}
                      className={a.flags?.length || a.suggested ? "warn" : ""}
                      title={a.flags?.map((f) => f.msg).join("\n") || undefined}
                    >
                      <td>
                        <input
                          list="adv-codes"
                          className="w-code"
                          title={a.code ?? ""}
                          value={a.code ?? ""}
                          onChange={(e) => upd(a.id, { code: e.target.value })}
                        />
                      </td>
                      <td>
                        <input
                          type="date"
                          value={a.pay_date ?? ""}
                          onChange={(e) =>
                            upd(a.id, { pay_date: e.target.value || null })
                          }
                        />
                      </td>
                      <td>
                        <input
                          className="w-doc"
                          value={a.pay_doc ?? ""}
                          onChange={(e) =>
                            upd(a.id, { pay_doc: e.target.value })
                          }
                        />
                      </td>
                      <td>
                        <input
                          className="w-desc"
                          title={a.description ?? ""}
                          value={a.description ?? ""}
                          onChange={(e) =>
                            upd(a.id, { description: e.target.value })
                          }
                        />
                      </td>
                      <td>
                        <input
                          value={a.payee ?? ""}
                          onChange={(e) => upd(a.id, { payee: e.target.value })}
                        />
                      </td>
                      {tranches.length > 1 && (
                        <td>
                          <select
                            value={a.tranche_no ?? ""}
                            onChange={(e) =>
                              upd(a.id, {
                                tranche_no: e.target.value
                                  ? Number(e.target.value)
                                  : null,
                              })
                            }
                          >
                            <option value="">—</option>
                            {tranches.map((t) => (
                              <option key={t} value={t}>
                                #{t}
                              </option>
                            ))}
                          </select>
                        </td>
                      )}
                      {(["opening", "paid", "recognized"] as const).map((k) => (
                        <td key={k} className="num">
                          <input
                            className="inline-num"
                            value={a[k]}
                            onChange={(e) => upd(a.id, { [k]: e.target.value })}
                          />
                        </td>
                      ))}
                      <td className={`num${closing(a) < 0 ? " neg" : ""}`}>
                        {money(closing(a))}
                      </td>
                      <td>
                        <button
                          className="b danger-link"
                          title="Scoate rândul"
                          onClick={() => {
                            setRows(
                              (rs) => rs && rs.filter((x) => x.id !== a.id),
                            );
                            setDirty(true);
                          }}
                        >
                          ✕
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr>
                    <td colSpan={tranches.length > 1 ? 6 : 5}>
                      <button
                        className="b"
                        onClick={() => add([blank(sec.key)])}
                      >
                        ＋ rând
                      </button>
                    </td>
                    <td className="num">{money(tot("opening"))}</td>
                    <td className="num">{money(tot("paid"))}</td>
                    <td className="num">{money(tot("recognized"))}</td>
                    <td className="num">
                      <b>
                        {money(
                          tot("opening") + tot("paid") - tot("recognized"),
                        )}
                      </b>
                    </td>
                    <td />
                  </tr>
                </tfoot>
              </table>
            </div>
          </div>
        );
      })}
    </div>
  );
}
