import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { Person } from "../../api/payroll";
import { refreshCatalogs, useCatalogs } from "../../catalog/useCatalogs";
import { day, money, parseAmount, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";
import { BudgetLineSelect } from "../BudgetLineSelect";
import { StatusIcon } from "../StatusIcon";

interface Acc {
  id: string;
  code: string;
  name: string;
}
interface Meta {
  kinds: Record<string, string>;
  purposes: Record<string, string>;
  debit_accounts: Record<string, Acc[]>;
  use_accounts: Record<string, Acc[]>;
  credit_accounts: Record<string, Acc | null>;
  note: string;
}
interface Entry {
  entry_date: string;
  debit_account: string;
  credit_account: string;
  amount: string;
}
interface Use {
  id: string;
  use_date: string;
  amount: string;
  expense_account: string;
  description: string | null;
}
interface Donation {
  id: string;
  document_id: string;
  kind: string;
  kind_label: string;
  purpose: string;
  doc_number: string | null;
  doc_date: string | null;
  amount: string;
  description: string | null;
  donor: string | null;
  grant_id: string | null;
  grant_label: string | null;
  budget_line_id: string | null;
  debit_account: string | null;
  credit_account: string | null;
  is_posted: boolean | null;
  used: string;
  remaining: string | null;
  uses: Use[];
  entries: Entry[];
}

const EMPTY = {
  kind: "goods",
  purpose: "general",
  doc_number: "",
  doc_date: today(),
  amount: "",
  description: "",
  donor_type: "counterparty",
  donor_counterparty_id: "",
  donor_person_id: "",
  donor_name: "",
  grant_mode: "existing",
  grant_id: "",
  new_grant_title: "",
  budget_line_id: "",
  debit_account_id: "",
  money_via: "bank",
  bank_account_id: "",
};

/** „Donație” — pentru donațiile mici (un voucher, un proiect mic, bunuri primite gratuit), cu puțină raportare. */
export function DonationsScreen() {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const base = `/organizations/${orgId}/donations`;
  const [rows, setRows] = useState<Donation[] | null>(null);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [persons, setPersons] = useState<Person[]>([]);
  const [form, setForm] = useState(EMPTY);
  const [open, setOpen] = useState<Donation | null>(null);
  const EMPTY_USE = { use_date: today(), amount: "", expense_account_id: "", budget_line_id: "", description: "" };
  const [use, setUse] = useState(EMPTY_USE);
  const { busy, error, info, run } = useAction();
  const editable = can(role, POSTING_ROLES);

  const load = useCallback(() => {
    api<Donation[]>(base).then(setRows, () => setRows([]));
    api<Meta>(`${base}/meta`).then(setMeta, () => setMeta(null));
    api<Person[]>(`/organizations/${orgId}/persons`).then(setPersons, () => setPersons([]));
  }, [base, orgId]);
  useEffect(load, [load]);

  const set = (patch: Partial<typeof EMPTY>) => setForm((f) => ({ ...f, ...patch }));
  const debitList = meta?.debit_accounts[`${form.kind}:${form.purpose}`] ?? [];
  const credit = meta?.credit_accounts[form.purpose];
  const grant = catalogs.grants.find((g) => g.id === form.grant_id);

  const openOne = (d: Donation) =>
    run(async () => {
      setOpen(await api<Donation>(`${base}/${d.id}`));
      setUse(EMPTY_USE);
    });

  const save = () =>
    run(async () => {
      const amount = parseAmount(form.amount);
      if (!amount) throw new Error("Indicați valoarea donației");
      const targeted = form.purpose === "targeted";
      const body = {
        kind: form.kind,
        purpose: form.purpose,
        doc_number: form.doc_number || null,
        doc_date: form.doc_date,
        amount,
        description: form.description || null,
        donor_counterparty_id: form.donor_type === "counterparty" ? form.donor_counterparty_id || null : null,
        donor_person_id: form.donor_type === "person" ? form.donor_person_id || null : null,
        donor_name: form.donor_type === "name" ? form.donor_name || null : null,
        grant_id: targeted && form.grant_mode === "existing" ? form.grant_id || null : null,
        new_grant: targeted && form.grant_mode === "new" ? { title: form.new_grant_title } : null,
        budget_line_id: targeted && form.grant_mode === "existing" ? form.budget_line_id || null : null,
        debit_account_id: form.kind === "money" ? null : form.debit_account_id || null,
        bank_account_id: form.kind === "money" && form.money_via === "bank" ? form.bank_account_id || null : null,
        post: true,
      };
      const saved = await api<Donation>(base, { method: "POST", body });
      setForm(EMPTY);
      setOpen(saved);
      setUse(EMPTY_USE);
      if (body.new_grant) refreshCatalogs(orgId);
      load();
      return "Donația a fost înregistrată.";
    });

  const toggle = (d: Donation) =>
    run(async () => {
      setOpen(await api<Donation>(`${base}/${d.id}/${d.is_posted ? "unpost" : "post"}`, { method: "POST" }));
      load();
    });

  const remove = (d: Donation) =>
    run(async () => {
      await api(`${base}/${d.id}`, { method: "DELETE" });
      setOpen(null);
      load();
      return "Donația a fost ștearsă.";
    });

  const addUse = (d: Donation) =>
    run(async () => {
      const amount = parseAmount(use.amount);
      if (!amount) throw new Error("Indicați suma folosită");
      const saved = await api<Donation>(`${base}/${d.id}/uses`, {
        method: "POST",
        body: {
          ...use,
          amount,
          budget_line_id: d.purpose === "targeted" ? use.budget_line_id || d.budget_line_id || null : null,
          description: use.description || null,
        },
      });
      setOpen(saved);
      setUse({ ...use, amount: "", description: "" });
      load();
      return "Folosirea a fost înregistrată.";
    });

  const removeUse = (d: Donation, u: Use) =>
    run(async () => {
      setOpen(await api<Donation>(`${base}/${d.id}/uses/${u.id}`, { method: "DELETE" }));
      load();
    });

  const useGrant = catalogs.grants.filter((g) => g.id === open?.grant_id);

  return (
    <>
      <h1>Donații</h1>
      <div className="hint">
        Pentru donațiile mici: bani, bunuri (marfă, materiale), un voucher sau servicii primite gratuit.
        <br />
        <b>Cu destinație</b> (pentru un proiect anume): se trece pe 537, iar venitul (616) apare pe măsură ce se
        folosește, la închiderea lunii. <b>Fără destinație</b>: venit direct pe 617.
        {meta && (
          <>
            <br />
            {meta.note}
          </>
        )}
      </div>
      <ReadOnlyNote show={!editable} what="donațiile le introduce contabilul" />
      <Messages error={error} info={info} />
      <table className="grid">
        <thead>
          <tr>
            <th style={{ width: 24 }} />
            <th>Nr.</th>
            <th>Data</th>
            <th>Ce s-a primit</th>
            <th>Donator</th>
            <th>Destinație</th>
            <th className="num">Valoarea</th>
            <th className="num">Rămas</th>
            <th>Dt / Kt</th>
          </tr>
        </thead>
        <tbody>
          {rows?.map((d) => (
            <tr key={d.id} className={open?.id === d.id ? "sel" : ""} onClick={() => openOne(d)} style={{ cursor: "pointer" }}>
              <td>
                <StatusIcon posted={!!d.is_posted} />
              </td>
              <td>{d.doc_number}</td>
              <td>{day(d.doc_date)}</td>
              <td>{d.kind_label}</td>
              <td>{d.donor}</td>
              <td>{d.purpose === "targeted" ? (d.grant_label ?? "cu destinație") : "fără destinație"}</td>
              <td className="num">{money(d.amount)}</td>
              <td className="num">{d.remaining === null ? "" : money(d.remaining)}</td>
              <td>{d.kind === "money" ? "prin bancă / casă" : `${d.debit_account ?? ""} / ${d.credit_account ?? ""}`}</td>
            </tr>
          ))}
          {rows?.length === 0 && (
            <tr>
              <td colSpan={9} className="muted">
                Nu sunt donații.
              </td>
            </tr>
          )}
        </tbody>
      </table>

      {open && (
        <div className="card" style={{ marginTop: 12 }}>
          <h2>
            Donația {open.doc_number} din {day(open.doc_date)} — {money(open.amount)} lei
          </h2>
          {open.entries.length > 0 ? (
            <table className="grid dtkt">
              <thead>
                <tr>
                  <th>Data</th>
                  <th>Dt</th>
                  <th>Kt</th>
                  <th className="num">Suma</th>
                </tr>
              </thead>
              <tbody>
                {open.entries.map((e, i) => (
                  <tr key={i}>
                    <td>{day(e.entry_date)}</td>
                    <td>{e.debit_account}</td>
                    <td>{e.credit_account}</td>
                    <td className="num">{money(e.amount)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <div className="muted">Nu e înregistrată încă.</div>
          )}
          {editable && (
            <div className="bar">
              <button className="b" disabled={busy} onClick={() => toggle(open)}>
                {open.is_posted ? "Anulează înregistrarea" : "Înregistrează"}
              </button>
              {!open.is_posted && (
                <button className="b" disabled={busy} onClick={() => remove(open)}>
                  Șterge
                </button>
              )}
            </div>
          )}
          {(open.kind === "goods" || open.kind === "voucher") && (
            <>
              <h3>Folosirea (cheltuiala)</h3>
              <div className="hint">
                Când bunurile sau voucherul se folosesc, treceți aici suma: Dt cheltuieli — Kt contul donației.
                {open.purpose === "targeted" && " La sfârșitul lunii programul recunoaște venitul (Dt 537 — Kt 616)."}
              </div>
              <table className="grid">
                <tbody>
                  {open.uses.map((u) => (
                    <tr key={u.id}>
                      <td>{day(u.use_date)}</td>
                      <td>{u.description}</td>
                      <td>Dt {u.expense_account}</td>
                      <td className="num">{money(u.amount)}</td>
                      <td>
                        {editable && (
                          <button className="b" disabled={busy} onClick={() => removeUse(open, u)}>
                            Șterge
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div>Rămas de folosit: {money(open.remaining)} lei</div>
              {editable && open.is_posted && Number(open.remaining) > 0 && (
                <div className="form">
                  <label htmlFor="du-date">Data</label>
                  <input id="du-date" type="date" value={use.use_date} onChange={(e) => setUse({ ...use, use_date: e.target.value })} />
                  <label htmlFor="du-sum">Suma</label>
                  <input id="du-sum" value={use.amount} onChange={(e) => setUse({ ...use, amount: e.target.value })} />
                  <label htmlFor="du-acc">Contul de cheltuieli</label>
                  <select id="du-acc" value={use.expense_account_id} onChange={(e) => setUse({ ...use, expense_account_id: e.target.value })}>
                    <option value="">— alegeți —</option>
                    {(meta?.use_accounts[open.purpose] ?? []).map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.code} {a.name}
                      </option>
                    ))}
                  </select>
                  {open.purpose === "targeted" && (
                    <>
                      <label>Linia de buget</label>
                      <BudgetLineSelect
                        grants={useGrant}
                        value={use.budget_line_id || open.budget_line_id || ""}
                        onChange={(id) => setUse({ ...use, budget_line_id: id })}
                        label="Linia de buget"
                      />
                    </>
                  )}
                  <label htmlFor="du-desc">Pentru ce</label>
                  <input id="du-desc" value={use.description} onChange={(e) => setUse({ ...use, description: e.target.value })} />
                  <div className="bar">
                    <button className="b primary" disabled={busy || !use.expense_account_id} onClick={() => addUse(open)}>
                      Înregistrează folosirea
                    </button>
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      )}

      {editable && meta && (
        <details className="add">
          <summary>+ Donație nouă</summary>
          <div className="hint">
            Dacă banii sunt deja în extrasul bancar importat, nu îi mai introduceți aici: în extras alegeți operațiunea „Donații”.
          </div>
          <div className="form">
            <label htmlFor="dn-kind">Ce s-a primit</label>
            <select id="dn-kind" value={form.kind} onChange={(e) => set({ kind: e.target.value, debit_account_id: "" })}>
              {Object.entries(meta.kinds).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
            <label htmlFor="dn-purpose">Destinația</label>
            <select id="dn-purpose" value={form.purpose} onChange={(e) => set({ purpose: e.target.value, debit_account_id: "" })}>
              {Object.entries(meta.purposes).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
            <label htmlFor="dn-date">Data actului</label>
            <input id="dn-date" type="date" value={form.doc_date} onChange={(e) => set({ doc_date: e.target.value })} />
            <label htmlFor="dn-no">Numărul (gol = automat)</label>
            <input id="dn-no" value={form.doc_number} onChange={(e) => set({ doc_number: e.target.value })} />
            <label htmlFor="dn-sum">{form.kind === "goods" ? "Valoarea din act (valoarea justă)" : "Suma"}</label>
            <input id="dn-sum" value={form.amount} onChange={(e) => set({ amount: e.target.value })} />
            <label htmlFor="dn-desc">Ce anume (pe scurt)</label>
            <input id="dn-desc" value={form.description} onChange={(e) => set({ description: e.target.value })} />
            <label htmlFor="dn-dt">Donatorul este</label>
            <select id="dn-dt" value={form.donor_type} onChange={(e) => set({ donor_type: e.target.value })}>
              <option value="counterparty">o organizație (contrapartidă)</option>
              <option value="person">o persoană fizică din listă</option>
              <option value="name">altcineva (scriu numele)</option>
            </select>
            {form.donor_type === "counterparty" && (
              <>
                <label htmlFor="dn-cp">Organizația</label>
                <select id="dn-cp" value={form.donor_counterparty_id} onChange={(e) => set({ donor_counterparty_id: e.target.value })}>
                  <option value="">— alegeți —</option>
                  {catalogs.counterparties.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </>
            )}
            {form.donor_type === "person" && (
              <>
                <label htmlFor="dn-p">Persoana</label>
                <select id="dn-p" value={form.donor_person_id} onChange={(e) => set({ donor_person_id: e.target.value })}>
                  <option value="">— alegeți —</option>
                  {persons.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.full_name}
                    </option>
                  ))}
                </select>
              </>
            )}
            {form.donor_type === "name" && (
              <>
                <label htmlFor="dn-n">Numele donatorului</label>
                <input id="dn-n" value={form.donor_name} onChange={(e) => set({ donor_name: e.target.value })} />
              </>
            )}
            {form.purpose === "targeted" && (
              <>
                <label htmlFor="dn-gm">Proiectul</label>
                <select id="dn-gm" value={form.grant_mode} onChange={(e) => set({ grant_mode: e.target.value })}>
                  <option value="existing">aleg un proiect existent</option>
                  <option value="new">creez un proiect mic pentru această donație</option>
                </select>
                {form.grant_mode === "existing" ? (
                  <>
                    <label htmlFor="dn-g">Proiect</label>
                    <select id="dn-g" value={form.grant_id} onChange={(e) => set({ grant_id: e.target.value, budget_line_id: "" })}>
                      <option value="">— alegeți —</option>
                      {catalogs.grants.map((g) => (
                        <option key={g.id} value={g.id}>
                          {g.code} — {g.title}
                        </option>
                      ))}
                    </select>
                    {grant && (
                      <>
                        <label>Linia de buget</label>
                        <BudgetLineSelect
                          grants={[grant]}
                          value={form.budget_line_id}
                          onChange={(id) => set({ budget_line_id: id })}
                          label="Linia de buget"
                        />
                      </>
                    )}
                  </>
                ) : (
                  <>
                    <label htmlFor="dn-ng">Denumirea proiectului</label>
                    <input id="dn-ng" value={form.new_grant_title} onChange={(e) => set({ new_grant_title: e.target.value })} />
                  </>
                )}
              </>
            )}
            {form.kind === "money" ? (
              <>
                <label htmlFor="dn-via">Banii au venit</label>
                <select id="dn-via" value={form.money_via} onChange={(e) => set({ money_via: e.target.value })}>
                  <option value="bank">pe contul bancar</option>
                  <option value="cash">în numerar (casă)</option>
                </select>
                {form.money_via === "bank" && (
                  <>
                    <label htmlFor="dn-bank">Contul bancar</label>
                    <select id="dn-bank" value={form.bank_account_id} onChange={(e) => set({ bank_account_id: e.target.value })}>
                      <option value="">— alegeți —</option>
                      {catalogs.bankAccounts.map((b) => (
                        <option key={b.id} value={b.id}>
                          {b.bank_name ?? ""} {b.iban} {b.currency}
                        </option>
                      ))}
                    </select>
                  </>
                )}
              </>
            ) : (
              <>
                <label htmlFor="dn-acc">Unde intră (contul)</label>
                <select id="dn-acc" value={form.debit_account_id} onChange={(e) => set({ debit_account_id: e.target.value })}>
                  <option value="">— alegeți din plan —</option>
                  {debitList.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.code} {a.name}
                    </option>
                  ))}
                </select>
              </>
            )}
          </div>
          <div className="hint">
            {form.kind === "money"
              ? "Se creează încasarea din bancă / casă cu operațiunea „Donații”. Dacă încasarea e deja în extras, nu o mai introduceți aici (ar fi de două ori)."
              : `Înregistrarea: Dt ${debitList.find((a) => a.id === form.debit_account_id)?.code ?? "contul ales"} — Kt ${credit?.code ?? (form.purpose === "targeted" ? "537" : "617")}.`}
          </div>
          <div className="bar">
            <button className="b primary" disabled={busy} onClick={save}>
              Salvează și înregistrează
            </button>
          </div>
        </details>
      )}
    </>
  );
}
