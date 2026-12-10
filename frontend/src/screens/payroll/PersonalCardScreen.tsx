import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { DocActions } from "../../components/DocActions";
import type { Person } from "../../api/payroll";
import { useAction } from "../../lib/useAction";
import { useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";
import { printPersonalCards, type PersonalCard } from "./payrollPrints";

/** Fișa personală de evidență a veniturilor sub formă de salariu (Anexa nr. 8) — pe angajat sau pentru toți, pe an. */
export function PersonalCardScreen() {
  const { orgId } = useShell();
  const [persons, setPersons] = useState<Person[]>([]);
  const [personId, setPersonId] = useState("");
  const [year, setYear] = useState(new Date().getFullYear());
  const [card, setCard] = useState<PersonalCard | null>(null);
  const { busy, error, info, run } = useAction();
  const base = `/organizations/${orgId}`;

  useEffect(() => {
    api<Person[]>(`${base}/persons`).then(setPersons, () => setPersons([]));
  }, [base]);

  const one = (id: string) => api<PersonalCard>(`${base}/print/personal-card/${id}/${year}`);
  const show = () => run(async () => setCard(personId ? await one(personId) : null));
  const print = () =>
    run(async () => {
      const ids = personId ? [personId] : persons.map((p) => p.id);
      const cards = (await Promise.all(ids.map(one))).filter((c) => c.rows.length > 0 || personId);
      if (!cards.length) throw new Error(`Nu sunt salarii calculate pe ${year}.`);
      printPersonalCards(cards);
    });

  return (
    <>
      <h1>Fișa personală (Anexa nr. 8)</h1>
      <div className="bar">
        <label className="muted" htmlFor="pc-person">
          Angajatul
        </label>
        <select id="pc-person" className="b" value={personId} onChange={(e) => (setPersonId(e.target.value), setCard(null))}>
          <option value="">— toți angajații (cu salariu în an) —</option>
          {persons.map((p) => (
            <option key={p.id} value={p.id}>
              {p.full_name}
            </option>
          ))}
        </select>
        <label className="muted" htmlFor="pc-year">
          Anul
        </label>
        <input id="pc-year" className="b" type="number" style={{ width: 80 }} value={year} onChange={(e) => (setYear(Number(e.target.value)), setCard(null))} />
        <button className="b" disabled={busy || !personId} onClick={show}>
          Arată
        </button>
        <DocActions
          label={personId ? "Fișa angajatului" : "Fișele tuturor"}
          run={run}
          disabled={busy}
          onPrint={print}
          word={`${base}/print/docx/personal-card/${year}${personId ? `?person_id=${personId}` : ""}`}
          excel={`${base}/print/xlsx/personal-card/${year}${personId ? `?person_id=${personId}` : ""}`}
          file={`fisa-personala-${year}`}
        />
      </div>
      <Messages error={error} info={info} />
      {card && (
        <table className="grid">
          <thead>
            <tr>
              <th>7.1 Data plății</th>
              <th className="num">7.2 Venit curent</th>
              <th className="num">7.3 Cumulativ</th>
              <th className="num">7.4 Luni</th>
              <th className="num">7.5 Scutiri</th>
              <th className="num">7.6 Baza CNAM cumulat</th>
              <th className="num">7.7 CNAM</th>
              <th className="num">7.8 Venit impozabil</th>
              <th className="num">7.9 Impozit calculat</th>
              <th className="num">7.10 Impozit reținut</th>
            </tr>
          </thead>
          <tbody>
            {card.rows.map((r) => (
              <tr key={r.month}>
                <td>{r.date.split("-").reverse().join(".")}</td>
                <td className="num">{r.income}</td>
                <td className="num">{r.income_cum}</td>
                <td className="num">{r.months}</td>
                <td className="num">{r.exemptions}</td>
                <td className="num">{r.cnam_base_cum}</td>
                <td className="num">{r.cnam_cum}</td>
                <td className="num">{r.taxable_cum}</td>
                <td className="num">{r.tax_cum}</td>
                <td className="num">{r.tax}</td>
              </tr>
            ))}
            {card.rows.length === 0 && (
              <tr>
                <td colSpan={10} className="muted">
                  Nu sunt salarii calculate pentru acest angajat în {year}.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      )}
      <div className="hint">Formularul oficial din Regulamentul privind reținerea impozitului pe venit din salariu (Anexa nr. 8), ca „Личная карточка” din 1C.</div>
    </>
  );
}
