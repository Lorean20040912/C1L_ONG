import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { day, money } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";

interface Levy { id: string; period_from: string; code: string; base: string; rate: string; relief: string; local_part: string; cuatm: string | null; subdivision: string | null; note: string | null }

export const TL13_CODES: [string, string][] = [
  ["114412", "Amenajarea teritoriului"], ["142211", "Licitații și loterii"], ["114414", "Amplasarea publicității"], ["114423", "Simbolica locală"],
  ["114418", "Unități comerciale / servicii sociale"], ["114411", "Taxa de piață"], ["114421", "Cazare"], ["114422", "Balneară"],
  ["114413", "Transport auto de călători"], ["114416", "Parcare"], ["114415", "Dispozitive publicitare"],
];
const EMPTY = { period_from: "", code: "114411", base: "", rate: "", relief: "0", local_part: "0", cuatm: "", subdivision: "" };

/** Liniile dării de seamă TL13 (taxe locale): pe trimestru, bază × cotă − înlesniri; raportul „TL13” le însumează. */
export function LocalTaxLeviesScreen() {
  const { orgId, role } = useShell();
  const [items, setItems] = useState<Levy[]>([]);
  const [form, setForm] = useState(EMPTY);
  const { busy, error, info, run, setError } = useAction();
  const editable = can(role, POSTING_ROLES);
  const base = `/organizations/${orgId}/local-tax/levies`;
  const load = useCallback(() => { api<Levy[]>(base).then(setItems).catch((e: Error) => setError(e.message)); }, [base, setError]);
  useEffect(load, [load]);
  const set = (k: keyof typeof EMPTY, v: string) => setForm((f) => ({ ...f, [k]: v }));

  const add = () =>
    run(async () => {
      if (!form.period_from || !form.base || !form.rate) throw new Error("Completați începutul trimestrului, baza și cota");
      await api(base, { method: "POST", body: { ...form, cuatm: form.cuatm || null, subdivision: form.subdivision || null } });
      setForm(EMPTY);
      load();
      return "Linia a fost adăugată.";
    });
  const remove = (v: Levy) =>
    run(async () => {
      if (!window.confirm("Ștergeți linia?")) return;
      await api(`${base}/${v.id}`, { method: "DELETE" });
      load();
    });

  return (
    <>
      <h1>Taxe locale — linii TL13</h1>
      <ReadOnlyNote show={!editable} what="liniile TL13 le gestionează contabilul sau contabilul-șef" />
      <Messages error={error} info={info} />
      {editable && (
        <section>
          <h2>Linie nouă</h2>
          <div className="form">
            <label htmlFor="tl-p">Începutul trimestrului</label>
            <input id="tl-p" type="date" value={form.period_from} onChange={(e) => set("period_from", e.target.value)} />
            <label htmlFor="tl-c">Taxa (cod bugetar)</label>
            <select id="tl-c" value={form.code} onChange={(e) => set("code", e.target.value)}>
              {TL13_CODES.map(([c, n]) => <option key={c} value={c}>{c} — {n}</option>)}
            </select>
            <label htmlFor="tl-b">Baza impozabilă</label>
            <input id="tl-b" inputMode="decimal" value={form.base} onChange={(e) => set("base", e.target.value)} />
            <label htmlFor="tl-r">Cota</label>
            <input id="tl-r" inputMode="decimal" value={form.rate} onChange={(e) => set("rate", e.target.value)} />
            <label htmlFor="tl-l">Înlesniri</label>
            <input id="tl-l" inputMode="decimal" value={form.relief} onChange={(e) => set("relief", e.target.value)} />
            <label htmlFor="tl-o">Din care autorități locale</label>
            <input id="tl-o" inputMode="decimal" value={form.local_part} onChange={(e) => set("local_part", e.target.value)} />
            <label htmlFor="tl-u">CUATM localitate</label>
            <input id="tl-u" value={form.cuatm} onChange={(e) => set("cuatm", e.target.value)} />
            <label htmlFor="tl-s">Subdiviziunea</label>
            <input id="tl-s" value={form.subdivision} onChange={(e) => set("subdivision", e.target.value)} />
          </div>
          <div className="bar"><button className="b primary" onClick={add} disabled={busy}>Adaugă</button></div>
        </section>
      )}
      <table className="grid">
        <thead><tr><th>Trimestrul</th><th>Cod</th><th>Baza</th><th>Cota</th><th>Înlesniri</th><th>Autorități locale</th><th>CUATM</th><th /></tr></thead>
        <tbody>
          {items.map((v) => (
            <tr key={v.id}>
              <td>{day(v.period_from)}</td><td>{v.code}</td><td className="num">{money(v.base)}</td><td className="num">{Number(v.rate)}</td>
              <td className="num">{money(v.relief)}</td><td className="num">{money(v.local_part)}</td><td>{v.cuatm}</td>
              <td>{editable && <button className="b" onClick={() => remove(v)} disabled={busy}>Șterge</button>}</td>
            </tr>
          ))}
          {items.length === 0 && <tr><td colSpan={8} className="muted">Nu sunt linii TL13.</td></tr>}
        </tbody>
      </table>
    </>
  );
}
