import { downloadFile } from "../api/client";

/** Un document cu formele lui, grupate: „Stat de plată: Tipar · Word · Excel”. Word/Excel se descarcă de pe server. */
export function DocActions(props: {
  label: string;
  hint?: string;
  disabled?: boolean;
  /** de ce sunt dezactivate (apare la trecerea cu mouse-ul) */
  disabledHint?: string;
  onPrint?: () => void;
  word?: string;
  excel?: string;
  /** numele fișierului fără extensie, dacă serverul nu-l dă */
  file: string;
  run: (action: () => Promise<void | string>) => unknown;
}) {
  const { label, hint, disabled, disabledHint, onPrint, word, excel, file, run } = props;
  const why = disabled ? disabledHint : undefined;
  const get = (path: string, ext: string) => run(async () => void (await downloadFile(path, `${file}.${ext}`)));
  return (
    <span className="doc-actions" title={why ?? hint}>
      <span className="doc-label">{label}</span>
      {onPrint && (
        <button type="button" className="b" disabled={disabled} title={why ?? "Deschide formularul pentru tipar"} onClick={onPrint}>
          Tipar
        </button>
      )}
      {word && (
        <button type="button" className="b" disabled={disabled} title={why ?? `${label} în Word (.docx), de modificat înainte de semnare`} onClick={() => get(word, "docx")}>
          Word
        </button>
      )}
      {excel && (
        <button type="button" className="b" disabled={disabled} title={why ?? `${label} în Excel (.xlsx), cu totaluri prin formule`} onClick={() => get(excel, "xlsx")}>
          Excel
        </button>
      )}
    </span>
  );
}
