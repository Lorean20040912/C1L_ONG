import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { Counterparty } from "../api/types";
import { useShell } from "../shell/tabs";
import { type RegistryCompany, registryText, useRegistry, vatText } from "../lib/registry";

interface Lookup {
  matches: Counterparty[];
  exact: boolean;
  registry?: RegistryCompany | null;
}

const IDNO = /^\d{13}$/;

/** Căutare în contrapartidații existenți: IDNO complet → denumirea, text parțial → potriviri (cu IDNO). */
function useLookup(orgId: string, text: string) {
  const [res, setRes] = useState<Lookup>({ matches: [], exact: false });
  useEffect(() => {
    const q = text.trim();
    if (q.length < 2) {
      setRes({ matches: [], exact: false });
      return;
    }
    let live = true;
    const t = setTimeout(() => {
      api<Lookup>(`/organizations/${orgId}/counterparties/lookup?q=${encodeURIComponent(q)}`)
        .then((r) => live && setRes(r))
        .catch(() => live && setRes({ matches: [], exact: false }));
    }, 250);
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [orgId, text]);
  return res;
}

/**
 * Selecția contrapartidei: căutare cu autocompletare (IDNO ↔ denumire) și crearea rapidă într-o fereastră
 * („+ Furnizor nou”), fără a pierde datele introduse în formular (starea formularului nu se atinge).
 */
export function CounterpartyField({
  id,
  value,
  options,
  onChange,
  onCreated,
  disabled,
  newLabel = "Furnizor nou",
}: {
  id: string;
  value: string;
  options: Counterparty[];
  onChange: (id: string) => void;
  onCreated: (cp: Counterparty) => void;
  disabled?: boolean;
  newLabel?: string;
}) {
  const { orgId } = useShell();
  const [search, setSearch] = useState("");
  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const found = useLookup(orgId, open ? search : "");

  function pick(cp: Counterparty) {
    if (!options.some((o) => o.id === cp.id)) onCreated(cp); // contrapartidă existentă, încă negăsită în catalog
    else onChange(cp.id);
    setSearch("");
    setOpen(false);
  }

  return (
    <div>
      <div className="ref">
        <select id={id} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
          <option value="">— alegeți —</option>
          {options.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
              {c.idno ? ` (IDNO ${c.idno})` : ""}
            </option>
          ))}
        </select>
        {!disabled && (
          <button type="button" className="b" onClick={() => setCreating(true)} title={`${newLabel} (fără a pierde datele din formular)`}>
            + {newLabel}
          </button>
        )}
      </div>
      {!disabled && (
        <div className="cp-search">
          <input
            aria-label="Căutare contrapartidă după IDNO sau denumire"
            placeholder="Caută după IDNO (13 cifre) sau denumire…"
            value={search}
            onChange={(e) => (setSearch(e.target.value), setOpen(true))}
            onFocus={() => setOpen(true)}
          />
          {open && search.trim().length >= 2 && (
            <ul className="cp-suggest" role="listbox">
              {found.matches.map((m) => (
                <li key={m.id} role="option" aria-selected={m.id === value}>
                  <button type="button" onClick={() => pick(m)}>
                    {m.name} {m.idno ? <span className="muted">· IDNO {m.idno}</span> : null}
                  </button>
                </li>
              ))}
              {found.matches.length === 0 && found.registry && (
                <li>
                  <span className="muted">Din registru: </span>
                  <b>{found.registry.name}</b> <span className="muted">· {vatText(found.registry)}</span>{" "}
                  <button type="button" className="b" onClick={() => setCreating(true)}>
                    Adaugă
                  </button>
                </li>
              )}
              {found.matches.length === 0 && !found.registry && (
                <li>
                  <span className="muted">Nu există în baza de contrapartide. </span>
                  <button type="button" className="b" onClick={() => setCreating(true)}>
                    Creează „{search.trim()}”
                  </button>
                </li>
              )}
            </ul>
          )}
        </div>
      )}
      {creating && (
        <NewCounterpartyModal
          title={newLabel}
          seed={search.trim()}
          onClose={() => setCreating(false)}
          onCreated={(cp) => {
            onCreated(cp);
            setCreating(false);
            setSearch("");
            setOpen(false);
          }}
          onExisting={(cp) => {
            pick(cp);
            setCreating(false);
          }}
        />
      )}
    </div>
  );
}

function NewCounterpartyModal({
  title,
  seed,
  onClose,
  onCreated,
  onExisting,
}: {
  title: string;
  seed: string;
  onClose: () => void;
  onCreated: (cp: Counterparty) => void;
  onExisting: (cp: Counterparty) => void;
}) {
  const { orgId } = useShell();
  const [name, setName] = useState(IDNO.test(seed) ? "" : seed);
  const [idno, setIdno] = useState(IDNO.test(seed) ? seed : "");
  const [vatCode, setVatCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const nameRef = useRef<HTMLInputElement>(null);
  const byIdno = useLookup(orgId, IDNO.test(idno) ? idno : "");
  const byName = useLookup(orgId, name.trim().length >= 3 && !IDNO.test(idno) ? name : "");

  useEffect(() => {
    nameRef.current?.focus();
    const esc = (e: KeyboardEvent) => e.key === "Escape" && (e.stopPropagation(), onClose());
    window.addEventListener("keydown", esc, true);
    return () => window.removeEventListener("keydown", esc, true);
  }, [onClose]);

  const existing = IDNO.test(idno) ? byIdno.matches[0] : undefined;
  const reg = useRegistry(existing ? "" : idno);
  const [autoName, setAutoName] = useState("");
  useEffect(() => {
    const c = reg.found;
    if (c && (!name.trim() || name === autoName)) {
      setName(c.name);
      setAutoName(c.name);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reg.found]);

  async function create() {
    setError(null);
    if (!name.trim()) return setError("Completați denumirea");
    if (idno && !IDNO.test(idno)) return setError("IDNO are exact 13 cifre");
    setBusy(true);
    try {
      const cp = await api<Counterparty>(`/organizations/${orgId}/counterparties`, {
        method: "POST",
        body: { name: name.trim(), idno: idno || null, vat_code: vatCode.trim() || null },
      });
      onCreated(cp);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" role="presentation">
      <div className="modal" role="dialog" aria-modal="true" aria-label={title}>
        <h3>{title}</h3>
        {error && <div className="error">{error}</div>}
        {existing && (
          <div className="hint keep">
            IDNO-ul există deja: <b>{existing.name}</b>.{" "}
            <button type="button" className="b" onClick={() => onExisting(existing)}>
              Folosește-l
            </button>
          </div>
        )}
        <label htmlFor="ncp-idno">IDNO (13 cifre)</label>
        <input id="ncp-idno" value={idno} inputMode="numeric" maxLength={13} onChange={(e) => setIdno(e.target.value.replace(/\D/g, ""))} />
        {!existing && reg.found && (
          <div className={reg.found.active ? "hint" : "hint warn"} data-testid="registry-hit">
            Din registru: {registryText(reg.found)}
          </div>
        )}
        {!existing && reg.note && IDNO.test(idno) && <div className="muted">{reg.note}</div>}
        <label htmlFor="ncp-name">Denumirea</label>
        <input id="ncp-name" ref={nameRef} value={name} onChange={(e) => setName(e.target.value)} />
        {!existing && byName.matches.length > 0 && (
          <ul className="cp-suggest" aria-label="Contrapartide asemănătoare">
            {byName.matches.map((m) => (
              <li key={m.id}>
                <button type="button" onClick={() => (m.idno ? (setIdno(m.idno), setName(m.name)) : onExisting(m))}>
                  {m.name} {m.idno ? <span className="muted">· IDNO {m.idno}</span> : null}
                </button>
              </li>
            ))}
          </ul>
        )}
        <label htmlFor="ncp-vat">Cod TVA (gol = neplătitor de TVA)</label>
        <input id="ncp-vat" value={vatCode} onChange={(e) => setVatCode(e.target.value)} />
        <div className="bar">
          <button type="button" className="b primary" disabled={busy || !name.trim() || Boolean(existing)} onClick={create}>
            Creează
          </button>
          <button type="button" className="b" onClick={onClose}>
            Renunță
          </button>
        </div>
      </div>
    </div>
  );
}
