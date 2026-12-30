import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import {
  TAX_KIND_LABELS,
  monthPeriod,
  type GroupedPayment,
  type PayrollPeriod,
} from "../../api/payroll";
import type { MonthClose, StepPreview } from "../../api/types";
import { useCatalogs } from "../../catalog/useCatalogs";
import { day, money, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, tabForLink, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";
import { TimesheetPanel } from "./TimesheetPanel";
import type { OrganizationBrief } from "../../api/types";
import { DocActions } from "../../components/DocActions";
import { Note } from "../../components/Note";
import { type CpBankAccount, cpAccountLabel, prettyIban } from "../../lib/iban";
import {
  printBorderou,
  printPayslips,
  printStatement,
  type Borderou,
  type Payslips,
  type Statement,
} from "./payrollPrints";

const NOTES = {
  calc: "Calculul salariului e un pas din închiderea lunii. Impozitul pe venit se calculează cumulat de la începutul anului; cheltuielile se repartizează pe granturi după contract.",
  timesheet:
    "Pontajul lunii: zilele și orele lucrate. Fără pontaj se consideră lucrate toate zilele lucrătoare.",
  step: "Calculează brutul, CNAM, impozitul, netul și CNAS pentru toți angajații și face înregistrările contabile. Se poate recalcula oricând până la închiderea lunii.",
  borderou:
    "Borderou bancă — lista pentru virarea salariilor pe cardurile angajaților (proiect salarial). Borderou casierie — lista pentru plata salariului în numerar din casă.",
  taxes:
    "Ordinele de plată pentru impozitul pe venit, CNAS și CNAM — câte un ordin pentru toți angajații.",
  sheet:
    "Câte un rând pe contract. CIM — cu scutiri la locul de bază (cod SAL); cumul intern — veniturile se adună la baza cumulată; cumul extern — 12% fără scutiri; contract civil — reținere fără scutiri (cod PL).",
  tax: "Impozitul lunii = impozitul cumulat de la începutul anului − impozitul reținut în lunile anterioare. Bifați „detaliile impozitului” pentru calcul.",
  inputs:
    "Zilele lucrate pe contractele CIM și indemnizația de boală plătită de angajator; se aplică la următorul calcul.",
  grouped:
    "Un singur ordin (un comision) pe fiecare impozit, cu rândurile pe persoane în destinație.",
  iban: "Se alege singur după impozit, dacă în fișa beneficiarului contul are completat „Pentru plata” (impozit pe venit, CNAS, CNAM).",
  purpose:
    "Dacă lista persoanelor nu încape în destinație, rămân doar numele de familie; dacă nici așa nu încape — împărțiți plata pe proiecte.",
};

/** „Calcul salariu”: pasul din închiderea lunii, statul de plată și plata cumulată a impozitelor (docs/09 §3). */
export function PayrollScreen({
  initialPeriod,
  org,
}: { initialPeriod?: string; org?: OrganizationBrief } = {}) {
  const { orgId, role, openTab } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const hasGrants = catalogs.grants.length > 0;
  const [period, setPeriod] = useState(initialPeriod ?? monthPeriod());
  const [tsStatus, setTsStatus] = useState<string | null>(null);
  const [sheet, setSheet] = useState<PayrollPeriod | null>(null);
  const [close, setClose] = useState<MonthClose | null>(null);
  const [preview, setPreview] = useState<StepPreview | null>(null);
  const [grouped, setGrouped] = useState<GroupedPayment[]>([]);
  const [gp, setGp] = useState({
    tax_kind: "income_tax",
    grant_id: "",
    bank_account_id: "",
    doc_number: "",
    doc_date: today(),
    purpose_limit: "210",
  });
  // beneficiarul impozitelor: Ministerul Finanțelor — Trezoreria; IBAN-ul diferă pe impozit și trezorerie
  const [gpCp, setGpCp] = useState("");
  const [gpAccounts, setGpAccounts] = useState<CpBankAccount[]>([]);
  const [gpAccountId, setGpAccountId] = useState("");
  const [details, setDetails] = useState(false);
  const [showNew, setShowNew] = useState(false);
  const { busy, error, info, run } = useAction();
  // formularul ordinului manual are mesajele lui, lângă buton (nu și sus în pagină)
  const gpAct = useAction();
  const editable = can(role, POSTING_ROLES);

  const [year, month] = period.split("-").map(Number);
  const base = `/organizations/${orgId}`;
  const step = `${base}/month-close/${year}/${month}/steps/payroll`;

  const load = useCallback(() => {
    setPreview(null);
    api<PayrollPeriod>(`${base}/payroll/${year}/${month}`).then(setSheet, () =>
      setSheet(null),
    );
    api<MonthClose>(`${base}/month-close/${year}/${month}`).then(setClose, () =>
      setClose(null),
    );
    api<GroupedPayment[]>(
      `${base}/payroll/${year}/${month}/grouped-payments`,
    ).then(setGrouped, () => setGrouped([]));
    api<{ status: string }[]>(
      `${base}/timesheets?year=${year}&month=${month}`,
    ).then(
      (l) =>
        setTsStatus(
          l.length === 0
            ? null
            : l.some((t) => t.status === "validated")
              ? "validated"
              : "draft",
        ),
      () => setTsStatus(null),
    );
  }, [base, year, month]);
  useEffect(load, [load]);

  const status = close?.steps.find((s) => s.step === "payroll");
  const calculated = status?.status === "done";
  const NOT_CALC = "Mai întâi calculați salariul lunii";

  const action = (what: "preview" | "run" | "revert") =>
    run(async () => {
      if (what === "preview") {
        setPreview(
          await api<StepPreview>(`${step}/preview`, { method: "POST" }),
        );
        return;
      }
      await api(`${step}/${what}`, { method: "POST" });
      load();
      return what === "run"
        ? "Salariul a fost calculat și înregistrat."
        : "Calculul a fost anulat.";
    });

  useEffect(() => {
    if (gpCp || !catalogs.counterparties.length) return;
    const mf = catalogs.counterparties.find((c) =>
      /ministerul finan|trezor/i.test(c.name),
    );
    if (mf) setGpCp(mf.id);
  }, [catalogs.counterparties, gpCp]);
  useEffect(() => {
    if (!gpCp) return setGpAccounts([]);
    api<{ bank_accounts: CpBankAccount[] }>(
      `/organizations/${orgId}/l2/counterparties/${gpCp}`,
    )
      .then((c) =>
        setGpAccounts(
          c.bank_accounts.filter(
            (b) => b.is_active !== false && b.currency === "MDL",
          ),
        ),
      )
      .catch(() => setGpAccounts([]));
  }, [orgId, gpCp]);
  // IBAN-ul potrivit obligației (impozit pe venit, CNAS, CNAM), altfel cel principal
  useEffect(() => {
    const pick =
      gpAccounts.find((b) => b.tax_kind === gp.tax_kind) ??
      gpAccounts.find((b) => b.is_main && !b.tax_kind) ??
      (gpAccounts.length === 1 ? gpAccounts[0] : undefined);
    setGpAccountId(pick?.id ?? "");
  }, [gpAccounts, gp.tax_kind]);

  // contul plătitor ales din start (primul în lei), ca butonul să nu ceară un pas ascuns
  useEffect(() => {
    const first = catalogs.bankAccounts.find((b) => b.currency === "MDL");
    if (first && !gp.bank_account_id)
      setGp((g) =>
        g.bank_account_id ? g : { ...g, bank_account_id: first.id },
      );
  }, [catalogs.bankAccounts, gp.bank_account_id]);

  const createGrouped = () =>
    gpAct.run(async () => {
      if (!gp.bank_account_id) throw new Error("Alegeți contul bancar");
      if (gpCp && !gpAccountId)
        throw new Error(
          "Alegeți IBAN-ul beneficiarului (sau adăugați-l în fișa contrapartidei)",
        );
      await api(`${base}/payroll/${year}/${month}/grouped-payments`, {
        method: "POST",
        body: {
          ...gp,
          grant_id: gp.grant_id || null,
          purpose_limit: Number(gp.purpose_limit),
          counterparty_id: gpCp || null,
          counterparty_bank_account_id: gpAccountId || null,
        },
      });
      setGp({ ...gp, doc_number: "" });
      load();
      return "Plata cumulată a fost creată.";
    });

  const paymentAction = (
    g: GroupedPayment,
    what: "post" | "unpost" | "delete",
  ) =>
    run(async () => {
      if (what === "delete")
        await api(`${base}/grouped-payments/${g.document_id}`, {
          method: "DELETE",
        });
      else
        await api(`${base}/payment-orders/${g.document_id}/${what}`, {
          method: "POST",
        });
      load();
    });

  const dtkt = (documentId: string, title: string, route = "payment-orders") =>
    openTab({
      id: `dtkt:${documentId}`,
      title: `Dt/Kt: ${title}`,
      kind: "dtkt",
      params: { route, documentId },
    });
  const stepDoc = status?.document_id;
  const mm = `${String(month).padStart(2, "0")}.${year}`;
  const openTimesheet = () =>
    openTab({
      id: `timesheet:${period}`,
      title: `Pontaj ${mm}`,
      kind: "timesheet",
      params: { period },
    });
  const openSheets = (kind: "bank" | "cash") =>
    openTab({
      id: `l5-sheets-${kind}`,
      title: kind === "bank" ? "Borderouri bancă" : "Borderouri casierie",
      kind: kind === "bank" ? "l5-sheets-bank" : "l5-sheets-cash",
    });
  const printSlips = () =>
    run(async () =>
      printPayslips(
        await api<Payslips>(`${base}/print/payslips/${year}/${month}`),
      ),
    );
  const printBd = () =>
    run(async () =>
      printBorderou(
        await api<Borderou>(
          `${base}/l5/reports/borderou-calcul/${year}/${month}.json`,
        ),
      ),
    );
  const printStat = () =>
    run(async () =>
      printStatement(
        await api<Statement>(`${base}/l5/reports/statement/${year}/${month}`),
        org?.name ?? "",
        org?.idno ?? "",
      ),
    );

  const t = sheet?.totals ?? {};

  return (
    <>
      <h1>
        Calcul salariu
        <Note text={NOTES.calc} />
      </h1>
      <div className="bar">
        <label htmlFor="pay-period" className="muted">
          Luna
        </label>
        <input
          id="pay-period"
          className="b"
          type="month"
          value={period}
          onChange={(e) => e.target.value && setPeriod(e.target.value)}
        />
        <label
          htmlFor="pay-paid-on"
          className="muted"
          title="Data planificată a îndreptării către plată. Scutirile se dau o dată pe luna plății, iar IPC21 ia salariul în luna plății. Data reală pe fiecare angajat e data ordinului salariului net. Gol = se plătește în luna următoare."
        >
          Data plății (planificată)
        </label>
        <input
          id="pay-paid-on"
          className="b"
          type="date"
          value={sheet?.paid_on ?? ""}
          disabled={!editable || busy || sheet?.is_closed}
          onChange={(e) =>
            run(async () => {
              setSheet(
                await api<PayrollPeriod>(
                  `${base}/payroll/${year}/${month}/paid-on`,
                  {
                    method: "PUT",
                    body: { paid_on: e.target.value || null },
                  },
                ),
              );
              return calculated
                ? "Data plății s-a salvat — recalculați luna."
                : "Data plății s-a salvat.";
            })
          }
        />
        {editable && (
          <button
            className="b primary"
            onClick={() => action("run")}
            disabled={busy || sheet?.is_closed}
          >
            {calculated ? "Recalculează" : "Calculează salariul"}
          </button>
        )}
        <button
          className="b"
          onClick={() => action("preview")}
          disabled={busy}
          title="Vedeți ce se va calcula, fără să înregistrați"
        >
          Previzualizare
        </button>
        <span className="sp" />
        {stepDoc && (
          <button
            className="b"
            onClick={() => dtkt(stepDoc, `salarii ${mm}`, "documents")}
            title="Înregistrările contabile ale salariului"
          >
            Dt/Kt
          </button>
        )}
        {editable && calculated && (
          <button
            className="b"
            onClick={() => action("revert")}
            disabled={busy}
          >
            Anulează calculul
          </button>
        )}
      </div>
      <Messages error={error} info={info} />

      <div className="bar" style={{ margin: "6px 0 4px" }}>
        <button className="b" onClick={openTimesheet}>
          Pontaj{tsStatus === "validated" ? " ✓" : ""}
        </button>
        <button
          className="b"
          disabled={!calculated}
          title="Ordinele: salariul net, prestatorii și impozitele pe fiecare sursă, plus lista pentru proiectul salarial. Data ordinului salariului net = data reală a plății (IPC21 pe luna ei)."
          onClick={() => openTab(tabForLink("Salariile lunii"))}
        >
          Îndreptare către plată
        </button>
        <button
          className="b"
          disabled={!calculated}
          onClick={() => openSheets("cash")}
        >
          Plata din casă
        </button>
      </div>

      {preview && (
        <section>
          <h2>Previzualizare</h2>
          {preview.errors.length > 0 && (
            <div className="hint warn">
              {preview.errors.map((e) => (
                <div key={e}>• {e}</div>
              ))}
            </div>
          )}
          <table className="grid">
            <tbody>
              {preview.rows.map((r) => (
                <tr key={r.label}>
                  <td>{r.label}</td>
                  <td className="num">{money(r.amount)}</td>
                  <td className="muted">{r.note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      <TimesheetPanel
        orgId={orgId}
        year={year}
        month={month}
        editable={editable && !sheet?.is_closed && !sheet?.has_payments}
        locked={
          sheet?.has_payments
            ? "Luna are ordine de plată: ca să schimbați zilele sau sumele, ștergeți întâi ordinele (Îndreptare către plată)."
            : undefined
        }
        entries={sheet?.calculated ? sheet.entries : []}
        onChanged={async () => {
          // luna calculată se recalculează singură după fiecare modificare: rezultatul de pe rând e mereu cel actual
          if (!calculated || sheet?.is_closed) return false;
          try {
            await api(`${step}/run`, { method: "POST" });
          } catch (e) {
            throw new Error(
              `Salvat, dar luna nu s-a recalculat: ${e instanceof Error ? e.message : String(e)}`,
            );
          } finally {
            load();
          }
          return true;
        }}
      />

      <details style={{ marginTop: 16 }}>
        <summary style={{ cursor: "pointer", fontWeight: 600 }}>
          Statul de plată complet (CNAM, CNAS, surse)
        </summary>
        <div className="bar">
          {!sheet?.calculated && (
            <span className="muted">luna nu este calculată</span>
          )}
          <span className="sp" />
          {sheet?.calculated && (
            <label
              className="muted"
              style={{ display: "flex", gap: 4, alignItems: "center" }}
            >
              <input
                type="checkbox"
                checked={details}
                onChange={(e) => setDetails(e.target.checked)}
              />{" "}
              detaliile impozitului
            </label>
          )}
        </div>
        {sheet?.calculated && (
          <table className="grid">
            <thead>
              <tr>
                <th>Angajatul</th>
                <th>Contract</th>
                <th className="num">Brut</th>
                <th className="num">
                  CNAM 9%
                  <Note text="Prima de asigurare medicală reținută din salariul angajatului." />
                </th>
                <th className="num">
                  Impozit
                  <Note text={NOTES.tax} />
                </th>
                {details && (
                  <>
                    <th className="num">Baza cumulată</th>
                    <th className="num">Scutiri (cumulat)</th>
                    <th className="num">Impozit cumulat</th>
                    <th className="num">Reținut anterior</th>
                  </>
                )}
                <th className="num">Net</th>
                <th className="num">
                  CNAS 24%
                  <Note text="Contribuția de asigurări sociale plătită de angajator, peste brut." />
                </th>
                {hasGrants && <th>Sursa</th>}
              </tr>
            </thead>
            <tbody>
              {sheet.entries.map((e) => {
                const cum = e.calc_details?.cumulative;
                const int = e.calc_details?.internal;
                const warn = e.calc_details?.exemption_warnings;
                return (
                  <tr key={e.id}>
                    <td>{e.person_name}</td>
                    <td
                      title={`Cod ${e.income_code}, ${day(e.period_start)} – ${day(e.period_end)}`}
                    >
                      {e.contract_type === "cim" ? "CIM" : "civil"}{" "}
                      {e.contract_number}
                      {e.calc_details?.cumul_kind === "intern" && (
                        <span className="muted"> · cumul intern</span>
                      )}
                      {e.calc_details?.cumul_kind === "extern" && (
                        <span className="muted"> · cumul extern</span>
                      )}
                    </td>
                    <td className="num">{money(e.gross)}</td>
                    <td className="num">{money(e.cnam_employee)}</td>
                    <td className="num" title={warn?.join("; ")}>
                      {money(e.income_tax)}
                      {warn?.length ? " ⚠" : ""}
                    </td>
                    {details && (
                      <>
                        <td className="num">
                          {cum
                            ? money(cum.base)
                            : int
                              ? money(int.base_cumulated)
                              : "—"}
                        </td>
                        <td className="num">
                          {money(
                            Number(e.personal_exemption ?? 0) +
                              Number(e.dependents_exemption ?? 0),
                          )}
                        </td>
                        <td className="num">
                          {cum
                            ? money(cum.cumulated_tax)
                            : int
                              ? money(int.cumulated_internal_tax)
                              : "—"}
                        </td>
                        <td className="num">
                          {cum
                            ? money(cum.withheld_before)
                            : int
                              ? money(int.withheld_before)
                              : "—"}
                        </td>
                      </>
                    )}
                    <td className="num">
                      <b>{money(e.net)}</b>
                    </td>
                    <td className="num">{money(e.cnas_employer)}</td>
                    {hasGrants && (
                      <td className="muted">
                        {e.calc_details?.funding
                          ?.map((f) =>
                            f.grant_code
                              ? `${f.grant_code} ${Number(f.share)}%`
                              : "activitatea proprie",
                          )
                          .join(", ")}
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
            <tfoot>
              <tr>
                <th colSpan={2}>Total</th>
                <th className="num">{money(t.gross)}</th>
                <th className="num">{money(t.cnam_employee)}</th>
                <th className="num">{money(t.income_tax)}</th>
                {details && <th colSpan={4} />}
                <th className="num">{money(t.net)}</th>
                <th className="num">{money(t.cnas_employer)}</th>
                {hasGrants && <th />}
              </tr>
            </tfoot>
          </table>
        )}
      </details>

      {sheet?.calculated && (
        <details style={{ marginTop: 10 }}>
          <summary
            id="plata-impozite"
            style={{ cursor: "pointer", fontWeight: 600 }}
          >
            Ordine pentru impozite făcute manual ({grouped.length})
          </summary>
          <table className="grid">
            <thead>
              <tr>
                <th>Nr.</th>
                <th>Data</th>
                <th>Ce se plătește</th>
                <th className="num">Suma</th>
                <th>Destinația</th>
                <th>IBAN beneficiar</th>
                <th>Stare</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {grouped.map((g) => (
                <tr key={g.document_id}>
                  <td>{g.doc_number}</td>
                  <td>{day(g.doc_date)}</td>
                  <td>{TAX_KIND_LABELS[g.tax_kind ?? ""] ?? g.tax_kind}</td>
                  <td className="num">{money(g.amount)}</td>
                  <td
                    className="muted"
                    style={{
                      maxWidth: 280,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                    title={g.purpose ?? ""}
                  >
                    {g.purpose}
                  </td>
                  <td
                    style={{ fontFamily: "monospace", whiteSpace: "nowrap" }}
                    title={g.beneficiary_name ?? ""}
                  >
                    {g.beneficiary_iban ? (
                      prettyIban(g.beneficiary_iban)
                    ) : (
                      <span className="bad">lipsește</span>
                    )}
                  </td>
                  <td>{g.is_posted ? "✓ înregistrat" : "ciornă"}</td>
                  <td style={{ whiteSpace: "nowrap" }}>
                    <button
                      className="b"
                      onClick={() =>
                        dtkt(g.document_id, `plata ${g.doc_number ?? ""}`)
                      }
                    >
                      Dt/Kt
                    </button>{" "}
                    {editable && (
                      <>
                        <button
                          className="b"
                          onClick={() =>
                            paymentAction(g, g.is_posted ? "unpost" : "post")
                          }
                          disabled={busy}
                        >
                          {g.is_posted ? "Anulează" : "Înregistrează"}
                        </button>{" "}
                        {!g.is_posted && (
                          <button
                            className="b"
                            onClick={() => paymentAction(g, "delete")}
                            disabled={busy}
                          >
                            Șterge
                          </button>
                        )}
                      </>
                    )}
                  </td>
                </tr>
              ))}
              {grouped.length === 0 && (
                <tr>
                  <td colSpan={8} className="muted">
                    Încă nu sunt ordine de plată pentru impozitele acestei luni.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
          {editable && !showNew && (
            <div className="bar">
              <button className="b primary" onClick={() => setShowNew(true)}>
                + Ordin de plată pentru impozit
              </button>
            </div>
          )}
          {editable && showNew && (
            <div
              style={{
                border: "1px solid #e3e3e3",
                borderRadius: 10,
                padding: "10px 14px",
                marginTop: 8,
                maxWidth: 900,
              }}
            >
              <div className="form">
                <label htmlFor="gp-kind">Ce plătim</label>
                <select
                  id="gp-kind"
                  value={gp.tax_kind}
                  onChange={(e) => setGp({ ...gp, tax_kind: e.target.value })}
                >
                  {Object.entries(TAX_KIND_LABELS).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
                <label htmlFor="gp-bank">Din contul</label>
                <select
                  id="gp-bank"
                  value={gp.bank_account_id}
                  onChange={(e) =>
                    setGp({ ...gp, bank_account_id: e.target.value })
                  }
                >
                  <option value="">— alegeți —</option>
                  {catalogs.bankAccounts
                    .filter((b) => b.currency === "MDL")
                    .map((b) => (
                      <option key={b.id} value={b.id}>
                        {b.iban} {b.bank_name}
                      </option>
                    ))}
                </select>
                <label htmlFor="gp-cp">Beneficiarul</label>
                <select
                  id="gp-cp"
                  value={gpCp}
                  onChange={(e) => setGpCp(e.target.value)}
                >
                  <option value="">— alegeți —</option>
                  {catalogs.counterparties.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
                <label htmlFor="gp-iban">
                  IBAN-ul beneficiarului
                  <Note text={NOTES.iban} />
                </label>
                <select
                  id="gp-iban"
                  value={gpAccountId}
                  onChange={(e) => setGpAccountId(e.target.value)}
                  disabled={!gpCp}
                >
                  <option value="">
                    {gpCp && gpAccounts.length === 0
                      ? "— beneficiarul nu are IBAN-uri —"
                      : "— alegeți —"}
                  </option>
                  {gpAccounts.map((b) => (
                    <option key={b.id} value={b.id}>
                      {cpAccountLabel(b)}
                    </option>
                  ))}
                </select>
                <label htmlFor="gp-date">Data</label>
                <input
                  id="gp-date"
                  type="date"
                  value={gp.doc_date}
                  onChange={(e) => setGp({ ...gp, doc_date: e.target.value })}
                />
                <label htmlFor="gp-no">Nr. ordinului</label>
                <input
                  id="gp-no"
                  placeholder="automat"
                  value={gp.doc_number}
                  onChange={(e) => setGp({ ...gp, doc_number: e.target.value })}
                />
              </div>
              <details style={{ margin: "6px 0" }}>
                <summary className="muted" style={{ cursor: "pointer" }}>
                  Mai multe opțiuni
                </summary>
                <div className="form">
                  {hasGrants && (
                    <>
                      <label htmlFor="gp-grant">
                        Proiectul
                        <Note text="Lăsați „toate” pentru o singură plată; alegeți un proiect dacă donatorul cere plăți separate." />
                      </label>
                      <select
                        id="gp-grant"
                        value={gp.grant_id}
                        onChange={(e) =>
                          setGp({ ...gp, grant_id: e.target.value })
                        }
                      >
                        <option value="">toate</option>
                        {catalogs.grants.map((g) => (
                          <option key={g.id} value={g.id}>
                            {g.code} {g.title}
                          </option>
                        ))}
                      </select>
                    </>
                  )}
                  <label htmlFor="gp-limit">
                    Lungimea destinației
                    <Note text={NOTES.purpose} />
                  </label>
                  <select
                    id="gp-limit"
                    value={gp.purpose_limit}
                    onChange={(e) =>
                      setGp({ ...gp, purpose_limit: e.target.value })
                    }
                  >
                    <option value="210">210 caractere (OTP)</option>
                    <option value="440">440 caractere (MAIB, DE1 + DE2)</option>
                  </select>
                </div>
              </details>
              <Messages error={gpAct.error} info={gpAct.info} />
              <div className="bar">
                <button
                  className="b primary"
                  onClick={createGrouped}
                  disabled={busy}
                >
                  Creează ordinul
                </button>
                <button className="b" onClick={() => setShowNew(false)}>
                  Închide
                </button>
              </div>
            </div>
          )}
        </details>
      )}
      <div
        className="bar"
        style={{ marginTop: 24, borderTop: "1px solid #eee", paddingTop: 10 }}
      >
        <span className="muted">Tipărire:</span>
        <DocActions
          label="Fluturași"
          run={run}
          disabled={!calculated || busy}
          disabledHint={NOT_CALC}
          onPrint={printSlips}
          word={`${base}/print/docx/payslips/${year}/${month}`}
          file={`fluturasi-${year}-${month}`}
        />
        <DocActions
          label="Stat de plată"
          run={run}
          disabled={!calculated || busy}
          disabledHint={NOT_CALC}
          onPrint={printStat}
          word={`${base}/print/docx/statement/${year}/${month}`}
          excel={`${base}/print/xlsx/statement/${year}/${month}`}
          file={`stat-de-plata-${year}-${month}`}
        />
        <DocActions
          label="Borderou de calcul"
          hint="Salariu total, CAS 24%, brut, CNAM 9%, impozit 12%, net"
          run={run}
          disabled={!calculated || busy}
          disabledHint={NOT_CALC}
          onPrint={printBd}
          word={`${base}/print/docx/borderou-calcul/${year}/${month}`}
          excel={`${base}/print/xlsx/borderou-calcul/${year}/${month}`}
          file={`borderou-calcul-${year}-${month}`}
        />
        <button
          className="b"
          onClick={() =>
            openTab({
              id: "personal-card",
              title: "Fișa personală (Anexa 8)",
              kind: "personal-card",
            })
          }
        >
          Fișa personală
        </button>
      </div>
    </>
  );
}
