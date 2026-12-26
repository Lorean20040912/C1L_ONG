import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { day } from "../../lib/format";
import { useShell } from "../../shell/tabs";
import { FilePreview } from "./FilePreview";

interface Item {
  id: string;
  name: string;
  mime: string;
  is_folder: boolean;
  size: number | null;
  modified: string | null;
}
interface Browse {
  folder: { id: string; name: string };
  path: { id: string; name: string }[];
  items: Item[];
  save_folder: string;
}
interface ImportOut {
  imported: number;
  recognized: number;
  duplicates: number;
  errors: string[];
  document_ids: string[];
  split?: number;
}

const ICON: Record<string, string> = {
  "application/pdf": "📄",
  "image/png": "🖼",
  "image/jpeg": "🖼",
  "text/xml": "🧾",
  "application/xml": "🧾",
};

/** Google Drive ca un dosar obișnuit: mapele, fișierele cu previzualizare, bifarea și preluarea lor; salvarea
 *  facturilor alese în mapa deschisă. */
export function DriveModal({
  onClose,
  onImported,
  saveIds,
  canImport,
}: {
  onClose: () => void;
  onImported: () => void;
  /** facturile bifate în listă, de salvat în mapa deschisă */
  saveIds: string[];
  canImport: boolean;
}) {
  const { orgId, openTab } = useShell();
  const base = `/organizations/${orgId}/drive`;
  const [folder, setFolder] = useState<string>(
    () => localStorage.getItem(`contahub.drive.folder.${orgId}`) ?? "root",
  );
  const [data, setData] = useState<Browse | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [view, setView] = useState<Item | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [progress, setProgress] = useState<string | null>(null);
  const [log, setLog] = useState<{ name: string; ok: boolean; text: string }[]>(
    [],
  );
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    setErr(null);
    setData(null);
    api<Browse>(`${base}/browse?folder=${encodeURIComponent(folder)}`)
      .then((d) => {
        setData(d);
        localStorage.setItem(`contahub.drive.folder.${orgId}`, folder);
      })
      .catch((e: Error) => {
        setErr(e.message);
        if (folder !== "root") setFolder("root");
      });
  }, [base, folder, orgId]);
  useEffect(load, [load]);

  const files = data?.items.filter((i) => !i.is_folder) ?? [];
  const folders = data?.items.filter((i) => i.is_folder) ?? [];
  const importable = files.filter((f) =>
    ["application/pdf", "image/png", "image/jpeg"].includes(f.mime),
  );
  const toggle = (id: string) =>
    setPicked((p) => {
      const n = new Set(p);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  const open = (id: string) => {
    setFolder(id);
    setView(null);
    setPicked(new Set());
  };

  async function importPicked() {
    const list = importable.filter((f) => picked.has(f.id));
    setBusy(true);
    setLog([]);
    for (let i = 0; i < list.length; i++) {
      const f = list[i];
      setProgress(`Se preia ${i + 1} din ${list.length}: ${f.name}`);
      try {
        if (f.name.toLowerCase().endsWith(".pdf"))
          setProgress(
            `Se preia ${i + 1} din ${list.length}: ${f.name} — un PDF cu mai multe facturi se împarte, poate dura câteva minute…`,
          );
        // citirea AI se face aici, factură cu factură, ca progresul să se vadă și la un PDF cu zeci de facturi
        const r = await api<ImportOut>(`${base}/import`, {
          method: "POST",
          body: { file_ids: [f.id], extract: false },
        });
        const ids = r.document_ids ?? [];
        let read = 0;
        let aiError = "";
        for (let k = 0; k < ids.length && !aiError; k++) {
          if (ids.length > 1)
            setProgress(
              `${f.name}: împărțit în ${ids.length} facturi, se citește ${k + 1} din ${ids.length}…`,
            );
          try {
            await api(
              `/organizations/${orgId}/scanned-documents/${ids[k]}/extract`,
              {
                method: "POST",
              },
            );
            read += 1;
          } catch (e) {
            aiError = (e as Error).message;
          }
        }
        const split =
          ids.length > 1
            ? `PDF-ul a fost împărțit în ${ids.length} facturi; `
            : "";
        const text = r.duplicates
          ? "era deja în program"
          : r.errors.length
            ? r.errors.join("; ")
            : !aiError
              ? split
                ? `${split}toate citite de AI`
                : "preluată și citită de AI"
              : read
                ? `${split}citite ${read} din ${ids.length}; AI: ${aiError}`
                : `${split || "preluată; "}AI: ${aiError}`;
        setLog((l) => [
          ...l,
          { name: f.name, ok: !r.errors.length || !!r.imported, text },
        ]);
      } catch (e) {
        setLog((l) => [
          ...l,
          { name: f.name, ok: false, text: (e as Error).message },
        ]);
      }
    }
    setProgress(
      `Gata: ${list.length} fișiere. Le găsiți în listă la „De verificat”.`,
    );
    setPicked(new Set());
    setBusy(false);
    onImported();
  }

  async function saveHere() {
    setBusy(true);
    setProgress("Se salvează facturile în mapă…");
    try {
      const r = await api<{ saved: number; errors: string[] }>(`${base}/save`, {
        method: "POST",
        body: { document_ids: saveIds, folder_id: folder },
      });
      setProgress(
        `${r.saved} facturi salvate în „${data?.folder.name}”.` +
          (r.errors.length ? ` Nu s-au salvat: ${r.errors.join("; ")}` : ""),
      );
      load();
    } catch (e) {
      setProgress((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function makeDefault() {
    try {
      const r = await api<{ name: string }>(`${base}/save-folder`, {
        method: "PUT",
        body: { folder_id: folder },
      });
      setProgress(
        `Originalele facturilor noi se vor salva automat în „${r.name}”.`,
      );
      load();
    } catch (e) {
      setProgress((e as Error).message);
    }
  }

  const notConnected = err && /conect|expirat|Reconecta/i.test(err) && !data;

  return (
    <div className="modal-back" onClick={onClose}>
      <div
        className="modal wide hub-modal"
        role="dialog"
        aria-label="Google Drive"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="modal-head">
          <h2>☁ Google Drive</h2>
          <button className="b" onClick={onClose} aria-label="Închide">
            ✕
          </button>
        </header>
        {notConnected ? (
          <div className="pad">
            <p className="big-note">{err}</p>
            <button
              className="b primary big"
              onClick={() => {
                onClose();
                openTab({
                  id: "storage",
                  title: "Stocare externă",
                  kind: "storage",
                });
              }}
            >
              Conectează Google Drive
            </button>
          </div>
        ) : (
          <>
            <nav className="crumbs" aria-label="Calea">
              <button
                className={folder === "shared" ? "on" : ""}
                onClick={() => open("shared")}
              >
                👥 Partajate cu mine
              </button>
              <span className="sep">|</span>
              {(data?.path ?? []).map((p, i) => (
                <span key={p.id + i}>
                  {i > 0 && <span className="sep">›</span>}
                  <button onClick={() => open(p.id)}>{p.name}</button>
                </span>
              ))}
              {data && data.save_folder === folder && (
                <span className="tag ok">aici se salvează originalele</span>
              )}
            </nav>
            {err && <div className="msg error">{err}</div>}
            <div className="drive-split">
              <div className="drive-list">
                {!data && !err && <div className="muted pad">Se deschide…</div>}
                {folders.map((f) => (
                  <button
                    key={f.id}
                    className="drive-row folder"
                    onDoubleClick={() => open(f.id)}
                    onClick={() => open(f.id)}
                  >
                    <span className="ic">📁</span>
                    <span className="nm">{f.name}</span>
                  </button>
                ))}
                {files.map((f) => (
                  <div
                    key={f.id}
                    className={`drive-row${view?.id === f.id ? " sel" : ""}`}
                    onClick={() => setView(f)}
                  >
                    {canImport && importable.some((x) => x.id === f.id) && (
                      <input
                        type="checkbox"
                        aria-label={`Alege ${f.name}`}
                        checked={picked.has(f.id)}
                        onClick={(e) => e.stopPropagation()}
                        onChange={() => toggle(f.id)}
                      />
                    )}
                    <span className="ic">{ICON[f.mime] ?? "📄"}</span>
                    <span className="nm">{f.name}</span>
                    <span className="muted small">{day(f.modified)}</span>
                  </div>
                ))}
                {data && !data.items.length && (
                  <div className="muted pad">
                    Mapa e goală (se arată doar mapele, PDF, poze și XML).
                  </div>
                )}
              </div>
              <div className="drive-view scan-view">
                {view ? (
                  <FilePreview
                    path={`${base}/files/${encodeURIComponent(view.id)}`}
                    name={view.name}
                  />
                ) : (
                  <div className="muted pad">
                    Apăsați pe un fișier ca să-l vedeți aici.
                  </div>
                )}
              </div>
            </div>
            {progress && <div className="msg info">{progress}</div>}
            {log.length > 0 && (
              <ul className="result-log">
                {log.map((l, i) => (
                  <li key={i} className={l.ok ? "ok" : "bad"}>
                    {l.ok ? "✓" : "✕"} {l.name}: {l.text}
                  </li>
                ))}
              </ul>
            )}
            <footer className="modal-foot">
              {canImport && (
                <>
                  <button
                    className="b"
                    disabled={busy || !importable.length}
                    onClick={() =>
                      setPicked(
                        picked.size === importable.length
                          ? new Set()
                          : new Set(importable.map((f) => f.id)),
                      )
                    }
                  >
                    {picked.size === importable.length && importable.length
                      ? "Debifează tot"
                      : "Bifează toate din mapă"}
                  </button>
                  <button
                    className="b primary big"
                    disabled={busy || !picked.size}
                    onClick={importPicked}
                  >
                    Preia în program ({picked.size}) →
                  </button>
                </>
              )}
              <span className="grow" />
              {folder !== "shared" && saveIds.length > 0 && (
                <button className="b" disabled={busy} onClick={saveHere}>
                  Salvează aici facturile bifate ({saveIds.length})
                </button>
              )}
              {folder !== "shared" && data && data.save_folder !== folder && (
                <button className="b" disabled={busy} onClick={makeDefault}>
                  Salvează originalele mereu aici
                </button>
              )}
            </footer>
          </>
        )}
      </div>
    </div>
  );
}
