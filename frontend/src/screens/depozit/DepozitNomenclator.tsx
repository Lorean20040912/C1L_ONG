import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { useCatalogs } from "../../catalog/useCatalogs";
import { Checkbox } from "../../components/Checkbox";
import { today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";

interface Group {
  id: string;
  code: string;
  name: string;
  parent_id: string | null;
  stock_account_id: string | null;
  expense_account_id: string | null;
  income_account_id: string | null;
  markup_account_id: string | null;
}
interface Item {
  id: string;
  code: string;
  name: string;
  unit: string;
  group_id: string | null;
  item_kind: string;
  barcode: string | null;
  effective_account_id: string | null;
}
interface Warehouse {
  id: string;
  code: string;
  name: string;
  is_retail: boolean;
}
interface PriceType {
  id: string;
  name: string;
  is_retail: boolean;
}
interface Price {
  id: string;
  stock_item_id: string;
  price_type_id: string;
  valid_from: string;
  price: string;
}
const KINDS: [string, string][] = [
  ["material", "Material"],
  ["goods", "Marfă"],
  ["packaging", "Ambalaj"],
  ["omvsd", "OMVSD"],
  ["product", "Produs"],
  ["service", "Serviciu"],
];

/** Nomenclator (grupe cu conturi pe grupă, articole), depozite și prețuri — capitolul 6.1 din ghidul 1C. */
export function DepozitNomenclator() {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const base = `/organizations/${orgId}/depozit`;
  const editable = can(role, POSTING_ROLES);
  const [groups, setGroups] = useState<Group[]>([]);
  const [items, setItems] = useState<Item[]>([]);
  const [whs, setWhs] = useState<Warehouse[]>([]);
  const [types, setTypes] = useState<PriceType[]>([]);
  const [prices, setPrices] = useState<Price[]>([]);
  const [g, setG] = useState({
    code: "",
    name: "",
    parent: "",
    stock: "",
    expense: "",
    income: "",
    markup: "",
  });
  const [w, setW] = useState({ code: "", name: "", retail: false });
  const [t, setT] = useState({ name: "", retail: false });
  const [p, setP] = useState({ item: "", type: "", from: today(), price: "" });
  const { busy, error, info, run, setError } = useAction();

  const load = useCallback(() => {
    Promise.all([
      api<Group[]>(`${base}/groups`),
      api<Item[]>(`${base}/items`),
      api<Warehouse[]>(`${base}/warehouses`),
      api<PriceType[]>(`${base}/price-types`),
      api<Price[]>(`${base}/prices?current_on=${today()}`),
    ])
      .then(([a, b, c, d, e]) => {
        setGroups(a);
        setItems(b);
        setWhs(c);
        setTypes(d);
        setPrices(e);
      })
      .catch((x: Error) => setError(x.message));
  }, [base, setError]);
  useEffect(load, [load]);

  const accSelect = (
    label: string,
    value: string,
    onChange: (v: string) => void,
  ) => (
    <>
      <label>{label}</label>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="" />
        {catalogs.accounts.map((a) => (
          <option key={a.id} value={a.id}>
            {a.code} {a.name}
          </option>
        ))}
      </select>
    </>
  );
  const post = (path: string, body: unknown, ok: string, after?: () => void) =>
    run(async () => {
      await api(`${base}/${path}`, { method: "POST", body });
      after?.();
      load();
      return ok;
    });
  const patchItem = (it: Item, patch: Partial<Item>) =>
    run(async () => {
      await api(`${base}/items/${it.id}`, {
        method: "PUT",
        body: {
          group_id: it.group_id,
          item_kind: it.item_kind,
          barcode: it.barcode,
          ...patch,
        },
      });
      load();
      return "Articolul a fost actualizat.";
    });
  const groupName = (id: string | null) =>
    groups.find((x) => x.id === id)?.name ?? "";
  const accCode = (id: string | null) =>
    catalogs.accounts.find((a) => a.id === id)?.code ?? "";

  return (
    <>
      <h1>Nomenclator, depozite și prețuri</h1>
      <Messages error={error} info={info} />
      <ReadOnlyNote
        show={!editable}
        what="nomenclatorul nu se poate modifica"
      />
      <section>
        <h2>Grupe de nomenclator</h2>
        <table className="grid">
          <thead>
            <tr>
              <th>Cod</th>
              <th>Denumire</th>
              <th>Părinte</th>
              <th>Cont stoc</th>
              <th>Cont cheltuieli</th>
              <th>Cont venituri</th>
              <th>Adaos</th>
            </tr>
          </thead>
          <tbody>
            {groups.length === 0 && (
              <tr>
                <td colSpan={7} className="muted">
                  Nu sunt grupe: contul se alege pe fiecare articol.
                </td>
              </tr>
            )}
            {groups.map((x) => (
              <tr key={x.id}>
                <td>{x.code}</td>
                <td>{x.name}</td>
                <td>{groupName(x.parent_id)}</td>
                <td>{accCode(x.stock_account_id)}</td>
                <td>{accCode(x.expense_account_id)}</td>
                <td>{accCode(x.income_account_id)}</td>
                <td>{accCode(x.markup_account_id)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {editable && (
          <details className="add">
            <summary>+ Grupă nouă</summary>
            <div className="form">
              <label>Cod</label>
              <input
                value={g.code}
                onChange={(e) => setG({ ...g, code: e.target.value })}
              />
              <label>Denumire</label>
              <input
                value={g.name}
                onChange={(e) => setG({ ...g, name: e.target.value })}
              />
              <label>Grupa părinte</label>
              <select
                value={g.parent}
                onChange={(e) => setG({ ...g, parent: e.target.value })}
              >
                <option value="" />
                {groups.map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.code} {x.name}
                  </option>
                ))}
              </select>
              {accSelect("Cont de stoc", g.stock, (v) =>
                setG({ ...g, stock: v }),
              )}
              {accSelect("Cont de cheltuieli", g.expense, (v) =>
                setG({ ...g, expense: v }),
              )}
              {accSelect("Cont de venituri", g.income, (v) =>
                setG({ ...g, income: v }),
              )}
              {accSelect("Cont de adaos", g.markup, (v) =>
                setG({ ...g, markup: v }),
              )}
              <button
                className="b primary"
                disabled={busy || !g.code || !g.name}
                onClick={() =>
                  post(
                    "groups",
                    {
                      code: g.code,
                      name: g.name,
                      parent_id: g.parent || null,
                      stock_account_id: g.stock || null,
                      expense_account_id: g.expense || null,
                      income_account_id: g.income || null,
                      markup_account_id: g.markup || null,
                    },
                    "Grupa a fost adăugată.",
                    () =>
                      setG({
                        code: "",
                        name: "",
                        parent: "",
                        stock: "",
                        expense: "",
                        income: "",
                        markup: "",
                      }),
                  )
                }
              >
                Adaugă grupa
              </button>
            </div>
          </details>
        )}
      </section>
      <section>
        <h2>Articole</h2>
        <table className="grid">
          <thead>
            <tr>
              <th>Cod</th>
              <th>Denumire</th>
              <th>UM</th>
              <th>Tip</th>
              <th>Grupa</th>
              <th>Cont efectiv</th>
            </tr>
          </thead>
          <tbody>
            {items.map((it) => (
              <tr key={it.id}>
                <td>{it.code}</td>
                <td>{it.name}</td>
                <td>{it.unit}</td>
                <td>
                  <select
                    aria-label="Tip"
                    disabled={!editable}
                    value={it.item_kind}
                    onChange={(e) =>
                      patchItem(it, { item_kind: e.target.value })
                    }
                  >
                    {KINDS.map(([v, l]) => (
                      <option key={v} value={v}>
                        {l}
                      </option>
                    ))}
                  </select>
                </td>
                <td>
                  <select
                    aria-label="Grupa"
                    disabled={!editable}
                    value={it.group_id ?? ""}
                    onChange={(e) =>
                      patchItem(it, { group_id: e.target.value || null })
                    }
                  >
                    <option value="" />
                    {groups.map((x) => (
                      <option key={x.id} value={x.id}>
                        {x.name}
                      </option>
                    ))}
                  </select>
                </td>
                <td>{accCode(it.effective_account_id)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="muted">
          Articolele noi se adaugă din „Acte de stoc”; contul articolului vine
          din grupă dacă nu e ales explicit.
        </p>
      </section>
      <section>
        <h2>Depozite</h2>
        <ul>
          {whs.map((x) => (
            <li key={x.id}>
              {x.code} — {x.name}
              {x.is_retail ? " (amănunt)" : ""}
            </li>
          ))}
        </ul>
        {whs.length === 0 && (
          <p className="muted">
            Nu sunt depozite: stocurile se țin fără depozit.
          </p>
        )}
        {editable && (
          <details className="add">
            <summary>+ Depozit nou</summary>
            <div className="form">
              <label>Cod</label>
              <input
                value={w.code}
                onChange={(e) => setW({ ...w, code: e.target.value })}
              />
              <label>Denumire</label>
              <input
                value={w.name}
                onChange={(e) => setW({ ...w, name: e.target.value })}
              />
              <Checkbox
                checked={w.retail}
                onChange={(e) => setW({ ...w, retail: e.target.checked })}
                label="Depozit în amănunt"
              />
              <button
                className="b"
                disabled={busy || !w.code || !w.name}
                onClick={() =>
                  post(
                    "warehouses",
                    { code: w.code, name: w.name, is_retail: w.retail },
                    "Depozitul a fost adăugat.",
                    () => setW({ code: "", name: "", retail: false }),
                  )
                }
              >
                Adaugă depozitul
              </button>
            </div>
          </details>
        )}
      </section>
      <section>
        <h2>Prețuri</h2>
        <table className="grid">
          <thead>
            <tr>
              <th>Articol</th>
              <th>Tip de preț</th>
              <th>În vigoare din</th>
              <th className="num">Preț</th>
            </tr>
          </thead>
          <tbody>
            {prices.length === 0 && (
              <tr>
                <td colSpan={4} className="muted">
                  Nu sunt prețuri stabilite.
                </td>
              </tr>
            )}
            {prices.map((x) => (
              <tr key={x.id}>
                <td>{items.find((i) => i.id === x.stock_item_id)?.name}</td>
                <td>{types.find((i) => i.id === x.price_type_id)?.name}</td>
                <td>{x.valid_from}</td>
                <td className="num">{x.price}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {editable && (
          <details className="add">
            <summary>+ Preț sau tip de preț nou</summary>
            <>
              <div className="form">
                <label>Tip de preț nou</label>
                <input
                  value={t.name}
                  onChange={(e) => setT({ ...t, name: e.target.value })}
                />
                <Checkbox
                  checked={t.retail}
                  onChange={(e) => setT({ ...t, retail: e.target.checked })}
                  label="Preț cu amănuntul"
                />
                <button
                  className="b"
                  disabled={busy || !t.name}
                  onClick={() =>
                    post(
                      "price-types",
                      { name: t.name, is_retail: t.retail },
                      "Tipul de preț a fost adăugat.",
                      () => setT({ name: "", retail: false }),
                    )
                  }
                >
                  Adaugă tipul
                </button>
              </div>
              <div className="form">
                <label>Articol</label>
                <select
                  value={p.item}
                  onChange={(e) => setP({ ...p, item: e.target.value })}
                >
                  <option value="" />
                  {items.map((i) => (
                    <option key={i.id} value={i.id}>
                      {i.code} — {i.name}
                    </option>
                  ))}
                </select>
                <label>Tip de preț</label>
                <select
                  value={p.type}
                  onChange={(e) => setP({ ...p, type: e.target.value })}
                >
                  <option value="" />
                  {types.map((i) => (
                    <option key={i.id} value={i.id}>
                      {i.name}
                    </option>
                  ))}
                </select>
                <label>Din data</label>
                <input
                  type="date"
                  value={p.from}
                  onChange={(e) =>
                    e.target.value && setP({ ...p, from: e.target.value })
                  }
                />
                <label>Preț</label>
                <input
                  value={p.price}
                  onChange={(e) => setP({ ...p, price: e.target.value })}
                />
                <button
                  className="b primary"
                  disabled={busy || !p.item || !p.type || !p.price}
                  onClick={() =>
                    post(
                      "prices",
                      {
                        stock_item_id: p.item,
                        price_type_id: p.type,
                        valid_from: p.from,
                        price: p.price.replace(",", "."),
                      },
                      "Prețul a fost stabilit.",
                      () => setP({ ...p, price: "" }),
                    )
                  }
                >
                  Stabilește prețul
                </button>
              </div>
            </>
          </details>
        )}
      </section>
    </>
  );
}
