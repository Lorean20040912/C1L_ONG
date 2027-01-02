import { useCallback, useEffect, useState } from "react";
import { notifyDocumentsChanged } from "../../lib/events";
import { api } from "../../api/client";
import type { PreviewRow } from "../../api/grants";
import { useCatalogs } from "../../catalog/useCatalogs";
import { day, money, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";

export type DepozitGroup = "depozit" | "omvsd" | "productie";

interface Kind {
  kind: string;
  label: string;
  production: boolean;
}
interface Item {
  id: string;
  code: string;
  name: string;
}
interface Asset {
  id: string;
  inventory_no: string;
  name: string;
  kind: string;
  status: string;
}
interface Line {
  stock_item_id: string | null;
  asset_id: string | null;
  quantity: string;
  price: string;
  price2: string;
  amount: string;
  role: string;
  book: string;
  fact: string;
  imputed: boolean;
  department_id: string;
}
interface Doc {
  id: string;
  document_id: string;
  kind: string;
  kind_label: string;
  doc_number: string | null;
  doc_date: string | null;
  grant_id: string | null;
  total_amount: string | null;
  is_posted: boolean;
  memo_posted: boolean;
  lines: unknown[];
}

const GROUPS: Record<DepozitGroup, { title: string; kinds: string[] }> = {
  depozit: {
    title: "Acte de depozit",
    kinds: [
      "writeoff_req",
      "movement",
      "reprice",
      "kitting",
      "pack_in",
      "pack_return_supplier",
      "pack_to_buyer",
      "pack_return_buyer",
      "inventory",
    ],
  },
  omvsd: {
    title: "OMVSD și transport",
    kinds: [
      "omvsd_intake",
      "omvsd_commission",
      "omvsd_return",
      "omvsd_retire",
      "omvsd_amort",
      "waybill",
    ],
  },
  productie: {
    title: "Producție",
    kinds: [
      "prod_report",
      "overhead",
      "service_act",
      "wip",
      "client_intake",
      "client_transfer",
      "client_output",
      "client_release",
      "client_service",
      "proc_send",
      "proc_cost",
      "proc_return",
    ],
  },
};
const ROLES: Record<string, [string, string][]> = {
  prod_report: [
    ["output", "Produs emis"],
    ["material", "Consum de materiale"],
    ["service", "Serviciu auxiliar"],
    ["waste", "Deșeu returnabil"],
    ["wip", "Producție în curs (215)"],
  ],
  waybill: [
    ["fuel", "Combustibil"],
    ["wear", "Uzura anvelopei / bateriei (km)"],
  ],
  service_act: [
    ["revenue", "Venit"],
    ["cost", "Cost"],
  ],
  client_service: [
    ["revenue", "Venit"],
    ["cost", "Cost"],
  ],
};
const ASSET_KINDS = new Set([
  "omvsd_intake",
  "omvsd_commission",
  "omvsd_return",
  "omvsd_retire",
  "omvsd_amort",
  "waybill",
]);
const blank = (kind: string): Line => ({
  stock_item_id: null,
  asset_id: null,
  quantity: "",
  price: "",
  price2: "",
  amount: "",
  role: ROLES[kind]?.[0][0] ?? "",
  book: "",
  fact: "",
  imputed: false,
  department_id: "",
});
const OVERHEAD_BASES: [string, string][] = [
  ["salary", "salariile directe ale comenzii (Dt 811 — Kt 531)"],
  ["direct", "costurile directe ale comenzii (Dt 811)"],
  ["manual", "baza de pe rând (ore-mașină, ore-om)"],
];

/** Acte de depozit, OMVSD / transport și producție (lotul L3): un singur formular după tipul actului. */
export function DepozitDocsScreen({
  group,
  highlight,
}: {
  group: DepozitGroup;
  highlight?: string;
}) {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const base = `/organizations/${orgId}/depozit`;
  const editable = can(role, POSTING_ROLES);
  const [kinds, setKinds] = useState<Kind[]>([]);
  const [items, setItems] = useState<Item[]>([]);
  const [assets, setAssets] = useState<Asset[]>([]);
  const [docs, setDocs] = useState<Doc[]>([]);
  const [preview, setPreview] = useState<PreviewRow[] | null>(null);
  const [kind, setKind] = useState(GROUPS[group].kinds[0]);
  const [date, setDate] = useState(today());
  const [grantId, setGrantId] = useState("");
  const [counterparty, setCounterparty] = useState("");
  const [vehicle, setVehicle] = useState("");
  const [department, setDepartment] = useState("");
  const [allocBase, setAllocBase] = useState("salary");
  const [allocFrom, setAllocFrom] = useState("");
  const [departments, setDepartments] = useState<
    { id: string; name: string }[]
  >([]);
  useEffect(() => {
    api<{ id: string; name: string }[]>(
      `/organizations/${orgId}/departments`,
    ).then(setDepartments, () => setDepartments([]));
  }, [orgId]);
  const [person, setPerson] = useState("");
  const [people, setPeople] = useState<{ id: string; full_name: string }[]>([]);
  useEffect(() => {
    if (group !== "omvsd") return;
    api<{ id: string; full_name: string }[]>(
      `/organizations/${orgId}/persons`,
    ).then(setPeople, () => setPeople([]));
  }, [orgId, group]);
  const [lines, setLines] = useState<Line[]>([blank(GROUPS[group].kinds[0])]);
  const { busy, error, info, run, setError } = useAction();

  const load = useCallback(() => {
    Promise.all([
      api<Kind[]>(`${base}/kinds`),
      api<Item[]>(`${base}/items`),
      api<Asset[]>(`${base}/assets`),
      api<Doc[]>(`${base}/docs`),
    ])
      .then(([k, i, a, d]) => {
        setKinds(k);
        setItems(i);
        setAssets(a);
        setDocs(d.filter((x) => GROUPS[group].kinds.includes(x.kind)));
        notifyDocumentsChanged("depozit");
      })
      .catch((e: Error) => setError(e.message));
  }, [base, group, setError]);
  useEffect(load, [load]);

  const label = (k: string) => kinds.find((x) => x.kind === k)?.label ?? k;
  const setLine = (i: number, patch: Partial<Line>) =>
    setLines(lines.map((l, k) => (k === i ? { ...l, ...patch } : l)));
  const num = (s: string) =>
    s.trim() ? s.replace(/\s/g, "").replace(",", ".") : null;
  const changeKind = (k: string) => {
    setKind(k);
    setLines([blank(k)]);
    setPreview(null);
  };

  const body = () => ({
    kind,
    doc_date: date,
    grant_id: grantId || null,
    counterparty_id: counterparty || null,
    department_id: department || null,
    params:
      kind === "overhead"
        ? { base: allocBase, ...(allocFrom ? { date_from: allocFrom } : {}) }
        : kind === "omvsd_commission" && person
          ? { person_id: person }
          : vehicle
            ? { vehicle }
            : {},
    lines: lines.map((l) => ({
      stock_item_id: l.stock_item_id || null,
      asset_id: l.asset_id || null,
      quantity: num(l.quantity),
      price: num(l.price),
      price2: num(l.price2),
      amount: num(l.amount) ?? "0",
      extra:
        kind === "inventory"
          ? {
              book: num(l.book) ?? "0",
              fact: num(l.fact) ?? "0",
              imputed: l.imputed,
            }
          : kind === "overhead"
            ? { department_id: l.department_id }
            : l.role
              ? { role: l.role }
              : {},
    })),
  });
  const save = (andPost: boolean) =>
    run(async () => {
      const doc = await api<Doc>(`${base}/docs`, {
        method: "POST",
        body: body(),
      });
      if (andPost) await api(`${base}/docs/${doc.id}/post`, { method: "POST" });
      setLines([blank(kind)]);
      setPreview(null);
      load();
      return andPost
        ? `Actul ${doc.doc_number} a fost înregistrat.`
        : `Actul ${doc.doc_number} a fost salvat (ciornă).`;
    });
  const act = (d: Doc, what: "post" | "unpost" | "delete" | "preview") =>
    run(async () => {
      if (what === "preview")
        return void setPreview(
          await api<PreviewRow[]>(`${base}/docs/${d.id}/preview`, {
            method: "POST",
          }),
        );
      if (what === "delete")
        await api(`${base}/docs/${d.id}`, { method: "DELETE" });
      else await api(`${base}/docs/${d.id}/${what}`, { method: "POST" });
      load();
      return what === "post"
        ? "Actul a fost înregistrat."
        : what === "unpost"
          ? "Înregistrarea a fost anulată."
          : "Actul a fost șters.";
    });
  const fillInventory = () =>
    run(async () => {
      const rows = await api<
        { stock_item_id: string; book: string; fact: string; price: string }[]
      >(
        `${base}/inventory/lines?on_date=${date}${grantId ? `&grant_id=${grantId}` : ""}`,
      );
      setLines(
        rows.map((r) => ({
          ...blank(kind),
          stock_item_id: r.stock_item_id,
          book: r.book,
          fact: r.fact,
          price: r.price,
        })),
      );
      return `${rows.length} articole cu sold de carte; completați cantitatea de fapt.`;
    });
  const fillAmortization = () =>
    run(async () => {
      const rows = await api<{ asset_id: string; amount: string }[]>(
        `${base}/assets-amortization/lines`,
      );
      setLines(
        rows.map((r) => ({
          ...blank(kind),
          asset_id: r.asset_id,
          amount: r.amount,
        })),
      );
      return `${rows.length} obiecte cu uzură lunară.`;
    });

  const showItem =
    (!ASSET_KINDS.has(kind) || kind === "waybill") && kind !== "overhead";
  const showAsset = ASSET_KINDS.has(kind);
  const roles = ROLES[kind];

  return (
    <>
      <h1>{GROUPS[group].title}</h1>
      <Messages error={error} info={info} />
      <ReadOnlyNote show={!editable} what="actele nu se pot modifica" />
      {editable && (
        <details className="add">
          <summary>+ Act nou</summary>
          <div className="form">
            <label htmlFor="d-kind">Tip</label>
            <select
              id="d-kind"
              value={kind}
              onChange={(e) => changeKind(e.target.value)}
            >
              {GROUPS[group].kinds.map((k) => (
                <option key={k} value={k}>
                  {label(k)}
                </option>
              ))}
            </select>
            <label htmlFor="d-date">Data</label>
            <input
              id="d-date"
              type="date"
              value={date}
              onChange={(e) => e.target.value && setDate(e.target.value)}
            />
            {catalogs.grants.length > 0 && (
              <>
                <label htmlFor="d-grant">Proiect (finanțator)</label>
                <select
                  id="d-grant"
                  value={grantId}
                  onChange={(e) => setGrantId(e.target.value)}
                >
                  <option value="" />
                  {catalogs.grants.map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.code} {g.title}
                    </option>
                  ))}
                </select>
              </>
            )}
            <label htmlFor="d-cp">Contrapartidă</label>
            <select
              id="d-cp"
              value={counterparty}
              onChange={(e) => setCounterparty(e.target.value)}
            >
              <option value="" />
              {catalogs.counterparties.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
            {kind === "overhead" && (
              <>
                <label htmlFor="d-base">Baza de repartizare</label>
                <select
                  id="d-base"
                  value={allocBase}
                  onChange={(e) => setAllocBase(e.target.value)}
                >
                  {OVERHEAD_BASES.map(([v, t]) => (
                    <option key={v} value={v}>
                      {t}
                    </option>
                  ))}
                </select>
                <label
                  htmlFor="d-from"
                  title="Perioada din care se ia baza (salariile sau costurile directe): de la această dată până la data actului. Gol = de la începutul lunii actului"
                >
                  Perioada bazei de la
                </label>
                <input
                  id="d-from"
                  type="date"
                  value={allocFrom}
                  max={date}
                  disabled={allocBase === "manual"}
                  onChange={(e) => setAllocFrom(e.target.value)}
                />
                <span className="muted">
                  până la {date}
                  {allocFrom ? "" : " (gol = de la începutul lunii)"}
                </span>
              </>
            )}
            {GROUPS[group].kinds.includes("prod_report") &&
              departments.length > 0 && (
                <>
                  <label
                    htmlFor="d-dep"
                    title="Raportul de producție: comanda ale cărei costuri de pe 811 le ia. Repartizarea: secția ale cărei costuri indirecte (821) se împart"
                  >
                    {kind === "overhead"
                      ? "Secția (sursa 821)"
                      : "Subdiviziune / comandă"}
                  </label>
                  <select
                    id="d-dep"
                    value={department}
                    onChange={(e) => setDepartment(e.target.value)}
                  >
                    <option value="">toată întreprinderea</option>
                    {departments.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name}
                      </option>
                    ))}
                  </select>
                </>
              )}
            {kind === "omvsd_commission" && (
              <>
                <label
                  htmlFor="d-pers"
                  title="Persoana căreia i se eliberează obiectele — apare în fișa OV-2 a angajatului"
                >
                  Eliberat angajatului
                </label>
                <select
                  id="d-pers"
                  value={person}
                  onChange={(e) => setPerson(e.target.value)}
                >
                  <option value="">—</option>
                  {people.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.full_name}
                    </option>
                  ))}
                </select>
              </>
            )}
            {kind === "waybill" && (
              <>
                <label htmlFor="d-veh">Autovehicul</label>
                <input
                  id="d-veh"
                  value={vehicle}
                  onChange={(e) => setVehicle(e.target.value)}
                />
              </>
            )}
          </div>
          {kind === "overhead" && (
            <p className="muted">
              Pe rânduri — comenzile secției. La înregistrare soldul contului
              821 al secției se împarte pe comenzi după baza aleasă (Dt 811
              comanda — Kt 821); sumele se calculează singure, ultimul rând ia
              restul din rotunjire.
            </p>
          )}
          {kind === "prod_report" && (
            <p className="muted">
              Lăsați suma goală: consumul de materiale se calculează la costul
              mediu ponderat, iar produsele emise primesc costul efectiv
              (materialele + serviciile pe 811 + cheltuielile deja adunate pe
              811, de ex. salariile de producție).
            </p>
          )}
          <table className="grid">
            <thead>
              <tr>
                {roles && <th>Rol</th>}
                {kind === "overhead" && <th>Comanda (subdiviziunea)</th>}
                {showItem && <th>Articol</th>}
                {showAsset && <th>Obiect în exploatare</th>}
                {kind === "inventory" ? (
                  <>
                    <th className="num">De carte</th>
                    <th className="num">De fapt</th>
                    <th className="num">Preț</th>
                    <th>Imputat</th>
                  </>
                ) : (
                  <>
                    <th className="num">
                      {kind === "waybill"
                        ? "Cantitate / km"
                        : kind === "overhead"
                          ? "Baza (doar manuală)"
                          : "Cantitate"}
                    </th>
                    {kind === "reprice" && (
                      <>
                        <th className="num">Preț vechi</th>
                        <th className="num">Preț nou</th>
                      </>
                    )}
                    {kind === "prod_report" && (
                      <th
                        className="num"
                        title="Doar pentru produse: repartizarea costului după cantitate × preț"
                      >
                        Preț planificat
                      </th>
                    )}
                    {kind !== "reprice" && <th className="num">Suma</th>}
                  </>
                )}
                <th />
              </tr>
            </thead>
            <tbody>
              {lines.map((l, i) => (
                <tr key={i}>
                  {roles && (
                    <td>
                      <select
                        aria-label="Rol"
                        value={l.role}
                        onChange={(e) => setLine(i, { role: e.target.value })}
                      >
                        {roles.map(([v, t]) => (
                          <option key={v} value={v}>
                            {t}
                          </option>
                        ))}
                      </select>
                    </td>
                  )}
                  {kind === "overhead" && (
                    <td>
                      <select
                        aria-label="Comanda"
                        value={l.department_id}
                        onChange={(e) =>
                          setLine(i, { department_id: e.target.value })
                        }
                      >
                        <option value="" />
                        {departments.map((d) => (
                          <option key={d.id} value={d.id}>
                            {d.name}
                          </option>
                        ))}
                      </select>
                    </td>
                  )}
                  {showItem && (
                    <td>
                      <select
                        aria-label="Articol"
                        value={l.stock_item_id ?? ""}
                        onChange={(e) =>
                          setLine(i, { stock_item_id: e.target.value || null })
                        }
                      >
                        <option value="" />
                        {items.map((it) => (
                          <option key={it.id} value={it.id}>
                            {it.code} — {it.name}
                          </option>
                        ))}
                      </select>
                    </td>
                  )}
                  {showAsset && (
                    <td>
                      <select
                        aria-label="Obiect"
                        value={l.asset_id ?? ""}
                        onChange={(e) =>
                          setLine(i, { asset_id: e.target.value || null })
                        }
                      >
                        <option value="" />
                        {assets.map((a) => (
                          <option key={a.id} value={a.id}>
                            {a.inventory_no} — {a.name} ({a.status})
                          </option>
                        ))}
                      </select>
                    </td>
                  )}
                  {kind === "inventory" ? (
                    <>
                      <td className="num">
                        <input
                          aria-label="De carte"
                          size={8}
                          value={l.book}
                          onChange={(e) => setLine(i, { book: e.target.value })}
                        />
                      </td>
                      <td className="num">
                        <input
                          aria-label="De fapt"
                          size={8}
                          value={l.fact}
                          onChange={(e) => setLine(i, { fact: e.target.value })}
                        />
                      </td>
                      <td className="num">
                        <input
                          aria-label="Preț"
                          size={8}
                          value={l.price}
                          onChange={(e) =>
                            setLine(i, { price: e.target.value })
                          }
                        />
                      </td>
                      <td>
                        <input
                          aria-label="Imputat"
                          type="checkbox"
                          checked={l.imputed}
                          onChange={(e) =>
                            setLine(i, { imputed: e.target.checked })
                          }
                        />
                      </td>
                    </>
                  ) : (
                    <>
                      <td className="num">
                        <input
                          aria-label="Cantitate"
                          size={8}
                          value={l.quantity}
                          onChange={(e) =>
                            setLine(i, { quantity: e.target.value })
                          }
                        />
                      </td>
                      {kind === "reprice" ? (
                        <>
                          <td className="num">
                            <input
                              aria-label="Preț vechi"
                              size={8}
                              value={l.price}
                              onChange={(e) =>
                                setLine(i, { price: e.target.value })
                              }
                            />
                          </td>
                          <td className="num">
                            <input
                              aria-label="Preț nou"
                              size={8}
                              value={l.price2}
                              onChange={(e) =>
                                setLine(i, { price2: e.target.value })
                              }
                            />
                          </td>
                        </>
                      ) : (
                        <>
                          {kind === "prod_report" && (
                            <td className="num">
                              {l.role === "output" && (
                                <input
                                  aria-label="Preț planificat"
                                  size={8}
                                  value={l.price}
                                  onChange={(e) =>
                                    setLine(i, { price: e.target.value })
                                  }
                                />
                              )}
                            </td>
                          )}
                          <td className="num">
                            <input
                              aria-label="Suma"
                              size={10}
                              value={l.amount}
                              placeholder={
                                kind === "overhead" ||
                                (kind === "prod_report" &&
                                  (l.role === "output" ||
                                    l.role === "material"))
                                  ? "automat"
                                  : undefined
                              }
                              onChange={(e) =>
                                setLine(i, { amount: e.target.value })
                              }
                            />
                          </td>
                        </>
                      )}
                    </>
                  )}
                  <td>
                    {lines.length > 1 && (
                      <button
                        className="link"
                        onClick={() =>
                          setLines(lines.filter((_, k) => k !== i))
                        }
                      >
                        Șterge
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted">
            Sumele se calculează pe server unde e cazul (reevaluare,
            inventariere, uzura pe km); la OMVSD, suma goală = costul
            obiectului.
          </p>
          <div className="bar">
            <button
              className="b"
              onClick={() => setLines([...lines, blank(kind)])}
            >
              + Rând
            </button>
            {kind === "inventory" && (
              <button className="b" disabled={busy} onClick={fillInventory}>
                Încarcă din sold
              </button>
            )}
            {kind === "omvsd_amort" && (
              <button className="b" disabled={busy} onClick={fillAmortization}>
                Încarcă uzura lunară
              </button>
            )}
            <button className="b" disabled={busy} onClick={() => save(false)}>
              Salvează ciornă
            </button>
            <button
              className="b primary"
              disabled={busy}
              onClick={() => save(true)}
            >
              Salvează și înregistrează
            </button>
          </div>
        </details>
      )}
      <section>
        <h2>Acte</h2>
        <table className="grid">
          <thead>
            <tr>
              <th>Nr.</th>
              <th>Data</th>
              <th>Tip</th>
              <th className="num">Suma</th>
              <th>Stare</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {docs.length === 0 && (
              <tr>
                <td colSpan={6} className="muted">
                  Nu sunt acte. Apăsați „+ Act nou”.
                </td>
              </tr>
            )}
            {docs.map((d) => (
              <tr
                key={d.id}
                className={d.document_id === highlight ? "sel" : undefined}
                ref={
                  d.document_id === highlight
                    ? (el) => el?.scrollIntoView({ block: "center" })
                    : undefined
                }
              >
                <td>{d.doc_number}</td>
                <td>{day(d.doc_date)}</td>
                <td>{d.kind_label}</td>
                <td className="num">{money(d.total_amount)}</td>
                <td>
                  {d.is_posted
                    ? d.memo_posted
                      ? "Înregistrat (fără note)"
                      : "Înregistrat"
                    : "Ciornă"}
                </td>
                <td>
                  <button className="link" onClick={() => act(d, "preview")}>
                    Previzualizare
                  </button>
                  {editable &&
                    (d.is_posted ? (
                      <button
                        className="link"
                        disabled={busy}
                        onClick={() => act(d, "unpost")}
                      >
                        Anulează înregistrarea
                      </button>
                    ) : (
                      <>
                        <button
                          className="link"
                          disabled={busy}
                          onClick={() => act(d, "post")}
                        >
                          Înregistrează
                        </button>
                        <button
                          className="link"
                          disabled={busy}
                          onClick={() => act(d, "delete")}
                        >
                          Șterge
                        </button>
                      </>
                    ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {preview && (
          <table className="grid">
            <thead>
              <tr>
                <th>Dt</th>
                <th>Kt</th>
                <th className="num">Suma</th>
              </tr>
            </thead>
            <tbody>
              {preview.length === 0 && (
                <tr>
                  <td colSpan={3}>
                    Actul nu generează note contabile (doar mișcare de cantitate
                    / stare).
                  </td>
                </tr>
              )}
              {preview.map((p, i) => (
                <tr key={i}>
                  <td>{p.debit_account}</td>
                  <td>{p.credit_account}</td>
                  <td className="num">{money(p.amount)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}
