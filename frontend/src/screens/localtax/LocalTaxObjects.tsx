import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { Checkbox } from "../../components/Checkbox";
import { day, money } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";

interface TaxObject {
  id: string;
  kind: "building" | "land";
  name: string;
  cadastral_no: string | null;
  address: string | null;
  cuatm: string | null;
  area_m2: string | null;
  taxable_value: string;
  rate_pct: string;
  owned_from: string;
  owned_to: string | null;
  bij_row: number | null;
  bonitate: string | null;
  rate_per_ha: string | null;
  relief: string;
  exempt: boolean;
  exemption_note: string | null;
  note: string | null;
  is_active: boolean;
}

const KIND_LABEL = { building: "Clădire", land: "Teren" } as const;
const EMPTY = {
  kind: "building" as "building" | "land", name: "", cadastral_no: "", address: "", cuatm: "", area_m2: "", taxable_value: "", rate_pct: "",
  owned_from: "", owned_to: "", exempt: false, exemption_note: "", bij_row: "", bonitate: "", rate_per_ha: "", relief: "0",
};

/** Registrul obiectelor impozabile (clădiri, terenuri): baza pentru raportul „Impozit pe bunuri imobiliare”. Cotele le stabilește consiliul local. */
export function LocalTaxObjectsScreen() {
  const { orgId, role } = useShell();
  const [items, setItems] = useState<TaxObject[]>([]);
  const [form, setForm] = useState(EMPTY);
  const [editing, setEditing] = useState<string | null>(null);
  const { busy, error, info, run, setError } = useAction();
  const editable = can(role, POSTING_ROLES);
  const base = `/organizations/${orgId}/local-tax/objects`;

  const load = useCallback(() => {
    api<TaxObject[]>(base)
      .then(setItems)
      .catch((e: Error) => setError(e.message));
  }, [base, setError]);
  useEffect(load, [load]);

  const set = <K extends keyof typeof EMPTY>(k: K, v: (typeof EMPTY)[K]) => setForm((f) => ({ ...f, [k]: v }));
  const body = () => ({
    kind: form.kind, name: form.name.trim(), cadastral_no: form.cadastral_no.trim() || null, address: form.address.trim() || null,
    cuatm: form.cuatm.trim() || null, area_m2: form.area_m2 || null, taxable_value: form.taxable_value, rate_pct: form.rate_pct,
    owned_from: form.owned_from, owned_to: form.owned_to || null, exempt: form.exempt, exemption_note: form.exemption_note.trim() || null,
    bij_row: form.bij_row ? Number(form.bij_row) : null, bonitate: form.bonitate || null, rate_per_ha: form.rate_per_ha || null, relief: form.relief || "0",
  });

  const save = () =>
    run(async () => {
      if (!form.name.trim() || !form.taxable_value || !form.rate_pct || !form.owned_from) throw new Error("Completați denumirea, valoarea impozabilă, cota și data dobândirii");
      await api(editing ? `${base}/${editing}` : base, { method: editing ? "PUT" : "POST", body: body() });
      setForm(EMPTY);
      setEditing(null);
      load();
      return "Obiectul a fost salvat.";
    });

  const edit = (o: TaxObject) => {
    setEditing(o.id);
    setForm({
      kind: o.kind, name: o.name, cadastral_no: o.cadastral_no ?? "", address: o.address ?? "", cuatm: o.cuatm ?? "", area_m2: o.area_m2 ?? "",
      taxable_value: o.taxable_value, rate_pct: o.rate_pct, owned_from: o.owned_from, owned_to: o.owned_to ?? "", exempt: o.exempt, exemption_note: o.exemption_note ?? "",
      bij_row: o.bij_row ? String(o.bij_row) : "", bonitate: o.bonitate ?? "", rate_per_ha: o.rate_per_ha ?? "", relief: o.relief,
    });
  };
  const toggle = (o: TaxObject) =>
    run(async () => {
      await api(`${base}/${o.id}`, { method: "PUT", body: { ...o, is_active: !o.is_active } });
      load();
    });
  const remove = (o: TaxObject) =>
    run(async () => {
      if (!window.confirm(`Ștergeți obiectul „${o.name}”?`)) return;
      await api(`${base}/${o.id}`, { method: "DELETE" });
      load();
    });

  return (
    <>
      <h1>Taxe locale — obiecte impozabile</h1>
      <ReadOnlyNote show={!editable} what="registrul obiectelor impozabile îl gestionează contabilul sau contabilul-șef" />
      <Messages error={error} info={info} />
      {editable && (
        <section>
          <h2>{editing ? "Modificare obiect" : "Obiect nou"}</h2>
          <div className="form">
            <label htmlFor="lt-kind">Tipul</label>
            <select id="lt-kind" value={form.kind} onChange={(e) => set("kind", e.target.value as "building" | "land")}>
              <option value="building">Clădire</option>
              <option value="land">Teren</option>
            </select>
            <label htmlFor="lt-name">Denumirea</label>
            <input id="lt-name" className="wide" value={form.name} onChange={(e) => set("name", e.target.value)} />
            <label htmlFor="lt-cad">Nr. cadastral</label>
            <input id="lt-cad" value={form.cadastral_no} onChange={(e) => set("cadastral_no", e.target.value)} />
            <label htmlFor="lt-addr">Adresa</label>
            <input id="lt-addr" className="wide" value={form.address} onChange={(e) => set("address", e.target.value)} />
            <label htmlFor="lt-cuatm">CUATM</label>
            <input id="lt-cuatm" value={form.cuatm} onChange={(e) => set("cuatm", e.target.value)} />
            <label htmlFor="lt-area">Suprafața, m²</label>
            <input id="lt-area" inputMode="decimal" value={form.area_m2} onChange={(e) => set("area_m2", e.target.value)} />
            <label htmlFor="lt-val">Valoarea impozabilă, lei</label>
            <input id="lt-val" inputMode="decimal" value={form.taxable_value} onChange={(e) => set("taxable_value", e.target.value)} />
            <label htmlFor="lt-rate">Cota, % (stabilită de consiliul local)</label>
            <input id="lt-rate" inputMode="decimal" value={form.rate_pct} onChange={(e) => set("rate_pct", e.target.value)} />
            <label htmlFor="lt-from">Proprietar din</label>
            <input id="lt-from" type="date" value={form.owned_from} onChange={(e) => set("owned_from", e.target.value)} />
            <label htmlFor="lt-to">Până la (dacă a fost înstrăinat)</label>
            <input id="lt-to" type="date" value={form.owned_to} onChange={(e) => set("owned_to", e.target.value)} />
            <label htmlFor="lt-bij">Rândul BIJ17</label>
            <select id="lt-bij" value={form.bij_row} onChange={(e) => set("bij_row", e.target.value)}>
              <option value="">— (în afara BIJ17)</option>
              {["R1 Teren agricol", "R2 Teren neagricol", "R3 Pășuni și fânețe", "R4 Imobil — valoare contabilă", "R5 Imobil — valoare estimată (art. 280 a)", "R6 Imobil — valoare estimată (art. 280 b)", "R7 Imobil — valoare de piață"].map((l, i) => <option key={l} value={i + 1}>{l}</option>)}
            </select>
            <label htmlFor="lt-rha">Cota, lei/ha (R1–R3)</label>
            <input id="lt-rha" inputMode="decimal" value={form.rate_per_ha} onChange={(e) => set("rate_per_ha", e.target.value)} />
            <label htmlFor="lt-bon">Bonitatea (R1–R3)</label>
            <input id="lt-bon" inputMode="decimal" value={form.bonitate} onChange={(e) => set("bonitate", e.target.value)} />
            <label htmlFor="lt-rel">Înlesniri, lei</label>
            <input id="lt-rel" inputMode="decimal" value={form.relief} onChange={(e) => set("relief", e.target.value)} />
            <Checkbox label="Scutit de impozit" checked={form.exempt} onChange={(e) => set("exempt", e.target.checked)} />
            <label htmlFor="lt-ex">Temei scutire</label>
            <input id="lt-ex" className="wide" value={form.exemption_note} onChange={(e) => set("exemption_note", e.target.value)} />
          </div>
          <div className="bar">
            <button className="b primary" onClick={save} disabled={busy}>
              {editing ? "Salvează" : "Adaugă"}
            </button>
            {editing && (
              <button className="b" onClick={() => { setEditing(null); setForm(EMPTY); }}>
                Renunță
              </button>
            )}
          </div>
        </section>
      )}
      <table className="grid">
        <thead>
          <tr>
            <th>Tip</th><th>Obiect</th><th>Nr. cadastral</th><th>Valoarea</th><th>Cota, %</th><th>Proprietar din</th><th>Până la</th><th>Starea</th><th />
          </tr>
        </thead>
        <tbody>
          {items.map((o) => (
            <tr key={o.id}>
              <td>{KIND_LABEL[o.kind]}</td>
              <td>{o.name}</td>
              <td>{o.cadastral_no}</td>
              <td className="num">{money(o.taxable_value)}</td>
              <td className="num">{Number(o.rate_pct)}</td>
              <td>{day(o.owned_from)}</td>
              <td>{o.owned_to ? day(o.owned_to) : ""}</td>
              <td>{o.exempt ? "scutit" : o.is_active ? "activ" : "dezactivat"}</td>
              <td>
                {editable && (
                  <>
                    <button className="b" onClick={() => edit(o)} disabled={busy}>Modifică</button>{" "}
                    <button className="b" onClick={() => toggle(o)} disabled={busy}>{o.is_active ? "Dezactivează" : "Activează"}</button>{" "}
                    <button className="b" onClick={() => remove(o)} disabled={busy}>Șterge</button>
                  </>
                )}
              </td>
            </tr>
          ))}
          {items.length === 0 && (
            <tr>
              <td colSpan={9} className="muted">
                Nu sunt obiecte impozabile. Adăugați clădirile și terenurile organizației pentru a calcula impozitul.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </>
  );
}
