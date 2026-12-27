import { useCallback, useEffect, useState } from "react";
import { ScanReview } from "./ScanReview";
import { api } from "../../api/client";
import { extractAll, extractText } from "../../lib/extractAll";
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
function size(n: number | null): string {
  if (n == null) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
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
  // facturile preluate acum: se verifică (felul rândurilor, gruparea) și se creează chiar aici
  const [doneIds, setDoneIds] = useState<string[]>([]);
  const [pane, setPane] = useState<"preview" | "review">("preview");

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

  // ca în Explorer: istoric înapoi / înainte, sus, reîmprospătare, căutare în mapă și sortare
  const [back, setBack] = useState<string[]>([]);
  const [fwd, setFwd] = useState<string[]>([]);
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<{
    by: "name" | "modified" | "size";
    desc: boolean;
  }>(() => {
    try {
      return JSON.parse(localStorage.getItem("contahub.drive.sort") ?? "") as {
        by: "name" | "modified" | "size";
        desc: boolean;
      };
    } catch {
      return { by: "name", desc: false };
    }
  });
  const sortBy = (by: "name" | "modified" | "size") =>
    setSort((s) => {
      const n = { by, desc: s.by === by ? !s.desc : by !== "name" };
      localStorage.setItem("contahub.drive.sort", JSON.stringify(n));
      return n;
    });
  const needle = q.trim().toLowerCase();
  const cmp = (a: Item, b: Item) => {
    const r =
      sort.by === "name"
        ? a.name.localeCompare(b.name, "ro", { numeric: true })
        : sort.by === "size"
          ? (a.size ?? 0) - (b.size ?? 0)
          : (a.modified ?? "").localeCompare(b.modified ?? "");
    return sort.desc ? -r : r;
  };
  const shown = (data?.items ?? [])
    .filter((i) => !needle || i.name.toLowerCase().includes(needle))
    .sort(cmp);
  const files = shown.filter((i) => !i.is_folder);
  const folders = shown.filter((i) => i.is_folder);
  const parent =
    data && data.path.length > 1 ? data.path[data.path.length - 2].id : null;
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
  const go = (id: string) => {
    setFolder(id);
    setView(null);
    setPicked(new Set());
    setQ("");
  };
  const open = (id: string) => {
    if (id === folder) return;
    setBack((b) => [...b, folder]);
    setFwd([]);
    go(id);
  };
  const goBack = () => {
    const prev = back[back.length - 1];
    if (!prev) return;
    setBack((b) => b.slice(0, -1));
    setFwd((f) => [folder, ...f]);
    go(prev);
  };
  const goFwd = () => {
    const next = fwd[0];
    if (!next) return;
    setFwd((f) => f.slice(1));
    setBack((b) => [...b, folder]);
    go(next);
  };
  const keys = (e: React.KeyboardEvent) => {
    const t = e.target as HTMLElement;
    if (t.tagName === "INPUT" && (t as HTMLInputElement).type !== "checkbox")
      return;
    if ((e.altKey && e.key === "ArrowLeft") || e.key === "Backspace") {
      e.preventDefault();
      goBack();
    } else if (e.altKey && e.key === "ArrowRight") {
      e.preventDefault();
      goFwd();
    } else if (e.altKey && e.key === "ArrowUp" && parent) {
      e.preventDefault();
      open(parent);
    } else if (e.key === "F5") {
      e.preventDefault();
      load();
    }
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
        setDoneIds((d) => [...d, ...ids.filter((x) => !d.includes(x))]);
        const x = await extractAll(
          `/organizations/${orgId}/scanned-documents`,
          ids,
          (k, n) => {
            if (n > 1)
              setProgress(
                `${f.name}: împărțit în ${n} facturi, se citește ${k} din ${n}…`,
              );
          },
        );
        const split =
          ids.length > 1
            ? `PDF-ul a fost împărțit în ${ids.length} facturi; `
            : "preluată; ";
        const text = r.duplicates
          ? "era deja în program"
          : !ids.length
            ? r.errors.join("; ")
            : split +
              extractText(ids.length, x) +
              (r.errors.length ? `. ${r.errors.join("; ")}` : "");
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
    setPane("review");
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
            <div className="drive-bar" onKeyDown={keys}>
              <button
                className="b icon"
                title="Înapoi (Alt+←)"
                aria-label="Înapoi"
                disabled={!back.length}
                onClick={goBack}
              >
                ←
              </button>
              <button
                className="b icon"
                title="Înainte (Alt+→)"
                aria-label="Înainte"
                disabled={!fwd.length}
                onClick={goFwd}
              >
                →
              </button>
              <button
                className="b icon"
                title="Mapa de mai sus (Alt+↑)"
                aria-label="Sus"
                disabled={!parent}
                onClick={() => parent && open(parent)}
              >
                ↑
              </button>
              <button
                className="b icon"
                title="Reîmprospătează (F5)"
                aria-label="Reîmprospătează"
                onClick={load}
              >
                ⟳
              </button>
              <input
                className="drive-search"
                placeholder={`Caută în „${data?.folder.name ?? "mapă"}”`}
                value={q}
                onChange={(e) => setQ(e.target.value)}
              />
              <label className="muted small">
                Sortați:{" "}
                <select
                  value={sort.by}
                  onChange={(e) =>
                    sortBy(e.target.value as "name" | "modified" | "size")
                  }
                >
                  <option value="name">Nume</option>
                  <option value="modified">Data modificării</option>
                  <option value="size">Dimensiune</option>
                </select>
              </label>
              <button
                className="b icon"
                title={sort.desc ? "Descrescător" : "Crescător"}
                aria-label="Ordinea"
                onClick={() => sortBy(sort.by)}
              >
                {sort.desc ? "↓" : "↑"}
              </button>
              {canImport && importable.length > 0 && (
                <button
                  className="b"
                  onClick={() =>
                    setPicked((p) =>
                      p.size ===
                      files.filter((f) => importable.includes(f)).length
                        ? new Set()
                        : new Set(
                            files
                              .filter((f) => importable.includes(f))
                              .map((f) => f.id),
                          ),
                    )
                  }
                >
                  {picked.size &&
                  picked.size ===
                    files.filter((f) => importable.includes(f)).length
                    ? "Debifează tot"
                    : "Bifează tot"}
                </button>
              )}
            </div>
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
            <div
              className={`drive-split${pane === "review" && doneIds.length ? " review" : ""}`}
            >
              <div className="drive-list" tabIndex={0} onKeyDown={keys}>
                {!data && !err && <div className="muted pad">Se deschide…</div>}
                {data && (
                  <div className="drive-row drive-head">
                    <button className="nm" onClick={() => sortBy("name")}>
                      Nume {sort.by === "name" ? (sort.desc ? "▼" : "▲") : ""}
                    </button>
                    <button className="dt" onClick={() => sortBy("modified")}>
                      Modificat{" "}
                      {sort.by === "modified" ? (sort.desc ? "▼" : "▲") : ""}
                    </button>
                    <button className="sz" onClick={() => sortBy("size")}>
                      Mărime {sort.by === "size" ? (sort.desc ? "▼" : "▲") : ""}
                    </button>
                  </div>
                )}
                {folders.map((f) => (
                  <button
                    key={f.id}
                    className="drive-row folder"
                    onDoubleClick={() => open(f.id)}
                    onClick={() => open(f.id)}
                  >
                    <span className="ic">📁</span>
                    <span className="nm">{f.name}</span>
                    <span className="muted small dt">{day(f.modified)}</span>
                    <span className="sz" />
                  </button>
                ))}
                {files.map((f) => (
                  <div
                    key={f.id}
                    className={`drive-row${view?.id === f.id ? " sel" : ""}`}
                    onClick={() => {
                      setView(f);
                      setPane("preview");
                    }}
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
                    <span className="muted small dt">{day(f.modified)}</span>
                    <span className="muted small sz">{size(f.size)}</span>
                  </div>
                ))}
                {data && !data.items.length && (
                  <div className="muted pad">
                    {needle
                      ? `Nimic nu conține „${q}” în această mapă.`
                      : "Mapa e goală (se arată doar mapele, PDF, poze și XML)."}
                  </div>
                )}
              </div>
              <div className="drive-view scan-view">
                {doneIds.length > 0 && (
                  <div className="seg pane-tabs" role="tablist">
                    <button
                      className={pane === "preview" ? "on" : ""}
                      onClick={() => setPane("preview")}
                    >
                      Previzualizare
                    </button>
                    <button
                      className={pane === "review" ? "on" : ""}
                      onClick={() => setPane("review")}
                    >
                      Verifică facturile preluate ({doneIds.length})
                    </button>
                  </div>
                )}
                {pane === "review" && doneIds.length > 0 ? (
                  <ScanReview
                    orgId={orgId}
                    ids={doneIds}
                    onChanged={onImported}
                  />
                ) : view ? (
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
