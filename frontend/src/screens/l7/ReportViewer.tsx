import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, download } from "../../api/client";
import { useCatalogs } from "../../catalog/useCatalogs";
import { Checkbox } from "../../components/Checkbox";
import { onDocumentsChanged } from "../../lib/events";
import { day, money } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { useShell } from "../../shell/tabs";
import { useIsNgo } from "../../lib/useIsNgo";
import {
  REPORT_DEFS,
  defOf,
  defaultParams,
  queryString,
  sumSelection,
  type Field,
} from "./definitions";
import { openDrill, type Drill } from "./drill";

interface Column {
  key: string;
  label: string;
  kind: "text" | "money" | "num" | "date" | "pct";
  width: number;
}
interface RowT {
  cells: Record<string, string | number | null>;
  level: number;
  bold: boolean;
  subtotal: boolean;
  drill: Drill | null;
  cell_drill: Record<string, Drill> | null;
}
interface Check {
  label: string;
  ok: boolean;
  expected: string | null;
  actual: string | null;
}
interface TableT {
  code: string;
  title: string;
  subtitle: string;
  columns: Column[];
  rows: RowT[];
  totals: Record<string, string | number> | null;
  checks: Check[];
  notes: string[];
}
interface Variant {
  id: string;
  name: string;
  params: Record<string, string>;
  is_default: boolean;
}

const TITLES = Object.fromEntries(REPORT_DEFS.map((d) => [d.code, d.title]));

function cellText(c: Column, v: string | number | null | undefined): string {
  if (v === null || v === undefined || v === "") return "";
  if (c.kind === "money") return money(v as string);
  if (c.kind === "date") return day(String(v));
  return String(v);
}

/** Ecran generic de raport standard: setări, variante salvate, decriptare, sumare automată, Excel / PDF. */
export function ReportViewer({
  code,
  preset,
}: {
  code: string;
  preset?: Record<string, string>;
}) {
  const shell = useShell();
  const ngo = useIsNgo(shell.orgId);
  // proiectele, liniile de buget și sursele de finanțare sunt doar la ONG
  const ONG_ONLY = ["grant", "budget_line", "financing_source"];
  const { orgId } = shell;
  const def = defOf(code);
  const { catalogs } = useCatalogs(orgId);
  const [params, setParams] = useState<Record<string, string>>(() => ({
    ...(def ? defaultParams(def) : {}),
    ...(preset ?? {}),
  }));
  const [table, setTable] = useState<TableT | null>(null);
  const [variants, setVariants] = useState<Variant[]>([]);
  const [variantId, setVariantId] = useState("");
  const [sumMode, setSumMode] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const { busy, error, info, run } = useAction();
  const base = `/organizations/${orgId}`;
  const applied = useRef(false);

  const load = useCallback(
    (p: Record<string, string> = params) => {
      setPicked(new Set());
      return run(async () =>
        setTable(await api<TableT>(`${base}/rpt/${code}?${queryString(p)}`)),
      );
    },
    [base, code, params, run],
  );

  // variantele utilizatorului; cea implicită se aplică la deschidere dacă raportul nu vine cu setări (decriptare)
  useEffect(() => {
    api<Variant[]>(`${base}/saved-report-variants?report_code=${code}`)
      .then((list) => {
        setVariants(list);
        const def0 = list.find((v) => v.is_default);
        if (def0 && !applied.current && !preset) {
          applied.current = true;
          setVariantId(def0.id);
          const p = { ...defaultParams(def!), ...def0.params };
          setParams(p);
          if (def?.auto) load(p);
        }
      })
      .catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [base, code]);

  const ready = useRef(false);
  useEffect(() => {
    if (ready.current) return;
    ready.current = true;
    const missing = def?.fields.some((f) => f.required && !params[f.key]);
    if ((def?.auto || preset) && !missing) load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(
    () => onDocumentsChanged("invoices", () => table && load()),
    [table, load],
  );

  const set = (key: string, value: string) =>
    setParams((p) => ({ ...p, [key]: value }));

  const applyVariant = (id: string) => {
    setVariantId(id);
    const v = variants.find((x) => x.id === id);
    if (v) {
      const p = { ...defaultParams(def!), ...v.params };
      setParams(p);
      load(p);
    }
  };
  const saveVariant = (asNew: boolean) => {
    const current = variants.find((v) => v.id === variantId);
    const name =
      asNew || !current
        ? window.prompt("Numele variantei de raport:", current?.name ?? "")
        : current.name;
    if (!name) return;
    run(async () => {
      const saved = await api<Variant>(`${base}/saved-report-variants`, {
        method: "PUT",
        body: {
          report_code: code,
          name,
          params,
          is_default: current?.is_default && !asNew ? true : false,
        },
      });
      setVariants(
        await api<Variant[]>(
          `${base}/saved-report-variants?report_code=${code}`,
        ),
      );
      setVariantId(saved.id);
      return `Varianta „${name}” a fost salvată`;
    });
  };
  const makeDefault = () =>
    run(async () => {
      const v = variants.find((x) => x.id === variantId);
      if (!v) return;
      await api(`${base}/saved-report-variants`, {
        method: "PUT",
        body: { report_code: code, name: v.name, params, is_default: true },
      });
      setVariants(
        await api<Variant[]>(
          `${base}/saved-report-variants?report_code=${code}`,
        ),
      );
      return "Varianta va fi aplicată la deschiderea raportului";
    });
  const removeVariant = () =>
    run(async () => {
      if (!variantId || !window.confirm("Ștergeți varianta selectată?")) return;
      await api(`${base}/saved-report-variants/${variantId}`, {
        method: "DELETE",
      });
      setVariants(
        await api<Variant[]>(
          `${base}/saved-report-variants?report_code=${code}`,
        ),
      );
      setVariantId("");
    });

  const file = (ext: "xlsx" | "pdf") =>
    run(() =>
      download(
        `${base}/rpt/${code}.${ext}?${queryString(params)}`,
        `${code}.${ext}`,
      ),
    );

  const toggle = (id: string) =>
    setPicked((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });

  const selection = useMemo(() => {
    if (!table) return null;
    const vals: (string | number | null)[] = [];
    table.rows.forEach((r, i) =>
      table.columns.forEach((c) => {
        if (
          (c.kind === "money" || c.kind === "num") &&
          picked.has(`${i}:${c.key}`)
        )
          vals.push(r.cells[c.key] ?? null);
      }),
    );
    return vals.length ? sumSelection(vals) : null;
  }, [picked, table]);

  if (!def) return <p className="error">Raport necunoscut: {code}</p>;

  const input = (f: Field) => {
    const v = params[f.key] ?? "";
    switch (f.type) {
      case "date":
        return (
          <input
            className="b"
            type="date"
            aria-label={f.label}
            value={v}
            onChange={(e) => set(f.key, e.target.value)}
          />
        );
      case "year":
        return (
          <input
            className="b"
            type="number"
            aria-label={f.label}
            value={v}
            min={2000}
            max={2100}
            onChange={(e) => set(f.key, e.target.value)}
            style={{ width: 90 }}
          />
        );
      case "month":
        return (
          <select
            className="b"
            aria-label={f.label}
            value={v}
            onChange={(e) => set(f.key, e.target.value)}
          >
            {[
              "ianuarie",
              "februarie",
              "martie",
              "aprilie",
              "mai",
              "iunie",
              "iulie",
              "august",
              "septembrie",
              "octombrie",
              "noiembrie",
              "decembrie",
            ].map((m, i) => (
              <option key={m} value={String(i + 1)}>
                {m}
              </option>
            ))}
          </select>
        );
      case "account":
        return (
          <select
            className="b"
            aria-label={f.label}
            value={v}
            onChange={(e) => set(f.key, e.target.value)}
          >
            <option value="">
              {f.required ? "Alegeți contul" : "Toate conturile"}
            </option>
            {catalogs.accounts.map((a) => (
              <option key={a.id} value={a.id}>
                {a.code} {a.name}
              </option>
            ))}
          </select>
        );
      case "grant":
        if (!ngo || catalogs.grants.length === 0) return null;
        return (
          <select
            className="b"
            aria-label={f.label}
            value={v}
            onChange={(e) => set(f.key, e.target.value)}
          >
            <option value="">Toate proiectele</option>
            {catalogs.grants.map((g) => (
              <option key={g.id} value={g.id}>
                {g.code}
              </option>
            ))}
          </select>
        );
      case "counterparty":
        return (
          <select
            className="b"
            aria-label={f.label}
            value={v}
            onChange={(e) => set(f.key, e.target.value)}
          >
            <option value="">Toate contrapartidele</option>
            {catalogs.counterparties.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        );
      case "select":
        return (
          <select
            className="b"
            aria-label={f.label}
            value={v}
            onChange={(e) => set(f.key, e.target.value)}
          >
            {(f.options ?? [])
              .filter(
                ([val]) =>
                  ngo || f.key !== "subconto_type" || !ONG_ONLY.includes(val),
              )
              .map(([val, label]) => (
                <option key={val} value={val}>
                  {label}
                </option>
              ))}
          </select>
        );
      case "check":
        return (
          <Checkbox
            label={f.label}
            checked={v === "1"}
            onChange={(e) => set(f.key, e.target.checked ? "1" : "0")}
          />
        );
      default:
        return (
          <input
            className="b"
            type="text"
            aria-label={f.label}
            placeholder={f.label}
            value={v}
            onChange={(e) => set(f.key, e.target.value)}
          />
        );
    }
  };

  const clickCell = (
    e: React.MouseEvent,
    rowIdx: number,
    c: Column,
    r: RowT,
  ) => {
    const numeric = c.kind === "money" || c.kind === "num";
    if (numeric && (sumMode || e.ctrlKey || e.metaKey || e.shiftKey)) {
      toggle(`${rowIdx}:${c.key}`);
      return;
    }
    const d = r.cell_drill?.[c.key] ?? r.drill;
    if (d) openDrill(shell, d, TITLES);
  };

  return (
    <>
      <h1>{def.title}</h1>
      <p className="muted">{def.description}</p>
      <div className="bar">
        <select
          className="b"
          aria-label="Varianta de raport"
          value={variantId}
          onChange={(e) => applyVariant(e.target.value)}
        >
          <option value="">Varianta: setări curente</option>
          {variants.map((v) => (
            <option key={v.id} value={v.id}>
              {v.is_default ? "★ " : ""}
              {v.name}
            </option>
          ))}
        </select>
        <button
          className="b"
          onClick={() => saveVariant(false)}
          title="Salvează setările în varianta aleasă (sau într-una nouă)"
        >
          Salvează varianta
        </button>
        <button className="b" onClick={() => saveVariant(true)}>
          Salvează ca…
        </button>
        <button className="b" onClick={makeDefault} disabled={!variantId}>
          Implicită
        </button>
        <button className="b" onClick={removeVariant} disabled={!variantId}>
          Șterge
        </button>
      </div>
      <div className="bar">
        {def.fields.map((f) => (
          <span key={f.key}>{input(f)}</span>
        ))}
        <button className="b primary" disabled={busy} onClick={() => load()}>
          Generează
        </button>
        <span className="sp" />
        <Checkbox
          label="Sumare (click pe cifre)"
          checked={sumMode}
          onChange={(e) => setSumMode(e.target.checked)}
        />
        <button className="b" disabled={!table} onClick={() => file("xlsx")}>
          Excel
        </button>
        <button className="b" disabled={!table} onClick={() => file("pdf")}>
          PDF
        </button>
      </div>
      {error && <div className="error">{error}</div>}
      {info && (
        <div className="hint" role="status">
          {info}
        </div>
      )}
      {table && (
        <>
          <p className="muted">{table.subtitle}</p>
          <table className="grid report-grid">
            <thead>
              <tr>
                {table.columns.map((c) => (
                  <th
                    key={c.key}
                    className={
                      c.kind === "money" || c.kind === "num" ? "num" : ""
                    }
                  >
                    {c.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {table.rows.length === 0 && (
                <tr>
                  <td colSpan={table.columns.length} className="muted">
                    Nu sunt date în perioadă.
                  </td>
                </tr>
              )}
              {table.rows.map((r, i) => (
                <tr
                  key={i}
                  className={`${r.subtotal ? "subtotal" : ""} ${r.bold ? "bold" : ""}`}
                >
                  {table.columns.map((c, ci) => {
                    const numeric = c.kind === "money" || c.kind === "num";
                    const d = r.cell_drill?.[c.key] ?? r.drill;
                    const text = cellText(c, r.cells[c.key]);
                    const isSel = picked.has(`${i}:${c.key}`);
                    return (
                      <td
                        key={c.key}
                        className={`${numeric ? "num" : ""} ${isSel ? "sel-cell" : ""}`}
                        style={
                          ci === 0 && r.level
                            ? { paddingLeft: 8 + r.level * 14 }
                            : undefined
                        }
                        onClick={(e) => clickCell(e, i, c, r)}
                        title={
                          d
                            ? "Decriptare: deschide sursa"
                            : numeric
                              ? "Ctrl+click: adaugă la sumă"
                              : undefined
                        }
                      >
                        {d && (ci === 0 || numeric) && text && !sumMode ? (
                          <span className="link">{text}</span>
                        ) : (
                          text
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
              {table.totals && (
                <tr className="total-row">
                  {table.columns.map((c, ci) => (
                    <td
                      key={c.key}
                      className={
                        c.kind === "money" || c.kind === "num" ? "num" : ""
                      }
                    >
                      {c.key in table.totals!
                        ? cellText(c, table.totals![c.key])
                        : ci === 0 || (ci === 1 && !("code" in table.totals!))
                          ? ci === 0
                            ? "Total"
                            : ""
                          : ""}
                    </td>
                  ))}
                </tr>
              )}
            </tbody>
          </table>
          {table.checks.length > 0 && (
            <div className="checks">
              <b>Sume de control</b>
              <ul>
                {table.checks.map((c, i) => (
                  <li key={i} className={c.ok ? "ok" : "bad"}>
                    {c.ok ? "✓" : "✗"} {c.label}
                    {c.expected !== null && c.actual !== null && !c.ok
                      ? ` (așteptat ${money(c.expected)}, obținut ${money(c.actual)})`
                      : ""}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {table.notes.map((n, i) => (
            <p key={i} className="muted">
              {n}
            </p>
          ))}
          <div className="sumbar" role="status">
            {selection ? (
              <>
                Selectat: <b>{selection.count}</b> celule · Suma{" "}
                <b>{money(selection.sum)}</b> · Media {money(selection.avg)}
                <button className="b" onClick={() => setPicked(new Set())}>
                  Anulează selecția
                </button>
              </>
            ) : (
              <span className="muted">
                Sumare automată: Ctrl+click (sau bifa „Sumare”) pe celulele
                numerice. Click pe o cifră sau pe cont deschide sursa.
              </span>
            )}
          </div>
        </>
      )}
    </>
  );
}
