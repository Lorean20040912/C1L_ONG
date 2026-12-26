import { useState } from "react";
import { api } from "../api/client";
import { day, money, today } from "../lib/format";
import { useAction } from "../lib/useAction";
import { Messages } from "./admin/Messages";
import { POSTING_ROLES, can, useShell } from "../shell/tabs";
import { Tabs, useOrgApi } from "./l8/ui";

interface Member {
  id: string;
  full_name: string;
  idnp: string | null;
  role: "head" | "member";
  share_percent: string;
  joined_on: string;
  left_on: string | null;
  iban: string | null;
}
interface Members {
  members: Member[];
  active_share: string;
  warning: string | null;
}
interface Harvest {
  id: string;
  harvest_date: string;
  crop: string;
  plot: string | null;
  area_ha: string | null;
  quantity: string;
  unit: string;
}
interface Harvests {
  harvests: Harvest[];
  by_crop: { crop: string; unit: string; quantity: string; area_ha: string; yield_per_ha: string | null }[];
}
interface Distribution {
  year: number;
  income: string;
  deductible_expense: string;
  taxable_income: string;
  tax_rate: string;
  tax_legal_basis: string | null;
  income_tax: string;
  net_income: string;
  shares: { member_id: string; full_name: string; share_percent: string; days: number; weight: string; amount: string }[];
  warning: string | null;
}

const EMPTY_MEMBER = { full_name: "", idnp: "", role: "member", share_percent: "", joined_on: today(), left_on: "", iban: "" };
const EMPTY_HARVEST = { harvest_date: today(), crop: "", plot: "", area_ha: "", quantity: "", unit: "kg" };
const blank = (o: Record<string, string>) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, v === "" ? null : v]));

/** Gospodăria țărănească (de fermier): membrii, recolta și repartizarea venitului net după cota-parte. */
export function GtHousehold() {
  const { orgId, role } = useShell();
  const [tab, setTab] = useState("members");
  const [year, setYear] = useState(new Date().getFullYear());
  const [member, setMember] = useState(EMPTY_MEMBER);
  const [harvest, setHarvest] = useState(EMPTY_HARVEST);
  const members = useOrgApi<Members>("/gt/members");
  const harvests = useOrgApi<Harvests>(`/gt/harvests?year=${year}`, [year]);
  const dist = useOrgApi<Distribution>(tab === "distribution" ? `/gt/distribution?year=${year}` : null, [tab, year]);
  const { busy, error, run } = useAction();
  const base = `/organizations/${orgId}/gt`;
  const editable = can(role, POSTING_ROLES);

  const addMember = () =>
    run(async () => {
      await api(`${base}/members`, { method: "POST", body: blank(member) });
      setMember(EMPTY_MEMBER);
      await members.reload();
    });
  const addHarvest = () =>
    run(async () => {
      await api(`${base}/harvests`, { method: "POST", body: blank(harvest) });
      setHarvest({ ...EMPTY_HARVEST, harvest_date: harvest.harvest_date });
      await harvests.reload();
    });
  const remove = (path: string, reload: () => Promise<void>) =>
    run(async () => {
      await api(`${base}/${path}`, { method: "DELETE" });
      await reload();
    });

  return (
    <>
      <h1>Gospodăria țărănească</h1>
      <Tabs
        tabs={[
          ["members", "Membri"],
          ["harvests", "Recoltă"],
          ["distribution", "Repartizarea venitului"],
        ]}
        active={tab}
        onChange={setTab}
      />
      <Messages error={error ?? members.error ?? harvests.error ?? dist.error} info={null} />
      {tab !== "members" && (
        <div className="bar">
          <label htmlFor="gt-year">Anul</label>
          <input id="gt-year" type="number" value={year} onChange={(e) => setYear(Number(e.target.value))} style={{ width: 90 }} />
        </div>
      )}

      {tab === "members" && (
        <>
          {members.data?.warning && <p className="warn">{members.data.warning}</p>}
          {editable && (
            <div className="form">
              <label htmlFor="gm-name">Numele, prenumele</label>
              <input id="gm-name" value={member.full_name} onChange={(e) => setMember({ ...member, full_name: e.target.value })} />
              <label htmlFor="gm-idnp">IDNP</label>
              <input id="gm-idnp" value={member.idnp} maxLength={13} onChange={(e) => setMember({ ...member, idnp: e.target.value })} />
              <label htmlFor="gm-role">Calitatea</label>
              <select id="gm-role" value={member.role} onChange={(e) => setMember({ ...member, role: e.target.value })}>
                <option value="head">Conducătorul gospodăriei</option>
                <option value="member">Membru</option>
              </select>
              <label htmlFor="gm-share">Cota-parte, %</label>
              <input id="gm-share" inputMode="decimal" value={member.share_percent} onChange={(e) => setMember({ ...member, share_percent: e.target.value })} />
              <label htmlFor="gm-from">Membru din</label>
              <input id="gm-from" type="date" value={member.joined_on} onChange={(e) => setMember({ ...member, joined_on: e.target.value })} />
              <label htmlFor="gm-to">Ieșit la</label>
              <input id="gm-to" type="date" value={member.left_on} onChange={(e) => setMember({ ...member, left_on: e.target.value })} />
              <label htmlFor="gm-iban">IBAN</label>
              <input id="gm-iban" value={member.iban} onChange={(e) => setMember({ ...member, iban: e.target.value })} />
              <button className="b primary" disabled={busy || !member.full_name || !member.share_percent} onClick={addMember}>
                Adaugă membrul
              </button>
            </div>
          )}
          <table className="grid">
            <thead>
              <tr>
                <th>Numele</th>
                <th>IDNP</th>
                <th>Calitatea</th>
                <th className="num">Cota, %</th>
                <th>Perioada</th>
                <th>IBAN</th>
                {editable && <th />}
              </tr>
            </thead>
            <tbody>
              {members.data?.members.map((m) => (
                <tr key={m.id}>
                  <td>{m.full_name}</td>
                  <td>{m.idnp}</td>
                  <td>{m.role === "head" ? "conducător" : "membru"}</td>
                  <td className="num">{m.share_percent}</td>
                  <td>
                    {day(m.joined_on)} – {m.left_on ? day(m.left_on) : "prezent"}
                  </td>
                  <td>{m.iban}</td>
                  {editable && (
                    <td>
                      <button className="b" disabled={busy} onClick={() => remove(`members/${m.id}`, members.reload)}>
                        Șterge
                      </button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
            {members.data && (
              <tfoot>
                <tr>
                  <th colSpan={3}>Cotele membrilor activi</th>
                  <th className="num">{members.data.active_share}</th>
                  <th colSpan={editable ? 3 : 2} />
                </tr>
              </tfoot>
            )}
          </table>
        </>
      )}

      {tab === "harvests" && (
        <>
          {editable && (
            <div className="form">
              <label htmlFor="gh-date">Data</label>
              <input id="gh-date" type="date" value={harvest.harvest_date} onChange={(e) => setHarvest({ ...harvest, harvest_date: e.target.value })} />
              <label htmlFor="gh-crop">Cultura / produsul</label>
              <input id="gh-crop" value={harvest.crop} onChange={(e) => setHarvest({ ...harvest, crop: e.target.value })} />
              <label htmlFor="gh-plot">Parcela</label>
              <input id="gh-plot" value={harvest.plot} onChange={(e) => setHarvest({ ...harvest, plot: e.target.value })} />
              <label htmlFor="gh-area">Suprafața, ha</label>
              <input id="gh-area" inputMode="decimal" value={harvest.area_ha} onChange={(e) => setHarvest({ ...harvest, area_ha: e.target.value })} />
              <label htmlFor="gh-qty">Cantitatea</label>
              <input id="gh-qty" inputMode="decimal" value={harvest.quantity} onChange={(e) => setHarvest({ ...harvest, quantity: e.target.value })} />
              <label htmlFor="gh-unit">Unitatea</label>
              <input id="gh-unit" value={harvest.unit} onChange={(e) => setHarvest({ ...harvest, unit: e.target.value })} />
              <button className="b primary" disabled={busy || !harvest.crop || !harvest.quantity} onClick={addHarvest}>
                Adaugă
              </button>
            </div>
          )}
          <table className="grid">
            <thead>
              <tr>
                <th>Data</th>
                <th>Cultura</th>
                <th>Parcela</th>
                <th className="num">Suprafața, ha</th>
                <th className="num">Cantitatea</th>
                {editable && <th />}
              </tr>
            </thead>
            <tbody>
              {harvests.data?.harvests.map((h) => (
                <tr key={h.id}>
                  <td>{day(h.harvest_date)}</td>
                  <td>{h.crop}</td>
                  <td>{h.plot}</td>
                  <td className="num">{h.area_ha}</td>
                  <td className="num">
                    {h.quantity} {h.unit}
                  </td>
                  {editable && (
                    <td>
                      <button className="b" disabled={busy} onClick={() => remove(`harvests/${h.id}`, harvests.reload)}>
                        Șterge
                      </button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
          <h2>Pe culturi</h2>
          <table className="grid">
            <thead>
              <tr>
                <th>Cultura</th>
                <th className="num">Cantitatea</th>
                <th className="num">Suprafața, ha</th>
                <th className="num">Randament / ha</th>
              </tr>
            </thead>
            <tbody>
              {harvests.data?.by_crop.map((c) => (
                <tr key={`${c.crop}-${c.unit}`}>
                  <td>{c.crop}</td>
                  <td className="num">
                    {c.quantity} {c.unit}
                  </td>
                  <td className="num">{c.area_ha}</td>
                  <td className="num">{c.yield_per_ha ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}

      {tab === "distribution" && dist.data && (
        <>
          {dist.data.warning && <p className="warn">{dist.data.warning}</p>}
          <table className="grid">
            <tbody>
              <tr>
                <td>Venituri (încasări)</td>
                <td className="num">{money(dist.data.income)}</td>
              </tr>
              <tr>
                <td>Cheltuieli deductibile (plăți)</td>
                <td className="num">{money(dist.data.deductible_expense)}</td>
              </tr>
              <tr>
                <td>Venitul impozabil</td>
                <td className="num">{money(dist.data.taxable_income)}</td>
              </tr>
              <tr>
                <td title={dist.data.tax_legal_basis ?? ""}>Impozitul pe venit ({dist.data.tax_rate}%)</td>
                <td className="num">{money(dist.data.income_tax)}</td>
              </tr>
              <tr>
                <th>Venitul net de repartizat</th>
                <th className="num">{money(dist.data.net_income)}</th>
              </tr>
            </tbody>
          </table>
          <p className="muted">
            Din registrul-jurnal (partidă simplă). Cota impozitului (GT_INCOME_TAX) e dată în baza de date, cu perioada de valabilitate:
            dacă legea se schimbă, se adaugă cota nouă de la data intrării în vigoare.
          </p>
          <table className="grid">
            <thead>
              <tr>
                <th>Membrul</th>
                <th className="num">Cota, %</th>
                <th className="num">Zile în an</th>
                <th className="num">Ponderea, %</th>
                <th className="num">Suma</th>
              </tr>
            </thead>
            <tbody>
              {dist.data.shares.map((s) => (
                <tr key={s.member_id}>
                  <td>{s.full_name}</td>
                  <td className="num">{s.share_percent}</td>
                  <td className="num">{s.days}</td>
                  <td className="num">{s.weight}</td>
                  <td className="num">{money(s.amount)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </>
  );
}
