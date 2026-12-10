import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { refreshCatalogs, useCatalogs } from "../../catalog/useCatalogs";
import { Checkbox } from "../../components/Checkbox";
import { IbanField } from "../../components/IbanField";
import { type CpBankAccount, TAX_KIND_LABELS, ibanInfo, prettyIban } from "../../lib/iban";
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
  bank_accounts: CpBankAccount[];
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
  const [bankPurpose, setBankPurpose] = useState("");
  const [bankTax, setBankTax] = useState("");
  const [bankCur, setBankCur] = useState("MDL");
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
      const ib = ibanInfo(iban);
      if (ib.error) throw new Error(ib.error);
      await api(`${base}/counterparties/${id}/bank-accounts`, {
        method: "POST",
        body: { iban: ib.iban, bank_name: bankName || null, currency: bankCur, purpose: bankPurpose || null, tax_kind: bankTax || null },
      });
      setIban("");
      setBankName("");
      setBankPurpose("");
      setBankTax("");
      load();
      return "Contul a fost adăugat.";
    });
  const bankAction = (b: CpBankAccount, action: "main" | "delete") =>
    run(async () => {
      const url = `${base}/counterparties/${id}/bank-accounts/${b.id}`;
      if (action === "delete") {
        if (!confirm(`Ștergeți contul ${prettyIban(b.iban)}?`)) return;
        await api(url, { method: "DELETE" });
      } else await api(url, { method: "PUT", body: { ...b, is_main: true } });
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
              <thead><tr><th>IBAN</th><th>Banca</th><th>Destinația</th><th>Pentru plata</th><th>Valuta</th><th>Principal</th>{editable && <th></th>}</tr></thead>
              <tbody>
                {card.bank_accounts.map((b) => (
                  <tr key={b.id}>
                    <td style={{ fontFamily: "monospace" }}>{prettyIban(b.iban)}</td>
                    <td>{b.bank_name}</td>
                    <td>{b.purpose}</td>
                    <td>{b.tax_kind ? TAX_KIND_LABELS[b.tax_kind] : ""}</td>
                    <td>{b.currency}</td>
                    <td>{b.is_main ? "da" : ""}</td>
                    {editable && (
                      <td>
                        {!b.is_main && <button className="b" onClick={() => bankAction(b, "main")} disabled={busy}>Principal</button>}{" "}
                        <button className="b" onClick={() => bankAction(b, "delete")} disabled={busy}>Șterge</button>
                      </td>
                    )}
                  </tr>
                ))}
                {card.bank_accounts.length === 0 && <tr><td colSpan={7} className="muted">Nu sunt conturi — adăugați IBAN-ul mai jos.</td></tr>}
              </tbody>
            </table>
            {editable && (
              <>
                <div className="form">
                  <label htmlFor="cc-iban">IBAN</label>
                  <IbanField id="cc-iban" value={iban} onChange={setIban} />
                  <label htmlFor="cc-bank">Banca</label>
                  <input id="cc-bank" value={bankName} onChange={(e) => setBankName(e.target.value)} placeholder={ibanInfo(iban).bankName ?? "se completează din IBAN"} />
                  <label htmlFor="cc-purpose">Destinația</label>
                  <input id="cc-purpose" value={bankPurpose} onChange={(e) => setBankPurpose(e.target.value)} placeholder="de ex. Impozit pe venit — Trezoreria Centru" />
                  <label htmlFor="cc-tax">Pentru plata</label>
                  <select id="cc-tax" value={bankTax} onChange={(e) => setBankTax(e.target.value)}>
                    <option value="">— oricare —</option>
                    {Object.entries(TAX_KIND_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                  </select>
                  <label htmlFor="cc-cur">Valuta</label>
                  <select id="cc-cur" value={bankCur} onChange={(e) => setBankCur(e.target.value)}>
                    {["MDL", "EUR", "USD", "RON"].map((c) => <option key={c}>{c}</option>)}
                  </select>
                  <button className="b" onClick={addBank} disabled={busy || !!ibanInfo(iban).error}>Adaugă cont</button>
                </div>
                <div className="hint">
                  Un beneficiar poate avea mai multe IBAN-uri (Ministerul Finanțelor — câte unul pe impozit și trezorerie). „Pentru plata” alege
                  singur IBAN-ul în plata cumulată a impozitelor; în ordinul de plată contul se alege din listă.
                </div>
              </>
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
