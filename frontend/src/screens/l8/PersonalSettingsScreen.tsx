import { useState } from "react";
import { api } from "../../api/client";
import { useAction } from "../../lib/useAction";
import { useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";
import { Field, useOrgApi } from "./ui";

interface Pref { scope: string; key: string; value: unknown }

/** 3.8 Setări personale de utilizator: valori implicite, coloane salvate pe liste, filtre. */
export function PersonalSettingsScreen() {
  const { orgId } = useShell();
  const prefs = useOrgApi<Pref[]>("/prefs");
  const { error, info, run } = useAction();
  const get = (scope: string, key: string, d = "") => String((prefs.data?.find((p) => p.scope === scope && p.key === key)?.value as string | undefined) ?? d);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const val = (k: string, scope = "general") => draft[k] ?? get(scope, k);
  const save = (scope: string, key: string, value: unknown) =>
    run(async () => {
      await api(`/organizations/${orgId}/prefs/${scope}/${key}`, { method: "PUT", body: { value } });
      await prefs.reload();
      return "Setarea a fost salvată.";
    });
  return (
    <>
      <h1>Setări personale</h1>
      <Messages error={error ?? prefs.error} info={info} />
      <div className="form">
        <Field label="Perioada implicită a rapoartelor">
          <select value={val("report_period")} onChange={(e) => { setDraft({ ...draft, report_period: e.target.value }); save("general", "report_period", e.target.value); }}>
            <option value="">luna curentă</option><option value="quarter">trimestrul curent</option><option value="year">anul curent</option>
          </select>
        </Field>
        <Field label="Rânduri pe pagină în liste">
          <select value={val("page_size") || "50"} onChange={(e) => { setDraft({ ...draft, page_size: e.target.value }); save("general", "page_size", e.target.value); }}>
            {["25", "50", "100", "200"].map((n) => <option key={n}>{n}</option>)}
          </select>
        </Field>
        <Field label="Persoana responsabilă implicită (în documente)">
          <input value={val("default_responsible", "defaults")} onChange={(e) => setDraft({ ...draft, default_responsible: e.target.value })} onBlur={() => draft.default_responsible !== undefined && save("defaults", "default_responsible", draft.default_responsible)} />
        </Field>
      </div>
      <h3>Coloane salvate pe liste</h3>
      <ul>
        {prefs.data?.filter((p) => p.scope === "columns").map((p) => (
          <li key={p.key}>
            {p.key} <button className="link" onClick={() => run(async () => { await api(`/organizations/${orgId}/prefs/columns/${p.key}`, { method: "DELETE" }); await prefs.reload(); return "Restabilit implicit."; })}>restabilește</button>
          </li>
        ))}
        {!prefs.data?.some((p) => p.scope === "columns") && <li className="hint">Nicio listă personalizată (folosiți „⚙ Coloane” în liste).</li>}
      </ul>
    </>
  );
}
