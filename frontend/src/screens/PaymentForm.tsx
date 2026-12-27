import { AccountOptions, SubaccountHint } from "../lib/accountOptions";
import { accountByCode } from "../lib/invoiceNumber";
import { useCallback, useEffect, useState } from "react";
import { TrancheRates } from "./donor/TrancheRates";
import { api, openFile } from "../api/client";
import type {
  Counterparty,
  Invoice,
  PaymentDirection,
  PaymentOrder,
} from "../api/types";
import type { Person } from "../api/payroll";
import { useCatalogs } from "../catalog/useCatalogs";
import { notifyDocumentsChanged } from "../lib/events";
import { day, money, parseAmount, today } from "../lib/format";
import { useDocumentActivityKind } from "../api/activityKinds";
import { IbanField } from "../components/IbanField";
import { OriginalButton } from "../components/OriginalButton";
import {
  type CpBankAccount,
  cpAccountLabel,
  ibanInfo,
  prettyIban,
} from "../lib/iban";
import { POSTING_ROLES, can, tabForLink, useShell } from "../shell/tabs";
import { CounterpartyField } from "./CounterpartyField";

export interface PayOp {
  code: string;
  label: string;
  needs: string[];
  optional: string[];
  explicit: string | null;
  default_account: string | null;
}

// cum arată înregistrarea operațiunilor cu regulă (pentru înțelegere; conturile exacte le dă regula organizației)
const RULE_HINT: Record<string, string> = {
  supplier: "Dt 521 (datoria față de furnizor) — Kt contul bancar",
  salary: "Dt 531 (salarii de plată) — Kt contul bancar",
  social: "Dt 533 (CNAS / CNAM) — Kt contul bancar",
  budget: "Dt 534 (impozite) — Kt contul bancar",
  cash_withdrawal: "Dt 241 (casa) — Kt contul bancar",
  grant_refund: "Dt 537 (finanțări cu destinație specială) — Kt contul bancar",
  tranche: "Dt contul bancar — Kt 537 / venitul grantului",
  membership: "Dt contul bancar — Kt venitul din cotizații",
  supplier_refund: "Dt contul bancar — Kt 521 (furnizorul)",
  cash_deposit: "Dt contul bancar — Kt 241 (casa)",
  customer: "Dt contul bancar — Kt 221 (clientul)",
};

export function PaymentForm({
  tabId,
  documentId: initialId,
  invoiceId,
  direction: initialDirection,
  copyFrom,
  prefill,
}: {
  tabId: string;
  documentId?: string;
  invoiceId?: string;
  direction?: string;
  copyFrom?: string;
  prefill?: string;
}) {
  const { orgId, role, openTab, closeTab, updateTab } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const [documentId, setDocumentId] = useState(initialId);
  const [currentTab, setCurrentTab] = useState(tabId);
  const [direction, setDirection] = useState<PaymentDirection>(
    initialDirection === "incoming" ? "incoming" : "outgoing",
  );
  const [docNumber, setDocNumber] = useState("");
  const [docDate, setDocDate] = useState(today());
  const [bankAccountId, setBankAccountId] = useState("");
  const [amount, setAmount] = useState("");
  const [rate, setRate] = useState("");
  const [counterpartyId, setCounterpartyId] = useState("");
  const [extraCounterparties, setExtraCounterparties] = useState<
    Counterparty[]
  >([]);
  const [cpAccounts, setCpAccounts] = useState<CpBankAccount[]>([]);
  const [cpLoadedFor, setCpLoadedFor] = useState("");
  const [cpAccountId, setCpAccountId] = useState(""); // "new" — IBAN nou scris aici
  const [newIban, setNewIban] = useState("");
  const [savedIban, setSavedIban] = useState<string | null>(null);
  const [accountsTick, setAccountsTick] = useState(0);
  const [invoiceDocId, setInvoiceDocId] = useState(invoiceId ?? "");
  const [ops, setOps] = useState<Record<string, PayOp[]>>({});
  const [operation, setOperation] = useState(
    initialDirection === "incoming" ? "customer" : "supplier",
  );
  const [accountId, setAccountId] = useState("");
  const [personId, setPersonId] = useState("");
  const [persons, setPersons] = useState<Person[]>([]);
  const [purpose, setPurpose] = useState("");
  const [grantId, setGrantId] = useState("");
  const [version, setVersion] = useState<number | null>(null);
  const [posted, setPosted] = useState(false);
  const [grouped, setGrouped] = useState(false); // plata cumulată a impozitelor: se schimbă doar beneficiarul
  const [taxKind, setTaxKind] = useState<string | null>(null);
  const [dirty, setDirty] = useState(Boolean(invoiceId));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  const base = `/organizations/${orgId}/payment-orders`;
  const activity = useDocumentActivityKind(orgId, documentId);

  const fill = useCallback((p: PaymentOrder) => {
    setDirection(p.direction);
    setOperation(
      p.operation ??
        (p.direction === "outgoing"
          ? "supplier"
          : p.lines[0]?.grant_id
            ? "tranche"
            : "customer"),
    );
    setAccountId(p.account_id ?? "");
    setPersonId(p.person_id ?? "");
    setDocNumber(p.doc_number ?? "");
    setDocDate(p.doc_date ?? today());
    setBankAccountId(p.bank_account_id ?? "");
    setAmount(money(p.amount));
    setRate(p.exchange_rate ? String(Number(p.exchange_rate)) : "");
    setCounterpartyId(p.counterparty_id ?? "");
    setCpAccountId(p.counterparty_bank_account_id ?? "");
    setSavedIban(p.beneficiary_iban ?? null);
    setNewIban(
      p.counterparty_bank_account_id ? "" : (p.beneficiary_iban ?? ""),
    );
    setAccountsTick((t) => t + 1);
    setInvoiceDocId(p.invoice_document_id ?? "");
    setPurpose(p.purpose ?? "");
    setGrantId(p.lines[0]?.grant_id ?? "");
    setVersion(p.version);
    setPosted(Boolean(p.is_posted));
    setGrouped(p.kind === "grouped_tax");
    setTaxKind(p.tax_kind ?? null);
    setDirty(false);
  }, []);

  useEffect(() => {
    if (initialId)
      api<PaymentOrder>(`${base}/${initialId}`)
        .then(fill)
        .catch((e: Error) => setError(e.message));
  }, [base, initialId, fill]);

  // F9: documentul nou după cel selectat — fără număr (se dă automat), cu data de azi, neînregistrat
  useEffect(() => {
    if (!copyFrom || initialId) return;
    api<PaymentOrder>(`${base}/${copyFrom}`)
      .then((p) => {
        fill({
          ...p,
          doc_number: "",
          doc_date: today(),
          is_posted: false,
          version: null as unknown as number,
          kind: p.kind === "grouped_tax" ? "regular" : p.kind,
        });
        setDirty(true);
      })
      .catch((e: Error) => setError(e.message));
  }, [base, copyFrom, initialId, fill]);

  useEffect(() => {
    api<Record<string, PayOp[]>>(`${base}/operations`).then(setOps, () =>
      setOps({}),
    );
    api<Person[]>(`/organizations/${orgId}/persons`).then(setPersons, () =>
      setPersons([]),
    );
  }, [orgId, base]);

  const opList = ops[direction] ?? [];
  const op = opList.find((o) => o.code === operation);
  const wants = (f: string) =>
    Boolean(op && (op.needs.includes(f) || op.optional.includes(f)));
  const needs = (f: string) => Boolean(op?.needs.includes(f));
  const defaultAccount = accountByCode(catalogs.accounts, op?.default_account);
  const chosenAccount = catalogs.accounts.find(
    (a) => a.id === (accountId || defaultAccount?.id),
  );
  const bankCode =
    catalogs.accounts.find(
      (a) =>
        a.id ===
        catalogs.bankAccounts.find((b) => b.id === bankAccountId)?.account_id,
    )?.code ?? "242";
  const formula = !op
    ? ""
    : op.explicit
      ? op.explicit === "D"
        ? `Dt ${chosenAccount?.code ?? "?"} — Kt ${bankCode}`
        : `Dt ${bankCode} — Kt ${chosenAccount?.code ?? "?"}`
      : (RULE_HINT[op.code] ?? "după regula operațiunii").replace(
          "contul bancar",
          bankCode,
        );

  // „Creează pe baza”: partenerul, suma și destinația vin din documentul de bază
  useEffect(() => {
    if (!prefill || initialId) return;
    const f = JSON.parse(prefill) as Record<string, string>;
    if (f.counterpartyId) setCounterpartyId(f.counterpartyId);
    if (f.amount) setAmount(money(f.amount));
    if (f.purpose) setPurpose(f.purpose);
    setDirty(true);
  }, [prefill, initialId]);

  // „Plătește” din factură: furnizorul, suma și destinația vin din factură
  useEffect(() => {
    if (!invoiceId || initialId) return;
    api<Invoice>(`/organizations/${orgId}/invoices/${invoiceId}`)
      .then((inv) => {
        setCounterpartyId(inv.counterparty_id ?? "");
        setAmount(money(inv.total_amount));
        setPurpose(
          `Plata facturii ${[inv.series, inv.doc_number].filter(Boolean).join(" ")} din ${day(inv.doc_date)}`,
        );
      })
      .catch((e: Error) => setError(e.message));
  }, [orgId, invoiceId, initialId]);

  // primul cont bancar în moneda națională, implicit
  useEffect(() => {
    if (!bankAccountId && !initialId && catalogs.bankAccounts.length) {
      setBankAccountId(
        (
          catalogs.bankAccounts.find((b) => b.currency === "MDL") ??
          catalogs.bankAccounts[0]
        ).id,
      );
    }
  }, [catalogs.bankAccounts, bankAccountId, initialId]);

  // conturile beneficiarului: Ministerul Finanțelor are câte un IBAN pe fiecare impozit și trezorerie
  useEffect(() => {
    if (!counterpartyId) return setCpAccounts([]);
    let alive = true;
    const done = (list: CpBankAccount[]) => {
      if (!alive) return;
      setCpAccounts(list);
      setCpLoadedFor(counterpartyId);
    };
    api<{ bank_accounts: CpBankAccount[] }>(
      `/organizations/${orgId}/l2/counterparties/${counterpartyId}`,
    )
      .then((c) => done(c.bank_accounts.filter((b) => b.is_active !== false)))
      .catch(() => done([]));
    return () => {
      alive = false;
    };
  }, [orgId, counterpartyId, accountsTick]);

  const currency =
    catalogs.bankAccounts.find((b) => b.id === bankAccountId)?.currency ??
    "MDL";
  // contul ales rămâne; altfel — cel principal în valuta plății sau singurul; fără conturi — „IBAN nou”
  useEffect(() => {
    if (!counterpartyId || cpLoadedFor !== counterpartyId) return;
    setCpAccountId((cur) => {
      if (cur === "new" || cpAccounts.some((b) => b.id === cur)) return cur;
      const same = cpAccounts.filter((b) => b.currency === currency);
      let list = same.length ? same : cpAccounts;
      if (taxKind) {
        // impozitul are IBAN-ul lui; contul altui impozit nu se ia niciodată
        const exact = list.find((b) => b.tax_kind === taxKind);
        if (exact) return exact.id;
        list = list.filter((b) => !b.tax_kind);
      }
      const pick =
        list.find((b) => b.is_main) ??
        (list.length === 1 ? list[0] : undefined);
      return pick ? pick.id : cpAccounts.length === 0 ? "new" : "";
    });
  }, [cpAccounts, cpLoadedFor, currency, counterpartyId, taxKind]);

  useEffect(() => {
    updateTab(currentTab, { dirty });
  }, [dirty, currentTab, updateTab]);

  const touch = () => {
    setDirty(true);
    setInfo(null);
  };

  const bank = catalogs.bankAccounts.find((b) => b.id === bankAccountId);
  const foreign = bank && bank.currency !== "MDL";

  function body() {
    const value = parseAmount(amount);
    if (!bankAccountId) throw new Error("Alegeți contul bancar");
    if (!value || Number(value) <= 0)
      throw new Error("Suma trebuie să fie pozitivă");
    const typed =
      cpAccountId === "new" && newIban.trim() ? ibanInfo(newIban) : null;
    if (typed?.error) throw new Error(`IBAN-ul beneficiarului: ${typed.error}`);
    if (op && needs("person") && !personId)
      throw new Error(`„${op.label}”: alegeți persoana`);
    if (op && needs("counterparty") && !counterpartyId)
      throw new Error(`„${op.label}”: alegeți contrapartida`);
    if (op && needs("grant") && !grantId)
      throw new Error(`„${op.label}”: alegeți grantul`);
    if (op?.explicit && !accountId && !defaultAccount)
      throw new Error("Alegeți contul corespondent");
    return {
      direction,
      operation: op ? operation : null,
      account_id: op?.explicit ? accountId || defaultAccount?.id || null : null,
      person_id: wants("person") ? personId || null : null,
      doc_number: docNumber.trim() || null,
      doc_date: docDate,
      amount: value,
      currency: bank?.currency,
      exchange_rate: foreign && rate ? rate.replace(",", ".") : null,
      purpose: purpose.trim() || null,
      bank_account_id: bankAccountId,
      counterparty_id: counterpartyId || null,
      counterparty_bank_account_id:
        counterpartyId && cpAccountId && cpAccountId !== "new"
          ? cpAccountId
          : null,
      beneficiary_iban: counterpartyId && typed ? typed.iban : null,
      invoice_document_id:
        direction === "outgoing" && invoiceDocId ? invoiceDocId : null,
      lines:
        grantId && (wants("grant") || !op)
          ? [{ grant_id: grantId, amount: value }]
          : [],
      version,
    };
  }

  async function save(): Promise<string> {
    const payload = body();
    const p = documentId
      ? await api<PaymentOrder>(`${base}/${documentId}`, {
          method: "PUT",
          body: payload,
        })
      : await api<PaymentOrder>(base, { method: "POST", body: payload });
    fill(p);
    await activity.save(p.document_id);
    const id = `payment:${p.document_id}`;
    if (!documentId) {
      updateTab(currentTab, { id, params: { documentId: p.document_id } });
      setCurrentTab(id);
      setDocumentId(p.document_id);
    }
    updateTab(id, {
      title: `${p.direction === "incoming" ? "Încasare" : "Plată"} ${p.doc_number}`,
    });
    notifyDocumentsChanged("payment-orders");
    return p.document_id;
  }

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const onPost = (close: boolean) =>
    run(async () => {
      const id = dirty || !documentId ? await save() : documentId;
      await api(`${base}/${id}/post`, { method: "POST" });
      fill(await api<PaymentOrder>(`${base}/${id}`));
      notifyDocumentsChanged("payment-orders");
      if (close) closeTab(`payment:${id}`, { force: true });
      else setInfo("Înregistrat.");
    });

  const onUnpost = () =>
    run(async () => {
      await api(`${base}/${documentId}/unpost`, { method: "POST" });
      fill(await api<PaymentOrder>(`${base}/${documentId}`));
      notifyDocumentsChanged("payment-orders");
      setInfo("Înregistrarea a fost anulată; documentul se poate modifica.");
    });

  const onDtKt = () =>
    run(async () => {
      const id = dirty || !documentId ? await save() : documentId;
      openTab({
        id: `dtkt:${id}`,
        title: `Dt/Kt: ordin ${docNumber}`,
        kind: "dtkt",
        params: { route: "payment-orders", documentId: id },
      });
    });

  const ro = posted || busy;
  const roMain = ro || grouped;

  return (
    <div
      onKeyDown={(e) => {
        if (e.ctrlKey && e.key === "Enter" && !posted) {
          e.preventDefault();
          onPost(true);
        } else if (e.ctrlKey && e.key.toLowerCase() === "s" && !posted) {
          e.preventDefault();
          run(async () => {
            await save();
            setInfo("Salvat.");
          });
        }
      }}
    >
      <h1>
        {direction === "incoming"
          ? "Încasare pe cont"
          : "Plată din cont (ordin de plată)"}{" "}
        {documentId ? `${docNumber} din ${day(docDate)}` : "(nou)"}
        {posted && <span className="badge ok">înregistrat</span>}
      </h1>
      <div className="bar">
        {!posted && (
          <>
            <button
              className="b primary"
              onClick={() => onPost(true)}
              disabled={busy}
            >
              Înregistrează și închide
            </button>
            <button className="b" onClick={() => onPost(false)} disabled={busy}>
              Înregistrează
            </button>
            <button
              className="b"
              disabled={busy}
              onClick={() =>
                run(async () => {
                  await save();
                  setInfo("Salvat.");
                })
              }
            >
              Salvează
            </button>
          </>
        )}
        {posted && (
          <button className="b" onClick={onUnpost} disabled={busy}>
            Anulează înregistrarea
          </button>
        )}
        <button className="b" onClick={onDtKt} disabled={busy}>
          Dt/Kt
        </button>
        <button
          className="b"
          disabled={busy || !documentId}
          title={
            documentId
              ? "Ordinul pentru tipar și semnături"
              : "Salvați întâi ordinul"
          }
          onClick={() =>
            openFile(
              `/organizations/${orgId}/payment-orders/${documentId}/print`,
            ).catch((e: Error) => setError(e.message))
          }
        >
          Tipărește
        </button>
        {documentId && direction === "outgoing" && (
          <button
            className="b"
            disabled={busy}
            onClick={() => openTab(tabForLink("Export ordine de plată"))}
            title="Fișierul pentru Internet Banking"
          >
            Exportă în bancă
          </button>
        )}
        <OriginalButton
          orgId={orgId}
          documentId={documentId}
          canAttach={can(role, POSTING_ROLES)}
        />
      </div>
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      {info && (
        <div className="hint" role="status">
          {info}
        </div>
      )}
      {grouped && !posted && (
        <div className="hint">
          Plata cumulată din „Calcul salariu”: suma și destinația vin din
          calculul salariului; aici se alege beneficiarul și IBAN-ul lui.
        </div>
      )}
      {catalogs.bankAccounts.length === 0 && (
        <div className="hint">
          Organizația nu are conturi bancare; adăugați unul în Administrare.
        </div>
      )}

      <div className="form">
        <label htmlFor={`${tabId}-dir`}>Tipul</label>
        <select
          id={`${tabId}-dir`}
          value={direction}
          disabled={roMain}
          onChange={(e) => {
            const d = e.target.value as PaymentDirection;
            touch();
            setDirection(d);
            setOperation(d === "outgoing" ? "supplier" : "customer");
            setAccountId("");
          }}
        >
          <option value="outgoing">Plată (ieșire din cont)</option>
          <option value="incoming">Încasare (intrare în cont)</option>
        </select>
        <label htmlFor={`${tabId}-op`}>Operațiunea</label>
        <select
          id={`${tabId}-op`}
          value={operation}
          disabled={roMain || grouped}
          onChange={(e) => (
            touch(),
            setOperation(e.target.value),
            setAccountId("")
          )}
        >
          {opList.map((o) => (
            <option key={o.code} value={o.code}>
              {o.label}
            </option>
          ))}
        </select>

        <label htmlFor={`${tabId}-nr`}>Număr</label>
        <input
          id={`${tabId}-nr`}
          value={docNumber}
          placeholder="automat"
          disabled={roMain}
          onChange={(e) => (touch(), setDocNumber(e.target.value))}
        />
        <label htmlFor={`${tabId}-date`}>Data</label>
        <input
          id={`${tabId}-date`}
          type="date"
          value={docDate}
          disabled={roMain}
          onChange={(e) => (touch(), setDocDate(e.target.value))}
        />

        <label htmlFor={`${tabId}-bank`}>Contul nostru</label>
        <select
          id={`${tabId}-bank`}
          value={bankAccountId}
          disabled={roMain}
          onChange={(e) => (touch(), setBankAccountId(e.target.value))}
        >
          <option value="">— alegeți —</option>
          {catalogs.bankAccounts.map((b) => (
            <option key={b.id} value={b.id}>
              {b.iban} · {b.currency}
              {b.bank_name ? ` · ${b.bank_name}` : ""}
            </option>
          ))}
        </select>
        <label htmlFor={`${tabId}-sum`}>
          Suma{bank ? `, ${bank.currency}` : ""}
        </label>
        <input
          id={`${tabId}-sum`}
          className="num"
          value={amount}
          disabled={roMain}
          onChange={(e) => (touch(), setAmount(e.target.value))}
          onBlur={() =>
            parseAmount(amount) && setAmount(money(parseAmount(amount)))
          }
        />
        {foreign && (
          <>
            <label htmlFor={`${tabId}-rate`}>Curs BNM</label>
            <input
              id={`${tabId}-rate`}
              className="num"
              value={rate}
              disabled={roMain}
              placeholder="obligatoriu"
              onChange={(e) => (touch(), setRate(e.target.value))}
            />
          </>
        )}

        <label htmlFor={`${tabId}-cp`}>
          {direction === "outgoing" ? "Beneficiar" : "Plătitor"}
          {needs("counterparty") ? " *" : ""}
        </label>
        <CounterpartyField
          id={`${tabId}-cp`}
          value={counterpartyId}
          options={[...catalogs.counterparties, ...extraCounterparties]}
          disabled={ro}
          onChange={(id) => (
            touch(),
            setCounterpartyId(id),
            setCpAccountId("")
          )}
          onCreated={(cp) => {
            setExtraCounterparties((x) => [...x, cp]);
            touch();
            setCounterpartyId(cp.id);
            setCpAccountId("");
          }}
        />
        {counterpartyId && (
          <>
            <label htmlFor={`${tabId}-cpacc`}>
              {direction === "outgoing"
                ? "Contul beneficiarului"
                : "Contul plătitorului"}
            </label>
            <span className="iban-field">
              <select
                id={`${tabId}-cpacc`}
                value={cpAccountId}
                disabled={ro}
                onChange={(e) => (touch(), setCpAccountId(e.target.value))}
              >
                {cpAccounts.length > 0 && !cpAccountId && (
                  <option value="">— alegeți IBAN-ul —</option>
                )}
                {cpAccounts.map((b) => (
                  <option key={b.id} value={b.id}>
                    {cpAccountLabel(b)}
                  </option>
                ))}
                <option value="new">+ IBAN nou…</option>
              </select>
              {cpAccountId === "new" && !ro && (
                <IbanField
                  id={`${tabId}-newiban`}
                  value={newIban}
                  onChange={(v) => (touch(), setNewIban(v))}
                />
              )}
              {cpAccountId === "new" && (
                <small className="muted">
                  Se salvează la beneficiar și data viitoare apare în listă.
                </small>
              )}
              {ro &&
                savedIban &&
                !cpAccounts.some((b) => b.id === cpAccountId) && (
                  <small>IBAN: {prettyIban(savedIban)}</small>
                )}
              {direction === "outgoing" &&
                cpAccountId === "new" &&
                !newIban.trim() && (
                  <small className="bad">
                    Fără IBAN ordinul nu se poate trimite la bancă
                  </small>
                )}
            </span>
          </>
        )}
        {wants("person") && (
          <>
            <label htmlFor={`${tabId}-person`}>
              Persoana{needs("person") ? " *" : ""}
            </label>
            <select
              id={`${tabId}-person`}
              value={personId}
              disabled={roMain}
              onChange={(e) => (touch(), setPersonId(e.target.value))}
            >
              <option value="">—</option>
              {persons.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.full_name}
                </option>
              ))}
            </select>
          </>
        )}
        {op?.explicit && (
          <>
            <label htmlFor={`${tabId}-acc`}>
              {op.explicit === "D" ? "Cont debit (Dt)" : "Cont credit (Kt)"} *
            </label>
            <select
              id={`${tabId}-acc`}
              value={accountId || defaultAccount?.id || ""}
              disabled={roMain}
              onChange={(e) => (touch(), setAccountId(e.target.value))}
            >
              <option value="">— alegeți —</option>
              <AccountOptions accounts={catalogs.accounts} />
            </select>
            <SubaccountHint
              accounts={catalogs.accounts}
              id={accountId || defaultAccount?.id}
            />
          </>
        )}
        {(wants("grant") || (direction === "incoming" && !op)) &&
          catalogs.grants.length > 0 && (
            <>
              <label htmlFor={`${tabId}-grant`}>
                Grant / proiect{needs("grant") ? " *" : ""}
              </label>
              <select
                id={`${tabId}-grant`}
                value={grantId}
                disabled={roMain}
                onChange={(e) => (touch(), setGrantId(e.target.value))}
              >
                <option value="">—</option>
                {catalogs.grants.map((g) => (
                  <option key={g.id} value={g.id}>
                    {g.code} {g.title}
                  </option>
                ))}
              </select>
            </>
          )}
        {operation === "tranche" && grantId && (
          <details className="tr-in-form" style={{ gridColumn: "1 / -1" }}>
            <summary>
              Cursul tranșelor acestui grant (după ce încasarea se leagă de
              tranșă la „Finanțare primită”, cursul se calculează din suma în
              lei)
            </summary>
            <TrancheRates orgId={orgId} grantId={grantId} compact />
          </details>
        )}

        <label htmlFor={`${tabId}-purpose`}>Destinația plății</label>
        <input
          id={`${tabId}-purpose`}
          className="wide"
          maxLength={210}
          value={purpose}
          disabled={roMain}
          onChange={(e) => (touch(), setPurpose(e.target.value))}
        />
        {!grouped && formula && (
          <>
            <span className="muted">Înregistrarea</span>
            <strong
              className="wide"
              title="Conturile se completează singure după operațiune; la operațiunile cu cont ales îl schimbați mai sus"
            >
              {formula}
            </strong>
          </>
        )}
      </div>
      <p className="footer-note">
        Destinația: {purpose.length}/210 caractere ·{" "}
        <span className="kbd">Ctrl+Enter</span> înregistrează și închide
      </p>
    </div>
  );
}
