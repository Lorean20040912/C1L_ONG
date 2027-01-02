import { useEffect, useState } from "react";
import { api } from "../../api/client";

interface D {
  id: string;
  line_position: number | null;
  who: string;
  account: string;
  previous_account: string | null;
  reason: string;
  needs_review: boolean;
  reviewed: boolean;
  created_at: string | null;
}

/** „De ce”: cine a ales contul fiecărui rând, după ce regulă, și istoricul corecturilor. */
export function WhyNote({ orgId, documentId, version = 0 }: { orgId: string; documentId?: string; version?: number }) {
  const [rows, setRows] = useState<D[]>([]);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!documentId) return;
    api<D[]>(`/organizations/${orgId}/autopost/documents/${documentId}/decisions`).then(setRows).catch(() => setRows([]));
  }, [orgId, documentId, version]);
  if (!documentId || rows.length === 0) return null;
  return (
    <div className="hint keep">
      <button className="b" onClick={() => setOpen(!open)}>{open ? "Ascunde" : "De ce aceste conturi?"}</button>
      {open && (
        <ul>
          {rows.map((d) => (
            <li key={d.id}>
              Rândul {d.line_position !== null ? d.line_position + 1 : "—"}: {d.previous_account ? `${d.previous_account} → ` : ""}{d.account} — {d.reason}
              <span className="muted"> ({d.who}, {d.created_at?.slice(0, 16).replace("T", " ")}{d.needs_review && !d.reviewed ? ", de verificat" : ""})</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
