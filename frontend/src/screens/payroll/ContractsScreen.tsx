import { useCallback, useEffect, useState } from "react";
import { api, downloadFile } from "../../api/client";
import {
  CUMUL_LABELS,
  EXEMPTION_LABELS,
  type WorkSchedule,
  type Contract,
  type CumulKind,
  type ContractType,
  type Exemption,
  type Funding,
  type Person,
} from "../../api/payroll";
import { useCatalogs } from "../../catalog/useCatalogs";
import { day, money, parseAmount } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { useIsNgo } from "../../lib/useIsNgo";
import { Messages, ReadOnlyNote } from "../admin/Messages";
import { Checkbox } from "../../components/Checkbox";
import { printHrOrder, type HrPrint } from "./hrPrints";
import { OriginalButton } from "../../components/OriginalButton";

interface Form {
  person_id: string;
  type: ContractType;
  cumul_kind: CumulKind;
  external_employer: string;
  number: string;
  start_date: string;
  end_date: string;
  gross: string;
  basis: string;
  special_function_code: string;
  position: string;
  schedule_id: string;
  work_rate: string;
  parent_contract_id: string;
  exemption_carrier: boolean;
  fixed_salary: boolean;
  funding: Funding[];
  exemptions: Exemption[];
}

const START = `${new Date().getFullYear()}-01-01`;
const EMPTY: Form = {
  person_id: "",
  type: "cim",
  cumul_kind: "baza",
  external_employer: "",
  number: "",
  start_date: START,
  end_date: "",
  gross: "",
  basis: "gross",
  special_function_code: "",
  position: "",
  schedule_id: "",
  work_rate: "1",
  parent_contract_id: "",
  exemption_carrier: false,
  fixed_salary: false,
  funding: [],
  exemptions: [],
};

/** Contractele (CIM / civil) cu repartizarea pe granturi și cererile de scutire (ToR F3.1–F3.3). */
export function ContractsScreen() {
  const { orgId, role } = useShell();
  const ngo = useIsNgo(orgId);
  const { catalogs } = useCatalogs(orgId);
  const [rows, setRows] = useState<Contract[] | null>(null);
  const [persons, setPersons] = useState<Person[]>([]);
  const [schedules, setSchedules] = useState<WorkSchedule[]>([]);
  const [editId, setEditId] = useState<string | null>(null);
  const [form, setForm] = useState<Form>(EMPTY);
  // filtrele listei: tipul, starea (în vigoare implicit) și căutarea după nume
  const [kind, setKind] = useState<"" | "cim" | "civil">("");
  const [state, setState] = useState<"active" | "ended" | "all">("active");
  const [q, setQ] = useState("");
  const [formOpen, setFormOpen] = useState(false);
  const { busy, error, info, run } = useAction();
  const editable = can(role, POSTING_ROLES);
  const base = `/organizations/${orgId}`;

  const load = useCallback(() => {
    api<Contract[]>(`${base}/contracts`).then(setRows, () => setRows([]));
    api<Person[]>(`${base}/persons`).then(setPersons, () => setPersons([]));
    api<WorkSchedule[]>(`${base}/work-schedules`).then(setSchedules, () =>
      setSchedules([]),
    );
  }, [base]);
  useEffect(load, [load]);

  const edit = (c: Contract | null) => {
    setEditId(c?.id ?? null);
    setForm(
      c
        ? {
            person_id: c.person_id,
            type: c.type,
            cumul_kind: c.cumul_kind ?? (c.is_main_job ? "baza" : "extern"),
            external_employer: c.external_employer ?? "",
            number: c.number ?? "",
            start_date: c.start_date,
            end_date: c.end_date ?? "",
            gross: c.gross_amount,
            basis: c.amount_basis ?? "gross",
            special_function_code: c.special_function_code ?? "",
            position: c.position ?? "",
            schedule_id: c.schedule_id ?? "",
            work_rate: String(c.work_rate ?? "1"),
            parent_contract_id: c.parent_contract_id ?? "",
            exemption_carrier: c.exemption_carrier ?? false,
            fixed_salary: c.fixed_salary ?? false,
            funding: c.funding,
            exemptions: c.exemptions,
          }
        : EMPTY,
    );
  };

  const exemptionsAllowed = form.type === "cim" && form.cumul_kind === "baza";
  const fundingTotal = form.funding.reduce(
    (s, f) => s + Number(f.share_percent || 0),
    0,
  );
  const grantCode = (id: string) =>
    catalogs.grants.find((g) => g.id === id)?.code ?? "";

  const setFunding = (i: number, patch: Partial<Funding>) =>
    setForm({
      ...form,
      funding: form.funding.map((f, j) => (j === i ? { ...f, ...patch } : f)),
    });
  const setExemption = (i: number, patch: Partial<Exemption>) =>
    setForm({
      ...form,
      exemptions: form.exemptions.map((e, j) =>
        j === i ? { ...e, ...patch } : e,
      ),
    });

  const save = () =>
    run(async () => {
      const gross = parseAmount(form.gross);
      if (!form.person_id) throw new Error("Alegeți persoana");
      if (!gross) throw new Error("Indicați salariul / onorariul lunar");
      const body = {
        person_id: form.person_id,
        type: form.type,
        is_main_job: form.type === "cim" && form.cumul_kind === "baza",
        cumul_kind: form.type === "cim" ? form.cumul_kind : null,
        external_employer:
          form.type === "cim" && form.cumul_kind === "extern"
            ? form.external_employer.trim() || null
            : null,
        number: form.number.trim() || null,
        start_date: form.start_date,
        end_date: form.end_date || null,
        gross_amount: gross,
        amount_basis: form.basis,
        special_function_code: form.special_function_code.trim() || null,
        position: form.position.trim() || null,
        schedule_id: form.type === "cim" ? form.schedule_id || null : null,
        work_rate: Number(form.work_rate.replace(",", ".")) || 1,
        parent_contract_id:
          form.type === "cim" && form.cumul_kind === "intern"
            ? form.parent_contract_id || null
            : null,
        exemption_carrier:
          form.type === "cim" &&
          form.cumul_kind === "intern" &&
          form.exemption_carrier,
        fixed_salary: form.type === "cim" && form.fixed_salary,
        // rândurile de finanțare lăsate fără proiect nu se trimit
        funding: form.funding
          .filter((f) => f.grant_id)
          .map((f) => ({
            ...f,
            budget_line_id: f.budget_line_id || null,
            cnas_budget_line_id: f.cnas_budget_line_id || null,
            valid_to: f.valid_to || null,
          })),
        exemptions: exemptionsAllowed
          ? form.exemptions.map((e) => ({ ...e, valid_to: e.valid_to || null }))
          : [],
      };
      await api(editId ? `${base}/contracts/${editId}` : `${base}/contracts`, {
        method: editId ? "PUT" : "POST",
        body,
      });
      edit(null);
      load();
      return "Contractul a fost salvat.";
    });

  const print = () =>
    editId &&
    run(async () =>
      printHrOrder(await api<HrPrint>(`${base}/print/hr/contract/${editId}`)),
    );

  const todayIso = new Date().toISOString().slice(0, 10);
  const shown = (rows ?? []).filter(
    (c) =>
      (!kind || c.type === kind) &&
      (state === "all" ||
        (state === "active") === (!c.end_date || c.end_date >= todayIso)) &&
      (!q || c.person_name.toLowerCase().includes(q.toLowerCase())),
  );

  return (
    <>
      <h1>Contracte</h1>
      <div className="bar">
        <select
          aria-label="Filtru după tip"
          value={kind}
          onChange={(e) => setKind(e.target.value as typeof kind)}
        >
          <option value="">Toate</option>
          <option value="cim">Angajați (CIM)</option>
          <option value="civil">Prestatori (contracte civile)</option>
        </select>
        <select
          aria-label="Filtru după stare"
          value={state}
          onChange={(e) => setState(e.target.value as typeof state)}
        >
          <option value="active">În vigoare</option>
          <option value="ended">Încheiate</option>
          <option value="all">Toate perioadele</option>
        </select>
        <input
          aria-label="Caută persoana"
          placeholder="Caută după nume"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <span className="muted">{shown.length} contracte</span>
        <span className="sp" />
        {editable && (
          <button
            className="b primary"
            onClick={() => {
              edit(null);
              setFormOpen(true);
              setTimeout(
                () =>
                  document
                    .getElementById("contract-form")
                    ?.scrollIntoView({ behavior: "smooth" }),
                50,
              );
            }}
          >
            + Contract nou
          </button>
        )}
      </div>
      <ReadOnlyNote
        show={!editable}
        what="contractele le introduce contabilul"
      />
      <Messages error={error} info={info} />
      <table className="grid">
        <thead>
          <tr>
            <th>Persoana</th>
            <th>Tip</th>
            <th>Nr.</th>
            <th>Perioada</th>
            <th className="num">Lunar</th>
            {catalogs.grants.length > 0 && <th>Finanțare</th>}
            <th>Scutiri</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((c) => (
            <tr
              key={c.id}
              className={editId === c.id ? "sel" : ""}
              onDoubleClick={() => editable && edit(c)}
              onClick={() => {
                if (!editable) return;
                edit(c);
                setTimeout(
                  () =>
                    document
                      .getElementById("contract-form")
                      ?.scrollIntoView({ behavior: "smooth" }),
                  50,
                );
              }}
            >
              <td>{c.person_name}</td>
              <td>
                {c.type === "cim"
                  ? c.cumul_kind === "intern"
                    ? "CIM (cumul intern)"
                    : c.cumul_kind === "extern" || !c.is_main_job
                      ? `CIM (cumul extern${c.external_employer ? `: ${c.external_employer}` : ""})`
                      : "CIM (de bază)"
                  : "Contract civil"}
              </td>
              <td>{c.number}</td>
              <td>
                {day(c.start_date)} –{" "}
                {c.end_date ? day(c.end_date) : "nedeterminat"}
              </td>
              <td className="num">
                {money(c.gross_amount)}
                {c.amount_basis === "total" ? " (total)" : ""}
              </td>
              {catalogs.grants.length > 0 && (
                <td>
                  {c.funding
                    .map(
                      (f) =>
                        `${grantCode(f.grant_id)} ${Number(f.share_percent)}%`,
                    )
                    .join(", ")}
                </td>
              )}
              <td>
                {c.exemptions
                  .map((e) => EXEMPTION_LABELS[e.kind] ?? e.kind)
                  .join(", ")}
              </td>
            </tr>
          ))}
          {rows && shown.length === 0 && (
            <tr>
              <td colSpan={7} className="muted">
                Nu sunt contracte după filtrul ales.
              </td>
            </tr>
          )}
        </tbody>
      </table>

      {editable && (
        <details
          id="contract-form"
          className="add"
          key={editId ?? "new"}
          open={!!editId || formOpen || rows?.length === 0}
          onToggle={(e) => {
            const open = (e.currentTarget as HTMLDetailsElement).open;
            setFormOpen(open);
            if (!open && editId) edit(null);
          }}
        >
          <summary>
            {editId ? "Modificarea contractului" : "+ Contract nou"}
          </summary>
          {editId && (
            <ContractOriginal
              orgId={orgId}
              contract={rows?.find((r) => r.id === editId)}
              editable={editable}
              onCreated={load}
            />
          )}
          {editId && (
            <ContractActs
              orgId={orgId}
              contractId={editId}
              editable={editable}
            />
          )}
          {editId && form.type === "cim" && (
            <div className="bar">
              {editId && form.type === "cim" && (
                <button
                  className="b"
                  onClick={print}
                  title="Formularul ordinului de angajare, ca în 1C"
                >
                  Tipar: ordin de angajare (T-1)
                </button>
              )}{" "}
              {editId && form.type === "cim" && (
                <button
                  className="b"
                  onClick={() =>
                    run(() =>
                      downloadFile(
                        `${base}/print/hr-docx/contract/${editId}`,
                        "ordin-angajare.docx",
                      ),
                    )
                  }
                  title="Ordinul de angajare în Word (.docx)"
                >
                  Word
                </button>
              )}
            </div>
          )}
          <div className="form">
            <label htmlFor="c-person">Angajatul / prestatorul</label>
            <select
              id="c-person"
              value={form.person_id}
              onChange={(e) => setForm({ ...form, person_id: e.target.value })}
            >
              <option value="">— alegeți —</option>
              {persons.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.full_name}
                </option>
              ))}
            </select>
            <label htmlFor="c-type">Tipul contractului</label>
            <select
              id="c-type"
              value={form.type}
              onChange={(e) =>
                setForm({ ...form, type: e.target.value as ContractType })
              }
            >
              <option value="cim">
                Contract individual de muncă (cod SAL)
              </option>
              <option value="civil">
                Contract civil / prestări servicii (cod PL)
              </option>
            </select>
            <label htmlFor="c-number">Numărul contractului</label>
            <input
              id="c-number"
              value={form.number}
              onChange={(e) => setForm({ ...form, number: e.target.value })}
              placeholder="ex. 12/2026"
            />
            <label htmlFor="c-start">Data angajării (de la)</label>
            <input
              id="c-start"
              type="date"
              value={form.start_date}
              onChange={(e) => setForm({ ...form, start_date: e.target.value })}
            />
            <label htmlFor="c-end">Data încetării (până la)</label>
            <input
              id="c-end"
              type="date"
              value={form.end_date}
              onChange={(e) => setForm({ ...form, end_date: e.target.value })}
              title="Gol = pe durată nedeterminată"
            />
            <p className="muted full">
              Lăsați „până la” gol pentru contract pe durată nedeterminată.
            </p>
            <label htmlFor="c-pos">Funcția</label>
            <input
              id="c-pos"
              value={form.position}
              onChange={(e) => setForm({ ...form, position: e.target.value })}
              placeholder="ex. Director de proiect"
            />
            <label htmlFor="c-gross">
              {form.type === "cim" ? "Salariul lunar" : "Onorariul lunar"}
            </label>
            <input
              id="c-gross"
              value={form.gross}
              onChange={(e) => setForm({ ...form, gross: e.target.value })}
              placeholder="10 000,00"
            />
            <label htmlFor="c-basis">Suma de mai sus este</label>
            <select
              id="c-basis"
              value={form.basis}
              onChange={(e) => setForm({ ...form, basis: e.target.value })}
            >
              <option value="gross">
                {form.type === "cim"
                  ? "salariul brut (din contract)"
                  : "onorariul brut"}
              </option>
              <option value="total">
                {ngo
                  ? "suma totală (brut + CNAS 24%, ca în bugetul grantului)"
                  : "suma totală (brut + CNAS 24%)"}
              </option>
            </select>
            <p className="muted full">
              {form.basis === "total"
                ? "Programul scoate CNAS-ul din sumă și calculează brutul (vedeți „Calculator salarii”)."
                : "Brutul din contract; impozitul și CNAM se rețin din el, CNAS 24% se adaugă peste."}
            </p>
            {form.type === "cim" && (
              <>
                <label htmlFor="c-kind">Locul de muncă</label>
                <select
                  id="c-kind"
                  value={form.cumul_kind}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      cumul_kind: e.target.value as CumulKind,
                    })
                  }
                >
                  {(Object.keys(CUMUL_LABELS) as CumulKind[]).map((k) => (
                    <option key={k} value={k}>
                      {CUMUL_LABELS[k]}
                    </option>
                  ))}
                </select>
                {form.cumul_kind === "extern" && (
                  <>
                    <label htmlFor="c-ext">Angajatorul de bază</label>
                    <input
                      id="c-ext"
                      value={form.external_employer}
                      onChange={(e) =>
                        setForm({ ...form, external_employer: e.target.value })
                      }
                      placeholder="Denumire / IDNO"
                    />
                  </>
                )}
                {form.cumul_kind === "intern" && (
                  <>
                    <label htmlFor="c-parent">
                      Acord adițional la contractul
                    </label>
                    <select
                      id="c-parent"
                      value={form.parent_contract_id}
                      onChange={(e) =>
                        setForm({ ...form, parent_contract_id: e.target.value })
                      }
                    >
                      <option value="">— contract separat —</option>
                      {(rows ?? [])
                        .filter(
                          (c) =>
                            c.type === "cim" &&
                            c.person_id === form.person_id &&
                            c.id !== editId &&
                            !c.parent_contract_id,
                        )
                        .map((c) => (
                          <option key={c.id} value={c.id}>
                            CIM {c.number ?? ""} din {day(c.start_date)}
                          </option>
                        ))}
                    </select>
                    <span />
                    <Checkbox
                      checked={form.exemption_carrier}
                      onChange={(e) =>
                        setForm({
                          ...form,
                          exemption_carrier: e.target.checked,
                        })
                      }
                      label="Scutirile (personală, întreținuți) se aplică la acest contract, nu la cel de bază"
                    />
                  </>
                )}
                {form.type === "cim" && (
                  <>
                    <span />
                    <Checkbox
                      checked={form.fixed_salary}
                      onChange={(e) =>
                        setForm({ ...form, fixed_salary: e.target.checked })
                      }
                      label="Salariu fix după buget: concediul se plătește din salariul lunii, totalul lunii rămâne cel din contract"
                    />
                  </>
                )}
                <label htmlFor="c-sched">Graficul de lucru</label>
                <select
                  id="c-sched"
                  value={form.schedule_id}
                  onChange={(e) =>
                    setForm({ ...form, schedule_id: e.target.value })
                  }
                >
                  <option value="">
                    — 5 zile × 8 ore × norma de mai jos —
                  </option>
                  {schedules
                    .filter((g) => g.is_active || g.id === form.schedule_id)
                    .map((g) => (
                      <option key={g.id} value={g.id}>
                        {g.name} (
                        {String(Number(g.week_total ?? g.week_hours)).replace(
                          ".",
                          ",",
                        )}{" "}
                        ore/săpt.)
                      </option>
                    ))}
                </select>
                {!form.schedule_id && (
                  <>
                    <label htmlFor="c-rate">Norma (fracțiune)</label>
                    <input
                      id="c-rate"
                      value={form.work_rate}
                      onChange={(e) =>
                        setForm({ ...form, work_rate: e.target.value })
                      }
                      placeholder="1 = normă întreagă; 0,5 = jumătate"
                    />
                  </>
                )}
                <p className="muted full">
                  Graficul dă zilele și orele pe zi pentru pontaj și calculul
                  salariului (catalogul „Grafice de lucru”: ore pe săptămână
                  repartizate automat sau ore pe fiecare zi).{" "}
                  {form.cumul_kind === "intern" &&
                    form.exemption_carrier &&
                    "Scutirile se scot din calculul contractului de bază și se aplică aici."}
                </p>
                <p className="muted full">
                  {form.cumul_kind === "baza" &&
                    "Locul de bază: scutirile (personală, întreținuți) se aplică aici, o singură dată."}
                  {form.cumul_kind === "intern" &&
                    (form.exemption_carrier
                      ? "Cumul intern: veniturile se adună în baza cumulativă; scutirile se aplică la acest contract."
                      : "Cumul la același angajator: veniturile se adună în baza cumulativă, fără scutiri la acest contract.")}
                  {form.cumul_kind === "extern" &&
                    "Cumul extern (alt angajator e cel de bază): fără scutiri la noi, impozit 12% pe baza proprie."}
                </p>
              </>
            )}
            <label htmlFor="c-func">Codul funcției (opțional)</label>
            <input
              id="c-func"
              value={form.special_function_code}
              onChange={(e) =>
                setForm({ ...form, special_function_code: e.target.value })
              }
              placeholder="doar pentru condiții speciale de muncă"
            />
            <p className="muted full">
              Se completează doar pentru funcțiile cu condiții speciale (pensie
              anticipată) — apare în darea de seamă IPC21/REV5. Altfel lăsați
              gol.
            </p>
          </div>

          {(catalogs.grants.length > 0 || form.funding.length > 0) && (
            <>
              <h2>Repartizarea pe granturi</h2>
              <p className="muted">
                Din ce grant (și linie de buget) se plătește salariul;
                contribuția CNAS poate merge pe altă linie. Cotele trebuie să
                dea 100%; la o singură sursă puneți 100.
              </p>
              <table className="grid edit">
                <thead>
                  <tr>
                    <th>Grant</th>
                    <th>Linia de buget</th>
                    <th>Linia CNAS</th>
                    <th className="num">%</th>
                    <th>De la</th>
                    <th>Până la</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {form.funding.map((f, i) => {
                    const grant = catalogs.grants.find(
                      (g) => g.id === f.grant_id,
                    );
                    return (
                      <tr key={i}>
                        <td>
                          <select
                            aria-label="Grant"
                            value={f.grant_id}
                            onChange={(e) =>
                              setFunding(i, {
                                grant_id: e.target.value,
                                budget_line_id: null,
                                cnas_budget_line_id: null,
                              })
                            }
                          >
                            <option value="">—</option>
                            {catalogs.grants.map((g) => (
                              <option key={g.id} value={g.id}>
                                {g.code} {g.title}
                              </option>
                            ))}
                          </select>
                        </td>
                        <td>
                          <select
                            aria-label="Linia de buget"
                            value={f.budget_line_id ?? ""}
                            onChange={(e) =>
                              setFunding(i, {
                                budget_line_id: e.target.value || null,
                              })
                            }
                          >
                            <option value="">—</option>
                            {grant?.budget_lines.map((l) => (
                              <option key={l.id} value={l.id}>
                                {l.code} {l.name}
                              </option>
                            ))}
                          </select>
                        </td>
                        <td>
                          <select
                            aria-label="Linia CNAS"
                            value={f.cnas_budget_line_id ?? ""}
                            onChange={(e) =>
                              setFunding(i, {
                                cnas_budget_line_id: e.target.value || null,
                              })
                            }
                          >
                            <option value="">
                              {grant?.budget_lines.some(
                                (l) => l.id === grant.cnas_budget_line_id,
                              )
                                ? "— din fișa proiectului —"
                                : "— ca salariul —"}
                            </option>
                            {grant?.budget_lines.map((l) => (
                              <option key={l.id} value={l.id}>
                                {l.code} {l.name}
                              </option>
                            ))}
                          </select>
                        </td>
                        <td>
                          <input
                            aria-label="Cota"
                            className="num"
                            value={f.share_percent}
                            onChange={(e) =>
                              setFunding(i, { share_percent: e.target.value })
                            }
                          />
                        </td>
                        <td>
                          <input
                            aria-label="De la"
                            type="date"
                            value={f.valid_from}
                            onChange={(e) =>
                              setFunding(i, { valid_from: e.target.value })
                            }
                          />
                        </td>
                        <td>
                          <input
                            aria-label="Până la"
                            type="date"
                            value={f.valid_to ?? ""}
                            onChange={(e) =>
                              setFunding(i, {
                                valid_to: e.target.value || null,
                              })
                            }
                          />
                        </td>
                        <td>
                          <button
                            className="x-btn"
                            aria-label="Șterge rândul"
                            onClick={() =>
                              setForm({
                                ...form,
                                funding: form.funding.filter((_, j) => j !== i),
                              })
                            }
                          >
                            ×
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              <div className="bar">
                <button
                  className="b"
                  onClick={() =>
                    setForm({
                      ...form,
                      funding: [
                        ...form.funding,
                        {
                          grant_id: "",
                          budget_line_id: null,
                          share_percent: String(
                            Math.max(0, 100 - fundingTotal),
                          ),
                          valid_from: form.start_date,
                          valid_to: null,
                        },
                      ],
                    })
                  }
                >
                  Adaugă grant
                </button>
                <span className={fundingTotal === 100 ? "muted" : "late"}>
                  Total: {fundingTotal}% (calculul cere 100%, fără dublă
                  finanțare)
                </span>
              </div>
            </>
          )}

          <h2>Cereri de scutire</h2>
          <p className="muted">
            Scutirile din cererea angajatului (personală, pentru soț/soție,
            întreținuți) — micșorează impozitul pe venit.
          </p>
          {!exemptionsAllowed ? (
            <div className="hint">
              Scutirile (CF art. 33–35) se acordă doar la contractul individual
              de muncă de bază.
            </div>
          ) : (
            <>
              <table className="grid edit">
                <thead>
                  <tr>
                    <th>Tipul</th>
                    <th className="num">Persoane întreținute</th>
                    <th className="num">
                      Venit anual al întreținutului / soțului
                    </th>
                    <th>De la</th>
                    <th>Până la</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {form.exemptions.map((e, i) => (
                    <tr key={i}>
                      <td>
                        <select
                          aria-label="Tipul scutirii"
                          value={e.kind}
                          onChange={(ev) =>
                            setExemption(i, { kind: ev.target.value })
                          }
                        >
                          {Object.entries(EXEMPTION_LABELS).map(([k, v]) => (
                            <option key={k} value={k}>
                              {v}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td>
                        <input
                          aria-label="Numărul persoanelor"
                          className="num"
                          type="number"
                          min={0}
                          value={e.dependents_count}
                          disabled={
                            e.kind !== "dependents" &&
                            e.kind !== "disabled_dependents"
                          }
                          onChange={(ev) =>
                            setExemption(i, {
                              dependents_count: Number(ev.target.value),
                            })
                          }
                        />
                      </td>
                      <td>
                        {e.kind === "spouse" ||
                        e.kind === "dependents" ||
                        e.kind === "disabled_dependents" ? (
                          <>
                            <input
                              aria-label="Venitul anual"
                              className="num"
                              type="number"
                              min={0}
                              placeholder="max. 12 400"
                              value={e.dependent_income ?? ""}
                              onChange={(ev) =>
                                setExemption(i, {
                                  dependent_income: ev.target.value || null,
                                })
                              }
                            />
                            {e.kind === "spouse" && (
                              <Checkbox
                                className="muted"
                                label="soțul/soția are scutire personală"
                                checked={!!e.spouse_has_exemption}
                                onChange={(ev) =>
                                  setExemption(i, {
                                    spouse_has_exemption: ev.target.checked,
                                  })
                                }
                              />
                            )}
                          </>
                        ) : null}
                      </td>
                      <td>
                        <input
                          aria-label="De la"
                          type="date"
                          value={e.valid_from}
                          onChange={(ev) =>
                            setExemption(i, { valid_from: ev.target.value })
                          }
                        />
                      </td>
                      <td>
                        <input
                          aria-label="Până la"
                          type="date"
                          value={e.valid_to ?? ""}
                          onChange={(ev) =>
                            setExemption(i, {
                              valid_to: ev.target.value || null,
                            })
                          }
                        />
                      </td>
                      <td>
                        <button
                          className="x-btn"
                          aria-label="Șterge rândul"
                          onClick={() =>
                            setForm({
                              ...form,
                              exemptions: form.exemptions.filter(
                                (_, j) => j !== i,
                              ),
                            })
                          }
                        >
                          ×
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="bar">
                <button
                  className="b"
                  onClick={() =>
                    setForm({
                      ...form,
                      exemptions: [
                        ...form.exemptions,
                        {
                          kind: "personal",
                          dependents_count: 0,
                          valid_from: form.start_date,
                          valid_to: null,
                        },
                      ],
                    })
                  }
                >
                  Adaugă scutire
                </button>
              </div>
            </>
          )}

          <div className="bar">
            <button className="b primary" onClick={save} disabled={busy}>
              Salvează
            </button>
            {editId && (
              <button className="b" onClick={() => edit(null)}>
                Contract nou
              </button>
            )}
          </div>
          <div className="hint">
            Modificările se aplică lunilor necalculate; lunile calculate rămân
            înghețate în statul de plată.
          </div>
        </details>
      )}
    </>
  );
}

/** Originalul semnat al contractului (scan / .docx): documentul „Contract” se creează la prima atașare. */
function ContractOriginal({
  orgId,
  contract,
  editable,
  onCreated,
}: {
  orgId: string;
  contract: Contract | undefined;
  editable: boolean;
  onCreated: () => void;
}) {
  const [error, setError] = useState<string | null>(null);
  if (!contract) return null;
  if (contract.document_id)
    return (
      <div className="bar">
        <OriginalButton
          orgId={orgId}
          documentId={contract.document_id}
          canAttach={editable}
        />
      </div>
    );
  if (!editable) return null;
  return (
    <div className="bar">
      <button
        className="b"
        onClick={() =>
          api(`/organizations/${orgId}/contracts/${contract.id}/document`, {
            method: "POST",
          }).then(onCreated, (e) => setError((e as Error).message))
        }
        title="Se creează documentul „Contract” (fără înregistrări contabile), apoi atașați scanul semnat"
      >
        Adaugă originalul semnat
      </button>
      {error && <span className="error">{error}</span>}
    </div>
  );
}

type ContractDoc = {
  id: string;
  type: string | null;
  doc_number: string | null;
  doc_date: string | null;
  total_amount: string | null;
};

/** Actele de recepție (și celelalte documente) ale contractului: doar originalele semnate, fără înregistrări. */
function ContractActs({
  orgId,
  contractId,
  editable,
}: {
  orgId: string;
  contractId: string;
  editable: boolean;
}) {
  const [docs, setDocs] = useState<ContractDoc[] | null>(null);
  const [number, setNumber] = useState("");
  const [date, setDate] = useState("");
  const [amount, setAmount] = useState("");
  const [error, setError] = useState<string | null>(null);
  const url = `/organizations/${orgId}/contracts/${contractId}/documents`;
  useEffect(() => {
    setDocs(null);
    api<ContractDoc[]>(url).then(setDocs, (e) =>
      setError((e as Error).message),
    );
  }, [url]);
  const add = () => {
    setError(null);
    api<ContractDoc[]>(url, {
      method: "POST",
      body: JSON.stringify({
        doc_number: number.trim(),
        doc_date: date,
        total_amount: amount.trim() ? parseAmount(amount) : null,
      }),
    }).then(
      (r) => {
        setDocs(r);
        setNumber("");
        setAmount("");
      },
      (e) => setError((e as Error).message),
    );
  };
  return (
    <details className="sub">
      <summary>Actele contractului{docs ? ` (${docs.length})` : ""}</summary>
      {docs && docs.length > 0 && (
        <table className="t">
          <thead>
            <tr>
              <th>Nr.</th>
              <th>Data</th>
              <th className="num">Suma</th>
              <th>Originalul</th>
            </tr>
          </thead>
          <tbody>
            {docs.map((d) => (
              <tr key={d.id}>
                <td>{d.doc_number}</td>
                <td>{d.doc_date ? day(d.doc_date) : ""}</td>
                <td className="num">
                  {d.total_amount ? money(d.total_amount) : ""}
                </td>
                <td>
                  <OriginalButton
                    orgId={orgId}
                    documentId={d.id}
                    canAttach={editable}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {docs && docs.length === 0 && <p className="hint">Niciun act încă.</p>}
      {editable && (
        <div className="bar">
          <input
            placeholder="Nr. actului"
            value={number}
            onChange={(e) => setNumber(e.target.value)}
          />
          <input
            type="date"
            value={date}
            onChange={(e) => setDate(e.target.value)}
          />
          <input
            placeholder="Suma (opțional)"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
          />
          <button
            className="b"
            disabled={!number.trim() || !date}
            onClick={add}
            title="Actul se păstrează ca original (fără înregistrări); plata se face prin calcul și ordinul de plată"
          >
            Adaugă actul
          </button>
        </div>
      )}
      {error && <p className="error">{error}</p>}
    </details>
  );
}
