import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, openFile } from "../api/client";
import { STATUS_LABELS, toBase64, type StoredFile } from "../api/storage";

/** „Deschide originalul” (Drive / folder) + starea încărcării; opțional „Atașează originalul” pentru documente fără scan. */
export function OriginalButton({ orgId, documentId, canAttach = false }: { orgId: string; documentId?: string; canAttach?: boolean }) {
  const [file, setFile] = useState<StoredFile | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const base = `/organizations/${orgId}/storage`;

  const load = useCallback(async () => {
    if (!documentId) return setFile(null);
    try {
      setFile(await api<StoredFile | null>(`${base}/documents/${documentId}/original`));
    } catch (e) {
      setFile(null);
      if (!(e instanceof ApiError && e.status === 404)) setError((e as Error).message);
    }
  }, [base, documentId]);
  useEffect(() => {
    load();
  }, [load]);

  const open = async () => {
    if (!file) return;
    setError(null);
    try {
      if (file.status === "uploaded" && file.remote_url) window.open(file.remote_url, "_blank", "noopener");
      else await openFile(`${base}/files/${file.id}/content`);
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const attach = async (f: File | undefined) => {
    if (!f || !documentId) return;
    setBusy(true);
    setError(null);
    try {
      const body = { file_name: f.name, mime_type: f.type || "application/octet-stream", content_base64: toBase64(await f.arrayBuffer()) };
      setFile(await api<StoredFile>(`${base}/documents/${documentId}/original`, { method: "POST", body }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  };

  if (!documentId) return null;
  return (
    <>
      {file && (
        <>
          <button className="b" onClick={open} title={file.remote_path ?? undefined}>
            Deschide originalul
          </button>
          <span className={`badge ${file.status === "uploaded" ? "ok" : file.status === "error" ? "bad" : ""}`} title={file.last_error ?? undefined}>
            stocare: {STATUS_LABELS[file.status]}
          </span>
        </>
      )}
      {!file && canAttach && (
        <label className="b">
          Atașează originalul
          <input ref={input} type="file" hidden onChange={(e) => attach(e.target.files?.[0])} disabled={busy} />
        </label>
      )}
      {error && <span className="error" role="alert">{error}</span>}
    </>
  );
}
