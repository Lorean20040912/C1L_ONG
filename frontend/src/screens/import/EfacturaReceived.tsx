import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { useAction } from "../../lib/useAction";
import { day, money } from "../../lib/format";
import { useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

interface Received {
  message_id: string;
  efactura_id: string;
  document_id: string | null;
  doc_number: string | null;
  doc_date: string | null;
  supplier: string | null;
  supplier_idno: string | null;
  total: string | null;
  is_posted: boolean;
  lines: number;
  lines_without_account: number;
}

/** Facturile venite din e-Factura: furnizorul, suma, starea; verificați și înregistrați-le dintr-o dată. */
export function EfacturaReceived({
  allowed,
  reloadKey,
}: {
  allowed: boolean;
  reloadKey: number;
}) {
  const { orgId, openTab } = useShell();
  const [rows, setRows] = useState<Received[]>([]);
  const [onlyOpen, setOnlyOpen] = useState(true);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const { busy, error, info, run } = useAction();
  const base = `/organizations/${orgId}/efactura`;

  const load = useCallback(async () => {
    setRows(
      await api<Received[]>(`${base}/received?only_open=${onlyOpen}`).catch(
        () => [],
      ),
    );
    setPicked(new Set());
  }, [base, onlyOpen]);
  useEffect(() => void load(), [load, reloadKey]);

  const openable = rows.filter((r) => r.document_id && !r.is_posted);
  const open = (r: Received) =>
    r.document_id &&
    openTab({
      id: `invoice:${r.document_id}`,
      title: `Factură primită ${r.doc_number ?? ""}`,
      kind: "invoice",
      params: { documentId: r.document_id },
    });
  const postPicked = () =>
    run(async () => {
      const res = await api<{ posted: number; errors: Record<string, string> }>(
        `${base}/received/post`,
        {
          method: "POST",
          body: { document_ids: [...picked] },
        },
      );
      await load();
      const errs = Object.entries(res.errors);
      if (errs.length) {
        throw new Error(
          `Înregistrate: ${res.posted}. Nu s-au putut înregistra: ` +
            errs.map(([n, m]) => `${n} — ${m}`).join("; "),
        );
      }
      return `Înregistrate: ${res.posted}.`;
    });

  return (
    <>
      <h2>Facturi primite din e-Factura</h2>
      <div className="bar">
        <label>
          <input
            type="checkbox"
            checked={onlyOpen}
            onChange={(e) => setOnlyOpen(e.target.checked)}
          />{" "}
          doar cele neînregistrate
        </label>
        {allowed && (
          <button
            className="b primary"
            disabled={busy || picked.size === 0}
            onClick={postPicked}
          >
            Înregistrează bifatele ({picked.size})
          </button>
        )}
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
                    openable.length > 0 &&
                    openable.every((r) => picked.has(r.document_id!))
                  }
                  onChange={(e) =>
                    setPicked(
                      e.target.checked
                        ? new Set(openable.map((r) => r.document_id!))
                        : new Set(),
                    )
                  }
                />
              )}
            </th>
            <th>Factura</th>
            <th>Data</th>
            <th>Furnizorul</th>
            <th className="num">Suma</th>
            <th>Starea</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.message_id}>
              <td>
                {allowed && r.document_id && !r.is_posted && (
                  <input
                    type="checkbox"
                    aria-label={`Bifează ${r.doc_number}`}
                    checked={picked.has(r.document_id)}
                    onChange={(e) => {
                      const n = new Set(picked);
                      if (e.target.checked) n.add(r.document_id!);
                      else n.delete(r.document_id!);
                      setPicked(n);
                    }}
                  />
                )}
              </td>
              <td>{r.doc_number ?? r.efactura_id}</td>
              <td>{day(r.doc_date)}</td>
              <td>
                {r.supplier}
                {r.supplier_idno && (
                  <small className="muted"> · {r.supplier_idno}</small>
                )}
              </td>
              <td className="num">{money(r.total)}</td>
              <td>
                {r.is_posted ? (
                  "înregistrată"
                ) : r.lines_without_account ? (
                  <span title="Rândurile fără cont primesc contul implicit; verificați factura">
                    de verificat · {r.lines_without_account} rânduri fără cont
                  </span>
                ) : (
                  "gata de înregistrat"
                )}
              </td>
              <td>
                {r.document_id && (
                  <button className="b" onClick={() => open(r)}>
                    Deschide
                  </button>
                )}
              </td>
            </tr>
          ))}
          {rows.length === 0 && (
            <tr>
              <td colSpan={7} className="muted">
                {onlyOpen
                  ? "Toate facturile primite sunt înregistrate."
                  : "Nu sunt facturi primite din e-Factura."}
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </>
  );
}
