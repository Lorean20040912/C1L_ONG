import { useState } from "react";
import { api } from "../../api/client";
import { useAction } from "../../lib/useAction";
import { applyUi, type UiPrefs } from "../../lib/uiPrefs";
import { useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";
import { Field, useOrgApi } from "./ui";

interface Pref {
  scope: string;
  key: string;
  value: unknown;
}

/** 3.8 Setări personale de utilizator: valori implicite, coloane salvate pe liste, filtre. */
export function PersonalSettingsScreen() {
  const { orgId } = useShell();
  const prefs = useOrgApi<Pref[]>("/prefs");
  const { error, info, run } = useAction();
  const get = (scope: string, key: string, d = "") =>
    String(
      (prefs.data?.find((p) => p.scope === scope && p.key === key)?.value as
        | string
        | undefined) ?? d,
    );
  const [draft, setDraft] = useState<Record<string, string>>({});
  const val = (k: string, scope = "general") => draft[k] ?? get(scope, k);
  const save = (scope: string, key: string, value: unknown) =>
    run(async () => {
      await api(`/organizations/${orgId}/prefs/${scope}/${key}`, {
        method: "PUT",
        body: { value },
      });
      await prefs.reload();
      return "Setarea a fost salvată.";
    });
  const ui =
    (prefs.data?.find((p) => p.scope === "general" && p.key === "ui")?.value as
      | UiPrefs
      | undefined) ?? {};
  const setUi = (patch: Partial<UiPrefs>) => {
    const next = { ...ui, ...patch } as Record<string, string>;
    Object.keys(next).forEach((k) => !next[k] && delete next[k]);
    applyUi(next as UiPrefs);
    save("general", "ui", next);
  };
  const ACCENTS: [string, string][] = [
    ["", "implicit (galben)"],
    ["#2b6cb0", "albastru"],
    ["#2f855a", "verde"],
    ["#c53030", "roșu"],
    ["#6b46c1", "violet"],
    ["#dd6b20", "portocaliu"],
    ["#2c7a7b", "turcoaz"],
    ["#718096", "gri"],
  ];
  return (
    <>
      <h1>Setări personale</h1>
      <h3>Aspectul interfeței</h3>
      <p className="muted">
        Se poate cere și asistentului („fă butoanele albastre și literele mai
        mari”).
      </p>
      <div className="form">
        <Field label="Culoarea butoanelor și a barei">
          <select
            value={ui.accent ?? ""}
            onChange={(e) => setUi({ accent: e.target.value })}
          >
            {ACCENTS.map(([v, n]) => (
              <option key={v} value={v}>
                {n}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Mărimea literelor">
          <select
            value={ui.font_size ?? "normal"}
            onChange={(e) =>
              setUi({ font_size: e.target.value as UiPrefs["font_size"] })
            }
          >
            {["mic", "normal", "mare", "foarte mare"].map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
        </Field>
        <Field label="Densitatea">
          <select
            value={ui.density ?? "normal"}
            onChange={(e) =>
              setUi({ density: e.target.value as UiPrefs["density"] })
            }
          >
            {["compact", "normal", "aerisit"].map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
        </Field>
        <Field label="Butoanele în bare">
          <select
            value={ui.buttons ?? "stânga"}
            onChange={(e) =>
              setUi({ buttons: e.target.value as UiPrefs["buttons"] })
            }
          >
            {["stânga", "centru", "dreapta"].map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
        </Field>
        <Field label="Tema">
          <select
            value={ui.theme ?? "luminos"}
            onChange={(e) =>
              setUi({ theme: e.target.value as UiPrefs["theme"] })
            }
          >
            {["luminos", "întunecat"].map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
        </Field>
      </div>
      <h3>Lucru</h3>
      <Messages error={error ?? prefs.error} info={info} />
      <div className="form">
        <Field label="Perioada implicită a rapoartelor">
          <select
            value={val("report_period")}
            onChange={(e) => {
              setDraft({ ...draft, report_period: e.target.value });
              save("general", "report_period", e.target.value);
            }}
          >
            <option value="">luna curentă</option>
            <option value="quarter">trimestrul curent</option>
            <option value="year">anul curent</option>
          </select>
        </Field>
        <Field label="Rânduri pe pagină în liste">
          <select
            value={val("page_size") || "50"}
            onChange={(e) => {
              setDraft({ ...draft, page_size: e.target.value });
              save("general", "page_size", e.target.value);
            }}
          >
            {["25", "50", "100", "200"].map((n) => (
              <option key={n}>{n}</option>
            ))}
          </select>
        </Field>
        <Field label="Persoana responsabilă implicită (în documente)">
          <input
            value={val("default_responsible", "defaults")}
            onChange={(e) =>
              setDraft({ ...draft, default_responsible: e.target.value })
            }
            onBlur={() =>
              draft.default_responsible !== undefined &&
              save("defaults", "default_responsible", draft.default_responsible)
            }
          />
        </Field>
      </div>
      <h3>Coloane salvate pe liste</h3>
      <ul>
        {prefs.data
          ?.filter((p) => p.scope === "columns")
          .map((p) => (
            <li key={p.key}>
              {p.key}{" "}
              <button
                className="link"
                onClick={() =>
                  run(async () => {
                    await api(
                      `/organizations/${orgId}/prefs/columns/${p.key}`,
                      { method: "DELETE" },
                    );
                    await prefs.reload();
                    return "Restabilit implicit.";
                  })
                }
              >
                restabilește
              </button>
            </li>
          ))}
        {!prefs.data?.some((p) => p.scope === "columns") && (
          <li className="hint">
            Nicio listă personalizată (folosiți „⚙ Coloane” în liste).
          </li>
        )}
      </ul>
    </>
  );
}
