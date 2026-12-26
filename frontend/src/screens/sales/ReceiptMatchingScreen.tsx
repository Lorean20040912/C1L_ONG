import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { useAction } from "../../lib/useAction";
import { day, money } from "../../lib/format";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

interface Allocation {
  invoice_id: string;
  invoice_document_id: string;
  ref: string;
  invoice_date: string | null;
  open: string;
  amount: string;
  reason: string;
}
interface Match {
  receipt_document_id: string;
  doc_number: string | null;
  doc_date: string | null;
  client: string | null;
  amount: string;
  free: string;
  purpose: string | null;
  is_posted: boolean;
  allocations: Allocation[];
  left: string;
}

/** Potrivirea încasărilor cu facturile emise: propunerea vine din destinație, sumă și vechime; bifați și legați. */
export function ReceiptMatchingScreen() {
  const { orgId, role } = useShell();
  const [rows, setRows] = useState<Match[]>([]);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const { busy, error, info, run } = useAction();
  const allowed = can(role, POSTING_ROLES);
  const url = `/organizations/${orgId}/sales/receipt-matching`;

  const load = useCallback(
    () =>
      run(async () => {
        const r = await api<Match[]>(url);
        setRows(r);
        setPicked(
          new Set(
            r
              .filter((x) => x.allocations.length)
              .map((x) => x.receipt_document_id),
          ),
        );
      }),
    [url, run],
  );
  useEffect(() => void load(), [load]);

  const apply = () =>
    run(async () => {
      const r = await api<{
        linked_receipts: number;
        linked_invoices: number;
        amount: string;
        remaining: Match[];
      }>(`${url}/apply`, {
        method: "POST",
        body: { receipt_document_ids: [...picked] },
      });
      setRows(r.remaining);
      setPicked(
        new Set(
          r.remaining
            .filter((x) => x.allocations.length)
            .map((x) => x.receipt_document_id),
        ),
      );
      return `Legate: ${r.linked_receipts} încasări cu ${r.linked_invoices} facturi, ${money(r.amount)}.`;
    });

  const withProposal = rows.filter((r) => r.allocations.length);
  return (
    <>
      <h1>Potrivirea încasărilor cu facturile</h1>
      <div className="hint">
        Încasările de la clienți (din extrasul bancar sau casă) care nu sunt
        încă legate de facturi. Programul propune factura: întâi cea al cărei
        număr e în destinația plății, apoi cea cu aceeași sumă, apoi cele mai
        vechi. Legarea nu schimbă înregistrările contabile — doar arată factura
        ca achitată. Ce rămâne nelegat e avans.
      </div>
      <div className="bar">
        {allowed && (
          <button
            className="b primary"
            disabled={busy || picked.size === 0}
            onClick={apply}
          >
            Leagă bifatele ({picked.size})
          </button>
        )}
        <button className="b" disabled={busy} onClick={load}>
          Reîmprospătează
        </button>
      </div>
      <Messages error={error} info={info} />
      <table className="grid">
        <thead>
          <tr>
            <th>
              {allowed && (
                <input
                  type="checkbox"
                  aria-label="Bifează tot"
                  checked={
                    withProposal.length > 0 &&
                    withProposal.every((r) => picked.has(r.receipt_document_id))
                  }
                  onChange={(e) =>
                    setPicked(
                      e.target.checked
                        ? new Set(
                            withProposal.map((r) => r.receipt_document_id),
                          )
                        : new Set(),
                    )
                  }
                />
              )}
            </th>
            <th>Încasarea</th>
            <th>Clientul</th>
            <th className="num">Nelegat</th>
            <th>Se leagă de</th>
            <th className="num">Rămâne avans</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.receipt_document_id}>
              <td>
                {allowed && r.allocations.length > 0 && (
                  <input
                    type="checkbox"
                    aria-label={`Bifează ${r.doc_number}`}
                    checked={picked.has(r.receipt_document_id)}
                    onChange={(e) => {
                      const n = new Set(picked);
                      if (e.target.checked) n.add(r.receipt_document_id);
                      else n.delete(r.receipt_document_id);
                      setPicked(n);
                    }}
                  />
                )}
              </td>
              <td>
                nr. {r.doc_number} din {day(r.doc_date)}
                {r.purpose && <div className="muted">{r.purpose}</div>}
              </td>
              <td>{r.client}</td>
              <td className="num">{money(r.free)}</td>
              <td>
                {r.allocations.length === 0 ? (
                  <span className="muted">
                    nicio factură deschisă a clientului
                  </span>
                ) : (
                  r.allocations.map((a) => (
                    <div key={a.invoice_id}>
                      <b>{a.ref}</b> din {day(a.invoice_date)} —{" "}
                      {money(a.amount)}
                      {a.amount !== a.open && (
                        <span className="muted"> din {money(a.open)}</span>
                      )}
                      <div className="muted">
                        <small>{a.reason}</small>
                      </div>
                    </div>
                  ))
                )}
              </td>
              <td className="num">{Number(r.left) > 0 ? money(r.left) : ""}</td>
            </tr>
          ))}
          {rows.length === 0 && (
            <tr>
              <td colSpan={6} className="muted">
                Toate încasările sunt legate de facturi.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </>
  );
}
