import { useCallback, useEffect, useMemo, useState } from "react";
import { api, apiDownload } from "../../api/client";
import { monthPeriod } from "../../api/payroll";
import type { TaxReport } from "../../api/types";
import { useAction } from "../../lib/useAction";
import { useProfile } from "../../shell/profile";
import { groupReports, searchReports, type ReportEntry, type ReportPeriod } from "../../shell/reportsCatalog";
import { POSTING_ROLES, can, tabForLink, useShell, type Tab } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

interface LastExport {
  code: string;
  generated_at: string | null;
  period: string | null;
  format: string | null;
}

interface Period {
  year: number;
  month: number;
  quarter: number;
}

const pad = (n: number) => String(n).padStart(2, "0");

function defaultPeriod(kind: ReportPeriod): Period {
  const [y, m] = monthPeriod().split("-").map(Number); // luna precedentă
  if (kind === "year") return { year: new Date().getFullYear() - 1, month: 1, quarter: 1 };
  const d = new Date(new Date().getFullYear(), new Date().getMonth() - 3, 1);
  return { year: kind === "quarter" ? d.getFullYear() : y, month: m, quarter: Math.floor(d.getMonth() / 3) + 1 };
}

/** prima zi a perioadei, pentru raportul salvat (ONG17: anul, 5-CON: trimestrul) */
function periodStart(code: string, p: Period): string {
  return code === "ONG17" ? `${p.year}-01-01` : `${p.year}-${pad((p.quarter - 1) * 3 + 1)}-01`;
}

function stamp(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso.endsWith("Z") || /[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleString("ro-RO", { dateStyle: "short", timeStyle: "short" });
}

/** Pagina „Rapoarte”: toate rapoartele reglementate și financiare, pe grupuri, cu căutare după nume sau cod. */
export function ReportsScreen() {
  const { orgId, role, openTab } = useShell();
  const profile = useProfile();
  const [query, setQuery] = useState("");
  const [last, setLast] = useState<Record<string, LastExport>>({});
  const [periods, setPeriods] = useState<Record<string, Period>>({});
  const { busy, error, info, run } = useAction();

  const loadLast = useCallback(
    () =>
      api<LastExport[]>(`/organizations/${orgId}/reports/last-exports`)
        .then((rows) => setLast(Object.fromEntries(rows.map((r) => [r.code, r]))))
        .catch(() => setLast({})),
    [orgId],
  );
  useEffect(() => {
    loadLast();
  }, [loadLast]);

  const found = useMemo(() => searchReports(query).filter((r) => profile.screenVisible(r.link)), [query, profile]);
  const groups = useMemo(() => groupReports(found), [found]);
  const canExport = can(role, POSTING_ROLES);

  const periodOf = (r: ReportEntry): Period => periods[r.code] ?? defaultPeriod(r.period);
  const setPeriod = (r: ReportEntry, patch: Partial<Period>) => setPeriods((p) => ({ ...p, [r.code]: { ...periodOf(r), ...patch } }));

  const open = (r: ReportEntry) => {
    const p = periodOf(r);
    const tab: Tab =
      r.xml === "tax-report"
        ? (() => {
            const kind = r.code === "ONG17" ? "ong17" : "con5";
            const from = periodStart(r.code, p);
            return { id: `${kind}:${from}`, title: `${r.code} ${r.code === "ONG17" ? p.year : `trim. ${p.quarter} ${p.year}`}`, kind, params: { periodFrom: from } };
          })()
        : tabForLink(r.link, "rapoarte");
    openTab(tab);
  };

  const downloadXml = (r: ReportEntry) =>
    run(async () => {
      const p = periodOf(r);
      const base = `/organizations/${orgId}/reports`;
      if (r.xml === "ipc21") await apiDownload(`${base}/ipc21/${p.year}/${p.month}/xml`, `IPC21_${p.year}_${pad(p.month)}.xml`);
      else if (r.xml === "irm19") await apiDownload(`${base}/irm19/${p.year}/${p.month}/xml`, `IRM19_${p.year}_${pad(p.month)}.xml`);
      else if (r.xml === "rsf2") await apiDownload(`${base}/rsf2.xml?year=${p.year}`, `rsf2_${p.year}.xml`);
      else if (r.xml === "tva12") await apiDownload(`${base}/tva12.xml?year=${p.year}&month=${p.month}`, `tva12_${p.year}-${pad(p.month)}.xml`);
      else if (r.xml === "tax-report") {
        const report = await api<TaxReport>(`${base}/tax-reports`, { method: "POST", body: { code: r.code, period_from: periodStart(r.code, p) } });
        await apiDownload(`${base}/tax-reports/${report.id}/export.xml`, `${r.code}_${report.period_from}.xml`);
      }
      await loadLast();
      return `${r.code}: fișierul XML a fost generat`;
    });

  const lastLine = (r: ReportEntry) => {
    if (!r.lastCode) return null;
    const l = last[r.lastCode];
    return l ? `Ultima generare: ${stamp(l.generated_at)}${l.period ? ` · perioada ${l.period}` : ""}` : "Încă negenerat";
  };

  return (
    <>
      <h1>Rapoarte</h1>
      <Messages error={error} info={info} />
      <div className="bar">
        <input
          type="search"
          className="reports-search"
          placeholder="Căutare după nume sau cod (ex. IPC, bilanț, TVA)"
          aria-label="Căutare rapoarte"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          autoFocus
        />
        <span className="muted">{found.length} rapoarte</span>
      </div>
      {found.length === 0 && <p className="muted">Niciun raport nu se potrivește cu „{query}”.</p>}
      {groups
        .filter((g) => g.reports.length > 0 || (!query && g.group.empty))
        .map(({ group, reports }) => (
          <section key={group.id} aria-label={group.title}>
            <h2>{group.title}</h2>
            {reports.length === 0 && <p className="muted">{group.empty}</p>}
            <div className="report-cards">
              {reports.map((r) => {
                const p = periodOf(r);
                const id = `${group.id}-${r.code}`;
                return (
                  <article key={r.code} className="card report-card" data-code={r.code}>
                    <h3>
                      <button className="link" onClick={() => open(r)}>
                        {r.title}
                      </button>
                    </h3>
                    <p className="muted">{r.description}</p>
                    {r.period !== "none" && (
                      <div className="report-period">
                        <label htmlFor={`${id}-y`}>{r.period === "year" ? "Anul" : "Perioada"}</label>
                        <input
                          id={`${id}-y`}
                          type="number"
                          min={2000}
                          max={2100}
                          value={p.year}
                          aria-label={`Anul pentru ${r.code}`}
                          onChange={(e) => setPeriod(r, { year: Number(e.target.value) })}
                        />
                        {r.period === "month" && (
                          <select value={p.month} aria-label={`Luna pentru ${r.code}`} onChange={(e) => setPeriod(r, { month: Number(e.target.value) })}>
                            {Array.from({ length: 12 }, (_, i) => (
                              <option key={i} value={i + 1}>
                                {pad(i + 1)}
                              </option>
                            ))}
                          </select>
                        )}
                        {r.period === "quarter" && (
                          <select value={p.quarter} aria-label={`Trimestrul pentru ${r.code}`} onChange={(e) => setPeriod(r, { quarter: Number(e.target.value) })}>
                            {[1, 2, 3, 4].map((q) => (
                              <option key={q} value={q}>
                                trim. {q}
                              </option>
                            ))}
                          </select>
                        )}
                      </div>
                    )}
                    {lastLine(r) && <p className="report-last">{lastLine(r)}</p>}
                    <div className="bar">
                      <button className="b" onClick={() => open(r)}>
                        Deschide
                      </button>
                      {r.xml && (
                        <button
                          className="b primary"
                          disabled={busy || (r.xml !== "rsf2" && !canExport)}
                          title={r.xml !== "rsf2" && !canExport ? "Rolul dumneavoastră nu permite generarea" : undefined}
                          onClick={() => downloadXml(r)}
                        >
                          {r.xml === "tax-report" ? "Generează XML" : "Descarcă XML"}
                        </button>
                      )}
                    </div>
                  </article>
                );
              })}
            </div>
          </section>
        ))}
    </>
  );
}
