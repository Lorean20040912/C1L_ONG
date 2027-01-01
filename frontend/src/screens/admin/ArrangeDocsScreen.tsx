import { useCallback, useEffect, useState } from "react";
import { api, apiDownload } from "../../api/client";
import { toBase64 } from "../../api/storage";
import { day } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { ADMIN_ROLES, POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "./Messages";

interface Item {
  document_id: string;
  doc_number: string | null;
  doc_date: string | null;
  path: string;
  current: string | null;
  action: "same" | "move" | "upload" | "zip_only";
}
interface Arrange {
  connected: boolean;
  provider: string | null;
  layout: string | null;
  items: Item[];
  counts: Record<string, number>;
  applied: { queued_uploads: number; queued_moves: number } | null;
}
interface Suggestion {
  document_id: string;
  label: string;
  score: number;
  reasons: string[];
  has_original: boolean;
}
interface SupportingFile {
  path: string;
  size: number;
  suggestions: Suggestion[];
}

const ACTION: Record<Item["action"], string> = {
  same: "e deja la locul lui",
  move: "se mută",
  upload: "se încarcă",
  zip_only: "doar în arhiva zip",
};

/** „Aranjează documentele în Drive” (pe proiecte și linii de buget) și „Import mape confirmative”. */
export function ArrangeDocsScreen() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}/storage`;
  const [plan, setPlan] = useState<Arrange | null>(null);
  const [year, setYear] = useState("");
  const [zip, setZip] = useState<{ file_name: string; content_base64: string } | null>(null);
  const [files, setFiles] = useState<SupportingFile[] | null>(null);
  const [chosen, setChosen] = useState<Record<string, string>>({});
  const [results, setResults] = useState<{ path: string; result: string }[] | null>(null);
  const { busy, error, info, run } = useAction();
  const admin = can(role, ADMIN_ROLES);
  const editable = can(role, POSTING_ROLES);

  const load = useCallback(() => {
    api<Arrange>(`${base}/arrange/preview${year ? `?year=${year}` : ""}`).then(setPlan, () => setPlan(null));
  }, [base, year]);
  useEffect(load, [load]);

  const apply = () =>
    run(async () => {
      const out = await api<Arrange>(`${base}/arrange/apply`, { method: "POST" });
      setPlan(out);
      return `Pus în coadă: ${out.applied?.queued_moves ?? 0} mutări și ${out.applied?.queued_uploads ?? 0} încărcări. Se fac în fundal.`;
    });

  const downloadZip = () =>
    run(async () => {
      await apiDownload(`${base}/arrange/zip${year ? `?year=${year}` : ""}`, `documente-pe-proiecte${year ? `-${year}` : ""}.zip`);
    });

  const pickZip = (f: File | undefined) =>
    run(async () => {
      if (!f) return;
      const body = { file_name: f.name, content_base64: toBase64(await f.arrayBuffer()) };
      setZip(body);
      setResults(null);
      const out = await api<{ files: SupportingFile[] }>(`${base}/supporting/preview`, { method: "POST", body });
      setFiles(out.files);
      const first: Record<string, string> = {};
      for (const x of out.files) {
        const top = x.suggestions.find((s) => !s.has_original);
        if (top && top.score >= 5) first[x.path] = top.document_id;
      }
      setChosen(first);
    });

  const confirm = () =>
    run(async () => {
      if (!zip) return;
      const matches = Object.entries(chosen)
        .filter(([, id]) => id)
        .map(([path, document_id]) => ({ path, document_id }));
      if (!matches.length) throw new Error("Alegeți cel puțin un document");
      setResults(await api<{ path: string; result: string }[]>(`${base}/supporting/apply`, { method: "POST", body: { ...zip, matches } }));
      return "Fișierele alese au fost puse ca originale.";
    });

  const counts = plan?.counts ?? {};
  return (
    <>
      <h1>Aranjează documentele în Drive</h1>
      <div className="hint">
        Fiecare document cu fișier ajunge în mapa lui: <b>Organizația / Proiect (cod – titlu) / Linia de buget (cod – nume)</b>;
        documentele fără proiect: <b>Fără proiect / an / fel</b> (Facturi primite, Bancă, Acte…). Numele fișierului: data, tipul,
        numărul și partenerul. Se poate rula de câte ori vreți — nu dublează nimic.
      </div>
      <Messages error={error} info={info} />
      <div className="bar">
        <label htmlFor="ar-year">Anul (gol = toți): </label>
        <input id="ar-year" style={{ width: 80 }} value={year} onChange={(e) => setYear(e.target.value.replace(/\D/g, ""))} />
        {admin && plan?.connected && (
          <button
            className="b primary"
            disabled={busy || !!year}
            title={year ? "Se aranjează toate documentele odată: goliți câmpul „Anul”" : undefined}
            onClick={apply}
          >
            Aranjează toate documentele (toți anii) în {plan.provider === "google_drive" ? "Google Drive" : "mapa conectată"}
          </button>
        )}
        <button className="b" disabled={busy} onClick={downloadZip}>
          Descarcă arhiva zip cu aceleași mape
        </button>
      </div>
      {plan && !plan.connected && (
        <div className="hint">Drive-ul nu e conectat (Arhiva documentelor). Puteți descărca arhiva zip cu aceeași aranjare.</div>
      )}
      {plan && (
        <>
          <div>
            {Object.entries(counts)
              .map(([k, v]) => `${ACTION[k as Item["action"]] ?? k}: ${v}`)
              .join(" · ") || "Nu sunt documente cu fișier."}
          </div>
          <table className="grid">
            <thead>
              <tr>
                <th>Data</th>
                <th>Nr.</th>
                <th>Unde ajunge</th>
                <th>Ce se face</th>
              </tr>
            </thead>
            <tbody>
              {plan.items.slice(0, 300).map((i) => (
                <tr key={i.document_id}>
                  <td>{day(i.doc_date)}</td>
                  <td>{i.doc_number}</td>
                  <td>{i.path}</td>
                  <td>{ACTION[i.action]}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {plan.items.length > 300 && <div className="muted">… și încă {plan.items.length - 300}</div>}
        </>
      )}

      <h2>Import mape confirmative</h2>
      <div className="hint">
        Încărcați o arhivă zip cu documentele confirmative (facturi, acte, ordine scanate). Programul caută documentul potrivit
        după număr, sumă, dată și partener din numele fișierului și al mapei; dumneavoastră confirmați. Un document are un
        singur original: cele care au deja fișier nu se schimbă.
      </div>
      {editable && <input type="file" accept=".zip,.pdf,.jpg,.jpeg,.png" onChange={(e) => pickZip(e.target.files?.[0])} disabled={busy} />}
      {files && (
        <>
          <table className="grid">
            <thead>
              <tr>
                <th>Fișierul</th>
                <th>Documentul</th>
              </tr>
            </thead>
            <tbody>
              {files.map((f) => (
                <tr key={f.path}>
                  <td>{f.path}</td>
                  <td>
                    {f.suggestions.length === 0 ? (
                      <span className="muted">nimic potrivit</span>
                    ) : (
                      <select value={chosen[f.path] ?? ""} onChange={(e) => setChosen({ ...chosen, [f.path]: e.target.value })}>
                        <option value="">— nu îl pun —</option>
                        {f.suggestions.map((s) => (
                          <option key={s.document_id} value={s.document_id} disabled={s.has_original}>
                            {s.label} ({s.reasons.join(", ")}){s.has_original ? " — are deja fișier" : ""}
                          </option>
                        ))}
                      </select>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {editable && (
            <div className="bar">
              <button className="b primary" disabled={busy} onClick={confirm}>
                Pune fișierele alese ca originale
              </button>
            </div>
          )}
        </>
      )}
      {results && (
        <ul>
          {results.map((r) => (
            <li key={r.path}>
              {r.path}: {r.result}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
