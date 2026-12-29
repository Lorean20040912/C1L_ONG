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
}: {
  orgId: string;
  year: number;
  month: number;
  editable: boolean;
  entries: PayrollEntry[];
  onChanged?: () => void;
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
      onChanged?.();
      return "Salvat. Apăsați „Calculează salariul”.";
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
  const result = (id: string) => {
    const list = byContract.get(id) ?? [];
    const s = (k: "gross" | "income_tax" | "net") =>
      list.reduce((a, e) => a + Number(e[k] ?? 0), 0);
    return list.length
      ? { gross: s("gross"), tax: s("income_tax"), net: s("net") }
      : null;
  };
  const cim = rows.filter((r) => r.contract_type === "cim");
  const providers = rows.filter((r) => r.contract_type !== "cim" && chosen(r));
  const free = rows.filter((r) => r.contract_type !== "cim" && !chosen(r));
  const total = (list: PayrollInput[]) =>
    list.reduce(
      (a, r) => {
        const x = result(r.contract_id);
        return x
          ? { gross: a.gross + x.gross, tax: a.tax + x.tax, net: a.net + x.net }
          : a;
      },
      { gross: 0, tax: 0, net: 0 },
    );
  const cells = (id: string) => {
    const x = result(id);
    return (
      <>
        <td className="num">{x ? money(String(x.gross)) : ""}</td>
        <td className="num">{x ? money(String(x.tax)) : ""}</td>
        <td className="num">
          <b>{x ? money(String(x.net)) : ""}</b>
        </td>
      </>
    );
  };
  const foot = (list: PayrollInput[], span: number, tail = 0) => {
    const t = total(list);
    return (
      <tfoot>
        <tr>
          <th colSpan={span}>Total</th>
          <th className="num">{money(String(t.gross))}</th>
          <th className="num">{money(String(t.tax))}</th>
          <th className="num">{money(String(t.net))}</th>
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
                <th className="num">Brut</th>
                <th className="num">Impozit</th>
                <th className="num">Net</th>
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
                  {cells(r.contract_id)}
                </tr>
              ))}
            </tbody>
            {foot(cim, 4)}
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
                <th className="num">Brut</th>
                <th className="num">Impozit</th>
                <th className="num">Net</th>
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
                  {cells(r.contract_id)}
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
            {foot(providers, 3, 1)}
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
