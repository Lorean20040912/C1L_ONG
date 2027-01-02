import { useState } from "react";
import { money } from "../lib/format";
import { useVatPayer } from "../lib/useVatPayer";

/** Felurile rândurilor de factură primită, cu contul de bază. */
export const KINDS: { kind: string; label: string; short: string }[] = [
  { kind: "goods", label: "mărfuri", short: "Mărfuri" },
  { kind: "material", label: "materiale", short: "Materiale" },
  { kind: "low_value_item", label: "OMVSD", short: "OMVSD" },
  { kind: "fixed_asset", label: "mijloc fix", short: "Mijloc fix" },
  { kind: "service", label: "servicii", short: "Servicii" },
];
export const KIND_LABEL: Record<string, string> = Object.fromEntries(
  KINDS.map((k) => [k.kind, k.label]),
);

export type Group = "lines" | "vat" | "kind";
export const GROUPS: { value: Group; label: string; tip: string }[] = [
  {
    value: "lines",
    label: "Fiecare poziție",
    tip: "Fiecare rând de pe factură intră separat (mărfurile și materialele cu nomenclator).",
  },
  {
    value: "vat",
    label: "Pe cota TVA",
    tip: "Un rând pe fiecare cotă (8%, 20%…): mărfurile cu materialele împreună; MF, OMVSD și serviciile rămân separat.",
  },
  {
    value: "kind",
    label: "Pe fel și cota TVA",
    tip: "Mărfuri, materiale, OMVSD, MF și servicii separat, pe fiecare cotă — de ex. magazin și fast-food la aceeași firmă.",
  },
];
export const GROUP_KEY = "contahub.intake.group";
/** Gruparea aleasă se ține minte pentru fiecare firmă; nealeasă: plătitorul de TVA pornește pe cote, ceilalți pe poziții. */
export function useIntakeGroup(orgId: string): [Group, (g: Group) => void] {
  const key = `${GROUP_KEY}.${orgId}`;
  const vatPayer = useVatPayer(orgId);
  const [choice, setChoice] = useState<Group | null>(
    () => localStorage.getItem(key) as Group | null,
  );
  const set = (g: Group) => {
    setChoice(g);
    localStorage.setItem(key, g);
  };
  return [choice ?? (vatPayer === true ? "vat" : "lines"), set];
}

export interface SourceRow {
  name: string;
  unit?: string | null;
  quantity?: string | number | null;
  unit_price?: string | number | null;
  vat_rate?: string | number | null;
  total?: string | number | null;
}
export interface PlanLine {
  index: number;
  kind: string;
  reason: string;
  confidence: string;
  chosen: boolean;
  account: string | null;
}
export interface Plan {
  lines: PlanLine[];
  grouped: {
    description: string;
    vat_rate: string | null;
    amount: string;
    kind: string;
    account: string | null;
  }[];
  warnings: string[];
}

/** Verificarea rândurilor unei facturi primite, aceeași pentru e-Factura, scanuri, Google Drive și mape locale:
 * felul fiecărui rând (roșu = programul nu e sigur), schimbarea rapidă cu bife, gruparea și cum intră în program. */
export function LinesReview({
  rows,
  plan,
  group,
  onGroup,
  onKinds,
  readOnly,
  busy,
}: {
  rows: SourceRow[];
  plan: Plan | null;
  group: Group;
  onGroup?: (g: Group) => void;
  onKinds?: (indexes: number[], kind: string | null) => void | Promise<void>;
  readOnly?: boolean;
  busy?: boolean;
}) {
  const [checked, setChecked] = useState<Set<number>>(new Set());
  const byIndex = new Map((plan?.lines ?? []).map((l) => [l.index, l]));
  const unsure = (plan?.lines ?? []).filter(
    (l) => l.confidence !== "high" && !l.chosen,
  );
  const editable = !readOnly && !!onKinds;
  const set = (idx: number[], kind: string | null) => {
    void onKinds?.(idx, kind);
    setChecked(new Set());
  };
  // „toate sunt corecte”: propunerile rămân, dar ca alese de contabil (dispare roșul)
  const confirmAll = async () => {
    const by = new Map<string, number[]>();
    unsure.forEach((u) => by.set(u.kind, [...(by.get(u.kind) ?? []), u.index]));
    for (const [kind, idx] of by) await onKinds?.(idx, kind);
  };
  const toggle = (i: number) =>
    setChecked((c) => {
      const n = new Set(c);
      if (n.has(i)) n.delete(i);
      else n.add(i);
      return n;
    });
  const total = rows.reduce((s, r) => s + Number(r.total ?? 0), 0);

  return (
    <div className="lr">
      <div className="lr-top">
        <span className="muted small">Cum intră în program:</span>
        <div className="seg" role="group" aria-label="Gruparea rândurilor">
          {GROUPS.map((g) => (
            <button
              key={g.value}
              className={group === g.value ? "on" : ""}
              title={g.tip}
              disabled={readOnly || !onGroup || busy}
              onClick={() => onGroup?.(g.value)}
            >
              {g.label}
            </button>
          ))}
        </div>
      </div>
      {unsure.length > 0 && (
        <div className="lr-warn">
          ⚠ {unsure.length}{" "}
          {unsure.length === 1 ? "rând de verificat" : "rânduri de verificat"}{" "}
          (subliniate cu roșu): țineți mouse-ul pe fel ca să vedeți de ce.{" "}
          {editable && (
            <button
              className="b small"
              disabled={busy}
              onClick={() => void confirmAll()}
            >
              ✓ Sunt corecte
            </button>
          )}
        </div>
      )}
      {plan?.warnings.map((w) => (
        <div key={w} className="lr-warn soft">
          ⚠ {w}
        </div>
      ))}
      {editable && checked.size > 0 && (
        <div className="lr-bulk">
          <b>Bifate: {checked.size}</b> → pune la:
          {KINDS.map((k) => (
            <button
              key={k.kind}
              className={`b kind-btn k-${k.kind}`}
              disabled={busy}
              onClick={() => set([...checked], k.kind)}
            >
              {k.short}
            </button>
          ))}
          <button
            className="b"
            title="Înapoi la ce propune programul"
            disabled={busy}
            onClick={() => set([...checked], null)}
          >
            ↺ ca programul
          </button>
        </div>
      )}
      <table className="grid lr-table">
        <thead>
          <tr>
            {editable && (
              <th>
                <input
                  type="checkbox"
                  aria-label="Bifează toate rândurile"
                  checked={rows.length > 0 && checked.size === rows.length}
                  onChange={() =>
                    setChecked(
                      checked.size === rows.length
                        ? new Set()
                        : new Set(rows.map((_, i) => i)),
                    )
                  }
                />
              </th>
            )}
            <th>Denumirea</th>
            <th className="num">Cant.</th>
            <th className="num">Preț</th>
            <th className="num">TVA %</th>
            <th className="num">Total</th>
            <th>Felul · contul</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => {
            const p = byIndex.get(i);
            const bad = p && p.confidence !== "high" && !p.chosen;
            return (
              <tr
                key={i}
                className={checked.has(i) ? "sel" : ""}
                onClick={editable ? () => toggle(i) : undefined}
              >
                {editable && (
                  <td>
                    <input
                      type="checkbox"
                      aria-label={`Bifează ${r.name}`}
                      checked={checked.has(i)}
                      onClick={(e) => e.stopPropagation()}
                      onChange={() => toggle(i)}
                    />
                  </td>
                )}
                <td>
                  {r.name}{" "}
                  {r.unit ? <span className="muted">({r.unit})</span> : null}
                </td>
                <td className="num">{r.quantity ?? ""}</td>
                <td className="num">
                  {r.unit_price != null ? money(String(r.unit_price)) : ""}
                </td>
                <td className="num">{r.vat_rate ?? "—"}</td>
                <td className="num">
                  {r.total != null ? money(String(r.total)) : ""}
                </td>
                <td
                  title={p?.reason ?? ""}
                  onClick={(e) => e.stopPropagation()}
                >
                  {p ? (
                    editable ? (
                      <select
                        className={`kind-sel${bad ? " bad" : ""}${p.chosen ? " on" : ""}`}
                        aria-label={`Felul: ${r.name}`}
                        value={p.kind}
                        disabled={busy}
                        onChange={(e) => set([i], e.target.value)}
                      >
                        {KINDS.map((k) => (
                          <option key={k.kind} value={k.kind}>
                            {k.label}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <span className={bad ? "kind-bad" : ""}>
                        {KIND_LABEL[p.kind] ?? p.kind}
                      </span>
                    )
                  ) : (
                    <span className="muted">…</span>
                  )}
                  {p && (
                    <span className="muted small">
                      {" "}
                      {p.account ?? "cont după regulă"}
                      {p.chosen ? " ✓" : ""}
                    </span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
        <tfoot>
          <tr className="total-row">
            <td colSpan={editable ? 5 : 4}>Total</td>
            <td className="num">
              <b>{money(total.toFixed(2))}</b>
            </td>
            <td />
          </tr>
        </tfoot>
      </table>
      {group !== "lines" && plan && plan.grouped.length > 0 && (
        <div className="lr-grouped">
          <div className="muted small">
            Așa va arăta factura în program ({plan.grouped.length}{" "}
            {plan.grouped.length === 1 ? "rând" : "rânduri"}):
          </div>
          <table className="grid">
            <tbody>
              {plan.grouped.map((g, i) => (
                <tr key={i}>
                  <td>{g.description}</td>
                  <td>
                    {KIND_LABEL[g.kind]}{" "}
                    <span className="muted small">{g.account ?? ""}</span>
                  </td>
                  <td className="num">TVA {g.vat_rate ?? 0}%</td>
                  <td className="num">{money(g.amount)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
