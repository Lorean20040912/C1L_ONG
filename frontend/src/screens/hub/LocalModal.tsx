import { useRef, useState } from "react";
import { api } from "../../api/client";
import { useShell } from "../../shell/tabs";

const MIME: Record<string, string> = {
  pdf: "application/pdf",
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
};

function toBase64(buf: ArrayBuffer): string {
  let s = "";
  const bytes = new Uint8Array(buf);
  for (let i = 0; i < bytes.length; i += 0x8000)
    s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

/** Facturile de pe calculator: trageți fișierele aici sau alegeți fișiere / o mapă întreagă; fiecare se încarcă și
 *  se citește cu AI pe rând, cu rezultatul arătat pe loc. */
export function LocalModal({
  onClose,
  onImported,
}: {
  onClose: () => void;
  onImported: () => void;
}) {
  const { orgId } = useShell();
  const base = `/organizations/${orgId}/scanned-documents`;
  const files = useRef<HTMLInputElement>(null);
  const folder = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState<string | null>(null);
  const [log, setLog] = useState<{ name: string; ok: boolean; text: string }[]>(
    [],
  );

  async function send(list: File[]) {
    const good = list.filter(
      (f) => MIME[f.name.split(".").pop()?.toLowerCase() ?? ""],
    );
    const skipped = list.length - good.length;
    setBusy(true);
    setLog([]);
    for (let i = 0; i < good.length; i++) {
      const f = good[i];
      setProgress(`Se încarcă ${i + 1} din ${good.length}: ${f.name}`);
      const add = (ok: boolean, text: string) =>
        setLog((l) => [...l, { name: f.name, ok, text }]);
      const isPdf = f.name.toLowerCase().endsWith(".pdf");
      if (f.size > (isPdf ? 50 : 10) * 1024 * 1024) {
        add(false, isPdf ? "mai mare de 50 MB" : "mai mare de 10 MB");
        continue;
      }
      if (isPdf && f.size > 1024 * 1024)
        setProgress(
          `Se încarcă ${i + 1} din ${good.length}: ${f.name} — PDF-ul cu mai multe facturi se împarte și se citește, poate dura câteva minute…`,
        );
      try {
        const doc = await api<{ id: string; parts?: string[] | null }>(base, {
          method: "POST",
          body: {
            file_name: f.name,
            mime_type: MIME[f.name.split(".").pop()!.toLowerCase()],
            content_base64: toBase64(await f.arrayBuffer()),
          },
        });
        const ids = doc.parts?.length ? doc.parts : [doc.id];
        let read = 0;
        let aiError = "";
        for (let k = 0; k < ids.length && !aiError; k++) {
          if (ids.length > 1)
            setProgress(
              `${f.name}: împărțit în ${ids.length} facturi, se citește ${k + 1} din ${ids.length}…`,
            );
          try {
            await api(`${base}/${ids[k]}/extract`, { method: "POST" });
            read += 1;
          } catch (e) {
            aiError = (e as Error).message;
          }
        }
        const split =
          ids.length > 1
            ? `PDF-ul a fost împărțit în ${ids.length} facturi; `
            : "";
        if (!aiError)
          add(
            true,
            ids.length > 1
              ? `${split}toate citite de AI`
              : "încărcată și citită de AI",
          );
        else
          add(
            true,
            `${split || "încărcată; "}citite ${read} din ${ids.length}; AI: ${aiError}`,
          );
      } catch (e) {
        add(false, (e as Error).message);
      }
    }
    setProgress(
      `Gata: ${good.length} fișiere` +
        (skipped ? ` (${skipped} sărite: nu sunt PDF sau poze)` : "") +
        ". Le găsiți în listă la „De verificat”.",
    );
    setBusy(false);
    if (files.current) files.current.value = "";
    if (folder.current) folder.current.value = "";
    onImported();
  }

  return (
    <div className="modal-back" onClick={busy ? undefined : onClose}>
      <div
        className="modal hub-modal"
        role="dialog"
        aria-label="Din calculator"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="modal-head">
          <h2>💻 Facturi de pe calculator</h2>
          <button
            className="b"
            onClick={onClose}
            disabled={busy}
            aria-label="Închide"
          >
            ✕
          </button>
        </header>
        <div
          className={`drop${over ? " over" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setOver(true);
          }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setOver(false);
            if (!busy) void send(Array.from(e.dataTransfer.files));
          }}
        >
          <div className="drop-ic">⤓</div>
          <b>Trageți aici facturile (PDF sau poze)</b>
          <div className="muted">
            Un PDF scanat cu mai multe facturi se împarte singur, câte un
            document pe factură (PDF până la 50 MB, poze până la 10 MB).
          </div>
          <div className="muted">sau</div>
          <div className="bar center">
            <button
              className="b primary big"
              disabled={busy}
              onClick={() => files.current?.click()}
            >
              Alege fișiere
            </button>
            <button
              className="b big"
              disabled={busy}
              onClick={() => folder.current?.click()}
            >
              Alege o mapă întreagă
            </button>
          </div>
          <input
            ref={files}
            type="file"
            multiple
            hidden
            accept=".pdf,.png,.jpg,.jpeg"
            aria-label="Fișiere"
            onChange={(e) => void send(Array.from(e.target.files ?? []))}
          />
          <input
            ref={folder}
            type="file"
            hidden
            aria-label="Mapă"
            {...({ webkitdirectory: "", directory: "" } as Record<
              string,
              string
            >)}
            onChange={(e) => void send(Array.from(e.target.files ?? []))}
          />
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
          <span className="grow" />
          <button className="b" onClick={onClose} disabled={busy}>
            Închide
          </button>
        </footer>
      </div>
    </div>
  );
}
