import { useEffect, useMemo, useRef } from "react";
import { money } from "../../lib/format";
import { colName, type PCell, type PSheet } from "./SheetGrid";

function show(c: PCell | null | undefined): string {
  if (!c || c.v === null || c.v === undefined || c.v === "") return "";
  if (typeof c.v === "number") {
    if (c.p) return `${Math.round(c.v * 1000) / 10}%`;
    return Number.isInteger(c.v) && Math.abs(c.v) < 1000
      ? String(c.v)
      : money(c.v);
  }
  return String(c.v);
}

/** Foaia bugetului așa cum e în fișier, doar de citit: rândul ales e marcat, ca să se compare cu linia citită. */
export function OriginalSheet({
  sheet,
  row,
  onRow,
}: {
  sheet: PSheet;
  row: number | null;
  onRow?: (r: number) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [span, covered] = useMemo(() => {
    const m = new Map<string, { rs: number; cs: number }>();
    const under = new Set<string>();
    for (const [r1, c1, r2, c2] of sheet.merges ?? []) {
      m.set(`${r1}:${c1}`, { rs: r2 - r1 + 1, cs: c2 - c1 + 1 });
      for (let r = r1; r <= r2; r++)
        for (let c = c1; c <= c2; c++)
          if (r !== r1 || c !== c1) under.add(`${r}:${c}`);
    }
    return [m, under] as const;
  }, [sheet]);
  const cols = Math.max(0, ...sheet.rows.map((r) => r.length));
  useEffect(() => {
    if (!row) return;
    const el = box.current;
    const tr = el?.querySelector<HTMLElement>(`tr[data-r="${row}"]`);
    if (el && tr) el.scrollTop = tr.offsetTop - el.clientHeight / 2; // doar foaia, nu toată pagina
  }, [row]);
  return (
    <div className="orig-sheet" ref={box}>
      <div className="muted small">
        Originalul: foaia „{sheet.name}” — clic pe un rând arată linia citită
      </div>
      <table className="sheet ro">
        <thead>
          <tr>
            <th />
            {Array.from({ length: cols }, (_, c) => (
              <th
                key={c}
                style={{ minWidth: sheet.widths?.[String(c + 1)] ?? 60 }}
              >
                {colName(c)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sheet.rows.map((cells, ri) => {
            const r = ri + 1;
            return (
              <tr
                key={r}
                data-r={r}
                className={r === row ? "pick" : ""}
                onClick={() => onRow?.(r)}
              >
                <th>{r}</th>
                {cells.map((c, ci) => {
                  if (covered.has(`${r}:${ci + 1}`)) return null;
                  const s = span.get(`${r}:${ci + 1}`);
                  return (
                    <td
                      key={ci}
                      rowSpan={s?.rs}
                      colSpan={s?.cs}
                      className={typeof c?.v === "number" ? "num" : ""}
                      title={c?.f ? c.x : undefined}
                      style={{
                        fontWeight: c?.b ? 600 : undefined,
                        background: c?.bg ?? undefined,
                        whiteSpace: c?.w ? "pre-wrap" : undefined,
                      }}
                    >
                      {show(c)}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
