import { useEffect, useState } from "react";
import { api } from "../api/client";
import { ENTITY_LABELS, type EntityType, type Workspace } from "../api/types";
import { today } from "../lib/format";
import { Checkbox, CheckboxGroup } from "../components/Checkbox";
import { registryText, useRegistry } from "../lib/registry";

interface Preview {
  accounting_method: "double_entry" | "single_entry";
  tax_regime: string;
  coa_template: string;
  features: { code: string; name: string }[];
}

const ACTIVITIES: Record<string, string> = {
  retail: "Comerț cu amănuntul",
  wholesale: "Comerț cu ridicata",
  catering: "Alimentație publică / fast-food",
  production: "Producție",
  services: "Prestări servicii",
  accommodation: "Cazare / turism",
  agriculture: "Agricultură",
  grants: "Granturi / activitate necomercială",
};
const REGIMES: Record<string, string> = {
  general: "Regim general — impozit pe venit 12% din profit",
  ivao_sme: "IMM — impozit 4% din venituri (fără TVA)",
  gt: "Gospodărie țărănească — impozit pe venit 7%",
  ngo: "ONG — scutire de impozit pe venit (cu condiții)",
  independent_activity: "Activitate independentă (persoană fizică)",
};
/** Explicația regimului, pe înțelesul oricui (temeiul din Codul fiscal). */
const REGIME_HINT: Record<string, string> = {
  general:
    "Impozitul se calculează din profit (venituri minus cheltuieli deductibile), cota 12% — Codul fiscal art. 15 lit. b). Pentru firmele plătitoare de TVA sau care nu întrunesc condițiile IMM.",
  ivao_sme:
    "„Impozitul pe venitul din activitatea operațională”: 4% din toate veniturile din vânzări, fără a scădea cheltuielile (Codul fiscal, regimul IVAO). Se aplică firmelor mici neînregistrate ca plătitori de TVA; nu se aplică dacă veniturile din consultanță depășesc 60% din vânzări.",
  gt: "Impozit pe venit 7% din venitul impozabil al gospodăriei — Codul fiscal art. 15 lit. c).",
  ngo: "Organizația necomercială înregistrată este scutită de impozit pe venit dacă respectă condițiile din Codul fiscal; veniturile din activitatea economică nestatutară se impozitează.",
  independent_activity:
    "Persoană fizică ce desfășoară activitate independentă — regimul din Codul fiscal cap. 10². Evidența în partidă simplă (registru-jurnal).",
};
const SOURCES: Record<string, string> = { empty: "Bază goală", excel_import: "Import din fișiere Excel" };

/** Expertul „Bază nouă” (docs/13 §2): răspunsurile hotărăsc ce funcționalități pornesc. */
export function NewBaseWizard({ onCreated, initialIdno = "" }: { onCreated: (ws: Workspace) => void; initialIdno?: string }) {
  const [step, setStep] = useState(1);
  const [idno, setIdno] = useState(initialIdno);
  const [name, setName] = useState("");
  const [entityType, setEntityType] = useState<EntityType>("srl");
  const [method, setMethod] = useState<"" | "double_entry">("");
  const [vat, setVat] = useState(false);
  const [vatFrom, setVatFrom] = useState(today());
  const [activities, setActivities] = useState<string[]>([]);
  const [employees, setEmployees] = useState(false);
  const [source, setSource] = useState("empty");
  const [regime, setRegime] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const reg = useRegistry(idno.trim());
  const [autoName, setAutoName] = useState("");
  useEffect(() => {
    const c = reg.found;
    if (!c) return;
    // denumirea, forma juridică și TVA din registru; denumirea scrisă de mână nu se suprascrie
    if (!name.trim() || name === autoName) {
      setName(c.name);
      setAutoName(c.name);
    }
    if (c.entity_type in ENTITY_LABELS) setEntityType(c.entity_type as EntityType);
    if (c.vat_payer) {
      setVat(true);
      if (c.vat_registered_on) setVatFrom(c.vat_registered_on);
    } else if (c.vat_payer === false) setVat(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reg.found]);

  const canChooseMethod = entityType === "gt";
  const answers = {
    entity_type: entityType,
    accounting_method: canChooseMethod && method ? method : null,
    vat_payer: vat,
    vat_payer_from: vat ? vatFrom : null,
    activities,
    has_employees: employees,
  };

  useEffect(() => {
    if (step !== 4) return;
    setError(null);
    api<Preview>("/workspaces/wizard/preview", { method: "POST", body: answers })
      .then((p) => {
        setPreview(p);
        setSelected(p.features.map((f) => f.code));
        setRegime(p.tax_regime);
      })
      .catch((e: Error) => setError(e.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step]);

  const toggle = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

  async function create() {
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ workspace: Workspace }>("/workspaces/wizard", {
        method: "POST",
        body: { ...answers, name, organization_name: name, idno, source, tax_regime: regime, features: selected },
      });
      onCreated(r.workspace);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const step1Ok = /^\d{13}$/.test(idno) && name.trim() !== "";

  return (
    <div className="card">
      <h3>Bază nouă — pasul {step} din 4</h3>
      {error && <div className="error">{error}</div>}
      {step === 1 && (
        <>
          <div className="field">
            <label htmlFor="nb-idno">IDNO (13 cifre)</label>
            <input id="nb-idno" value={idno} onChange={(e) => setIdno(e.target.value.replace(/\D/g, "").slice(0, 13))} inputMode="numeric" />
            {reg.found && (
              <div className={reg.found.active ? "hint" : "hint warn"} data-testid="registry-hit">
                Găsit în registru: <b>{reg.found.name}</b> — {registryText(reg.found)}
              </div>
            )}
            {reg.note && <div className="muted">{reg.note}. Completați denumirea manual.</div>}
          </div>
          <div className="field">
            <label htmlFor="nb-name">Denumirea organizației</label>
            <input id="nb-name" value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="nb-type">Forma juridică</label>
            <select id="nb-type" value={entityType} onChange={(e) => setEntityType(e.target.value as EntityType)}>
              {Object.entries(ENTITY_LABELS).map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
          </div>
          {canChooseMethod && (
            <div className="field">
              <label htmlFor="nb-method">Evidența</label>
              <select id="nb-method" value={method} onChange={(e) => setMethod(e.target.value as "" | "double_entry")}>
                <option value="">Partidă simplă</option>
                <option value="double_entry">Partidă dublă</option>
              </select>
            </div>
          )}
        </>
      )}
      {step === 2 && (
        <>
          <div className="field">
            <Checkbox label="Plătitor de TVA" checked={vat} onChange={(e) => setVat(e.target.checked)} />
            {vat && <input type="date" aria-label="De la data" value={vatFrom} onChange={(e) => setVatFrom(e.target.value)} />}
          </div>
          <div className="field">
            <label>Genuri de activitate</label>
            <CheckboxGroup>
              {Object.entries(ACTIVITIES).map(([v, l]) => (
                <Checkbox key={v} label={l} checked={activities.includes(v)} onChange={() => setActivities(toggle(activities, v))} />
              ))}
            </CheckboxGroup>
          </div>
        </>
      )}
      {step === 3 && (
        <>
          <div className="field">
            <Checkbox label="Are salariați" checked={employees} onChange={(e) => setEmployees(e.target.checked)} />
          </div>
          <div className="field">
            <label htmlFor="nb-src">Sursa datelor</label>
            <select id="nb-src" value={source} onChange={(e) => setSource(e.target.value)}>
              {Object.entries(SOURCES).map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
            <span className="muted"> Importul din 1C se face din „Importă din 1C”.</span>
          </div>
        </>
      )}
      {step === 4 && (
        <>
          {!preview && !error && <p className="muted">Se calculează…</p>}
          {preview && (
            <>
              <p>
                Evidență: <b>{preview.accounting_method === "single_entry" ? "partidă simplă" : "partidă dublă"}</b>. Plan de conturi:{" "}
                <b>{preview.coa_template === "ii_single_entry" ? "fără (registru-jurnal)" : preview.coa_template}</b>.
              </p>
              <div className="field">
                <label htmlFor="nb-reg">Regim fiscal</label>
                <select id="nb-reg" value={regime} onChange={(e) => setRegime(e.target.value)}>
                  {Object.entries(REGIMES).map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </select>
                {REGIME_HINT[regime] && <p className="muted small">{REGIME_HINT[regime]}</p>}
              </div>
              <div className="field">
                <label>Vor fi pornite:</label>
                <CheckboxGroup>
                  {preview.features.map((f) => (
                    <Checkbox
                      key={f.code}
                      label={f.name}
                      checked={selected.includes(f.code)}
                      disabled={f.code === "double_entry" || f.code === "single_entry"}
                      onChange={() => setSelected(toggle(selected, f.code))}
                    />
                  ))}
                </CheckboxGroup>
              </div>
            </>
          )}
        </>
      )}
      <div className="bar">
        {step > 1 && (
          <button className="b" type="button" onClick={() => setStep(step - 1)}>
            Înapoi
          </button>
        )}
        {step < 4 && (
          <button className="b primary" type="button" disabled={step === 1 && !step1Ok} onClick={() => setStep(step + 1)}>
            Înainte
          </button>
        )}
        {step === 4 && (
          <button className="b primary" type="button" disabled={busy || !preview} onClick={create}>
            Creează
          </button>
        )}
      </div>
    </div>
  );
}
