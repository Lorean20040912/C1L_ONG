import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { Funder } from "../../api/ffx";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";

/** Nomenclatorul finanțatorilor (ALDA, ERIX, INGRES...): analitica 537 / 425 / 243 se deschide pe finanțator. */
export function FundersScreen() {
  const { orgId, role } = useShell();
  const [funders, setFunders] = useState<Funder[]>([]);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const { busy, error, info, run, setError } = useAction();
  const editable = can(role, POSTING_ROLES);
  const base = `/organizations/${orgId}/funders`;

  const load = useCallback(() => {
    api<Funder[]>(base)
      .then(setFunders)
      .catch((e: Error) => setError(e.message));
  }, [base, setError]);
  useEffect(load, [load]);

  const add = () =>
    run(async () => {
      if (!code.trim() || !name.trim())
        throw new Error("Completați codul și denumirea finanțatorului");
      await api(base, {
        method: "POST",
        body: { code: code.trim(), name: name.trim() },
      });
      setCode("");
      setName("");
      load();
      return "Finanțatorul a fost adăugat.";
    });

  const toggle = (f: Funder) =>
    run(async () => {
      await api(`${base}/${f.id}`, {
        method: "PUT",
        body: {
          code: f.code,
          name: f.name,
          donor_id: f.donor_id,
          is_active: !f.is_active,
        },
      });
      load();
    });

  return (
    <>
      <h1>Finanțatori</h1>
      <ReadOnlyNote
        show={!editable}
        what="finanțatorii îi gestionează contabilul sau contabilul-șef"
      />
      <Messages error={error} info={info} />
      {editable && (
        <details className="add">
          <summary>+ Finanțator nou</summary>
          <div className="form">
            <label htmlFor="f-code">Cod (ex. ALDA)</label>
            <input
              id="f-code"
              value={code}
              onChange={(e) => setCode(e.target.value)}
            />
            <label htmlFor="f-name">Denumirea</label>
            <input
              id="f-name"
              className="wide"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>
          <div className="bar">
            <button className="b primary" onClick={add} disabled={busy}>
              Adaugă
            </button>
          </div>
        </details>
      )}
      <table className="grid">
        <thead>
          <tr>
            <th>Cod</th>
            <th>Denumirea</th>
            <th>Starea</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {funders.map((f) => (
            <tr key={f.id}>
              <td>{f.code}</td>
              <td>{f.name}</td>
              <td>{f.is_active ? "activ" : "dezactivat"}</td>
              <td>
                {editable && (
                  <button
                    className="b"
                    onClick={() => toggle(f)}
                    disabled={busy}
                  >
                    {f.is_active ? "Dezactivează" : "Activează"}
                  </button>
                )}
              </td>
            </tr>
          ))}
          {funders.length === 0 && (
            <tr>
              <td colSpan={4} className="muted">
                Nu sunt finanțatori. Adăugați-i înainte de a înregistra surse
                finanțate.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </>
  );
}
