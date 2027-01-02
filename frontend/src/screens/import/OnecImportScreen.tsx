import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { useAction } from "../../lib/useAction";
import { day, money } from "../../lib/format";
import { ADMIN_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";
import { OnecMonthly } from "./OnecMonthly";
import { useProfile } from "../../shell/profile";

interface Difference {
  account_code: string;
  onec: string;
  app: string;
  difference: string;
}
interface Reconciliation {
  date: string;
  accounts: number;
  matched: number;
  differences: Difference[];
  ok: boolean;
}
interface Run {
  id: string;
  status: string | null;
  stats: Record<string, Record<string, number | string>> | null;
  reconciliation: Reconciliation | null;
  started_at: string | null;
}
interface OpeningBalance {
  account_code: string;
  account_name: string;
  balance_date: string;
  debit: string;
  credit: string;
}

interface InfobasePreview {
  upload_id: string;
  organizations: string[];
  accounts: { total: number; new: number };
  counterparties: number;
  items: number;
  fixed_assets: number;
  persons: number;
  persons_without_idnp: number;
  employees?: number;
  payroll_months?: number;
  projects?: number;
  documents: number;
  entries: number;
  period: [string, string] | null;
  debit: string;
  credit: string;
  off_balance?: string;
  by_type: [string, number][];
  foreign_entries: number;
  ok: boolean;
}

interface Preview {
  source: string;
  accounts: {
    total: number;
    new: number;
    rows: { code: string; name: string; exists: boolean }[];
  };
  counterparties: { total: number; new: number };
  balances: {
    total: number;
    date: string | null;
    unknown_accounts: string[];
    debit: string;
    credit: string;
  };
  articles: { total: number; new: number };
  documents: {
    total: number;
    amount: string;
    rows: {
      number: string;
      date: string;
      counterparty: string;
      amount: string;
    }[];
  };
  items?: { total: number; new: number; amount: string };
  persons?: { total: number; new: number };
  assets?: {
    total: number;
    new: number;
    initial_cost: string;
    accumulated: string;
  };
  register_unknown_accounts?: string[];
  errors: string[];
  ok: boolean;
}

// șablonul de completat (date fictive): toate secțiunile într-un singur CSV, deschis în Excel
const TEMPLATE = `[conturi]
cod;denumire;tip
211;Materiale;activ
[contrapartide]
denumire;idno;cod tva;adresa
Furnizor Demo SRL;1099000000011;0999001;Chișinău
[solduri]
cont;debit;credit;data;idno contrapartida
211;1250,00;0;2026-01-01;
123;60000;0;2026-01-01;
124;0;15000;2026-01-01;
521;0;3000;2026-01-01;1099000000011
[stocuri]
cod;denumire;u.m.;cont;cantitate;suma
M01;Hârtie A4;top;211;10;750,00
M02;Toner;buc;211;2;500,00
[angajati]
nr tabelar;nume prenume;idnp;data nasterii;sex
1;Angajat Demo;2099000000017;1985-04-12;M
[mijloace fixe]
nr inventar;denumire;valoare initiala;amortizare acumulata;data punerii in functiune;durata de utilizare;cont
MF-001;Autoturism;60000;15000;2024-03-15;60;123
`;
const downloadTemplate = () => {
  const url = URL.createObjectURL(
    new Blob(["\ufeff" + TEMPLATE], { type: "text/csv;charset=utf-8" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = "sablon-import-contahub.csv";
  a.click();
  URL.revokeObjectURL(url);
};

/** Fișierul ca base64 (fără prefixul data:), în bucăți, ca să nu depășească stiva la fișiere mari. */
async function toBase64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000)
    bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}

const STATUS: Record<string, string> = {
  pending: "în așteptare",
  running: "în lucru",
  done: "terminat",
  failed: "eșuat",
};

/** Migrarea din 1C: încărcarea exportului XML, istoricul rulărilor, soldurile inițiale și reconcilierea balanței. */
export function OnecImportScreen() {
  const profile = useProfile();
  const { orgId, role } = useShell();
  const [runs, setRuns] = useState<Run[]>([]);
  const [balances, setBalances] = useState<OpeningBalance[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [accountMap, setAccountMap] = useState<Record<string, string>>({});
  const [balanceDate, setBalanceDate] = useState("");
  const [skipErrors, setSkipErrors] = useState(false);
  const { busy, error, info, run } = useAction();
  const allowed = can(role, ADMIN_ROLES);
  const base = `/organizations/${orgId}/onec-import`;

  const load = useCallback(async () => {
    setRuns(await api<Run[]>(`${base}/runs`).catch(() => []));
    setBalances(
      await api<OpeningBalance[]>(`${base}/opening-balances`).catch(() => []),
    );
  }, [base]);
  useEffect(() => {
    load();
  }, [load]);

  async function payload() {
    if (!file)
      throw new Error(
        "Alegeți fișierul exportat din 1C (.xml, .csv sau .xlsx)",
      );
    const map = Object.fromEntries(
      Object.entries(accountMap).filter(([, v]) => v.trim()),
    );
    return {
      filename: file.name,
      content_base64: await toBase64(file),
      account_map: map,
      balance_date: balanceDate || null,
      skip_errors: skipErrors,
    };
  }

  const doPreview = () =>
    run(async () => {
      setPreview(
        await api<Preview>(`${base}/preview`, {
          method: "POST",
          body: await payload(),
        }),
      );
      return "Previzualizare gata: nu s-a scris nimic în baza de date.";
    });

  const upload = () =>
    run(async () => {
      const res = await api<Run>(`${base}/runs/file`, {
        method: "POST",
        body: await payload(),
      }).finally(load);
      setPreview(null);
      const rec = res.reconciliation;
      return rec
        ? rec.ok
          ? `Import terminat. Reconciliere: toate cele ${rec.accounts} conturi coincid la ${day(rec.date)}.`
          : `Import terminat. Reconciliere: ${rec.differences.length} conturi cu diferențe.`
        : "Import terminat.";
    });

  const last = runs.find((r) => r.reconciliation)?.reconciliation;

  // toată baza 1C dintr-un fișier: copia de rezervă .zip (Администрирование → Обслуживание → Создание резервной копии)
  const [ibFile, setIbFile] = useState<File | null>(null);
  const [ib, setIb] = useState<InfobasePreview | null>(null);
  const readInfobase = () =>
    run(async () => {
      if (!ibFile) return;
      const fd = new FormData();
      fd.append("file", ibFile);
      setIb(
        await api<InfobasePreview>(`${base}/infobase`, {
          method: "POST",
          body: fd,
        }),
      );
      return "Baza a fost citită: verificați cifrele, apoi „Importă toată istoria”. Nu s-a scris nimic încă.";
    });
  const importInfobase = () =>
    run(async () => {
      if (!ib) return;
      const res = await api<Run>(`${base}/infobase/${ib.upload_id}/run`, {
        method: "POST",
      }).finally(load);
      setIb(null);
      const d = (res.stats?.documents ?? {}) as Record<string, number>;
      const st = (res.stats ?? {}) as unknown as Record<string, number>;
      const notes = [
        st.subconto_not_linked
          ? `${st.subconto_not_linked} subconto fără obiect (ex. persoane fără IDNP)`
          : "",
        st.currency_lines
          ? `${st.currency_lines} rânduri în valută aduse doar în lei`
          : "",
      ].filter(Boolean);
      const any = res.stats as unknown as {
        economic?: string[];
        hr?: {
          contracts?: {
            created: number;
            updated: number;
            not_paid_last_month?: string[];
            civil?: string[];
            closed_at_last_pay?: string[];
          };
          payroll?: {
            months: number;
            entries: number;
            first_month: string | null;
          };
          exemptions?: { created: number };
          funding?: { contracts: number };
        };
        grants?: { created: number; existing: number };
        budget_lines?: { created: number };
        persons_without_idnp?: string[];
        features?: string[];
        docs?: {
          bank_accounts?: { created: number; counterparty_accounts: number };
          invoices?: { total: number };
          payments?: { total: number };
        };
      };
      const hr = any.hr ?? {};
      const parts = [
        hr.contracts
          ? `${hr.contracts.created + hr.contracts.updated} contracte (de muncă și civile)`
          : "",
        hr.payroll?.months
          ? `salariile pe ${hr.payroll.months} luni (de la ${hr.payroll.first_month?.slice(5, 7)}.${hr.payroll.first_month?.slice(0, 4)}), închise, cu cifrele din 1C`
          : "",
        hr.exemptions?.created
          ? `${hr.exemptions.created} cereri de scutire`
          : "",
        any.grants
          ? `${any.grants.created + any.grants.existing} proiecte (granturi) cu ${any.budget_lines?.created ?? 0} linii de buget noi`
          : "",
        any.docs?.invoices?.total
          ? `${any.docs.invoices.total} facturi de cumpărare cu rânduri`
          : "",
        any.docs?.payments?.total
          ? `${any.docs.payments.total} plăți și încasări din cont (cele necontabilizate în 1C — ciorne)`
          : "",
        any.docs?.bank_accounts?.created
          ? `${any.docs.bank_accounts.created} conturi bancare`
          : "",
        hr.funding?.contracts
          ? `finanțarea pe ${hr.funding.contracts} contracte`
          : "",
      ].filter(Boolean);
      const FEATURES: Record<string, string> = {
        payroll: "Salarii",
        ngo_grants: "Granturi",
        fixed_assets: "Mijloace fixe",
      };
      if (any.features?.length) {
        parts.push(
          `pornite secțiunile: ${any.features.map((f) => FEATURES[f] ?? f).join(", ")}`,
        );
        profile.refresh();
      }
      if (any.economic?.length)
        parts.push(
          `subdiviziuni ale activității economice (Granturi și ONG → Activitate economică): ${any.economic.join(", ")}`,
        );
      if (hr.contracts?.civil?.length)
        notes.push(
          `contracte civile (în 1C erau CIM cu cumul, plătite ca „servicii expert”): ${hr.contracts.civil.join(", ")}`,
        );
      if (hr.contracts?.closed_at_last_pay?.length)
        notes.push(
          `rămase deschise în 1C fără plăți, încheiate la sfârșitul ultimei luni plătite: ${hr.contracts.closed_at_last_pay.join(", ")}`,
        );
      if (any.persons_without_idnp?.length)
        notes.push(
          `fără IDNP (completați în fișa persoanei): ${any.persons_without_idnp.join(", ")}`,
        );
      if (hr.contracts?.not_paid_last_month?.length)
        notes.push(
          `contracte în vigoare fără salariu în ultima lună din 1C (verificați data încetării înainte de calcul): ${hr.contracts.not_paid_last_month.join(", ")}`,
        );
      return `Import terminat: ${d.created ?? 0} documente noi cu ${d.lines ?? 0} înregistrări${d.skipped ? `, ${d.skipped} completate (proiect, linie de buget)` : ""}${parts.length ? `; ${parts.join("; ")}` : ""}.${notes.length ? ` Atenție: ${notes.join("; ")}.` : ""} Copia bazei a fost ștearsă de pe server.`;
    });

  return (
    <>
      <h1>Import din 1C</h1>
      <Messages error={error} info={info} />
      <ReadOnlyNote
        show={!allowed}
        what="importul este permis administratorului și contabilului-șef"
      />
      {allowed && (
        <>
          <h2>Toată baza 1C dintr-un fișier</h2>
          <div className="hint">
            În 1C:{" "}
            <b>Администрирование → Обслуживание → Создание резервной копии</b> →
            se obține o arhivă <code>.zip</code> (baza în mod fișier, cu{" "}
            <code>1Cv8.1CD</code>). Se aduc planul de conturi, partenerii,
            nomenclatorul, persoanele, mijloacele fixe și toate înregistrările
            contabile, exact ca în 1C (balanța iese la fel). Importați într-o
            organizație nouă, fără înregistrări. Copia
            <code>.dt</code> din Configurator nu se poate citi. Fișierul se
            șterge de pe server după import.
          </div>
          <div className="form">
            <label htmlFor="o-ib">Copia bazei (.zip sau 1Cv8.1CD)</label>
            <input
              id="o-ib"
              type="file"
              accept=".zip,.1cd"
              onChange={(e) => (
                setIbFile(e.target.files?.[0] ?? null),
                setIb(null)
              )}
            />
            <div className="bar">
              <button
                className="b"
                disabled={busy || !ibFile}
                onClick={readInfobase}
              >
                Citește baza
              </button>
              <button
                className="b primary"
                disabled={busy || !ib?.ok}
                onClick={importInfobase}
              >
                Importă toată istoria
              </button>
            </div>
          </div>
          {ib && (
            <table className="grid">
              <tbody>
                <tr>
                  <td>Organizația din 1C</td>
                  <td>{ib.organizations.join(", ") || "—"}</td>
                </tr>
                <tr>
                  <td>Perioada</td>
                  <td>
                    {ib.period
                      ? `${day(ib.period[0])} – ${day(ib.period[1])}`
                      : "—"}
                  </td>
                </tr>
                <tr>
                  <td>Documente / înregistrări</td>
                  <td>
                    {ib.documents} / {ib.entries} · Dt {money(ib.debit)} / Kt{" "}
                    {money(ib.credit)}
                    {ib.off_balance && Number(ib.off_balance)
                      ? ` · extrabilanțier (o singură parte) ${money(ib.off_balance)}`
                      : ""}
                  </td>
                </tr>
                <tr>
                  <td>Conturi</td>
                  <td>
                    {ib.accounts.total} ({ib.accounts.new} noi)
                  </td>
                </tr>
                <tr>
                  <td>Parteneri · bunuri · mijloace fixe · persoane</td>
                  <td>
                    {ib.counterparties} · {ib.items} · {ib.fixed_assets} ·{" "}
                    {ib.persons}
                    {ib.persons_without_idnp
                      ? ` (${ib.persons_without_idnp} fără IDNP — se aduc, IDNP-ul se completează)`
                      : ""}
                  </td>
                </tr>
                <tr>
                  <td>Angajări · luni de salarii · proiecte</td>
                  <td>
                    {ib.employees ?? 0} · {ib.payroll_months ?? 0} ·{" "}
                    {ib.projects ?? 0} (devin contracte, state de plată închise
                    cu cifrele din 1C, granturi cu liniile de buget)
                  </td>
                </tr>
                <tr>
                  <td>Documentele 1C</td>
                  <td>
                    {ib.by_type.map(([t, n]) => `${t}: ${n}`).join(" · ")}
                  </td>
                </tr>
                {ib.foreign_entries > 0 && (
                  <tr>
                    <td className="error" colSpan={2}>
                      Organizația are deja {ib.foreign_entries} înregistrări
                      proprii: istoria 1C se importă într-o organizație nouă
                      (altfel soldurile s-ar dubla).
                    </td>
                  </tr>
                )}
                {ib.organizations.length > 1 && (
                  <tr>
                    <td className="error" colSpan={2}>
                      Baza are mai multe organizații: importul pe organizații
                      separate nu e încă disponibil.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          )}
          <h2>Import din fișiere de export (XML, CSV, Excel)</h2>
        </>
      )}
      {allowed && (
        <div className="form">
          <label htmlFor="o-file">Fișier de export 1C</label>
          <input
            id="o-file"
            type="file"
            accept=".xml,.csv,.txt,.xlsx,.dt,.1cd"
            onChange={(e) => (
              setFile(e.target.files?.[0] ?? null),
              setPreview(null)
            )}
          />
          <label htmlFor="o-date">
            Data soldurilor (dacă lipsește din fișier)
          </label>
          <input
            id="o-date"
            type="date"
            value={balanceDate}
            onChange={(e) => (setBalanceDate(e.target.value), setPreview(null))}
          />
          <div className="bar">
            <button className="b" disabled={busy || !file} onClick={doPreview}>
              Previzualizează
            </button>
            <button
              className="b primary"
              disabled={
                busy ||
                !file ||
                !preview ||
                (preview.errors.length > 0 && !skipErrors)
              }
              onClick={upload}
            >
              Importă
            </button>
            <button className="b" onClick={downloadTemplate}>
              Descarcă șablonul
            </button>
          </div>
          <div className="hint">
            Formate: XML ContaHub (<code>&lt;Export&gt;</code>), XML de obiecte
            1C, CSV (cu secțiuni <code>[conturi]</code>,{" "}
            <code>[contrapartide]</code>, <code>[solduri]</code>,{" "}
            <code>[stocuri]</code>, <code>[angajati]</code>,{" "}
            <code>[mijloace fixe]</code>, <code>[articole]</code>,{" "}
            <code>[documente]</code>) și Excel (o foaie pe secțiune, cu numele
            secțiunii). Copiile binare .dt / .1CD nu se pot citi: în 1C folosiți
            exportul XML al datelor (toate cataloagele) sau salvați în Excel
            balanța la data de start (cu subconto), stocurile (cantitate și
            sumă), lista angajaților și a mijloacelor fixe, apoi completați
            șablonul. Stocurile și mijloacele fixe trebuie să dea aceleași sume
            ca soldurile conturilor lor (211, 217, 123, 124); amortizarea lunară
            continuă de la data soldurilor. Repetarea importului nu creează
            dubluri.
          </div>
        </div>
      )}

      {preview && (
        <>
          <h2>Previzualizare ({preview.source})</h2>
          <table className="grid">
            <tbody>
              <tr>
                <td>Conturi</td>
                <td>
                  {preview.accounts.total} ({preview.accounts.new} noi)
                </td>
              </tr>
              <tr>
                <td>Contrapartide</td>
                <td>
                  {preview.counterparties.total} ({preview.counterparties.new}{" "}
                  noi)
                </td>
              </tr>
              <tr>
                <td>Solduri inițiale</td>
                <td>
                  {preview.balances.total}
                  {preview.balances.date
                    ? ` la ${day(preview.balances.date)}`
                    : ""}{" "}
                  · Dt {money(preview.balances.debit)} / Kt{" "}
                  {money(preview.balances.credit)}
                </td>
              </tr>
              <tr>
                <td>Articole de cheltuieli</td>
                <td>
                  {preview.articles.total} ({preview.articles.new} noi)
                </td>
              </tr>
              <tr>
                <td>Facturi primite (ciorne)</td>
                <td>
                  {preview.documents.total} · {money(preview.documents.amount)}{" "}
                  lei
                </td>
              </tr>
              {!!preview.items?.total && (
                <tr>
                  <td>Nomenclator / stocuri</td>
                  <td>
                    {preview.items.total} ({preview.items.new} noi) · stoc{" "}
                    {money(preview.items.amount)} lei
                  </td>
                </tr>
              )}
              {!!preview.persons?.total && (
                <tr>
                  <td>Angajați</td>
                  <td>
                    {preview.persons.total} ({preview.persons.new} noi) —
                    contractele se trec la Salarii
                  </td>
                </tr>
              )}
              {!!preview.assets?.total && (
                <tr>
                  <td>Mijloace fixe</td>
                  <td>
                    {preview.assets.total} ({preview.assets.new} noi) · valoare{" "}
                    {money(preview.assets.initial_cost)} lei, amortizare{" "}
                    {money(preview.assets.accumulated)} lei
                  </td>
                </tr>
              )}
            </tbody>
          </table>
          {!!preview.register_unknown_accounts?.length && (
            <p className="error">
              Conturi care lipsesc din planul de conturi (stocuri / mijloace
              fixe): {preview.register_unknown_accounts.join(", ")} —
              adăugați-le la Planul de conturi sau corectați coloana „cont”.
            </p>
          )}
          {preview.balances.unknown_accounts.length > 0 && (
            <>
              <h3>Mapare conturi necunoscute</h3>
              <div className="hint">
                Conturile din solduri care nu există în ContaHub: indicați
                contul corespunzător, apoi previzualizați din nou.
              </div>
              {preview.balances.unknown_accounts.map((c) => (
                <div key={c} className="pair">
                  <span>{c} →</span>
                  <input
                    aria-label={`Contul ContaHub pentru ${c}`}
                    value={accountMap[c] ?? ""}
                    onChange={(e) =>
                      setAccountMap({ ...accountMap, [c]: e.target.value })
                    }
                  />
                </div>
              ))}
              <button className="b" disabled={busy} onClick={doPreview}>
                Aplică maparea
              </button>
            </>
          )}
          {preview.errors.length > 0 && (
            <>
              <h3>Raport de erori ({preview.errors.length})</h3>
              <ul className="error">
                {preview.errors.map((er, i) => (
                  <li key={i}>{er}</li>
                ))}
              </ul>
              <label>
                <input
                  type="checkbox"
                  checked={skipErrors}
                  onChange={(e) => setSkipErrors(e.target.checked)}
                />{" "}
                Importă doar rândurile valide
              </label>
            </>
          )}
        </>
      )}

      <h2>Reconcilierea balanței</h2>
      {last ? (
        <table className="grid">
          <thead>
            <tr>
              <th>Cont</th>
              <th className="num">1C (Dt−Kt)</th>
              <th className="num">Aplicația</th>
              <th className="num">Diferența</th>
            </tr>
          </thead>
          <tbody>
            {last.differences.map((d) => (
              <tr key={d.account_code}>
                <td>{d.account_code}</td>
                <td className="num">{money(d.onec)}</td>
                <td className="num">{money(d.app)}</td>
                <td className="num">{money(d.difference)}</td>
              </tr>
            ))}
            {last.differences.length === 0 && (
              <tr>
                <td colSpan={4}>
                  Balanța coincide pe toate cele {last.accounts} conturi la{" "}
                  {day(last.date)}.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      ) : (
        <div className="muted">Nicio reconciliere încă.</div>
      )}

      <h2>Soldurile inițiale importate</h2>
      <table className="grid">
        <thead>
          <tr>
            <th>Data</th>
            <th>Cont</th>
            <th>Denumire</th>
            <th className="num">Debit</th>
            <th className="num">Credit</th>
          </tr>
        </thead>
        <tbody>
          {balances.map((b, i) => (
            <tr key={i}>
              <td>{day(b.balance_date)}</td>
              <td>{b.account_code}</td>
              <td>{b.account_name}</td>
              <td className="num">{money(b.debit)}</td>
              <td className="num">{money(b.credit)}</td>
            </tr>
          ))}
          {balances.length === 0 && (
            <tr>
              <td colSpan={5} className="muted">
                Nu sunt solduri importate.
              </td>
            </tr>
          )}
        </tbody>
      </table>

      <h2>Rulările de import</h2>
      <table className="grid">
        <thead>
          <tr>
            <th>Începută</th>
            <th>Stare</th>
            <th>Rezultat</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((r) => (
            <tr key={r.id}>
              <td>{day(r.started_at)}</td>
              <td>{STATUS[r.status ?? ""] ?? r.status}</td>
              <td>
                {r.stats?.error
                  ? String(r.stats.error)
                  : r.stats
                    ? `conturi noi: ${r.stats.accounts?.created ?? 0}, contrapartide: ${
                        Number(r.stats.counterparties?.created ?? 0) +
                        Number(r.stats.counterparties?.updated ?? 0)
                      }, solduri: ${r.stats.opening_balances?.rows ?? 0}`
                    : ""}
              </td>
            </tr>
          ))}
          {runs.length === 0 && (
            <tr>
              <td colSpan={3} className="muted">
                Nu au fost importuri.
              </td>
            </tr>
          )}
        </tbody>
      </table>
      {can(role, ADMIN_ROLES) && <OnecMonthly />}
    </>
  );
}
