import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { api, openFile } from "../../api/client";
import { day, money, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, tabForLink, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";
import { FunderSelect, decimal } from "../ffx/common";
import { PostingView } from "../PostingView";
import { openMfDoc } from "./MfDocTab";
import type { AssetEvent } from "../../api/fix6";

type FfxDoc = {
  id: string;
  doc_number: string;
  doc_date: string;
  status: string;
  asset_name: string | null;
};

type Asset = {
  id: string;
  inventory_no: string;
  name: string;
  asset_kind: string | null;
  status: string | null;
  initial_cost: string;
  accumulated: string;
  book_value: string;
  location: string | null;
  commissioning_date: string | null;
  depreciation_method: string | null;
  depreciation_rate: string | null;
  useful_life_months: number | null;
  fund_managed: boolean | null;
  acceleration_factor: string | null;
  residual_value: string | null;
  total_output: string | null;
  output_unit: string | null;
  grant_id: string | null;
  funder_id: string | null;
  acquired_date: string | null;
  document_id: string | null;
  asset_code: string | null;
  tax_useful_life_months: number | null;
};
type CatalogGroup = {
  id: string;
  code: string;
  name: string;
  life_min_years: string | null;
  life_max_years: string | null;
  note: string | null;
};
type Doc = {
  id: string;
  kind: string;
  kind_label: string;
  number: string;
  doc_date: string;
  status: string;
  amount: string | null;
  note: string | null;
  document_id: string | null;
};

const STATUS: Record<string, string> = {
  suspended: "de dat în exploatare",
  in_use: "în exploatare",
  written_off: "casat",
  installed: "montat",
};
// SNC „Imobilizări necorporale și corporale”, pct. 22–25
const METHODS: Record<string, string> = {
  linear: "Metoda liniară",
  declining: "Metoda de diminuare a soldului",
  units: "Metoda unităților de producție",
};
const METHOD_HINT: Record<string, string> = {
  linear:
    "Suma lunară egală: (valoarea − valoarea reziduală) / durata în luni.",
  declining:
    "Norma liniară majorată cu coeficientul (cel mult de 2 ori): primul an față de costul de intrare, apoi față de valoarea contabilă de la începutul anului; în ultimul an se amortizează restul până la valoarea reziduală.",
  units:
    "Amortizarea lunii = (valoarea − valoarea reziduală) × volumul lunii / volumul total; volumul lunii se introduce la închiderea lunii.",
};

/** Mijloacele fixe într-o singură filă (ca în 1C): lista cu stările, fișa obiectului, actul de dare în exploatare cu
 *  toți parametrii amortizării, istoria documentelor cu Dt/Kt (corectabile de mână). */
export function FixedAssetsHub() {
  const { orgId, role, openTab } = useShell();
  const editable = can(role, POSTING_ROLES);
  const base = `/organizations/${orgId}`;
  const [kind, setKind] = useState("mf");
  const [state, setState] = useState("");
  const [q, setQ] = useState("");
  const [all, setAll] = useState<Asset[]>([]);
  const [sel, setSel] = useState<string | null>(null);
  const [docs, setDocs] = useState<Doc[]>([]);
  const [openDoc, setOpenDoc] = useState<string | null>(null);
  const [ngo, setNgo] = useState(false);
  const [showCatalog, setShowCatalog] = useState(false);
  const [groups, setGroups] = useState<CatalogGroup[]>([]);
  const { busy, error, info, run, setError } = useAction();
  const loadGroups = useCallback(
    () =>
      api<CatalogGroup[]>(`${base}/mf/catalog-groups`)
        .then(setGroups)
        .catch(() => setGroups([])),
    [base],
  );
  useEffect(() => {
    loadGroups();
  }, [loadGroups]);

  const load = useCallback(
    () =>
      api<Asset[]>(`${base}/mf/assets?kind=${kind}`)
        .then(setAll)
        .catch((e: Error) => setError(e.message)),
    [base, kind, setError],
  );
  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    api<{ entity_type: string }>(`${base}/info`)
      .then((i) => setNgo(String(i.entity_type).startsWith("ngo")))
      .catch(() => undefined);
  }, [base]);

  const row = all.find((a) => a.id === sel) ?? null;
  const loadDocs = useCallback(() => {
    if (!sel) return setDocs([]);
    api<Doc[]>(`${base}/mf/documents?asset_id=${sel}`)
      .then(setDocs)
      .catch(() => setDocs([]));
  }, [base, sel]);
  useEffect(loadDocs, [loadDocs]);

  const norm = (x: string) =>
    x
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase();
  const counts: Record<string, number> = {};
  for (const a of all)
    counts[a.status ?? ""] = (counts[a.status ?? ""] ?? 0) + 1;
  const assets = all.filter(
    (a) =>
      (!state || a.status === state) &&
      (!q.trim() ||
        norm(`${a.inventory_no} ${a.name} ${a.location ?? ""}`).includes(
          norm(q.trim()),
        )),
  );
  const total = (k: "initial_cost" | "accumulated" | "book_value") =>
    assets.reduce((t, a) => t + Number(a[k] || 0), 0);

  return (
    <div className="hub fa-hub">
      <div className="hub-head">
        <h1>Mijloace fixe</h1>
        <span className="muted">
          {assets.length} obiecte · valoarea de bilanț{" "}
          {money(String(total("book_value")))} lei
        </span>
        <span className="grow" />
        <button
          className="b"
          onClick={() => openTab(tabForLink("Facturi primite"))}
        >
          + Cumpărare (factură primită)
        </button>
        <button className="b" onClick={() => setShowCatalog((v) => !v)}>
          Catalogul grupelor
        </button>
        <button
          className="b"
          onClick={() => openTab(tabForLink("Închiderea lunii"))}
        >
          Amortizarea lunii → Închiderea lunii
        </button>
      </div>
      {showCatalog && (
        <CatalogPanel
          groups={groups}
          editable={editable}
          onChanged={loadGroups}
          onClose={() => setShowCatalog(false)}
        />
      )}
      <ReadOnlyNote
        show={!editable}
        what="operațiile le fac contabilul sau contabilul-șef"
      />
      <Messages error={error} info={info} />
      <div className="hub-filters">
        <div className="chips" aria-label="Tipul">
          {[
            ["mf", "Mijloace fixe"],
            ["anm", "Active nemateriale"],
          ].map(([k, t]) => (
            <button
              key={k}
              className={kind === k ? "on" : ""}
              onClick={() => {
                setKind(k);
                setState("");
                setSel(null);
              }}
            >
              {t}
            </button>
          ))}
        </div>
        <div className="chips small" aria-label="Starea">
          <button
            className={state === "" ? "on" : ""}
            onClick={() => setState("")}
          >
            Toate <b>{all.length}</b>
          </button>
          {["suspended", "in_use", "written_off"]
            .filter((k) => counts[k])
            .map((k) => (
              <button
                key={k}
                className={state === k ? "on" : ""}
                onClick={() => setState(k)}
              >
                {STATUS[k]} <b>{counts[k]}</b>
              </button>
            ))}
        </div>
        <span className="grow" />
        <input
          className="search"
          placeholder="🔍 Caută: nr. inventar, denumire, loc"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
      </div>
      <div className={`fa-split${row ? " open" : ""}`}>
        <table className="grid fa-list">
          <thead>
            <tr>
              <th>Nr. inv.</th>
              <th>Denumirea</th>
              <th>Starea</th>
              <th>În exploatare din</th>
              <th>Metoda</th>
              <th className="num">Durata</th>
              <th className="num">Valoarea inițială</th>
              <th className="num">Amortizare</th>
              <th className="num">Valoare de bilanț</th>
            </tr>
          </thead>
          <tbody>
            {assets.map((a) => (
              <tr
                key={a.id}
                className={a.id === sel ? "row-sel" : undefined}
                onClick={() => {
                  setSel(a.id === sel ? null : a.id);
                  setOpenDoc(null);
                }}
              >
                <td>{a.inventory_no}</td>
                <td>{a.name}</td>
                <td>
                  <span className={`st st-${a.status}`}>
                    {STATUS[a.status ?? ""] ?? a.status}
                  </span>
                </td>
                <td>
                  {a.commissioning_date ? day(a.commissioning_date) : "—"}
                </td>
                <td>
                  {a.status === "suspended"
                    ? "—"
                    : (METHODS[a.depreciation_method ?? "linear"] ??
                      a.depreciation_method)}
                </td>
                <td className="num">
                  {a.useful_life_months ? `${a.useful_life_months} luni` : "—"}
                </td>
                <td className="num">{money(a.initial_cost)}</td>
                <td className="num">{money(a.accumulated)}</td>
                <td className="num">
                  <b>{money(a.book_value)}</b>
                </td>
              </tr>
            ))}
            {assets.length === 0 && (
              <tr>
                <td colSpan={9} className="muted">
                  Nu sunt obiecte. Un mijloc fix intră din factura primită
                  (felul rândului „mijloc fix”): stă în 121 până îl dați în
                  exploatare aici.
                </td>
              </tr>
            )}
          </tbody>
          {assets.length > 0 && (
            <tfoot>
              <tr>
                <td>Total</td>
                <td />
                <td />
                <td />
                <td />
                <td />
                <td className="num">{money(String(total("initial_cost")))}</td>
                <td className="num">{money(String(total("accumulated")))}</td>
                <td className="num">{money(String(total("book_value")))}</td>
              </tr>
            </tfoot>
          )}
        </table>
        {row && (
          <aside className="fa-card">
            <div className="fa-card-head">
              <div>
                <h2>
                  {row.inventory_no} · {row.name}
                </h2>
                <span className={`st st-${row.status}`}>
                  {STATUS[row.status ?? ""] ?? row.status}
                </span>
              </div>
              <button
                className="b small"
                onClick={() => setSel(null)}
                title="Închide fișa"
              >
                ×
              </button>
            </div>
            <dl className="fa-facts">
              <dt>Valoarea inițială</dt>
              <dd>{money(row.initial_cost)}</dd>
              <dt>Amortizarea acumulată</dt>
              <dd>{money(row.accumulated)}</dd>
              <dt>Valoarea de bilanț</dt>
              <dd>
                <b>{money(row.book_value)}</b>
              </dd>
              {row.status !== "suspended" && (
                <>
                  <dt>Metoda</dt>
                  <dd>
                    {METHODS[row.depreciation_method ?? "linear"] ??
                      row.depreciation_method}
                    {row.depreciation_method === "declining" &&
                    row.acceleration_factor
                      ? ` (coeficient ${row.acceleration_factor})`
                      : ""}
                  </dd>
                  <dt>Durata de utilizare</dt>
                  <dd>
                    {row.useful_life_months
                      ? `${row.useful_life_months} luni (${(row.useful_life_months / 12).toLocaleString("ro-MD", { maximumFractionDigits: 1 })} ani)`
                      : "—"}
                  </dd>
                  {row.tax_useful_life_months && (
                    <>
                      <dt>Durata fiscală</dt>
                      <dd>{row.tax_useful_life_months} luni</dd>
                    </>
                  )}
                  {row.asset_code && (
                    <>
                      <dt>Grupa din catalog</dt>
                      <dd>{row.asset_code}</dd>
                    </>
                  )}
                  <dt>Valoarea reziduală</dt>
                  <dd>{money(row.residual_value ?? "0")}</dd>
                  <dt>În exploatare din</dt>
                  <dd>
                    {row.commissioning_date ? day(row.commissioning_date) : "—"}
                  </dd>
                </>
              )}
            </dl>
            <div className="bar">
              {row.document_id && (
                <button
                  className="b"
                  onClick={() => setOpenDoc(openDoc === "inv" ? null : "inv")}
                  title="Factura de intrare: Dt 121 — Kt 521"
                >
                  Factura de intrare (Dt/Kt)
                </button>
              )}
              <button
                className="b"
                onClick={() =>
                  run(() => openFile(`${base}/mf/assets/${row.id}/print`))
                }
              >
                🖨 Fișa MF
              </button>
              {editable && row.status === "in_use" && (
                <button
                  className="b"
                  onClick={() =>
                    openTab({
                      id: "writeoff",
                      title: "Casare",
                      kind: "writeoff",
                      params: { assetId: row.id },
                    })
                  }
                >
                  🗑 Casare
                </button>
              )}
              {editable && row.status === "in_use" && (
                <button
                  className="b"
                  onClick={() => openTab(tabForLink("Documente MF și ANM"))}
                >
                  Mutare / modernizare / vânzare
                </button>
              )}
            </div>
            {openDoc === "inv" && row.document_id && (
              <PostingView
                route="invoices"
                documentId={row.document_id}
                title=""
                compact
              />
            )}
            {editable && row.status === "suspended" && (
              <CommissionForm
                asset={row}
                ngo={ngo}
                groups={groups}
                onCatalog={() => setShowCatalog(true)}
                busy={busy}
                onDone={(msg) =>
                  run(async () => {
                    await load();
                    loadDocs();
                    return msg;
                  })
                }
                onError={setError}
              />
            )}
            <h3>Documentele obiectului</h3>
            <table className="grid">
              <thead>
                <tr>
                  <th>Data</th>
                  <th>Documentul</th>
                  <th className="num">Suma</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {docs.map((d) => (
                  <Fragment key={d.id}>
                    <tr
                      className={d.status === "cancelled" ? "muted" : undefined}
                    >
                      <td>{day(d.doc_date)}</td>
                      <td>
                        {d.kind_label} nr. {d.number}
                        {d.status === "cancelled" && " (anulat)"}
                      </td>
                      <td className="num">{money(d.amount)}</td>
                      <td>
                        {d.document_id && (
                          <button
                            className="b small"
                            onClick={() =>
                              setOpenDoc(openDoc === d.id ? null : d.id)
                            }
                          >
                            {openDoc === d.id ? "Închide" : "Dt/Kt"}
                          </button>
                        )}{" "}
                        <button
                          className="b small"
                          title="Deschide documentul în fila lui"
                          onClick={() => openMfDoc(openTab, d)}
                        >
                          Deschide
                        </button>
                      </td>
                    </tr>
                    {openDoc === d.id && d.document_id && (
                      <tr>
                        <td colSpan={4}>
                          <PostingView
                            route="documents"
                            documentId={d.document_id}
                            title=""
                            compact
                          />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
                {docs.length === 0 && (
                  <tr>
                    <td colSpan={4} className="muted">
                      {row.status === "suspended"
                        ? "Încă nu are documente: dați-l în exploatare cu actul de mai sus."
                        : "Nu sunt documente."}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </aside>
        )}
      </div>
      <OldCommissionings />
    </div>
  );
}

/** Punerile în funcțiune făcute înainte de documentele MF (evenimente vechi și acte „AE”): se văd și se pot anula. */
function OldCommissionings() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}`;
  const editable = can(role, POSTING_ROLES);
  const [events, setEvents] = useState<AssetEvent[]>([]);
  const [acts, setActs] = useState<FfxDoc[]>([]);
  const { error, info, run, setError } = useAction();
  const load = useCallback(() => {
    Promise.all([
      api<AssetEvent[]>(`${base}/fixed-asset-events?kind=commissioning`),
      api<FfxDoc[]>(`${base}/ffx/documents?kind=commissioning_act`),
    ])
      .then(([e, a]) => {
        setEvents(e);
        setActs(a);
      })
      .catch((e: Error) => setError(e.message));
  }, [base, setError]);
  useEffect(load, [load]);
  if (events.length + acts.length === 0) return null;
  const cancel = (path: string, label: string) =>
    run(async () => {
      await api(path, { method: "POST" });
      load();
      return `${label} a fost anulat(ă).`;
    });
  return (
    <details className="add" style={{ marginTop: 12 }}>
      <summary>
        Puneri în funcțiune mai vechi ({events.length + acts.length})
      </summary>
      <Messages error={error} info={info} />
      <table className="grid">
        <thead>
          <tr>
            <th>Data</th>
            <th>Document</th>
            <th>Mijlocul fix</th>
            <th>Starea</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {events.map((e) => (
            <tr key={e.id}>
              <td>{day(e.event_date)}</td>
              <td>punere în funcțiune</td>
              <td>
                {e.inventory_no} {e.asset_name}
              </td>
              <td>{e.status === "posted" ? "înregistrat" : "anulat"}</td>
              <td>
                {editable && e.status === "posted" && (
                  <button
                    className="b"
                    onClick={() =>
                      cancel(
                        `${base}/fixed-asset-events/${e.id}/cancel-commissioning`,
                        `Punerea în funcțiune ${e.inventory_no}`,
                      )
                    }
                  >
                    Anulează
                  </button>
                )}
              </td>
            </tr>
          ))}
          {acts.map((d) => (
            <tr key={d.id}>
              <td>{day(d.doc_date)}</td>
              <td>act AE {d.doc_number}</td>
              <td>{d.asset_name}</td>
              <td>{d.status === "posted" ? "înregistrat" : "anulat"}</td>
              <td>
                {editable && d.status === "posted" && (
                  <button
                    className="b"
                    onClick={() =>
                      cancel(
                        `${base}/ffx/documents/${d.id}/cancel`,
                        `Actul ${d.doc_number}`,
                      )
                    }
                  >
                    Anulează
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

/** Actul de dare în exploatare (Dt 123 — Kt 121): toți parametrii amortizării se stabilesc aici, o singură dată. */
function CommissionForm({
  asset,
  ngo,
  busy,
  groups,
  onCatalog,
  onDone,
  onError,
}: {
  asset: Asset;
  groups: CatalogGroup[];
  onCatalog: () => void;
  ngo: boolean;
  busy: boolean;
  onDone: (msg: string) => void;
  onError: (msg: string) => void;
}) {
  const { orgId } = useShell();
  const [date, setDate] = useState(today());
  const [years, setYears] = useState("");
  const [months, setMonths] = useState(
    asset.useful_life_months ? String(asset.useful_life_months) : "",
  );
  const [method, setMethod] = useState(asset.depreciation_method || "linear");
  const [factor, setFactor] = useState(asset.acceleration_factor ?? "2");
  const [residual, setResidual] = useState(asset.residual_value ?? "0");
  const [output, setOutput] = useState(asset.total_output ?? "");
  const [unit, setUnit] = useState(asset.output_unit ?? "");
  const [funder, setFunder] = useState(asset.funder_id ?? "");
  const [grant, setGrant] = useState(asset.grant_id ?? "");
  const [source, setSource] = useState("537");
  const [group, setGroup] = useState(asset.asset_code ?? "");
  const [taxMonths, setTaxMonths] = useState(
    asset.tax_useful_life_months ? String(asset.tax_useful_life_months) : "",
  );
  const [grants, setGrants] = useState<
    { id: string; code: string; title: string; is_closed: boolean | null }[]
  >([]);
  useEffect(() => {
    api<
      { id: string; code: string; title: string; is_closed: boolean | null }[]
    >(`/organizations/${orgId}/grants`)
      .then((g) =>
        setGrants(g.filter((x) => !x.is_closed || x.id === asset.grant_id)),
      )
      .catch(() => setGrants([]));
  }, [orgId, asset.grant_id]);
  const chosenGroup = groups.find((g) => g.code === group);
  const [below, setBelow] = useState(false);
  const [needBelow, setNeedBelow] = useState(false);
  const [saving, setSaving] = useState(false);

  const life = Number(months) || 0;
  const cost = Number(asset.initial_cost);
  const res = Number(decimal(residual)) || 0;
  const k = Number(decimal(factor)) || 0;
  const rate = life ? 1200 / life : 0; // norma anuală liniară, %
  const preview = useMemo(() => {
    if (!life) return null;
    if (method === "linear") return { rate, monthly: (cost - res) / life };
    if (method === "declining")
      return { rate: rate * k, monthly: (cost * rate * k) / 100 / 12 };
    return { rate: 0, monthly: null };
  }, [life, method, cost, res, rate, k]);

  const submit = async () => {
    setSaving(true);
    try {
      if (!life && method !== "units")
        throw new Error("Indicați durata de utilizare");
      if (chosenGroup && life && method !== "units") {
        const y = life / 12;
        const lo = Number(chosenGroup.life_min_years) || 0;
        const hi = Number(chosenGroup.life_max_years) || 0;
        if ((lo && y < lo) || (hi && y > hi)) {
          if (
            !window.confirm(
              `Durata de ${y.toFixed(1)} ani iese din intervalul grupei ${chosenGroup.code} (${lo || "—"}–${hi || "—"} ani). Continuați (de exemplu, după documentația producătorului)?`,
            )
          )
            throw new Error("Corectați durata de utilizare");
        }
      }
      if (method === "declining" && !(k >= 1 && k <= 2))
        throw new Error(
          "Coeficientul de majorare: de la 1 la 2 (SNC, pct. 25)",
        );
      if (method === "units" && !(Number(decimal(output)) > 0))
        throw new Error(
          "Indicați volumul total de producție pe durata de utilizare",
        );
      if (res < 0 || res >= cost)
        throw new Error(
          "Valoarea reziduală: de la 0 până sub valoarea inițială",
        );
      const card: Record<string, unknown> = {
        depreciation_method: method,
        useful_life_months: life || null,
        depreciation_rate: life
          ? Number((method === "declining" ? rate * k : rate).toFixed(4))
          : null,
        asset_code: group || null,
        tax_useful_life_months: Number(taxMonths) || null,
        grant_id: grant || null,
        residual_value: decimal(residual) || "0",
        acceleration_factor: method === "declining" ? decimal(factor) : null,
        total_output: method === "units" ? decimal(output) : null,
        output_unit: method === "units" ? unit || null : null,
      };
      await api(`/organizations/${orgId}/mf/acceptances`, {
        method: "POST",
        body: {
          asset_id: asset.id,
          act_date: date,
          card,
          funder_id: funder || null,
          source_account: funder ? source : null,
          below_threshold_ok: below,
        },
      });
      onDone(
        `${asset.inventory_no} a fost dat în exploatare (Dt 123 — Kt 121${funder ? `; fond: Dt ${source} — Kt 341` : ""}).`,
      );
    } catch (e) {
      const msg = (e as Error).message;
      if (/prag/i.test(msg)) setNeedBelow(true);
      onError(msg);
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="fa-commission">
      <h3>Act de dare în exploatare</h3>
      <p className="muted small">
        Mijlocul fix stă acum în 121 (investiții). Actul îl trece în 123 (Dt 123
        — Kt 121), cu subconto pe obiect; amortizarea începe din luna următoare
        și se calculează la închiderea lunii.
      </p>
      <div className="form">
        <label htmlFor="c-date">Data dării în exploatare</label>
        <input
          id="c-date"
          type="date"
          value={date}
          max={today()}
          onChange={(e) => setDate(e.target.value)}
        />
        <label htmlFor="c-method">Metoda de amortizare</label>
        <select
          id="c-method"
          value={method}
          onChange={(e) => setMethod(e.target.value)}
        >
          {Object.entries(METHODS).map(([v, t]) => (
            <option key={v} value={v}>
              {t}
            </option>
          ))}
        </select>
        <span />
        <span className="muted small">{METHOD_HINT[method]}</span>
        <label htmlFor="c-group">Grupa din catalog</label>
        <span className="inline">
          <select
            id="c-group"
            value={group}
            onChange={(e) => {
              setGroup(e.target.value);
              const g = groups.find((x) => x.code === e.target.value);
              const lo = Number(g?.life_min_years) || 0;
              if (g && lo && !months) {
                setMonths(String(Math.round(lo * 12)));
                setYears(String(lo));
              }
            }}
          >
            <option value="">— fără grupă —</option>
            {groups.map((g) => (
              <option key={g.id} value={g.code}>
                {g.code} · {g.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="b small"
            onClick={onCatalog}
            title="Completați grupele după textul oficial al catalogului în vigoare"
          >
            Catalog…
          </button>
        </span>
        {chosenGroup && (
          <>
            <span />
            <span className="muted small">
              Durata pentru grupă: {chosenGroup.life_min_years ?? "—"}–
              {chosenGroup.life_max_years ?? "—"} ani
            </span>
          </>
        )}
        {method !== "units" && (
          <>
            <label htmlFor="c-years">Durata de utilizare</label>
            <span className="inline">
              <input
                id="c-years"
                className="num short"
                inputMode="decimal"
                placeholder="ani"
                value={years}
                onChange={(e) => {
                  setYears(e.target.value);
                  const y = Number(decimal(e.target.value));
                  if (y > 0) setMonths(String(Math.round(y * 12)));
                }}
              />{" "}
              ani ={" "}
              <input
                id="c-months"
                aria-label="Durata în luni"
                className="num short"
                inputMode="numeric"
                value={months}
                onChange={(e) => {
                  setMonths(e.target.value.replace(/\D/g, ""));
                  setYears("");
                }}
              />{" "}
              luni
            </span>
            <label htmlFor="c-tax">Durata în scopuri fiscale</label>
            <span className="inline">
              <input
                id="c-tax"
                className="num short"
                inputMode="numeric"
                placeholder={months || "luni"}
                value={taxMonths}
                onChange={(e) =>
                  setTaxMonths(e.target.value.replace(/\D/g, ""))
                }
              />{" "}
              luni{" "}
              <span className="muted small">
                (goală = aceeași ca în contabilitate)
              </span>
            </span>
          </>
        )}
        {method === "declining" && (
          <>
            <label htmlFor="c-factor">Coeficientul de majorare a normei</label>
            <input
              id="c-factor"
              className="num short"
              inputMode="decimal"
              value={factor}
              onChange={(e) => setFactor(e.target.value)}
              title="Cel mult 2 (SNC „Imobilizări necorporale și corporale”, pct. 25)"
            />
          </>
        )}
        {method === "units" && (
          <>
            <label htmlFor="c-output">
              Volumul total pe durata de utilizare
            </label>
            <span className="inline">
              <input
                id="c-output"
                className="num"
                inputMode="decimal"
                value={output}
                onChange={(e) => setOutput(e.target.value)}
              />{" "}
              <input
                aria-label="Unitatea"
                className="short"
                placeholder="buc, km, ore"
                value={unit}
                onChange={(e) => setUnit(e.target.value)}
              />
            </span>
          </>
        )}
        <label htmlFor="c-res">Valoarea reziduală</label>
        <input
          id="c-res"
          className="num"
          inputMode="decimal"
          value={residual}
          onChange={(e) => setResidual(e.target.value)}
        />
        {(ngo || asset.grant_id) && (
          <>
            <label htmlFor="c-grant">Proiectul (grantul)</label>
            <select
              id="c-grant"
              value={grant}
              onChange={(e) => setGrant(e.target.value)}
            >
              <option value="">— din surse proprii —</option>
              {grants.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.code} · {g.title}
                </option>
              ))}
            </select>
            <label htmlFor="c-funder">Finanțatorul (fondul 341)</label>
            <FunderSelect id="c-funder" value={funder} onChange={setFunder} />
            {funder && (
              <>
                <label htmlFor="c-source">Fondul se formează din</label>
                <select
                  id="c-source"
                  value={source}
                  onChange={(e) => setSource(e.target.value)}
                >
                  <option value="537">
                    537 — finanțări cu destinație specială curente
                  </option>
                  <option value="425">
                    425 — finanțări cu destinație specială pe termen lung
                  </option>
                </select>
                <span />
                <span className="muted small">
                  Dt {source} — Kt 341 cu valoarea obiectului; amortizarea
                  lunară se trece Dt 341 — Kt 124, nu în cheltuieli.
                </span>
              </>
            )}
          </>
        )}
        {needBelow && (
          <>
            <span />
            <label className="small">
              <input
                type="checkbox"
                checked={below}
                onChange={(e) => setBelow(e.target.checked)}
              />{" "}
              Valoarea e sub pragul mijlocului fix, îl țin totuși ca mijloc fix
            </label>
          </>
        )}
      </div>
      {preview && (
        <div className="fa-preview">
          {preview.rate > 0 && (
            <span>
              Norma anuală: <b>{preview.rate.toFixed(2)}%</b>
            </span>
          )}
          {preview.monthly !== null && (
            <span>
              Amortizarea lunară{method === "declining" ? " în primul an" : ""}:{" "}
              <b>{money(String(Math.max(0, preview.monthly).toFixed(2)))}</b>{" "}
              lei
            </span>
          )}
          {method === "units" && (
            <span>
              Amortizarea lunii depinde de volumul introdus la închiderea lunii.
            </span>
          )}
        </div>
      )}
      <div className="bar">
        <button
          className="b primary"
          disabled={busy || saving}
          onClick={submit}
        >
          ✓ Dă în exploatare
        </button>
      </div>
    </section>
  );
}

/** Grupele catalogului mijloacelor fixe ale entității: codul, denumirea și intervalul duratei din textul oficial
 *  în vigoare. Aplicația nu le precompletează — se introduc o dată, apoi actul de dare în exploatare le propune. */
function CatalogPanel({
  groups,
  editable,
  onChanged,
  onClose,
}: {
  groups: CatalogGroup[];
  editable: boolean;
  onChanged: () => void;
  onClose: () => void;
}) {
  const { orgId } = useShell();
  const empty = { code: "", name: "", min: "", max: "" };
  const [form, setForm] = useState(empty);
  const [editId, setEditId] = useState<string | null>(null);
  const { busy, error, info, run } = useAction();
  const save = () =>
    run(async () => {
      const body = {
        code: form.code.trim(),
        name: form.name.trim(),
        life_min_years: decimal(form.min) || null,
        life_max_years: decimal(form.max) || null,
      };
      await api(
        `/organizations/${orgId}/mf/catalog-groups${editId ? `/${editId}` : ""}`,
        { method: editId ? "PUT" : "POST", body },
      );
      setForm(empty);
      setEditId(null);
      onChanged();
      return `Grupa ${body.code} a fost salvată`;
    });
  const remove = (g: CatalogGroup) =>
    run(async () => {
      if (!window.confirm(`Ștergeți grupa ${g.code}?`)) return "";
      await api(`/organizations/${orgId}/mf/catalog-groups/${g.id}`, {
        method: "DELETE",
      });
      onChanged();
      return `Grupa ${g.code} a fost ștearsă`;
    });
  return (
    <section className="fa-catalog">
      <div className="fa-card-head">
        <h3>Catalogul grupelor de mijloace fixe</h3>
        <button className="b small" onClick={onClose} aria-label="Închide">
          ×
        </button>
      </div>
      <p className="muted small">
        Introduceți grupele de care aveți nevoie, cu codul și durata de
        funcționare utilă din catalogul oficial în vigoare. La darea în
        exploatare alegeți grupa, iar durata se propune din ea. O durată în
        afara intervalului cere confirmare (de exemplu, după documentația
        producătorului).
      </p>
      <Messages error={error} info={info} />
      <table className="grid">
        <thead>
          <tr>
            <th>Codul</th>
            <th>Denumirea grupei</th>
            <th className="num">Durata, ani (min–max)</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {groups.length === 0 && (
            <tr>
              <td colSpan={4} className="muted">
                Nu sunt grupe introduse.
              </td>
            </tr>
          )}
          {groups.map((g) => (
            <tr key={g.id}>
              <td>{g.code}</td>
              <td>{g.name}</td>
              <td className="num">
                {g.life_min_years ?? "—"}–{g.life_max_years ?? "—"}
              </td>
              <td>
                {editable && (
                  <>
                    <button
                      className="b small"
                      onClick={() => {
                        setEditId(g.id);
                        setForm({
                          code: g.code,
                          name: g.name,
                          min: g.life_min_years ?? "",
                          max: g.life_max_years ?? "",
                        });
                      }}
                    >
                      Modifică
                    </button>{" "}
                    <button className="b small" onClick={() => remove(g)}>
                      ×
                    </button>
                  </>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {editable && (
        <div className="bar fa-catalog-form">
          <input
            aria-label="Codul grupei"
            placeholder="Codul"
            className="short"
            value={form.code}
            onChange={(e) => setForm({ ...form, code: e.target.value })}
          />
          <input
            aria-label="Denumirea grupei"
            placeholder="Denumirea grupei"
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
          />
          <input
            aria-label="Durata minimă, ani"
            placeholder="min, ani"
            className="num short"
            value={form.min}
            onChange={(e) => setForm({ ...form, min: e.target.value })}
          />
          <input
            aria-label="Durata maximă, ani"
            placeholder="max, ani"
            className="num short"
            value={form.max}
            onChange={(e) => setForm({ ...form, max: e.target.value })}
          />
          <button
            className="b primary"
            disabled={busy || !form.code.trim() || !form.name.trim()}
            onClick={save}
          >
            {editId ? "Salvează grupa" : "+ Adaugă grupa"}
          </button>
          {editId && (
            <button
              className="b"
              onClick={() => {
                setEditId(null);
                setForm(empty);
              }}
            >
              Renunță
            </button>
          )}
        </div>
      )}
    </section>
  );
}
