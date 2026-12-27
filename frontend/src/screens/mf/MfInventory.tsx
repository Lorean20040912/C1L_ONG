import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { api, openFile } from "../../api/client";
import { day, money, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";
import { decimal } from "../ffx/common";
import { PostingView } from "../PostingView";

type Named = { id: string; name?: string; full_name?: string };
type Doc = {
  id: string;
  kind: string;
  kind_label: string;
  number: string;
  doc_date: string;
  status: string;
  amount: string | null;
  note: string | null;
  inventory_no: string | null;
  asset_name: string | null;
  document_id: string | null;
  payload: Record<string, unknown> | null;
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
  actual_department_id: string | null;
  actual_person_id: string | null;
  actual_location: string | null;
  condition: string | null;
  note: string | null;
};
type Inventory = Doc & { lines: Line[] };

const STATUS: Record<string, string> = {
  draft: "în lucru",
  posted: "închisă",
  cancelled: "anulată",
};
const CONDITIONS = ["bună", "de reparat", "uzată", "inutilizabilă"];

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

const label = (n: Named) => n.full_name ?? n.name ?? "";
const P = (d: Doc, k: string) => (d.payload?.[k] as string | undefined) ?? "";

function openInventory(
  openTab: ReturnType<typeof useShell>["openTab"],
  d: { id: string; number: string },
) {
  openTab({
    id: `mf-inv:${d.id}`,
    title: `Inventarierea ${d.number}`,
    kind: "mf-inventory-doc",
    params: { id: d.id },
  });
}

/** Lista inventarierilor MF / ANM (ca jurnalul de documente din 1C) și crearea uneia noi; fiecare inventariere se
 *  deschide în fila ei. */
export function MfInventory() {
  const { orgId, role, openTab } = useShell();
  const editable = can(role, POSTING_ROLES);
  const [reload, setReload] = useState(0);
  const docs = useList<Doc>("/mf/documents?kind=inventory", reload);
  const depts = useList<Named>("/departments");
  const people = useList<Named>("/persons");
  const [showNew, setShowNew] = useState(false);
  const [f, setF] = useState({
    kind: "mf",
    date: today(),
    dept: "",
    person: "",
    orderNo: "",
    orderDate: "",
    chair: "",
    members: "",
  });
  const [q, setQ] = useState("");
  const { busy, error, info, run } = useAction();
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) =>
    setF((s) => ({ ...s, [k]: e.target.value }));

  const create = () =>
    run(async () => {
      const inv = await api<Inventory>(
        `/organizations/${orgId}/mf/inventories`,
        {
          method: "POST",
          body: {
            doc_date: f.date,
            asset_kind: f.kind,
            department_id: f.dept || null,
            person_id: f.person || null,
            order_no: f.orderNo || null,
            order_date: f.orderDate || null,
            chair: f.chair || null,
            members: f.members.split("\n").map((x) => x.trim()),
          },
        },
      );
      setReload((n) => n + 1);
      setShowNew(false);
      openInventory(openTab, inv);
      return `Lista ${inv.number} a fost generată: ${inv.lines.length} obiecte din evidență.`;
    });

  const rows = docs.filter(
    (d) =>
      !q.trim() ||
      `${d.number} ${P(d, "commission")} ${d.note ?? ""}`
        .toLowerCase()
        .includes(q.trim().toLowerCase()),
  );

  return (
    <div className="hub">
      <div className="hub-head">
        <h1>Inventarierea mijloacelor fixe și ANM</h1>
        <span className="grow" />
        {editable && (
          <button className="b primary" onClick={() => setShowNew((v) => !v)}>
            + Inventariere nouă
          </button>
        )}
      </div>
      <ReadOnlyNote
        show={!editable}
        what="inventarierea o conduce contabilul sau contabilul-șef"
      />
      <Messages error={error} info={info} />
      {showNew && editable && (
        <section className="inv-new">
          <h3>Inventariere nouă</h3>
          <p className="muted small">
            Lista se completează automat cu toate obiectele din evidență (după
            filtrele alese). Comisia bifează apoi ce a găsit; la închidere
            lipsurile se casează, iar plusurile intră în evidență.
          </p>
          <div className="form two">
            <label htmlFor="n-kind">Ce se inventariază</label>
            <select id="n-kind" value={f.kind} onChange={set("kind")}>
              <option value="mf">Mijloace fixe</option>
              <option value="anm">Active nemateriale</option>
            </select>
            <label htmlFor="n-date">Data inventarierii</label>
            <input
              id="n-date"
              type="date"
              value={f.date}
              max={today()}
              onChange={set("date")}
            />
            <label htmlFor="n-dept">Subdiviziunea</label>
            <select id="n-dept" value={f.dept} onChange={set("dept")}>
              <option value="">— toate —</option>
              {depts.map((d) => (
                <option key={d.id} value={d.id}>
                  {label(d)}
                </option>
              ))}
            </select>
            <label htmlFor="n-person">Gestionarul</label>
            <select id="n-person" value={f.person} onChange={set("person")}>
              <option value="">— toți —</option>
              {people.map((d) => (
                <option key={d.id} value={d.id}>
                  {label(d)}
                </option>
              ))}
            </select>
            <label htmlFor="n-order">Ordinul nr. / data</label>
            <span className="inline">
              <input
                id="n-order"
                className="short"
                value={f.orderNo}
                onChange={set("orderNo")}
              />
              <input
                type="date"
                aria-label="Data ordinului"
                value={f.orderDate}
                onChange={set("orderDate")}
              />
            </span>
            <label htmlFor="n-chair">Președintele comisiei</label>
            <input id="n-chair" value={f.chair} onChange={set("chair")} />
            <label htmlFor="n-members">Membrii comisiei</label>
            <textarea
              id="n-members"
              rows={3}
              placeholder="câte unul pe rând"
              value={f.members}
              onChange={set("members")}
            />
          </div>
          <div className="bar">
            <button className="b primary" disabled={busy} onClick={create}>
              Generează lista de inventariere
            </button>
            <button className="b" onClick={() => setShowNew(false)}>
              Renunță
            </button>
          </div>
        </section>
      )}
      <div className="hub-filters">
        <input
          className="search"
          placeholder="🔍 Caută: număr, comisie"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
      </div>
      <table className="grid hover">
        <thead>
          <tr>
            <th>Numărul</th>
            <th>Data</th>
            <th>Ce</th>
            <th>Comisia</th>
            <th>Starea</th>
            <th>Rezultatul</th>
            <th className="num">Valoarea de intrare</th>
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && (
            <tr>
              <td colSpan={7} className="muted">
                Nu sunt inventarieri. Apăsați „+ Inventariere nouă”.
              </td>
            </tr>
          )}
          {rows.map((d) => (
            <tr
              key={d.id}
              className="clickable"
              onClick={() => openInventory(openTab, d)}
            >
              <td>
                <b>{d.number}</b>
              </td>
              <td>{day(d.doc_date)}</td>
              <td>
                {P(d, "asset_kind") === "anm"
                  ? "Active nemateriale"
                  : "Mijloace fixe"}
              </td>
              <td>{P(d, "commission") || "—"}</td>
              <td>
                <span className={`st st-inv-${d.status}`}>
                  {STATUS[d.status] ?? d.status}
                </span>
              </td>
              <td className="small">
                {d.status === "posted"
                  ? `lipsă ${d.payload?.missing ?? 0} · plus ${d.payload?.surplus ?? 0} · mutate ${d.payload?.relocated ?? 0}`
                  : ""}
              </td>
              <td className="num">{money(d.amount ?? "0")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** O inventariere deschisă în fila ei: antetul (ordinul, comisia), lista de inventariere cu constatările comisiei,
 *  excedentul, închiderea cu înregistrarea diferențelor și documentele create pe baza ei, cu Dt/Kt. */
export function MfInventoryDoc({ id }: { id: string }) {
  const { orgId, role } = useShell();
  const editable = can(role, POSTING_ROLES);
  const base = `/organizations/${orgId}/mf/inventories/${id}`;
  const [inv, setInv] = useState<Inventory | null>(null);
  const [children, setChildren] = useState<Doc[]>([]);
  const [openDoc, setOpenDoc] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  const [q, setQ] = useState("");
  const [ngo, setNgo] = useState(false);
  const depts = useList<Named>("/departments");
  const people = useList<Named>("/persons");
  const { busy, error, info, run, setError } = useAction();
  const [head, setHead] = useState({
    orderNo: "",
    orderDate: "",
    chair: "",
    members: "",
    note: "",
  });
  const [sur, setSur] = useState({ desc: "", value: "", location: "" });
  const [acc, setAcc] = useState({ deficit: "", surplus: "" });

  const load = useCallback(
    () =>
      api<Inventory>(base)
        .then((d) => {
          setInv(d);
          setHead({
            orderNo: P(d, "order_no"),
            orderDate: P(d, "order_date"),
            chair: P(d, "chair"),
            members: ((d.payload?.members as string[]) ?? []).join("\n"),
            note: d.note ?? "",
          });
          if (d.status === "posted")
            api<Doc[]>(`${base}/children`)
              .then(setChildren)
              .catch(() => setChildren([]));
          else setChildren([]);
        })
        .catch((e: Error) => setError(e.message)),
    [base, setError],
  );
  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    api<{ entity_type: string }>(`/organizations/${orgId}/info`)
      .then((i) => setNgo(String(i.entity_type).startsWith("ngo")))
      .catch(() => undefined);
  }, [orgId]);

  const draft = inv?.status === "draft" && editable;
  const lines = useMemo(() => inv?.lines ?? [], [inv]);
  const stats = useMemo(() => {
    const own = lines.filter((l) => !l.surplus);
    const missing = own.filter((l) => l.found === false);
    const surplus = lines.filter((l) => l.surplus);
    const sum = (ls: Line[], k: "book_cost" | "surplus_value") =>
      ls.reduce((t, l) => t + Number(l[k] || 0), 0);
    return {
      total: own.length,
      found: own.filter((l) => l.found === true).length,
      pending: own.filter((l) => l.found === null).length,
      missing: missing.length,
      missingSum: sum(missing, "book_cost"),
      surplus: surplus.length,
      surplusSum: sum(surplus, "surplus_value"),
      moved: own.filter(
        (l) =>
          l.found &&
          (l.actual_department_id || l.actual_person_id || l.actual_location),
      ).length,
    };
  }, [lines]);

  const patch = (line: Line, body: Partial<Line>) =>
    run(async () => {
      const upd = await api<Line>(`${base}/lines/${line.id}`, {
        method: "PATCH",
        body,
      });
      setInv((s) =>
        s
          ? { ...s, lines: s.lines.map((l) => (l.id === upd.id ? upd : l)) }
          : s,
      );
    });
  const markAll = (found: boolean | null) =>
    run(async () => {
      setInv(
        await api<Inventory>(`${base}/mark-all`, {
          method: "POST",
          body: { found },
        }),
      );
      return found ? "Toate obiectele nemarcate au fost marcate „găsit”." : "";
    });
  const saveHead = () =>
    run(async () => {
      setInv(
        await api<Inventory>(`${base}/header`, {
          method: "PUT",
          body: {
            order_no: head.orderNo || null,
            order_date: head.orderDate || null,
            chair: head.chair || null,
            members: head.members.split("\n"),
            note: head.note || null,
          },
        }),
      );
      return "Antetul a fost salvat.";
    });
  const addSurplus = () =>
    run(async () => {
      if (!sur.desc.trim() || !(Number(decimal(sur.value)) > 0))
        throw new Error("Indicați denumirea și valoarea justă a obiectului");
      await api(`${base}/surplus`, {
        method: "POST",
        body: {
          description: sur.desc.trim(),
          surplus_value: decimal(sur.value),
          actual_location: sur.location || null,
        },
      });
      setSur({ desc: "", value: "", location: "" });
      await load();
      return "Plusul a fost adăugat în listă.";
    });
  const delSurplus = (l: Line) =>
    run(async () => {
      await api(`${base}/lines/${l.id}`, { method: "DELETE" });
      await load();
    });
  const close = () =>
    run(async () => {
      if (
        !window.confirm(
          `Închideți inventarierea? Se vor înregistra: ${stats.missing} lipsuri (casare), ${stats.surplus} plusuri (intrare), ${stats.moved} mutări.`,
        )
      )
        return "";
      setInv(
        await api<Inventory>(`${base}/close`, {
          method: "POST",
          body: {
            deficit_account: acc.deficit || null,
            surplus_account: acc.surplus || null,
          },
        }),
      );
      await load();
      return "Inventarierea a fost închisă; diferențele au fost înregistrate.";
    });
  const reopen = () =>
    run(async () => {
      if (
        !window.confirm(
          "Redeschideți inventarierea? Casările și intrările create la închidere se anulează; constatările rămân.",
        )
      )
        return "";
      setInv(await api<Inventory>(`${base}/reopen`, { method: "POST" }));
      await load();
      return "Inventarierea este din nou în lucru.";
    });
  const cancelDoc = () =>
    run(async () => {
      if (!window.confirm("Anulați inventarierea?")) return "";
      await api(`/organizations/${orgId}/mf/documents/${id}/cancel`, {
        method: "POST",
      });
      await load();
      return "Inventarierea a fost anulată.";
    });

  if (!inv) return <Messages error={error} info={info} />;
  const norm = (x: string) =>
    x
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase();
  const shown = lines.filter((l) => {
    if (filter === "pending" && (l.surplus || l.found !== null)) return false;
    if (filter === "missing" && (l.surplus || l.found !== false)) return false;
    if (filter === "surplus" && !l.surplus) return false;
    if (q.trim() && !norm(l.description).includes(norm(q.trim()))) return false;
    return true;
  });
  const deficitChoices = ngo
    ? ["717", "716", "718", "7144"]
    : ["7144", "721.2"];
  const surplusChoices = ngo ? ["617", "6124"] : ["6124"];

  return (
    <div className="hub inv-doc">
      <div className="hub-head">
        <h1>
          Inventarierea {inv.number}{" "}
          <span className="muted">din {day(inv.doc_date)}</span>
        </h1>
        <span className={`st st-inv-${inv.status}`}>
          {STATUS[inv.status] ?? inv.status}
        </span>
        <span className="grow" />
        <button
          className="b"
          onClick={() =>
            openFile(`/organizations/${orgId}/mf/documents/${id}/print`)
          }
        >
          🖨 Lista INV-1
        </button>
        {editable && inv.status === "posted" && (
          <button className="b" disabled={busy} onClick={reopen}>
            ↺ Redeschide
          </button>
        )}
        {editable && inv.status === "draft" && (
          <button className="b" disabled={busy} onClick={cancelDoc}>
            Anulează
          </button>
        )}
      </div>
      <ReadOnlyNote
        show={!editable}
        what="inventarierea o conduce contabilul sau contabilul-șef"
      />
      <Messages error={error} info={info} />

      <details className="inv-head" open={inv.status === "draft"}>
        <summary>
          Ordinul și comisia: {P(inv, "commission") || "necompletat"}
          {P(inv, "order_no") ? ` · ordinul nr. ${P(inv, "order_no")}` : ""}
        </summary>
        <div className="form two">
          <label htmlFor="h-order">Ordinul nr. / data</label>
          <span className="inline">
            <input
              id="h-order"
              className="short"
              disabled={!draft}
              value={head.orderNo}
              onChange={(e) => setHead({ ...head, orderNo: e.target.value })}
            />
            <input
              type="date"
              aria-label="Data ordinului"
              disabled={!draft}
              value={head.orderDate}
              onChange={(e) => setHead({ ...head, orderDate: e.target.value })}
            />
          </span>
          <label htmlFor="h-chair">Președintele comisiei</label>
          <input
            id="h-chair"
            disabled={!draft}
            value={head.chair}
            onChange={(e) => setHead({ ...head, chair: e.target.value })}
          />
          <label htmlFor="h-members">Membrii comisiei</label>
          <textarea
            id="h-members"
            rows={3}
            disabled={!draft}
            placeholder="câte unul pe rând"
            value={head.members}
            onChange={(e) => setHead({ ...head, members: e.target.value })}
          />
          <label htmlFor="h-note">Nota</label>
          <input
            id="h-note"
            disabled={!draft}
            value={head.note}
            onChange={(e) => setHead({ ...head, note: e.target.value })}
          />
        </div>
        {draft && (
          <div className="bar">
            <button className="b" disabled={busy} onClick={saveHead}>
              Salvează antetul
            </button>
          </div>
        )}
      </details>

      <div className="inv-stats">
        <span>
          În evidență: <b>{stats.total}</b>
        </span>
        <span className="ok">
          Găsite: <b>{stats.found}</b>
        </span>
        <span className={stats.pending ? "warn" : ""}>
          Nemarcate: <b>{stats.pending}</b>
        </span>
        <span className={stats.missing ? "bad" : ""}>
          Lipsă: <b>{stats.missing}</b> ({money(String(stats.missingSum))} lei)
        </span>
        <span>
          Plusuri: <b>{stats.surplus}</b> ({money(String(stats.surplusSum))}{" "}
          lei)
        </span>
        <span>
          Mutate: <b>{stats.moved}</b>
        </span>
      </div>

      <div className="hub-filters">
        <div className="chips">
          {[
            ["", "Toate"],
            ["pending", "Nemarcate"],
            ["missing", "Lipsă"],
            ["surplus", "Plusuri"],
          ].map(([k, t]) => (
            <button
              key={k}
              className={`chip${filter === k ? " on" : ""}`}
              onClick={() => setFilter(k)}
            >
              {t}
            </button>
          ))}
        </div>
        {draft && (
          <>
            <button
              className="b"
              disabled={busy || !stats.pending}
              onClick={() => markAll(true)}
            >
              ✓ Toate nemarcate — găsite
            </button>
            <button className="b" disabled={busy} onClick={() => markAll(null)}>
              Golește constatările
            </button>
          </>
        )}
        <span className="grow" />
        <input
          className="search"
          placeholder="🔍 nr. inventar, denumire"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
      </div>

      <table className="grid inv-table">
        <thead>
          <tr>
            <th>Nr.</th>
            <th>Obiectul (nr. inventar, denumire)</th>
            <th className="num">Valoarea de intrare</th>
            <th className="num">Valoarea de bilanț</th>
            <th>Efectiv</th>
            <th>Starea</th>
            <th>Unde se află de fapt</th>
            <th>Mențiuni</th>
          </tr>
        </thead>
        <tbody>
          {shown.length === 0 && (
            <tr>
              <td colSpan={8} className="muted">
                Niciun rând pentru filtrul ales.
              </td>
            </tr>
          )}
          {shown.map((l) => (
            <tr
              key={l.id}
              className={
                l.surplus
                  ? "row-plus"
                  : l.found === false
                    ? "row-minus"
                    : l.found
                      ? "row-ok"
                      : ""
              }
            >
              <td>{l.position}</td>
              <td>
                {l.description}
                {l.surplus && <span className="st st-plus">plus</span>}
              </td>
              <td className="num">
                {l.surplus ? "" : money(l.book_cost ?? "0")}
              </td>
              <td className="num">
                {l.surplus ? (
                  draft ? (
                    <input
                      className="num short"
                      aria-label="Valoarea justă"
                      defaultValue={l.surplus_value ?? ""}
                      onBlur={(e) =>
                        decimal(e.target.value) !== (l.surplus_value ?? "") &&
                        patch(l, { surplus_value: decimal(e.target.value) })
                      }
                    />
                  ) : (
                    money(l.surplus_value ?? "0")
                  )
                ) : (
                  money(
                    String(
                      Number(l.book_cost || 0) -
                        Number(l.book_accumulated || 0),
                    ),
                  )
                )}
              </td>
              <td className="nowrap">
                {l.surplus ? (
                  draft ? (
                    <button
                      className="b small"
                      onClick={() => delSurplus(l)}
                      title="Șterge rândul de plus"
                    >
                      × șterge
                    </button>
                  ) : (
                    "plus"
                  )
                ) : draft ? (
                  <span className="seg">
                    <button
                      className={l.found === true ? "on ok" : ""}
                      onClick={() =>
                        patch(l, { found: l.found === true ? null : true })
                      }
                    >
                      ✓ Găsit
                    </button>
                    <button
                      className={l.found === false ? "on bad" : ""}
                      onClick={() =>
                        patch(l, { found: l.found === false ? null : false })
                      }
                    >
                      ✗ Lipsă
                    </button>
                  </span>
                ) : l.found === true ? (
                  "găsit"
                ) : l.found === false ? (
                  <b className="bad">lipsă</b>
                ) : (
                  "—"
                )}
              </td>
              <td>
                {draft ? (
                  <select
                    aria-label="Starea"
                    value={l.condition ?? ""}
                    onChange={(e) =>
                      patch(l, { condition: e.target.value || null })
                    }
                  >
                    <option value="">—</option>
                    {CONDITIONS.map((c) => (
                      <option key={c}>{c}</option>
                    ))}
                  </select>
                ) : (
                  (l.condition ?? "")
                )}
              </td>
              <td>
                {draft && l.found !== false ? (
                  <span className="inline">
                    <select
                      aria-label="Subdiviziunea reală"
                      value={l.actual_department_id ?? ""}
                      onChange={(e) =>
                        patch(l, {
                          actual_department_id: e.target.value || null,
                        })
                      }
                    >
                      <option value="">— aceeași subdiviziune —</option>
                      {depts.map((d) => (
                        <option key={d.id} value={d.id}>
                          {label(d)}
                        </option>
                      ))}
                    </select>
                    <select
                      aria-label="Gestionarul real"
                      value={l.actual_person_id ?? ""}
                      onChange={(e) =>
                        patch(l, { actual_person_id: e.target.value || null })
                      }
                    >
                      <option value="">— același gestionar —</option>
                      {people.map((d) => (
                        <option key={d.id} value={d.id}>
                          {label(d)}
                        </option>
                      ))}
                    </select>
                    <input
                      aria-label="Amplasarea reală"
                      placeholder="amplasarea"
                      defaultValue={l.actual_location ?? ""}
                      onBlur={(e) =>
                        (e.target.value || null) !== l.actual_location &&
                        patch(l, { actual_location: e.target.value || null })
                      }
                    />
                  </span>
                ) : (
                  [
                    depts.find((d) => d.id === l.actual_department_id),
                    people.find((d) => d.id === l.actual_person_id),
                  ]
                    .filter(Boolean)
                    .map((d) => label(d as Named))
                    .concat(l.actual_location ? [l.actual_location] : [])
                    .join(", ")
                )}
              </td>
              <td>
                {draft ? (
                  <input
                    aria-label="Mențiuni"
                    defaultValue={l.note ?? ""}
                    onBlur={(e) =>
                      (e.target.value || null) !== l.note &&
                      patch(l, { note: e.target.value || null })
                    }
                  />
                ) : (
                  (l.note ?? "")
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {draft && (
        <section className="inv-plus">
          <h3>Plus la inventariere (obiect găsit, care nu e în evidență)</h3>
          <div className="bar">
            <input
              aria-label="Denumirea obiectului găsit"
              placeholder="Denumirea obiectului"
              value={sur.desc}
              onChange={(e) => setSur({ ...sur, desc: e.target.value })}
            />
            <input
              aria-label="Valoarea justă, lei"
              className="num short"
              placeholder="valoarea justă"
              value={sur.value}
              onChange={(e) => setSur({ ...sur, value: e.target.value })}
            />
            <input
              aria-label="Amplasarea"
              placeholder="amplasarea"
              value={sur.location}
              onChange={(e) => setSur({ ...sur, location: e.target.value })}
            />
            <button className="b" disabled={busy} onClick={addSurplus}>
              + Adaugă plusul
            </button>
          </div>
        </section>
      )}

      {draft && (
        <section className="inv-close">
          <h3>Închiderea inventarierii</h3>
          <ul className="small">
            <li>
              Lipsurile se casează la valoarea de bilanț: Dt{" "}
              <select
                aria-label="Contul pentru lipsuri"
                value={acc.deficit}
                onChange={(e) => setAcc({ ...acc, deficit: e.target.value })}
              >
                <option value="">
                  {deficitChoices[0]} (implicit din politica contabilă)
                </option>
                {deficitChoices.slice(1).map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>{" "}
              — Kt 123 (amortizarea se închide Dt 124 — Kt 123)
              {ngo ? "; pentru obiectele cu fond — din fondul 341" : ""}.
            </li>
            <li>
              Plusurile intră în investiții la valoarea justă: Dt 121 — Kt{" "}
              <select
                aria-label="Contul pentru plusuri"
                value={acc.surplus}
                onChange={(e) => setAcc({ ...acc, surplus: e.target.value })}
              >
                <option value="">
                  {surplusChoices[0]} (implicit din politica contabilă)
                </option>
                {surplusChoices.slice(1).map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>
              ; apoi se dau în exploatare din fila „Mijloace fixe”.
            </li>
            <li>Mutările constatate se trec pe fișele obiectelor.</li>
          </ul>
          <button
            className="b primary"
            disabled={busy || stats.pending > 0}
            title={
              stats.pending
                ? "Marcați întâi toate obiectele (găsit / lipsă)"
                : undefined
            }
            onClick={close}
          >
            ✓ Închide inventarierea și înregistrează diferențele
          </button>
          {stats.pending > 0 && (
            <span className="muted small">
              {" "}
              mai sunt {stats.pending} obiecte nemarcate
            </span>
          )}
        </section>
      )}

      {inv.status === "posted" && (
        <section className="inv-children">
          <h3>Documente create pe baza inventarierii</h3>
          {children.length === 0 ? (
            <p className="muted">
              Nu au fost diferențe de înregistrat (fără lipsuri și plusuri).
            </p>
          ) : (
            <table className="grid">
              <thead>
                <tr>
                  <th>Documentul</th>
                  <th>Obiectul</th>
                  <th className="num">Suma</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {children.map((c) => (
                  <Fragment key={c.id}>
                    <tr>
                      <td>
                        {c.kind_label} nr. {c.number}
                        {c.status === "cancelled" ? " (anulat)" : ""}
                      </td>
                      <td>
                        {c.inventory_no} {c.asset_name}
                      </td>
                      <td className="num">{money(c.amount ?? "0")}</td>
                      <td>
                        {c.document_id && (
                          <button
                            className="b small"
                            onClick={() =>
                              setOpenDoc(openDoc === c.id ? null : c.id)
                            }
                          >
                            Dt/Kt
                          </button>
                        )}
                      </td>
                    </tr>
                    {openDoc === c.id && c.document_id && (
                      <tr>
                        <td colSpan={4}>
                          <PostingView
                            route="documents"
                            documentId={c.document_id}
                            title=""
                            compact
                          />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}
    </div>
  );
}
