import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { useAction } from "../../lib/useAction";
import { ADMIN_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";
import { Field, Tabs, useOrgApi } from "./ui";
import { Checkbox } from "../../components/Checkbox";
import { type RegistryCompany, registryText } from "../../lib/registry";

type Info = Record<string, string | string[] | null>;
const TEXT_FIELDS: [string, string][] = [
  ["name", "Denumirea"],
  ["short_name", "Denumirea scurtă"],
  ["legal_form", "Forma organizatorică"],
  ["ngo_category", "Categoria ONG17 (A–G)"],
  ["cuiio", "CUIIO"],
  ["cfoj", "CFOJ"],
  ["cfp", "CFP"],
  ["cuatm", "CUATM"],
  ["caem", "CAEM"],
  ["cnas_code", "Cod CNAS"],
  ["sfs_office", "Inspectoratul fiscal"],
  ["vat_code", "Cod TVA"],
  ["director_name", "Director"],
  ["chief_accountant_name", "Contabil-șef"],
  ["legal_address", "Adresa juridică"],
  ["actual_address", "Adresa actuală"],
  ["phone", "Telefon"],
  ["email", "E-mail"],
  ["website", "Pagina web"],
  ["registration_number", "Nr. înregistrării"],
  ["registration_authority", "Organul de înregistrare"],
  ["main_bank_account", "Contul bancar principal (IBAN)"],
];

/** 3.1 Informații despre organizație + 12.1 contacte și rechizite suplimentare + 3.2–3.3 funcționalitate și parametri. */
export function OrganizationInfoScreen({
  initialTab,
}: {
  initialTab?: string;
}) {
  const { orgId, role } = useShell();
  const editable = can(role, ADMIN_ROLES);
  const [tab, setTab] = useState(initialTab ?? "info");
  return (
    <>
      <h1>Organizația</h1>
      <ReadOnlyNote
        show={!editable}
        what="rechizitele le modifică contabilul-șef"
      />
      <Tabs
        tabs={[
          ["info", "Rechizite"],
          ["contacts", "Contacte"],
          ["extra", "Rechizite suplimentare"],
          ["params", "Parametri și funcționalitate"],
        ]}
        active={tab}
        onChange={setTab}
      />
      {tab === "info" && <InfoTab orgId={orgId} editable={editable} />}
      {tab === "contacts" && <ContactsTab orgId={orgId} editable={editable} />}
      {tab === "extra" && <ExtraTab orgId={orgId} editable={editable} />}
      {tab === "params" && <ParamsTab orgId={orgId} editable={editable} />}
    </>
  );
}

function InfoTab({ orgId, editable }: { orgId: string; editable: boolean }) {
  const [info, setInfo] = useState<Info | null>(null);
  const { busy, error, info: msg, run } = useAction();
  useEffect(() => {
    api<Info>(`/organizations/${orgId}/info`).then(setInfo);
  }, [orgId]);
  if (!info) return <p>Se încarcă…</p>;
  const forms = (info.legal_forms as string[]) ?? [];
  const set = (k: string, v: string) => setInfo({ ...info, [k]: v || null });
  return (
    <>
      <Messages error={error} info={msg} />
      <div
        className="form"
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fill,minmax(260px,1fr))",
          gap: 8,
        }}
      >
        <Field label="IDNO">
          <input value={String(info.idno)} disabled />
        </Field>
        {TEXT_FIELDS.filter(
          ([k]) =>
            k !== "ngo_category" || String(info.entity_type).startsWith("ngo"),
        ).map(([k, label]) => (
          <Field key={k} label={label}>
            {k === "legal_form" ? (
              <select
                disabled={!editable}
                value={(info[k] as string) ?? ""}
                onChange={(e) => set(k, e.target.value)}
              >
                <option value="">—</option>
                {forms.map((f) => (
                  <option key={f}>{f}</option>
                ))}
              </select>
            ) : (
              <input
                disabled={!editable}
                value={(info[k] as string) ?? ""}
                onChange={(e) => set(k, e.target.value)}
              />
            )}
          </Field>
        ))}
        <Field label="Data înregistrării">
          <input
            type="date"
            disabled={!editable}
            value={(info.registration_date as string) ?? ""}
            onChange={(e) => set("registration_date", e.target.value)}
          />
        </Field>
        <Field label="Plătitor TVA din">
          <input
            type="date"
            disabled={!editable}
            value={(info.vat_payer_from as string) ?? ""}
            onChange={(e) => set("vat_payer_from", e.target.value)}
          />
        </Field>
      </div>
      {editable && (
        <button
          className="b primary"
          disabled={busy}
          onClick={() =>
            run(async () => {
              setInfo(
                await api<Info>(`/organizations/${orgId}/info`, {
                  method: "PUT",
                  body: info,
                }),
              );
              return "Rechizitele au fost salvate.";
            })
          }
        >
          Salvează
        </button>
      )}
      {editable && (
        <button
          className="b"
          disabled={busy}
          title="Completează câmpurile goale din registrul ASP și lista SFS a plătitorilor de TVA (apoi Salvează)"
          onClick={() =>
            run(async () => {
              const c = await api<RegistryCompany>(
                `/registry/idno/${info.idno}`,
              );
              const title = (s: string | null) =>
                s
                  ? s
                      .toLowerCase()
                      .replace(/(^|[\s-])\S/g, (m) => m.toUpperCase())
                  : null;
              const fill: Info = {
                legal_address: c.address,
                cuatm: c.cuatm,
                director_name: title(c.director),
                registration_date: c.registered_on,
                registration_authority: "Agenția Servicii Publice",
                vat_payer_from: c.vat_payer ? c.vat_registered_on : null,
              };
              const next = { ...info };
              for (const [k, v] of Object.entries(fill))
                if (v && !next[k]) next[k] = v;
              setInfo(next);
              return `Din registru: ${c.name} — ${registryText(c)}. Verificați și apăsați „Salvează”.`;
            })
          }
        >
          Completează din registru
        </button>
      )}
    </>
  );
}

interface CType {
  id: string;
  name: string;
  kind: string;
}
interface Contact {
  id: string;
  type_id: string;
  type_name: string;
  value: string;
  note: string | null;
}

function ContactsTab({
  orgId,
  editable,
}: {
  orgId: string;
  editable: boolean;
}) {
  const types = useOrgApi<CType[]>("/contact-info-types");
  const list = useOrgApi<Contact[]>(
    `/contact-infos?owner_kind=organization&owner_id=${orgId}`,
  );
  const [typeId, setTypeId] = useState("");
  const [value, setValue] = useState("");
  const [newType, setNewType] = useState("");
  const { error, info, run } = useAction();
  return (
    <>
      <Messages error={error ?? list.error} info={info} />
      <table className="grid">
        <thead>
          <tr>
            <th>Tip</th>
            <th>Valoare</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {list.data?.map((c) => (
            <tr key={c.id}>
              <td>{c.type_name}</td>
              <td>{c.value}</td>
              <td>
                {editable && (
                  <button
                    className="link"
                    onClick={() =>
                      run(async () => {
                        await api(
                          `/organizations/${orgId}/contact-infos/${c.id}`,
                          { method: "DELETE" },
                        );
                        await list.reload();
                      })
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
      {editable && (
        <div className="bar">
          <select
            value={typeId}
            onChange={(e) => setTypeId(e.target.value)}
            aria-label="Tip contact"
          >
            <option value="">Tipul…</option>
            {types.data?.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
          <input
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder="Valoarea"
          />
          <button
            className="b"
            disabled={!typeId || !value}
            onClick={() =>
              run(async () => {
                await api(`/organizations/${orgId}/contact-infos`, {
                  method: "POST",
                  body: {
                    owner_kind: "organization",
                    owner_id: orgId,
                    type_id: typeId,
                    value,
                  },
                });
                setValue("");
                await list.reload();
              })
            }
          >
            Adaugă
          </button>
          <span className="sp" />
          <input
            value={newType}
            onChange={(e) => setNewType(e.target.value)}
            placeholder="Tip nou de contact"
          />
          <button
            className="b"
            disabled={!newType}
            onClick={() =>
              run(async () => {
                await api(`/organizations/${orgId}/contact-info-types`, {
                  method: "POST",
                  body: { name: newType, kind: "other" },
                });
                setNewType("");
                await types.reload();
              })
            }
          >
            Adaugă tip
          </button>
        </div>
      )}
    </>
  );
}

interface PropVal {
  def_id: string;
  name: string;
  value_type: string;
  value: string | null;
}

function ExtraTab({ orgId, editable }: { orgId: string; editable: boolean }) {
  const vals = useOrgApi<PropVal[]>(`/extra-properties/organization/${orgId}`);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [name, setName] = useState("");
  const [vt, setVt] = useState("text");
  const { error, info, run } = useAction();
  return (
    <>
      <Messages error={error ?? vals.error} info={info} />
      {vals.data?.length === 0 && (
        <p className="hint">
          Nu există rechizite suplimentare; definiți mai jos (ex. „Nr.
          licență”).
        </p>
      )}
      <div className="form">
        {vals.data?.map((p) => (
          <Field key={p.def_id} label={`${p.name} (${p.value_type})`}>
            <input
              disabled={!editable}
              type={
                p.value_type === "date"
                  ? "date"
                  : p.value_type === "number"
                    ? "number"
                    : "text"
              }
              value={draft[p.def_id] ?? p.value ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, [p.def_id]: e.target.value })
              }
            />
          </Field>
        ))}
      </div>
      {editable && (
        <>
          <button
            className="b primary"
            disabled={!Object.keys(draft).length}
            onClick={() =>
              run(async () => {
                await api(
                  `/organizations/${orgId}/extra-properties/organization/${orgId}`,
                  { method: "PUT", body: { values: draft } },
                );
                setDraft({});
                await vals.reload();
                return "Salvat.";
              })
            }
          >
            Salvează valorile
          </button>
          <div className="bar">
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Rechizit nou"
            />
            <select value={vt} onChange={(e) => setVt(e.target.value)}>
              <option value="text">text</option>
              <option value="number">număr</option>
              <option value="date">dată</option>
              <option value="bool">da/nu</option>
            </select>
            <button
              className="b"
              disabled={!name}
              onClick={() =>
                run(async () => {
                  await api(`/organizations/${orgId}/extra-properties/defs`, {
                    method: "POST",
                    body: { target: "organization", name, value_type: vt },
                  });
                  setName("");
                  await vals.reload();
                })
              }
            >
              Definește
            </button>
          </div>
        </>
      )}
    </>
  );
}

interface Params {
  params: Record<string, unknown>;
  options: Record<string, boolean>;
  option_labels: Record<string, string>;
  defaults: Record<string, unknown>;
}
const PARAM_LABELS: Record<string, [string, [string, string][] | null]> = {
  amount_decimals: ["Zecimale la sume", null],
  quantity_decimals: ["Zecimale la cantități", null],
  rate_decimals: ["Zecimale la cursuri", null],
  currency_rate_source: [
    "Sursa cursurilor",
    [
      ["bnm", "BNM (automat)"],
      ["manual", "manual"],
    ],
  ],
  stock_valuation: [
    "Evaluarea stocurilor",
    [
      ["fifo", "FIFO"],
      ["average", "cost mediu ponderat"],
      ["specific", "identificare specifică"],
    ],
  ],
  depreciation_method: [
    "Metoda de amortizare",
    [
      ["linear", "liniară"],
      ["declining", "de diminuare a soldului"],
      ["production", "pe unități de producție"],
    ],
  ],
  numbering_reset: [
    "Numerotarea documentelor",
    [
      ["year", "de la 1 în fiecare an"],
      ["month", "de la 1 în fiecare lună"],
      ["never", "continuă"],
    ],
  ],
  rounding: [
    "Rotunjirea",
    [
      ["commercial", "matematică"],
      ["down", "în jos"],
      ["up", "în sus"],
    ],
  ],
  default_vat_rate: ["Cota TVA implicită (%)", null],
  document_number_prefix: ["Prefix numere documente", null],
  post_on_save: ["Înregistrare automată la salvare", null],
  allow_negative_stock: ["Permite stoc negativ", null],
  require_project_on_special_purpose: [
    "Proiect obligatoriu la surse țintă",
    null,
  ],
  show_zero_balances: ["Arată solduri zero în rapoarte", null],
};

function ParamsTab({ orgId, editable }: { orgId: string; editable: boolean }) {
  const {
    data,
    reload,
    error: loadError,
  } = useOrgApi<Params>("/accounting-params");
  const [params, setParams] = useState<Record<string, unknown>>({});
  const [options, setOptions] = useState<Record<string, boolean>>({});
  const [isNgo, setIsNgo] = useState(true);
  useEffect(() => {
    api<Info>(`/organizations/${orgId}/info`).then((i) =>
      setIsNgo(String(i.entity_type).startsWith("ngo")),
    );
  }, [orgId]);
  const { busy, error, info, run } = useAction();
  useEffect(() => {
    if (data) {
      setParams(data.params);
      setOptions(data.options);
    }
  }, [data]);
  if (!data) return <Messages error={loadError} info={null} />;
  return (
    <>
      <Messages error={error} info={info} />
      <h3>Funcționalitate (opțiuni)</h3>
      <p className="hint">
        Implicit se pornesc opțiunile potrivite tipului organizației (pentru
        ONG: proiecte, valută; fără TVA).
      </p>
      {Object.entries(data.option_labels)
        .filter(([k]) => isNgo || k !== "use_economic_activity")
        .map(([k, label]) => (
          <div key={k}>
            <Checkbox
              label={label}
              disabled={!editable}
              checked={!!options[k]}
              onChange={(e) =>
                setOptions({ ...options, [k]: e.target.checked })
              }
            />
          </div>
        ))}
      <h3>Parametri de contabilizare</h3>
      <div
        className="form"
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fill,minmax(260px,1fr))",
          gap: 8,
        }}
      >
        {Object.entries(PARAM_LABELS)
          .filter(
            ([k]) =>
              k !== "require_project_on_special_purpose" ||
              isNgo ||
              options.use_projects,
          )
          .map(([k, [label, choices]]) => {
            const v = params[k];
            return (
              <Field key={k} label={label}>
                {typeof data.defaults[k] === "boolean" ? (
                  <input
                    type="checkbox"
                    disabled={!editable}
                    checked={!!v}
                    onChange={(e) =>
                      setParams({ ...params, [k]: e.target.checked })
                    }
                  />
                ) : choices ? (
                  <select
                    disabled={!editable}
                    value={String(v)}
                    onChange={(e) =>
                      setParams({ ...params, [k]: e.target.value })
                    }
                  >
                    {choices.map(([c, l]) => (
                      <option key={c} value={c}>
                        {l}
                      </option>
                    ))}
                  </select>
                ) : typeof data.defaults[k] === "number" ? (
                  <input
                    type="number"
                    disabled={!editable}
                    value={
                      Number.isFinite(Number(v ?? data.defaults[k]))
                        ? Number(v ?? data.defaults[k])
                        : ""
                    }
                    onChange={(e) =>
                      setParams({ ...params, [k]: Number(e.target.value) })
                    }
                  />
                ) : (
                  <input
                    disabled={!editable}
                    value={String(v ?? "")}
                    onChange={(e) =>
                      setParams({ ...params, [k]: e.target.value })
                    }
                  />
                )}
              </Field>
            );
          })}
      </div>
      {editable && (
        <button
          className="b primary"
          disabled={busy}
          onClick={() =>
            run(async () => {
              await api(`/organizations/${orgId}/accounting-params`, {
                method: "PUT",
                body: { params, options },
              });
              await reload();
              return "Parametrii au fost salvați.";
            })
          }
        >
          Salvează
        </button>
      )}
    </>
  );
}
