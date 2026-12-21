import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../../api/client";
import { useCatalogs } from "../../catalog/useCatalogs";
import { Checkbox } from "../../components/Checkbox";
import { day, money, parseAmount, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { useIsNgo } from "../../lib/useIsNgo";
import { useVatPayer } from "../../lib/useVatPayer";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";

interface Line {
  description: string;
  amount: string;
  vat_rate: string;
  vat_deductible: boolean;
  vat_regime: string;
  counterparty_id: string;
  revenue_type: string;
}
interface Doc {
  document_id: string;
  kind: string;
  kind_label: string;
  posts: boolean;
  doc_number: string;
  doc_date: string;
  counterparty_name: string | null;
  counterparty_id: string | null;
  currency: string;
  exchange_rate: string | null;
  payload: Record<string, string>;
  net: string;
  vat: string;
  gross: string;
  status: string;
  is_posted: boolean;
  lines: (Line & { id: string })[];
}
interface Preview {
  debit_account: string;
  credit_account: string;
  amount: string;
  description: string | null;
}
const emptyLine = (): Line => ({
  description: "",
  amount: "",
  vat_rate: "0",
  vat_deductible: true,
  vat_regime: "taxable",
  counterparty_id: "",
  revenue_type: "economic",
});

const SIGNED = new Set(["intake_adjustment", "sales_adjustment"]);
const NO_HEADER_CP = new Set([
  "retail_sale",
  "multi_service_sale",
  "inventory_act",
  "power_of_attorney",
]);
const SALES = new Set([
  "multi_service_sale",
  "sales_adjustment",
  "commission_sale",
  "retail_sale",
]);
const PRINCIPAL = new Set(["commission_purchase", "commission_sale"]);
const PURCHASE = new Set([
  "additional_costs",
  "supplier_return",
  "intake_adjustment",
  "import_goods",
  "commission_purchase",
  "payment_invoice_in",
  "advance_offset_given",
  "vat_advance_given",
]);
const SUBTYPES: Record<string, string> = {
  write_off: "Scoatere din evidență (creanță nerecuperabilă)",
  offset: "Compensare datorii / creanțe",
  reclass: "Reclasificare Dt/Kt",
};

/** Ecran generic pentru documentele lotului L2 (achiziții, vânzări, decontări): listă + formular + Dt/Kt + înregistrare. */
export function L2Docs({ kind }: { kind: string }) {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const base = `/organizations/${orgId}/l2`;
  const editable = can(role, POSTING_ROLES);
  const isNgo = useIsNgo(orgId);
  const vatPayer = useVatPayer(orgId);
  const { busy, error, info, run, setError } = useAction();
  const [rows, setRows] = useState<Doc[]>([]);
  // fără TVA în niciun document (neplătitor): fără coloanele TVA
  const hasVat = rows.some((d) => Number(d.vat) !== 0);
  const [editing, setEditing] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [date, setDate] = useState(today());
  const [cp, setCp] = useState("");
  const [currency, setCurrency] = useState("MDL");
  const [rate, setRate] = useState("");
  const [lines, setLines] = useState<Line[]>([emptyLine()]);
  // vânzările plătitorului de TVA: rândul nou vine cu cota standard
  const [stdRate, setStdRate] = useState("0");
  useEffect(() => {
    if (!vatPayer || PURCHASE.has(kind)) return;
    api<{ rates: string[] }>(`/organizations/${orgId}/invoices/vat-rates`)
      .then((r) => {
        const std = r.rates.length
          ? String(Math.max(...r.rates.map(Number)))
          : "0";
        setStdRate(std);
        setLines((ls) =>
          ls.map((l) =>
            !l.amount && Number(l.vat_rate) === 0 ? { ...l, vat_rate: std } : l,
          ),
        );
      })
      .catch(() => undefined);
  }, [orgId, kind, vatPayer]);
  const newLine = (): Line => ({ ...emptyLine(), vat_rate: stdRate });
  // neplătitor de TVA (vânzări): fără cota TVA, dacă nu e deja pusă pe un rând
  const showVat =
    PURCHASE.has(kind) ||
    vatPayer !== false ||
    lines.some((l) => Number(l.vat_rate) > 0);
  const [payload, setPayload] = useState<Record<string, string>>({});
  const [preview, setPreview] = useState<Preview[] | null>(null);
  const [label, setLabel] = useState(kind);
  const [posts, setPosts] = useState(true);

  const load = useCallback(() => {
    api<Doc[]>(`${base}/docs?kind=${kind}`)
      .then(setRows)
      .catch((e: Error) => setError(e.message));
  }, [base, kind, setError]);
  useEffect(load, [load]);
  useEffect(() => {
    api<{ kinds: { kind: string; label: string; posts: boolean }[] }>(
      `${base}/meta`,
    )
      .then((m) => {
        const k = m.kinds.find((x) => x.kind === kind);
        if (k) {
          setLabel(k.label);
          setPosts(k.posts);
        }
      })
      .catch(() => undefined);
  }, [base, kind]);

  const reset = () => {
    setEditing(null);
    setDate(today());
    setCp("");
    setCurrency("MDL");
    setRate("");
    setLines([newLine()]);
    setPayload({});
    setPreview(null);
  };
  const edit = (d: Doc) => {
    setEditing(d.document_id);
    setOpen(true);
    setDate(d.doc_date);
    setCp(d.counterparty_id ?? "");
    setCurrency(d.currency || "MDL");
    setRate(d.exchange_rate ?? "");
    setPayload(
      Object.fromEntries(
        Object.entries(d.payload ?? {}).map(([k, v]) => [k, String(v)]),
      ),
    );
    setLines(
      d.lines.map((l) => ({
        ...l,
        amount: String(l.amount),
        vat_rate: String(l.vat_rate),
        counterparty_id: l.counterparty_id ?? "",
        revenue_type: l.revenue_type ?? "economic",
      })),
    );
    setPreview(null);
  };
  const setLine = (i: number, patch: Partial<Line>) =>
    setLines((ls) => ls.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  const setP = (k: string, v: string) => setPayload((p) => ({ ...p, [k]: v }));

  const body = () => {
    const out = lines
      .filter((l) => l.description.trim() || l.amount)
      .map((l) => {
        const amount = SIGNED.has(kind)
          ? l.amount.replace(",", ".").trim()
          : parseAmount(l.amount);
        if (!l.description.trim() || !amount || Number(amount) === 0)
          throw new Error("Fiecare rând cere descriere și sumă");
        return {
          description: l.description.trim(),
          amount,
          vat_rate: l.vat_rate || "0",
          vat_deductible: l.vat_deductible,
          vat_regime: SALES.has(kind) ? l.vat_regime : "taxable",
          counterparty_id: l.counterparty_id || null,
          revenue_type:
            kind === "multi_service_sale" || kind === "retail_sale"
              ? l.revenue_type
              : null,
        };
      });
    const pl = Object.fromEntries(
      Object.entries(payload).filter(([, v]) => v !== ""),
    );
    return {
      kind,
      doc_date: date,
      counterparty_id: cp || null,
      currency,
      exchange_rate: currency !== "MDL" ? rate || null : null,
      payload: pl,
      lines: out,
    };
  };
  const save = (andPost = false) =>
    run(async () => {
      const b = body();
      const saved = await api<Doc>(
        editing ? `${base}/docs/${editing}` : `${base}/docs`,
        { method: editing ? "PUT" : "POST", body: b },
      );
      if (andPost && posts)
        await api(`${base}/docs/${saved.document_id}/post`, { method: "POST" });
      reset();
      setOpen(false);
      load();
      return andPost && posts
        ? "Documentul a fost salvat și înregistrat."
        : "Documentul a fost salvat.";
    });
  const exportEfactura = (d: Doc) =>
    run(async () => {
      const msgs = await api<unknown[]>(
        `/organizations/${orgId}/efactura/sales/${d.document_id}/export-all`,
        { method: "POST" },
      );
      return `${msgs.length} XML e-Factura generate (vezi „e-Factura emise”, câte unul pe client).`;
    });

  const act = (
    d: Doc,
    what:
      | "post"
      | "unpost"
      | "preview"
      | "convert-to-invoice"
      | "generate-adjustments"
      | "delete",
  ) =>
    run(async () => {
      if (what === "delete") {
        await api(`${base}/docs/${d.document_id}`, { method: "DELETE" });
      } else if (what === "preview") {
        setPreview(
          await api<Preview[]>(`${base}/docs/${d.document_id}/preview`, {
            method: "POST",
          }),
        );
        return;
      } else {
        await api(`${base}/docs/${d.document_id}/${what}`, { method: "POST" });
      }
      load();
      return "Gata.";
    });

  const total = useMemo(
    () =>
      lines.reduce((s, l) => s + (Number(l.amount.replace(",", ".")) || 0), 0),
    [lines],
  );
  const cps = catalogs.counterparties ?? [];
  const cpOptions = (
    <>
      <option value="">— alegeți —</option>
      {cps.map((c) => (
        <option key={c.id} value={c.id}>
          {c.name} {c.idno ?? ""}
        </option>
      ))}
    </>
  );
  const accountOptions = (
    <>
      <option value="">— alegeți —</option>
      {catalogs.accounts
        .filter((a) => !a.is_group)
        .map((a) => (
          <option key={a.id} value={a.id}>
            {a.code} {a.name}
          </option>
        ))}
    </>
  );

  return (
    <>
      <h1>{label}</h1>
      <ReadOnlyNote
        show={!editable}
        what="documentele le înregistrează contabilul"
      />
      <Messages error={error} info={info} />
      {editable && !open && (
        <div className="bar">
          <button
            className="b primary"
            onClick={() => {
              reset();
              setOpen(true);
            }}
          >
            Document nou
          </button>
        </div>
      )}
      {editable && open && (
        <details className="add" open>
          <summary>{editing ? "Modificare" : "+ Document nou"}</summary>
          <div className="form">
            <label htmlFor="l2-date">Data</label>
            <input
              id="l2-date"
              type="date"
              value={date}
              onChange={(e) => setDate(e.target.value)}
            />
            {!NO_HEADER_CP.has(kind) && (
              <>
                <label htmlFor="l2-cp">
                  {PURCHASE.has(kind) ? "Furnizor" : "Contrapartidă"}
                </label>
                <select
                  id="l2-cp"
                  value={cp}
                  onChange={(e) => setCp(e.target.value)}
                >
                  {cpOptions}
                </select>
              </>
            )}
            {PRINCIPAL.has(kind) && (
              <>
                <label htmlFor="l2-pr">Comitent</label>
                <select
                  id="l2-pr"
                  value={payload.principal_id ?? ""}
                  onChange={(e) => setP("principal_id", e.target.value)}
                >
                  {cpOptions}
                </select>
              </>
            )}
            {kind === "commission_sale" && (
              <>
                <label htmlFor="l2-cr">Comision, %</label>
                <input
                  id="l2-cr"
                  className="num"
                  value={payload.commission_rate ?? ""}
                  onChange={(e) => setP("commission_rate", e.target.value)}
                />
                <label htmlFor="l2-cv">TVA pe comision, %</label>
                <input
                  id="l2-cv"
                  className="num"
                  value={payload.commission_vat_rate ?? ""}
                  onChange={(e) => setP("commission_vat_rate", e.target.value)}
                />
              </>
            )}
            {kind === "receivable_adjustment" && (
              <>
                <label htmlFor="l2-st">Tipul ajustării</label>
                <select
                  id="l2-st"
                  value={payload.subtype ?? ""}
                  onChange={(e) => setP("subtype", e.target.value)}
                >
                  <option value="">— alegeți —</option>
                  {Object.entries(SUBTYPES).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
                {payload.subtype === "reclass" && (
                  <>
                    <label htmlFor="l2-d">Debit (Dt)</label>
                    <select
                      id="l2-d"
                      value={payload.debit_account_id ?? ""}
                      onChange={(e) => setP("debit_account_id", e.target.value)}
                    >
                      {accountOptions}
                    </select>
                    <label htmlFor="l2-k">Credit (Kt)</label>
                    <select
                      id="l2-k"
                      value={payload.credit_account_id ?? ""}
                      onChange={(e) =>
                        setP("credit_account_id", e.target.value)
                      }
                    >
                      {accountOptions}
                    </select>
                  </>
                )}
              </>
            )}
            {kind === "import_goods" && (
              <>
                <label htmlFor="l2-cd">Taxă vamală (lei)</label>
                <input
                  id="l2-cd"
                  className="num"
                  value={payload.customs_duty ?? ""}
                  onChange={(e) => setP("customs_duty", e.target.value)}
                />
                <label htmlFor="l2-iv">TVA la import (lei)</label>
                <input
                  id="l2-iv"
                  className="num"
                  value={payload.import_vat ?? ""}
                  onChange={(e) => setP("import_vat", e.target.value)}
                />
                <label htmlFor="l2-ca">Cont de plată vamă / TVA</label>
                <select
                  id="l2-ca"
                  value={payload.customs_account_id ?? ""}
                  onChange={(e) => setP("customs_account_id", e.target.value)}
                >
                  {accountOptions}
                </select>
              </>
            )}
            {kind === "retail_sale" && (
              <>
                <label htmlFor="l2-ra">Încasare în contul</label>
                <select
                  id="l2-ra"
                  value={payload.receipt_account_id ?? ""}
                  onChange={(e) => setP("receipt_account_id", e.target.value)}
                >
                  <option value="">241 Casa (implicit)</option>
                  {catalogs.accounts
                    .filter((a) => !a.is_group)
                    .map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.code} {a.name}
                      </option>
                    ))}
                </select>
              </>
            )}
            {kind === "power_of_attorney" && (
              <>
                <label htmlFor="l2-pn">Persoana împuternicită</label>
                <input
                  id="l2-pn"
                  value={payload.person_name ?? ""}
                  onChange={(e) => setP("person_name", e.target.value)}
                />
                <label htmlFor="l2-vu">Valabilă până la</label>
                <input
                  id="l2-vu"
                  type="date"
                  value={payload.valid_until ?? ""}
                  onChange={(e) => setP("valid_until", e.target.value)}
                />
              </>
            )}
            <label htmlFor="l2-cur">Valuta</label>
            <input
              id="l2-cur"
              value={currency}
              maxLength={3}
              onChange={(e) => setCurrency(e.target.value.toUpperCase())}
            />
            {currency !== "MDL" && (
              <>
                <label htmlFor="l2-rate">Curs BNM</label>
                <input
                  id="l2-rate"
                  className="num"
                  value={rate}
                  onChange={(e) => setRate(e.target.value)}
                />
              </>
            )}
          </div>
          <table className="grid">
            <thead>
              <tr>
                <th>Descriere</th>
                {kind === "multi_service_sale" && <th>Client</th>}
                {(kind === "multi_service_sale" || kind === "retail_sale") && (
                  <th>Venit</th>
                )}
                <th className="num">
                  {kind === "retail_sale"
                    ? showVat
                      ? "Suma (cu TVA)"
                      : "Suma"
                    : SIGNED.has(kind)
                      ? "Suma (±)"
                      : showVat
                        ? "Suma fără TVA"
                        : "Suma"}
                </th>
                {showVat && <th className="num">TVA %</th>}
                {PURCHASE.has(kind) && <th>TVA deductibil</th>}
                {SALES.has(kind) && showVat && <th>Regim TVA</th>}
                <th />
              </tr>
            </thead>
            <tbody>
              {lines.map((l, i) => (
                <tr key={i}>
                  <td>
                    <input
                      aria-label="Descriere"
                      value={l.description}
                      onChange={(e) =>
                        setLine(i, { description: e.target.value })
                      }
                    />
                  </td>
                  {kind === "multi_service_sale" && (
                    <td>
                      <select
                        aria-label="Client"
                        value={l.counterparty_id}
                        onChange={(e) =>
                          setLine(i, { counterparty_id: e.target.value })
                        }
                      >
                        {cpOptions}
                      </select>
                    </td>
                  )}
                  {(kind === "multi_service_sale" ||
                    kind === "retail_sale") && (
                    <td>
                      <select
                        aria-label="Tip venit"
                        value={l.revenue_type}
                        onChange={(e) =>
                          setLine(i, { revenue_type: e.target.value })
                        }
                      >
                        <option value="economic">
                          {isNgo
                            ? "Activitate economică (618)"
                            : "Venituri din vânzări (611)"}
                        </option>
                        <option value="organization">
                          {isNgo
                            ? "Venituri ale organizației (617)"
                            : "Alte venituri operaționale (612)"}
                        </option>
                      </select>
                    </td>
                  )}
                  <td>
                    <input
                      aria-label="Suma"
                      className="num"
                      inputMode="decimal"
                      value={l.amount}
                      onChange={(e) => setLine(i, { amount: e.target.value })}
                    />
                  </td>
                  {showVat && (
                    <td>
                      <input
                        aria-label="TVA"
                        className="num"
                        value={l.vat_rate}
                        onChange={(e) =>
                          setLine(i, { vat_rate: e.target.value })
                        }
                      />
                    </td>
                  )}
                  {SALES.has(kind) && showVat && (
                    <td>
                      <select
                        aria-label="Regim TVA"
                        value={l.vat_regime}
                        onChange={(e) =>
                          setLine(i, {
                            vat_regime: e.target.value,
                            ...(e.target.value !== "taxable"
                              ? { vat_rate: "0" }
                              : {}),
                          })
                        }
                      >
                        <option value="taxable">Impozabilă</option>
                        <option value="zero">
                          Cota 0% (cu drept de deducere)
                        </option>
                        <option value="exempt">Fără drept de deducere</option>
                      </select>
                    </td>
                  )}
                  {PURCHASE.has(kind) && (
                    <td>
                      <Checkbox
                        label=""
                        checked={l.vat_deductible}
                        onChange={(e) =>
                          setLine(i, { vat_deductible: e.target.checked })
                        }
                      />
                    </td>
                  )}
                  <td>
                    {lines.length > 1 && (
                      <button
                        className="b"
                        onClick={() =>
                          setLines((ls) => ls.filter((_, j) => j !== i))
                        }
                      >
                        ×
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="bar">
            <button
              className="b"
              onClick={() => setLines((ls) => [...ls, newLine()])}
            >
              + Rând
            </button>
            <span className="num">Total: {money(total)}</span>
            <button className="b" onClick={() => save(false)} disabled={busy}>
              Salvează
            </button>
            {posts && (
              <button
                className="b primary"
                onClick={() => save(true)}
                disabled={busy}
              >
                Salvează și înregistrează
              </button>
            )}
            <button
              className="b"
              onClick={() => {
                reset();
                setOpen(false);
              }}
            >
              Renunță
            </button>
          </div>
        </details>
      )}
      {preview && (
        <section>
          <h2>Dt / Kt</h2>
          <table className="grid">
            <thead>
              <tr>
                <th>Dt</th>
                <th>Kt</th>
                <th className="num">Suma</th>
                <th>Descriere</th>
              </tr>
            </thead>
            <tbody>
              {preview.map((p, i) => (
                <tr key={i}>
                  <td>{p.debit_account}</td>
                  <td>{p.credit_account}</td>
                  <td className="num">{money(p.amount)}</td>
                  <td>{p.description}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
      <table className="grid">
        <thead>
          <tr>
            <th>Nr.</th>
            <th>Data</th>
            <th>Contrapartidă</th>
            {hasVat && (
              <>
                <th className="num">Fără TVA</th>
                <th className="num">TVA</th>
              </>
            )}
            <th className="num">Total</th>
            <th>Starea</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {rows.map((d) => (
            <tr key={d.document_id}>
              <td>{d.doc_number}</td>
              <td>{day(d.doc_date)}</td>
              <td>{d.counterparty_name ?? ""}</td>
              {hasVat && (
                <>
                  <td className="num">{money(d.net)}</td>
                  <td className="num">{money(d.vat)}</td>
                </>
              )}
              <td className="num">{money(d.gross)}</td>
              <td>
                {d.is_posted
                  ? "înregistrat"
                  : d.status === "converted"
                    ? "convertit"
                    : d.posts
                      ? "ciornă"
                      : "salvat"}
              </td>
              <td>
                {d.posts && (
                  <button
                    className="b"
                    onClick={() => act(d, "preview")}
                    disabled={busy}
                  >
                    Dt/Kt
                  </button>
                )}
                {editable && !d.is_posted && d.status !== "converted" && (
                  <button className="b" onClick={() => edit(d)}>
                    Modifică
                  </button>
                )}
                {editable && d.posts && !d.is_posted && (
                  <button
                    className="b primary"
                    onClick={() => act(d, "post")}
                    disabled={busy}
                  >
                    Înregistrează
                  </button>
                )}
                {editable && d.is_posted && (
                  <button
                    className="b"
                    onClick={() => act(d, "unpost")}
                    disabled={busy}
                  >
                    Anulează înregistrarea
                  </button>
                )}
                {editable &&
                  (kind === "payment_invoice_in" ||
                    kind === "payment_invoice_out") &&
                  d.status !== "converted" && (
                    <button
                      className="b"
                      onClick={() => act(d, "convert-to-invoice")}
                      disabled={busy}
                    >
                      Convertește în factură
                    </button>
                  )}
                {editable &&
                  d.is_posted &&
                  (kind === "multi_service_sale" ||
                    kind === "sales_adjustment") && (
                    <button
                      className="b"
                      onClick={() => exportEfactura(d)}
                      disabled={busy}
                    >
                      XML e-Factura
                    </button>
                  )}
                {editable && kind === "inventory_act" && (
                  <button
                    className="b"
                    onClick={() => act(d, "generate-adjustments")}
                    disabled={busy}
                  >
                    Generează ajustări
                  </button>
                )}
                {editable && !d.is_posted && d.status !== "converted" && (
                  <button
                    className="b"
                    onClick={() => act(d, "delete")}
                    disabled={busy}
                  >
                    Șterge
                  </button>
                )}
              </td>
            </tr>
          ))}
          {rows.length === 0 && (
            <tr>
              <td colSpan={hasVat ? 8 : 6}>Niciun document.</td>
            </tr>
          )}
        </tbody>
      </table>
    </>
  );
}
