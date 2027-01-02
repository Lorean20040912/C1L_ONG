import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api } from "../../api/client";
import {
  GROUPS,
  LinesReview,
  useIntakeGroup,
  type Group,
  type Plan,
  type PlanLine,
} from "../../components/LinesReview";
import { day, money } from "../../lib/format";
import { useShell } from "../../shell/tabs";
import { EfacturaApiPanel } from "../import/EfacturaApiPanel";

export const PORTAL = "https://efactura.sfs.md";

export interface RemoteRow {
  seria: string;
  number: string;
  full: string;
  status: number | null;
  status_label: string;
  date: string | null;
  supplier_name: string | null;
  supplier_idno: string | null;
  buyer_name: string | null;
  buyer_idno: string | null;
  net: string | null;
  vat: string | null;
  total: string | null;
  rows: {
    name: string;
    unit: string | null;
    quantity: string | null;
    unit_price: string | null;
    vat_rate: string | null;
    net: string;
    vat: string;
    total: string;
  }[];
  cancelled: boolean;
  imported: boolean;
  other_company: string | null;
  error: string | null;
  /** felul rândurilor propus de program (facturi primite, încă nepreluate) */
  plan?: PlanLine[];
  unsure?: number;
}
export interface RemoteOut {
  rows: RemoteRow[];
  warning: string | null;
  org_idno: string | null;
  org_name: string;
  truncated: boolean;
  other_idno: string | null;
  /** lista goală: cererea și răspunsul brut al căutării (fără parolă) */
  diagnostic?: {
    operation: string;
    url: string;
    http_status: number;
    request: string;
    response: string;
    attempts?: {
      status: number;
      status_label: string;
      dated: boolean;
      count: number;
      error: string | null;
    }[];
  } | null;
  /** o parte din căutări a dat eroare: lista poate fi incompletă */
  incomplete?: string | null;
}

export function isoDay(d: Date): string {
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 10);
}
export function monthsAgo(n: number): string {
  const d = new Date();
  d.setMonth(d.getMonth() - n);
  return isoDay(d);
}
export const canTake = (r: RemoteRow) =>
  !r.imported && !r.cancelled && !r.other_company && !r.error;

/** Facturile din e-Factura (primite sau emise) pe perioada aleasă, cu previzualizare și preluarea celor bifate. */
export function EfacturaModal({
  side,
  onClose,
  onImported,
}: {
  side: "purchase" | "sales";
  onClose: () => void;
  onImported: () => void;
}) {
  const { orgId } = useShell();
  const base = `/organizations/${orgId}/efactura`;
  const role = side === "purchase" ? "buyer" : "supplier";
  const [configured, setConfigured] = useState<boolean | null>(null);
  const [settings, setSettings] = useState(false);
  const [from, setFrom] = useState(monthsAgo(12));
  const [to, setTo] = useState(isoDay(new Date()));
  const [out, setOut] = useState<RemoteOut | null>(null);
  const [view, setView] = useState<RemoteRow | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  // gruparea pentru toate facturile și alegerile pe factură (felul rândurilor, altă grupare)
  const [group, setGroupAll] = useIntakeGroup(orgId);
  const [choices, setChoices] = useState<
    Record<string, { group?: Group; kinds: Record<string, string> }>
  >({});
  const [plan, setPlan] = useState<Plan | null>(null);
  const [filter, setFilter] = useState<"all" | "new" | "check">("all");
  const review = side === "purchase";
  const viewGroup = view ? (choices[view.full]?.group ?? group) : group;
  const viewKinds = view ? choices[view.full]?.kinds : undefined;
  useEffect(() => {
    setPlan(null);
    if (!review || !view || !view.rows.length || view.imported) return;
    let live = true;
    api<Plan>(`/organizations/${orgId}/invoice-plan`, {
      method: "POST",
      body: {
        rows: view.rows,
        kinds: viewKinds ?? {},
        doc_date: view.date,
        group: viewGroup,
      },
    })
      .then((p) => live && setPlan(p))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [orgId, review, view, viewGroup, viewKinds]);
  const setKinds = (idx: number[], kind: string | null) => {
    if (!view) return;
    setChoices((c) => {
      const cur = c[view.full] ?? { kinds: {} };
      const kinds = { ...cur.kinds };
      idx.forEach((i) => {
        if (kind) kinds[String(i)] = kind;
        else delete kinds[String(i)];
      });
      return { ...c, [view.full]: { ...cur, kinds } };
    });
  };
  const setViewGroup = (g: Group) =>
    view &&
    setChoices((c) => ({
      ...c,
      [view.full]: { ...(c[view.full] ?? { kinds: {} }), group: g },
    }));
  // rândurile nesigure care nu au fost încă alese de contabil
  const leftToCheck = (r: RemoteRow) =>
    (r.plan ?? []).filter(
      (l) =>
        l.confidence !== "high" && !choices[r.full]?.kinds[String(l.index)],
    ).length;
  const needsCheck = (r: RemoteRow) => canTake(r) && leftToCheck(r) > 0;

  useEffect(() => {
    api<{ configured: boolean }>(`${base}/api-settings`)
      .then((s) => setConfigured(s.configured))
      .catch(() => setConfigured(false));
  }, [base]);

  const search = useCallback(async () => {
    setBusy(true);
    setMsg(null);
    setOut(null);
    setView(null);
    try {
      const r = await api<RemoteOut>(`${base}/remote`, {
        method: "POST",
        body: { role, date_from: from, date_to: to },
      });
      setOut(r);
      setPicked(new Set(r.rows.filter(canTake).map((x) => x.full)));
      if (r.rows.length) setView(r.rows[0]);
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  }, [base, role, from, to]);
  useEffect(() => {
    if (configured) void search();
    // la deschidere, o singură căutare pe ultimele 12 luni
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [configured]);

  async function take() {
    if (!out) return;
    const items = out.rows
      .filter((r) => picked.has(r.full) && canTake(r))
      .map((r) => `${r.seria}|${r.number}`);
    setBusy(true);
    setMsg(null);
    try {
      const r = await api<{
        imported: number;
        skipped: number;
        errors: string[];
      }>(`${base}/remote/import`, {
        method: "POST",
        body: {
          role,
          date_from: from,
          date_to: to,
          items,
          group,
          // aceeași cheie ca „items”: seria|număr
          choices: Object.fromEntries(
            out.rows
              .filter(
                (x) =>
                  choices[x.full] && items.includes(`${x.seria}|${x.number}`),
              )
              .map((x) => [`${x.seria}|${x.number}`, choices[x.full]]),
          ),
        },
      });
      setMsg({
        ok: !r.errors.length,
        text:
          `${r.imported} facturi preluate` +
          (r.skipped ? `, ${r.skipped} erau deja` : "") +
          (r.errors.length ? `. Probleme: ${r.errors.join("; ")}` : "."),
      });
      onImported();
      const again = await api<RemoteOut>(`${base}/remote`, {
        method: "POST",
        body: { role, date_from: from, date_to: to },
      });
      setOut(again);
      setPicked(new Set());
      // alegerile rămân doar pentru facturile care n-au intrat (eroare)
      setChoices((c) =>
        Object.fromEntries(
          Object.entries(c).filter(([full]) =>
            again.rows.some((x) => x.full === full && canTake(x)),
          ),
        ),
      );
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  }

  async function act(r: RemoteRow, action: "accept" | "reject" | "cancel") {
    const what = {
      accept: "Acceptați",
      reject: "Refuzați",
      cancel: "Anulați",
    }[action];
    let comment: string | null = null;
    if (action !== "accept") {
      comment = window.prompt(
        `${what} factura ${r.full} în e-Factura. Motivul (se trimite în e-Factura):`,
      );
      if (!comment?.trim()) return;
    } else if (
      !window.confirm(
        `Acceptați factura ${r.full} în e-Factura? Semnarea se face apoi în portal.`,
      )
    )
      return;
    setBusy(true);
    setMsg(null);
    try {
      const res = await api<{ ok: number; errors: string[] }>(
        `${base}/remote/action`,
        {
          method: "POST",
          body: { action, items: [`${r.seria}|${r.number}`], comment },
        },
      );
      setMsg({
        ok: !res.errors.length,
        text: res.errors.length
          ? `e-Factura a refuzat: ${res.errors.join("; ")}`
          : `Factura ${r.full}: ${{ accept: "acceptată", reject: "refuzată", cancel: "anulată" }[action]} în e-Factura.`,
      });
      await search();
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const fresh = out?.rows.filter(canTake) ?? [];
  const shown = (out?.rows ?? []).filter((r) =>
    filter === "new" ? canTake(r) : filter === "check" ? needsCheck(r) : true,
  );
  const toCheck = out?.rows.filter(needsCheck).length ?? 0;
  const keys = (e: React.KeyboardEvent) => {
    if (!view || (e.key !== "ArrowDown" && e.key !== "ArrowUp")) return;
    const i = shown.findIndex((r) => r.full === view.full);
    const next = shown[i + (e.key === "ArrowDown" ? 1 : -1)];
    if (next) {
      e.preventDefault();
      setView(next);
    }
  };
  const partner = (r: RemoteRow) =>
    side === "purchase" ? r.supplier_name : r.buyer_name;

  return (
    <div className="modal-back" onClick={onClose}>
      <div
        className="modal wide hub-modal"
        role="dialog"
        aria-label="e-Factura"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="modal-head">
          <h2>
            🧾 e-Factura —{" "}
            {side === "purchase" ? "facturi primite" : "facturi emise"}
          </h2>
          <a className="b" href={PORTAL} target="_blank" rel="noreferrer">
            Deschide portalul e-Factura (semnare) ↗
          </a>
          <button className="b" onClick={onClose} aria-label="Închide">
            ✕
          </button>
        </header>
        {configured === null && <div className="muted pad">Se verifică…</div>}
        {(configured === false || settings) && (
          <div className="pad">
            {configured === false && (
              <p className="big-note">
                Ca programul să vadă facturile din e-Factura, introduceți o
                singură dată utilizatorul API (îl creați în portal: Setări →
                Utilizatori companie → Utilizator API).
              </p>
            )}
            <EfacturaApiPanel
              onSaved={() => {
                setConfigured(true);
                setSettings(false);
              }}
              onSynced={() => {
                setConfigured(true);
                setSettings(false);
                void search();
              }}
            />
            {configured && (
              <button className="b" onClick={() => setSettings(false)}>
                ← Înapoi la facturi
              </button>
            )}
          </div>
        )}
        {configured && !settings && (
          <>
            <div className="bar pad-x">
              <label>
                De la{" "}
                <input
                  type="date"
                  value={from}
                  onChange={(e) => setFrom(e.target.value)}
                />
              </label>
              <label>
                până la{" "}
                <input
                  type="date"
                  value={to}
                  onChange={(e) => setTo(e.target.value)}
                />
              </label>
              <button className="b primary" disabled={busy} onClick={search}>
                🔍 Caută în e-Factura
              </button>
              <span className="grow" />
              <button className="b" onClick={() => setSettings(true)}>
                ⚙ Setările legăturii
              </button>
            </div>
            {busy && !out && (
              <div className="muted pad">
                Se citesc facturile din e-Factura… (poate dura un minut)
              </div>
            )}
            {out?.warning && (
              <div className="msg error big-note">
                ⚠ {out.warning}{" "}
                {out.other_idno && (
                  <a
                    className="b primary"
                    href={`/?new_idno=${out.other_idno}`}
                  >
                    Creează baza firmei {out.other_idno}
                  </a>
                )}
              </div>
            )}
            {out?.incomplete && (
              <div className="msg info">⚠ {out.incomplete}</div>
            )}
            {out?.truncated && (
              <div className="msg info">
                Sunt prea multe facturi pe perioadă: se arată primele 300.
                Alegeți o perioadă mai scurtă.
              </div>
            )}
            {out && out.rows.length > 0 && (
              <div className="bar pad-x ef-filter">
                <div className="seg" role="group" aria-label="Filtru">
                  <button
                    className={filter === "all" ? "on" : ""}
                    onClick={() => setFilter("all")}
                  >
                    Toate ({out.rows.length})
                  </button>
                  <button
                    className={filter === "new" ? "on" : ""}
                    onClick={() => setFilter("new")}
                  >
                    Noi ({fresh.length})
                  </button>
                  {review && (
                    <button
                      className={filter === "check" ? "on" : ""}
                      onClick={() => setFilter("check")}
                    >
                      ⚠ De verificat ({toCheck})
                    </button>
                  )}
                </div>
                <span className="muted small">
                  ↑↓ — factura următoare; clic pe rând — previzualizare
                </span>
              </div>
            )}
            {out && (
              <div className="drive-split">
                <div className="drive-list" tabIndex={0} onKeyDown={keys}>
                  <table className="grid">
                    <thead>
                      <tr>
                        <th />
                        <th>Data</th>
                        <th>Nr.</th>
                        <th>
                          {side === "purchase" ? "Furnizorul" : "Cumpărătorul"}
                        </th>
                        <th className="num">Suma</th>
                        <th>În program</th>
                      </tr>
                    </thead>
                    <tbody>
                      {shown.map((r) => (
                        <tr
                          key={r.full}
                          className={view?.full === r.full ? "sel" : ""}
                          onClick={() => setView(r)}
                        >
                          <td>
                            <input
                              type="checkbox"
                              aria-label={`Alege ${r.full}`}
                              disabled={!canTake(r)}
                              checked={picked.has(r.full) && canTake(r)}
                              onClick={(e) => e.stopPropagation()}
                              onChange={() =>
                                setPicked((p) => {
                                  const n = new Set(p);
                                  if (n.has(r.full)) n.delete(r.full);
                                  else n.add(r.full);
                                  return n;
                                })
                              }
                            />
                          </td>
                          <td>{day(r.date)}</td>
                          <td>{r.full}</td>
                          <td>
                            {partner(r)}
                            {review && canTake(r) && (
                              <div
                                className={`ef-kind${needsCheck(r) ? " bad" : ""}`}
                              >
                                {needsCheck(r)
                                  ? `⚠ ${leftToCheck(r)} de verificat`
                                  : choices[r.full]
                                    ? "✓ verificat de dvs."
                                    : r.plan
                                      ? [...new Set(r.plan.map((x) => x.kind))]
                                          .map(
                                            (k) =>
                                              ({
                                                goods: "mărfuri",
                                                material: "materiale",
                                                low_value_item: "OMVSD",
                                                fixed_asset: "MF",
                                                service: "servicii",
                                              })[k] ?? k,
                                          )
                                          .join(", ")
                                      : ""}
                              </div>
                            )}
                          </td>
                          <td className="num">{money(r.total)}</td>
                          <td>
                            {r.imported ? (
                              <span className="tag ok">✓ este</span>
                            ) : r.cancelled ? (
                              <span className="tag">anulată</span>
                            ) : r.other_company ? (
                              <span className="tag bad">altă firmă</span>
                            ) : r.error ? (
                              <span className="tag bad" title={r.error}>
                                eroare
                              </span>
                            ) : (
                              <span className="tag new">nouă</span>
                            )}
                          </td>
                        </tr>
                      ))}
                      {!out.rows.length && (
                        <tr>
                          <td colSpan={6} className="muted">
                            În e-Factura nu sunt facturi pe această perioadă.
                            Alegeți altă perioadă (de ex. de la 1 ianuarie a
                            anului trecut).
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
                <div className="drive-view ef-view">
                  {view ? (
                    <>
                      <div className="ef-actions">
                        {side === "purchase" &&
                          (view.status === 1 || view.status === 7) && (
                            <>
                              <button
                                className="b"
                                disabled={busy}
                                onClick={() => void act(view, "accept")}
                              >
                                ✓ Acceptă
                              </button>
                              <button
                                className="b"
                                disabled={busy}
                                onClick={() => void act(view, "reject")}
                              >
                                ✗ Refuză…
                              </button>
                            </>
                          )}
                        {side === "sales" &&
                          view.status !== 5 &&
                          view.status !== 2 && (
                            <button
                              className="b"
                              disabled={busy}
                              onClick={() => void act(view, "cancel")}
                            >
                              Anulează în e-Factura…
                            </button>
                          )}
                        <span className="muted">
                          Statut: {view.status_label}
                        </span>
                      </div>
                      <RemotePreview
                        r={view}
                        lines={
                          review && canTake(view) && view.rows.length ? (
                            <LinesReview
                              rows={view.rows}
                              plan={plan}
                              group={viewGroup}
                              onGroup={setViewGroup}
                              onKinds={setKinds}
                            />
                          ) : undefined
                        }
                      />
                      {view.error && out?.diagnostic && (
                        <div className="ef-diag">
                          <b>Conținutul facturii nu a venit din e-Factura.</b>
                          <p className="muted">
                            Copiați răspunsul și trimiteți-l programatorului —
                            parola nu e inclusă.
                          </p>
                          <button
                            className="b"
                            onClick={() =>
                              void navigator.clipboard?.writeText(
                                JSON.stringify(out.diagnostic, null, 2),
                              )
                            }
                          >
                            ⧉ Copiază cererea și răspunsul
                          </button>
                          <pre>
                            {`HTTP ${out.diagnostic.http_status} · ${out.diagnostic.operation}\n\n`}
                            {out.diagnostic.response.slice(0, 6000)}
                          </pre>
                        </div>
                      )}
                    </>
                  ) : out && !out.rows.length && out.diagnostic ? (
                    <div className="ef-diag">
                      <b>e-Factura a răspuns, dar fără facturi.</b>
                      <p className="muted">
                        Dacă în portal facturile se văd, copiați răspunsul de
                        mai jos și trimiteți-l programatorului — parola nu e
                        inclusă.
                      </p>
                      <button
                        className="b"
                        onClick={() =>
                          void navigator.clipboard?.writeText(
                            JSON.stringify(out.diagnostic, null, 2),
                          )
                        }
                      >
                        ⧉ Copiază cererea și răspunsul
                      </button>
                      {!!out.diagnostic.attempts?.length && (
                        <ul className="ef-tries">
                          {out.diagnostic.attempts.map((a) => (
                            <li key={`${a.status}-${a.dated}`}>
                              {a.status_label}:{" "}
                              {a.error ? (
                                <span className="neg">eroare — {a.error}</span>
                              ) : (
                                `${a.count} facturi`
                              )}
                            </li>
                          ))}
                        </ul>
                      )}
                      <pre>
                        {`HTTP ${out.diagnostic.http_status} · ${out.diagnostic.operation}\n\n`}
                        {out.diagnostic.response}
                      </pre>
                    </div>
                  ) : null}
                </div>
              </div>
            )}
            {msg && (
              <div className={`msg ${msg.ok ? "info" : "error"}`}>
                {msg.text}
              </div>
            )}
            <footer className="modal-foot">
              <span className="muted">
                {out
                  ? `${out.rows.length} în e-Factura, din care ${fresh.length} noi`
                  : ""}
              </span>
              <span className="grow" />
              {review && (
                <label
                  className="muted small"
                  title={GROUPS.find((g) => g.value === group)?.tip}
                >
                  Rândurile:{" "}
                  <select
                    value={group}
                    onChange={(e) => setGroupAll(e.target.value as Group)}
                  >
                    {GROUPS.map((g) => (
                      <option key={g.value} value={g.value}>
                        {g.label}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {review && toCheck > 0 && (
                <button
                  className="link small neg"
                  onClick={() => setFilter("check")}
                >
                  ⚠ {toCheck} facturi au rânduri de verificat
                </button>
              )}
              <button
                className="b primary big"
                disabled={busy || !fresh.some((r) => picked.has(r.full))}
                onClick={take}
              >
                Preia în program (
                {fresh.filter((r) => picked.has(r.full)).length}) →
              </button>
            </footer>
          </>
        )}
      </div>
    </div>
  );
}

/** Factura din e-Factura ca pe hârtie: părțile, rândurile, totalurile. */
export function RemotePreview({
  r,
  lines,
}: {
  r: RemoteRow;
  lines?: ReactNode;
}) {
  return (
    <div className="paper">
      <div className="paper-head">
        <div>
          <div className="muted small">Factura fiscală</div>
          <b className="big">{r.full}</b>
          <div>din {day(r.date)}</div>
        </div>
        <span className="tag">{r.status_label}</span>
      </div>
      <div className="paper-parts">
        <div>
          <div className="muted small">Furnizor</div>
          <b>{r.supplier_name}</b>
          <div className="muted small">IDNO {r.supplier_idno}</div>
        </div>
        <div>
          <div className="muted small">Cumpărător</div>
          <b>{r.buyer_name ?? "—"}</b>
          <div className="muted small">IDNO {r.buyer_idno}</div>
        </div>
      </div>
      {r.error && <div className="msg error">{r.error}</div>}
      {lines ?? (
        <table className="grid">
          <thead>
            <tr>
              <th>Denumirea</th>
              <th className="num">Cant.</th>
              <th className="num">Preț</th>
              <th className="num">TVA %</th>
              <th className="num">Total</th>
            </tr>
          </thead>
          <tbody>
            {r.rows.map((x, i) => (
              <tr key={i}>
                <td>
                  {x.name}{" "}
                  {x.unit ? <span className="muted">({x.unit})</span> : null}
                </td>
                <td className="num">{x.quantity}</td>
                <td className="num">{money(x.unit_price)}</td>
                <td className="num">{x.vat_rate}</td>
                <td className="num">{money(x.total)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr className="total-row">
              <td colSpan={4}>
                Fără TVA {money(r.net)} · TVA {money(r.vat)}
              </td>
              <td className="num">
                <b>{money(r.total)}</b>
              </td>
            </tr>
          </tfoot>
        </table>
      )}
    </div>
  );
}
