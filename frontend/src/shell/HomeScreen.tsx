import { useEffect, useState } from "react";
import { api } from "../api/client";
import {
  ENTITY_LABELS,
  type BudgetLineExecution,
  type OrganizationBrief,
} from "../api/types";
import { onDocumentsChanged } from "../lib/events";
import { day } from "../lib/format";
import { Meter, percent } from "../screens/BudgetExecution";
import { countOpen, stars, usage } from "./menuPrefs";
import { useProfile } from "./profile";
import { SECTIONS } from "./sections";
import { FiscalNews } from "./FiscalNews";
import { MySalary } from "./MySalary";
import { SCREEN_LINKS, can, tabForLink, useShell, type Tab } from "./tabs";

/** Ce face zilnic un contabil, până când stelele și ecranele deschise des iau locul lor. */
const DEFAULT_QUICK = [
  "Bancă: încasări și plăți",
  "Facturi de vânzare",
  "Facturi de cumpărare",
  "Plăți numerar",
  "Registru-jurnal (partidă simplă)",
  "Calcul salariu",
  "Închiderea lunii",
];

/** Un termen din „Sarcinile contabilului” (rapoarte, plăți, sarcini). */
interface Due {
  key: string;
  code: string;
  title: string;
  period_from: string;
  period_to: string;
  due_date: string;
  status: "done" | "overdue" | "due_soon" | "upcoming";
  status_label: string;
  days_left: number;
  link: string | null;
}

const STATUS_CLASS: Record<Due["status"], string> = {
  overdue: "late",
  due_soon: "soon",
  done: "ok",
  upcoming: "muted",
};

function periodLabel(i: Due): string {
  const [y, m] = i.period_from.split("-").map(Number);
  const [y2, m2] = i.period_to.split("-").map(Number);
  const months = (y2 - y) * 12 + m2 - m + 1;
  if (months >= 12) return `anul ${y}`;
  if (months === 3) return `trim. ${Math.floor((m - 1) / 3) + 1} ${y}`;
  return `${String(m).padStart(2, "0")}.${y}`;
}

function dueTab(i: Due): Tab | null {
  if (i.code === "ONG17" || i.code === "5-CON") {
    const kind = i.code === "ONG17" ? "ong17" : "con5";
    return {
      id: `${kind}:${i.period_from}`,
      title: `${i.code} ${periodLabel(i)}`,
      kind,
      params: { periodFrom: i.period_from },
    };
  }
  return i.link ? tabForLink(i.link, "calendar") : null;
}

function iso(d: Date): string {
  return d.toISOString().slice(0, 10);
}

interface GrantSummary {
  code: string;
  planned: number;
  spent: number;
  overLines: string[];
}

function summarize(rows: BudgetLineExecution[]): GrantSummary[] {
  const map = new Map<string, GrantSummary>();
  for (const r of rows) {
    const g = map.get(r.grant_id) ?? {
      code: r.grant_code,
      planned: 0,
      spent: 0,
      overLines: [],
    };
    g.planned += Number(r.planned);
    g.spent += Number(r.spent);
    if (Number(r.over) > 0) g.overLines.push(`${r.code} ${r.name}`);
    map.set(r.grant_id, g);
  }
  return [...map.values()];
}

export function HomeScreen({ org }: { org: OrganizationBrief | undefined }) {
  const { orgId, openTab, role } = useShell();
  const profile = useProfile();
  const used = usage();
  const quick = [
    ...new Set([
      ...stars(),
      ...Object.entries(used)
        .sort((a, b) => b[1] - a[1])
        .map(([t]) => t)
        .slice(0, 6),
      ...DEFAULT_QUICK,
    ]),
  ]
    .filter(
      (t) =>
        SCREEN_LINKS[t] &&
        profile.screenVisible(t) &&
        // ecranul trebuie să fie într-o secțiune vizibilă a meniului (ÎI fără salarii nu vede „Calcul salariu”)
        SECTIONS.some(
          (sec) =>
            profile.sectionVisible(sec.id) &&
            [
              ...(sec.top ?? []),
              ...Object.values(sec.groups ?? {}).flat(),
            ].includes(t),
        ),
    )
    .slice(0, 8);
  const go = (t: string) => {
    countOpen(t);
    openTab(tabForLink(t));
  };
  const [budgets, setBudgets] = useState<GrantSummary[] | null>(null);
  const [calendar, setCalendar] = useState<Due[] | null>(null);
  const today = new Date().toLocaleDateString("ro-RO", {
    weekday: "long",
    day: "numeric",
    month: "long",
  });

  useEffect(() => {
    const load = () =>
      api<BudgetLineExecution[]>(`/organizations/${orgId}/budget-execution`)
        .then((rows) => setBudgets(summarize(rows)))
        .catch(() => setBudgets([]));
    load();
    return onDocumentsChanged("invoices", load);
  }, [orgId]);

  useEffect(() => {
    // restanțele din ultimele 2 luni și termenele următoarelor ~3 luni (UNIF25, ONG17 la 25 martie)
    const now = Date.now();
    const from = iso(new Date(now - 60 * 86400000));
    const to = iso(new Date(now + 100 * 86400000));
    api<Due[]>(
      `/organizations/${orgId}/accountant/obligations?date_from=${from}&date_to=${to}`,
    )
      .then((rows) => setCalendar(rows.filter((r) => r.status !== "done")))
      .catch(() => setCalendar([]));
  }, [orgId]);

  // facturile care cer atenție: de verificat / neînregistrate / neachitate
  const [todo, setTodo] = useState<
    { side: "purchase" | "sales"; state: string; label: string; n: number }[]
  >([]);
  useEffect(() => {
    const want: Record<string, string[]> = {
      purchase: ["draft", "unposted"],
      sales: ["unposted", "unpaid"],
    };
    const words: Record<string, string> = {
      "purchase:draft": "facturi de cumpărare de verificat",
      "purchase:unposted": "facturi de cumpărare neînregistrate",
      "sales:unposted": "facturi de vânzare neînregistrate",
      "sales:unpaid": "facturi de vânzare neachitate",
    };
    Promise.all(
      (["purchase", "sales"] as const).map((side) =>
        api<{ counts: Record<string, number> }>(
          `/organizations/${orgId}/invoice-hub?side=${side}`,
        )
          .then((r) =>
            want[side]
              .filter((st) => r.counts[st])
              .map((st) => ({
                side,
                state: st,
                label: words[`${side}:${st}`],
                n: r.counts[st],
              })),
          )
          .catch(() => []),
      ),
    ).then((x) => setTodo(x.flat()));
  }, [orgId]);
  const openHub = (side: "purchase" | "sales", state: string) =>
    openTab({
      id: `${side}-hub`,
      title:
        side === "purchase" ? "Facturi de cumpărare" : "Facturi de vânzare",
      kind: side === "purchase" ? "purchase-hub" : "sales-hub",
      params: { state },
    });

  const openBudget = () =>
    openTab({ id: "budget", title: "Execuția bugetului", kind: "budget" });

  return (
    <>
      <h1>Pagina inițială</h1>
      <MySalary />
      <div className="cols">
        <div>
          <h2>Astăzi: {today}</h2>
          {org && (
            <div className="card">
              <b>{org.name}</b>
              <div className="muted">
                IDNO {org.idno} · {ENTITY_LABELS[org.entity_type]} ·{" "}
                {org.accounting_method === "double_entry"
                  ? "partidă dublă"
                  : "partidă simplă"}
              </div>
            </div>
          )}
          <h2>Lucrez des cu</h2>
          <div className="quick">
            {quick.map((t) => (
              <button key={t} className="b" onClick={() => go(t)}>
                {t}
              </button>
            ))}
          </div>
          {todo.length > 0 && (
            <>
              <h2>De făcut cu facturile</h2>
              <div className="todo-tiles">
                {todo.map((t) => (
                  <button
                    key={t.side + t.state}
                    className={`todo-tile st-${t.state}`}
                    onClick={() => openHub(t.side, t.state)}
                  >
                    <b>{t.n}</b> {t.label} →
                  </button>
                ))}
              </div>
            </>
          )}
          <h2>Termene</h2>
          {calendar?.length === 0 && (
            <p className="muted">Nu sunt termene în următoarele 3 luni.</p>
          )}
          {calendar && calendar.length > 0 && (
            <table className="grid">
              <thead>
                <tr>
                  <th>Termen</th>
                  <th>Ce</th>
                  <th>Perioada</th>
                  <th>Statut</th>
                </tr>
              </thead>
              <tbody>
                {calendar.slice(0, 8).map((i) => {
                  const tab = dueTab(i);
                  return (
                    <tr key={i.key}>
                      <td>{day(i.due_date)}</td>
                      <td>
                        {tab ? (
                          <button
                            className="link"
                            title={i.title}
                            onClick={() => openTab(tab)}
                          >
                            {i.title}
                          </button>
                        ) : (
                          i.title
                        )}
                      </td>
                      <td>{periodLabel(i)}</td>
                      <td className={STATUS_CLASS[i.status]}>
                        {i.status_label}
                        {i.status === "overdue"
                          ? ` (${-i.days_left} zile)`
                          : i.status === "due_soon"
                            ? ` (${i.days_left} zile)`
                            : ""}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
          {calendar && calendar.length > 8 && (
            <button
              className="link"
              onClick={() => openTab(tabForLink("Sarcinile contabilului"))}
            >
              Toate termenele ({calendar.length})
            </button>
          )}
        </div>
        <div>
          <FiscalNews
            orgId={orgId}
            canAccept={can(role, ["admin", "chief_accountant"])}
          />
          {budgets && budgets.length > 0 && (
            <div>
              <h2>Execuția bugetelor</h2>
              {budgets?.map((g) => {
                const p = percent(g.spent, g.planned);
                return (
                  <div className="card" key={g.code}>
                    <button className="link" onClick={openBudget}>
                      {g.code}
                    </button>{" "}
                    — {p}%
                    <Meter value={p} />
                    {g.overLines.length > 0 && (
                      <div className="late small">
                        Depășire pe linia {g.overLines.join(", ")}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </>
  );
}
