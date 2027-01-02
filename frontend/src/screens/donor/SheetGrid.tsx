import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../api/client";
import { money } from "../../lib/format";

/** O celulă a foii: valoarea calculată, textul din bara de formule, de unde vine (plată / avans), corectată de mână, aspect. */
export interface PCell {
  v?: string | number | null;
  f?: boolean;
  x?: string;
  s?: string;
  o?: boolean;
  b?: number;
  bg?: string;
  w?: number;
  p?: number;
}
export interface PSheet {
  name: string;
  rows: (PCell | null)[][];
  cut: boolean;
  merges?: number[][];
  widths?: Record<string, number>;
}
interface Preview {
  sheets: PSheet[];
  notes: string[];
  file_name: string;
  locked?: boolean;
}
interface Edit {
  sheet: string;
  r: number;
  c: number;
  v?: string | null;
  s?: string | null;
  anchor?: unknown;
  revert?: boolean;
}
type Restore = Record<string, unknown>[];
interface Change {
  sheet: string;
  r: number;
  c: number;
  a1: string;
  before: string;
  after: string;
  kind: "plata" | "avans" | "corectura";
  s?: string | null;
  anchor?: unknown;
}
interface GSheet {
  id: string;
  url: string;
  at?: string;
}

export function colName(i: number): string {
  let s = "";
  let n = i + 1;
  while (n > 0) {
    const m = (n - 1) % 26;
    s = String.fromCharCode(65 + m) + s;
    n = Math.floor((n - 1) / 26);
  }
  return s;
}

function show(c: PCell | null | undefined): string {
  if (!c || c.v === null || c.v === undefined || c.v === "") return "";
  if (typeof c.v === "number") {
    if (c.p) return `${Math.round(c.v * 1000) / 10}%`;
    return Math.abs(c.v) >= 1000 || !Number.isInteger(c.v)
      ? money(c.v)
      : String(c.v);
  }
  return String(c.v);
}

const textOf = (c: PCell | null | undefined) =>
  c?.x ?? (c?.v === null || c?.v === undefined ? "" : String(c.v));

const KIND: Record<Change["kind"], string> = {
  plata: "plata din raport",
  avans: "tabelul de avansuri",
  corectura: "corectură în foaie",
};

/** Foaia raportului ca în Google Sheets: se selectează, se scrie, se copiază și se lipește; ce ține de plăți se scrie în plăți. */
export function SheetGrid({
  orgId,
  reportId,
  stamp,
  onChanged,
  onRow,
}: {
  orgId: string;
  reportId: string;
  stamp: unknown;
  onChanged?: () => void;
  onRow?: (rowId: string) => void;
}) {
  const base = `/organizations/${orgId}/donor/reports/${reportId}`;
  const [d, setD] = useState<Preview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [k, setK] = useState(0);
  const [sel, setSel] = useState({ r: 1, c: 1 });
  const [ext, setExt] = useState({ r: 1, c: 1 });
  const [edit, setEdit] = useState<{
    r: number;
    c: number;
    text: string;
    bar?: boolean;
  } | null>(null);
  const editRef = useRef<typeof edit>(null);
  const setE = (v: typeof edit) => {
    editRef.current = v;
    setEdit(v);
  };
  const [busy, setBusy] = useState(false);
  const [unlock, setUnlock] = useState(false);
  const [zoom, setZoom] = useState(
    () => Number(localStorage.getItem("contahub.sheet.zoom")) || 100,
  );
  const [wid, setWid] = useState<Record<string, Record<number, number>>>(() => {
    try {
      return JSON.parse(localStorage.getItem("contahub.sheet.widths") ?? "{}");
    } catch {
      return {};
    }
  });
  const undo = useRef<Restore[]>([]);
  const redo = useRef<Restore[]>([]);
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const [pending, setPending] = useState(0);
  const drag = useRef(false);
  const box = useRef<HTMLDivElement>(null);
  const [gs, setGs] = useState<GSheet | null>(null);
  const [gview, setGview] = useState(false);
  const [changes, setChanges] = useState<(Change & { on: boolean })[] | null>(
    null,
  );

  const load = useCallback(() => {
    setErr(null);
    api<Preview>(`${base}/preview`)
      .then(setD)
      .catch((e: Error) => setErr(e.message));
  }, [base]);
  useEffect(load, [load, stamp]);
  useEffect(() => {
    localStorage.setItem("contahub.sheet.zoom", String(zoom));
  }, [zoom]);

  const sh = d ? d.sheets[Math.min(k, d.sheets.length - 1)] : null;
  const ncols = sh ? Math.max(1, ...sh.rows.map((r) => r.length)) : 1;
  const nrows = sh ? sh.rows.length : 1;
  const { span, covered } = useMemo(() => {
    const span = new Map<string, [number, number]>();
    const covered = new Set<string>();
    for (const [r1, c1, r2, c2] of sh?.merges ?? []) {
      span.set(`${r1}:${c1}`, [r2 - r1 + 1, c2 - c1 + 1]);
      for (let r = r1; r <= r2; r++)
        for (let c = c1; c <= c2; c++)
          if (r !== r1 || c !== c1) covered.add(`${r}:${c}`);
    }
    return { span, covered };
  }, [sh]);
  const cell = (r: number, c: number) => sh?.rows[r - 1]?.[c - 1] ?? null;
  const width = (c: number) =>
    wid[sh?.name ?? ""]?.[c] ?? sh?.widths?.[String(c)] ?? 90;
  const ro = !!d?.locked && !unlock;
  const r1 = Math.min(sel.r, ext.r),
    r2 = Math.max(sel.r, ext.r);
  const c1 = Math.min(sel.c, ext.c),
    c2 = Math.max(sel.c, ext.c);
  const inSel = (r: number, c: number) =>
    r >= r1 && r <= r2 && c >= c1 && c <= c2;

  const stats = useMemo(() => {
    let sum = 0,
      n = 0,
      cnt = 0;
    for (let r = r1; r <= r2; r++)
      for (let c = c1; c <= c2; c++) {
        const x = sh?.rows[r - 1]?.[c - 1];
        if (!x || x.v === null || x.v === undefined || x.v === "") continue;
        cnt++;
        if (typeof x.v === "number") {
          sum += x.v;
          n++;
        }
      }
    return { sum, n, cnt };
  }, [sh, r1, r2, c1, c2]);

  // salvările merg pe rând (una după alta), ca scrisul repede să nu se amestece; selecția nu le așteaptă
  const put = (
    body: { edits?: Edit[]; restore?: Restore },
    record: "new" | "undo" | "redo",
  ) => {
    if (ro) {
      setMsg(
        "Raportul e trimis sau preluat din formularul depus — apăsați „Deblochează” ca să-l corectați.",
      );
      return;
    }
    setPending((n) => n + 1);
    setMsg(null);
    queue.current = queue.current
      .then(async () => {
        const p = await api<Preview & { undo: Restore }>(`${base}/cells`, {
          method: "PUT",
          body: { ...body, unlock },
        });
        setD(p);
        if (record === "new") {
          undo.current.push(p.undo);
          redo.current = [];
        } else if (record === "undo") redo.current.push(p.undo);
        else undo.current.push(p.undo);
        if (record !== "new" || body.edits?.some((e) => e.s)) onChanged?.();
      })
      .catch((e: Error) => setMsg(e.message))
      .finally(() => setPending((n) => n - 1));
  };
  const send = (edits: Edit[]) => {
    if (!sh || !edits.length) return;
    // celula plății: se trimite și plata (după id), nu doar rândul
    put(
      {
        edits: edits.map((e) => ({
          ...e,
          s: e.s ?? cell(e.r, e.c)?.s ?? null,
        })),
      },
      "new",
    );
  };
  const doUndo = (from: typeof undo, kind: "undo" | "redo") => {
    const last = from.current.pop();
    if (!last) return;
    put({ restore: last }, kind);
  };
  useEffect(() => setBusy(pending > 0), [pending]);

  const move = (dr: number, dc: number, extend = false) => {
    const base0 = extend ? ext : sel;
    let r = Math.min(Math.max(1, base0.r + dr), Math.max(nrows, 1));
    let c = Math.min(Math.max(1, base0.c + dc), ncols);
    // celulele unite: sare peste cele acoperite
    while (covered.has(`${r}:${c}`) && (dr || dc)) {
      r = Math.min(Math.max(1, r + dr), nrows);
      c = Math.min(Math.max(1, c + dc), ncols);
      if (
        (dr === 0 && (c === 1 || c === ncols)) ||
        (dc === 0 && (r === 1 || r === nrows))
      )
        break;
    }
    if (extend) setExt({ r, c });
    else {
      setSel({ r, c });
      setExt({ r, c });
    }
    requestAnimationFrame(() =>
      box.current
        ?.querySelector(`[data-rc="${extend ? "" : ""}${r}:${c}"]`)
        ?.scrollIntoView({ block: "nearest", inline: "nearest" }),
    );
  };

  const commit = (dr = 0, dc = 0) => {
    const e = editRef.current; // Enter și apoi blur: se salvează o singură dată
    if (!e || !sh) return;
    const old = textOf(cell(e.r, e.c));
    setE(null);
    box.current?.focus();
    if (dr || dc) move(dr, dc); // întâi mută selecția, apoi salvează (în coadă)
    if (e.text !== old) send([{ sheet: sh.name, r: e.r, c: e.c, v: e.text }]);
  };

  const startEdit = (text?: string, bar = false) => {
    if (ro) {
      setMsg("Raportul e doar de citit — „Deblochează” ca să-l corectați.");
      return;
    }
    setE({ r: sel.r, c: sel.c, text: text ?? textOf(cell(sel.r, sel.c)), bar });
  };

  const onKey = (e: React.KeyboardEvent) => {
    if (edit) return;
    const mod = e.ctrlKey || e.metaKey;
    const map: Record<string, [number, number]> = {
      ArrowUp: [-1, 0],
      ArrowDown: [1, 0],
      ArrowLeft: [0, -1],
      ArrowRight: [0, 1],
    };
    if (map[e.key]) {
      e.preventDefault();
      const [dr, dc] = map[e.key];
      if (mod) {
        // Ctrl+săgeată: la marginea datelor
        const r = dr ? (dr > 0 ? nrows : 1) : sel.r;
        const c = dc ? (dc > 0 ? ncols : 1) : sel.c;
        setSel({ r, c });
        setExt({ r, c });
        return;
      }
      move(dr, dc, e.shiftKey);
    } else if (e.key === "Enter" || e.key === "F2") {
      e.preventDefault();
      startEdit();
    } else if (e.key === "Tab") {
      e.preventDefault();
      move(0, e.shiftKey ? -1 : 1);
    } else if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault();
      if (!sh) return;
      const edits: Edit[] = [];
      for (let r = r1; r <= r2; r++)
        for (let c = c1; c <= c2; c++)
          if (!covered.has(`${r}:${c}`) && textOf(cell(r, c)) !== "")
            edits.push({ sheet: sh.name, r, c, v: "" });
      send(edits);
    } else if (mod && e.key.toLowerCase() === "z") {
      e.preventDefault();
      if (e.shiftKey) doUndo(redo, "redo");
      else doUndo(undo, "undo");
    } else if (mod && e.key.toLowerCase() === "y") {
      e.preventDefault();
      doUndo(redo, "redo");
    } else if (mod && e.key.toLowerCase() === "a") {
      e.preventDefault();
      setSel({ r: 1, c: 1 });
      setExt({ r: nrows, c: ncols });
    } else if (!mod && !e.altKey && e.key.length === 1) {
      e.preventDefault();
      startEdit(e.key);
    }
  };

  const onCopy = (e: React.ClipboardEvent) => {
    if (edit) return;
    e.preventDefault();
    const lines: string[] = [];
    for (let r = r1; r <= r2; r++) {
      const line: string[] = [];
      for (let c = c1; c <= c2; c++) {
        const x = cell(r, c);
        // valoarea exactă (cursul cu toate zecimalele), nu cea rotunjită de pe ecran; la formule — rezultatul
        const raw =
          x && !x.f && x.x !== undefined
            ? x.x
            : x?.v === null || x?.v === undefined
              ? ""
              : typeof x.v === "number"
                ? String(x.v).replace(".", ",")
                : String(x.v);
        line.push(raw.replace(/[\t\n]/g, " "));
      }
      lines.push(line.join("\t"));
    }
    e.clipboardData.setData("text/plain", lines.join("\n"));
    setMsg(`Copiat ${(r2 - r1 + 1) * (c2 - c1 + 1)} celule`);
  };

  const onPaste = (e: React.ClipboardEvent) => {
    if (edit || !sh) return;
    e.preventDefault();
    const text = e.clipboardData.getData("text/plain").replace(/\r/g, "");
    const rows = text
      .replace(/\n$/, "")
      .split("\n")
      .map((l) => l.split("\t"));
    const edits: Edit[] = [];
    rows.forEach((line, i) =>
      line.forEach((v, j) => {
        const r = sel.r + i,
          c = sel.c + j;
        if (
          c <= Math.max(ncols, 60) &&
          !covered.has(`${r}:${c}`) &&
          v !== textOf(cell(r, c))
        )
          edits.push({ sheet: sh.name, r, c, v });
      }),
    );
    setExt({
      r: sel.r + rows.length - 1,
      c: sel.c + Math.max(...rows.map((l) => l.length)) - 1,
    });
    send(edits);
  };

  const revert = () => {
    if (!sh) return;
    const edits: Edit[] = [];
    for (let r = r1; r <= r2; r++)
      for (let c = c1; c <= c2; c++)
        if (cell(r, c)?.o) edits.push({ sheet: sh.name, r, c, revert: true });
    send(edits);
  };

  const resize = (c: number, ev: React.PointerEvent) => {
    ev.preventDefault();
    ev.stopPropagation();
    const start = ev.clientX,
      w0 = width(c);
    const name = sh?.name ?? "";
    const mv = (m: PointerEvent) =>
      setWid((x) => ({
        ...x,
        [name]: {
          ...(x[name] ?? {}),
          [c]: Math.max(
            30,
            Math.round(w0 + (m.clientX - start) * (100 / zoom)),
          ),
        },
      }));
    const up = () => {
      window.removeEventListener("pointermove", mv);
      window.removeEventListener("pointerup", up);
      setWid((x) => {
        localStorage.setItem("contahub.sheet.widths", JSON.stringify(x));
        return x;
      });
    };
    window.addEventListener("pointermove", mv);
    window.addEventListener("pointerup", up);
  };

  const openGoogle = async (fresh = false) => {
    setBusy(true);
    setMsg(null);
    try {
      const g = await api<GSheet>(`${base}/gsheet`, {
        method: "POST",
        body: { fresh },
      });
      setGs(g);
      setGview(true);
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const pullGoogle = async () => {
    setBusy(true);
    setMsg(null);
    try {
      const r = await api<{
        changes: Change[];
        more: number;
        shifted: string[];
      }>(`${base}/gsheet/changes`);
      const moved = r.shifted.length
        ? `În Google s-au inserat sau șters rânduri pe foile: ${r.shifted.join(", ")} — acolo nu se poate prelua celulă cu celulă. Adăugați plățile în program (sau scrieți doar în celule) și apoi „⟳ Trimite din nou”. `
        : "";
      if (!r.changes.length)
        setMsg(
          moved || "În foaia Google nu s-a schimbat nimic față de program.",
        );
      else {
        if (moved) setMsg(moved);
        setChanges(r.changes.map((x) => ({ ...x, on: true })));
      }
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const applyGoogle = async () => {
    if (!changes) return;
    const edits = changes
      .filter((x) => x.on)
      .map((x) => ({
        sheet: x.sheet,
        r: x.r,
        c: x.c,
        v: x.after,
        s: x.s,
        anchor: x.anchor,
      }));
    setBusy(true);
    try {
      const p = await api<Preview & { gsheet: GSheet }>(
        `${base}/gsheet/apply`,
        {
          method: "POST",
          body: { edits, unlock },
        },
      );
      setD(p);
      setGs(p.gsheet);
      setChanges(null);
      setMsg(
        `Am preluat ${edits.length} modificări; foaia Google are acum raportul refăcut.`,
      );
      onChanged?.();
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (err) return <div className="msg error">{err}</div>;
  if (!d || !sh) return <p className="muted">Se pregătește foaia…</p>;
  const cur = cell(sel.r, sel.c);
  const a1 =
    r1 === r2 && c1 === c2
      ? `${colName(sel.c - 1)}${sel.r}`
      : `${colName(c1 - 1)}${r1}:${colName(c2 - 1)}${r2}`;
  const anyO = (() => {
    for (let r = r1; r <= r2; r++)
      for (let c = c1; c <= c2; c++) if (cell(r, c)?.o) return true;
    return false;
  })();
  const hint = cur?.s
    ? cur.s.startsWith("row:")
      ? "Din plată: ce scrieți aici se scrie în plata din raport (totalurile se refac peste tot)"
      : "Din tabelul de avansuri: se scrie în rândul din tabel"
    : cur?.o
      ? "Corectat de mână — „↺ Ca programul” o întoarce"
      : cur?.f
        ? "Formulă — dacă scrieți peste ea, rămâne corectură de mână (se poate întoarce)"
        : "Celulă din formular — ce scrieți rămâne corectură de mână în raport";

  return (
    <div className="sheet">
      <div className="sheet-tools">
        <b className="sheet-file">📗 {d.file_name}</b>
        <button
          className="b"
          title="Anulează (Ctrl+Z)"
          disabled={!undo.current.length || busy}
          onClick={() => doUndo(undo, "undo")}
        >
          ↶
        </button>
        <button
          className="b"
          title="Refă (Ctrl+Y)"
          disabled={!redo.current.length || busy}
          onClick={() => doUndo(redo, "redo")}
        >
          ↷
        </button>
        <select
          value={zoom}
          onChange={(e) => setZoom(Number(e.target.value))}
          title="Mărime"
        >
          {[60, 75, 90, 100, 110, 125, 150].map((z) => (
            <option key={z} value={z}>
              {z}%
            </option>
          ))}
        </select>
        <button
          className="b"
          disabled={!anyO || busy || ro}
          onClick={revert}
          title="Celulele alese, înapoi cum le completează programul"
        >
          ↺ Ca programul
        </button>
        <span className="sheet-sep" />
        <button
          className="b"
          disabled={busy}
          onClick={() => void openGoogle(false)}
          title="Raportul ca foaie Google, în Drive-ul legat la program"
        >
          <span className="gs-ico" /> Google Sheets
        </button>
        {gs && (
          <button
            className="b"
            disabled={busy}
            onClick={() => void pullGoogle()}
            title="Ce s-a scris în foaia Google vine în program"
          >
            ⇩ Preia din Google
          </button>
        )}
        <span className="sheet-legend">
          <i className="lg src" /> din plăți
          <i className="lg o" /> corectat de mână
          <i className="lg fx" /> formulă
        </span>
      </div>
      {d.locked && (
        <div className={`msg ${unlock ? "warn" : ""}`}>
          {unlock
            ? "Deblocat: corecturile schimbă raportul deja trimis."
            : "Raportul e trimis sau preluat din formularul depus — foaia e doar de citit."}{" "}
          <button className="link" onClick={() => setUnlock(!unlock)}>
            {unlock ? "🔒 Blochează la loc" : "🔓 Deblochează pentru corecturi"}
          </button>
        </div>
      )}
      {d.notes.map((x) => (
        <div key={x} className="chip red">
          {x}
        </div>
      ))}
      {msg && <div className="msg">{msg}</div>}
      {gview && gs ? (
        <div className="gs-frame">
          <div className="gs-bar">
            <span>
              Foaia Google a raportului (Drive-ul organizației). Scrieți în ea
              aici, apoi „⇩ Preia din Google”.
            </span>
            <a className="b" href={gs.url} target="_blank" rel="noreferrer">
              ↗ Filă nouă
            </a>
            <button
              className="b"
              disabled={busy}
              onClick={() =>
                window.confirm(
                  "Foaia Google primește din nou raportul din program. Ce s-a scris în Google și nu s-a preluat se pierde. Continuați?",
                ) && void openGoogle(true)
              }
              title="Foaia Google primește din nou raportul din program"
            >
              ⟳ Trimite din nou
            </button>
            <button className="b on" onClick={() => setGview(false)}>
              ▦ Foaia din program
            </button>
          </div>
          <iframe
            title="Google Sheets"
            src={gs.url.replace(/\/edit.*$/, "/edit?rm=embedded")}
          />
          <p className="muted small">
            Dacă rămâne gol: browserul nu e logat în contul Google care are
            acces la folderul din Drive sau blochează cookie-urile terțe —
            folosiți „↗ Filă nouă”.
          </p>
        </div>
      ) : (
        <>
          <div className="sheet-fx">
            <span className="sheet-a1">{a1}</span>
            <span className="sheet-fxi">ƒx</span>
            <input
              value={edit ? edit.text : textOf(cur)}
              readOnly={ro}
              title={hint}
              onFocus={() => !edit && !ro && startEdit(undefined, true)}
              onChange={(e) =>
                setE({ r: sel.r, c: sel.c, text: e.target.value })
              }
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  commit(1, 0);
                } else if (e.key === "Escape") {
                  setE(null);
                  box.current?.focus();
                }
              }}
            />
          </div>
          <div className="sheet-hint muted small">{hint}</div>
          <div
            ref={box}
            className={`sheet-box${busy ? " busy" : ""}`}
            tabIndex={0}
            onKeyDown={onKey}
            onCopy={onCopy}
            onPaste={onPaste}
            onMouseUp={() => (drag.current = false)}
          >
            <table
              className="sheet-grid"
              style={
                {
                  zoom: zoom / 100,
                  width:
                    40 +
                    Array.from({ length: ncols }, (_, j) =>
                      width(j + 1),
                    ).reduce((a, b) => a + b, 0),
                } as React.CSSProperties
              }
            >
              <colgroup>
                <col style={{ width: 40 }} />
                {Array.from({ length: ncols }, (_, j) => (
                  <col key={j} style={{ width: width(j + 1) }} />
                ))}
              </colgroup>
              <thead>
                <tr>
                  <th
                    className="corner"
                    onClick={() => {
                      setSel({ r: 1, c: 1 });
                      setExt({ r: nrows, c: ncols });
                    }}
                  />
                  {Array.from({ length: ncols }, (_, j) => (
                    <th
                      key={j}
                      className={j + 1 >= c1 && j + 1 <= c2 ? "on" : ""}
                      onClick={() => {
                        setSel({ r: 1, c: j + 1 });
                        setExt({ r: nrows, c: j + 1 });
                      }}
                    >
                      {colName(j)}
                      <span
                        className="rz"
                        onPointerDown={(e) => resize(j + 1, e)}
                        onDoubleClick={() =>
                          setWid((x) => ({
                            ...x,
                            [sh.name]: { ...(x[sh.name] ?? {}), [j + 1]: 90 },
                          }))
                        }
                      />
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {Array.from({ length: nrows }, (_, i) => {
                  const r = i + 1;
                  return (
                    <tr key={r}>
                      <th
                        className={r >= r1 && r <= r2 ? "on" : ""}
                        onClick={() => {
                          setSel({ r, c: 1 });
                          setExt({ r, c: ncols });
                        }}
                      >
                        {r}
                      </th>
                      {Array.from({ length: ncols }, (_, j) => {
                        const c = j + 1;
                        if (covered.has(`${r}:${c}`)) return null;
                        const x = cell(r, c);
                        const sp = span.get(`${r}:${c}`);
                        const active = sel.r === r && sel.c === c;
                        const editing =
                          edit && !edit.bar && edit.r === r && edit.c === c;
                        const cls = [
                          x?.f ? "fx" : "",
                          typeof x?.v === "number" ? "num" : "",
                          x?.s ? "src" : "",
                          x?.o ? "o" : "",
                          x?.b ? "bold" : "",
                          x?.w ? "wrap" : "",
                          !x?.w &&
                          typeof x?.v === "string" &&
                          !sp &&
                          !textOf(cell(r, c + 1)) &&
                          !covered.has(`${r}:${c + 1}`)
                            ? "spill"
                            : "",
                          inSel(r, c) ? "in" : "",
                          active ? "act" : "",
                        ]
                          .filter(Boolean)
                          .join(" ");
                        return (
                          <td
                            key={c}
                            data-rc={`${r}:${c}`}
                            rowSpan={sp?.[0]}
                            colSpan={sp?.[1]}
                            className={cls}
                            style={
                              x?.bg && !x.o ? { background: x.bg } : undefined
                            }
                            title={x?.f ? x.x : undefined}
                            onMouseDown={(e) => {
                              if (editing) return;
                              e.preventDefault();
                              box.current?.focus();
                              if (edit) commit();
                              drag.current = true;
                              if (onRow && x?.s?.startsWith("row:"))
                                onRow(x.s.split(":")[1]);
                              if (e.shiftKey) setExt({ r, c });
                              else {
                                setSel({ r, c });
                                setExt({ r, c });
                              }
                            }}
                            onMouseEnter={() =>
                              drag.current && setExt({ r, c })
                            }
                            onDoubleClick={() => startEdit()}
                          >
                            {editing ? (
                              <input
                                autoFocus
                                className="sheet-in"
                                value={edit.text}
                                onChange={(e) =>
                                  setE({ ...edit, text: e.target.value })
                                }
                                onBlur={() => commit()}
                                onKeyDown={(e) => {
                                  if (e.key === "Enter") {
                                    e.preventDefault();
                                    commit(e.shiftKey ? -1 : 1, 0);
                                  } else if (e.key === "Tab") {
                                    e.preventDefault();
                                    commit(0, e.shiftKey ? -1 : 1);
                                  } else if (e.key === "Escape") {
                                    e.preventDefault();
                                    setE(null);
                                    box.current?.focus();
                                  }
                                }}
                              />
                            ) : (
                              <span className="t">{show(x)}</span>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {sh.cut && (
              <p className="muted">Foaia e lungă — se arată primele rânduri.</p>
            )}
          </div>
        </>
      )}
      <div className="sheet-foot">
        <nav className="sheet-tabs">
          {d.sheets.map((x, i) => (
            <button
              key={x.name}
              className={i === k ? "on" : ""}
              onClick={() => {
                setK(i);
                setSel({ r: 1, c: 1 });
                setExt({ r: 1, c: 1 });
                setE(null);
              }}
            >
              {x.name}
            </button>
          ))}
        </nav>
        <span className="sheet-stats">
          {stats.n > 0 && (
            <>
              Suma: <b>{money(stats.sum)}</b>
              {stats.n > 1 && <> · Media: {money(stats.sum / stats.n)}</>}
            </>
          )}
          {stats.cnt > 1 && <> · Celule: {stats.cnt}</>}
          {busy && " · se salvează…"}
        </span>
      </div>
      {changes && (
        <div className="modal-back" onClick={() => setChanges(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h2>Modificări în foaia Google</h2>
            <p className="muted">
              Bifați ce preluați în program. Plățile și avansurile se schimbă în
              raport; restul rămân corecturi în foaie. După „Preia”, foaia
              Google primește raportul refăcut — ce nu e bifat se pierde de
              acolo.
            </p>
            <div className="table-scroll" style={{ maxHeight: "55vh" }}>
              <table className="grid">
                <thead>
                  <tr>
                    <th>
                      <input
                        type="checkbox"
                        checked={changes.every((x) => x.on)}
                        onChange={(e) =>
                          setChanges(
                            changes.map((x) => ({
                              ...x,
                              on: e.target.checked,
                            })),
                          )
                        }
                      />
                    </th>
                    <th>Foaia</th>
                    <th>Celula</th>
                    <th>Era</th>
                    <th>Acum</th>
                    <th>Se scrie în</th>
                  </tr>
                </thead>
                <tbody>
                  {changes.map((x, i) => (
                    <tr key={`${x.sheet}${x.a1}`}>
                      <td>
                        <input
                          type="checkbox"
                          checked={x.on}
                          onChange={(e) =>
                            setChanges(
                              changes.map((y, j) =>
                                j === i ? { ...y, on: e.target.checked } : y,
                              ),
                            )
                          }
                        />
                      </td>
                      <td>{x.sheet}</td>
                      <td>{x.a1}</td>
                      <td className="muted">{x.before}</td>
                      <td>
                        <b>{x.after}</b>
                      </td>
                      <td>{KIND[x.kind]}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="row-actions">
              <button
                className="b primary"
                disabled={busy || !changes.some((x) => x.on)}
                onClick={() => void applyGoogle()}
              >
                ✓ Preia {changes.filter((x) => x.on).length}
              </button>
              <button className="b" onClick={() => setChanges(null)}>
                Renunță
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
