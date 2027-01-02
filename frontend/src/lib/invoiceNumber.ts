// Numărul facturii se scrie cum e tipărit („EAA1234567”); seria (literele) se păstrează separat pentru registrul TVA.

const SERIES = /^([A-Za-zĂÂÎȘȚăâîșțŞşŢţ]+)[\s\-/№.]*(\d.*)$/;

export function splitNumber(text: string): {
  series: string | null;
  number: string;
} {
  const t = text.trim();
  const m = SERIES.exec(t);
  return m
    ? { series: m[1].toUpperCase(), number: m[2].trim() }
    : { series: null, number: t };
}

export function joinNumber(
  series: string | null | undefined,
  number: string | null | undefined,
): string {
  const n = number ?? "";
  if (!series || !n) return n;
  return n.toUpperCase().startsWith(series.toUpperCase()) ? n : `${series}${n}`;
}

/** Contul după cod; subcontul lipsă din planul organizației („713.5”) cade pe contul sintetic („713”). */
export function accountByCode<T extends { code: string }>(
  accounts: T[],
  code: string | null | undefined,
): T | undefined {
  if (!code) return undefined;
  return (
    accounts.find((a) => a.code === code) ??
    accounts.find((a) => a.code === code.split(".")[0])
  );
}
