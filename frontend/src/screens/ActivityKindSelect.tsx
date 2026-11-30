import type { ActivityKind } from "../api/activityKinds";

interface Props {
  id?: string;
  kinds: ActivityKind[];
  value: string;
  onChange: (id: string) => void;
  disabled?: boolean;
  label?: string;
}

/** Alegerea genului de activitate (nomenclatorul din Administrare → Setări). */
export function ActivityKindSelect({ id, kinds, value, onChange, disabled, label }: Props) {
  return (
    <select id={id} aria-label={label} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
      <option value="">— nespecificat —</option>
      {kinds.map((k) => (
        <option key={k.id} value={k.id}>
          {k.name}
        </option>
      ))}
    </select>
  );
}
