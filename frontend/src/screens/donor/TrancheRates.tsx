import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { day, money } from "../../lib/format";

/** O tranșă a proiectului cu cursul ei (fiecare tranșă vine la alt curs — cel la care a convertit banca). */
export interface TrancheRow {
  id: string;
  number: number;
  amount: string;
  currency: string;
  status: string | null;
  date: string | null;
  rate: string | null;
  amount_mdl: string | null;
  source?: "lei" | "extras" | "scris" | null;
  document_id?: string | null;
  used_mdl?: string;
  left_mdl?: string | null;
}
interface Effect {
  number: number;
  locked: boolean;
  rows: number;
  status: string;
}
interface Pending {
  t: TrancheRow;
  body: Record<string, unknown>;
  effect: Effect[];
  preview: TrancheRow[];
}

/** „20.489,50” / „20 489,50” / „20489.5” → „20489.50”: punctul e de mii când e și virgulă. */
const dec = (v: string | null | undefined): string => {
  const t = (v ?? "").replace(/[\s\u00a0]/g, "");
  return t.includes(",") ? t.replace(/\./g, "").replace(",", ".") : t;
};
const shown = (v: string | null | undefined, digits = 4) =>
  v == null || v === ""
    ? ""
    : Number(v).toLocaleString("ro-RO", {
        minimumFractionDigits: digits === 4 ? 2 : 2,
        maximumFractionDigits: digits,
      });
const SOURCE: Record<string, [string, string]> = {
  extras: ["din extras", "green"],
  scris: ["scris de mână", ""],
  lei: ["proiect în lei", ""],
};

/** Ce se întâmplă cu rapoartele dacă se schimbă tranșa: spus înainte de salvare. */
export function effectText(effect: Effect[]): string[] {
  const out: string[] = [];
  for (const e of effect) {
    if (e.locked)
      out.push(
        `Raportul nr. ${e.number} (${e.status === "approved" ? "aprobat" : "trimis"}) are ${e.rows} plăți din tranșă — el rămâne cum a fost trimis. În formular cursul transferului e o singură celulă, verificați-o la descărcarea următorului raport.`,
      );
    else if (e.rows)
      out.push(
        `Se recalculează ${e.rows} plăți în raportul nr. ${e.number} (curs și tranșă).`,
      );
  }
  return out;
}

/**
 * Tranșele proiectului cu cursul fiecăreia. Se scrie cursul SAU suma primită în lei (din extras) — cealaltă se calculează.
 * Înainte de salvare se arată ce rapoarte se recalculează; cele trimise rămân neschimbate.
 */
export function TrancheRates({
  orgId,
  grantId,
  compact,
  onChanged,
}: {
  orgId: string;
  grantId: string;
  compact?: boolean;
  onChanged?: () => void;
}) {
  const base = `/organizations/${orgId}/donor`;
  const [list, setList] = useState<TrancheRow[] | null>(null);
  const [currency, setCurrency] = useState("EUR");
  const [draft, setDraft] = useState<Record<string, Record<string, string>>>(
    {},
  );
  const [pending, setPending] = useState<Pending | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [bnm, setBnm] = useState<Record<string, string | null>>({});
  const [adding, setAdding] = useState(false);
  const [nw, setNw] = useState({
    amount: "",
    date: "",
    rate: "",
    mdl: "",
    received: true,
  });

  const load = useCallback(() => {
    api<{ grant: { currency: string }; tranches: TrancheRow[] }>(
      `${base}/grants/${grantId}/tranches`,
    )
      .then((d) => {
        setList(d.tranches);
        setCurrency(d.grant.currency || "MDL");
        setDraft({});
      })
      .catch((e: Error) => setErr(e.message));
  }, [base, grantId]);
  useEffect(load, [load]);
  const fx = currency.toUpperCase() !== "MDL";

  const val = (t: TrancheRow, k: "amount" | "rate" | "amount_mdl" | "date") =>
    draft[t.id]?.[k] ?? shown(t[k], k === "rate" ? 4 : 2) ?? "";
  const set = (t: TrancheRow, k: string, v: string) =>
    setDraft((d) => ({ ...d, [t.id]: { ...d[t.id], [k]: v } }));
  const clear = (t: TrancheRow, k: string) =>
    setDraft((d) => {
      const x = { ...(d[t.id] ?? {}) };
      delete x[k];
      return { ...d, [t.id]: x };
    });

  /** Întâi doar „ce s-ar schimba”; dacă se recalculează ceva, se cere confirmarea. */
  const propose = async (t: TrancheRow, body: Record<string, unknown>) => {
    setErr(null);
    setInfo(null);
    try {
      const r = await api<{ tranches: TrancheRow[]; effect: Effect[] }>(
        `${base}/tranches/${t.id}?dry_run=true`,
        { method: "PUT", body },
      );
      if (r.effect.some((e) => e.rows))
        setPending({ t, body, effect: r.effect, preview: r.tranches });
      else await commit(t, body);
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const commit = async (t: TrancheRow, body: Record<string, unknown>) => {
    try {
      const r = await api<{ tranches: TrancheRow[]; effect: Effect[] }>(
        `${base}/tranches/${t.id}`,
        { method: "PUT", body },
      );
      setList(r.tranches);
      setDraft((d) => {
        const x = { ...d };
        delete x[t.id];
        return x;
      });
      setPending(null);
      const changed = r.effect.filter((e) => !e.locked && e.rows);
      setInfo(
        `Tranșa #${t.number} salvată.` +
          (changed.length
            ? " " +
              changed
                .map(
                  (e) =>
                    `Raportul nr. ${e.number}: ${e.rows} plăți recalculate.`,
                )
                .join(" ")
            : ""),
      );
      onChanged?.();
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const blur = (
    t: TrancheRow,
    k: "amount" | "rate" | "amount_mdl" | "date",
  ) => {
    const v = draft[t.id]?.[k];
    if (v === undefined) return;
    const field =
      k === "rate" ? "exchange_rate" : k === "date" ? "planned_date" : k;
    const now = k === "date" ? v || null : dec(v) || null;
    const was = k === "date" ? t.date : t[k];
    if (now === was || (now && was && Number(now) === Number(was))) {
      clear(t, k);
      return;
    }
    void propose(t, { [field]: now });
  };
  const askBnm = async (t: TrancheRow) => {
    const on = t.date ?? new Date().toISOString().slice(0, 10);
    const r = await api<{ rate: string | null; date: string | null }>(
      `${base}/grants/${grantId}/tranches/bnm?on=${on}`,
    );
    setBnm((b) => ({
      ...b,
      [t.id]: r.rate ? `${r.rate}|${r.date}` : "",
    }));
  };
  const add = async () => {
    setErr(null);
    try {
      await api(`${base}/grants/${grantId}/tranches`, {
        method: "POST",
        body: {
          amount: dec(nw.amount),
          planned_date: nw.date || null,
          ...(nw.mdl
            ? { amount_mdl: dec(nw.mdl) }
            : nw.rate
              ? { exchange_rate: dec(nw.rate) }
              : {}),
          received: nw.received,
        },
      });
      setAdding(false);
      setNw({ amount: "", date: "", rate: "", mdl: "", received: true });
      load();
      onChanged?.();
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  if (!list) return err ? <div className="msg error">{err}</div> : null;
  const keys = (
    t: TrancheRow,
    k: "amount" | "rate" | "amount_mdl" | "date",
  ) => ({
    onBlur: () => blur(t, k),
    onKeyDown: (e: React.KeyboardEvent<HTMLInputElement>) => {
      if (e.key === "Enter") (e.target as HTMLInputElement).blur();
      if (e.key === "Escape") clear(t, k);
    },
  });
  return (
    <div className={`tranche-rates${compact ? " compact" : ""}`}>
      {!compact && fx && (
        <p className="muted">
          Fiecare tranșă vine la cursul ei. Scrieți <b>cursul</b> sau{" "}
          <b>suma primită în lei</b> (din extras) — cealaltă se calculează.
          Plățile se acoperă din tranșe în ordine; pe o plată anume puteți alege
          tranșa în „Plățile”. Rapoartele în lucru se recalculează singure, cele
          trimise rămân cum au fost.
        </p>
      )}
      {err && <div className="msg error">{err}</div>}
      {info && <div className="msg ok">{info}</div>}
      <table className="grid edit tr-grid">
        <thead>
          <tr>
            <th>Tranșa</th>
            <th>Data</th>
            <th className="num">Suma, {currency}</th>
            {fx && <th className="num">Curs</th>}
            {fx && <th className="num">Primit, lei</th>}
            <th className="num">Raportat, lei</th>
            <th className="num">Rămas, lei</th>
            <th>Primită</th>
          </tr>
        </thead>
        <tbody>
          {list.map((t) => {
            const got = t.status === "received" || t.status === "recognized";
            const src = t.source ? SOURCE[t.source] : null;
            const hint = bnm[t.id];
            // ce se scrie acum: cealaltă valoare se vede calculată pe loc, înainte de salvare
            const amt = Number(dec(val(t, "amount"))) || 0;
            const dRate = draft[t.id]?.rate;
            const dMdl = draft[t.id]?.amount_mdl;
            const liveMdl =
              dRate !== undefined && Number(dec(dRate)) > 0
                ? Math.round(amt * Number(dec(dRate)) * 100) / 100
                : null;
            const liveRate =
              dMdl !== undefined && Number(dec(dMdl)) > 0 && amt
                ? Math.round((Number(dec(dMdl)) / amt) * 10000) / 10000
                : null;
            const mdlNow =
              liveMdl ??
              (dMdl !== undefined ? Number(dec(dMdl)) || null : null);
            const left =
              mdlNow != null
                ? mdlNow - Number(t.used_mdl ?? 0)
                : t.left_mdl != null
                  ? Number(t.left_mdl)
                  : null;
            return (
              <tr key={t.id} className={got ? "" : "muted-row"}>
                <td>
                  <b>#{t.number}</b>
                </td>
                <td>
                  <input
                    type="date"
                    value={draft[t.id]?.date ?? t.date ?? ""}
                    onChange={(e) => set(t, "date", e.target.value)}
                    {...keys(t, "date")}
                  />
                </td>
                <td className="num">
                  <input
                    className="short"
                    value={val(t, "amount")}
                    onChange={(e) => set(t, "amount", e.target.value)}
                    {...keys(t, "amount")}
                  />
                </td>
                {fx && (
                  <td className={`num${t.rate ? "" : " bad"}`}>
                    <div className="rate-cell">
                      <input
                        className="short"
                        value={
                          liveRate != null
                            ? shown(String(liveRate), 4)
                            : val(t, "rate")
                        }
                        placeholder="ex. 19,85"
                        title="Cursul la care a convertit banca tranșa"
                        onChange={(e) => set(t, "rate", e.target.value)}
                        {...keys(t, "rate")}
                      />
                      {src && (
                        <span
                          className={`chip ${src[1]}`}
                          title={
                            t.source === "extras"
                              ? "Calculat din suma în lei a încasării legate de tranșă"
                              : undefined
                          }
                        >
                          {src[0]}
                        </span>
                      )}
                      {!compact && (
                        <button
                          className="b link"
                          title="Cursul oficial BNM din program la data tranșei — doar ca sugestie"
                          onClick={() => void askBnm(t)}
                        >
                          BNM?
                        </button>
                      )}
                    </div>
                    {hint !== undefined && (
                      <div className="bnm-hint">
                        {hint ? (
                          <>
                            BNM {shown(hint.split("|")[0])} (
                            {day(hint.split("|")[1])}){" "}
                            <button
                              className="b link"
                              onClick={() => {
                                setBnm((b) => {
                                  const x = { ...b };
                                  delete x[t.id];
                                  return x;
                                });
                                void propose(t, {
                                  exchange_rate: hint.split("|")[0],
                                });
                              }}
                            >
                              folosește
                            </button>
                          </>
                        ) : (
                          "Nu e curs BNM în program la data aceasta"
                        )}
                      </div>
                    )}
                  </td>
                )}
                {fx && (
                  <td className="num">
                    <input
                      className="short"
                      value={
                        liveMdl != null
                          ? shown(String(liveMdl), 2)
                          : val(t, "amount_mdl")
                      }
                      title="Suma în lei din extras (după conversie)"
                      onChange={(e) => set(t, "amount_mdl", e.target.value)}
                      {...keys(t, "amount_mdl")}
                    />
                  </td>
                )}
                <td className="num">{money(t.used_mdl ?? "0")}</td>
                <td className={`num${left != null && left < 0 ? " neg" : ""}`}>
                  {left == null ? "—" : money(left)}
                </td>
                <td>
                  <input
                    type="checkbox"
                    checked={got}
                    disabled={t.status === "recognized"}
                    title={
                      t.status === "recognized"
                        ? "Recunoscută ca venit — se schimbă la Granturi"
                        : undefined
                    }
                    onChange={(e) =>
                      void propose(t, { received: e.target.checked })
                    }
                  />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {pending && (
        <div className="tr-confirm">
          <b>
            Tranșa #{pending.t.number}:{" "}
            {fx &&
              `curs ${shown(pending.preview.find((x) => x.id === pending.t.id)?.rate)}, `}
            {money(
              pending.preview.find((x) => x.id === pending.t.id)?.amount_mdl ??
                "0",
            )}{" "}
            lei
          </b>
          <ul>
            {effectText(pending.effect).map((x) => (
              <li key={x}>{x}</li>
            ))}
          </ul>
          <button
            className="b primary"
            onClick={() => void commit(pending.t, pending.body)}
          >
            ✓ Salvează și recalculează
          </button>
          <button
            className="b"
            onClick={() => {
              setDraft((d) => {
                const x = { ...d };
                delete x[pending.t.id];
                return x;
              });
              setPending(null);
            }}
          >
            Renunță
          </button>
        </div>
      )}
      {adding ? (
        <div className="tr-add">
          <input
            placeholder={`Suma, ${currency}`}
            value={nw.amount}
            onChange={(e) => setNw({ ...nw, amount: e.target.value })}
            autoFocus
          />
          <input
            type="date"
            value={nw.date}
            onChange={(e) => setNw({ ...nw, date: e.target.value })}
          />
          {fx && (
            <>
              <input
                placeholder="Curs"
                value={nw.rate}
                onChange={(e) =>
                  setNw({ ...nw, rate: e.target.value, mdl: "" })
                }
              />
              <span className="muted">sau</span>
              <input
                placeholder="Primit, lei"
                value={nw.mdl}
                onChange={(e) =>
                  setNw({ ...nw, mdl: e.target.value, rate: "" })
                }
              />
            </>
          )}
          <label>
            <input
              type="checkbox"
              checked={nw.received}
              onChange={(e) => setNw({ ...nw, received: e.target.checked })}
            />{" "}
            primită
          </label>
          <button
            className="b primary"
            disabled={!Number(dec(nw.amount))}
            onClick={() => void add()}
          >
            Adaugă
          </button>
          <button className="b" onClick={() => setAdding(false)}>
            Renunță
          </button>
        </div>
      ) : (
        <button className="b" onClick={() => setAdding(true)}>
          ＋ Tranșă
        </button>
      )}
    </div>
  );
}

/** Tranșele pe scurt, în antetul raportului: „#1 · 20,50 · rămas 450 lei”; clic = tabelul tranșelor. */
export function TrancheChips({
  tranches,
  currency,
  onOpen,
}: {
  tranches: TrancheRow[];
  currency: string;
  onOpen: () => void;
}) {
  const fx = (currency || "MDL").toUpperCase() !== "MDL";
  if (!fx || !tranches.length) return null;
  return (
    <div
      className="tr-chips"
      title="Cursul fiecărei tranșe — clic pentru a-l schimba"
    >
      {tranches.map((t) => {
        const left = t.left_mdl != null ? Number(t.left_mdl) : null;
        return (
          <button
            key={t.id}
            className={`chip${t.rate ? "" : " red"}${t.status === "received" || t.status === "recognized" ? "" : " muted"}`}
            onClick={onOpen}
          >
            #{t.number} · {t.rate ? shown(t.rate) : "fără curs"}
            {left != null && ` · rămas ${money(left)} lei`}
          </button>
        );
      })}
      <button className="b link" onClick={onOpen}>
        ✎ cursul
      </button>
    </div>
  );
}
