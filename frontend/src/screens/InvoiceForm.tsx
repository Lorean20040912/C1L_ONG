import { AccountOptions } from "../lib/accountOptions";
import { joinNumber, splitNumber } from "../lib/invoiceNumber";
import { useCallback, useEffect, useState } from "react";
import { useDocumentActivityKind } from "../api/activityKinds";
import { api, openFile } from "../api/client";
import {
  LINE_KIND_LABELS,
  type BudgetWarning,
  type Counterparty,
  type Invoice,
  type InvoiceLine,
  type LineKind,
} from "../api/types";
import type { ThresholdWarning } from "../api/ffx";
import { useCatalogs } from "../catalog/useCatalogs";
import { notifyDocumentsChanged } from "../lib/events";
import { day, money, parseAmount, today } from "../lib/format";
import { OriginalButton } from "../components/OriginalButton";
import { POSTING_ROLES, can, newId, useShell } from "../shell/tabs";
import { ActivityKindSelect } from "./ActivityKindSelect";
import { BudgetLineSelect } from "./BudgetLineSelect";
import { CounterpartyField } from "./CounterpartyField";
import { Checkbox } from "../components/Checkbox";
import { WhyNote } from "./saldo/WhyNote";

interface Row {
  key: number;
  description: string;
  line_kind: LineKind;
  quantity: string;
  unit_price: string;
  amount: string;
  budget_line_id: string;
  cost_item_id: string;
  account_id: string;
  put_into_use: boolean;
  vat_rate: string; // "" = fără TVA, "0.00" = scutit
  fixed_asset_id?: string | null;
  stock_item_id: string;
}

let rowKey = 0;
const isStock = (r: Row) =>
  r.line_kind === "goods" || r.line_kind === "material";
const emptyRow = (): Row => ({
  key: ++rowKey,
  description: "",
  line_kind: "service",
  quantity: "",
  unit_price: "",
  amount: "",
  budget_line_id: "",
  cost_item_id: "",
  account_id: "",
  put_into_use: true,
  vat_rate: "",
  stock_item_id: "",
});

const toRow = (l: InvoiceLine): Row => ({
  key: ++rowKey,
  description: l.description,
  line_kind: l.line_kind,
  quantity: l.quantity ? String(Number(l.quantity)) : "",
  unit_price: l.unit_price ? String(Number(l.unit_price)) : "",
  amount: money(l.amount),
  budget_line_id: l.budget_line_id ?? "",
  cost_item_id: l.cost_item_id ?? "",
  account_id: l.account_id ?? "",
  put_into_use: l.put_into_use,
  vat_rate:
    l.vat_rate === null || l.vat_rate === undefined
      ? ""
      : Number(l.vat_rate).toFixed(2),
  fixed_asset_id: l.fixed_asset_id,
  stock_item_id: l.stock_item_id ?? "",
});

const KIND_TAG: Record<LineKind, string> = {
  fixed_asset: "fa",
  low_value_item: "omv",
  material: "mat",
  goods: "mat",
  service: "srv",
};

export function InvoiceForm({
  tabId,
  documentId: initialId,
  copyFrom,
}: {
  tabId: string;
  documentId?: string;
  /** F9: factura nouă după cea selectată (fără număr, cu data de azi, neînregistrată) */
  copyFrom?: string;
}) {
  const { orgId, role, openTab, closeTab, updateTab } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const [documentId, setDocumentId] = useState(initialId);
  const activity = useDocumentActivityKind(orgId, documentId);
  const [currentTab, setCurrentTab] = useState(tabId);
  const [docNumber, setDocNumber] = useState("");
  const [docDate, setDocDate] = useState(today());
  const [counterpartyId, setCounterpartyId] = useState("");
  const [extraCounterparties, setExtraCounterparties] = useState<
    Counterparty[]
  >([]);
  const [rows, setRows] = useState<Row[]>([emptyRow()]);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [version, setVersion] = useState<number | null>(null);
  const [posted, setPosted] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [warnings, setWarnings] = useState<BudgetWarning[]>([]);
  const [thresholds, setThresholds] = useState<ThresholdWarning[]>([]);
  const [vatRates, setVatRates] = useState<string[]>([]);
  const [stockItems, setStockItems] = useState<
    { id: string; code: string; name: string }[]
  >([]);

  const base = `/organizations/${orgId}/invoices`;
  const [actOpen, setActOpen] = useState(false);
  // actul de achiziție: doar la cumpărarea de la o persoană fizică (IDNP începe cu 2) sau fără cod
  const sellerIdno = catalogs.counterparties.find(
    (c) => c.id === counterpartyId,
  )?.idno;
  const sellerIsPerson =
    !!counterpartyId && (!sellerIdno || sellerIdno.startsWith("2"));
  const [act, setAct] = useState({
    series: "",
    contract_no: "",
    contract_date: "",
    received_by: "",
    seller_details: "",
    withheld: "",
    advances: "",
  });

  const fill = useCallback((inv: Invoice) => {
    setDocNumber(joinNumber(inv.series, inv.doc_number));
    setDocDate(inv.doc_date ?? today());
    setCounterpartyId(inv.counterparty_id ?? "");
    setRows(inv.lines.length ? inv.lines.map(toRow) : [emptyRow()]);
    setVersion(inv.version);
    setPosted(Boolean(inv.is_posted));
    setDirty(false);
  }, []);

  useEffect(() => {
    if (!initialId) return;
    api<Invoice>(`${base}/${initialId}`)
      .then(fill)
      .catch((e: Error) => setError(e.message));
  }, [base, initialId, fill]);

  useEffect(() => {
    if (!copyFrom || initialId) return;
    api<Invoice>(`${base}/${copyFrom}`)
      .then((inv) => {
        fill({
          ...inv,
          doc_number: "",
          doc_date: today(),
          is_posted: false,
          lines: inv.lines.map((l) => ({ ...l, fixed_asset_id: null })),
        });
        setVersion(null);
        setDirty(true);
        setInfo(
          "Copie: completați numărul facturii furnizorului și verificați data și rândurile.",
        );
      })
      .catch((e: Error) => setError(e.message));
  }, [base, copyFrom, initialId, fill]);

  useEffect(() => {
    api<{ id: string; code: string; name: string; is_active: boolean }[]>(
      `/organizations/${orgId}/stocks/items`,
    )
      .then((items) => setStockItems(items.filter((i) => i.is_active)))
      .catch(() => setStockItems([]));
  }, [orgId]);

  useEffect(() => {
    api<{ rates: string[] }>(`${base}/vat-rates?on_date=${docDate}`)
      .then((r) => setVatRates(r.rates.map((v) => Number(v).toFixed(2))))
      .catch(() => setVatRates([]));
  }, [base, docDate]);

  useEffect(() => {
    updateTab(currentTab, { dirty });
  }, [dirty, currentTab, updateTab]);

  const touch = () => {
    setDirty(true);
    setInfo(null);
  };
  const setRow = (key: number, patch: Partial<Row>) => {
    touch();
    setRows((rs) =>
      rs.map((r) => {
        if (r.key !== key) return r;
        const next = { ...r, ...patch };
        // cantitate × preț → suma (se poate corecta manual)
        if (
          ("quantity" in patch || "unit_price" in patch) &&
          next.quantity &&
          next.unit_price
        ) {
          const q = Number(next.quantity.replace(",", "."));
          const p = Number(next.unit_price.replace(",", "."));
          if (!Number.isNaN(q) && !Number.isNaN(p)) next.amount = money(q * p);
        }
        return next;
      }),
    );
  };

  const total = rows.reduce(
    (s, r) => s + Number(parseAmount(r.amount) ?? 0),
    0,
  );

  function body() {
    const lines = rows.filter((r) => r.description.trim() || r.amount.trim());
    if (!docNumber.trim()) throw new Error("Completați numărul facturii");
    if (!counterpartyId) throw new Error("Alegeți furnizorul");
    if (lines.length === 0) throw new Error("Adăugați cel puțin un rând");
    return {
      doc_number: splitNumber(docNumber).number,
      series: splitNumber(docNumber).series,
      doc_date: docDate,
      counterparty_id: counterpartyId,
      version,
      lines: lines.map((r, i) => {
        const amount = parseAmount(r.amount);
        if (!r.description.trim())
          throw new Error(`Rândul ${i + 1}: completați denumirea`);
        if (!amount || Number(amount) <= 0)
          throw new Error(`Rândul ${i + 1}: suma trebuie să fie pozitivă`);
        return {
          description: r.description.trim(),
          line_kind: r.line_kind,
          quantity: r.quantity ? r.quantity.replace(",", ".") : null,
          unit_price: r.unit_price ? r.unit_price.replace(",", ".") : null,
          amount,
          budget_line_id: r.budget_line_id || null,
          cost_item_id: r.cost_item_id || null,
          account_id: r.account_id || null,
          put_into_use: r.put_into_use,
          stock_item_id: isStock(r) && r.stock_item_id ? r.stock_item_id : null,
          // furnizor neplătitor de TVA: fără TVA (câmpul nu se cere și nu se trimite)
          vat_rate: supplierPaysVat && r.vat_rate !== "" ? r.vat_rate : null,
        };
      }),
    };
  }

  /** Salvează și întoarce id-ul documentului. */
  async function save(): Promise<string> {
    const payload = body();
    const inv = documentId
      ? await api<Invoice>(`${base}/${documentId}`, {
          method: "PUT",
          body: payload,
        })
      : await api<Invoice>(base, { method: "POST", body: payload });
    fill(inv);
    await activity.save(inv.document_id);
    if (!documentId) {
      const id = `invoice:${inv.document_id}`;
      updateTab(currentTab, { id, params: { documentId: inv.document_id } });
      setCurrentTab(id);
      setDocumentId(inv.document_id);
    }
    updateTab(documentId ? currentTab : `invoice:${inv.document_id}`, {
      title: `Factură primită ${joinNumber(inv.series, inv.doc_number)}`,
    });
    notifyDocumentsChanged("invoices");
    return inv.document_id;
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

  const onSave = () =>
    run(async () => {
      await save();
      setInfo("Salvat.");
    });

  const onPost = (close: boolean) =>
    run(async () => {
      const id = dirty || !documentId ? await save() : documentId;
      const result = await api<{
        warnings: BudgetWarning[];
        threshold_warnings?: ThresholdWarning[];
      }>(`${base}/${id}/post`, { method: "POST" });
      setThresholds(result.threshold_warnings ?? []);
      fill(await api<Invoice>(`${base}/${id}`));
      notifyDocumentsChanged("invoices");
      setWarnings(result.warnings);
      // cu depășire de buget fila rămâne deschisă, ca avertismentul să fie văzut
      if (
        close &&
        result.warnings.length === 0 &&
        !(result.threshold_warnings ?? []).length
      )
        closeTab(`invoice:${id}`, { force: true });
      else setInfo("Înregistrat.");
    });

  // propunerea de la prag: rândurile peste prag din 213 trec la mijloace fixe (121.3), apoi se înregistrează din nou
  const onToFixedAsset = () =>
    run(async () => {
      const inv = await api<Invoice>(`${base}/${documentId}`);
      await api(`${base}/${documentId}/unpost`, { method: "POST" });
      let moved = 0;
      for (const w of thresholds) {
        const line = inv.lines.find(
          (l) =>
            l.description === w.description &&
            Number(l.amount) === Number(w.amount),
        );
        if (line?.id) {
          await api(`${base}/${documentId}/lines/${line.id}/to-fixed-asset`, {
            method: "POST",
          });
          moved += 1;
        }
      }
      fill(await api<Invoice>(`${base}/${documentId}`));
      notifyDocumentsChanged("invoices");
      setThresholds([]);
      setWarnings([]);
      setInfo(
        `${moved} rând(uri) trecut(e) la mijloace fixe (121.3). Înregistrați din nou factura, apoi întocmiți actul de dare în exploatare ` +
          "(formează și fondul de imobilizări).",
      );
    });

  const onUnpost = () =>
    run(async () => {
      await api(`${base}/${documentId}/unpost`, { method: "POST" });
      fill(await api<Invoice>(`${base}/${documentId}`));
      notifyDocumentsChanged("invoices");
      setWarnings([]);
      setThresholds([]);
      setInfo("Înregistrarea a fost anulată; documentul se poate modifica.");
    });

  const onDtKt = () =>
    run(async () => {
      const id = dirty || !documentId ? await save() : documentId;
      openTab({
        id: `dtkt:${id}`,
        title: `Dt/Kt: ${docNumber}`,
        kind: "dtkt",
        params: { route: "invoices", documentId: id },
      });
    });

  const onPay = () => {
    if (!documentId) return;
    openTab({
      id: newId("payment"),
      title: "Ordin de plată (nou)",
      kind: "payment",
      params: { invoiceId: documentId },
    });
  };

  const counterparties = [...catalogs.counterparties, ...extraCounterparties];
  // coloanele rar folosite apar doar la cerere sau când au deja valori (ca să nu încarce formularul)
  const advanced =
    showAdvanced || rows.some((r) => r.cost_item_id || r.account_id);
  const hasAssets = rows.some(
    (r) =>
      r.line_kind === "fixed_asset" ||
      r.line_kind === "low_value_item" ||
      r.fixed_asset_id,
  );
  const supplier = counterparties.find((c) => c.id === counterpartyId);
  const hasGrants = catalogs.grants.length > 0;
  const supplierPaysVat = Boolean(
    supplier?.vat_code?.trim() || supplier?.vat_payer,
  );
  const hasStock = stockItems.length > 0 && rows.some(isStock);
  const accounts = catalogs.accounts.filter((a) => !a.is_group);
  const ro = posted || busy;

  return (
    <div
      onKeyDown={(e) => {
        if (e.ctrlKey && e.key === "Enter") {
          e.preventDefault();
          if (!posted) onPost(true);
        } else if (e.ctrlKey && e.key.toLowerCase() === "s") {
          e.preventDefault();
          if (!posted) onSave();
        }
      }}
    >
      <h1>
        Factură primită{" "}
        {documentId ? `${docNumber} din ${day(docDate)}` : "(nouă)"}
        {posted && <span className="badge ok">înregistrată</span>}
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
            <button className="b" onClick={onSave} disabled={busy}>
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
        <button className="b" onClick={onPay} disabled={!documentId || busy}>
          Plătește
        </button>
        <OriginalButton
          orgId={orgId}
          documentId={documentId}
          canAttach={can(role, POSTING_ROLES)}
        />
        {sellerIsPerson && (
          <button
            className="b"
            disabled={!documentId}
            title="Formular tipizat (Ordinul MF nr. 130/2010), la cumpărarea mărfurilor de la o persoană fizică"
            onClick={() => setActOpen((v) => !v)}
          >
            Act de achiziție
          </button>
        )}
      </div>
      {actOpen && documentId && sellerIsPerson && (
        <div className="panel act-form">
          <b>Act de achiziție a mărfurilor</b> — cumpărare de la o persoană
          fizică. Rândurile și vânzătorul se iau din factură.
          <div className="grid4">
            <label>
              Seria
              <input
                value={act.series}
                onChange={(e) => setAct({ ...act, series: e.target.value })}
              />
            </label>
            <label>
              Contractul nr.
              <input
                value={act.contract_no}
                onChange={(e) =>
                  setAct({ ...act, contract_no: e.target.value })
                }
              />
            </label>
            <label>
              din
              <input
                value={act.contract_date}
                onChange={(e) =>
                  setAct({ ...act, contract_date: e.target.value })
                }
              />
            </label>
            <label>
              Primit mărfuri (numele)
              <input
                value={act.received_by}
                onChange={(e) =>
                  setAct({ ...act, received_by: e.target.value })
                }
              />
            </label>
            <label>
              Buletinul / adresa vânzătorului
              <input
                value={act.seller_details}
                onChange={(e) =>
                  setAct({ ...act, seller_details: e.target.value })
                }
              />
            </label>
            <label>
              Reținere la buget, lei
              <input
                inputMode="decimal"
                value={act.withheld}
                onChange={(e) => setAct({ ...act, withheld: e.target.value })}
              />
            </label>
            <label>
              Avansuri achitate, lei
              <input
                inputMode="decimal"
                value={act.advances}
                onChange={(e) => setAct({ ...act, advances: e.target.value })}
              />
            </label>
          </div>
          <button
            className="b primary"
            onClick={() => {
              const withheld = parseAmount(act.withheld || "0");
              const advances = parseAmount(act.advances || "0");
              if (withheld === null || advances === null) {
                setError("Reținerea și avansul: sume în lei, de ex. 15,60");
                return;
              }
              const q = new URLSearchParams({ ...act, withheld, advances });
              openFile(`${base}/${documentId}/print/purchase-act?${q}`).catch(
                (e) => setError(String(e)),
              );
            }}
          >
            Tipărește actul
          </button>
        </div>
      )}
      <WhyNote orgId={orgId} documentId={documentId} version={busy ? 0 : 1} />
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
      {thresholds.length > 0 && (
        <div className="hint warn" role="status">
          <b>Prag mijloc fix depășit:</b>
          {thresholds.map((w) => (
            <div key={w.line_no}>
              • Rândul {w.line_no}
              {w.description ? ` („${w.description}”)` : ""}: {money(w.amount)}{" "}
              lei în {w.account} (prag {money(w.threshold)} lei). {w.proposal}.
            </div>
          ))}
          {documentId && (
            <button className="b" onClick={onToFixedAsset}>
              Treci la mijloace fixe (anulează înregistrarea)
            </button>
          )}
        </div>
      )}
      {warnings.length > 0 && (
        <div className="hint warn" role="status">
          <b>Depășire de buget:</b>
          {warnings.map((w) => (
            <div key={w.budget_line_id}>
              • {w.label}: cheltuit {money(w.spent)} din {money(w.planned)},
              peste buget {money(w.over)}
            </div>
          ))}
          Suma peste buget nu e deductibilă (ONG17). Documentul a fost
          înregistrat.
        </div>
      )}

      <div className="form">
        <label htmlFor={`${tabId}-cp`}>Furnizor</label>
        <CounterpartyField
          id={`${tabId}-cp`}
          value={counterpartyId}
          options={counterparties}
          disabled={ro}
          onChange={(id) => (
            touch(),
            setCounterpartyId(id),
            setRows((rs) => {
              // furnizor plătitor de TVA: cota standard implicită; altfel fără TVA
              const c = counterparties.find((x) => x.id === id);
              const pays = Boolean(c?.vat_code?.trim() || c?.vat_payer);
              const std = vatRates.length
                ? String(Math.max(...vatRates.map(Number)).toFixed(2))
                : "";
              return rs.map((r) => ({ ...r, vat_rate: pays ? std : "" }));
            })
          )}
          onCreated={(cp) => {
            setExtraCounterparties((x) => [...x, cp]);
            touch();
            setCounterpartyId(cp.id);
          }}
        />
        <label htmlFor={`${tabId}-nr`}>Seria și numărul facturii</label>
        <input
          id={`${tabId}-nr`}
          placeholder="ex. EAA1234567 — cu literele de la început"
          value={docNumber}
          disabled={ro}
          onChange={(e) => (touch(), setDocNumber(e.target.value))}
        />
        <label htmlFor={`${tabId}-date`}>Data facturii</label>
        <input
          id={`${tabId}-date`}
          type="date"
          value={docDate}
          disabled={ro}
          onChange={(e) => (touch(), setDocDate(e.target.value))}
        />
        <label
          htmlFor={`${tabId}-act`}
          title="Nonprofit / economică: decide deductibilitatea și TVA. Implicit — cel din politica contabilă."
        >
          Genul de activitate
        </label>
        <ActivityKindSelect
          id={`${tabId}-act`}
          kinds={activity.kinds}
          value={activity.kindId}
          disabled={ro}
          onChange={(v) => (touch(), activity.setKindId(v))}
        />
      </div>

      <div className="inner-tabs">
        <span className="on">Rânduri ({rows.length})</span>
      </div>
      {!posted && (
        <div className="hint">
          O singură factură pentru tot: fiecare rând are <b>tipul</b> lui.
          Pentru „Mijloc fix” fișa se creează automat la înregistrare, iar
          amortizarea începe din luna următoare. Contul gol = contul din regula
          de înregistrare.
        </div>
      )}
      {!ro && (
        <div className="bar">
          <button
            className="b"
            onClick={() => (
              touch(),
              setRows((r) => [
                ...r,
                {
                  ...emptyRow(),
                  vat_rate:
                    supplierPaysVat && vatRates.length
                      ? Math.max(...vatRates.map(Number)).toFixed(2)
                      : "",
                },
              ])
            )}
          >
            Adaugă
          </button>
          <Checkbox
            label="arată articolul și contul (avansat)"
            checked={advanced}
            onChange={(e) => setShowAdvanced(e.target.checked)}
          />
        </div>
      )}
      <div className="table-scroll">
        <table className="grid edit">
          <thead>
            <tr>
              <th>N</th>
              <th>Denumire</th>
              <th title="Ce se cumpără: servicii, materiale, mijloc fix... — decide contul și dacă se creează fișa MF">
                Tip rând
              </th>
              <th className="num">Cant.</th>
              <th className="num">Preț</th>
              <th className="num">Suma</th>
              {hasGrants && (
                <th title="Grantul și linia de buget din care se acoperă cheltuiala">
                  Linie de buget
                </th>
              )}
              {advanced && (
                <th title="Articolul de cheltuieli (rândul din 5-CON); gol = cel din linia de buget">
                  Articol
                </th>
              )}
              {advanced && (
                <th title="Contul de cheltuieli/stocuri; gol = contul din regula de înregistrare">
                  Cont
                </th>
              )}
              {supplierPaysVat && (
                <th title="Cota TVA inclusă în sumă; „Fără TVA” sau „Scutit” dacă nu se aplică">
                  TVA
                </th>
              )}
              {hasStock && (
                <th title="Articolul din nomenclatorul stocurilor: costul mediu se calculează pe el, iar la vânzare costul trece singur pe 711">
                  Articol stoc
                </th>
              )}
              {hasAssets && (
                <th title="Bifat: mijlocul fix / OMVSD se dă în exploatare la înregistrare">
                  În exploatare
                </th>
              )}
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={r.key}>
                <td>{i + 1}</td>
                <td>
                  <input
                    aria-label={`Denumire rând ${i + 1}`}
                    value={r.description}
                    disabled={ro}
                    onChange={(e) =>
                      setRow(r.key, { description: e.target.value })
                    }
                  />
                </td>
                <td>
                  {ro ? (
                    <span className={`tag ${KIND_TAG[r.line_kind]}`}>
                      {LINE_KIND_LABELS[r.line_kind]}
                    </span>
                  ) : (
                    <select
                      aria-label={`Tip rând ${i + 1}`}
                      value={r.line_kind}
                      onChange={(e) =>
                        setRow(r.key, {
                          line_kind: e.target.value as LineKind,
                          // MF cumpărat intră în investiții (121.3); darea în exploatare se face cu actul
                          ...(e.target.value === "fixed_asset"
                            ? { put_into_use: false }
                            : {}),
                        })
                      }
                    >
                      {Object.entries(LINE_KIND_LABELS).map(([v, l]) => (
                        <option key={v} value={v}>
                          {l}
                        </option>
                      ))}
                    </select>
                  )}
                </td>
                <td className="num">
                  <input
                    aria-label={`Cantitate rând ${i + 1}`}
                    className="num"
                    value={r.quantity}
                    disabled={ro}
                    onChange={(e) =>
                      setRow(r.key, { quantity: e.target.value })
                    }
                    style={{ width: 60 }}
                  />
                </td>
                <td className="num">
                  <input
                    aria-label={`Preț rând ${i + 1}`}
                    className="num"
                    value={r.unit_price}
                    disabled={ro}
                    onChange={(e) =>
                      setRow(r.key, { unit_price: e.target.value })
                    }
                    style={{ width: 80 }}
                  />
                </td>
                <td className="num">
                  <input
                    aria-label={`Suma rând ${i + 1}`}
                    className="num"
                    value={r.amount}
                    disabled={ro}
                    onChange={(e) => setRow(r.key, { amount: e.target.value })}
                    onBlur={() =>
                      parseAmount(r.amount) &&
                      setRows((rs) =>
                        rs.map((x) =>
                          x.key === r.key
                            ? { ...x, amount: money(parseAmount(x.amount)) }
                            : x,
                        ),
                      )
                    }
                    style={{ width: 100 }}
                  />
                </td>
                {hasGrants && (
                  <td>
                    <BudgetLineSelect
                      label={`Linie de buget rând ${i + 1}`}
                      grants={catalogs.grants}
                      value={r.budget_line_id}
                      disabled={ro}
                      onChange={(v) => setRow(r.key, { budget_line_id: v })}
                    />
                  </td>
                )}
                {advanced && (
                  <td>
                    <select
                      aria-label={`Articol de cheltuieli rând ${i + 1}`}
                      value={r.cost_item_id}
                      disabled={ro}
                      onChange={(e) =>
                        setRow(r.key, { cost_item_id: e.target.value })
                      }
                    >
                      <option value="">
                        {r.budget_line_id ? "din linia de buget" : "—"}
                      </option>
                      {catalogs.costItems.map((c) => (
                        <option
                          key={c.id}
                          value={c.id}
                          title={
                            c.con5_article ? `5-CON ${c.con5_article}` : ""
                          }
                        >
                          {c.name}
                        </option>
                      ))}
                    </select>
                  </td>
                )}
                {advanced && (
                  <td>
                    <select
                      aria-label={`Cont rând ${i + 1}`}
                      value={r.account_id}
                      disabled={ro}
                      onChange={(e) =>
                        setRow(r.key, { account_id: e.target.value })
                      }
                    >
                      <option value="">după regulă</option>
                      <AccountOptions accounts={accounts} names={false} />
                    </select>
                  </td>
                )}
                {supplierPaysVat && (
                  <td>
                    <select
                      aria-label={`Cota TVA rând ${i + 1}`}
                      value={r.vat_rate}
                      disabled={ro}
                      onChange={(e) =>
                        setRow(r.key, { vat_rate: e.target.value })
                      }
                    >
                      <option value="">Fără TVA</option>
                      <option value="0.00">Scutit (0%)</option>
                      {vatRates
                        .filter((v) => Number(v) > 0)
                        .map((v) => (
                          <option key={v} value={v}>
                            {Number(v)}%
                          </option>
                        ))}
                    </select>
                  </td>
                )}
                {hasStock && (
                  <td>
                    {isStock(r) && (
                      <select
                        aria-label={`Articol stoc rând ${i + 1}`}
                        value={r.stock_item_id}
                        disabled={ro}
                        onChange={(e) =>
                          setRow(r.key, { stock_item_id: e.target.value })
                        }
                      >
                        <option value="">—</option>
                        {stockItems.map((it) => (
                          <option key={it.id} value={it.id}>
                            {it.code} {it.name}
                          </option>
                        ))}
                      </select>
                    )}
                  </td>
                )}
                {hasAssets && (
                  <td>
                    {(r.line_kind === "fixed_asset" ||
                      r.line_kind === "low_value_item") && (
                      <Checkbox
                        aria-label={`Dat în exploatare rând ${i + 1}`}
                        checked={r.put_into_use}
                        disabled={ro}
                        onChange={(e) =>
                          setRow(r.key, { put_into_use: e.target.checked })
                        }
                      />
                    )}
                    {r.fixed_asset_id && (
                      <span className="ok"> → fișa MF creată</span>
                    )}
                  </td>
                )}
                <td>
                  {!ro && rows.length > 1 && (
                    <button
                      className="x-btn"
                      aria-label={`Șterge rândul ${i + 1}`}
                      onClick={() => (
                        touch(),
                        setRows((rs) => rs.filter((x) => x.key !== r.key))
                      )}
                    >
                      ×
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="totals">
        <span>
          Total: <b>{money(total)}</b> lei
        </span>
      </div>
      <p className="footer-note">
        <span className="kbd">Ctrl+Enter</span> înregistrează și închide ·{" "}
        <span className="kbd">Ctrl+S</span> salvează ·{" "}
        <span className="kbd">Esc</span> închide fila
      </p>
    </div>
  );
}
