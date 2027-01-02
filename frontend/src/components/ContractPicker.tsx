import { useEffect, useState } from "react";
import { api } from "../api/client";
import { day } from "../lib/format";

export interface ContractChoice {
  id: string;
  person_id: string;
  person_name: string;
  number: string | null;
  start_date: string;
  end_date: string | null;
  active: boolean;
  kind: string;
  position: string | null;
  department: string | null;
  projects: string[];
}

/** Unde lucrează: subdiviziunea și proiectul / linia (ex. „Grădinița”, „G-001 · linia 1.2.1”). */
export const whereOf = (c: ContractChoice) =>
  [c.department, ...c.projects].filter(Boolean).join(" · ") || "fără proiect";

export const choiceLabel = (c: ContractChoice) =>
  `${c.person_name} — ${whereOf(c)} — ${c.position ? `${c.position}, ` : ""}${c.kind}, CIM nr. ${c.number ?? "—"} din ${day(c.start_date)}${c.end_date ? ` până la ${day(c.end_date)}` : ""}`;

/** Contractele de muncă din ziua aleasă (`on`): un singur contract al persoanei pe fiecare subdiviziune/proiect. */
export function useContractChoices(orgId: string, on?: string) {
  const [list, setList] = useState<ContractChoice[]>([]);
  useEffect(() => {
    api<ContractChoice[]>(
      `/organizations/${orgId}/contracts/choices${on ? `?on=${on}` : ""}`,
    ).then(setList, () => setList([]));
  }, [orgId, on]);
  return list;
}

/** Alegerea contractului de muncă: întâi cele în vigoare la data aleasă, cu unde lucrează persoana; civilele nu apar. */
export function ContractPicker({
  id,
  list,
  value,
  onChange,
}: {
  id?: string;
  list: ContractChoice[];
  value: string;
  onChange: (id: string) => void;
}) {
  const live = list.filter((c) => c.active);
  const ended = list.filter((c) => !c.active);
  const cur = list.find((c) => c.id === value);
  return (
    <div className="contract-picker">
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">— alegeți persoana și unde lucrează —</option>
        <optgroup label="În vigoare la data aleasă">
          {live.map((c) => (
            <option key={c.id} value={c.id}>
              {c.person_name} — {whereOf(c)}
              {c.kind !== "de bază" ? ` (${c.kind})` : ""}
            </option>
          ))}
        </optgroup>
        {ended.length > 0 && (
          <optgroup label="Încheiate sau neîncepute la data aleasă">
            {ended.map((c) => (
              <option key={c.id} value={c.id}>
                {c.person_name} — {whereOf(c)} (
                {c.end_date
                  ? `încheiat ${day(c.end_date)}`
                  : `din ${day(c.start_date)}`}
                )
              </option>
            ))}
          </optgroup>
        )}
      </select>
      {cur && <div className="muted small">{choiceLabel(cur)}</div>}
    </div>
  );
}
