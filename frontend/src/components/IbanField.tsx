import { ibanInfo } from "../lib/iban";

/** Câmpul IBAN: banca se recunoaște din IBAN pe loc; o greșeală se vede înainte de salvare. */
export function IbanField({ id, value, onChange, placeholder }: { id: string; value: string; onChange: (v: string) => void; placeholder?: string }) {
  const info = ibanInfo(value);
  const typed = info.iban.length > 0;
  const status = !typed
    ? null
    : info.error
      ? info.iban.length < 24 && !info.error.includes("control")
        ? { cls: "muted", text: `${info.iban.length}/24 caractere${info.bankName ? ` · ${info.bankName}` : ""}` }
        : { cls: "bad", text: info.error }
      : { cls: "ok", text: `✓ ${info.bankName ?? "IBAN corect"}${info.bic ? ` · ${info.bic}` : ""}` };
  return (
    <span className="iban-field">
      <input
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value.toUpperCase())}
        placeholder={placeholder ?? "MD24 AG00 0000 0225 1234 5678"}
        spellCheck={false}
        autoComplete="off"
        style={{ fontFamily: "monospace" }}
      />
      {status && <small className={`iban-status ${status.cls}`}>{status.text}</small>}
    </span>
  );
}
