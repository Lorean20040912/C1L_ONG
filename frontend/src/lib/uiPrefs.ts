// Aspectul interfeței ales de utilizator (direct sau prin asistent): culoarea, literele, densitatea, butoanele, tema.
import { api } from "../api/client";

export interface UiPrefs {
  accent?: string;
  font_size?: "mic" | "normal" | "mare" | "foarte mare";
  density?: "compact" | "normal" | "aerisit";
  buttons?: "stânga" | "dreapta" | "centru";
  theme?: "luminos" | "întunecat";
}

const FONT: Record<string, string> = {
  mic: "13px",
  normal: "14px",
  mare: "16px",
  "foarte mare": "18px",
};
const VARS = [
  "--btn",
  "--btn-h",
  "--btn-border",
  "--top",
  "--side",
  "--side-hover",
  "--side-active",
  "--sel",
  "--fs",
];

function mix(hex: string, other: number, t: number): string {
  const n = parseInt(hex.slice(1), 16);
  const ch = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map((c) =>
    Math.round(c + (other - c) * t),
  );
  return "#" + ch.map((c) => c.toString(16).padStart(2, "0")).join("");
}

/** Aplică preferințele pe <html>: variabile CSS și clase; `{}` = aspectul implicit. */
export function applyUi(p: UiPrefs | null | undefined): void {
  const root = document.documentElement;
  VARS.forEach((v) => root.style.removeProperty(v));
  root.classList.remove(
    "ui-compact",
    "ui-airy",
    "ui-btn-right",
    "ui-btn-center",
    "ui-dark",
  );
  if (!p) return;
  if (p.accent && /^#[0-9a-f]{6}$/i.test(p.accent)) {
    const a = p.accent;
    root.style.setProperty("--btn", a);
    root.style.setProperty("--btn-h", mix(a, 0, 0.12));
    root.style.setProperty("--btn-border", mix(a, 0, 0.2));
    root.style.setProperty("--top", mix(a, 255, 0.55));
    root.style.setProperty("--side", mix(a, 255, 0.85));
    root.style.setProperty("--side-hover", mix(a, 255, 0.7));
    root.style.setProperty("--side-active", mix(a, 255, 0.55));
    root.style.setProperty("--sel", mix(a, 255, 0.75));
    // textul pe butoanele principale: alb pe culori închise
    const n = parseInt(a.slice(1), 16);
    const lum =
      0.299 * ((n >> 16) & 255) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255);
    root.style.setProperty("--btn-text", lum < 150 ? "#fff" : "#222");
  } else root.style.removeProperty("--btn-text");
  if (p.font_size && FONT[p.font_size])
    root.style.setProperty("--fs", FONT[p.font_size]);
  if (p.density === "compact") root.classList.add("ui-compact");
  if (p.density === "aerisit") root.classList.add("ui-airy");
  if (p.buttons === "dreapta") root.classList.add("ui-btn-right");
  if (p.buttons === "centru") root.classList.add("ui-btn-center");
  if (p.theme === "întunecat") root.classList.add("ui-dark");
}

/** Citește preferințele utilizatorului pentru organizația curentă și le aplică. */
export async function loadUi(orgId: string): Promise<void> {
  if (!orgId) return;
  try {
    const prefs = await api<{ scope: string; key: string; value: unknown }[]>(
      `/organizations/${orgId}/prefs?scope=general`,
    );
    applyUi((prefs.find((p) => p.key === "ui")?.value as UiPrefs) ?? null);
  } catch {
    applyUi(null);
  }
}
