import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { useAction } from "../../lib/useAction";
import { ADMIN_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";
import { useIsNgo } from "../../lib/useIsNgo";

/** Conturi folosite doar de verificările pentru ONG (proiecte, surse, fondul 341). */
const NGO_KEYS = new Set([
  "deferred_income",
  "special_funds",
  "income",
  "expense",
  "unrestricted_expense",
  "economic_expense",
  "fixed_assets_fund",
  "spent_from_sources",
]);

interface Settings {
  fixed_asset_threshold: string;
  stale_receivable_days: number;
  stale_stock_days: number;
  tolerance: string;
  accounts: Record<string, string | string[]>;
  defaults: Record<string, string | string[]>;
  labels: Record<string, string>;
}

const show = (v: string | string[] | undefined) =>
  Array.isArray(v) ? v.join(", ") : (v ?? "");

/** Setări → Verificări: pragurile și conturile folosite de „Verificări contabile” și de actele de stoc. */
export function VerificationSettingsScreen() {
  const { orgId, role } = useShell();
  const [s, setS] = useState<Settings | null>(null);
  const [text, setText] = useState<Record<string, string>>({});
  const { error, info, busy, run } = useAction();
  const base = `/organizations/${orgId}/verifications/settings`;
  const editable = can(role, ADMIN_ROLES);
  const isNgo = useIsNgo(orgId);

  const apply = (res: Settings) => {
    setS(res);
    setText(
      Object.fromEntries(
        Object.entries(res.accounts).map(([k, v]) => [k, show(v)]),
      ),
    );
  };
  useEffect(() => {
    run(async () => apply(await api<Settings>(base)));
  }, [base, run]);

  const save = () =>
    run(async () => {
      if (!s) return;
      const accounts = Object.fromEntries(
        Object.entries(text).map(([k, v]) => [
          k,
          Array.isArray(s.defaults[k])
            ? v
                .split(",")
                .map((x) => x.trim())
                .filter(Boolean)
            : v.trim(),
        ]),
      );
      apply(
        await api<Settings>(base, {
          method: "PUT",
          body: {
            fixed_asset_threshold: s.fixed_asset_threshold,
            stale_receivable_days: s.stale_receivable_days,
            stale_stock_days: s.stale_stock_days,
            tolerance: s.tolerance,
            accounts,
          },
        }),
      );
      return "Setările au fost salvate.";
    });

  return (
    <>
      <h1>Setări verificări contabile</h1>
      <Messages error={error} info={info} />
      <ReadOnlyNote show={!editable} what="setările nu se pot modifica" />
      {s && (
        <div className="form">
          <label htmlFor="v-thr">
            Prag mijloc fix (lei, art. 261 Cod fiscal)
          </label>
          <input
            id="v-thr"
            disabled={!editable}
            value={s.fixed_asset_threshold}
            onChange={(e) =>
              setS({ ...s, fixed_asset_threshold: e.target.value })
            }
          />
          <label htmlFor="v-rec">Creanțe / avansuri vechi după (zile)</label>
          <input
            id="v-rec"
            type="number"
            disabled={!editable}
            value={s.stale_receivable_days}
            onChange={(e) =>
              setS({ ...s, stale_receivable_days: Number(e.target.value) })
            }
          />
          <label htmlFor="v-stk">Bunuri fără act după (zile)</label>
          <input
            id="v-stk"
            type="number"
            disabled={!editable}
            value={s.stale_stock_days}
            onChange={(e) =>
              setS({ ...s, stale_stock_days: Number(e.target.value) })
            }
          />
          <label htmlFor="v-tol">Toleranță la diferențe (lei)</label>
          <input
            id="v-tol"
            disabled={!editable}
            value={s.tolerance}
            onChange={(e) => setS({ ...s, tolerance: e.target.value })}
          />
          <details className="full">
            <summary>Conturile verificate (avansat)</summary>
            <div className="form">
              {Object.keys(s.defaults)
                .filter((k) => isNgo || !NGO_KEYS.has(k))
                .map((k) => (
                  <div key={k} style={{ display: "contents" }}>
                    <label htmlFor={`v-${k}`}>
                      {s.labels[k] ?? k}{" "}
                      <span className="muted">
                        (implicit {show(s.defaults[k])})
                      </span>
                    </label>
                    <input
                      id={`v-${k}`}
                      disabled={!editable}
                      value={text[k] ?? ""}
                      onChange={(e) =>
                        setText({ ...text, [k]: e.target.value })
                      }
                    />
                  </div>
                ))}
            </div>
          </details>
          {editable && (
            <div className="bar">
              <button className="b primary" disabled={busy} onClick={save}>
                Salvează
              </button>
            </div>
          )}
        </div>
      )}
    </>
  );
}
