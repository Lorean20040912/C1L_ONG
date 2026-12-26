import { isoDay, monthsAgo } from "../screens/hub/EfacturaModal";

export interface Period {
  id: string;
  from: string;
  to: string;
}

const PRESETS: {
  id: string;
  label: string;
  from: () => string;
  to?: () => string;
}[] = [
  {
    id: "m1",
    label: "Luna aceasta",
    from: () => isoDay(new Date()).slice(0, 8) + "01",
  },
  {
    id: "prev",
    label: "Luna trecută",
    from: () => {
      const d = new Date();
      return isoDay(new Date(d.getFullYear(), d.getMonth() - 1, 1));
    },
    to: () => {
      const d = new Date();
      return isoDay(new Date(d.getFullYear(), d.getMonth(), 0));
    },
  },
  { id: "m3", label: "3 luni", from: () => monthsAgo(3) },
  { id: "m12", label: "12 luni", from: () => monthsAgo(12) },
  { id: "all", label: "Toate", from: () => "" },
];

export function period(id: string): Period {
  const p = PRESETS.find((x) => x.id === id) ?? PRESETS[0];
  return { id: p.id, from: p.from(), to: p.to?.() ?? "" };
}

/** Perioada listei: butoanele obișnuite și „Alt interval” cu „de la … până la …”, ales de mână. */
export function PeriodPicker({
  value,
  onChange,
}: {
  value: Period;
  onChange: (p: Period) => void;
}) {
  const custom = value.id === "custom";
  return (
    <div className="period-picker">
      <div className="chips small" aria-label="Perioada">
        {PRESETS.map((p) => (
          <button
            key={p.id}
            className={value.id === p.id ? "on" : ""}
            onClick={() => onChange(period(p.id))}
          >
            {p.label}
          </button>
        ))}
        <button
          className={custom ? "on" : ""}
          onClick={() =>
            onChange({
              id: "custom",
              from: value.from || isoDay(new Date()).slice(0, 8) + "01",
              to: value.to || isoDay(new Date()),
            })
          }
        >
          📅 Alt interval
        </button>
      </div>
      {custom && (
        <div className="period-range">
          <label>
            de la{" "}
            <input
              type="date"
              value={value.from}
              onChange={(e) => onChange({ ...value, from: e.target.value })}
            />
          </label>
          <label>
            până la{" "}
            <input
              type="date"
              value={value.to}
              min={value.from || undefined}
              onChange={(e) => onChange({ ...value, to: e.target.value })}
            />
          </label>
        </div>
      )}
    </div>
  );
}
