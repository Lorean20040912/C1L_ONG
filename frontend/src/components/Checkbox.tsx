import type { InputHTMLAttributes, ReactNode } from "react";

interface Props extends Omit<InputHTMLAttributes<HTMLInputElement>, "type"> {
  /** Textul de lângă bifă (pe același rând); fără text, bifa stă singură (în tabele, cu `aria-label`). */
  label?: ReactNode;
}

/** Bifa comună: bifa lângă text, pe un rând, cu spațiere uniformă (stilul `.check` din styles.css). */
export function Checkbox({ label, className, ...rest }: Props) {
  return (
    <label className={`check${className ? ` ${className}` : ""}${rest.disabled ? " disabled" : ""}`}>
      <input type="checkbox" {...rest} />
      {label !== undefined && <span>{label}</span>}
    </label>
  );
}

/** Grup de bife în grilă (mai multe coloane pe ecran lat, una pe telefon). */
export function CheckboxGroup({ children }: { children: ReactNode }) {
  return <div className="check-group">{children}</div>;
}
