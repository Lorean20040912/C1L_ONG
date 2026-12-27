import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import { day, money } from "../lib/format";

type Month = {
  year: number;
  month: number;
  taken: boolean;
  amount: string | null;
  taken_on: string | null;
};
type Firm = {
  organization_id: string;
  name: string;
  watched: boolean;
  amount: string | null;
  pay_day: number | null;
  months: Month[];
};

const MONTHS = [
  "ianuarie",
  "februarie",
  "martie",
  "aprilie",
  "mai",
  "iunie",
  "iulie",
  "august",
  "septembrie",
  "octombrie",
  "noiembrie",
  "decembrie",
];

/** „Salariul meu”: memento personal, pe firmele mele — luat sau neluat în luna aceasta și în cele trecute.
 *  Datele sunt ale contului meu: alți utilizatori (și administratorii firmei) nu le văd. */
export function MySalary() {
  const [firms, setFirms] = useState<Firm[] | null>(null);
  const [setup, setSetup] = useState(false);
  const [err, setErr] = useState("");
  const load = useCallback(
    () =>
      api<Firm[]>("/me/salary")
        .then(setFirms)
        .catch((e: Error) => setErr(e.message)),
    [],
  );
  useEffect(() => {
    load();
  }, [load]);
  if (!firms) return err ? <div className="error">{err}</div> : null;

  const watched = firms.filter((f) => f.watched);
  const mark = async (f: Firm, m: Month, taken: boolean) => {
    let amount = f.amount;
    if (taken) {
      const v = window.prompt(
        `Suma luată de la ${f.name} pentru ${MONTHS[m.month - 1]} ${m.year} (lei):`,
        f.amount ?? "",
      );
      if (v === null) return;
      amount = v.replace(/\s/g, "").replace(",", ".") || null;
    }
    try {
      await api("/me/salary/mark", {
        method: "PUT",
        body: {
          organization_id: f.organization_id,
          year: m.year,
          month: m.month,
          taken,
          amount,
        },
      });
      await load();
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const watch = async (
    f: Firm,
    active: boolean,
    amount?: string,
    payDay?: string,
  ) => {
    try {
      await api("/me/salary/watch", {
        method: "PUT",
        body: {
          organization_id: f.organization_id,
          active,
          amount: (amount ?? f.amount ?? "").replace(",", ".") || null,
          pay_day: Number(payDay ?? f.pay_day ?? "") || null,
        },
      });
      await load();
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  // restante: luna curentă și lunile trecute neluate (doar de la luna în care a început urmărirea — prima lună marcată)
  const firstMarked = (f: Firm) =>
    f.months.reduce((k, m, i) => (m.taken ? i : k), -1);
  const isDue = (f: Firm) =>
    f.months.some((m, i) => !m.taken && (i === 0 || i < firstMarked(f)));
  const notTaken = watched.filter(isDue);
  return (
    <section className={`my-salary ${notTaken.length ? "due" : "ok"}`}>
      <div className="my-salary-head">
        <h2>
          💼 Salariul meu{" "}
          <span className="muted small">— vizibil doar pentru dvs.</span>
        </h2>
        <button className="b small" onClick={() => setSetup((v) => !v)}>
          {setup ? "Gata" : "⚙ Firmele mele"}
        </button>
      </div>
      {err && <div className="error">{err}</div>}
      {watched.length === 0 && !setup && (
        <p className="muted">
          Bifați firmele unde vă luați salariul („⚙ Firmele mele”) și aici veți
          vedea, la fiecare deschidere, dacă l-ați luat luna aceasta.
        </p>
      )}
      {watched.length > 0 && (
        <table className="grid my-salary-grid">
          <thead>
            <tr>
              <th>Firma</th>
              {watched[0].months.map((m) => (
                <th key={`${m.year}-${m.month}`}>
                  {MONTHS[m.month - 1].slice(0, 3)} {String(m.year).slice(2)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {watched.map((f) => (
              <tr key={f.organization_id}>
                <td>
                  <b>{f.name}</b>
                  {f.pay_day && (
                    <span className="muted small"> · ziua {f.pay_day}</span>
                  )}
                </td>
                {f.months.map((m, i) => (
                  <td key={`${m.year}-${m.month}`}>
                    {m.taken ? (
                      <button
                        className="sal taken"
                        title={`Luat${m.taken_on ? ` pe ${day(m.taken_on)}` : ""}. Clic: marchez „neluat”.`}
                        onClick={() => mark(f, m, false)}
                      >
                        ✓ {m.amount ? money(m.amount) : "luat"}
                      </button>
                    ) : (
                      <button
                        className={`sal ${i === 0 ? "now" : i < firstMarked(f) ? "late" : "old"}`}
                        title="Clic: am luat salariul"
                        onClick={() => mark(f, m, true)}
                      >
                        ✗ neluat
                      </button>
                    )}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {setup && (
        <table className="grid my-salary-setup">
          <thead>
            <tr>
              <th>Urmăresc</th>
              <th>Firma</th>
              <th>Suma obișnuită, lei</th>
              <th>Ziua de plată</th>
            </tr>
          </thead>
          <tbody>
            {firms.map((f) => (
              <tr key={f.organization_id}>
                <td>
                  <input
                    type="checkbox"
                    aria-label={`Urmăresc salariul la ${f.name}`}
                    checked={f.watched}
                    onChange={(e) => watch(f, e.target.checked)}
                  />
                </td>
                <td>{f.name}</td>
                <td>
                  <input
                    className="num short"
                    defaultValue={f.amount ?? ""}
                    aria-label="Suma obișnuită"
                    onBlur={(e) =>
                      e.target.value !== (f.amount ?? "") &&
                      watch(f, f.watched, e.target.value)
                    }
                  />
                </td>
                <td>
                  <input
                    className="num short"
                    defaultValue={f.pay_day ?? ""}
                    aria-label="Ziua de plată"
                    onBlur={(e) =>
                      e.target.value !== String(f.pay_day ?? "") &&
                      watch(f, f.watched, undefined, e.target.value)
                    }
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
