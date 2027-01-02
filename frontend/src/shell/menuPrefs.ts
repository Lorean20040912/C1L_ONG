// Preferințele meniului, pe calculator: stelele (favorite) și de câte ori s-a deschis fiecare ecran.

const STARS = "contahub.menu.stars";
const USAGE = "contahub.menu.usage";

function read<T>(key: string, fallback: T): T {
  try {
    const v = JSON.parse(localStorage.getItem(key) ?? "null");
    return v ?? fallback;
  } catch {
    return fallback;
  }
}

function write(key: string, v: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(v));
  } catch {
    // fără stocare locală meniul rămâne în ordinea implicită
  }
}

export function stars(): string[] {
  const v = read<unknown>(STARS, []);
  return Array.isArray(v)
    ? v.filter((x): x is string => typeof x === "string")
    : [];
}

export function toggleStar(title: string): string[] {
  const s = stars();
  const next = s.includes(title) ? s.filter((x) => x !== title) : [...s, title];
  write(STARS, next);
  return next;
}

export function usage(): Record<string, number> {
  const v = read<unknown>(USAGE, {});
  return v && typeof v === "object" ? (v as Record<string, number>) : {};
}

export function countOpen(title: string) {
  const u = usage();
  u[title] = (u[title] ?? 0) + 1;
  write(USAGE, u);
}
