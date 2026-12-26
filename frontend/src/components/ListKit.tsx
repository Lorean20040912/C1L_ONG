// Liste de documente ca în 1C: meniul de la click-dreapta (cu „Creează pe baza”) și tastele pe rândul ales.
import { useEffect, useRef, useState, type KeyboardEvent } from "react";

export interface MenuItem {
  label: string;
  icon?: string;
  key?: string;
  run?: () => void;
  sub?: MenuItem[];
  danger?: boolean;
  sep?: boolean;
}

export const SEP: MenuItem = { label: "", sep: true };

/** Elimină separatorii de la capete și dublați (meniul se construiește din bucăți opționale). */
function tidy(items: (MenuItem | false | null | undefined)[]): MenuItem[] {
  const out: MenuItem[] = [];
  for (const it of items) {
    if (!it) continue;
    if (it.sep && (!out.length || out[out.length - 1].sep)) continue;
    if (it.sub && !it.sub.length) continue;
    out.push(it);
  }
  while (out.length && out[out.length - 1].sep) out.pop();
  return out;
}

export function useRowMenu() {
  const [menu, setMenu] = useState<{
    x: number;
    y: number;
    items: MenuItem[];
  } | null>(null);
  const show = (
    x: number,
    y: number,
    items: (MenuItem | false | null | undefined)[],
  ) => setMenu({ x, y, items: tidy(items) });
  const node = menu ? (
    <RowMenu {...menu} onClose={() => setMenu(null)} />
  ) : null;
  return { show, node, open: !!menu };
}

function RowMenu({
  x,
  y,
  items,
  onClose,
}: {
  x: number;
  y: number;
  items: MenuItem[];
  onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [subOpen, setSubOpen] = useState<number | null>(null);
  const [focus, setFocus] = useState(0);
  const runnable = items
    .map((it, i) => (it.sep ? -1 : i))
    .filter((i) => i >= 0);

  useEffect(() => {
    const down = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) onClose();
    };
    const key = (e: globalThis.KeyboardEvent) => {
      e.stopPropagation();
      if (e.key === "Escape") return (e.preventDefault(), onClose());
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const pos = runnable.indexOf(focus);
        const step = e.key === "ArrowDown" ? 1 : runnable.length - 1;
        setFocus(runnable[(pos + step) % runnable.length]);
        setSubOpen(null);
      }
      if (e.key === "ArrowRight" && items[focus]?.sub) setSubOpen(focus);
      if (e.key === "ArrowLeft") setSubOpen(null);
      if (e.key === "Enter") {
        e.preventDefault();
        const it = items[focus];
        if (it?.sub) setSubOpen(focus);
        else if (it?.run) (onClose(), it.run());
      }
    };
    const close = () => onClose();
    // derularea cu rotița închide meniul; derulările făcute de program (previzualizarea apare) nu
    const scroll = (e: Event) => {
      if (!ref.current?.contains(e.target as Node)) onClose();
    };
    document.addEventListener("mousedown", down);
    document.addEventListener("keydown", key, true);
    window.addEventListener("resize", close);
    window.addEventListener("wheel", scroll, true);
    return () => {
      document.removeEventListener("mousedown", down);
      document.removeEventListener("keydown", key, true);
      window.removeEventListener("resize", close);
      window.removeEventListener("wheel", scroll, true);
    };
  });
  useEffect(() => setFocus(runnable[0] ?? 0), [items]); // eslint-disable-line react-hooks/exhaustive-deps

  const h = items.reduce((s, it) => s + (it.sep ? 9 : 34), 12);
  const top = Math.max(4, Math.min(y, window.innerHeight - h - 8));
  const left = Math.max(4, Math.min(x, window.innerWidth - 300));
  const flip = left > window.innerWidth - 600;
  return (
    <div
      ref={ref}
      className="ctxmenu rowmenu"
      role="menu"
      style={{ top, left }}
      onContextMenu={(e) => e.preventDefault()}
    >
      {items.map((it, i) =>
        it.sep ? (
          <div key={i} className="ctxsep" />
        ) : (
          <div
            key={i}
            className="ctxitem"
            onMouseEnter={() => {
              setFocus(i);
              setSubOpen(it.sub ? i : null);
            }}
          >
            <button
              role="menuitem"
              className={`${focus === i ? "focus" : ""}${it.danger ? " danger" : ""}`}
              onClick={() => {
                if (it.sub) return setSubOpen(i);
                onClose();
                it.run?.();
              }}
            >
              <span className="ico">{it.icon ?? ""}</span>
              <span className="lbl">{it.label}</span>
              {it.key && <kbd>{it.key}</kbd>}
              {it.sub && <span className="arrow">▸</span>}
            </button>
            {it.sub && subOpen === i && (
              <div
                className={`ctxmenu ctxsub${flip ? " left" : ""}`}
                role="menu"
              >
                {it.sub.map((s, j) => (
                  <button
                    key={j}
                    role="menuitem"
                    onClick={() => {
                      onClose();
                      s.run?.();
                    }}
                  >
                    <span className="ico">{s.icon ?? ""}</span>
                    <span className="lbl">{s.label}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        ),
      )}
    </div>
  );
}

export interface ListKeys {
  ids: string[];
  sel: string | null;
  setSel: (id: string) => void;
  open?: () => void;
  remove?: () => void; // Del: marchează / readuce
  toggle?: () => void; // Spațiu: bifează
  checkAll?: () => void; // Ctrl+A
  insert?: () => void; // Ins: document nou
  copy?: () => void; // F9: copie
  post?: () => void; // Ctrl+Enter
  unpost?: () => void; // Ctrl+Backspace
  menu?: (x: number, y: number) => void; // tasta de meniu / Shift+F10
}

/** Tastele listei (focus pe tabel): săgeți, Enter/F2, Del, Ins, F9, Spațiu, Ctrl+A, Ctrl+Enter, meniul. */
export function listKeyDown(k: ListKeys) {
  return (e: KeyboardEvent<HTMLElement>) => {
    const t = e.target as HTMLElement;
    if (t.tagName === "INPUT" && (t as HTMLInputElement).type !== "checkbox")
      return;
    if (t.tagName === "SELECT" || t.tagName === "TEXTAREA") return;
    const box = e.currentTarget; // React golește currentTarget după eveniment
    const i = k.sel ? k.ids.indexOf(k.sel) : -1;
    const go = (n: number) => {
      const id = k.ids[Math.max(0, Math.min(k.ids.length - 1, n))];
      if (!id) return;
      k.setSel(id);
      requestAnimationFrame(() =>
        box
          .querySelector(`[data-row="${CSS.escape(id)}"]`)
          ?.scrollIntoView({ block: "nearest" }),
      );
    };
    const act = (f?: () => void) => {
      if (!f) return;
      e.preventDefault();
      e.stopPropagation();
      f();
    };
    const ctrl = e.ctrlKey || e.metaKey;
    if (e.key === "ArrowDown") act(() => go(i + 1));
    else if (e.key === "ArrowUp") act(() => go(i < 0 ? 0 : i - 1));
    else if (e.key === "PageDown") act(() => go(i + 15));
    else if (e.key === "PageUp") act(() => go(i - 15));
    else if (e.key === "Home" && ctrl) act(() => go(0));
    else if (e.key === "End" && ctrl) act(() => go(k.ids.length - 1));
    else if (ctrl && e.key === "Enter") act(k.sel ? k.post : undefined);
    else if (ctrl && e.key === "Backspace") act(k.sel ? k.unpost : undefined);
    else if (e.key === "Enter" || e.key === "F2")
      act(k.sel ? k.open : undefined);
    else if (e.key === "Delete") act(k.remove);
    else if (e.key === " ") act(k.sel ? k.toggle : undefined);
    else if (ctrl && (e.key === "a" || e.key === "A")) act(k.checkAll);
    else if (e.key === "Insert") act(k.insert);
    else if (e.key === "F9") act(k.sel ? k.copy : undefined);
    else if (e.key === "ContextMenu" || (e.shiftKey && e.key === "F10"))
      act(() => {
        const row = k.sel
          ? box.querySelector<HTMLElement>(`[data-row="${CSS.escape(k.sel)}"]`)
          : null;
        const r = row?.getBoundingClientRect();
        k.menu?.(r ? r.left + 60 : 200, r ? r.bottom : 200);
      });
  };
}

/** Rândul de ajutor sub listă: tastele care merg aici. */
export function KeysHint({ extra }: { extra?: string }) {
  return (
    <div className="keys-hint">
      <kbd>↑↓</kbd> alegeți · <kbd>Enter</kbd> deschide · <kbd>Del</kbd> șterge
      / readuce · <kbd>Ins</kbd> nou · <kbd>F9</kbd> copie ·{" "}
      <kbd>Ctrl+Enter</kbd> înregistrează · <kbd>Spațiu</kbd> bifează ·
      click-dreapta — toate acțiunile{extra ? ` · ${extra}` : ""}
    </div>
  );
}
