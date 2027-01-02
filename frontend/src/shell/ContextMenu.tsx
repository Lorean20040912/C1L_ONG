// Meniul de la click-dreapta ca în 1C: pe rândurile listelor din fila activă.
// Acțiunile se iau din butoanele filei (ca tastele din hotkeys.ts), deci merg pe orice ecran fără să-l modificăm.
import { useEffect, useState } from "react";
import { api } from "../api/client";
import { findButton, isTyping } from "./hotkeys";
import { newId, useShell } from "./tabs";

interface Item {
  label: string;
  key?: string;
  run: () => void;
  sep?: boolean;
}

interface MenuState {
  x: number;
  y: number;
  items: Item[];
}

function buttonsOf(root: HTMLElement): HTMLButtonElement[] {
  return Array.from(root.querySelectorAll<HTMLButtonElement>("button")).filter(
    (b) =>
      !b.disabled && b.offsetParent !== null && !b.closest("[data-no-hotkeys]"),
  );
}

function byLabel(
  root: HTMLElement,
  ...res: RegExp[]
): HTMLButtonElement | null {
  const all = buttonsOf(root);
  for (const re of res) {
    const b = all.find((x) => re.test((x.textContent ?? "").trim()));
    if (b) return b;
  }
  return null;
}

function cellText(c: Element): string {
  const clone = c.cloneNode(true) as HTMLElement;
  clone
    .querySelectorAll("button, input[type=checkbox], select, svg")
    .forEach((n) => n.remove());
  return (clone.textContent ?? "").replace(/\s+/g, " ").trim();
}

/** Tabelul vizibil ca matrice de texte (antet + rânduri), fără coloanele goale de acțiuni. */
export function tableMatrix(table: HTMLTableElement): string[][] {
  const rows = Array.from(table.querySelectorAll("tr")).filter(
    (r) => (r as HTMLElement).offsetParent !== null || !r.closest("[hidden]"),
  );
  const m = rows.map((r) => Array.from(r.children).map(cellText));
  const width = Math.max(0, ...m.map((r) => r.length));
  const keep = Array.from({ length: width }, (_, i) =>
    m.some((r) => (r[i] ?? "") !== ""),
  );
  return m
    .map((r) => r.filter((_, i) => keep[i]))
    .filter((r) => r.some((x) => x !== ""));
}

const esc = (s: string) =>
  s.replace(
    /[&<>"]/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!,
  );

/** „Generare listă” din 1C: lista vizibilă într-o fereastră nouă, de tipărit sau de salvat în Excel (CSV). */
export function generateList(
  table: HTMLTableElement,
  title: string,
  print = false,
): void {
  const m = tableMatrix(table);
  const [head, ...body] = m;
  const csv = m
    .map((r) => r.map((x) => `"${x.replace(/"/g, '""')}"`).join(";"))
    .join("\r\n");
  const w = window.open("", "_blank");
  if (!w) return;
  const href = URL.createObjectURL(
    new Blob(["﻿" + csv], { type: "text/csv;charset=utf-8" }),
  );
  w.document
    .write(`<!doctype html><html><head><meta charset="utf-8"><title>${esc(title)}</title>
<style>body{font:12px Arial,sans-serif;margin:16px}table{border-collapse:collapse}th,td{border:1px solid #999;padding:3px 6px}
th{background:#f3eccc}.bar{margin-bottom:10px}@media print{.bar{display:none}}</style></head><body>
<div class="bar"><button onclick="print()">Tipărește</button> <a download="${esc(title)}.csv" href="${href}">Salvează în Excel (CSV)</a></div>
<h3>${esc(title)}</h3><table><thead><tr>${(head ?? []).map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead>
<tbody>${body.map((r) => `<tr>${r.map((x) => `<td>${esc(x)}</td>`).join("")}</tr>`).join("")}</tbody></table>
<p>Rânduri: ${body.length}</p></body></html>`);
  w.document.close();
  if (print) w.setTimeout(() => w.print(), 200);
}

export function ContextMenu({ active }: { active: string }) {
  const { orgId, openTab } = useShell();
  const [menu, setMenu] = useState<MenuState | null>(null);

  useEffect(() => {
    const onMenu = (e: MouseEvent) => {
      if (e.defaultPrevented) return; // lista are meniul ei (paginile de documente)
      const target = e.target as HTMLElement | null;
      const root = document.querySelector<HTMLElement>(
        `[data-tab="${CSS.escape(active)}"]`,
      );
      if (
        !target ||
        !root ||
        !root.contains(target) ||
        isTyping(target) ||
        e.shiftKey
      )
        return; // Shift+click-dreapta = meniul browserului
      const table = target.closest("table") as HTMLTableElement | null;
      if (!table) return;
      e.preventDefault();
      const row = target.closest("tbody tr") as HTMLElement | null;
      if (row) row.click(); // selectează rândul, ca în 1C
      const { clientX: x, clientY: y } = e;
      // după randare, butoanele (Dt/Kt, Înregistrează...) sunt active pentru rândul ales
      requestAnimationFrame(() =>
        setMenu({ x, y, items: build(root, table, row) }),
      );
    };
    const close = () => setMenu(null);
    // Del pe rândul selectat al unei liste de documente (fără buton „Șterge” în filă): același marcaj ca din meniu
    const onKey = (e: KeyboardEvent) => {
      if (
        e.key !== "Delete" ||
        e.defaultPrevented ||
        isTyping(document.activeElement)
      )
        return;
      const root = document.querySelector<HTMLElement>(
        `[data-tab="${CSS.escape(active)}"]`,
      );
      const row = root?.querySelector<HTMLElement>("tbody tr.sel[data-doc]");
      if (!root || !row || findButton(root, "delete")) return;
      e.preventDefault();
      toggleMark(root, row);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("contextmenu", onMenu);
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    return () => {
      document.removeEventListener("contextmenu", onMenu);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", close, true);
      window.removeEventListener("resize", close);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, orgId]);

  useEffect(() => {
    if (!menu) return;
    const close = (e: Event) => {
      if (e instanceof KeyboardEvent && e.key !== "Escape") return;
      if (
        e instanceof MouseEvent &&
        (e.target as HTMLElement).closest(".ctxmenu")
      )
        return;
      setMenu(null);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [menu]);

  function toggleMark(root: HTMLElement, row: HTMLElement) {
    const marked = !!row.querySelector(".st.del");
    if (
      !window.confirm(
        marked
          ? "Scoateți marcajul de ștergere?"
          : "Marcați documentul pentru ștergere?",
      )
    )
      return;
    api(`/organizations/${orgId}/documents/${row.dataset.doc}/deletion-mark`, {
      method: "POST",
      body: { mark: !marked },
    })
      .then(() => byLabel(root, /^Actualizează$/)?.click())
      .catch((err: unknown) =>
        window.alert(err instanceof Error ? err.message : String(err)),
      );
  }

  function build(
    root: HTMLElement,
    table: HTMLTableElement,
    row: HTMLElement | null,
  ): Item[] {
    const items: Item[] = [];
    const add = (label: string, run: () => void, key?: string) =>
      items.push({ label, run, key });
    const sep = () =>
      items.length &&
      !items[items.length - 1].sep &&
      items.push({ label: "", run: () => {}, sep: true });
    const btn = (label: string, b: HTMLButtonElement | null, key?: string) =>
      b && add(label, () => b.click(), key);
    const doc = row?.dataset.doc;
    const title = root.querySelector("h1, h2")?.textContent?.trim() || "Listă";

    if (row)
      add(
        "Deschide",
        () => row.dispatchEvent(new MouseEvent("dblclick", { bubbles: true })),
        "F2",
      );
    btn("Creare", findButton(root, "insert"), "Ins");
    btn("Copiază", findButton(root, "copy"), "F9");
    const del = findButton(root, "delete");
    if (del) btn("Marchează pentru ștergere", del, "Del");
    else if (doc && row)
      add(
        row.querySelector(".st.del")
          ? "Demarchează ștergerea"
          : "Marchează pentru ștergere",
        () => toggleMark(root, row),
        "Del",
      );
    sep();
    btn("Dt/Kt (înregistrări)", byLabel(root, /^Dt\/Kt/));
    btn("Înregistrează", byLabel(root, /^Înregistrează$/, /^Validează$/));
    btn(
      "Anulează înregistrarea",
      byLabel(root, /^Anulează înregistrarea$/, /^Stornează$/),
    );
    // Creare pe baza
    if (doc && row?.dataset.base === "invoice")
      add("Creare pe baza → Ordin de plată", () =>
        openTab({
          id: newId("payment"),
          title: "Ordin de plată (nou)",
          kind: "payment",
          params: { invoiceId: doc },
        }),
      );
    for (const b of buttonsOf(root).filter((x) =>
      /^(Plătește|Creare pe baza|Ordin pentru|Generează borderou|Fișier pentru bancă)/.test(
        (x.textContent ?? "").trim(),
      ),
    ))
      btn(`Creare pe baza → ${(b.textContent ?? "").trim()}`, b);
    sep();
    const printBtn = byLabel(root, /^Tipărește/, /^PDF$/, /^Imprim/);
    add("Imprimare", () =>
      printBtn ? printBtn.click() : generateList(table, title, true),
    );
    add("Generare listă…", () => generateList(table, title));
    if (row)
      add(
        "Copiază rândul",
        () =>
          void navigator.clipboard?.writeText(
            Array.from(row.children).map(cellText).join("\t"),
          ),
      );
    btn("Actualizează", byLabel(root, /^Actualizează$/));
    while (items.length && items[items.length - 1].sep) items.pop();
    return items;
  }

  if (!menu) return null;
  const top = Math.min(
    menu.y,
    window.innerHeight - 28 * menu.items.length - 12,
  );
  const left = Math.min(menu.x, window.innerWidth - 270);
  return (
    <div
      className="ctxmenu"
      role="menu"
      style={{ top: Math.max(4, top), left }}
      onContextMenu={(e) => e.preventDefault()}
    >
      {menu.items.map((it, i) =>
        it.sep ? (
          <div key={i} className="ctxsep" />
        ) : (
          <button
            key={i}
            role="menuitem"
            onClick={() => {
              setMenu(null);
              it.run();
            }}
          >
            <span>{it.label}</span>
            {it.key && <kbd>{it.key}</kbd>}
          </button>
        ),
      )}
    </div>
  );
}
