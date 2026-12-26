import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { toBase64 } from "../../api/storage";
import { useAction } from "../../lib/useAction";
import { money } from "../../lib/format";
import { ADMIN_ROLES, can, tabForLink, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

interface Row {
  cost_item_id: string;
  name: string;
  plan: string | null;
  spent: string;
  left: string | null;
  percent: number | null;
  over: boolean;
}

interface ImportOut {
  rows: { name: string; amount: string; new: boolean }[];
  notes: string[];
  created_items: number;
  applied: boolean;
  budgets: Row[];
}

const TEMPLATE = `Articol;ian;feb;mar;apr;mai;iun;iul;aug;sep;oct;noi;dec
Chirie;2000;2000;2000;2000;2000;2000;2000;2000;2000;2000;2000;2000
Comunicații;300;300;300;300;300;300;300;300;300;300;300;300
Transport;;;;;;;;;;;;
`;

/** Bugete pe cheltuieli: plan anual pe fiecare articol de cheltuieli, cât s-a cheltuit, cât a rămas.
 *  La „Plăți de făcut” factura cu articol peste buget e semnalată înainte de plată. */
export function CostBudgetsScreen() {
  const { orgId, role, openTab } = useShell();
  const [year, setYear] = useState(new Date().getFullYear());
  const [rows, setRows] = useState<Row[]>([]);
  const [edit, setEdit] = useState<Record<string, string>>({});
  const { busy, error, info, run } = useAction();
  const base = `/organizations/${orgId}/cost-budgets`;
  const allowed = can(role, ADMIN_ROLES);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<ImportOut | null>(null);

  const sendFile = (apply: boolean) =>
    run(async () => {
      if (!file) return;
      const r = await api<ImportOut>(`${base}/import`, {
        method: "POST",
        body: {
          file_name: file.name,
          content_base64: toBase64(await file.arrayBuffer()),
          year,
          apply,
        },
      });
      if (!apply) {
        setPreview(r);
        return `Verificați: ${r.rows.length} articole${r.created_items ? `, ${r.created_items} noi` : ""}. Nu s-a scris nimic încă.`;
      }
      setPreview(null);
      setFile(null);
      setRows(r.budgets);
      return `Bugetul pe ${year} importat: ${r.rows.length} articole${r.created_items ? `, ${r.created_items} create` : ""}.`;
    });
  const downloadTemplate = () => {
    const url = URL.createObjectURL(
      new Blob(["\ufeff" + TEMPLATE], { type: "text/csv;charset=utf-8" }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = "buget-cheltuieli.csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  const load = useCallback(
    () =>
      run(async () => {
        setRows(await api<Row[]>(`${base}?year=${year}`));
        setEdit({});
      }),
    [base, year, run],
  );
  useEffect(() => void load(), [load]);

  const save = (r: Row) =>
    run(async () => {
      const raw = (edit[r.cost_item_id] ?? "")
        .trim()
        .replace(/\s/g, "")
        .replace(",", ".");
      setRows(
        await api<Row[]>(base, {
          method: "PUT",
          body: {
            cost_item_id: r.cost_item_id,
            year,
            amount: raw === "" ? null : raw,
          },
        }),
      );
      setEdit((e) => {
        const n = { ...e };
        delete n[r.cost_item_id];
        return n;
      });
      return `Bugetul „${r.name}” salvat.`;
    });

  return (
    <>
      <h1>Bugete pe cheltuieli</h1>
      <div className="hint">
        Puneți cât planificați să cheltuiți pe an pe fiecare articol (chirie,
        comunicații, transport…). Cheltuitul vine din facturile și operațiunile
        cu acel articol. La „Plăți de făcut” se vede dacă factura încape în
        buget. Articolele se adaugă la Cataloage → Articole de cheltuieli sau
        vin din fișierul Excel: o coloană „Articol” și una „Buget” (sau pe luni:
        ian, feb, …).
      </div>
      <div className="bar">
        <label>
          Anul{" "}
          <input
            type="number"
            value={year}
            onChange={(e) => setYear(Number(e.target.value))}
            style={{ width: "6em" }}
          />
        </label>
      </div>
      {allowed && (
        <div className="bar">
          <label>
            Din Excel / CSV{" "}
            <input
              type="file"
              accept=".xlsx,.xlsm,.csv,.txt"
              onChange={(e) => (
                setFile(e.target.files?.[0] ?? null),
                setPreview(null)
              )}
              aria-label="Fișierul bugetului"
            />
          </label>
          <button
            className="b"
            disabled={busy || !file}
            onClick={() => sendFile(false)}
          >
            Previzualizează
          </button>
          <button
            className="b primary"
            disabled={busy || !preview}
            onClick={() => sendFile(true)}
          >
            Importă bugetul pe {year}
          </button>
          <button className="b" onClick={downloadTemplate}>
            Descarcă șablonul
          </button>
        </div>
      )}
      <Messages error={error} info={info} />
      {preview && (
        <table className="grid">
          <thead>
            <tr>
              <th>Articolul din fișier</th>
              <th className="num">Buget pe an</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {preview.rows.map((r) => (
              <tr key={r.name}>
                <td>{r.name}</td>
                <td className="num">{money(r.amount)}</td>
                <td>{r.new ? "articol nou" : ""}</td>
              </tr>
            ))}
            {preview.notes.map((n) => (
              <tr key={n}>
                <td colSpan={3} className="muted">
                  {n}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {rows.length === 0 ? (
        <p className="muted">
          Nu există încă articole de cheltuieli.{" "}
          <button
            className="b"
            onClick={() => openTab(tabForLink("Articole de cheltuieli"))}
          >
            Adaugă articole
          </button>
        </p>
      ) : (
        <table className="grid">
          <thead>
            <tr>
              <th>Articolul</th>
              <th className="num">Buget pe an</th>
              <th className="num">Cheltuit</th>
              <th className="num">Rămas</th>
              <th>Folosit</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.cost_item_id} className={r.over ? "bad" : ""}>
                <td>{r.name}</td>
                <td className="num">
                  {allowed ? (
                    <input
                      className="num"
                      style={{ width: "9em" }}
                      value={edit[r.cost_item_id] ?? r.plan ?? ""}
                      placeholder="fără buget"
                      onChange={(e) =>
                        setEdit((x) => ({
                          ...x,
                          [r.cost_item_id]: e.target.value,
                        }))
                      }
                      onBlur={() => r.cost_item_id in edit && save(r)}
                      onKeyDown={(e) => e.key === "Enter" && save(r)}
                      disabled={busy}
                      aria-label={`Bugetul ${r.name}`}
                    />
                  ) : r.plan ? (
                    money(r.plan)
                  ) : (
                    "—"
                  )}
                </td>
                <td className="num">{money(r.spent)}</td>
                <td className={`num ${r.over ? "error" : ""}`}>
                  {r.left != null ? money(r.left) : "—"}
                </td>
                <td style={{ minWidth: 140 }}>
                  {r.percent != null && (
                    <div
                      className="track"
                      title={`${r.percent}%`}
                      style={{
                        background: "#e3e8ee",
                        height: 8,
                        borderRadius: 4,
                      }}
                    >
                      <i
                        style={{
                          display: "block",
                          height: "100%",
                          borderRadius: 4,
                          width: `${Math.min(100, r.percent)}%`,
                          background: r.over
                            ? "#c0562b"
                            : r.percent > 85
                              ? "#d9a520"
                              : "#3a8f4e",
                        }}
                      />
                    </div>
                  )}
                  {r.percent != null && <small>{r.percent}%</small>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
