import { useEffect, useState } from "react";
import { fileUrl } from "../../api/client";

/** Fișierul de la API (PDF sau poză) afișat în pagină. */
export function FilePreview({ path, name }: { path: string; name: string }) {
  const [f, setF] = useState<{
    path: string;
    url: string;
    type: string;
  } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let url = "";
    let live = true;
    setErr(null);
    fileUrl(path)
      .then((x) => {
        url = x.url;
        if (live) setF({ path, ...x });
        else URL.revokeObjectURL(x.url);
      })
      .catch((e: Error) => live && setErr(e.message));
    return () => {
      live = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [path]);
  if (err) return <div className="muted pad">{err}</div>;
  if (!f || f.path !== path)
    return <div className="muted pad">Se deschide fișierul…</div>;
  if (f.type.startsWith("image/")) return <img src={f.url} alt={name} />;
  if (f.type.includes("xml"))
    return <iframe src={f.url} title={name} sandbox="" />;
  return <iframe src={f.url} title={name} />;
}
