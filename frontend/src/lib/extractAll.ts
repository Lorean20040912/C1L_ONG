import { ApiError, api } from "../api/client";

export interface ExtractResult {
  read: number;
  failed: number;
  /** motivul opririi (AI neconfigurat / nu mai răspunde); restul rămân de citit din listă */
  stopped: string;
  /** ultima eroare (pentru un singur document: de ce nu s-a citit) */
  last: string;
}

/** Citirea cu AI a documentelor scanate, unul după altul (ex. facturile dintr-un PDF împărțit). Documentul pe care
 *  AI-ul nu-l poate citi (422: o anexă, o copertă) se sare; se oprește doar dacă AI-ul nu e configurat (503) sau nu
 *  răspunde de două ori la rând (502: cota zilnică, serviciul căzut). */
export async function extractAll(
  base: string,
  ids: string[],
  onProgress?: (k: number, n: number) => void,
): Promise<ExtractResult> {
  const out: ExtractResult = { read: 0, failed: 0, stopped: "", last: "" };
  let down = 0;
  for (let k = 0; k < ids.length; k++) {
    onProgress?.(k + 1, ids.length);
    try {
      await api(`${base}/${ids[k]}/extract`, { method: "POST" });
      out.read += 1;
      down = 0;
    } catch (e) {
      out.failed += 1;
      out.last = (e as Error).message;
      const status = e instanceof ApiError ? e.status : 0;
      down = status === 502 || status === 0 ? down + 1 : 0;
      if (status === 503 || down >= 2) {
        out.stopped = (e as Error).message;
        break;
      }
    }
  }
  return out;
}

/** Textul scurt pentru rezultat: „toate citite de AI” / „citite de AI 7 din 9; AI: …”. */
export function extractText(n: number, r: ExtractResult): string {
  if (r.read === n) return n > 1 ? "toate citite de AI" : "citită de AI";
  const why = r.stopped || r.last;
  if (n === 1) return `AI: ${why}`;
  return `citite de AI ${r.read} din ${n}` + (why ? `; AI: ${why}` : "");
}
