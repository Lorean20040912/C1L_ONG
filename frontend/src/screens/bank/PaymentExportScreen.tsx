import { useCallback, useEffect, useMemo, useState } from "react";
import { api, downloadFile } from "../../api/client";
import type { BankFormat, PaymentBatch, PaymentOrder } from "../../api/types";
import { useCatalogs } from "../../catalog/useCatalogs";
import { useAction } from "../../lib/useAction";
import { day, money } from "../../lib/format";
import { ibanInfo, prettyIban } from "../../lib/iban";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";
import { Checkbox } from "../../components/Checkbox";

interface Check {
  document_id: string;
  format_name: string | null;
  errors: string[];
  warnings: string[];
}

const STATUS: Record<string, string> = {
  draft: "de trimis",
  exported: "exportat",
  executed: "executat",
};

/** Exportul ordinelor de plată în bancă: fiecare ordin se verifică înainte (IBAN, cod fiscal, destinație…),
 *  formatul se alege după banca contului plătitor, fișierele se descarcă imediat. */
export function PaymentExportScreen() {
  const { orgId, role, openTab } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const [all, setAll] = useState<PaymentOrder[]>([]);
  const [batches, setBatches] = useState<PaymentBatch[]>([]);
  const [formats, setFormats] = useState<BankFormat[]>([]);
  const [formatId, setFormatId] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [force, setForce] = useState(false);
  const [checks, setChecks] = useState<Record<string, Check>>({});
  const { busy, error, info, run } = useAction();
  const allowed = can(role, POSTING_ROLES);
  // ordinele care încă nu au plecat în bancă; „exportă din nou” le arată și pe cele exportate
  const orders = useMemo(
    () =>
      all.filter(
        (o) => force || !["exported", "executed"].includes(o.bank_status ?? ""),
      ),
    [all, force],
  );

  const load = useCallback(() => {
    api<PaymentOrder[]>(`/organizations/${orgId}/payment-orders`)
      .then((rows) => setAll(rows.filter((o) => o.direction === "outgoing")))
      .catch(() => {});
    api<PaymentBatch[]>(`/organizations/${orgId}/payment-batches`)
      .then(setBatches)
      .catch(() => {});
  }, [orgId]);

  useEffect(() => {
    load();
    api<BankFormat[]>(
      `/organizations/${orgId}/bank-formats?direction=export_payments`,
    )
      .then(setFormats)
      .catch(() => {});
  }, [orgId, load]);

  // verificarea tuturor ordinelor din listă (ce ar respinge banca se vede înainte de export)
  useEffect(() => {
    if (!orders.length) return setChecks({});
    api<Check[]>(`/organizations/${orgId}/payment-batches/check`, {
      method: "POST",
      body: {
        document_ids: orders.map((o) => o.document_id),
        format_id: formatId || null,
        force,
      },
    })
      .then((rows) =>
        setChecks(Object.fromEntries(rows.map((c) => [c.document_id, c]))),
      )
      .catch(() => setChecks({}));
  }, [orgId, orders, formatId, force]);

  const ready = orders.filter(
    (o) => checks[o.document_id] && checks[o.document_id].errors.length === 0,
  );
  const pickedOrders = orders.filter((o) => picked.has(o.document_id));
  const blocked = pickedOrders.filter(
    (o) => (checks[o.document_id]?.errors.length ?? 0) > 0,
  );
  const total = pickedOrders.reduce((s, o) => s + Number(o.amount ?? 0), 0);

  const toggle = (id: string) =>
    setPicked((prev) => {
      const next = new Set(prev);
      if (!next.delete(id)) next.add(id);
      return next;
    });

  const exportNow = () =>
    run(async () => {
      if (picked.size === 0) throw new Error("Bifați ordinele de exportat");
      if (blocked.length)
        throw new Error(
          `Corectați mai întâi ordinele cu greșeli: ${blocked.map((o) => o.doc_number).join(", ")}`,
        );
      const created = await api<PaymentBatch[]>(
        `/organizations/${orgId}/payment-batches`,
        {
          method: "POST",
          body: {
            document_ids: [...picked],
            format_id: formatId || null,
            force,
          },
        },
      );
      for (const b of created)
        await downloadFile(
          `/organizations/${orgId}/payment-batches/${b.id}/file`,
          b.file_name ?? "plati.txt",
        );
      setPicked(new Set());
      load();
      const n = created.reduce((s, b) => s + (b.orders_count ?? 0), 0);
      const files =
        created.length === 1
          ? "Fișierul s-a descărcat"
          : `${created.length} fișiere (câte unul pe cont) s-au descărcat`;
      return `Gata: ${files} — ${n === 1 ? "un ordin" : `${n} ordine`}. Încărcați fișierul în Internet Banking al băncii (Import plăți).`;
    });

  const openOrder = (o: PaymentOrder) =>
    openTab({
      id: `payment:${o.document_id}`,
      title: `Ordin de plată ${o.doc_number ?? ""}`,
      kind: "payment",
      params: { documentId: o.document_id },
    });
  const payer = (id: string | null) =>
    catalogs.bankAccounts.find((b) => b.id === id);

  return (
    <>
      <h1>Export ordine de plată</h1>
      <Messages error={error} info={info} />
      {allowed && (
        <div className="bar">
          <select
            aria-label="Formatul băncii"
            value={formatId}
            onChange={(e) => setFormatId(e.target.value)}
          >
            <option value="">Formatul — după banca contului (automat)</option>
            {formats.map((f) => (
              <option key={f.id} value={f.id}>
                {f.bank_name} ({f.file_type})
              </option>
            ))}
          </select>
          <button
            className="b"
            disabled={!ready.length}
            onClick={() => setPicked(new Set(ready.map((o) => o.document_id)))}
          >
            Bifează cele corecte ({ready.length})
          </button>
          <Checkbox
            label="exportă din nou cele exportate"
            checked={force}
            onChange={(e) => setForce(e.target.checked)}
          />
          <button
            className="b primary"
            disabled={busy || picked.size === 0 || blocked.length > 0}
            onClick={exportNow}
          >
            Exportă și descarcă ({picked.size}
            {picked.size ? ` · ${money(String(total))}` : ""})
          </button>
        </div>
      )}
      <table className="grid">
        <thead>
          <tr>
            <th style={{ width: 24 }} />
            <th>Număr</th>
            <th>Data</th>
            <th>Beneficiar</th>
            <th>IBAN beneficiar</th>
            <th>Din contul</th>
            <th className="num">Suma</th>
            <th>Stare</th>
            <th>Verificare</th>
          </tr>
        </thead>
        <tbody>
          {orders.map((o) => {
            const c = checks[o.document_id];
            const ib = o.beneficiary_iban ? ibanInfo(o.beneficiary_iban) : null;
            const bank = payer(o.bank_account_id);
            return (
              <tr key={o.document_id}>
                <td>
                  <Checkbox
                    aria-label={`Ordin ${o.doc_number ?? ""}`}
                    checked={picked.has(o.document_id)}
                    onChange={() => toggle(o.document_id)}
                  />
                </td>
                <td>
                  <a
                    href="#"
                    onClick={(e) => (e.preventDefault(), openOrder(o))}
                  >
                    {o.doc_number}
                  </a>
                </td>
                <td>{day(o.doc_date)}</td>
                <td>{o.beneficiary_name}</td>
                <td
                  style={{ fontFamily: "monospace", whiteSpace: "nowrap" }}
                  title={ib?.bankName ?? ""}
                >
                  {ib ? (
                    prettyIban(ib.iban)
                  ) : (
                    <span className="bad">lipsește</span>
                  )}
                </td>
                <td title={bank?.iban}>
                  {bank?.bank_name ?? bank?.iban ?? ""}
                </td>
                <td className="num">
                  {money(o.amount)} {o.currency !== "MDL" ? o.currency : ""}
                </td>
                <td>{STATUS[o.bank_status ?? "draft"] ?? o.bank_status}</td>
                <td>
                  {!c ? (
                    <span className="muted">…</span>
                  ) : c.errors.length ? (
                    <>
                      {c.errors.map((e) => (
                        <div key={e} className="bad">
                          ✗ {e}
                        </div>
                      ))}
                      <button className="b" onClick={() => openOrder(o)}>
                        Corectează
                      </button>
                    </>
                  ) : (
                    <>
                      <span className="ok">
                        ✓ gata{c.format_name ? ` · ${c.format_name}` : ""}
                      </span>
                      {c.warnings.map((w) => (
                        <div key={w} className="muted">
                          ⚠ {w}
                        </div>
                      ))}
                    </>
                  )}
                </td>
              </tr>
            );
          })}
          {orders.length === 0 && (
            <tr>
              <td colSpan={9} className="muted">
                Nu sunt ordine de plată de exportat.
              </td>
            </tr>
          )}
        </tbody>
      </table>
      <div className="hint">
        Fiecare ordin se verifică: IBAN-urile (cifrele de control), codul fiscal
        de 13 cifre, denumirea, suma, destinația și numărul. Formatul se alege
        după banca contului plătitor: maib — DBF, OTP — DBF, FinComBank — XML,
        Victoriabank / Moldindconbank / ProCredit / Energbank — BS-Client.
        Plățile la trezorerie (IBAN cu TR) primesc codul tranzacției 101.
        Ordinele exportate se marchează „exportat”; la importul extrasului devin
        „executat”.
      </div>
      <section>
        <h2>Fișiere exportate</h2>
        <table className="grid">
          <thead>
            <tr>
              <th>Data</th>
              <th>Cont plătitor</th>
              <th>Fișier</th>
              <th className="num">Ordine</th>
              <th className="num">Total</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {batches.map((b) => (
              <tr key={b.id}>
                <td>{day(b.created_at)}</td>
                <td>
                  {payer(b.bank_account_id)?.bank_name ??
                    payer(b.bank_account_id)?.iban ??
                    ""}
                </td>
                <td>{b.file_name}</td>
                <td className="num">{b.orders_count}</td>
                <td className="num">{money(b.total_amount)}</td>
                <td>
                  <button
                    className="b"
                    onClick={() =>
                      run(() =>
                        downloadFile(
                          `/organizations/${orgId}/payment-batches/${b.id}/file`,
                          b.file_name ?? "export.txt",
                        ),
                      )
                    }
                  >
                    Descarcă
                  </button>
                </td>
              </tr>
            ))}
            {batches.length === 0 && (
              <tr>
                <td colSpan={6} className="muted">
                  Nu sunt fișiere.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </section>
    </>
  );
}
