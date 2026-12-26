/** IBAN: verificare (mod 97) și banca din Moldova după codul de la pozițiile 5–6 — la fel ca app/core/iban.py. */

export const MD_BANKS: Record<string, [string, string]> = {
  AG: ["BC „Moldova Agroindbank” SA (maib)", "AGRNMD2X"],
  ML: ["BC „Moldindconbank” SA", "MOLDMD2X"],
  VI: ["BC „Victoriabank” SA", "VICBMD2X"],
  MO: ["OTP Bank SA", "MOBBMD22"],
  EX: ["BC „Eximbank” SA", "EXMMMD22"],
  FT: ["BC „FinComBank” SA", "FTMDMD2X"],
  PR: ["BC „ProCredit Bank” SA", "PRCBMD22"],
  EN: ["BC „Energbank” SA", "ENEGMD22"],
  RN: ["BCR Chișinău SA", "RNCBMD2X"],
  TR: ["Ministerul Finanțelor — Trezoreria de Stat", "TREZMD2X"],
};
const LENGTHS: Record<string, number> = { MD: 24, RO: 24, UA: 29, DE: 22, GB: 22, FR: 27, IT: 27, PL: 28, BG: 22, AT: 20 };

export const normalizeIban = (v: string) => v.replace(/\s+/g, "").toUpperCase();
export const prettyIban = (v: string) => normalizeIban(v).replace(/(.{4})/g, "$1 ").trim();

function mod97(iban: string): number {
  const s = (iban.slice(4) + iban.slice(0, 4)).replace(/[A-Z]/g, (c) => String(c.charCodeAt(0) - 55));
  let r = 0;
  for (let i = 0; i < s.length; i += 7) r = Number(String(r) + s.slice(i, i + 7)) % 97;
  return r;
}

export function ibanError(value: string): string | null {
  const iban = normalizeIban(value);
  if (!iban) return "Introduceți IBAN-ul";
  if (!/^[A-Z]{2}\d{2}[A-Z0-9]+$/.test(iban)) return "IBAN-ul începe cu 2 litere (țara) și 2 cifre, apoi doar litere și cifre";
  const need = LENGTHS[iban.slice(0, 2)];
  if (need && iban.length !== need) return `IBAN-ul ${iban.slice(0, 2)} are ${need} de caractere (acum ${iban.length})`;
  if (iban.length < 15 || iban.length > 34) return "IBAN-ul are între 15 și 34 de caractere";
  if (iban.startsWith("MD") && !/^[A-Z]{2}$/.test(iban.slice(4, 6))) return "După cifrele de control urmează codul băncii (2 litere)";
  if (mod97(iban) !== 1) return "Cifrele de control nu se potrivesc — verificați IBAN-ul";
  return null;
}

export interface IbanInfo {
  iban: string;
  error: string | null;
  bankName: string | null;
  bic: string | null;
  treasury: boolean;
}

export function ibanInfo(value: string): IbanInfo {
  const iban = normalizeIban(value);
  const code = iban.startsWith("MD") ? iban.slice(4, 6) : "";
  const bank = MD_BANKS[code];
  return { iban, error: ibanError(iban), bankName: bank?.[0] ?? null, bic: bank?.[1] ?? null, treasury: code === "TR" };
}

/** Pentru ce plată e contul beneficiarului — ordinul cumulat ia singur IBAN-ul potrivit. */
export const TAX_KIND_LABELS: Record<string, string> = {
  income_tax: "Impozit pe venit",
  cnas: "Contribuții CNAS",
  cnam: "Prime CNAM",
  net_salary: "Salarii (card)",
};

export interface CpBankAccount {
  id: string;
  iban: string;
  bank_name: string | null;
  currency: string;
  is_main: boolean;
  is_active?: boolean;
  purpose: string | null;
  tax_kind: string | null;
}

/** Eticheta contului în liste: IBAN · destinația / banca. */
export const cpAccountLabel = (b: CpBankAccount) =>
  [prettyIban(b.iban), b.purpose || (b.tax_kind ? TAX_KIND_LABELS[b.tax_kind] : null), b.bank_name, b.currency !== "MDL" ? b.currency : null, b.is_main ? "principal" : null]
    .filter(Boolean)
    .join(" · ");
