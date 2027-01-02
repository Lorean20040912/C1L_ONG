import { useCallback, useEffect, useState } from "react";
import { api, apiDownload } from "../../api/client";
import { useAction } from "../../lib/useAction";
import { ADMIN_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

interface Row {
  id: string;
  kind: string;
  screen: string | null;
  text: string;
  status: string;
  created_at: string;
  author: string | null;
}
const KIND: Record<string, string> = {
  problem: "Problemă",
  idea: "Idee",
  question: "Întrebare",
};

/** Observațiile de la testare: cine, pe ce ecran, ce; bifați ce e rezolvat, descărcați lista. */
export function FeedbackListScreen() {
  const { orgId, role } = useShell();
  const [rows, setRows] = useState<Row[]>([]);
  const [onlyNew, setOnlyNew] = useState(true);
  const { busy, error, info, run } = useAction();
  const admin = can(role, ADMIN_ROLES);
  const url = `/organizations/${orgId}/feedback`;
  const load = useCallback(
    () => run(async () => setRows(await api<Row[]>(url))),
    [url, run],
  );
  useEffect(() => void load(), [load]);
  const toggle = (r: Row) =>
    run(async () => {
      const upd = await api<Row>(`${url}/${r.id}`, {
        method: "PUT",
        body: { status: r.status === "done" ? "new" : "done" },
      });
      setRows((x) => x.map((y) => (y.id === r.id ? upd : y)));
    });
  const shown = rows.filter((r) => !onlyNew || r.status !== "done");
  return (
    <>
      <h1>Observații de la testare</h1>
      <div className="hint">
        Tot ce au trimis utilizatorii cu butonul „Raportează o problemă” (jos,
        lângă Asistent).
        {admin
          ? " Bifați ce e rezolvat; descărcați lista ca s-o trimiteți programatorului."
          : " Vedeți doar ce ați trimis dvs."}
      </div>
      <div className="bar">
        <label>
          <input
            type="checkbox"
            checked={onlyNew}
            onChange={(e) => setOnlyNew(e.target.checked)}
          />{" "}
          doar nerezolvate
        </label>
        {admin && (
          <button
            className="b"
            onClick={() =>
              apiDownload(`${url}/export.csv`, "observatii-testare.csv")
            }
          >
            Descarcă (Excel / CSV)
          </button>
        )}
      </div>
      <Messages error={error} info={info} />
      <table className="grid">
        <thead>
          <tr>
            <th>Data</th>
            <th>Autor</th>
            <th>Tip</th>
            <th>Ecran</th>
            <th>Text</th>
            <th>Rezolvat</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((r) => (
            <tr key={r.id}>
              <td>{new Date(r.created_at).toLocaleString("ro-MD")}</td>
              <td>{r.author}</td>
              <td>{KIND[r.kind] ?? r.kind}</td>
              <td>{r.screen}</td>
              <td style={{ whiteSpace: "pre-wrap", maxWidth: 520 }}>
                {r.text}
              </td>
              <td>
                <input
                  type="checkbox"
                  checked={r.status === "done"}
                  disabled={!admin || busy}
                  onChange={() => toggle(r)}
                  aria-label="Rezolvat"
                />
              </td>
            </tr>
          ))}
          {shown.length === 0 && (
            <tr>
              <td colSpan={6} className="muted">
                Nu sunt observații.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </>
  );
}
