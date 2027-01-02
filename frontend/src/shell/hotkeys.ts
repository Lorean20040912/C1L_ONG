// Tastele ca în 1C (docs/08 §3), aplicate pe fila activă după textul butoanelor, fără a modifica fiecare ecran.

const LABELS: Record<string, RegExp[]> = {
  // doar „Salvează …” simplu: niciodată „… și înregistrează / aprobă / închide” sau „Salvează ca…”
  save: [
    /^Salvează$/,
    /^Salvează(?![\p{L}\p{N}])(?! ca)(?!.*(înregistr|aprob|închide))/u,
  ],
  postClose: [
    /^Înregistrează și închide$/,
    /^Salvează și înregistrează$/,
    /^Înregistrează$/,
    /^Validează$/,
  ],
  // Insert: document sau rând nou — nu „Creează copie de rezervă”, „Creează și înregistrează” etc.
  insert: [
    /^Creare$/,
    /^Adaugă$/,
    /^Adaugă rând$/,
    /^Adaugă linie$/,
    /^Nou(?![\p{L}\p{N}])/u,
    /^\+/,
  ],
  // F9: copia documentului selectat
  copy: [/^Copiază \(F9\)$/, /^Copiază$/, /^Copiere$/],
  delete: [/^Marchează pentru ștergere$/, /^Șterge$/],
};

function visibleButtons(root: HTMLElement): HTMLButtonElement[] {
  return Array.from(root.querySelectorAll<HTMLButtonElement>("button")).filter(
    (b) =>
      !b.disabled && b.offsetParent !== null && !b.closest("[data-no-hotkeys]"),
  );
}

/** Primul buton activ și vizibil care corespunde acțiunii (în ordinea priorității etichetelor). */
export function findButton(
  root: HTMLElement,
  action: keyof typeof LABELS,
): HTMLButtonElement | null {
  const buttons = visibleButtons(root);
  for (const re of LABELS[action]) {
    const b = buttons.find((x) => re.test((x.textContent ?? "").trim()));
    if (b) return b;
  }
  return null;
}

function typing(el: Element | null): boolean {
  if (!el) return false;
  const tag = el.tagName;
  return (
    tag === "INPUT" ||
    tag === "TEXTAREA" ||
    tag === "SELECT" ||
    (el as HTMLElement).isContentEditable
  );
}

/** Tratează tasta în fila activă; întoarce true dacă a făcut ceva. */
export function handleHotkey(
  e: KeyboardEvent,
  root: HTMLElement | null,
): boolean {
  if (!root) return false;
  const focus = document.activeElement;
  const click = (b: HTMLButtonElement | null) => {
    if (!b) return false;
    e.preventDefault();
    b.click();
    return true;
  };
  if (
    e.ctrlKey &&
    !e.shiftKey &&
    !e.altKey &&
    (e.key === "s" || e.key === "S")
  ) {
    e.preventDefault(); // nici fără buton nu deschide „Salvare pagină” a browserului
    return click(findButton(root, "save"));
  }
  if (e.ctrlKey && e.key === "Enter")
    return click(findButton(root, "postClose"));
  if (e.key === "Insert" && !typing(focus))
    return click(findButton(root, "insert"));
  if (e.key === "F9") return click(findButton(root, "copy"));
  if (e.key === "Delete" && !typing(focus))
    return click(findButton(root, "delete"));
  // Enter pe un rând cu focus îl tratează lista însăși; aici: F2 oricând, Enter doar fără focus în pagină
  if (
    e.key === "F2" ||
    (e.key === "Enter" && (!focus || focus === document.body))
  ) {
    // deschide rândul selectat din listă (rândul cu focus sau cel marcat „sel”)
    const row =
      (focus?.closest("tr") as HTMLElement | null) ??
      root.querySelector<HTMLElement>("tr.sel");
    if (row && root.contains(row)) {
      e.preventDefault();
      row.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
      return true;
    }
  }
  return false;
}

export { typing as isTyping };
