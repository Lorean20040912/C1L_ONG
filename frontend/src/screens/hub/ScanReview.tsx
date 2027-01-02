import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { Plan } from "../../components/LinesReview";
import { money } from "../../lib/format";
import { ScannedDocuments } from "../fix6/ScannedDocuments";

interface Scan {
  id: string;
  status: string;
  counterparty: string | null;
  doc_number: string | null;
  total_amount: string | null;
  ai_at: string | null;
  is_posted: boolean;
}
type Row = { scan?: Scan; unsure?: number; made?: boolean };

/** Facturile preluate acum (Google Drive, mape locale), verificate chiar în fereastră: în stânga lista cu ce e de
 * verificat, în dreapta ecranul complet al documentului (poza, furnizorul, numărul, rândurile cu felul și gruparea,
 * „Creează factura”, înregistrarea) — același ca în lista facturilor. */
export function ScanReview({
  orgId,
  ids,
  onChanged,
}: {
  orgId: string;
  ids: string[];
  onChanged?: () => void;
}) {
  const base = `/organizations/${orgId}/scanned-documents`;
  const [cur, setCur] = useState(ids[0] ?? "");
  const [rows, setRows] = useState<Record<string, Row>>({});

  const load = useCallback(
    async (id: string) => {
      try {
        const scan = await api<Scan>(`${base}/${id}`);
        let unsure = 0;
        let made = false;
        try {
          const r = await api<{ rows: unknown[] }>(
            `${base}/${id}/invoice-lines`,
          );
          made = !!r.rows;
        } catch {
          if (scan.ai_at) {
            const p = await api<Plan>(`${base}/${id}/line-kinds`);
            unsure = p.lines.filter(
              (l) => l.confidence !== "high" && !l.chosen,
            ).length;
          }
        }
        setRows((r) => ({ ...r, [id]: { scan, unsure, made } }));
      } catch {
        setRows((r) => ({ ...r, [id]: {} }));
      }
    },
    [base],
  );
  const key = ids.join(",");
  useEffect(() => {
    ids.forEach((id) => void load(id));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, load]);
  useEffect(() => {
    if (!ids.includes(cur) && ids[0]) setCur(ids[0]);
  }, [cur, ids]);

  useEffect(() => {
    if (!cur) return;
    const t = window.setInterval(() => void load(cur), 4000);
    return () => window.clearInterval(t);
  }, [cur, load]);
  const left = ids.filter((id) => !rows[id]?.made).length;
  return (
    <div className="sr">
      <div>
        <div className="muted small sr-count">
          {left ? `${left} de creat din ${ids.length}` : "✓ Toate create"}
        </div>
        <ul className="sr-list">
          {ids.map((id, i) => {
            const r = rows[id];
            return (
              <li key={id}>
                <button
                  className={id === cur ? "on" : ""}
                  onClick={() => setCur(id)}
                >
                  <span className="nm">
                    {i + 1}.{" "}
                    {r?.scan
                      ? `${r.scan.counterparty ?? "furnizor necunoscut"} · ${r.scan.doc_number ?? "fără nr."}`
                      : "Se încarcă…"}
                  </span>
                  <span className="muted small">
                    {r?.scan ? money(r.scan.total_amount) : ""}
                  </span>
                  {r?.scan?.is_posted ? (
                    <span className="tag ok">✓ înregistrată</span>
                  ) : r?.made ? (
                    <span className="tag ok">✓ creată</span>
                  ) : r?.unsure ? (
                    <span className="tag bad">⚠ {r.unsure} de verificat</span>
                  ) : r?.scan ? (
                    <span className="tag">de creat</span>
                  ) : null}
                </button>
              </li>
            );
          })}
        </ul>
      </div>
      <div className="sr-body">
        {cur && (
          <ScannedDocuments
            key={cur}
            docId={cur}
            onChanged={() => {
              void load(cur);
              onChanged?.();
            }}
          />
        )}
      </div>
    </div>
  );
}
