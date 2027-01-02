import { useCallback, useEffect, useRef, useState } from "react";
import { api, fileUrl } from "../../api/client";
import { toBase64, type Picked } from "../../components/FilePick";
import { day, money } from "../../lib/format";

/** Plata din raport, cât îi trebuie panoului cu documente. */
export interface DocRow {
  id: string;
  code: string | null;
  pay_date: string | null;
  pay_doc: string | null;
  docs_text: string | null;
  payee: string | null;
  description: string | null;
  amount_mdl: string;
  excluded: boolean;
  doc_ids: string[];
  files: { id: string; name: string }[];
}
interface DriveItem {
  id: string;
  name: string;
  mime: string;
  is_folder: boolean;
  modified: string | null;
}
interface Browse {
  folder: { id: string; name: string };
  path: { id: string; name: string }[];
  items: DriveItem[];
}
type Src =
  | { kind: "doc"; id: string; name: string }
  | { kind: "file"; id: string; name: string }
  | { kind: "drive"; id: string; name: string; mime: string }
  | { kind: "local"; file: File; name: string };

const PREVIEW = /pdf|image\/|xml|text\//;

/** Fișierul arătat în panou: PDF și poze direct în pagină, restul se descarcă. */
function Viewer({ orgId, src }: { orgId: string; src: Src | null }) {
  const [view, setView] = useState<{ url: string; type: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let url: string | null = null;
    let gone = false;
    setView(null);
    setErr(null);
    if (!src) return;
    const done = (v: { url: string; type: string }) => {
      url = v.url;
      if (gone) URL.revokeObjectURL(v.url);
      else setView(v);
    };
    if (src.kind === "local")
      done({ url: URL.createObjectURL(src.file), type: src.file.type });
    else {
      const base = `/organizations/${orgId}`;
      const path =
        src.kind === "doc"
          ? `${base}/donor/documents/${src.id}/original`
          : src.kind === "file"
            ? `${base}/donor/files/${src.id}`
            : `${base}/drive/files/${encodeURIComponent(src.id)}`;
      fileUrl(path)
        .then(done)
        .catch((e: Error) => !gone && setErr(e.message));
    }
    return () => {
      gone = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [orgId, src]);
  if (!src) return <div className="dp-empty">Alegeți un document.</div>;
  if (err) return <div className="msg error">{err}</div>;
  if (!view) return <div className="dp-empty">Se deschide {src.name}…</div>;
  if (view.type.startsWith("image/"))
    return (
      <div className="dp-view img">
        <img src={view.url} alt={src.name} />
      </div>
    );
  if (PREVIEW.test(view.type))
    return <iframe className="dp-view" src={view.url} title={src.name} />;
  return (
    <div className="dp-empty">
      Fișierul nu se poate arăta în pagină.{" "}
      <a href={view.url} download={src.name}>
        ⬇ Descarcă {src.name}
      </a>
    </div>
  );
}

/**
 * Documentele confirmative alături de raport: ale plății alese (din program), din Google Drive sau de pe calculator.
 * Fișierul din Drive / de pe calculator se atașează la plata aleasă cu un clic.
 */
export function DocsPane({
  orgId,
  rows,
  sel,
  setSel,
  onAttach,
  lineName,
}: {
  orgId: string;
  rows: DocRow[];
  sel: string | null;
  setSel: (id: string) => void;
  onAttach: (files: Picked[], rowId: string) => Promise<void>;
  lineName: (code: string | null) => string;
}) {
  const [tab, setTab] = useState<"row" | "drive" | "local">(
    () =>
      (localStorage.getItem("contahub.docs.tab") as
        | "row"
        | "drive"
        | "local") ?? "row",
  );
  useEffect(() => localStorage.setItem("contahub.docs.tab", tab), [tab]);
  const [src, setSrc] = useState<Src | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const live = rows.filter((r) => !r.excluded);
  const i = live.findIndex((r) => r.id === sel);
  const row = i >= 0 ? live[i] : null;
  const docs: Src[] = row
    ? [
        ...row.doc_ids.map(
          (id, k): Src => ({
            kind: "doc",
            id,
            name:
              row.doc_ids.length > 1
                ? `Documentul ${k + 1} din program`
                : "Documentul din program",
          }),
        ),
        ...row.files.map(
          (f): Src => ({ kind: "file", id: f.id, name: f.name }),
        ),
      ]
    : [];
  // plata nouă aleasă → primul ei document se deschide singur
  useEffect(() => {
    if (tab === "row") setSrc(docs[0] ?? null);
    setMsg(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sel, tab, row?.doc_ids.length, row?.files.length]);
  const go = (d: number) => {
    if (!live.length) return;
    const k = i < 0 ? 0 : (i + d + live.length) % live.length;
    setSel(live[k].id);
  };
  const nextMissing = () => {
    for (let s = 1; s <= live.length; s++) {
      const r = live[((i < 0 ? -1 : i) + s) % live.length];
      if (!r.doc_ids.length && !r.files.length) return setSel(r.id);
    }
    setMsg("Toate plățile au documente.");
  };
  const attach = async (p: Picked[]) => {
    if (!row) return setMsg("Alegeți întâi plata (clic pe rând în stânga).");
    await onAttach(p, row.id);
    setMsg(`Atașat la plata ${row.pay_doc ?? ""} ${row.payee ?? ""}`.trim());
  };
  const missing = live.filter(
    (r) => !r.doc_ids.length && !r.files.length,
  ).length;

  return (
    <div className="docs-pane">
      <nav className="dp-tabs">
        <button
          className={tab === "row" ? "on" : ""}
          onClick={() => setTab("row")}
        >
          📄 Plata aleasă
        </button>
        <button
          className={tab === "drive" ? "on" : ""}
          onClick={() => setTab("drive")}
        >
          ☁ Google Drive
        </button>
        <button
          className={tab === "local" ? "on" : ""}
          onClick={() => setTab("local")}
        >
          💻 Calculator
        </button>
      </nav>
      <div className="dp-pay">
        <button
          className="b"
          title="Plata de mai sus (↑)"
          onClick={() => go(-1)}
        >
          ◀
        </button>
        <div className="dp-pay-info">
          {row ? (
            <>
              <b>
                {i + 1}/{live.length} · {row.pay_doc || "fără nr."} ·{" "}
                {day(row.pay_date)} · {money(row.amount_mdl)} lei
              </b>
              <span>
                {row.payee} — {row.description}
              </span>
              <span className="muted">{lineName(row.code)}</span>
            </>
          ) : (
            <span className="muted">
              Clic pe o plată din stânga — documentele ei apar aici.
            </span>
          )}
        </div>
        <button
          className="b"
          title="Plata de mai jos (↓)"
          onClick={() => go(1)}
        >
          ▶
        </button>
        <button
          className="b"
          title="Următoarea plată fără niciun document"
          disabled={!missing}
          onClick={nextMissing}
        >
          ⏭ fără document ({missing})
        </button>
      </div>
      {msg && <div className="msg">{msg}</div>}
      {tab === "row" && (
        <div className="dp-list">
          {row && !docs.length && (
            <span className="chip red">
              Plata nu are documente — luați-le din Drive sau de pe calculator
            </span>
          )}
          {docs.map((d) => (
            <button
              key={`${d.kind}-${"id" in d ? d.id : d.name}`}
              className={`chip${src && "id" in src && "id" in d && src.id === d.id ? " on" : ""}`}
              onClick={() => setSrc(d)}
            >
              {d.kind === "doc" ? "🧾" : "📎"} {d.name}
            </button>
          ))}
        </div>
      )}
      {tab === "drive" && (
        <DriveList
          orgId={orgId}
          onOpen={setSrc}
          current={src}
          onAttach={attach}
        />
      )}
      {tab === "local" && (
        <LocalList onOpen={setSrc} current={src} onAttach={attach} />
      )}
      <Viewer orgId={orgId} src={src} />
    </div>
  );
}

function DriveList({
  orgId,
  onOpen,
  current,
  onAttach,
}: {
  orgId: string;
  onOpen: (s: Src) => void;
  current: Src | null;
  onAttach: (p: Picked[]) => Promise<void>;
}) {
  const key = `contahub.drive.folder.${orgId}`;
  const [folder, setFolder] = useState(
    () => localStorage.getItem(key) ?? "root",
  );
  const [data, setData] = useState<Browse | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const load = useCallback(() => {
    setErr(null);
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
  if (err)
    return (
      <div className="msg error">
        {err} — Google Drive se leagă la Administrare → Stocarea documentelor.
      </div>
    );
  if (!data) return <div className="dp-empty">Se deschide Drive…</div>;
  const items = data.items
    .filter((x) => x.name.toLowerCase().includes(q.trim().toLowerCase()))
    .sort(
      (a, b) =>
        Number(b.is_folder) - Number(a.is_folder) ||
        a.name.localeCompare(b.name, "ro", { numeric: true }),
    );
  const cur = current?.kind === "drive" ? current : null;
  return (
    <div className="dp-browse">
      <div className="crumbs">
        {data.path.map((p, k) => (
          <span key={p.id}>
            {k > 0 && <span className="sep">›</span>}
            <button onClick={() => setFolder(p.id)}>{p.name}</button>
          </span>
        ))}
        <input
          placeholder="Caută în mapă"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
      </div>
      <ul className="dp-files">
        {items.map((x) => (
          <li key={x.id} className={cur?.id === x.id ? "on" : ""}>
            <button
              className="link"
              onClick={() =>
                x.is_folder
                  ? setFolder(x.id)
                  : onOpen({
                      kind: "drive",
                      id: x.id,
                      name: x.name,
                      mime: x.mime,
                    })
              }
            >
              {x.is_folder
                ? "📁"
                : x.mime.includes("pdf")
                  ? "📕"
                  : x.mime.startsWith("image/")
                    ? "🖼"
                    : "📄"}{" "}
              {x.name}
            </button>
            {!x.is_folder && (
              <button
                className="b link"
                title="Atașează la plata aleasă"
                onClick={() =>
                  void onAttach([{ file_name: x.name, drive_file_id: x.id }])
                }
              >
                📎
              </button>
            )}
          </li>
        ))}
        {!items.length && <li className="muted">Mapa e goală.</li>}
      </ul>
    </div>
  );
}

function LocalList({
  onOpen,
  current,
  onAttach,
}: {
  onOpen: (s: Src) => void;
  current: Src | null;
  onAttach: (p: Picked[]) => Promise<void>;
}) {
  const [files, setFiles] = useState<File[]>([]);
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const add = (list: FileList | null) => {
    if (!list?.length) return;
    const fs = Array.from(list);
    setFiles((f) => [...fs, ...f]);
    onOpen({ kind: "local", file: fs[0], name: fs[0].name });
  };
  const cur = current?.kind === "local" ? current.file : null;
  return (
    <div className="dp-browse">
      <div
        className={`dp-drop${over ? " over" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          add(e.dataTransfer.files);
        }}
        onClick={() => input.current?.click()}
      >
        Trageți aici fișierele de pe calculator sau <u>alegeți-le</u> — se văd
        fără să se încarce în program
        <input
          ref={input}
          type="file"
          multiple
          hidden
          onChange={(e) => add(e.target.files)}
        />
      </div>
      <ul className="dp-files">
        {files.map((f, k) => (
          <li key={`${f.name}-${k}`} className={cur === f ? "on" : ""}>
            <button
              className="link"
              onClick={() => onOpen({ kind: "local", file: f, name: f.name })}
            >
              {f.type.includes("pdf")
                ? "📕"
                : f.type.startsWith("image/")
                  ? "🖼"
                  : "📄"}{" "}
              {f.name}
            </button>
            <button
              className="b link"
              title="Atașează la plata aleasă (se încarcă în program)"
              onClick={async () =>
                onAttach([
                  { file_name: f.name, content_base64: await toBase64(f) },
                ])
              }
            >
              📎
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
