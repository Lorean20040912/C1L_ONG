import { useEffect, useState } from "react";
import { api, browserDownload, setSaveHandler } from "../api/client";
import { DrivePickModal, toBase64 } from "./FilePick";

export const SAVE_PREF = "contahub.save.where"; // ask | pc

interface Pending {
  blob: Blob;
  name: string;
  done: () => void;
}
interface LastDrive {
  id: string;
  name: string;
}

type PickerWindow = Window & {
  showSaveFilePicker?: (o: { suggestedName: string }) => Promise<{
    createWritable: () => Promise<{
      write: (b: Blob) => Promise<void>;
      close: () => Promise<void>;
    }>;
  }>;
};

/** „Unde salvez?”: la orice raport, borderou sau tabel descărcat — pe calculator (cu alegerea mapei) sau în Google Drive. */
export function SaveChooser({ orgId }: { orgId: string }) {
  const [p, setP] = useState<Pending | null>(null);
  const [name, setName] = useState("");
  const [drive, setDrive] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [remember, setRemember] = useState(false);
  const lastKey = `contahub.save.drive.${orgId}`;
  const [last, setLast] = useState<LastDrive | null>(() => {
    try {
      return JSON.parse(localStorage.getItem(lastKey) ?? "null");
    } catch {
      return null;
    }
  });
  useEffect(() => {
    setSaveHandler(
      (blob, n) =>
        new Promise<void>((done) => {
          if (localStorage.getItem(SAVE_PREF) === "pc") {
            browserDownload(blob, n);
            return done();
          }
          setErr(null);
          setMsg(null);
          setName(n);
          setRemember(false);
          setP({ blob, name: n, done });
        }),
    );
    return () => setSaveHandler(null);
  }, []);
  if (!p) return null;
  const close = () => {
    p.done();
    setP(null);
  };
  const toPc = async () => {
    if (remember) localStorage.setItem(SAVE_PREF, "pc");
    const w = window as PickerWindow;
    if (w.showSaveFilePicker) {
      try {
        const h = await w.showSaveFilePicker({ suggestedName: name });
        const out = await h.createWritable();
        await out.write(p.blob);
        await out.close();
        return close();
      } catch (e) {
        if ((e as Error).name === "AbortError") return;
      }
    }
    browserDownload(p.blob, name);
    close();
  };
  const toDrive = async (f: LastDrive) => {
    setBusy(true);
    setErr(null);
    try {
      await api(`/organizations/${orgId}/drive/upload`, {
        method: "POST",
        body: {
          file_name: name,
          folder_id: f.id,
          mime_type: p.blob.type || null,
          content_base64: await toBase64(new File([p.blob], name)),
        },
      });
      localStorage.setItem(lastKey, JSON.stringify(f));
      setLast(f);
      setMsg(`Salvat în Google Drive, mapa „${f.name}”`);
      setTimeout(close, 1200);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="modal-back" onClick={close}>
      <div
        className="hub-modal save-chooser"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="modal-head">
          <h2>Unde salvez documentul?</h2>
          <button className="b" onClick={close}>
            ×
          </button>
        </header>
        <div className="save-body">
          <label>
            Numele fișierului
            <input value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <div className="save-opts">
            <button className="save-opt" onClick={() => void toPc()}>
              <span className="ic">💻</span>
              <b>Pe calculator</b>
              <span className="muted">alegeți mapa și numele</span>
            </button>
            <button
              className="save-opt"
              disabled={busy}
              onClick={() => setDrive(true)}
            >
              <span className="ic">☁</span>
              <b>În Google Drive</b>
              <span className="muted">alegeți mapa din Drive</span>
            </button>
            {last && (
              <button
                className="save-opt"
                disabled={busy}
                onClick={() => void toDrive(last)}
              >
                <span className="ic">📁</span>
                <b>Drive: „{last.name}”</b>
                <span className="muted">mapa de data trecută</span>
              </button>
            )}
          </div>
          <label className="muted">
            <input
              type="checkbox"
              checked={remember}
              onChange={(e) => setRemember(e.target.checked)}
            />{" "}
            Salvează mereu pe calculator, fără să mai întrebi (se schimbă în
            „Arhiva documentelor”)
          </label>
          {busy && <p className="muted">Se salvează…</p>}
          {msg && <div className="msg ok">{msg}</div>}
          {err && <div className="msg error">{err}</div>}
        </div>
      </div>
      {drive && (
        <DrivePickModal
          orgId={orgId}
          folderMode
          onClose={() => setDrive(false)}
          onPick={(it) => {
            setDrive(false);
            void toDrive({ id: it[0].id, name: it[0].name });
          }}
        />
      )}
    </div>
  );
}
