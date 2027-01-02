import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { IbanField } from "../../components/IbanField";
import { ibanInfo, prettyIban } from "../../lib/iban";
import { refreshCatalogs, useCatalogs } from "../../catalog/useCatalogs";
import { useAction } from "../../lib/useAction";
import { ADMIN_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "./Messages";

/** Contul bancar se leagă de 242 (lei), 243 (valută) sau 244 (conturi speciale); 241 e Casa, nu bancă. */
const BANK_CODES = ["242", "243", "244"];
const fits = (code: string, currency: string) =>
  BANK_CODES.some((c) => code.startsWith(c)) &&
  !(currency === "MDL" ? code.startsWith("243") : code.startsWith("242"));

/** Conturile bancare ale organizației, legate de conturile contabile 242 / 243 (și, opțional, de un grant). */
export function BankAccountsScreen() {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const hasGrants = catalogs.grants.length > 0;
  const [iban, setIban] = useState("");
  const [bankName, setBankName] = useState("");
  const [currency, setCurrency] = useState("MDL");
  const [accountId, setAccountId] = useState("");
  const [grantId, setGrantId] = useState("");
  const { busy, error, info, run } = useAction();
  const editable = can(role, ADMIN_ROLES);

  const ib = ibanInfo(iban);
  const bankAccounts = catalogs.accounts.filter(
    (a) => !a.is_group && fits(a.code, currency),
  );
  // banca — din IBAN; contul contabil — după valută (242 lei, 243 valută), cât timp utilizatorul nu a ales altul
  useEffect(() => {
    if (!bankAccounts.some((a) => a.id === accountId))
      setAccountId(bankAccounts[0]?.id ?? "");
  }, [currency, catalogs.accounts]); // eslint-disable-line react-hooks/exhaustive-deps
  const code = (id: string | null) =>
    catalogs.accounts.find((a) => a.id === id)?.code ?? "";
  const grant = (id: string | null) =>
    catalogs.grants.find((g) => g.id === id)?.code ?? "";

  const save = () =>
    run(async () => {
      if (ib.error) throw new Error(ib.error);
      if (!accountId)
        throw new Error(
          `Nu există contul contabil ${currency === "MDL" ? "242" : "243"} — adăugați-l în planul de conturi`,
        );
      await api(`/organizations/${orgId}/bank-accounts`, {
        method: "POST",
        body: {
          iban: ib.iban,
          bank_name: bankName.trim() || ib.bankName,
          currency,
          account_id: accountId,
          grant_id: grantId || null,
        },
      });
      refreshCatalogs(orgId);
      setIban("");
      setBankName("");
      setGrantId("");
      return "Contul bancar a fost adăugat.";
    });

  return (
    <>
      <h1>Conturi bancare</h1>
      <ReadOnlyNote
        show={!editable}
        what="conturile le adaugă administratorul sau contabilul-șef"
      />
      <Messages error={error} info={info} />
      <table className="grid">
        <thead>
          <tr>
            <th>IBAN</th>
            <th>Banca</th>
            <th>Valuta</th>
            <th>Cont contabil</th>
            {hasGrants && <th>Grant dedicat</th>}
          </tr>
        </thead>
        <tbody>
          {catalogs.bankAccounts.map((b) => (
            <tr key={b.id}>
              <td style={{ fontFamily: "monospace" }}>{prettyIban(b.iban)}</td>
              <td>{b.bank_name}</td>
              <td>{b.currency}</td>
              <td>{code(b.account_id)}</td>
              {hasGrants && <td>{grant(b.grant_id)}</td>}
            </tr>
          ))}
          {catalogs.bankAccounts.length === 0 && (
            <tr>
              <td colSpan={5} className="muted">
                Nu sunt conturi bancare.
              </td>
            </tr>
          )}
        </tbody>
      </table>
      {editable && (
        <details className="add">
          <summary>+ Cont nou</summary>
          <div className="form">
            <label htmlFor="b-iban">IBAN</label>
            <IbanField id="b-iban" value={iban} onChange={setIban} />
            <label htmlFor="b-bank">Banca</label>
            <input
              id="b-bank"
              value={bankName}
              onChange={(e) => setBankName(e.target.value)}
              placeholder={ib.bankName ?? "se completează din IBAN"}
            />
            <label htmlFor="b-cur">Valuta</label>
            <select
              id="b-cur"
              value={currency}
              onChange={(e) => setCurrency(e.target.value)}
            >
              {["MDL", "EUR", "USD", "RON"].map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
            <label htmlFor="b-acc">Cont contabil</label>
            <select
              id="b-acc"
              value={accountId}
              onChange={(e) => setAccountId(e.target.value)}
            >
              {bankAccounts.length === 0 && (
                <option value="">
                  — nu există {currency === "MDL" ? "242" : "243"} —
                </option>
              )}
              {bankAccounts.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.code} {a.name}
                </option>
              ))}
            </select>
            {hasGrants && (
              <>
                <label htmlFor="b-grant">Grant dedicat</label>
                <select
                  id="b-grant"
                  value={grantId}
                  onChange={(e) => setGrantId(e.target.value)}
                >
                  <option value="">— nu —</option>
                  {catalogs.grants.map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.code} {g.title}
                    </option>
                  ))}
                </select>
              </>
            )}
          </div>
          <div className="hint">
            Banca se recunoaște din IBAN (literele 5–6: AG — maib, ML —
            Moldindconbank, VI — Victoriabank…). Contul contabil se alege după
            valută: 242 pentru lei, 243 pentru valută. Contul dedicat unui
            grant: încasările pe el se înregistrează ca tranșe ale grantului.
          </div>
          <div className="bar">
            <button
              className="b primary"
              onClick={save}
              disabled={busy || !!ib.error}
            >
              Adaugă contul
            </button>
          </div>
        </details>
      )}
    </>
  );
}
