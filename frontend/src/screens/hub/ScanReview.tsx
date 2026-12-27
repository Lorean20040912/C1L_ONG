import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import {
  GROUP_KEY,
  LinesReview,
  savedGroup,
  type Group,
  type Plan,
} from "../../components/LinesReview";
import { day, money } from "../../lib/format";

interface Scan {
  id: string;
  file_name: string | null;
  status: string;
  counterparty: string | null;
  doc_number: string | null;
  doc_date: string | null;
  total_amount: string | null;
  ai_fields: Record<string, unknown> | null;
  is_posted: boolean;
}
interface AiLine {
  description?: string;
  quantity?: number;
  unit?: string;
  unit_price?: number;
  vat_rate?: number;
  amount?: number;
  gross_amount?: number;
}
type State = { scan?: Scan; plan?: Plan; made?: boolean; error?: string };

/** Facturile preluate acum (din Google Drive sau din mape locale), verificate chiar aici: rândurile cu felul lor,
 * gruparea și „Creează factura”, una după alta — fără să mai căutați documentul în listă. */
export function ScanReview({
  orgId,
  ids,
  canEdit,
  onChanged,
}: {
  orgId: string;
  ids: string[];
  canEdit: boolean;
  onChanged?: () => void;
}) {
  const base = `/organizations/${orgId}/scanned-documents`;
  const [cur, setCur] = useState(ids[0] ?? "");
  const [state, setState] = useState<Record<string, State>>({});
  const [group, setGroup] = useState<Group>(savedGroup);
  const [busy, setBusy] = useState(false);

  const load = useCallback(
    async (id: string, g: Group) => {
      try {
        const scan = await api<Scan>(`${base}/${id}`);
        const plan = (scan.ai_fields?.lines as unknown[] | undefined)?.length
          ? await api<Plan>(`${base}/${id}/line-kinds?group=${g}`)
          : undefined;
        setState((s) => ({ ...s, [id]: { ...s[id], scan, plan } }));
      } catch (e) {
        setState((s) => ({ ...s, [id]: { error: (e as Error).message } }));
      }
    },
    [base],
  );
  useEffect(() => {
    ids.forEach((id) => void load(id, group));
    // grupul se schimbă doar pentru factura deschisă (mai jos)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ids.join(","), load]);
  useEffect(() => {
    if (!cur && ids[0]) setCur(ids[0]);
  }, [cur, ids]);

  const st = state[cur];
  const unsure = (s?: State) =>
    (s?.plan?.lines ?? []).filter((l) => l.confidence !== "high" && !l.chosen)
      .length;

  const pickGroup = (g: Group) => {
    setGroup(g);
    localStorage.setItem(GROUP_KEY, g);
    void load(cur, g);
  };
  const setKinds = async (indexes: number[], kind: string | null) => {
    setBusy(true);
    try {
      const plan = await api<Plan>(`${base}/${cur}/line-kind`, {
        method: "POST",
        body: { indexes, kind, group },
      });
      setState((s) => ({ ...s, [cur]: { ...s[cur], plan, error: undefined } }));
    } catch (e) {
      setState((s) => ({
        ...s,
        [cur]: { ...s[cur], error: (e as Error).message },
      }));
    } finally {
      setBusy(false);
    }
  };
  const make = async () => {
    setBusy(true);
    try {
      await api(`${base}/${cur}/to-invoice`, {
        method: "POST",
        body: { group },
      });
      setState((s) => ({
        ...s,
        [cur]: { ...s[cur], made: true, error: undefined },
      }));
      onChanged?.();
      const next = ids.find((id) => id !== cur && !state[id]?.made);
      if (next) setCur(next);
    } catch (e) {
      setState((s) => ({
        ...s,
        [cur]: { ...s[cur], error: (e as Error).message },
      }));
    } finally {
      setBusy(false);
    }
  };

  const lines = (st?.scan?.ai_fields?.lines as AiLine[] | undefined) ?? [];
  return (
    <div className="sr">
      <ul className="sr-list">
        {ids.map((id) => {
          const s = state[id];
          const n = unsure(s);
          return (
            <li key={id}>
              <button
                className={id === cur ? "on" : ""}
                onClick={() => setCur(id)}
              >
                <span className="nm">
                  {s?.scan
                    ? `${s.scan.counterparty ?? "furnizor necunoscut"} · ${s.scan.doc_number ?? "fără nr."}`
                    : "Se încarcă…"}
                </span>
                <span className="muted small">
                  {s?.scan ? money(s.scan.total_amount) : ""}
                </span>
                {s?.made ? (
                  <span className="tag ok">✓ creată</span>
                ) : n ? (
                  <span className="tag bad">⚠ {n}</span>
                ) : s?.scan ? (
                  <span className="tag">de creat</span>
                ) : null}
              </button>
            </li>
          );
        })}
      </ul>
      <div className="sr-body">
        {st?.scan && (
          <>
            <div className="sr-head">
              <b>{st.scan.counterparty ?? "Furnizor necunoscut"}</b> · nr.{" "}
              {st.scan.doc_number ?? "—"} din {day(st.scan.doc_date)} ·{" "}
              {money(st.scan.total_amount)} lei
              <span className="muted small"> ({st.scan.file_name})</span>
            </div>
            {lines.length ? (
              <LinesReview
                rows={lines.map((l) => ({
                  name: l.description ?? "",
                  unit: l.unit,
                  quantity: l.quantity,
                  unit_price: l.unit_price,
                  vat_rate: l.vat_rate,
                  total: l.gross_amount ?? l.amount,
                }))}
                plan={st.plan ?? null}
                group={group}
                onGroup={st.made ? undefined : pickGroup}
                onKinds={
                  canEdit && !st.made
                    ? (i, k) => void setKinds(i, k)
                    : undefined
                }
                readOnly={!canEdit || st.made}
                busy={busy}
              />
            ) : (
              <div className="muted">
                Rândurile nu s-au citit încă. Deschideți documentul din listă
                („De verificat”) și apăsați „Citește cu AI”.
              </div>
            )}
          </>
        )}
        {st?.error && <div className="msg error">{st.error}</div>}
        {st?.scan && canEdit && (
          <div className="sr-foot">
            {st.made ? (
              <span className="ok">
                ✓ Factura e creată; o înregistrați din lista facturilor.
              </span>
            ) : (
              <button
                className="b primary big"
                disabled={busy || !lines.length}
                onClick={() => void make()}
              >
                Creează factura →
              </button>
            )}
            <span className="muted small">
              Furnizorul, numărul sau data greșite se corectează în lista
              facturilor („De verificat”).
            </span>
          </div>
        )}
      </div>
    </div>
  );
}
