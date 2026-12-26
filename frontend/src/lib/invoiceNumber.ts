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
