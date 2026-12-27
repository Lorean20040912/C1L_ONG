import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";

/** Fișierul ales: de pe calculator (conținutul în base64) sau din Google Drive (id-ul, serverul îl descarcă). */
export interface Picked {
  file_name: string;
  content_base64?: string;
  drive_file_id?: string;
}

interface Item {
  id: string;
  name: string;
  mime: string;
  is_folder: boolean;
  modified: string | null;
}
interface Browse {
  folder: { id: string; name: string };
  path: { id: string; name: string }[];
  items: Item[];
}

export function toBase64(f: File): Promise<string> {
  return new Promise((ok, fail) => {
    const r = new FileReader();
    r.onload = () => ok(String(r.result).split(",")[1] ?? "");
    r.onerror = () => fail(new Error("Fișierul nu se poate citi"));
    r.readAsDataURL(f);
  });
}

/** Două butoane: „De pe calculator” și „Din Google Drive”. Același rezultat, oricare sursă. */
export function FilePick({
  orgId,
  accept,
  label = "Alege fișierul",
  onPick,
  disabled,
  multiple,
  compact,
}: {
  orgId: string;
  accept?: string;
  label?: string;
  onPick: (files: Picked[]) => void;
  disabled?: boolean;
  multiple?: boolean;
  compact?: boolean;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [drive, setDrive] = useState(false);
  const [over, setOver] = useState(false);
  const take = async (list: FileList | File[]) => {
    const out: Picked[] = [];
    for (const f of Array.from(list))
      out.push({ file_name: f.name, content_base64: await toBase64(f) });
    if (out.length) onPick(multiple ? out : out.slice(0, 1));
  };
  return (
    <div
      className={`fpick${over ? " over" : ""}${compact ? " compact" : ""}`}
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        void take(e.dataTransfer.files);
      }}
    >
      {!compact && <span className="fpick-label">{label}</span>}
      <button
        className="b primary"
        disabled={disabled}
        title="Atașează de pe calculator"
        onClick={() => input.current?.click()}
      >
        {compact ? "📎" : "💻 De pe calculator"}
      </button>
      <button
        className="b"
        disabled={disabled}
        title="Atașează din Google Drive"
        onClick={() => setDrive(true)}
      >
        {compact ? "☁" : "☁ Din Google Drive"}
      </button>
      {!compact && <span className="muted">sau trageți fișierul aici</span>}
      <input
        ref={input}
        type="file"
        hidden
        accept={accept}
        multiple={multiple}
        onChange={(e) => {
          if (e.target.files) void take(e.target.files);
          e.target.value = "";
        }}
      />
      {drive && (
        <DrivePickModal
          orgId={orgId}
          accept={accept}
          multiple={multiple}
          onClose={() => setDrive(false)}
          onPick={(items) => {
            setDrive(false);
            onPick(
              items.map((i) => ({ file_name: i.name, drive_file_id: i.id })),
            );
          }}
        />
      )}
    </div>
  );
}

/** Răsfoirea Google Drive pentru alegerea unuia sau mai multor fișiere (înapoi, sus, căutare în mapă). */
export function DrivePickModal({
  orgId,
  accept,
  multiple,
  onClose,
  onPick,
  folderMode,
}: {
  orgId: string;
  accept?: string;
  multiple?: boolean;
  onClose: () => void;
  onPick: (items: Item[]) => void;
  /** alegerea unei mape (nu a unui fișier): butonul „Alege mapa aceasta” */
  folderMode?: boolean;
}) {
  const key = `contahub.drive.folder.${orgId}`;
  const [folder, setFolder] = useState(
    () => localStorage.getItem(key) ?? "root",
  );
  const [data, setData] = useState<Browse | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [back, setBack] = useState<string[]>([]);
  const [q, setQ] = useState("");
  const [picked, setPicked] = useState<Item[]>([]);
  const exts = (accept ?? "")
    .split(",")
    .map((x) => x.trim().toLowerCase())
    .filter((x) => x.startsWith("."));
  const load = useCallback(() => {
    setErr(null);
    setData(null);
    api<Browse>(
      `/organizations/${orgId}/drive/browse?folder=${encodeURIComponent(folder)}`,
    )
      .then((d) => {
        setData(d);
        localStorage.setItem(key, folder);
      })
      .catch((e: Error) => setErr(e.message));
  }, [orgId, folder, key]);
  useEffect(load, [load]);
  const go = (id: string) => {
    setBack((b) => [...b, folder]);
    setFolder(id);
    setQ("");
  };
  const ok = (i: Item) =>
    i.is_folder ||
    !exts.length ||
    exts.some((x) => i.name.toLowerCase().endsWith(x));
  const items = (data?.items ?? [])
    .filter((i) => i.name.toLowerCase().includes(q.trim().toLowerCase()))
    .sort(
      (a, b) =>
        Number(b.is_folder) - Number(a.is_folder) ||
        a.name.localeCompare(b.name, "ro", { numeric: true }),
    );
  return (
    <div className="modal-back" onClick={onClose}>
      <div
        className="hub-modal"
        style={{ height: "80vh" }}
        onClick={(e) => e.stopPropagation()}
      >
        <header className="modal-head">
          <h2>
            ☁{" "}
            {folderMode
              ? "Alegeți mapa din Google Drive"
              : "Alegeți din Google Drive"}
          </h2>
          <button className="b" onClick={onClose}>
            ×
          </button>
        </header>
        <div className="drive-bar">
          <button
            className="b"
            disabled={!back.length}
            title="Înapoi"
            onClick={() => {
              const b = [...back];
              const prev = b.pop();
              setBack(b);
              if (prev) setFolder(prev);
            }}
          >
            ←
          </button>
          <button
            className="b"
            title="Sus"
            disabled={!data || data.path.length < 2}
            onClick={() =>
              data && go(data.path[data.path.length - 2]?.id ?? "root")
            }
          >
            ↑
          </button>
          <button className="b" title="Reîmprospătează" onClick={load}>
            ⟳
          </button>
          <span className="crumbs-inline">
            {data?.path.map((p) => (
              <button key={p.id} className="link" onClick={() => go(p.id)}>
                {p.name} ›
              </button>
            ))}
          </span>
          <input
            placeholder="Caută în mapă…"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        </div>
        {err && <div className="msg error">{err}</div>}
        {!data && !err && <p className="muted pad">Se încarcă…</p>}
        <ul className="fpick-list">
          {items.map((i) => {
            const sel = picked.some((p) => p.id === i.id);
            return (
              <li
                key={i.id}
                className={`${ok(i) ? "" : "off"}${sel ? " sel" : ""}`}
                onDoubleClick={() =>
                  i.is_folder ? go(i.id) : ok(i) && onPick([i])
                }
                onClick={() => {
                  if (i.is_folder) return go(i.id);
                  if (folderMode || !ok(i)) return;
                  setPicked((p) =>
                    multiple
                      ? sel
                        ? p.filter((x) => x.id !== i.id)
                        : [...p, i]
                      : [i],
                  );
                }}
              >
                <span>{i.is_folder ? "📁" : sel ? "☑" : "📄"}</span>
                <span className="nm">{i.name}</span>
                <span className="muted">
                  {i.modified ? i.modified.slice(0, 10) : ""}
                </span>
              </li>
            );
          })}
          {data && !items.length && <li className="muted">Mapa e goală</li>}
        </ul>
        <footer className="modal-foot">
          <span className="muted">
            {picked.length
              ? `Ales: ${picked.map((p) => p.name).join(", ")}`
              : "Clic pe fișier ca să-l alegeți"}
          </span>
          <span style={{ flex: 1 }} />
          <button className="b" onClick={onClose}>
            Renunță
          </button>
          {folderMode ? (
            <button
              className="b primary"
              disabled={!data}
              onClick={() =>
                data &&
                onPick([
                  {
                    id: data.folder.id,
                    name: data.folder.name,
                    mime: "folder",
                    is_folder: true,
                    modified: null,
                  },
                ])
              }
            >
              Alege mapa „{data?.folder.name ?? "…"}”
            </button>
          ) : (
            <button
              className="b primary"
              disabled={!picked.length}
              onClick={() => onPick(picked)}
            >
              Alege
            </button>
          )}
        </footer>
      </div>
    </div>
  );
}
