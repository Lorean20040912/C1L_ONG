import { useState } from "react";
import { api } from "../../api/client";
import { toBase64 } from "../../api/storage";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";

interface Row {
  person_id: string | null;
  person_name: string | null;
  idnp_masked: string;
  current_cpas: string | null;
  found_cpas: string | null;
  status: "fill" | "same" | "conflict" | "ambiguous" | "not_found";
  note: string | null;
  sources: string[];
}
interface Out {
  rows: Row[];
  files_read: number;
  errors: string[];
  filled: number;
}

const STATUS: Record<Row["status"], string> = {
  fill: "se completează",
  same: "la fel, nimic de făcut",
  conflict: "fișa are alt CPAS (nu se schimbă)",
  ambiguous: "declarațiile nu se potrivesc între ele",
  not_found: "persoana nu e în program",
};

/** „Completează CPAS automat” din declarațiile depuse (IPC21, IRM19 — XML sau zip cu XML). */
export function CpasFillScreen() {
  const { orgId, role } = useShell();
  const url = `/organizations/${orgId}/persons/cpas-fill`;
  const [files, setFiles] = useState<{ file_name: string; content_base64: string }[]>([]);
  const [out, setOut] = useState<Out | null>(null);
  const [skip, setSkip] = useState<Set<string>>(new Set());
  const { busy, error, info, run } = useAction();
  const editable = can(role, POSTING_ROLES);

  const pick = (list: FileList | null) =>
    run(async () => {
      const read = await Promise.all(
        Array.from(list ?? []).map(async (f) => ({ file_name: f.name, content_base64: toBase64(await f.arrayBuffer()) })),
      );
      setFiles(read);
      setOut(await api<Out>(`${url}/preview`, { method: "POST", body: { files: read } }));
      setSkip(new Set());
    });

  const ticked = (out?.rows ?? []).filter((r) => r.status === "fill" && r.person_id && !skip.has(r.person_id)).length;

  const apply = () =>
    run(async () => {
      const ids = (out?.rows ?? []).filter((r) => r.status === "fill" && r.person_id && !skip.has(r.person_id)).map((r) => r.person_id);
      const res = await api<Out>(`${url}/apply`, { method: "POST", body: { files, person_ids: ids } });
      setOut(res);
      return `S-au completat ${res.filled} coduri CPAS.`;
    });

  return (
    <>
      <h1>Completează CPAS automat</h1>
      <div className="hint">
        Nu există un serviciu public care să dea CPAS-ul după IDNP, așa că programul îl ia din declarațiile pe care le aveți
        deja: <b>IPC21</b> (Tabelul 2) sau <b>IRM19</b>, fișierele XML depuse (sau o arhivă zip cu ele). Se completează doar
        persoanele fără CPAS, potrivite după IDNP. Din importul 1C CPAS-ul vine deja singur.
      </div>
      <ReadOnlyNote show={!editable} what="completarea o face contabilul" />
      <Messages error={error} info={info} />
      {editable && (
        <div className="bar">
          <input type="file" multiple accept=".xml,.zip" onChange={(e) => pick(e.target.files)} disabled={busy} />
        </div>
      )}
      {out && (
        <>
          <div>Fișiere citite: {out.files_read}</div>
          {out.errors.map((e) => (
            <div key={e} className="hint">
              {e}
            </div>
          ))}
          <table className="grid">
            <thead>
              <tr>
                <th />
                <th>Persoana</th>
                <th>IDNP</th>
                <th>CPAS acum</th>
                <th>CPAS găsit</th>
                <th>Ce se face</th>
              </tr>
            </thead>
            <tbody>
              {out.rows.map((r) => (
                <tr key={r.idnp_masked + (r.person_id ?? "")}>
                  <td>
                    {r.status === "fill" && r.person_id && (
                      <input
                        type="checkbox"
                        checked={!skip.has(r.person_id)}
                        onChange={(e) => {
                          const next = new Set(skip);
                          if (e.target.checked) next.delete(r.person_id!);
                          else next.add(r.person_id!);
                          setSkip(next);
                        }}
                      />
                    )}
                  </td>
                  <td>{r.person_name ?? "—"}</td>
                  <td>{r.idnp_masked}</td>
                  <td>{r.current_cpas}</td>
                  <td>{r.found_cpas}</td>
                  <td>
                    {STATUS[r.status]}
                    {r.note ? ` — ${r.note}` : ""}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {editable && out.rows.some((r) => r.status === "fill") && (
            <div className="bar">
              <button className="b primary" disabled={busy || ticked === 0} onClick={apply}>
                Completează cele bifate
              </button>
            </div>
          )}
        </>
      )}
    </>
  );
}
