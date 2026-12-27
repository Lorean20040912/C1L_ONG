import { useCallback, useEffect, useState } from "react";
import { api, openFile } from "../../api/client";
import { day, money, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, tabForLink, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";
import { FunderSelect, decimal } from "../ffx/common";

type Asset = {
  id: string;
  inventory_no: string;
  name: string;
  asset_kind: string | null;
  asset_stage: string | null;
  status: string | null;
  initial_cost: string;
  accumulated: string;
  book_value: string;
  department_id: string | null;
  responsible_person_id: string | null;
  location: string | null;
  fund_managed: boolean | null;
  depreciation_rate: string | null;
};
type Doc = {
  id: string;
  kind: string;
  kind_label: string;
  number: string;
  doc_date: string;
  status: string;
  inventory_no: string | null;
  asset_name: string | null;
  amount: string | null;
};
type Line = {
  id: string;
  position: number;
  fixed_asset_id: string | null;
  description: string;
  book_cost: string | null;
  book_accumulated: string | null;
  found: boolean | null;
  surplus: boolean;
  surplus_value: string | null;
  actual_location: string | null;
  condition: string | null;
};
type Inventory = Doc & {
  lines: Line[];
  payload: Record<string, unknown> | null;
};
type Named = { id: string; name?: string; full_name?: string };

const STATUS: Record<string, string> = {
  in_use: "în exploatare",
  suspended: "în investiții",
  written_off: "casat",
  installed: "montat",
  cancelled: "anulat",
};
const PRINTABLE = new Set([
  "acceptance",
  "anm_acceptance",
  "writeoff",
  "anm_writeoff",
  "inventory",
]);

function useList<T>(path: string, reload = 0): T[] {
  const { orgId } = useShell();
  const [rows, setRows] = useState<T[]>([]);
  useEffect(() => {
    api<T[]>(`/organizations/${orgId}${path}`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [orgId, path, reload]);
  return rows;
}

function Pick({
  id,
  value,
  onChange,
  rows,
  empty,
}: {
  id: string;
  value: string;
  onChange: (v: string) => void;
  rows: Named[];
  empty: string;
}) {
  return (
    <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">{empty}</option>
      {rows.map((r) => (
        <option key={r.id} value={r.id}>
          {r.full_name ?? r.name}
        </option>
      ))}
    </select>
  );
}

/** Registrul MF și ANM: fișele cu valoarea de bilanț, filtrate pe tip; tipărirea fișei. */
const MF_TILES: { icon: string; title: string; desc: string; link: string }[] =
  [
    {
      icon: "🧾",
      title: "Din factură",
      desc: "mijloc fix cumpărat",
      link: "Mijloace fixe (din factură)",
    },
    {
      icon: "▶",
      title: "Punere în funcțiune",
      desc: "începe amortizarea",
      link: "Punere în funcțiune",
    },
    {
      icon: "📉",
      title: "Amortizarea lunii",
      desc: "uzura calculată de program",
      link: "Amortizare lunară",
    },
    { icon: "🗑", title: "Casare", desc: "scoaterea din uz", link: "Casare" },
    {
      icon: "📋",
      title: "Inventariere",
      desc: "verificarea pe loc",
      link: "Inventariere MF și ANM",
    },
    {
      icon: "📁",
      title: "Toate documentele MF",
      desc: "transfer, reevaluare, vânzare",
      link: "Documente MF și ANM",
    },
  ];

/** Registrul MF și ANM ca pagină principală a secțiunii: butoanele operațiilor, stările cu numere, căutarea,
 *  totalurile și fișa obiectului ales. */
export function MfRegister() {
  const { orgId, role, openTab } = useShell();
  const editable = can(role, POSTING_ROLES);
  const [kind, setKind] = useState("mf");
  const [state, setState] = useState("");
  const [q, setQ] = useState("");
  const [sel, setSel] = useState<string | null>(null);
  const all = useList<Asset>(`/mf/assets?kind=${kind}`);
  const { error, run } = useAction();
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
  const sum = (k: "initial_cost" | "accumulated" | "book_value") =>
    String(assets.reduce((t, a) => t + Number(a[k] || 0), 0));
  const row = assets.find((a) => a.id === sel) ?? null;
  const card = (a: Asset) =>
    run(() => openFile(`/organizations/${orgId}/mf/assets/${a.id}/print`));
  return (
    <div className="hub">
      <div className="hub-head">
        <h1>Mijloace fixe și active nemateriale</h1>
        <span className="muted">
          {assets.length} obiecte · valoarea rămasă {money(sum("book_value"))}{" "}
          lei
        </span>
      </div>
      {editable && (
        <div className="hub-actions">
          {MF_TILES.map((t) => (
            <button
              key={t.title}
              className="tile"
              onClick={() => openTab(tabForLink(t.link))}
            >
              <span className="ic">{t.icon}</span>
              <b>{t.title}</b>
              <small>{t.desc}</small>
            </button>
          ))}
        </div>
      )}
      <Messages error={error} info={null} />
      <div className="hub-filters">
        <div className="chips" aria-label="Tipul">
          <button
            className={kind === "mf" ? "on" : ""}
            onClick={() => {
              setKind("mf");
              setState("");
            }}
          >
            Mijloace fixe
          </button>
          <button
            className={kind === "anm" ? "on" : ""}
            onClick={() => {
              setKind("anm");
              setState("");
            }}
          >
            Active nemateriale
          </button>
        </div>
        <div className="chips small" aria-label="Starea">
          <button
            className={state === "" ? "on" : ""}
            onClick={() => setState("")}
          >
            Toate <b>{all.length}</b>
          </button>
          {Object.entries(counts).map(([k, n]) => (
            <button
              key={k}
              className={state === k ? "on" : ""}
              onClick={() => setState(k)}
            >
              {STATUS[k] ?? (k || "fără stare")} <b>{n}</b>
            </button>
          ))}
        </div>
        <span className="grow" />
        <input
          className="search"
          placeholder="🔍 Caută: nr. inventar, denumire, loc"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          aria-label="Caută"
        />
      </div>
      <div className="hub-list">
        <table className="grid hub-grid">
          <thead>
            <tr>
              <th>Nr. inventar</th>
              <th>Denumire</th>
              <th>Starea</th>
              <th className="num">Valoarea inițială</th>
              <th className="num">Uzura acumulată</th>
              <th className="num">Valoarea rămasă</th>
              <th>Unde se află</th>
            </tr>
          </thead>
          <tbody>
            {assets.map((a) => (
              <tr
                key={a.id}
                className={sel === a.id ? "sel" : ""}
                onClick={() => setSel(a.id)}
                onDoubleClick={() => card(a)}
              >
                <td>{a.inventory_no}</td>
                <td>
                  {a.name}
                  {a.fund_managed ? " · fond" : ""}
                </td>
                <td>
                  <span
                    className={`pill st-${a.status === "in_use" ? "posted" : a.status === "written_off" || a.status === "cancelled" ? "marked" : "draft"}`}
                  >
                    {STATUS[a.status ?? ""] ?? a.status}
                  </span>
                </td>
                <td className="num">{money(a.initial_cost)}</td>
                <td className="num">{money(a.accumulated)}</td>
                <td className="num">{money(a.book_value)}</td>
                <td>{a.location ?? ""}</td>
              </tr>
            ))}
            {assets.length > 0 && (
              <tr className="total-row">
                <td colSpan={3}>Total ({assets.length})</td>
                <td className="num">{money(sum("initial_cost"))}</td>
                <td className="num">{money(sum("accumulated"))}</td>
                <td className="num">{money(sum("book_value"))}</td>
                <td />
              </tr>
            )}
            {assets.length === 0 && (
              <tr>
                <td colSpan={7} className="empty">
                  {all.length
                    ? "Nimic nu corespunde căutării."
                    : "Nu sunt încă mijloace fixe. Un mijloc fix cumpărat se adaugă din factura de cumpărare."}
                  {!all.length && editable && (
                    <div style={{ marginTop: 8 }}>
                      <button
                        className="b primary"
                        onClick={() =>
                          openTab(tabForLink("Mijloace fixe (din factură)"))
                        }
                      >
                        🧾 Adaugă din factură
                      </button>
                    </div>
                  )}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {row && (
        <section className="hub-detail">
          <div className="paper">
            <div className="paper-head">
              <div>
                <div className="muted small">
                  Nr. inventar {row.inventory_no}
                </div>
                <b className="big">{row.name}</b>
              </div>
              <span className="pill">
                {STATUS[row.status ?? ""] ?? row.status}
              </span>
            </div>
            <div className="paper-parts">
              <div>
                <div className="muted small">Valoarea inițială</div>
                <b>{money(row.initial_cost)} lei</b>
              </div>
              <div>
                <div className="muted small">Uzura acumulată</div>
                <b>{money(row.accumulated)} lei</b>
              </div>
              <div>
                <div className="muted small">Valoarea rămasă</div>
                <b className="big">{money(row.book_value)} lei</b>
              </div>
            </div>
            {row.location && (
              <p>
                <span className="muted small">Unde se află: </span>
                {row.location}
              </p>
            )}
            <div className="bar">
              <button className="b" onClick={() => card(row)}>
                🖨 Fișa mijlocului fix
              </button>
              {editable && row.status === "suspended" && (
                <button
                  className="b primary"
                  onClick={() =>
                    openTab({
                      id: "commissioning",
                      title: "Punere în funcțiune",
                      kind: "commissioning",
                      params: { assetId: row.id },
                    })
                  }
                >
                  ▶ Pune în funcțiune
                </button>
              )}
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
                  🗑 Casează
                </button>
              )}
              {editable && (
                <button
                  className="b"
                  onClick={() => openTab(tabForLink("Documente MF și ANM"))}
                >
                  📁 Documentele MF
                </button>
              )}
            </div>
          </div>
        </section>
      )}
    </div>
  );
}

type Form =
  | "receipt"
  | "equipment_receipt"
  | "construction_receipt"
  | "anm_receipt"
  | "acceptance"
  | "movement"
  | "modernization"
  | "writeoff"
  | "params";
const FORMS: Record<Form, string> = {
  receipt: "Intrare MF (fără instalare)",
  equipment_receipt: "Intrare de echipament",
  construction_receipt: "Intrare obiecte de construcție",
  anm_receipt: "Intrare ANM",
  acceptance: "Acceptare spre contabilizare (act de dare în exploatare)",
  movement: "Mișcare / transmitere",
  modernization: "Modernizare",
  writeoff: "Casare / ieșire",
  params: "Parametri de amortizare",
};

/** Documentele MF și ANM (cap. 8 din ghidul 1C): intrare, acceptare, mișcare, modernizare, casare, parametri; jurnalul cu tipărire și anulare. */
export function MfDocuments() {
  const { orgId, role } = useShell();
  const editable = can(role, POSTING_ROLES);
  const [reload, setReload] = useState(0);
  const [form, setForm] = useState<Form>("receipt");
  const assets = useList<Asset>("/mf/assets", reload);
  const docs = useList<Doc>("/mf/documents", reload);
  const depts = useList<Named>("/departments");
  const people = useList<Named>("/persons");
  const { busy, error, info, run } = useAction();
  const [v, setV] = useState<Record<string, string>>({ date: today() });
  const set = (k: string) => (e: { target: { value: string } }) =>
    setV((s) => ({ ...s, [k]: e.target.value }));
  const base = `/organizations/${orgId}/mf`;
  const isReceipt = form.endsWith("receipt");
  const pool = assets.filter((a) => {
    if (form === "acceptance")
      return a.status === "suspended" && a.asset_stage !== "equipment";
    if (form === "modernization" || form === "params")
      return a.status === "in_use";
    if (form === "writeoff")
      return (
        a.status === "in_use" ||
        (a.status === "suspended" && a.asset_stage !== "equipment")
      );
    return a.status !== "written_off" && a.status !== "cancelled";
  });

  const save = () =>
    run(async () => {
      const assetId = v.asset;
      const date = v.date;
      let path = "";
      let body: Record<string, unknown> = {};
      if (isReceipt) {
        if (!v.name?.trim() || !v.cost)
          throw new Error("Completați denumirea și valoarea");
        path = "/receipts";
        body = {
          kind: form,
          doc_date: date,
          name: v.name,
          cost: decimal(v.cost),
          credit_account: v.credit || null,
          below_threshold_ok: v.below === "1",
          card: {
            depreciation_rate: v.rate ? decimal(v.rate) : null,
            serial_no: v.serial || null,
            department_id: v.dept || null,
          },
          target_asset_id:
            form === "construction_receipt" && v.asset ? v.asset : null,
        };
      } else {
        if (!assetId) throw new Error("Alegeți obiectul");
        if (form === "acceptance") {
          path = "/acceptances";
          body = {
            asset_id: assetId,
            act_date: date,
            funder_id: v.funder || null,
            source_account: v.source || null,
            card: v.rate ? { depreciation_rate: decimal(v.rate) } : {},
            below_threshold_ok: v.below === "1",
          };
        } else if (form === "movement") {
          path = "/movements";
          body = {
            asset_id: assetId,
            doc_date: date,
            department_id: v.dept || null,
            person_id: v.person || null,
            location: v.location || null,
          };
        } else if (form === "modernization") {
          path = "/modernizations";
          body = {
            asset_id: assetId,
            doc_date: date,
            amount: v.cost ? decimal(v.cost) : null,
            extend_life_months: Number(v.months || 0),
          };
        } else if (form === "writeoff") {
          path = "/writeoffs";
          body = {
            asset_id: assetId,
            doc_date: date,
            reason: v.reason || "wear",
            reason_text: v.reason_text || null,
            loss_account: v.loss || null,
            commission: v.commission || null,
            sale_amount: v.sale ? decimal(v.sale) : null,
            receivable_account: v.recv || null,
            income_account: v.income || null,
          };
        } else {
          path = "/depreciation-params";
          body = {
            asset_id: assetId,
            doc_date: date,
            depreciation_method: v.method || null,
            depreciation_rate: v.rate ? decimal(v.rate) : null,
            useful_life_months: v.months ? Number(v.months) : null,
            acceleration_factor: v.accel ? decimal(v.accel) : null,
          };
        }
      }
      const doc = await api<Doc>(base + path, { method: "POST", body });
      setReload((n) => n + 1);
      return `Documentul ${doc.number} a fost înregistrat.`;
    });

  const cancel = (id: string) =>
    run(async () => {
      await api(`${base}/documents/${id}/cancel`, { method: "POST" });
      setReload((n) => n + 1);
      return "Documentul a fost anulat.";
    });

  return (
    <>
      <h1>Documente MF și ANM</h1>
      <ReadOnlyNote
        show={!editable}
        what="documentele le întocmește contabilul sau contabilul-șef"
      />
      <Messages error={error} info={info} />
      {editable && (
        <section>
          <div className="form">
            <label htmlFor="m-form">Document</label>
            <select
              id="m-form"
              value={form}
              onChange={(e) => setForm(e.target.value as Form)}
            >
              {(Object.keys(FORMS) as Form[])
                // darea în exploatare și parametrii amortizării: în fișa obiectului (fila „Mijloace fixe”)
                .filter((k) => k !== "params" && k !== "acceptance")
                .map((k) => (
                  <option key={k} value={k}>
                    {FORMS[k]}
                  </option>
                ))}
            </select>
            <label htmlFor="m-date">Data</label>
            <input
              id="m-date"
              type="date"
              value={v.date}
              max={today()}
              onChange={set("date")}
            />
            {isReceipt ? (
              <>
                <label htmlFor="m-name">Denumirea</label>
                <input
                  id="m-name"
                  value={v.name ?? ""}
                  onChange={set("name")}
                />
                <label htmlFor="m-cost">Valoarea, lei</label>
                <input
                  id="m-cost"
                  className="num"
                  inputMode="decimal"
                  value={v.cost ?? ""}
                  onChange={set("cost")}
                />
                <label htmlFor="m-serial">Seria</label>
                <input
                  id="m-serial"
                  value={v.serial ?? ""}
                  onChange={set("serial")}
                />
                {form === "construction_receipt" && (
                  <>
                    <label htmlFor="m-target">
                      Se adaugă la obiectul existent
                    </label>
                    <Pick
                      id="m-target"
                      value={v.asset ?? ""}
                      onChange={(x) => setV((s) => ({ ...s, asset: x }))}
                      rows={assets
                        .filter(
                          (a) =>
                            a.asset_stage === "construction" &&
                            a.status === "suspended",
                        )
                        .map((a) => ({
                          id: a.id,
                          name: `${a.inventory_no} ${a.name}`,
                        }))}
                      empty="— obiect nou —"
                    />
                  </>
                )}
              </>
            ) : (
              <>
                <label htmlFor="m-asset">Obiectul</label>
                <Pick
                  id="m-asset"
                  value={v.asset ?? ""}
                  onChange={(x) => setV((s) => ({ ...s, asset: x }))}
                  rows={pool.map((a) => ({
                    id: a.id,
                    name: `${a.inventory_no} ${a.name} (${money(a.initial_cost)})`,
                  }))}
                  empty="— alegeți —"
                />
              </>
            )}
            {(isReceipt || form === "acceptance" || form === "params") && (
              <>
                <label htmlFor="m-rate">Norma de amortizare, % pe an</label>
                <input
                  id="m-rate"
                  className="num"
                  inputMode="decimal"
                  value={v.rate ?? ""}
                  onChange={set("rate")}
                />
              </>
            )}
            {form === "acceptance" && (
              <>
                <label htmlFor="m-funder">
                  Finanțator (fond de imobilizări Dt 537 — Kt 341)
                </label>
                <FunderSelect
                  id="m-funder"
                  value={v.funder ?? ""}
                  onChange={(x) => setV((s) => ({ ...s, funder: x }))}
                />
              </>
            )}
            {(form === "movement" || form === "receipt") && (
              <>
                <label htmlFor="m-dept">Subdiviziunea</label>
                <Pick
                  id="m-dept"
                  value={v.dept ?? ""}
                  onChange={(x) => setV((s) => ({ ...s, dept: x }))}
                  rows={depts}
                  empty="— neschimbată —"
                />
              </>
            )}
            {form === "movement" && (
              <>
                <label htmlFor="m-person">Persoana responsabilă</label>
                <Pick
                  id="m-person"
                  value={v.person ?? ""}
                  onChange={(x) => setV((s) => ({ ...s, person: x }))}
                  rows={people}
                  empty="— neschimbată —"
                />
                <label htmlFor="m-loc">Amplasarea</label>
                <input
                  id="m-loc"
                  value={v.location ?? ""}
                  onChange={set("location")}
                />
              </>
            )}
            {form === "modernization" && (
              <>
                <label htmlFor="m-mcost">Suma modernizării, lei</label>
                <input
                  id="m-mcost"
                  className="num"
                  inputMode="decimal"
                  value={v.cost ?? ""}
                  onChange={set("cost")}
                />
                <label htmlFor="m-months">Prelungirea duratei, luni</label>
                <input
                  id="m-months"
                  className="num"
                  inputMode="numeric"
                  value={v.months ?? ""}
                  onChange={set("months")}
                />
              </>
            )}
            {form === "params" && (
              <>
                <label htmlFor="m-method">Metoda</label>
                <select
                  id="m-method"
                  value={v.method ?? ""}
                  onChange={set("method")}
                >
                  <option value="">— neschimbată —</option>
                  <option value="linear">Metoda liniară</option>
                  <option value="declining">
                    Metoda de diminuare a soldului
                  </option>
                  <option value="units">Metoda unităților de producție</option>
                </select>
                <label htmlFor="m-pmonths">Durata, luni</label>
                <input
                  id="m-pmonths"
                  className="num"
                  inputMode="numeric"
                  value={v.months ?? ""}
                  onChange={set("months")}
                />
                {v.method === "declining" && (
                  <>
                    <label htmlFor="m-accel">
                      Coeficientul de majorare a normei (1–2)
                    </label>
                    <input
                      id="m-accel"
                      className="num"
                      inputMode="decimal"
                      placeholder="2"
                      value={v.accel ?? ""}
                      onChange={set("accel")}
                    />
                  </>
                )}
              </>
            )}
            {form === "writeoff" && (
              <>
                <label htmlFor="m-reason">Motivul</label>
                <select
                  id="m-reason"
                  value={v.reason ?? "wear"}
                  onChange={set("reason")}
                >
                  <option value="wear">Uzură fizică / morală</option>
                  <option value="damage">Deteriorare, avarie</option>
                  <option value="deficit">Deficit</option>
                  <option value="disposal">Ieșire (vânzare)</option>
                  <option value="other">Alt motiv</option>
                </select>
                <label htmlFor="m-rt">Descriere (pentru „alt motiv”)</label>
                <input
                  id="m-rt"
                  value={v.reason_text ?? ""}
                  onChange={set("reason_text")}
                />
                <label htmlFor="m-loss">
                  Cont de cheltuieli pentru valoarea rămasă (fără fond)
                </label>
                <input
                  id="m-loss"
                  value={v.loss ?? ""}
                  placeholder="721.2 (ONG: 716 / 717 / 718)"
                  onChange={set("loss")}
                />
                <label htmlFor="m-com">Comisia</label>
                <input
                  id="m-com"
                  value={v.commission ?? ""}
                  onChange={set("commission")}
                />
                {v.reason === "disposal" && (
                  <>
                    <label htmlFor="m-sale">Suma încasată, lei</label>
                    <input
                      id="m-sale"
                      className="num"
                      inputMode="decimal"
                      value={v.sale ?? ""}
                      onChange={set("sale")}
                    />
                    <label htmlFor="m-recv">
                      Cont debitor (creanță / bancă)
                    </label>
                    <input
                      id="m-recv"
                      value={v.recv ?? ""}
                      onChange={set("recv")}
                    />
                    <label htmlFor="m-inc">Cont de venituri</label>
                    <input
                      id="m-inc"
                      value={v.income ?? ""}
                      onChange={set("income")}
                    />
                  </>
                )}
              </>
            )}
          </div>
          {form === "writeoff" && (
            <div className="hint">
              Casare: amortizarea Dt 124 — Kt 123.5; valoarea rămasă — din
              fondul de imobilizări (Dt 341 — Kt 123.5) sau pe cheltuieli.
            </div>
          )}
          <div className="bar">
            <button className="b primary" onClick={save} disabled={busy}>
              Înregistrează
            </button>
          </div>
        </section>
      )}
      <table>
        <thead>
          <tr>
            <th>Data</th>
            <th>Nr.</th>
            <th>Document</th>
            <th>Obiect</th>
            <th className="num">Suma</th>
            <th>Stare</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {docs.map((d) => (
            <tr key={d.id}>
              <td>{day(d.doc_date)}</td>
              <td>{d.number}</td>
              <td>{d.kind_label}</td>
              <td>
                {d.inventory_no} {d.asset_name}
              </td>
              <td className="num">{money(d.amount)}</td>
              <td>
                {d.status === "cancelled"
                  ? "anulat"
                  : d.status === "draft"
                    ? "în lucru"
                    : "înregistrat"}
              </td>
              <td>
                {PRINTABLE.has(d.kind) && (
                  <button
                    className="b"
                    onClick={() =>
                      run(() => openFile(`${base}/documents/${d.id}/print`))
                    }
                  >
                    Tipărește
                  </button>
                )}
                {editable && d.status === "posted" && (
                  <button className="b" onClick={() => cancel(d.id)}>
                    Anulează
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

/** Inventarierea MF / ANM: fișa se generează din evidență, comisia marchează găsit / lipsă / mutat, excedentul se adaugă; la închidere se înregistrează diferențele. */
export function MfInventory() {
  const { orgId, role } = useShell();
  const editable = can(role, POSTING_ROLES);
  const [reload, setReload] = useState(0);
  const invs = useList<Doc>("/mf/documents?kind=inventory", reload);
  const [current, setCurrent] = useState<Inventory | null>(null);
  const [kind, setKind] = useState("mf");
  const [date, setDate] = useState(today());
  const [commission, setCommission] = useState("");
  const [sDesc, setSDesc] = useState("");
  const [sVal, setSVal] = useState("");
  const { busy, error, info, run } = useAction();
  const base = `/organizations/${orgId}/mf`;

  const open = useCallback(
    (id: string) =>
      api<Inventory>(`${base}/inventories/${id}`).then(setCurrent),
    [base],
  );
  const refresh = (id: string) => open(id).then(() => setReload((n) => n + 1));
  const draft = current?.status === "draft";

  const create = () =>
    run(async () => {
      const inv = await api<Inventory>(`${base}/inventories`, {
        method: "POST",
        body: {
          doc_date: date,
          asset_kind: kind,
          commission: commission || null,
        },
      });
      setCurrent(inv);
      setReload((n) => n + 1);
      return `Fișa ${inv.number} a fost generată (${inv.lines.length} obiecte).`;
    });
  const mark = (line: Line, found: boolean) =>
    run(async () => {
      await api(`${base}/inventories/${current!.id}/lines/${line.id}`, {
        method: "PATCH",
        body: { found },
      });
      await open(current!.id);
    });
  const addSurplus = () =>
    run(async () => {
      await api(`${base}/inventories/${current!.id}/surplus`, {
        method: "POST",
        body: { description: sDesc, surplus_value: decimal(sVal) },
      });
      setSDesc("");
      setSVal("");
      await open(current!.id);
    });
  const close = () =>
    run(async () => {
      const inv = await api<Inventory>(
        `${base}/inventories/${current!.id}/close`,
        { method: "POST", body: {} },
      );
      setCurrent(inv);
      setReload((n) => n + 1);
      return "Inventarierea a fost închisă; diferențele au fost înregistrate.";
    });

  return (
    <>
      <h1>Inventarierea mijloacelor fixe și ANM</h1>
      <ReadOnlyNote
        show={!editable}
        what="inventarierea o conduce contabilul sau contabilul-șef"
      />
      <Messages error={error} info={info} />
      {editable && (
        <div className="form">
          <label htmlFor="i-kind">Tip</label>
          <select
            id="i-kind"
            value={kind}
            onChange={(e) => setKind(e.target.value)}
          >
            <option value="mf">Mijloace fixe</option>
            <option value="anm">Active nemateriale</option>
          </select>
          <label htmlFor="i-date">Data inventarierii</label>
          <input
            id="i-date"
            type="date"
            value={date}
            max={today()}
            onChange={(e) => setDate(e.target.value)}
          />
          <label htmlFor="i-com">Comisia</label>
          <input
            id="i-com"
            value={commission}
            onChange={(e) => setCommission(e.target.value)}
          />
          <div className="bar">
            <button className="b primary" onClick={create} disabled={busy}>
              Generează fișa
            </button>
          </div>
        </div>
      )}
      <h2>Inventarieri</h2>
      <ul>
        {invs.map((d) => (
          <li key={d.id}>
            <button className="b" onClick={() => open(d.id)}>
              {d.number} din {day(d.doc_date)}
            </button>{" "}
            {d.status === "draft"
              ? "în lucru"
              : d.status === "cancelled"
                ? "anulat"
                : "închis"}
          </li>
        ))}
      </ul>
      {current && (
        <section>
          <h2>
            {current.number} —{" "}
            {draft
              ? "în lucru"
              : current.status === "posted"
                ? "închisă"
                : "anulată"}
          </h2>
          <table>
            <thead>
              <tr>
                <th>Obiect</th>
                <th className="num">Valoare</th>
                <th className="num">Amortizare</th>
                <th>Constatare</th>
              </tr>
            </thead>
            <tbody>
              {current.lines.map((l) => (
                <tr key={l.id}>
                  <td>
                    {l.description}
                    {l.surplus ? ` (excedent ${money(l.surplus_value)})` : ""}
                  </td>
                  <td className="num">{money(l.book_cost)}</td>
                  <td className="num">{money(l.book_accumulated)}</td>
                  <td>
                    {l.surplus
                      ? "plus"
                      : l.found === true
                        ? "găsit"
                        : l.found === false
                          ? "lipsă"
                          : "—"}
                    {draft && !l.surplus && (
                      <>
                        {" "}
                        <button className="b" onClick={() => mark(l, true)}>
                          Găsit
                        </button>{" "}
                        <button className="b" onClick={() => mark(l, false)}>
                          Lipsă
                        </button>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {draft && editable && (
            <div className="form">
              <label htmlFor="s-desc">Excedent: denumirea</label>
              <input
                id="s-desc"
                value={sDesc}
                onChange={(e) => setSDesc(e.target.value)}
              />
              <label htmlFor="s-val">Valoarea justă, lei</label>
              <input
                id="s-val"
                className="num"
                inputMode="decimal"
                value={sVal}
                onChange={(e) => setSVal(e.target.value)}
              />
              <div className="bar">
                <button
                  className="b"
                  onClick={addSurplus}
                  disabled={busy || !sDesc || !sVal}
                >
                  Adaugă excedent
                </button>
                <button className="b primary" onClick={close} disabled={busy}>
                  Închide inventarierea
                </button>
              </div>
              <div className="hint">
                La închidere: deficitul se casează (fond 341 sau Dt 717),
                excedentul intră în investiții (Dt 121.3 — Kt 617), mutările se
                aplică.
              </div>
            </div>
          )}
          <div className="bar">
            <button
              className="b"
              onClick={() =>
                run(() => openFile(`${base}/documents/${current.id}/print`))
              }
            >
              Tipărește fișa
            </button>
            {editable && current.status === "posted" && (
              <button
                className="b"
                onClick={() =>
                  run(async () => {
                    await api(`${base}/documents/${current.id}/cancel`, {
                      method: "POST",
                    });
                    await refresh(current.id);
                    return "Inventarierea a fost anulată.";
                  })
                }
              >
                Anulează
              </button>
            )}
          </div>
        </section>
      )}
    </>
  );
}
