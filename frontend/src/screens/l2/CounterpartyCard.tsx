import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { refreshCatalogs, useCatalogs } from "../../catalog/useCatalogs";
import { Checkbox } from "../../components/Checkbox";
import { day } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

interface Card {
  id: string;
  name: string;
  idno: string | null;
  vat_code: string | null;
  address: string | null;
  kind: string | null;
  director: string | null;
  accountant: string | null;
  phone: string | null;
  email: string | null;
  is_resident: boolean | null;
  group_name: string | null;
  notes: string | null;
  bank_accounts: { id: string; iban: string; bank_name: string | null; currency: string; is_main: boolean }[];
  agreements: { id: string; number: string; agreement_date: string | null; currency: string; conventional_units: boolean; kind: string; is_default: boolean }[];
}
const FIELDS: [keyof Card, string][] = [["name", "Denumirea"], ["idno", "IDNO"], ["vat_code", "Cod TVA"], ["address", "Adresa"], ["director", "Director"], ["accountant", "Contabil-șef"], ["phone", "Telefon"], ["email", "E-mail"], ["group_name", "Grupa"], ["notes", "Observații"]];

/** Fișa completă a contrapartidei: date, conturi bancare, acorduri; creare rapidă după denumire / IDNO. */
export function CounterpartyCard() {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const base = `/organizations/${orgId}/l2`;
  const editable = can(role, POSTING_ROLES);
  const { busy, error, info, run, setError } = useAction();
  const [id, setId] = useState("");
  const [card, setCard] = useState<Card | null>(null);
  const [quick, setQuick] = useState("");
  const [iban, setIban] = useState("");
  const [bankName, setBankName] = useState("");
  const [agNo, setAgNo] = useState("");
  const [agCur, setAgCur] = useState("MDL");
  const [agUc, setAgUc] = useState(false);
  const [agRate, setAgRate] = useState("");

  const load = useCallback(() => {
    if (!id) return setCard(null);
    api<Card>(`${base}/counterparties/${id}`).then(setCard).catch((e: Error) => setError(e.message));
  }, [id, base, setError]);
  useEffect(load, [load]);

  const patch = (k: string, v: unknown) => setCard((c) => (c ? { ...c, [k]: v } : c));
  const save = () =>
    run(async () => {
      if (!card) return;
      const body: Record<string, unknown> = { kind: card.kind, is_resident: card.is_resident };
      for (const [k] of FIELDS) body[k] = (card[k] as string | null) || null;
      await api(`${base}/counterparties/${card.id}`, { method: "PATCH", body });
      refreshCatalogs(orgId);
      return "Fișa a fost salvată.";
    });
  const quickCreate = () =>
    run(async () => {
      const q = quick.trim();
      const r = await api<Card & { existing: boolean }>(`${base}/counterparties/quick`, { method: "POST", body: /^\d{13}$/.test(q) ? { idno: q } : { name: q } });
      refreshCatalogs(orgId);
      setId(r.id);
      setQuick("");
      return r.existing ? "Contrapartida există deja (IDNO)." : "Contrapartida a fost creată.";
    });
  const addBank = () =>
    run(async () => {
      await api(`${base}/counterparties/${id}/bank-accounts`, { method: "POST", body: { iban, bank_name: bankName || null, is_main: !(card?.bank_accounts.length) } });
      setIban("");
      setBankName("");
      load();
    });
  const addAgreement = () =>
    run(async () => {
      await api(`${base}/counterparties/${id}/agreements`, { method: "POST", body: { number: agNo, currency: agCur, conventional_units: agUc, uc_reference_rate: agRate || null, is_default: !(card?.agreements.length) } });
      setAgNo("");
      load();
    });

  return (
    <>
      <h1>Contrapartide — fișa completă</h1>
      <Messages error={error} info={info} />
      <div className="form">
        <label htmlFor="cc-sel">Contrapartidă</label>
        <select id="cc-sel" value={id} onChange={(e) => setId(e.target.value)}>
          <option value="">— alegeți —</option>
          {catalogs.counterparties.map((c) => <option key={c.id} value={c.id}>{c.name} {c.idno ?? ""}</option>)}
        </select>
        {editable && (
          <>
            <label htmlFor="cc-quick">Creare rapidă (denumire sau IDNO)</label>
            <input id="cc-quick" value={quick} onChange={(e) => setQuick(e.target.value)} />
            <button className="b" onClick={quickCreate} disabled={busy || !quick.trim()}>Creează</button>
          </>
        )}
      </div>
      {card && (
        <>
          <section>
            <h2>Date</h2>
            <div className="form">
              {FIELDS.map(([k, label]) => (
                <div key={k} style={{ display: "contents" }}>
                  <label htmlFor={`cc-${k}`}>{label}</label>
                  <input id={`cc-${k}`} value={(card[k] as string | null) ?? ""} disabled={!editable} onChange={(e) => patch(k, e.target.value)} />
                </div>
              ))}
              <label htmlFor="cc-kind">Tip</label>
              <select id="cc-kind" value={card.kind ?? "both"} disabled={!editable} onChange={(e) => patch("kind", e.target.value)}>
                <option value="supplier">Furnizor</option>
                <option value="customer">Cumpărător</option>
                <option value="both">Furnizor și cumpărător</option>
              </select>
              <Checkbox label="Rezident" checked={card.is_resident !== false} disabled={!editable} onChange={(e) => patch("is_resident", e.target.checked)} />
            </div>
            {editable && <div className="bar"><button className="b primary" onClick={save} disabled={busy}>Salvează</button></div>}
          </section>
          <section>
            <h2>Conturi bancare</h2>
            <table className="grid">
              <thead><tr><th>IBAN</th><th>Banca</th><th>Valuta</th><th>Principal</th></tr></thead>
              <tbody>{card.bank_accounts.map((b) => <tr key={b.id}><td>{b.iban}</td><td>{b.bank_name}</td><td>{b.currency}</td><td>{b.is_main ? "da" : ""}</td></tr>)}</tbody>
            </table>
            {editable && (
              <div className="form">
                <label htmlFor="cc-iban">IBAN</label>
                <input id="cc-iban" value={iban} onChange={(e) => setIban(e.target.value)} />
                <label htmlFor="cc-bank">Banca</label>
                <input id="cc-bank" value={bankName} onChange={(e) => setBankName(e.target.value)} />
                <button className="b" onClick={addBank} disabled={busy || iban.trim().length < 15}>Adaugă cont</button>
              </div>
            )}
          </section>
          <section>
            <h2>Acorduri</h2>
            <table className="grid">
              <thead><tr><th>Nr.</th><th>Data</th><th>Tip</th><th>Valuta</th><th>U.c.</th><th>Implicit</th></tr></thead>
              <tbody>{card.agreements.map((a) => <tr key={a.id}><td>{a.number}</td><td>{day(a.agreement_date)}</td><td>{a.kind}</td><td>{a.currency}</td><td>{a.conventional_units ? "da" : ""}</td><td>{a.is_default ? "da" : ""}</td></tr>)}</tbody>
            </table>
            {editable && (
              <div className="form">
                <label htmlFor="cc-agno">Nr. acord</label>
                <input id="cc-agno" value={agNo} onChange={(e) => setAgNo(e.target.value)} />
                <label htmlFor="cc-agcur">Valuta</label>
                <input id="cc-agcur" value={agCur} maxLength={3} onChange={(e) => setAgCur(e.target.value.toUpperCase())} />
                <Checkbox label="Unități convenționale" checked={agUc} onChange={(e) => setAgUc(e.target.checked)} />
                {agUc && (
                  <>
                    <label htmlFor="cc-agrate">Curs de referință</label>
                    <input id="cc-agrate" className="num" value={agRate} onChange={(e) => setAgRate(e.target.value)} />
                  </>
                )}
                <button className="b" onClick={addAgreement} disabled={busy || !agNo.trim()}>Adaugă acord</button>
              </div>
            )}
          </section>
        </>
      )}
    </>
  );
}
