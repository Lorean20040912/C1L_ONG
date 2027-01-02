import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { PayrollEntry } from "../../api/payroll";
import { money } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { Messages } from "../admin/Messages";

interface PayrollInput {
  contract_id: string;
  person_name: string;
  contract_type: "cim" | "civil";
  contract_number: string | null;
  working_days: number;
  worked_days: number | null;
  sick_benefit: string;
  act_amount: string | null;
  contract_amount: string | null;
  amount_basis: string;
}

const num = (v: string) => v.replace(/\s/g, "").replace(",", ".");
const chosen = (r: PayrollInput) => Number(r.act_amount ?? 0) > 0;

/** Luna pe oameni: angajații CIM (zile lucrate, boală) și prestatorii aleși în lună (suma din act), cu rezultatul
 * calculului pe fiecare rând. Fiecare câmp se salvează când îl părăsiți; apoi „Calculează salariul”. */
export function TimesheetPanel({
  orgId,
  year,
  month,
  editable,
  entries,
  onChanged,
  locked,
}: {
  orgId: string;
  year: number;
  month: number;
  editable: boolean;
  entries: PayrollEntry[];
  /** după salvare; întoarce true dacă luna s-a și recalculat */
  onChanged?: () => Promise<boolean> | void;
  /** de ce nu se poate modifica (ex. luna are ordine de plată) */
  locked?: string;
}) {
  const [rows, setRows] = useState<PayrollInput[]>([]);
  const [draft, setDraft] = useState<
    Record<string, { days: string; sick: string; act: string }>
  >({});
  const [add, setAdd] = useState("");
  const { busy, error, info, run } = useAction();
  const base = `/organizations/${orgId}/payroll-inputs/${year}/${month}`;

  const load = useCallback(() => {
    api<PayrollInput[]>(base).then(
      (r) => {
        setRows(r);
        setDraft(
          Object.fromEntries(
            r.map((x) => [
              x.contract_id,
              {
                days: x.worked_days === null ? "" : String(x.worked_days),
                sick: Number(x.sick_benefit) ? x.sick_benefit : "",
                act: x.act_amount ?? "",
              },
            ]),
          ),
        );
      },
      () => setRows([]),
    );
  }, [base]);
  useEffect(load, [load]);

  const put = (
    r: PayrollInput,
    d: { days: string; sick: string; act: string },
  ) =>
    run(async () => {
      if (r.contract_type === "cim" && d.days !== "" && !/^\d+$/.test(d.days))
        throw new Error(`${r.person_name}: zilele lucrate — un număr întreg`);
      await api(`${base}/${r.contract_id}`, {
        method: "PUT",
        body: {
          worked_days:
            r.contract_type === "cim" && d.days !== "" ? Number(d.days) : null,
          sick_benefit: r.contract_type === "cim" ? num(d.sick) || "0" : "0",
          act_amount:
            r.contract_type === "cim" || num(d.act) === "" ? null : num(d.act),
        },
      });
      load();
      const recalculated = await onChanged?.();
      return recalculated
        ? "Salvat și recalculat."
        : "Salvat. Apăsați „Calculează salariul”.";
    });
  const set = (id: string, k: "days" | "sick" | "act", v: string) =>
    setDraft({ ...draft, [id]: { ...draft[id], [k]: v } });
  const blur = (r: PayrollInput) => {
    const d = draft[r.contract_id];
    const same =
      d.days === (r.worked_days === null ? "" : String(r.worked_days)) &&
      num(d.sick || "0") === num(r.sick_benefit || "0") &&
      num(d.act) === num(r.act_amount ?? "");
    if (!same) void put(r, d);
  };

  const byContract = new Map<string, PayrollEntry[]>();
  for (const e of entries)
    byContract.set(e.contract_id, [
      ...(byContract.get(e.contract_id) ?? []),
      e,
    ]);
  // coloanele rezultatului, ca în borderoul de calcul din 1C: brut, CAS, CNAM, scutiri (luna și cumulat), impozit, net
  type Col = "gross" | "cas" | "cnam" | "ex" | "exCum" | "tax" | "net";
  const CIM_COLS: [Col, string, string][] = [
    ["gross", "Brut", ""],
    [
      "cas",
      "CAS",
      "Contribuția de asigurări sociale, plătită de angajator (nu se reține din salariu)",
    ],
    ["cnam", "CNAM", "Prima de asigurare medicală, reținută din salariu"],
    [
      "ex",
      "Scutire luna",
      "Scutirea personală și pentru persoanele întreținute, acordată în lună",
    ],
    [
      "exCum",
      "Scutire cumulat",
      "Scutirile acordate de la începutul anului (calculul cumulativ)",
    ],
    ["tax", "Impozit", ""],
    ["net", "Net", ""],
  ];
  const CIV_COLS = CIM_COLS.filter(([k]) => k !== "ex" && k !== "exCum");
  const result = (id: string): Record<Col, number> | null => {
    const list = byContract.get(id) ?? [];
    if (!list.length) return null;
    const s = (f: (e: PayrollEntry) => string | null | undefined) =>
      list.reduce((a, e) => a + Number(f(e) ?? 0), 0);
    // câmpurile scutirilor din calcul sunt cumulate de la începutul anului; scutirea lunii e în calc_details
    const from1c = (e: PayrollEntry) =>
      (e.calc_details as { source?: string } | null)?.source === "1C";
    // (la rândurile aduse din 1C câmpurile țin scutirea lunii, iar cumulatul e în calc_details)
    const cum = s((e) =>
      e.calc_details?.exemption_cumulative !== undefined
        ? e.calc_details.exemption_cumulative
        : from1c(e)
          ? "0"
          : String(
              Number(e.personal_exemption ?? 0) +
                Number(e.dependents_exemption ?? 0),
            ),
    );
    const month = s((e) =>
      e.calc_details?.exemption_month !== undefined
        ? e.calc_details.exemption_month
        : from1c(e)
          ? String(
              Number(e.personal_exemption ?? 0) +
                Number(e.dependents_exemption ?? 0),
            )
          : "0",
    );
    return {
      gross: s((e) => e.gross),
      cas: s((e) => e.cnas_employer),
      cnam: s((e) => e.cnam_employee),
      ex: month,
      exCum: cum,
      tax: s((e) => e.income_tax),
      net: s((e) => e.net),
    };
  };
  const cim = rows.filter((r) => r.contract_type === "cim");
  const providers = rows.filter((r) => r.contract_type !== "cim" && chosen(r));
  const free = rows.filter((r) => r.contract_type !== "cim" && !chosen(r));
  const heads = (cols: [Col, string, string][]) =>
    cols.map(([k, l, t]) => (
      <th key={k} className="num" title={t || undefined}>
        {l}
      </th>
    ));
  const cells = (id: string, cols: [Col, string, string][]) => {
    const x = result(id);
    return cols.map(([k]) => (
      <td key={k} className={k === "exCum" ? "num muted" : "num"}>
        {k === "net" ? (
          <b>{x ? money(String(x[k])) : ""}</b>
        ) : x && (x[k] || k === "gross" || k === "tax") ? (
          money(String(x[k]))
        ) : (
          ""
        )}
      </td>
    ));
  };
  const foot = (
    list: PayrollInput[],
    cols: [Col, string, string][],
    span: number,
    tail = 0,
  ) => {
    const t = (k: Col) =>
      list.reduce((a, r) => a + (result(r.contract_id)?.[k] ?? 0), 0);
    return (
      <tfoot>
        <tr>
          <th colSpan={span}>Total</th>
          {cols.map(([k]) => (
            <th key={k} className="num">
              {k === "exCum" ? "" : money(String(t(k)))}
            </th>
          ))}
          {tail > 0 && <th colSpan={tail} />}
        </tr>
      </tfoot>
    );
  };

  const pick = (id: string) => {
    const r = rows.find((x) => x.contract_id === id);
    setAdd("");
    if (!r) return;
    const amount = Number(r.contract_amount ?? 0) > 0 ? r.contract_amount! : "";
    if (!amount) {
      // fără sumă în contract: rândul apare gol, se scrie suma din act
      setRows(
        rows.map((x) =>
          x.contract_id === id ? { ...x, act_amount: "0.01" } : x,
        ),
      );
      setDraft({ ...draft, [id]: { ...draft[id], act: "" } });
      return;
    }
    void put(r, { ...draft[id], act: amount });
  };

  return (
    <>
      {locked && <div className="hint">{locked}</div>}
      <Messages error={error} info={info} />
      <section>
        <h2>Angajați (CIM)</h2>
        {cim.length === 0 ? (
          <p className="muted">Nu sunt contracte de muncă active în lună.</p>
        ) : (
          <table className="grid">
            <thead>
              <tr>
                <th>Angajatul</th>
                <th>Contract</th>
                <th
                  className="num"
                  title="Gol = toate zilele lucrătoare (concediile și boala se scad singure)"
                >
                  Zile lucrate
                </th>
                <th className="num">Boală (angajator)</th>
                {heads(CIM_COLS)}
              </tr>
            </thead>
            <tbody>
              {cim.map((r) => (
                <tr key={r.contract_id}>
                  <td>{r.person_name}</td>
                  <td className="muted">{r.contract_number}</td>
                  <td className="num">
                    <input
                      aria-label={`Zile lucrate ${r.person_name}`}
                      size={3}
                      disabled={!editable || busy}
                      placeholder={String(r.working_days)}
                      value={draft[r.contract_id]?.days ?? ""}
                      onChange={(e) =>
                        set(r.contract_id, "days", e.target.value)
                      }
                      onBlur={() => blur(r)}
                    />
                  </td>
                  <td className="num">
                    <input
                      aria-label={`Indemnizație boală ${r.person_name}`}
                      size={7}
                      disabled={!editable || busy}
                      placeholder="0"
                      value={draft[r.contract_id]?.sick ?? ""}
                      onChange={(e) =>
                        set(r.contract_id, "sick", e.target.value)
                      }
                      onBlur={() => blur(r)}
                    />
                  </td>
                  {cells(r.contract_id, CIM_COLS)}
                </tr>
              ))}
            </tbody>
            {foot(cim, CIM_COLS, 4)}
          </table>
        )}
      </section>

      <section>
        <h2>Prestatori de servicii</h2>
        {providers.length > 0 && (
          <table className="grid">
            <thead>
              <tr>
                <th>Prestatorul</th>
                <th>Contract</th>
                <th className="num">Suma din act</th>
                {heads(CIV_COLS)}
                <th />
              </tr>
            </thead>
            <tbody>
              {providers.map((r) => (
                <tr key={r.contract_id}>
                  <td>{r.person_name}</td>
                  <td className="muted">{r.contract_number}</td>
                  <td className="num">
                    <input
                      aria-label={`Suma din act ${r.person_name}`}
                      size={9}
                      autoFocus={!draft[r.contract_id]?.act}
                      disabled={!editable || busy}
                      title={
                        r.amount_basis === "total"
                          ? "Suma din act cu CAS inclus (brut = suma / 1,24), ca în contract"
                          : "Suma brută din act"
                      }
                      value={draft[r.contract_id]?.act ?? ""}
                      onChange={(e) =>
                        set(r.contract_id, "act", e.target.value)
                      }
                      onBlur={() => blur(r)}
                    />
                    {r.amount_basis === "total" && (
                      <span className="muted"> cu CAS</span>
                    )}
                  </td>
                  {cells(r.contract_id, CIV_COLS)}
                  <td>
                    {editable && (
                      <button
                        className="b"
                        title="Scoate din luna aceasta"
                        aria-label={`Scoate ${r.person_name}`}
                        disabled={busy}
                        onClick={() =>
                          void put(r, { ...draft[r.contract_id], act: "" })
                        }
                      >
                        ×
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
            {foot(providers, CIV_COLS, 3, 1)}
          </table>
        )}
        {editable && (
          <select
            aria-label="Adaugă prestator"
            value={add}
            disabled={busy || free.length === 0}
            onChange={(e) => pick(e.target.value)}
            style={{ marginTop: 8 }}
          >
            <option value="">
              {free.length
                ? "+ Adaugă prestator în luna aceasta"
                : rows.some((r) => r.contract_type !== "cim")
                  ? "toți prestatorii sunt adăugați"
                  : "nu sunt contracte civile active în lună"}
            </option>
            {free.map((r) => (
              <option key={r.contract_id} value={r.contract_id}>
                {r.person_name}
                {r.contract_number ? ` — ${r.contract_number}` : ""}
              </option>
            ))}
          </select>
        )}
      </section>
    </>
  );
}
