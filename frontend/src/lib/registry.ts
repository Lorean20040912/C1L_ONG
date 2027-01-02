import { useEffect, useState } from "react";
import { api } from "../api/client";

/** Firma din registrele publice (ASP: întreprinderi, ONG; SFS: plătitorii TVA), după IDNO. */
export interface RegistryCompany {
  idno: string;
  name: string;
  legal_form: string | null;
  entity_type: string;
  entity_label: string;
  address: string | null;
  cuatm: string | null;
  director: string | null;
  caem: string | null;
  registered_on: string | null;
  liquidated_on: string | null;
  active: boolean;
  vat_payer: boolean | null;
  vat_registered_on: string | null;
  vat_cancelled_on?: string | null;
  registry_as_of: string | null;
  vat_as_of: string | null;
}

const IDNO = /^\d{13}$/;
const ro = (d: string | null | undefined) => (d ? d.split("-").reverse().join(".") : "");

/** Căutarea în registru la IDNO complet; `note` explică de ce nu s-a găsit (registru neîncărcat, IDNO necunoscut). */
export function useRegistry(idno: string) {
  const [found, setFound] = useState<RegistryCompany | null>(null);
  const [note, setNote] = useState<string | null>(null);
  useEffect(() => {
    setFound(null);
    setNote(null);
    if (!IDNO.test(idno)) return;
    let live = true;
    api<RegistryCompany>(`/registry/idno/${idno}`)
      .then((r) => live && setFound(r))
      .catch((e: Error) => live && setNote(e.message));
    return () => {
      live = false;
    };
  }, [idno]);
  return { found, note };
}

/** „Plătitor TVA din 01.05.2016 (lista SFS la 31.12.2025)” / „neplătitor…” / „statut TVA necunoscut…”. */
export function vatText(c: RegistryCompany): string {
  const list = c.vat_as_of ? ` (lista SFS la ${ro(c.vat_as_of)})` : "";
  if (c.vat_cancelled_on) return `anulat ca plătitor TVA din ${ro(c.vat_cancelled_on)}`;
  if (c.vat_payer) return `plătitor TVA din ${ro(c.vat_registered_on)}${list}`;
  if (c.vat_payer === false) return `nu e plătitor TVA${list}`;
  return c.vat_as_of ? `statutul TVA nu e în lista SFS la ${ro(c.vat_as_of)} (înregistrată după)` : "statutul TVA necunoscut";
}

export function registryText(c: RegistryCompany): string {
  const parts = [c.legal_form ?? c.entity_label, c.address, c.director ? `conducător: ${c.director}` : null, vatText(c)];
  const state = c.active ? "" : ` — LICHIDATĂ din ${ro(c.liquidated_on)}`;
  return parts.filter(Boolean).join(" · ") + state + (c.registry_as_of ? ` · registrul ASP la ${ro(c.registry_as_of)}` : "");
}
