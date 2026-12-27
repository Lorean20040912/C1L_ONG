import { Fragment, useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { AssetEvent } from "../../api/fix6";
import type { FixedAsset } from "../../api/types";
import { useCatalogs } from "../../catalog/useCatalogs";
import { day, money, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";
import { openMfDoc } from "../mf/MfDocTab";
import { PostingView } from "../PostingView";

type MfDoc = {
  id: string;
  kind: string;
  kind_label: string;
  number: string;
  doc_date: string;
  status: string;
  inventory_no: string | null;
  asset_name: string | null;
  amount: string | null;
  document_id: string | null;
  payload: Record<string, unknown> | null;
};
const REASONS: [string, string][] = [
  ["wear", "Uzură fizică / morală"],
  ["damage", "Deteriorare, avarie"],
  ["deficit", "Lipsă / furt (inventariere)"],
  ["disposal", "Ieșire (vânzare, transmitere)"],
  ["other", "Alt motiv"],
];

/** Casarea mijloacelor fixe (actul MF-3): Dt amortizarea acumulată — Kt mijlocul fix; valoarea rămasă — Dt contul de
 *  cheltuieli (sau din fondul 341 la ONG). Actul e un document MF: se deschide ca filă, se tipărește MF-3. */
export function Writeoff({ initialAsset }: { initialAsset?: string } = {}) {
  const { orgId, role, openTab } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const [assets, setAssets] = useState<FixedAsset[]>([]);
  const [events, setEvents] = useState<AssetEvent[]>([]);
  const [docs, setDocs] = useState<MfDoc[]>([]);
  const [reasonCode, setReasonCode] = useState("wear");
  const [chair, setChair] = useState("");
  const [members, setMembers] = useState("");
  const [assetId, setAssetId] = useState(initialAsset ?? "");
  useEffect(() => {
    if (initialAsset) setAssetId(initialAsset);
  }, [initialAsset]);
  const [date, setDate] = useState(today());
  const [reason, setReason] = useState("");
  const [lossAccount, setLossAccount] = useState("");
  const [open, setOpen] = useState<string | null>(null); // actul deschis: Dt/Kt, corectabile de mână
  const { busy, error, info, run, setError } = useAction();
  const editable = can(role, POSTING_ROLES);
  const base = `/organizations/${orgId}`;

  const load = useCallback(() => {
    Promise.all([
      api<FixedAsset[]>(`${base}/fixed-assets`),
      api<AssetEvent[]>(`${base}/fixed-asset-events?kind=writeoff`),
      api<MfDoc[]>(`${base}/mf/documents`),
    ])
      .then(([a, e, d]) => {
        setAssets(a.filter((x) => x.status !== "written_off"));
        const w = d.filter(
          (x) => x.kind === "writeoff" || x.kind === "anm_writeoff",
        );
        setDocs(w);
        // casările vechi (făcute înainte de actul MF-3) rămân vizibile
        const known = new Set(w.map((x) => x.document_id));
        setEvents(e.filter((x) => !known.has(x.document_id)));
      })
      .catch((e: Error) => setError(e.message));
  }, [base, setError]);
  useEffect(load, [load]);

  const selected = assets.find((a) => a.id === assetId);
  // Planul general de conturi: ieșirea (casarea) → 721 (7212 mijloace fixe); lipsuri, furt → 714 (7144);
  // organizația necomercială: 716 (mijloace cu destinație specială), 717 (alte), 718 (activitatea economică)
  const [ngo, setNgo] = useState(false);
  useEffect(() => {
    api<{ entity_type: string }>(`${base}/info`)
      .then((i) => setNgo(String(i.entity_type).startsWith("ngo")))
      .catch(() => undefined);
  }, [base]);
  const lossAccounts = catalogs.accounts.filter((a) => {
    const c = a.code.replace(/\./g, "");
    if (a.is_group) return false;
    return ngo
      ? /^71[678]/.test(c)
      : c.startsWith("721") || c.startsWith("7144");
  });
  const shortage = reasonCode === "deficit";
  const suggested = lossAccounts.find((a) =>
    a.code
      .replace(/\./g, "")
      .startsWith(
        ngo ? (selected?.grant_id ? "716" : "717") : shortage ? "7144" : "7212",
      ),
  );
  useEffect(() => {
    if (suggested && !lossAccounts.some((a) => a.id === lossAccount))
      setLossAccount(suggested.id);
  }, [suggested, lossAccounts, lossAccount]);
  useEffect(() => {
    if (suggested) setLossAccount(suggested.id);
  }, [shortage]); // eslint-disable-line react-hooks/exhaustive-deps
  const needsLoss =
    selected !== undefined &&
    Number(selected.book_value) > 0 &&
    !selected.fund_managed;

  const post = () =>
    run(async () => {
      if (!assetId) throw new Error("Alegeți mijlocul fix");
      if (reasonCode === "other" && reason.trim().length < 3)
        throw new Error("Descrieți motivul casării");
      if (needsLoss && !lossAccount)
        throw new Error(
          "Alegeți contul de cheltuieli pentru valoarea de bilanț rămasă",
        );
      const code = catalogs.accounts.find((a) => a.id === lossAccount)?.code;
      const doc = await api<MfDoc>(`${base}/mf/writeoffs`, {
        method: "POST",
        body: {
          asset_id: assetId,
          doc_date: date,
          reason: reasonCode,
          reason_text: reason.trim() || null,
          loss_account: needsLoss ? code : null,
          commission:
            [chair.trim(), members.trim()].filter(Boolean).join("; ") || null,
        },
      });
      if (chair.trim() || members.trim())
        await api(`${base}/mf/documents/${doc.id}/form`, {
          method: "PUT",
          body: { fields: { chair: chair.trim(), members: members.trim() } },
        });
      setAssetId("");
      setReason("");
      load();
      openMfDoc(openTab, doc);
      return `Actul de casare nr. ${doc.number} a fost înregistrat; se tipărește ca MF-3.`;
    });

  const cancel = (e: AssetEvent) =>
    run(async () => {
      await api(`${base}/fixed-asset-events/${e.id}/cancel-writeoff`, {
        method: "POST",
      });
      load();
      return `Casarea ${e.inventory_no} a fost anulată.`;
    });

  return (
    <>
      <h1>Casare</h1>
      <ReadOnlyNote
        show={!editable}
        what="casarea o fac contabilul sau contabilul-șef"
      />
      <Messages error={error} info={info} />
      {editable && (
        <details className="add">
          <summary>+ Act de casare nou</summary>
          <div className="form">
            <label htmlFor="w-asset">Mijlocul fix</label>
            <select
              id="w-asset"
              value={assetId}
              onChange={(e) => setAssetId(e.target.value)}
            >
              <option value="">— alegeți —</option>
              {assets.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.inventory_no} {a.name}
                </option>
              ))}
            </select>
            <label htmlFor="w-date">Data casării</label>
            <input
              id="w-date"
              type="date"
              value={date}
              max={today()}
              onChange={(e) => setDate(e.target.value)}
            />
            <label htmlFor="w-rc">Motivul</label>
            <select
              id="w-rc"
              value={reasonCode}
              onChange={(e) => setReasonCode(e.target.value)}
            >
              {REASONS.map(([k, l]) => (
                <option key={k} value={k}>
                  {l}
                </option>
              ))}
            </select>
            <label htmlFor="w-reason">Descrierea (starea tehnică)</label>
            <input
              id="w-reason"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="de ex.: carcasa spartă, nu se poate repara"
            />
            <label htmlFor="w-chair">Președintele comisiei</label>
            <input
              id="w-chair"
              value={chair}
              onChange={(e) => setChair(e.target.value)}
              placeholder="funcția, numele, prenumele"
            />
            <label htmlFor="w-mem">Membrii comisiei</label>
            <textarea
              id="w-mem"
              rows={2}
              value={members}
              onChange={(e) => setMembers(e.target.value)}
              placeholder="câte unul pe rând: funcția, numele"
            />
            {selected?.fund_managed && (
              <>
                <span />
                <span className="muted small">
                  Obiect cu fond de imobilizări: valoarea rămasă se acoperă din
                  fond (Dt 341 — Kt 123), nu în cheltuieli.
                </span>
              </>
            )}
            {selected && (
              <>
                <span>Valoarea de bilanț</span>
                <span>
                  {money(selected.book_value)} (inițială{" "}
                  {money(selected.initial_cost)}, amortizare{" "}
                  {money(selected.accumulated)})
                </span>
              </>
            )}
            {needsLoss && (
              <>
                <label htmlFor="w-loss">Cont de cheltuieli</label>
                <select
                  id="w-loss"
                  value={lossAccount}
                  onChange={(e) => setLossAccount(e.target.value)}
                >
                  <option value="">— alegeți —</option>
                  {lossAccounts.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.code} {a.name}
                    </option>
                  ))}
                </select>
                <span />
                <span className="muted small">
                  {ngo
                    ? "Organizație necomercială: 716 dacă e din proiect (fără fond), 717 alte cheltuieli, 718 activitatea economică (Planul general de conturi)."
                    : "Casare (uzură, deteriorare): 721.2; lipsuri sau furt constatate la inventariere: 714.4 (Planul general de conturi, conturile 721 și 714)."}
                </span>
              </>
            )}
          </div>
          <div className="bar">
            <button
              className="b primary"
              onClick={post}
              disabled={busy || !assetId}
            >
              Casează și înregistrează
            </button>
          </div>
        </details>
      )}
      <h2>Acte de casare (MF-3)</h2>
      <table className="grid">
        <thead>
          <tr>
            <th>Data</th>
            <th>Nr.</th>
            <th>Nr. inventar</th>
            <th>Denumirea</th>
            <th>Motivul</th>
            <th className="num">Valoarea de intrare</th>
            <th>Starea</th>
          </tr>
        </thead>
        <tbody>
          {docs.map((d) => (
            <tr
              key={d.id}
              className="click"
              title="Deschide actul: Dt/Kt, tipărire MF-3, anulare"
              onClick={() => openMfDoc(openTab, d)}
            >
              <td>{day(d.doc_date)}</td>
              <td>{d.number}</td>
              <td>{d.inventory_no}</td>
              <td>{d.asset_name}</td>
              <td>
                {REASONS.find(([k]) => k === d.payload?.reason)?.[1] ?? ""}
                {d.payload?.reason_text
                  ? ` — ${String(d.payload.reason_text)}`
                  : ""}
              </td>
              <td className="num">{money(d.amount)}</td>
              <td>{d.status === "posted" ? "înregistrat" : "anulat"}</td>
            </tr>
          ))}
          {docs.length === 0 && (
            <tr>
              <td colSpan={7} className="muted">
                Nu sunt acte de casare.
              </td>
            </tr>
          )}
        </tbody>
      </table>
      {events.length > 0 && <h2>Casări mai vechi</h2>}
      {events.length > 0 && (
        <table className="grid">
          <thead>
            <tr>
              <th>Data</th>
              <th>Nr. inventar</th>
              <th>Denumirea</th>
              <th>Motivul</th>
              <th className="num">Valoare rămasă</th>
              <th>Starea</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {events.map((e) => (
              <Fragment key={e.id}>
                <tr
                  className={open === e.id ? "row-sel" : undefined}
                  onDoubleClick={() => setOpen(open === e.id ? null : e.id)}
                >
                  <td>{day(e.event_date)}</td>
                  <td>{e.inventory_no}</td>
                  <td>{e.asset_name}</td>
                  <td>{e.reason}</td>
                  <td className="num">{money(e.amount)}</td>
                  <td>{e.status === "posted" ? "înregistrat" : "anulat"}</td>
                  <td>
                    {e.document_id && (
                      <button
                        className="b"
                        title="Formulele contabile ale actului (se pot corecta de mână)"
                        onClick={() => setOpen(open === e.id ? null : e.id)}
                      >
                        {open === e.id ? "Închide" : "Dt/Kt"}
                      </button>
                    )}{" "}
                    {editable && e.status === "posted" && (
                      <button
                        className="b"
                        onClick={() => cancel(e)}
                        disabled={busy}
                      >
                        Anulează
                      </button>
                    )}
                  </td>
                </tr>
                {open === e.id && e.document_id && (
                  <tr>
                    <td colSpan={7}>
                      <PostingView
                        route="documents"
                        documentId={e.document_id}
                        title={`Casare ${e.inventory_no}`}
                        compact
                      />
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
