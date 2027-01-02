import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Ecranul împărțit: până la 4 file deschise una lângă alta, cu despărțitoare trase cu mouse-ul.
 * Filele rămân toate montate (ca acum) — se schimbă doar care se văd și unde; un formular început nu se pierde.
 */
export const MAX_PANES = 4;
const GAP = 8; // lățimea despărțitorului, px
const MIN_PX = 260;

export interface View {
  active: string;
  panes: string[];
}

const keyFr = (n: number) => `contahub.split.${n}`;
function savedFr(n: number): number[] {
  try {
    const v = JSON.parse(localStorage.getItem(keyFr(n)) ?? "null");
    if (Array.isArray(v) && v.length === n && v.every((x) => x > 0)) return v;
  } catch {
    /* setare stricată: lățimi egale */
  }
  return Array(n).fill(1);
}

export function useSplitView(home: string) {
  const [view, setView] = useState<View>({ active: home, panes: [home] });
  const [fr, setFr] = useState<number[]>([1]);
  useEffect(() => {
    setFr(savedFr(view.panes.length));
  }, [view.panes.length]);

  /** Fila aleasă: dacă se vede deja, primește focusul; altfel ia locul panoului cu focus. */
  const setActive = useCallback((id: string | ((a: string) => string)) => {
    setView((v) => {
      const nid = typeof id === "function" ? id(v.active) : id;
      if (v.panes.includes(nid)) return { ...v, active: nid };
      const panes = [...v.panes];
      const i = panes.indexOf(v.active);
      panes[i < 0 ? 0 : i] = nid;
      return { active: nid, panes };
    });
  }, []);
  const reset = useCallback(
    (id: string) => setView({ active: id, panes: [id] }),
    [],
  );
  /** „Deschide alături”: lângă panoul cu focus (al 5-lea înlocuiește panoul cu focus). */
  const openSide = useCallback((id: string, at?: number) => {
    setView((v) => {
      const panes = v.panes.filter((p) => p !== id);
      if (panes.length >= MAX_PANES) {
        panes[Math.max(0, panes.indexOf(v.active))] = id;
        return { active: id, panes };
      }
      const i = at ?? panes.indexOf(v.active) + 1;
      panes.splice(Math.max(0, Math.min(i, panes.length)), 0, id);
      return { active: id, panes };
    });
  }, []);
  /** Pune fila în locul panoului `i` (tragere peste un panou). */
  const placeAt = useCallback((id: string, i: number) => {
    setView((v) => {
      const panes = [...v.panes];
      const was = panes.indexOf(id);
      if (was >= 0) [panes[was], panes[i]] = [panes[i], panes[was]];
      else panes[i] = id;
      return { active: id, panes };
    });
  }, []);
  const closePane = useCallback((id: string) => {
    setView((v) => {
      if (v.panes.length <= 1 || !v.panes.includes(id)) return v;
      const i = v.panes.indexOf(id);
      const panes = v.panes.filter((p) => p !== id);
      return {
        active: v.active === id ? panes[Math.max(0, i - 1)] : v.active,
        panes,
      };
    });
  }, []);
  /** Fila închisă dispare și din panouri; dacă era singura, vine fila vecină. */
  const dropTab = useCallback((id: string, fallback: string) => {
    setView((v) => {
      let panes = v.panes.filter((p) => p !== id);
      const act = v.active === id ? (panes[0] ?? fallback) : v.active;
      if (!panes.length) panes = [act];
      return { active: act, panes };
    });
  }, []);
  const renameTab = useCallback((from: string, to: string) => {
    setView((v) => ({
      active: v.active === from ? to : v.active,
      panes: v.panes.map((p) => (p === from ? to : p)),
    }));
  }, []);
  const single = useCallback(
    () => setView((v) => ({ active: v.active, panes: [v.active] })),
    [],
  );
  const saveFr = useCallback((next: number[]) => {
    setFr(next);
    localStorage.setItem(
      keyFr(next.length),
      JSON.stringify(next.map((x) => Math.round(x * 1000) / 1000)),
    );
  }, []);
  return {
    view,
    fr,
    setActive,
    reset,
    openSide,
    placeAt,
    closePane,
    dropTab,
    renameTab,
    single,
    saveFr,
  };
}

/** Pe ecran îngust (telefon, tabletă) se vede doar fila activă. */
export function useNarrow(px = 900) {
  const [narrow, setNarrow] = useState(() => window.innerWidth < px);
  useEffect(() => {
    const on = () => setNarrow(window.innerWidth < px);
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, [px]);
  return narrow;
}

export const columns = (fr: number[]) =>
  fr.map((x) => `minmax(0, ${x}fr)`).join(` ${GAP}px `);

/** Despărțitoarele dintre panouri: trase cu mouse-ul (sau degetul); dublu-clic = lățimi egale. */
export function Splitters({
  fr,
  onChange,
  container,
}: {
  fr: number[];
  onChange: (fr: number[], done: boolean) => void;
  container: React.RefObject<HTMLElement | null>;
}) {
  const start = (i: number) => (e: React.PointerEvent<HTMLDivElement>) => {
    const el = e.currentTarget;
    const rect = container.current?.getBoundingClientRect();
    if (!rect) return;
    e.preventDefault();
    el.setPointerCapture(e.pointerId);
    document.body.classList.add("resizing");
    const total = fr.reduce((a, b) => a + b, 0);
    const usable = rect.width - GAP * (fr.length - 1);
    const min = (MIN_PX / usable) * total;
    const x0 = e.clientX;
    const base = [...fr];
    let last = base;
    const move = (ev: PointerEvent) => {
      const d = ((ev.clientX - x0) / usable) * total;
      let a = base[i] + d;
      let b = base[i + 1] - d;
      if (a < min) [a, b] = [min, base[i] + base[i + 1] - min];
      if (b < min) [a, b] = [base[i] + base[i + 1] - min, min];
      last = [...base];
      last[i] = a;
      last[i + 1] = b;
      onChange(last, false);
    };
    const up = () => {
      el.removeEventListener("pointermove", move);
      el.removeEventListener("pointerup", up);
      el.removeEventListener("pointercancel", up);
      document.body.classList.remove("resizing");
      onChange(last, true);
    };
    el.addEventListener("pointermove", move);
    el.addEventListener("pointerup", up);
    el.addEventListener("pointercancel", up);
  };
  const keys = (i: number) => (e: React.KeyboardEvent) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    const total = fr.reduce((a, b) => a + b, 0);
    const d = (e.key === "ArrowLeft" ? -0.03 : 0.03) * total;
    const next = [...fr];
    if (next[i] + d <= total * 0.12 || next[i + 1] - d <= total * 0.12) return;
    next[i] += d;
    next[i + 1] -= d;
    onChange(next, true);
  };
  return (
    <>
      {fr.slice(1).map((_, i) => (
        <div
          key={i}
          className="splitter"
          role="separator"
          aria-orientation="vertical"
          tabIndex={0}
          title="Trageți pentru a lărgi sau îngusta · dublu-clic: lățimi egale"
          style={{ gridColumn: 2 * i + 2, gridRow: 1 }}
          onPointerDown={start(i)}
          onKeyDown={keys(i)}
          onDoubleClick={() => onChange(Array(fr.length).fill(1), true)}
        />
      ))}
    </>
  );
}

/** Când se trage o filă: unde poate fi lăsată (în locul unui panou sau alături de el). */
export function DropLayer({
  count,
  fr,
  onReplace,
  onSide,
}: {
  count: number;
  fr: number[];
  onReplace: (i: number) => void;
  onSide: (i: number) => void;
}) {
  const [over, setOver] = useState<string | null>(null);
  const zone = (
    id: string,
    fn: () => void,
    cls: string,
    text: string,
    style?: React.CSSProperties,
  ) => (
    <div
      className={`drop-zone ${cls}${over === id ? " over" : ""}`}
      style={style}
      onDragOver={(e) => {
        e.preventDefault();
        setOver(id);
      }}
      onDragLeave={() => setOver((o) => (o === id ? null : o))}
      onDrop={(e) => {
        e.preventDefault();
        setOver(null);
        fn();
      }}
    >
      <span>{text}</span>
    </div>
  );
  return (
    <div className="drop-layer" style={{ gridTemplateColumns: columns(fr) }}>
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="drop-pane" style={{ gridColumn: 2 * i + 1 }}>
          {zone(
            `r${i}`,
            () => onReplace(i),
            "replace",
            count > 1 ? "Aici, în locul acestei file" : "Aici",
          )}
          {count < MAX_PANES &&
            zone(`s${i}`, () => onSide(i + 1), "side", "Alături →")}
          {count < MAX_PANES &&
            i === 0 &&
            zone("s-left", () => onSide(0), "side left", "← Alături")}
        </div>
      ))}
    </div>
  );
}

/** Meniul de pe filă (clic dreapta): alături, doar ea, scoasă din ecranul împărțit, închisă. */
export function TabMenu({
  at,
  items,
  onClose,
}: {
  at: { x: number; y: number };
  items: { label: string; run: () => void; disabled?: boolean }[];
  onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const off = (e: Event) => {
      if (!ref.current?.contains(e.target as Node)) onClose();
    };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("mousedown", off);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", off);
      document.removeEventListener("keydown", esc);
    };
  }, [onClose]);
  return (
    <div
      ref={ref}
      className="ctx-menu tab-menu"
      style={{ left: at.x, top: at.y }}
      role="menu"
    >
      {items.map((x) => (
        <button
          key={x.label}
          role="menuitem"
          disabled={x.disabled}
          onClick={() => {
            onClose();
            x.run();
          }}
        >
          {x.label}
        </button>
      ))}
    </div>
  );
}
