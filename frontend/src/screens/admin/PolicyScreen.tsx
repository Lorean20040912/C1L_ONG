import { Fragment, useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { AccountingPolicy } from "../../api/types";
import { useCatalogs } from "../../catalog/useCatalogs";
import { day, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { ADMIN_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "./Messages";
import { Checkbox } from "../../components/Checkbox";

const RECOGNITION: Record<string, string> = {
  on_signing: "La semnarea contractului (creanța pe tot grantul)",
  on_receipt: "La primirea tranșei (contract neautentificat)",
};
const STOCKS: Record<string, string> = {
  unused_only: "Doar partea nedistribuită trece la 535",
  all: "Toată suma stocurilor și avansurilor la 535",
};

// conturile lotului „surse finanțate și fonduri fixe” (implicit între paranteze); se păstrează modificabile aici
const FFX_ACCOUNTS: [string, string, string][] = [
  ["acc_source", "Sursa finanțării (537)", "537"],
  ["acc_bank_mdl", "Cont curent în lei (242)", "242"],
  ["acc_bank_fx", "Cont valutar (243)", "243"],
  ["acc_fa_invest", "Investiții în mijloace fixe (121.3)", "121.3"],
  ["acc_fa_in_use", "Mijloace fixe în exploatare (123.5)", "123.5"],
  ["acc_fa_fund", "Fondul de imobilizări (341.2)", "341.2"],
  ["acc_fa_depr", "Amortizarea mijloacelor fixe (124)", "124"],
  ["acc_omvsd", "Obiecte de mică valoare (213)", "213"],
];

function withoutFfx(
  settings: Record<string, unknown>,
): Record<string, unknown> {
  const skip = new Set(["fa_threshold", ...FFX_ACCOUNTS.map(([k]) => k)]);
  return Object.fromEntries(
    Object.entries(settings).filter(([k]) => !skip.has(k)),
  );
}

/** Politica contabilă pe versiuni (docs/11 §6 p.2): o schimbare = o versiune nouă de la o dată. */
export function PolicyScreen() {
  const { orgId, role } = useShell();
  const [isNgo, setIsNgo] = useState(true);
  useEffect(() => {
    api<{ entity_type: string }>(`/organizations/${orgId}/info`).then((i) =>
      setIsNgo(String(i.entity_type).startsWith("ngo")),
    );
  }, [orgId]);
  const { catalogs } = useCatalogs(orgId);
  const [versions, setVersions] = useState<AccountingPolicy[] | null>(null);
  const [validFrom, setValidFrom] = useState(today());
  const [account, setAccount] = useState("");
  const [recognition, setRecognition] = useState("on_signing");
  const [stocks, setStocks] = useState("unused_only");
  const [faMethod, setFaMethod] = useState("");
  const [settings, setSettings] = useState<Record<string, unknown>>({});
  const [rateAge, setRateAge] = useState("5");
  const [threshold, setThreshold] = useState("12000");
  const [vacReserve, setVacReserve] = useState(false);
  const [itPark, setItPark] = useState(false);
  const [itAvg, setItAvg] = useState("");
  const [regime, setRegime] = useState("general");
  const [totalRound, setTotalRound] = useState("bani");
  const [accs, setAccs] = useState<Record<string, string>>({});
  const { busy, error, info, run } = useAction();
  const editable = can(role, ADMIN_ROLES);
  const base = `/organizations/${orgId}/accounting-policies`;

  const load = useCallback(
    () =>
      api<AccountingPolicy[]>(base).then((v) => {
        setVersions(v);
        // formularul pornește de la versiunea în vigoare
        const current = v[0];
        if (current) {
          setAccount(current.grant_receivable_account_id ?? "");
          setRecognition(current.grant_recognition ?? "on_signing");
          setStocks(current.stock_to_deferred_income ?? "unused_only");
          setFaMethod(current.fa_valuation_method ?? "");
          setSettings(current.settings ?? {});
          setRateAge(String(current.settings?.max_rate_age_days ?? 5));
          setThreshold(String(current.settings?.fa_threshold ?? 12000));
          setVacReserve(Boolean(current.settings?.vacation_from_reserve));
          setItPark(Boolean(current.settings?.it_park_resident));
          setItAvg(String(current.settings?.it_park_avg_salary ?? ""));
          setRegime(String(current.settings?.tax_regime ?? "general"));
          setTotalRound(
            String(current.settings?.total_gross_rounding ?? "bani"),
          );
          setAccs(
            Object.fromEntries(
              FFX_ACCOUNTS.map(([key]) => [
                key,
                String(
                  (current.settings as Record<string, unknown> | null)?.[key] ??
                    "",
                ),
              ]),
            ),
          );
        }
      }),
    [base],
  );

  useEffect(() => {
    load();
  }, [load]);

  const accountCode = (id: string | null) =>
    catalogs.accounts.find((a) => a.id === id)?.code ?? "—";

  const save = () =>
    run(async () => {
      await api(base, {
        method: "POST",
        body: {
          valid_from: validFrom,
          grant_receivable_account_id: account || null,
          grant_recognition: recognition,
          stock_to_deferred_income: stocks,
          fa_valuation_method: faMethod.trim() || null,
          settings: {
            ...withoutFfx(settings),
            max_rate_age_days:
              Number.isInteger(Number(rateAge)) && rateAge.trim() !== ""
                ? Number(rateAge)
                : 5,
            fa_threshold: threshold.trim()
              ? threshold.trim().replace(",", ".")
              : "12000",
            vacation_from_reserve: vacReserve,
            it_park_resident: itPark,
            tax_regime: regime,
            total_gross_rounding: totalRound,
            ...(itAvg.trim()
              ? { it_park_avg_salary: itAvg.trim().replace(",", ".") }
              : {}),
            ...Object.fromEntries(
              Object.entries(accs)
                .filter(([, v]) => v.trim() !== "")
                .map(([k, v]) => [k, v.trim()]),
            ),
          },
        },
      });
      await load();
      return `Versiunea de la ${day(validFrom)} a fost aprobată; se aplică operațiunilor de la această dată.`;
    });

  return (
    <>
      <h1>Politica contabilă</h1>
      <ReadOnlyNote show={!editable} what="politica o aprobă contabilul-șef" />
      <Messages error={error} info={info} />
      {editable && (
        <section>
          <h2>Versiune nouă</h2>
          <div className="form">
            <label htmlFor="p-from">Se aplică de la</label>
            <input
              id="p-from"
              type="date"
              value={validFrom}
              onChange={(e) => setValidFrom(e.target.value)}
            />
            <label htmlFor="p-age">Vechimea maximă a cursului BNM (zile)</label>
            <input
              id="p-age"
              type="number"
              min={0}
              max={60}
              value={rateAge}
              onChange={(e) => setRateAge(e.target.value)}
            />
            <label htmlFor="p-thr">
              Pragul mijlocului fix, lei (Cod fiscal art. 261 alin. 2)
            </label>
            <input
              id="p-thr"
              className="num"
              inputMode="decimal"
              value={threshold}
              onChange={(e) => setThreshold(e.target.value)}
            />
            <span />
            <Checkbox
              checked={vacReserve}
              onChange={(e) => setVacReserve(e.target.checked)}
              label="Concediile și compensațiile se plătesc din rezerva de concedii (Dt 538.1.1 / 538.1.2), ca în 1C"
            />
            <label htmlFor="p-tround">
              Brutul din „suma totală” (brut + CNAS)
            </label>
            <select
              id="p-tround"
              value={totalRound}
              onChange={(e) => setTotalRound(e.target.value)}
            >
              <option value="bani">cu bani (ex. 15600 → 12580,64)</option>
              <option value="lei">
                în lei întregi, în jos (ex. 15600 → 12580)
              </option>
            </select>
            <label htmlFor="p-regime">
              Regimul fiscal (pentru calendarul termenelor)
            </label>
            <select
              id="p-regime"
              value={regime}
              onChange={(e) => setRegime(e.target.value)}
            >
              <option value="general">general</option>
              <option value="imm4">IMM — impozit 4% din venituri (IVAO)</option>
            </select>
            <span />
            <Checkbox
              checked={itPark}
              onChange={(e) => setItPark(e.target.checked)}
              label="Rezident IT Park: impozit unic 7% (minim 30% din salariul mediu × angajați), salarii fără impozit/CNAS/CNAM"
            />
            <label htmlFor="p-itavg">
              Salariul mediu lunar prognozat pe economie, lei (IT Park)
            </label>
            <input
              id="p-itavg"
              className="num"
              inputMode="decimal"
              value={itAvg}
              onChange={(e) => setItAvg(e.target.value)}
            />
            <label htmlFor="p-fa">Evaluarea mijloacelor fixe</label>
            <input
              id="p-fa"
              className="wide"
              value={faMethod}
              placeholder="ex. costul de intrare"
              onChange={(e) => setFaMethod(e.target.value)}
            />
          </div>
          <details className="add">
            <summary>Conturile folosite automat (avansat)</summary>
            <div className="form">
              {FFX_ACCOUNTS.filter(
                ([key]) =>
                  isNgo || !["acc_source", "acc_fa_fund"].includes(key),
              ).map(([key, label, def]) => (
                <Fragment key={key}>
                  <label htmlFor={`p-${key}`}>{label}</label>
                  <input
                    id={`p-${key}`}
                    className="num short"
                    value={accs[key] ?? ""}
                    placeholder={def}
                    onChange={(e) =>
                      setAccs((x) => ({ ...x, [key]: e.target.value }))
                    }
                  />
                </Fragment>
              ))}
            </div>
          </details>
          {isNgo && (
            <>
              <h3>Granturi</h3>
              <div className="hint">
                Contul creanțelor: 234.4 (subcont, după [SEM]) sau 235 (cont
                nou, după [ART]). Formulele rămân aceleași — se schimbă doar
                contul.
              </div>
              <div className="form">
                <label htmlFor="p-acc">Contul creanțelor de grant</label>
                <select
                  id="p-acc"
                  value={account}
                  onChange={(e) => setAccount(e.target.value)}
                >
                  <option value="">— nestabilit —</option>
                  {catalogs.accounts
                    .filter((a) => !a.is_group)
                    .map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.code} {a.name}
                      </option>
                    ))}
                </select>
                <label htmlFor="p-rec">Recunoașterea grantului</label>
                <select
                  id="p-rec"
                  className="wide"
                  value={recognition}
                  onChange={(e) => setRecognition(e.target.value)}
                >
                  {Object.entries(RECOGNITION).map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </select>
                <label htmlFor="p-stock">Stocuri și avansuri din grant</label>
                <select
                  id="p-stock"
                  className="wide"
                  value={stocks}
                  onChange={(e) => setStocks(e.target.value)}
                >
                  {Object.entries(STOCKS).map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </select>
              </div>
            </>
          )}
          <div className="hint">
            Versiunile vechi rămân pentru operațiunile anterioare.
          </div>
          <div className="bar">
            <button className="b primary" onClick={save} disabled={busy}>
              Aprobă versiunea
            </button>
          </div>
        </section>
      )}
      <h2>Versiunile</h2>
      <table className="grid">
        <thead>
          <tr>
            <th>De la</th>
            {isNgo && (
              <>
                <th>Creanțe grant</th>
                <th>Recunoașterea grantului</th>
                <th>Stocuri</th>
              </>
            )}
            <th>Prag MF, lei</th>
            <th>Aprobat de</th>
          </tr>
        </thead>
        <tbody>
          {versions?.map((v, i) => (
            <tr key={v.id}>
              <td>
                {day(v.valid_from)}
                {i === 0 && <span className="tag srv"> în vigoare</span>}
              </td>
              {isNgo && (
                <>
                  <td>{accountCode(v.grant_receivable_account_id)}</td>
                  <td>
                    {RECOGNITION[v.grant_recognition ?? ""] ??
                      v.grant_recognition}
                  </td>
                  <td>
                    {STOCKS[v.stock_to_deferred_income ?? ""] ??
                      v.stock_to_deferred_income}
                  </td>
                </>
              )}
              <td>{String(v.settings?.fa_threshold ?? 12000)}</td>
              <td>{v.approved_by_name}</td>
            </tr>
          ))}
          {versions?.length === 0 && (
            <tr>
              <td colSpan={isNgo ? 6 : 3} className="muted">
                {isNgo
                  ? "Politica contabilă nu e stabilită — formulele cu creanța de grant nu se pot aplica."
                  : "Politica contabilă nu e stabilită. Completați mai sus și apăsați „Aprobă versiunea”."}
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </>
  );
}
