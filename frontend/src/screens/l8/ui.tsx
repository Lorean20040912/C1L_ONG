import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api } from "../../api/client";
import { useShell } from "../../shell/tabs";

/** Taburi interioare ale unui ecran (ghid 1C: file / semne de carte). */
export function Tabs({ tabs, active, onChange }: { tabs: [string, string][]; active: string; onChange: (k: string) => void }) {
  return (
    <div className="tabs" role="tablist" style={{ marginBottom: 8 }}>
      {tabs.map(([k, label]) => (
        <button key={k} role="tab" aria-selected={active === k} className={`tab${active === k ? " active" : ""}`} onClick={() => onChange(k)}>
          {label}
        </button>
      ))}
    </div>
  );
}

/** Încarcă o resursă a organizației curente; `reload` o reîncarcă după o acțiune. */
export function useOrgApi<T>(path: string | null, deps: unknown[] = []) {
  const { orgId } = useShell();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(async () => {
    if (path === null) return;
    try {
      setData(await api<T>(`/organizations/${orgId}${path}`));
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orgId, path, ...deps]);
  useEffect(() => {
    reload();
  }, [reload]);
  return { data, error, reload, orgId };
}

/** Filtru rapid pe liste: câmp de text care ține evidența valorii și potrivește rândurile. */
export function useListFilter<T>(rows: T[] | null, text: (r: T) => string) {
  const [q, setQ] = useState("");
  const needle = q.trim().toLowerCase();
  const filtered = (rows ?? []).filter((r) => !needle || text(r).toLowerCase().includes(needle));
  const input = <input className="filter" placeholder="Filtru…" aria-label="Filtru listă" value={q} onChange={(e) => setQ(e.target.value)} style={{ minWidth: 200 }} />;
  return { filtered, input, q, setQ };
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="field">
      <label>{label}</label>
      {children}
    </div>
  );
}

export const fmtDateTime = (v: string | null | undefined) => (v ? new Date(v.endsWith("Z") ? v : v + "Z").toLocaleString("ro-RO") : "—");
