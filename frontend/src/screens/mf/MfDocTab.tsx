import { useCallback, useEffect, useState } from "react";
import { api, openFile } from "../../api/client";
import { day, money } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, tabForLink, useShell } from "../../shell/tabs";
import type { Tab } from "../../shell/tabs";
import { Messages } from "../admin/Messages";
import { PostingView } from "../PostingView";

type Doc = {
  id: string;
  kind: string;
  kind_label: string;
  number: string;
  doc_date: string;
  status: string;
  fixed_asset_id: string | null;
  inventory_no: string | null;
  asset_name: string | null;
  amount: string | null;
  credit_account: string | null;
  note: string | null;
  payload: Record<string, unknown> | null;
  document_id: string | null;
};
type Asset = { id: string; status: string | null; asset_kind: string | null };

const PRINTABLE = new Set([
  "acceptance",
  "anm_acceptance",
  "writeoff",
  "anm_writeoff",
  "inventory",
]);
const STATUS: Record<string, string> = {
  posted: "înregistrat",
  draft: "în lucru",
  cancelled: "anulat",
};

/** Fila unui document MF / ANM: antetul, înregistrările Dt/Kt (corectabile de mână), tipărirea, anularea și
 *  „Creează pe baza” (documentele legate de obiect), ca forma documentului din 1C. */
export function openMfDoc(
  openTab: (t: Tab) => void,
  d: { id: string; number: string; kind: string; kind_label?: string },
) {
  if (d.kind === "inventory")
    return openTab({
      id: `mf-inv:${d.id}`,
      title: `Inventarierea ${d.number}`,
      kind: "mf-inventory-doc",
      params: { id: d.id },
    });
  openTab({
    id: `mf-doc:${d.id}`,
    title: `${d.kind_label ?? "Document MF"} ${d.number}`,
    kind: "mf-doc",
    params: { id: d.id },
  });
}

export function MfDocTab({ id }: { id: string }) {
  const { orgId, role, openTab } = useShell();
  const editable = can(role, POSTING_ROLES);
  const base = `/organizations/${orgId}/mf`;
  const [doc, setDoc] = useState<Doc | null>(null);
  const [asset, setAsset] = useState<Asset | null>(null);
  const [related, setRelated] = useState<Doc[]>([]);
  const { busy, error, info, run, setError } = useAction();

  const load = useCallback(
    () =>
      api<Doc>(`${base}/documents/${id}`)
        .then((d) => {
          setDoc(d);
          if (d.fixed_asset_id) {
            api<Asset>(`${base}/assets/${d.fixed_asset_id}`)
              .then(setAsset)
              .catch(() => setAsset(null));
            api<Doc[]>(`${base}/documents?asset_id=${d.fixed_asset_id}`)
              .then((r) => setRelated(r.filter((x) => x.id !== d.id)))
              .catch(() => setRelated([]));
          }
        })
        .catch((e: Error) => setError(e.message)),
    [base, id, setError],
  );
  useEffect(() => {
    load();
  }, [load]);

  if (!doc) return <Messages error={error} info={info} />;
  const posted = doc.status === "posted";
  const inUse = asset?.status === "in_use";
  const cancel = () =>
    run(async () => {
      if (!window.confirm(`Anulați ${doc.kind_label} nr. ${doc.number}?`))
        return "";
      await api(`${base}/documents/${doc.id}/cancel`, { method: "POST" });
      await load();
      return "Documentul a fost anulat; înregistrările lui au fost stornate.";
    });

  return (
    <div className="hub mf-doc">
      <div className="hub-head">
        <h1>
          {doc.kind_label} nr. {doc.number}{" "}
          <span className="muted">din {day(doc.doc_date)}</span>
        </h1>
        <span className={`st st-inv-${doc.status}`}>
          {STATUS[doc.status] ?? doc.status}
        </span>
        <span className="grow" />
        {PRINTABLE.has(doc.kind) && (
          <button
            className="b"
            onClick={() =>
              run(() => openFile(`${base}/documents/${doc.id}/print`))
            }
          >
            🖨 Tipărește
          </button>
        )}
        {editable && posted && (
          <button className="b" disabled={busy} onClick={cancel}>
            Anulează
          </button>
        )}
      </div>
      <Messages error={error} info={info} />
      <dl className="fa-facts">
        {doc.fixed_asset_id && (
          <>
            <dt>Obiectul</dt>
            <dd>
              <button
                className="b link"
                onClick={() => openTab(tabForLink("Mijloace fixe"))}
              >
                {doc.inventory_no} {doc.asset_name}
              </button>
            </dd>
          </>
        )}
        <dt>Suma</dt>
        <dd>{money(doc.amount ?? "0")} lei</dd>
        {doc.credit_account && (
          <>
            <dt>Contul corespondent</dt>
            <dd>{doc.credit_account}</dd>
          </>
        )}
        {doc.note && (
          <>
            <dt>Nota</dt>
            <dd>{doc.note}</dd>
          </>
        )}
      </dl>

      {editable && posted && doc.fixed_asset_id && asset && (
        <div className="bar create-based">
          <span className="muted">Creează pe baza:</span>
          {asset.status === "suspended" && (
            <button
              className="b"
              onClick={() => openTab(tabForLink("Mijloace fixe"))}
            >
              Act de dare în exploatare
            </button>
          )}
          {inUse && (
            <button
              className="b"
              onClick={() =>
                openTab({
                  id: `mf-docs:modernization:${asset.id}`,
                  title: `Modernizare ${doc.inventory_no ?? ""}`,
                  kind: "mf-docs",
                  params: { form: "modernization", asset: asset.id },
                })
              }
            >
              Modernizare
            </button>
          )}
          {inUse && (
            <button
              className="b"
              onClick={() =>
                openTab({
                  id: `mf-docs:movement:${asset.id}`,
                  title: `Mutare ${doc.inventory_no ?? ""}`,
                  kind: "mf-docs",
                  params: { form: "movement", asset: asset.id },
                })
              }
            >
              Mutare
            </button>
          )}
          {(inUse || asset.status === "suspended") && (
            <button
              className="b"
              onClick={() =>
                openTab({
                  id: "writeoff",
                  title: "Casare",
                  kind: "writeoff",
                  params: { assetId: asset.id },
                })
              }
            >
              Casare
            </button>
          )}
        </div>
      )}

      <h3>Înregistrări contabile</h3>
      {doc.document_id ? (
        <PostingView
          route="documents"
          documentId={doc.document_id}
          title=""
          compact
        />
      ) : (
        <p className="muted">
          Documentul nu are înregistrări contabile (de exemplu, mutarea doar
          schimbă subdiviziunea sau gestionarul pe fișă).
        </p>
      )}

      {related.length > 0 && (
        <>
          <h3>Alte documente ale obiectului</h3>
          <table className="grid hover">
            <tbody>
              {related.map((r) => (
                <tr
                  key={r.id}
                  className="clickable"
                  onClick={() => openMfDoc(openTab, r)}
                >
                  <td>{day(r.doc_date)}</td>
                  <td>
                    {r.kind_label} nr. {r.number}
                  </td>
                  <td className="num">{money(r.amount ?? "0")}</td>
                  <td>{STATUS[r.status] ?? r.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}
