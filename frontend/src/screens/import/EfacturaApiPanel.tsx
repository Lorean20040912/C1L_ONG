import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { useShell } from "../../shell/tabs";

interface Settings {
  configured: boolean;
  username: string | null;
  url: string | null;
  auto_sync: boolean | null;
  last_sync_at: string | null;
  last_status: string | null;
  last_error: string | null;
  synced_until: string | null;
}

const PROD = "https://efactura-api.sfs.md/Service.svc";

/** Legătura directă cu API-ul e-Factura (SFS): utilizatorul API creat de director în e-Factura → Setări →
 * Utilizatorii companiei; facturile primite se preiau zilnic, conturile — după regula furnizorului. */
export function EfacturaApiPanel({
  onSynced,
  onSaved,
}: {
  onSynced?: () => void;
  onSaved?: () => void;
}) {
  const { orgId } = useShell();
  const base = `/organizations/${orgId}/efactura`;
  const [s, setS] = useState<Settings | null>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [url, setUrl] = useState(PROD);
  const [auto, setAuto] = useState(true);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function load(x: Settings) {
    setS(x);
    setUsername(x.username ?? "");
    setUrl(!x.url || x.url.includes(".fisc.md") ? PROD : x.url);
    setAuto(x.auto_sync ?? true);
  }

  useEffect(() => {
    api<Settings>(`${base}/api-settings`)
      .then(load)
      .catch(() => setS(null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [base]);

  async function run(fn: () => Promise<string>) {
    setBusy(true);
    try {
      setMsg(await fn());
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section>
      <h2>Legătura API cu e-Factura</h2>
      <div className="form">
        <label htmlFor="ef-user">Utilizator API</label>
        <input
          id="ef-user"
          value={username}
          placeholder="numele de utilizator (Username), nu e-mailul"
          title="Numele de utilizator ales la crearea utilizatorului API (e-Factura → Setări → Utilizatorii companiei)"
          onChange={(e) => setUsername(e.target.value)}
        />
        <label htmlFor="ef-pass">Parola</label>
        <input
          id="ef-pass"
          type="password"
          value={password}
          placeholder={s?.configured ? "(salvată)" : ""}
          onChange={(e) => setPassword(e.target.value)}
        />
        <label htmlFor="ef-url">Mediul</label>
        <select
          id="ef-url"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
        >
          <option value={PROD}>producție (efactura-api.sfs.md)</option>
          {url !== PROD && <option value={url}>{url}</option>}
        </select>
        <label htmlFor="ef-auto">Preluare zilnică</label>
        <input
          id="ef-auto"
          type="checkbox"
          checked={auto}
          onChange={(e) => setAuto(e.target.checked)}
        />
      </div>
      <div className="bar">
        <button
          className="b primary"
          disabled={busy || !username.trim()}
          onClick={() =>
            run(async () => {
              load(
                await api<Settings>(`${base}/api-settings`, {
                  method: "PUT",
                  body: {
                    username: username.trim(),
                    password: password || null,
                    url,
                    auto_sync: auto,
                  },
                }),
              );
              setPassword("");
              onSaved?.();
              return "Setările au fost salvate.";
            })
          }
        >
          Salvează
        </button>
        <button
          className="b"
          disabled={busy || !s?.configured}
          onClick={() =>
            run(async () => {
              const r = await api<{ imported?: number; skipped?: number }>(
                `${base}/api-sync`,
                { method: "POST", body: {} },
              );
              load(await api<Settings>(`${base}/api-settings`));
              onSynced?.();
              return `Preluate: ${r.imported ?? 0}, deja existente: ${r.skipped ?? 0}.`;
            })
          }
        >
          Preia acum
        </button>
      </div>
      {s?.last_sync_at && (
        <p className="muted">
          Ultima preluare: {s.last_sync_at.slice(0, 16).replace("T", " ")} —{" "}
          {s.last_status}
          {s.synced_until ? `, până la ${s.synced_until}` : ""}
        </p>
      )}
      {s?.last_error && <p className="error">{s.last_error}</p>}
      {msg && (
        <p className="muted" role="status">
          {msg}
        </p>
      )}
      <p className="muted">
        Semnarea, anularea și refuzul rămân în portalul e-Factura (regimul
        semi-automatizat al SFS).
      </p>
    </section>
  );
}
