import { useCallback, useEffect, useRef, useState } from "react";
import { api, downloadFile } from "../../api/client";
import type { GroupedPayment } from "../../api/payroll";
import { useAction } from "../../lib/useAction";
import { day, money } from "../../lib/format";
import { POSTING_ROLES, can, tabForLink, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

interface Step {
  key: string;
  title: string;
  done: boolean;
  detail: string;
  late?: boolean;
  link: string | null;
}
interface PayKind {
  tax_kind: string;
  label: string;
  due: string;
  ordered: string;
  left: string;
}
interface Flow {
  year: number;
  month: number;
  employees: number;
  calculated: boolean;
  totals: Record<string, string>;
  payments: PayKind[];
  ipc21_deadline: string;
  steps: Step[];
  from_1c?: boolean;
}
interface Account {
  id: string;
  label: string;
  currency: string;
  balance: string;
}

const MONTHS = [
  "ian",
  "feb",
  "mar",
  "apr",
  "mai",
  "iun",
  "iul",
  "aug",
  "sep",
  "oct",
  "noi",
  "dec",
];
const today = () => new Date().toISOString().slice(0, 10);

/** Salariile lunii pas cu pas: contracte → pontaj → calcul → plăți (net, impozit, CNAS, CNAM) → IPC21. */
export function SalaryMonthScreen() {
  const { orgId, role, openTab } = useShell();
  const prev = new Date(new Date().getFullYear(), new Date().getMonth() - 1, 1);
  const [ym, setYm] = useState<[number, number]>([
    prev.getFullYear(),
    prev.getMonth() + 1,
  ]);
  const [flow, setFlow] = useState<Flow | null>(null);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [bank, setBank] = useState("");
  const [date, setDate] = useState(today());
  // sursa banilor: totul, doar un grant (contul lui) sau activitatea proprie (subdiviziunea economică)
  const [source, setSource] = useState("");
  const [grants, setGrants] = useState<{ id: string; code: string }[]>([]);
  const [salaryIban, setSalaryIban] = useState("");
  const { busy, error, info, run } = useAction();
  const allowed = can(role, POSTING_ROLES);
  const [y, m] = ym;
  const url = `/organizations/${orgId}/payroll-month/${y}/${m}`;

  // ordinele salariului net pe contul de tranzit (nu cele către prestatori): din ele — lista pentru proiectul salarial
  const [cardOrders, setCardOrders] = useState<GroupedPayment[]>([]);
  const loadCards = useCallback(
    () =>
      api<GroupedPayment[]>(
        `/organizations/${orgId}/payroll/${y}/${m}/grouped-payments`,
      )
        .then((r) =>
          setCardOrders(
            r.filter(
              (g) =>
                g.tax_kind === "net_salary" &&
                !g.lines.every((l) => l.person_name === g.beneficiary_name),
            ),
          ),
        )
        .catch(() => setCardOrders([])),
    [orgId, y, m],
  );
  const load = useCallback(
    () =>
      run(async () => {
        setFlow(await api<Flow>(url));
        void loadCards();
      }),
    [url, run, loadCards],
  );
  const salaryFile = (g: GroupedPayment, fmt: string) =>
    run(async () => {
      await downloadFile(
        `${url}/salary-file/${g.document_id}?fmt=${fmt}`,
        `salarii_${g.doc_number ?? ""}.${fmt}`,
      );
      return "Fișierul s-a descărcat: în MAIB → Cerere plată salarii → Import din fișier.";
    });
  useEffect(() => void load(), [load]);
  useEffect(() => {
    api<{ accounts: Account[] }>(
      `/organizations/${orgId}/payment-orders/to-pay`,
    )
      .then((r) => {
        const mdl = r.accounts.filter((a) => a.currency === "MDL");
        setAccounts(mdl);
        setBank((b) => b || mdl[0]?.id || "");
      })
      .catch(() => undefined);
  }, [orgId]);
  useEffect(() => {
    api<{ id: string; code: string }[]>(`/organizations/${orgId}/grants`)
      .then(setGrants)
      .catch(() => setGrants([]));
  }, [orgId]);

  const calculate = () =>
    run(async () => {
      await api(
        `/organizations/${orgId}/month-close/${y}/${m}/steps/payroll/run`,
        { method: "POST" },
      );
      setFlow(await api<Flow>(url));
      return "Salariul calculat și înregistrat.";
    });
  const pay = () =>
    run(async () => {
      if (!bank)
        throw new Error(
          "Adăugați contul bancar al firmei (Administrare → Conturi bancare)",
        );
      const r = await api<{
        created: { tax_kind: string; doc_number: string; amount: string }[];
        errors: Record<string, string>;
        flow: Flow;
      }>(`${url}/pay`, {
        method: "POST",
        body: {
          bank_account_id: bank,
          doc_date: date,
          grant_id: source && source !== "own" ? source : null,
          own_activity: source === "own",
          salary_iban: salaryIban.replace(/\s/g, "") || null,
        },
      });
      setFlow(r.flow);
      void loadCards();
      const errs = Object.entries(r.errors);
      if (errs.length)
        throw new Error(errs.map(([k, v]) => `${k}: ${v}`).join("; "));
      return r.created.length
        ? `Ordine făcute: ${r.created.map((c) => `nr. ${c.doc_number} — ${money(c.amount)}`).join(", ")}. Exportați-le la „Export ordine de plată”.`
        : "Nu e nimic de plătit.";
    });

  const left = flow?.payments.reduce((s, p) => s + Number(p.left), 0) ?? 0;
  const payRef = useRef<HTMLDivElement>(null);
  return (
    <>
      <h1>Salariile lunii</h1>
      <div className="bar">
        <button
          className="b"
          onClick={() => setYm(m === 1 ? [y - 1, 12] : [y, m - 1])}
          aria-label="Luna precedentă"
        >
          ‹
        </button>
        <b style={{ minWidth: "6em", textAlign: "center" }}>
          {MONTHS[m - 1]} {y}
        </b>
        <button
          className="b"
          onClick={() => setYm(m === 12 ? [y + 1, 1] : [y, m + 1])}
          aria-label="Luna următoare"
        >
          ›
        </button>
      </div>
      <Messages error={error} info={info} />
      {flow && (
        <>
          <ol className="steps" style={{ listStyle: "none", padding: 0 }}>
            {flow.steps.map((s, i) => {
              // pasul următor nefăcut e cel evidențiat: contabilul vede imediat ce urmează
              const next = flow.steps.findIndex((x) => !x.done) === i;
              return (
                <li
                  key={s.key}
                  style={{
                    display: "flex",
                    gap: 12,
                    alignItems: "center",
                    padding: "8px 0",
                    borderBottom: "1px solid #e3e8ee",
                  }}
                >
                  <span
                    style={{
                      width: 26,
                      height: 26,
                      borderRadius: 13,
                      display: "inline-flex",
                      alignItems: "center",
                      justifyContent: "center",
                      background: s.done ? "#3a8f4e" : "#e3e8ee",
                      color: s.done ? "#fff" : "#555",
                      fontWeight: 600,
                    }}
                  >
                    {s.done ? "✓" : i + 1}
                  </span>
                  <div style={{ flex: 1 }}>
                    <b>{s.title}</b>
                    {next && (
                      <span className="pill st-draft" style={{ marginLeft: 8 }}>
                        ← acum
                      </span>
                    )}
                    <div className={s.late ? "error" : "muted"}>{s.detail}</div>
                  </div>
                  {s.key === "calc" && allowed && (
                    <button
                      className={`b ${flow.calculated ? "" : "primary"}`}
                      disabled={busy || !flow.employees}
                      onClick={calculate}
                    >
                      {flow.calculated ? "Recalculează" : "Calculează"}
                    </button>
                  )}
                  {s.key === "pay" && left > 0 && allowed ? (
                    <button
                      className="b primary"
                      onClick={() =>
                        payRef.current?.scrollIntoView({
                          behavior: "smooth",
                          block: "center",
                        })
                      }
                    >
                      Fă plățile ↓
                    </button>
                  ) : (
                    s.link && (
                      <button
                        className={`b ${next && s.key !== "calc" ? "primary" : ""}`}
                        onClick={() => openTab(tabForLink(s.link!))}
                      >
                        Deschide
                      </button>
                    )
                  )}
                </li>
              );
            })}
          </ol>
          {flow.calculated && !flow.from_1c && (
            <>
              <h2>
                De plătit pe {MONTHS[m - 1]} {y}
              </h2>
              <table className="grid">
                <thead>
                  <tr>
                    <th>Plata</th>
                    <th className="num">Calculat</th>
                    <th className="num">În ordine de plată</th>
                    <th className="num">Rămas</th>
                  </tr>
                </thead>
                <tbody>
                  {flow.payments.map((p) => (
                    <tr key={p.tax_kind}>
                      <td>{p.label}</td>
                      <td className="num">{money(p.due)}</td>
                      <td className="num">{money(p.ordered)}</td>
                      <td
                        className={`num ${Number(p.left) > 0 ? "error" : ""}`}
                      >
                        {money(p.left)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {allowed && left > 0 && (
                <div className="bar" ref={payRef}>
                  <label>
                    Din contul{" "}
                    <select
                      value={bank}
                      onChange={(e) => setBank(e.target.value)}
                    >
                      {accounts.map((a) => (
                        <option key={a.id} value={a.id}>
                          {a.label} — sold {money(a.balance)}
                        </option>
                      ))}
                    </select>
                  </label>
                  {grants.length > 0 && (
                    <label>
                      Plătite din{" "}
                      <select
                        value={source}
                        onChange={(e) => setSource(e.target.value)}
                      >
                        <option value="">toate sursele</option>
                        {grants.map((g) => (
                          <option key={g.id} value={g.id}>
                            grantul {g.code}
                          </option>
                        ))}
                        <option value="own">activitatea proprie</option>
                      </select>
                    </label>
                  )}
                  <label title="Gol: contul din ultima plată a salariilor din acest cont bancar">
                    Contul de tranzit al salariilor{" "}
                    <input
                      value={salaryIban}
                      placeholder="ca la plata precedentă"
                      onChange={(e) => setSalaryIban(e.target.value)}
                      style={{ width: "16em" }}
                    />
                  </label>
                  <label title="Data reală a plății: salariul intră în IPC21 pe luna acestei date, iar scutirile se dau o dată pe luna plății">
                    Data plății{" "}
                    <input
                      type="date"
                      value={date}
                      onChange={(e) => setDate(e.target.value)}
                    />
                  </label>
                  {Number(accounts.find((a) => a.id === bank)?.balance ?? 0) <
                    left && (
                    <div className="error" style={{ flexBasis: "100%" }}>
                      ⚠ Pe contul ales sunt mai puțini bani decât trebuie
                      plătit. Ordinele se pot face, dar banca le va executa doar
                      când vor fi bani pe cont.
                    </div>
                  )}
                  <button className="b primary" disabled={busy} onClick={pay}>
                    Fă ordinele de plată ({money(String(left))})
                  </button>
                  <button
                    className="b"
                    onClick={() =>
                      openTab(tabForLink("Export ordine de plată"))
                    }
                  >
                    Export ordine de plată
                  </button>
                </div>
              )}
              {cardOrders.length > 0 && (
                <section>
                  <h3>Lista pentru proiectul salarial (carduri)</h3>
                  <table className="grid">
                    <tbody>
                      {cardOrders.map((g) => (
                        <tr key={g.document_id}>
                          <td>
                            Ordinul nr. {g.doc_number} din {day(g.doc_date)}
                          </td>
                          <td className="num">{money(g.amount)}</td>
                          <td className="muted">
                            {new Set(g.lines.map((l) => l.person_id)).size}{" "}
                            angajați
                          </td>
                          <td>
                            {["dbf", "xlsx", "csv", "txt"].map((f) => (
                              <button
                                key={f}
                                className="b"
                                disabled={busy}
                                title="Șablonul MAIB: Nume, Prenume, IDNP, IBAN, Suma Salariu"
                                onClick={() => salaryFile(g, f)}
                              >
                                .{f}
                              </button>
                            ))}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <div className="hint">
                    Cardurile angajaților se țin la Salarii → Proiect salarial →
                    conturi personale.
                  </div>
                </section>
              )}
              <div className="hint">
                Impozitul, CNAS și CNAM merg la Trezorerie: IBAN-ul pe fiecare
                impozit se ia din fișa contrapartidei „Ministerul Finanțelor /
                Trezoreria”. Termenul declarației IPC21 și al plății:{" "}
                {day(flow.ipc21_deadline)}.
              </div>
            </>
          )}
        </>
      )}
    </>
  );
}
