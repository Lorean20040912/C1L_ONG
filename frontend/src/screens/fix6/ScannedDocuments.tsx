import { joinNumber } from "../../lib/invoiceNumber";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, fileUrl, openFile } from "../../api/client";
import { PostingView } from "../PostingView";
import { OriginalButton } from "../../components/OriginalButton";
import type { DocSource, Scan } from "../../api/fix6";
import { refreshCatalogs, useCatalogs } from "../../catalog/useCatalogs";
import { day, money, parseAmount } from "../../lib/format";
import {
  type ExtractResult,
  extractAll,
  extractText,
} from "../../lib/extractAll";
import { useAction } from "../../lib/useAction";
import { useVatPayer } from "../../lib/useVatPayer";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";

const STATUS: Record<Scan["status"], string> = {
  new: "nou",
  ai_processed: "citit de AI",
  to_review: "de verificat",
  validated: "validat",
  rejected: "respins",
};
const TYPES: Record<string, string> = {
  invoice: "factură",
  receipt: "bon / chitanță",
  act: "act",
  contract: "contract",
  other: "altele",
};
const MIME_BY_EXT: Record<string, string> = {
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

/** Documente scanate: încărcare, citirea câmpurilor de către AI, verificare și validare de contabil. */
interface AiLine {
  description?: string;
  quantity?: number;
  unit?: string;
  unit_price?: number;
  vat_rate?: number;
  amount?: number;
  net_amount?: number;
  gross_amount?: number;
  kind?: string;
}
const KIND_LABELS: Record<string, string> = {
  fixed_asset: "mijloc fix",
  low_value_item: "OMVSD",
  material: "materiale",
  goods: "mărfuri",
  service: "servicii",
};
interface ItemRef {
  id: string;
  code?: string;
  name?: string;
  unit?: string;
  score?: number;
}
interface KindRow {
  line: number;
  description: string;
  kind: string;
  amount: string;
  vat_rate: string | null;
  confidence: string;
  reason: string;
  item?: ItemRef;
  matched_by?: "regula" | "nomenclator" | "nou" | null;
  candidates?: ItemRef[];
  factor?: string; // câte unități de evidență are o unitate de pe factură (aplicat acum)
}
const MATCHED: Record<string, string> = {
  regula: "potrivire ținută minte",
  nomenclator: "găsit în nomenclator",
  nou: "adăugat nou",
};
const AI_LABELS: Record<string, string> = {
  document_type: "tip",
  supplier_name: "furnizor",
  supplier_idno: "IDNO",
  supplier_vat_code: "cod TVA",
  series: "seria",
  doc_number: "nr.",
  doc_date: "data",
  currency: "valuta",
  total_amount: "total",
  vat_total: "TVA",
};

interface DriveInbox {
  found: number;
  imported: number;
  recognized: number;
  duplicates: number;
  skipped: string[];
  errors: string[];
  left: number;
  split?: number;
  document_ids: string[];
}

/** Verificarea datelor introduse cu ce s-a citit de pe factură: totaluri, TVA pe rânduri, câmpuri schimbate. */
function scanChecks(
  ai: Record<string, unknown> | null | undefined,
  form: {
    counterparty_id: string;
    doc_number: string;
    doc_date: string;
    total_amount: string;
    currency: string;
  },
  hasNewSupplier: boolean,
): { ok: boolean; text: string }[] {
  const out: { ok: boolean; text: string }[] = [];
  const total = Number(parseAmount(form.total_amount) ?? NaN);
  const lines = (Array.isArray(ai?.lines) ? ai!.lines : []) as AiLine[];
  if (!form.counterparty_id)
    out.push({
      ok: false,
      text: hasNewSupplier
        ? "Furnizorul nu e în catalog: apăsați „Adaugă furnizorul”."
        : "Alegeți furnizorul.",
    });
  if (!form.doc_number.trim())
    out.push({ ok: false, text: "Lipsește numărul facturii." });
  if (!form.doc_date) out.push({ ok: false, text: "Lipsește data facturii." });
  else {
    const y = Number(form.doc_date.slice(0, 4));
    const now = new Date().getFullYear();
    if (y < now - 1 || y > now)
      out.push({ ok: false, text: `Anul ${y} e neobișnuit: verificați data.` });
  }
  if (lines.length) {
    const gross = lines.reduce(
      (s, l) => s + Number(l.gross_amount ?? l.amount ?? 0),
      0,
    );
    if (Number.isFinite(total) && Math.abs(gross - total) > 0.05)
      out.push({
        ok: false,
        text: `Suma rândurilor (${money(gross.toFixed(2))}) nu dă totalul facturii (${money(total.toFixed(2))}).`,
      });
    else if (Number.isFinite(total))
      out.push({
        ok: true,
        text: `Rândurile dau totalul facturii: ${money(total.toFixed(2))}.`,
      });
    lines.forEach((l, i) => {
      const net = Number(l.net_amount ?? NaN);
      const g = Number(l.gross_amount ?? NaN);
      const r = Number(l.vat_rate ?? 0);
      if (
        Number.isFinite(net) &&
        Number.isFinite(g) &&
        Math.abs(net * (1 + r / 100) - g) > 0.05
      )
        out.push({
          ok: false,
          text: `Rândul ${i + 1}: TVA ${r}% nu se potrivește cu sumele (${net} fără TVA, ${g} cu TVA).`,
        });
      if (
        l.quantity &&
        l.unit_price &&
        Number.isFinite(net) &&
        Math.abs(Number(l.quantity) * Number(l.unit_price) - net) > 0.05 &&
        Math.abs(Number(l.quantity) * Number(l.unit_price) - g) > 0.05
      )
        out.push({
          ok: false,
          text: `Rândul ${i + 1}: cantitatea × prețul (${l.quantity} × ${l.unit_price}) nu dă suma.`,
        });
    });
  }
  if (ai) {
    const diff = (label: string, a: unknown, b: string) => {
      if (
        a !== undefined &&
        a !== null &&
        String(a) !== "" &&
        String(a).trim().toUpperCase() !== b.trim().toUpperCase()
      )
        out.push({
          ok: true,
          text: `${label} schimbat manual (de pe factură s-a citit: ${String(a)}).`,
        });
    };
    diff(
      "Numărul",
      ai.doc_number
        ? joinNumber(ai.series as string | null, String(ai.doc_number))
        : ai.doc_number,
      form.doc_number,
    );
    diff("Data", ai.doc_date, form.doc_date);
    diff("Valuta", ai.currency, form.currency);
    if (
      typeof ai.total_amount === "number" &&
      Number.isFinite(total) &&
      Math.abs(ai.total_amount - total) > 0.005
    )
      out.push({
        ok: true,
        text: `Suma schimbată manual (de pe factură s-a citit: ${money(ai.total_amount.toFixed(2))}).`,
      });
  }
  return out;
}

/** `docId`: arată doar acest document (în pagina facturilor), fără lista și bara proprie. */
export function ScannedDocuments({
  docId,
  onChanged,
}: { docId?: string; onChanged?: () => void } = {}) {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const [rows, setRows] = useState<Scan[]>([]);
  const [sources, setSources] = useState<DocSource[]>([]);
  const [filter, setFilter] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [sel, setSel] = useState<Scan | null>(null);
  const [form, setForm] = useState({
    type: "other",
    counterparty_id: "",
    doc_number: "",
    doc_date: "",
    total_amount: "",
    currency: "MDL",
  });
  const fileInput = useRef<HTMLInputElement>(null);
  const { busy, error, info, run, setError } = useAction();
  // PDF-ul mare se împarte în facturi la încărcare (cu AI, pentru scanuri): poate dura câteva minute
  const [wait, setWait] = useState<string | null>(null);
  const editable = can(role, POSTING_ROLES);
  const base = `/organizations/${orgId}/scanned-documents`;

  const load = useCallback(() => {
    api<Scan[]>(`${base}${filter ? `?status_filter=${filter}` : ""}`)
      .then(setRows)
      .catch((e: Error) => setError(e.message));
  }, [base, filter, setError]);
  useEffect(load, [load]);
  // scanul afișat lângă date, ca factura să se verifice fără altă fereastră
  const [preview, setPreview] = useState<{
    id: string;
    url: string;
    type: string;
  } | null>(null);
  const selId = sel?.id;
  useEffect(() => {
    if (!selId) return;
    let url = "";
    let live = true;
    fileUrl(`${base}/${selId}/file`)
      .then((f) => {
        url = f.url;
        if (live) setPreview({ id: selId, ...f });
        else URL.revokeObjectURL(f.url);
      })
      .catch(() => {});
    return () => {
      live = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [base, selId]);
  // felul propus pentru fiecare rând citit (MF / OMVSD / materiale / mărfuri / servicii): se poate alege înainte de factură
  const [lineKinds, setLineKinds] = useState<
    Record<number, { kind: string; reason: string; chosen: boolean }>
  >({});
  const aiStamp = sel?.ai_at;
  useEffect(() => {
    setLineKinds({});
    if (!selId || !aiStamp) return;
    api<{ index: number; kind: string; reason: string; chosen: boolean }[]>(
      `${base}/${selId}/line-kinds`,
    )
      .then((r) => setLineKinds(Object.fromEntries(r.map((x) => [x.index, x]))))
      .catch(() => {});
  }, [base, selId, aiStamp]);
  const chooseKind = (index: number, kind: string) =>
    selId &&
    api<{ index: number; kind: string; reason: string; chosen: boolean }[]>(
      `${base}/${selId}/line-kind`,
      { method: "POST", body: { index, kind: kind || null } },
    )
      .then((r) => setLineKinds(Object.fromEntries(r.map((x) => [x.index, x]))))
      .catch((e: Error) => setError(e.message));
  useEffect(() => {
    api<DocSource[]>(`/organizations/${orgId}/document-sources`)
      .then((s) => setSources(s.filter((x) => x.is_active)))
      .catch(() => {});
  }, [orgId]);

  const choose = (s: Scan) => {
    if (s.id !== sel?.id) {
      setKinds(null);
      setPick({});
      setFound({});
      // factura deja creată din scan: rândurile cu bunul legat, ca legarea să se poată schimba până la înregistrare
      api<{ rows: KindRow[]; warnings: string[] }>(
        `${base}/${s.id}/invoice-lines`,
      )
        .then((r) =>
          setKinds({ scanId: s.id, rows: r.rows, warnings: r.warnings }),
        )
        .catch(() => {});
    }
    setSel(s);
    setForm({
      type: s.type ?? "other",
      counterparty_id: s.counterparty_id ?? "",
      doc_number: s.doc_number ?? "",
      doc_date: s.doc_date ?? "",
      total_amount: s.total_amount ?? "",
      currency: s.currency ?? "MDL",
    });
  };
  const refresh = (s: Scan) => {
    setRows((r) => r.map((x) => (x.id === s.id ? s : x)));
    choose(s);
    onChanged?.();
  };

  const upload = (files: FileList | null) =>
    run(async () => {
      const list = Array.from(files ?? []);
      if (list.length === 0) return;
      let ok = 0;
      const problems: string[] = [];
      const splits: string[] = [];
      for (const f of list) {
        const ext = f.name.split(".").pop()?.toLowerCase() ?? "";
        const mime = MIME_BY_EXT[ext];
        if (!mime) {
          problems.push(`${f.name}: se acceptă PDF, PNG sau JPEG`);
          continue;
        }
        const isPdf = mime === "application/pdf";
        if (f.size > (isPdf ? 50 : 10) * 1024 * 1024) {
          problems.push(`${f.name}: depășește ${isPdf ? 50 : 10} MB`);
          continue;
        }
        if (isPdf)
          setWait(
            `Se încarcă „${f.name}”: PDF-ul cu mai multe facturi se împarte în facturi… poate dura câteva minute.`,
          );
        try {
          const r = await api<{
            id: string;
            parts?: string[] | null;
            split_warning?: string | null;
          }>(base, {
            method: "POST",
            body: {
              file_name: f.name,
              mime_type: mime,
              content_base64: toBase64(await f.arrayBuffer()),
              source_id: sourceId || null,
            },
          });
          ok += r.parts?.length || 1;
          if (r.parts && r.parts.length > 1) {
            // facturile din pachet se citesc pe loc, una după alta (altfel ar trebui deschisă fiecare)
            const x = await extractAll(base, r.parts, (k, n) =>
              setWait(
                `„${f.name}” a fost împărțit în ${n} facturi; se citește ${k} din ${n}… poate dura câteva minute.`,
              ),
            );
            splits.push(
              `PDF-ul „${f.name}” a fost împărțit în ${r.parts.length} facturi, ` +
                extractText(r.parts.length, x) +
                (r.split_warning ? ` (${r.split_warning})` : ""),
            );
          }
        } catch (e) {
          problems.push(`${f.name}: ${(e as Error).message}`);
        } finally {
          setWait(null);
        }
      }
      if (fileInput.current) fileInput.current.value = "";
      load();
      const head = [`${ok} documente încărcate`, ...splits].join(". ");
      if (problems.length) throw new Error(`${head}. ${problems.join("; ")}`);
      return `${head}.`;
    });

  const patchBody = () => {
    const sum = form.total_amount.trim()
      ? parseAmount(form.total_amount)
      : null;
    if (form.total_amount.trim() && (!sum || Number(sum) <= 0))
      throw new Error("Suma trebuie să fie pozitivă, cu cel mult 2 zecimale");
    return {
      type: form.type,
      counterparty_id: form.counterparty_id || null,
      doc_number: form.doc_number.trim() || null,
      doc_date: form.doc_date || null,
      total_amount: sum,
      currency: form.currency.trim().toUpperCase() || null,
    };
  };
  const save = () =>
    run(async () => {
      refresh(
        await api<Scan>(`${base}/${sel!.id}`, {
          method: "PATCH",
          body: patchBody(),
        }),
      );
      return "Câmpurile au fost salvate.";
    });
  const post = (
    s: Scan,
    action: "extract" | "validate" | "reject" | "reopen",
    done: string,
    save_first = false,
  ) =>
    run(async () => {
      if (save_first)
        await api(`${base}/${s.id}`, { method: "PATCH", body: patchBody() });
      refresh(await api<Scan>(`${base}/${s.id}/${action}`, { method: "POST" }));
      return done;
    });
  // „un rând pe cotă de TVA” (ex. 7 000 cu TVA 8% și 5 000 cu TVA 20%): alegerea se ține minte
  // nealeasă încă: plătitorul de TVA pornește cu rânduri pe cote (8%, 20%…), neplătitorul cu pozițiile din nomenclator
  const vatPayer = useVatPayer(orgId);
  const [byVatChoice, setByVat] = useState(() =>
    localStorage.getItem("contahub.scan.byVat"),
  );
  const byVat = byVatChoice === null ? vatPayer === true : byVatChoice === "1";
  const [kinds, setKinds] = useState<{
    scanId: string;
    rows: KindRow[];
    warnings: string[];
  } | null>(null);
  // legarea unui rând de alt bun din nomenclator (cu factorul ambalajului: 1 bax = 12 buc); se ține minte pe furnizor
  const [pick, setPick] = useState<
    Record<number, { id: string; factor: string }>
  >({});
  const [found, setFound] = useState<Record<number, ItemRef[]>>({});
  // „Schimbă articolul…” deschis pe rând; contorul reîncarcă înregistrările după schimbarea felului
  const [relink, setRelink] = useState<Record<number, boolean>>({});
  const [postKey, setPostKey] = useState(0);
  const setInvoiceKind = (k: KindRow, kind: string) =>
    run(async () => {
      if (!kinds) return;
      const r = await api<Partial<KindRow>>(
        `${base}/${kinds.scanId}/invoice-line-kind`,
        { method: "POST", body: { line: k.line, kind } },
      );
      setKinds(
        (cur) =>
          cur && {
            ...cur,
            rows: cur.rows.map((x) =>
              x.line === k.line
                ? {
                    ...x,
                    kind,
                    reason: r.reason ?? x.reason,
                    confidence: "high",
                    item: r.item,
                    matched_by: r.matched_by ?? x.matched_by,
                    candidates: r.candidates ?? [],
                  }
                : x,
            ),
          },
      );
      setPostKey((n) => n + 1);
      return `Rândul „${k.description}”: ${KIND_LABELS[kind]}.`;
    });
  const searchItems = (k: KindRow) =>
    run(async () => {
      const q = window.prompt("Caută în nomenclator:", k.description);
      if (!q || !kinds) return;
      const r = await api<ItemRef[]>(
        `${base}/${kinds.scanId}/items?q=${encodeURIComponent(q)}`,
      );
      setFound((f) => ({ ...f, [k.line]: r }));
      if (r[0])
        setPick((p) => ({
          ...p,
          [k.line]: {
            id: r[0].id,
            factor: p[k.line]?.factor ?? k.factor ?? "1",
          },
        }));
      return r.length
        ? `${r.length} bunuri găsite: alegeți din listă.`
        : "Nimic găsit.";
    });
  const matchLine = (k: KindRow) =>
    run(async () => {
      const p = pick[k.line];
      if (!p || !kinds) return;
      const factor = parseAmount(p.factor || "1") || 1;
      const r = await api<{
        item: ItemRef;
        quantity: string | null;
        kind: string;
      }>(`${base}/${kinds.scanId}/match`, {
        method: "POST",
        body: { line: k.line, stock_item_id: p.id, factor, remember: true },
      });
      setKinds(
        (cur) =>
          cur && {
            ...cur,
            rows: cur.rows.map((x) =>
              x.line === k.line
                ? {
                    ...x,
                    item: r.item,
                    matched_by: "regula",
                    factor: String(factor),
                    kind: r.kind,
                    candidates: (x.candidates ?? []).filter(
                      (c) => c.id !== r.item.id,
                    ),
                  }
                : x,
            ),
          },
      );
      setPick(({ [k.line]: _done, ...rest }) => rest);
      return `Rândul e legat de „${r.item.name}”${factor !== 1 ? ` (cantitatea ${r.quantity} ${r.item.unit})` : ""}; data viitoare se leagă singur.`;
    });
  const toInvoice = (s: Scan) =>
    run(async () => {
      if (!locked)
        await api(`${base}/${s.id}`, { method: "PATCH", body: patchBody() });
      const r = await api<{
        lines: number;
        kinds: KindRow[];
        warnings: string[];
      }>(`${base}/${s.id}/to-invoice`, {
        method: "POST",
        body: { group_by_vat: byVat },
      });
      setKinds({ scanId: s.id, rows: r.kinds, warnings: r.warnings });
      setPick({});
      setFound({});
      load();
      const check = r.kinds.filter((k) => k.confidence !== "high").length;
      return (
        `Factura primită a fost creată (${r.lines} rânduri, poza rămâne atașată).` +
        (check ? ` ${check} rânduri de verificat (felul sau contul).` : "") +
        " Verificați înregistrările de mai jos și apăsați „Înregistrează”."
      );
    });
  const addSupplier = (s: Scan) =>
    run(async () => {
      const ns = s.new_supplier!;
      const name = window.prompt(
        "Denumirea furnizorului (verificați):",
        ns.name,
      );
      if (!name) return "";
      const idno =
        window.prompt("IDNO (13 cifre; gol dacă nu are):", ns.idno ?? "") ?? "";
      const r = await api<Scan>(`${base}/${s.id}/create-supplier`, {
        method: "POST",
        body: { name: name.trim(), idno: idno.trim() || null },
      });
      refreshCatalogs(orgId);
      refresh(r);
      return `Furnizorul „${name.trim()}” a fost adăugat și pus pe document.`;
    });
  const remove = (s: Scan) =>
    run(async () => {
      if (!window.confirm(`Ștergeți documentul „${s.file_name}”?`)) return;
      await api(`${base}/${s.id}`, { method: "DELETE" });
      setSel(null);
      load();
      onChanged?.();
      return "Documentul a fost șters.";
    });

  const locked = sel?.status === "validated";
  const invoiceMade = !!kinds && kinds.scanId === sel?.id;
  const isInvoiceType = ["invoice", "e_invoice", "act"].includes(form.type);
  const checks = sel ? scanChecks(sel.ai_fields, form, !!sel.new_supplier) : [];
  const step1Done = checks.every((c) => c.ok);
  // câmpul schimbat față de ce s-a citit de pe factură: galben, cu valoarea citită; câmpul gol obligatoriu: roșu
  const mark = (
    key: "doc_number" | "doc_date" | "total_amount" | "currency",
  ) => {
    const v = form[key].trim();
    const raw = sel?.ai_fields?.[key];
    // numărul citit de AI vine fără serie; pe ecran se compară cu seria lipită, cum e tipărit pe factură
    const a =
      key === "doc_number" && raw
        ? joinNumber(sel?.ai_fields?.series as string | null, String(raw))
        : raw;
    if (!v && key !== "currency")
      return {
        className: key === "total_amount" ? "num missing" : "missing",
        title: "Obligatoriu",
      };
    const same =
      a === undefined || a === null || a === ""
        ? true
        : key === "total_amount"
          ? Math.abs(Number(a) - Number(parseAmount(v) ?? NaN)) < 0.005
          : String(a).trim().toUpperCase() === v.toUpperCase();
    const base = key === "total_amount" ? "num" : "";
    return same
      ? { className: base }
      : { className: `${base} changed`, title: `De pe factură: ${String(a)}` };
  };
  const postInvoice = (s: Scan) =>
    run(async () => {
      await api(`/organizations/${orgId}/invoices/${s.id}/post`, {
        method: "POST",
      });
      const fresh = await api<Scan[]>(base);
      setRows(fresh);
      const me = fresh.find((x) => x.id === s.id);
      if (me) setSel(me);
      onChanged?.();
      return "Factura a fost înregistrată.";
    });

  const pickedRow = docId ? rows.find((x) => x.id === docId) : undefined;
  useEffect(() => {
    if (pickedRow && sel?.id !== pickedRow.id) choose(pickedRow);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pickedRow?.id]);
  return (
    <>
      {!docId && (
        <>
          <h1>Documente scanate (AI)</h1>
          <ReadOnlyNote
            show={!editable}
            what="scanurile le încarcă și le validează contabilul"
          />
          <div className="bar">
            <label>
              Starea{" "}
              <select
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                aria-label="Starea"
              >
                <option value="">toate</option>
                {Object.entries(STATUS).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
            {editable && (
              <>
                <label>
                  Sursa{" "}
                  <select
                    value={sourceId}
                    onChange={(e) => setSourceId(e.target.value)}
                    aria-label="Sursa"
                  >
                    <option value="">încărcare manuală</option>
                    {sources.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name}
                      </option>
                    ))}
                  </select>
                </label>
                <input
                  ref={fileInput}
                  type="file"
                  multiple
                  accept=".pdf,.png,.jpg,.jpeg"
                  aria-label="Fișiere de încărcat"
                  onChange={(e) => upload(e.target.files)}
                  disabled={busy}
                />
              </>
            )}
            {editable && (
              <button
                className="b"
                disabled={busy}
                title="Ia facturile puse în Google Drive, în folderul „De încărcat” (pe luni sau grămadă), și le recunoaște cu AI"
                onClick={() =>
                  run(async () => {
                    setWait(
                      "Se preiau facturile din Drive; PDF-urile cu mai multe facturi se împart… poate dura câteva minute.",
                    );
                    let r: DriveInbox;
                    let x: ExtractResult | null = null;
                    try {
                      r = await api<DriveInbox>(
                        `${base}/drive-inbox?extract=false`,
                        { method: "POST" },
                      );
                      load();
                      x = await extractAll(base, r.document_ids, (k, n) =>
                        setWait(
                          `Se citesc cu AI facturile preluate: ${k} din ${n}…`,
                        ),
                      );
                    } finally {
                      setWait(null);
                    }
                    load();
                    r.recognized = x.read;
                    if (x.stopped)
                      r.errors.push(
                        `AI: ${x.stopped} (restul se citesc din listă)`,
                      );
                    const parts = [
                      `${r.imported} preluate din Drive`,
                      r.split ? `${r.split} PDF-uri împărțite în facturi` : "",
                      r.recognized ? `${r.recognized} recunoscute` : "",
                      r.duplicates ? `${r.duplicates} erau deja` : "",
                      r.left ? `mai sunt ${r.left} — apăsați din nou` : "",
                      r.skipped.length
                        ? `${r.skipped.length} sărite (nu sunt PDF/poză)`
                        : "",
                    ].filter(Boolean);
                    if (r.errors.length)
                      throw new Error(
                        `${parts.join(", ")}. Probleme: ${r.errors.join("; ")}`,
                      );
                    return r.found === 0
                      ? "Folderul „De încărcat” din Drive e gol: puneți acolo facturile scanate (PDF sau poze)."
                      : `${parts.join(", ")}. Verificați-le mai jos.`;
                  })
                }
              >
                Preia din Google Drive
              </button>
            )}
            <button className="b" onClick={load}>
              Actualizează
            </button>
          </div>
          {wait && <div className="msg info">{wait}</div>}
          <Messages error={error} info={info} />
          <table className="grid">
            <thead>
              <tr>
                <th>Fișierul</th>
                <th>Tipul</th>
                <th>Furnizorul</th>
                <th>Nr.</th>
                <th>Data</th>
                <th className="num">Suma</th>
                <th>Starea</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((s) => (
                <tr
                  key={s.id}
                  className={sel?.id === s.id ? "sel" : ""}
                  onClick={() => choose(s)}
                >
                  <td>{s.file_name}</td>
                  <td>{TYPES[s.type ?? "other"]}</td>
                  <td>{s.counterparty}</td>
                  <td>{s.doc_number}</td>
                  <td>{day(s.doc_date)}</td>
                  <td className="num">
                    {s.total_amount
                      ? `${money(s.total_amount)} ${s.currency ?? ""}`
                      : ""}
                  </td>
                  <td>{STATUS[s.status]}</td>
                </tr>
              ))}
              {rows.length === 0 && (
                <tr>
                  <td colSpan={7} className="muted">
                    Nu sunt documente scanate. Încărcați PDF (până la 50 MB; cel
                    cu mai multe facturi se împarte singur) sau poze PNG / JPEG
                    (până la 10 MB).
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </>
      )}
      {docId && <Messages error={error} info={info} />}
      {sel && (!docId || sel.id === docId) && (
        <section className="scan-split">
          <div className="scan-view">
            {preview?.id === sel.id ? (
              preview.type.startsWith("image/") ? (
                <img src={preview.url} alt={sel.file_name ?? ""} />
              ) : (
                <iframe src={preview.url} title={sel.file_name ?? ""} />
              )
            ) : (
              <div className="muted">Se încarcă scanul…</div>
            )}
          </div>
          <div className="scan-work">
            <h2>{sel.file_name}</h2>
            <div className="bar">
              <button
                className="b"
                onClick={() => run(() => openFile(`${base}/${sel.id}/file`))}
              >
                Deschide scanul mare
              </button>
              <OriginalButton orgId={orgId} documentId={sel.id} />
              {editable && !locked && !invoiceMade && (
                <button
                  className="b"
                  onClick={() =>
                    post(
                      sel,
                      "extract",
                      "AI a citit documentul; verificați câmpurile.",
                    )
                  }
                  disabled={busy}
                >
                  {sel.ai_fields ? "Citește din nou cu AI" : "Citește cu AI"}
                </button>
              )}
            </div>

            <ol className="stepper">
              <li className={step1Done ? "done" : "now"}>
                <span>{step1Done ? "✓" : "1"}</span>Date verificate
              </li>
              <li className={invoiceMade ? "done" : step1Done ? "now" : ""}>
                <span>{invoiceMade ? "✓" : "2"}</span>Factura creată
              </li>
              <li className={sel.is_posted ? "done" : invoiceMade ? "now" : ""}>
                <span>{sel.is_posted ? "✓" : "3"}</span>Înregistrată
              </li>
            </ol>
            <div className="scard">
              <h3 className="step">1. Verificați datele facturii</h3>
              {sel.new_supplier && editable && !locked && (
                <div className="hint keep">
                  Furnizor nou, nu e în catalog: <b>{sel.new_supplier.name}</b>{" "}
                  {sel.new_supplier.idno
                    ? `(IDNO ${sel.new_supplier.idno})`
                    : "(fără IDNO)"}
                  .{" "}
                  <button
                    className="b primary"
                    disabled={busy}
                    onClick={() => addSupplier(sel)}
                  >
                    Adaugă furnizorul
                  </button>
                </div>
              )}
              <div className="form">
                <label htmlFor="sc-type">Tipul</label>
                <select
                  id="sc-type"
                  value={form.type}
                  disabled={!editable || locked}
                  onChange={(e) => setForm({ ...form, type: e.target.value })}
                >
                  {Object.entries(TYPES).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
                <label htmlFor="sc-cp">Furnizorul</label>
                <select
                  id="sc-cp"
                  className={form.counterparty_id ? "" : "missing"}
                  value={form.counterparty_id}
                  disabled={!editable || locked}
                  onChange={(e) =>
                    setForm({ ...form, counterparty_id: e.target.value })
                  }
                >
                  <option value="">— alegeți —</option>
                  {catalogs.counterparties.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name} {c.idno ?? ""}
                    </option>
                  ))}
                </select>
                <label htmlFor="sc-nr">Seria și numărul</label>
                <input
                  id="sc-nr"
                  {...mark("doc_number")}
                  value={form.doc_number}
                  disabled={!editable || locked}
                  onChange={(e) =>
                    setForm({ ...form, doc_number: e.target.value })
                  }
                />
                <label htmlFor="sc-date">Data</label>
                <input
                  id="sc-date"
                  {...mark("doc_date")}
                  type="date"
                  value={form.doc_date}
                  disabled={!editable || locked}
                  onChange={(e) =>
                    setForm({ ...form, doc_date: e.target.value })
                  }
                />
                <label htmlFor="sc-sum">Suma</label>
                <input
                  id="sc-sum"
                  {...mark("total_amount")}
                  value={form.total_amount}
                  disabled={!editable || locked}
                  onChange={(e) =>
                    setForm({ ...form, total_amount: e.target.value })
                  }
                />
                <label htmlFor="sc-cur">Valuta</label>
                <input
                  id="sc-cur"
                  {...mark("currency")}
                  value={form.currency}
                  maxLength={3}
                  disabled={!editable || locked}
                  onChange={(e) =>
                    setForm({ ...form, currency: e.target.value })
                  }
                />
              </div>
              {Array.isArray(sel.ai_fields?.lines) &&
                (sel.ai_fields!.lines as AiLine[]).length > 0 &&
                !kinds && (
                  <>
                    <table className="grid" style={{ marginTop: 6 }}>
                      <thead>
                        <tr>
                          <th>Poziția</th>
                          <th>Cant.</th>
                          <th>U.m.</th>
                          <th>Preț</th>
                          <th>TVA %</th>
                          <th>Suma cu TVA</th>
                          <th title="Mijloc fix: valoarea unitară peste pragul din politica contabilă (12 000 lei implicit). OMVSD: bun de folosință sub prag. Mărfuri: pentru revânzare. Alegerea dumneavoastră se folosește la „Creează factura”.">
                            Felul
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {(sel.ai_fields.lines as AiLine[]).map((l, i) => (
                          <tr key={i}>
                            <td>{l.description}</td>
                            <td className="num">{l.quantity ?? ""}</td>
                            <td>{l.unit ?? ""}</td>
                            <td className="num">{l.unit_price ?? ""}</td>
                            <td className="num">{l.vat_rate ?? ""}</td>
                            <td className="num">
                              {l.gross_amount ?? l.amount ?? ""}
                            </td>
                            <td title={lineKinds[i]?.reason ?? ""}>
                              {lineKinds[i] && editable && !locked ? (
                                <select
                                  className={`kind-sel${lineKinds[i].chosen ? " on" : ""}`}
                                  aria-label={`Felul rândului ${i + 1}`}
                                  value={lineKinds[i].kind}
                                  onChange={(e) =>
                                    void chooseKind(i, e.target.value)
                                  }
                                >
                                  {Object.entries(KIND_LABELS).map(([k, v]) => (
                                    <option key={k} value={k}>
                                      {v}
                                    </option>
                                  ))}
                                </select>
                              ) : lineKinds[i] ? (
                                KIND_LABELS[lineKinds[i].kind]
                              ) : l.kind ? (
                                (KIND_LABELS[l.kind] ?? l.kind)
                              ) : (
                                ""
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                      <tfoot>
                        {(() => {
                          const ls = sel.ai_fields!.lines as AiLine[];
                          const g = ls.reduce(
                            (s, l) =>
                              s + Number(l.gross_amount ?? l.amount ?? 0),
                            0,
                          );
                          const n = ls.reduce(
                            (s, l) =>
                              s +
                              Number(
                                l.net_amount ?? l.gross_amount ?? l.amount ?? 0,
                              ),
                            0,
                          );
                          return (
                            <tr>
                              <td colSpan={5}>
                                <b>Total</b> · fără TVA {money(n.toFixed(2))} ·
                                TVA {money((g - n).toFixed(2))}
                              </td>
                              <td className="num">
                                <b>{money(g.toFixed(2))}</b>
                              </td>
                              <td />
                            </tr>
                          );
                        })()}
                      </tfoot>
                    </table>
                  </>
                )}
              {sel.ai_fields && (
                <details className="muted">
                  <summary>Tot ce a citit AI</summary>
                  {Object.entries(sel.ai_fields)
                    .filter(
                      ([k]) =>
                        !["lines", "vat_breakdown", "confidence"].includes(k),
                    )
                    .map(([k, v]) => `${AI_LABELS[k] ?? k}: ${String(v)}`)
                    .join("; ")}
                </details>
              )}

              {(() => {
                if (!checks.length) return null;
                const bad = checks.filter((c) => !c.ok).length;
                return (
                  <div
                    className={
                      bad ? "scan-checks warn-box" : "scan-checks ok-box"
                    }
                  >
                    <b>
                      {bad
                        ? `Verificare: ${bad} de corectat`
                        : "Verificare: totul se potrivește"}
                    </b>
                    {checks.map((c) => (
                      <div key={c.text}>
                        {c.ok ? "✓" : "⚠"} {c.text}
                      </div>
                    ))}
                  </div>
                );
              })()}
            </div>
            {isInvoiceType && (
              <>
                <div className="scard">
                  <h3 className="step">2. Factura: felul rândurilor</h3>
                  {!kinds && (
                    <div className="muted">
                      Apăsați „Creează factura”: programul împarte rândurile în
                      mărfuri, materiale, servicii sau mijloace fixe și arată
                      înregistrările contabile.
                    </div>
                  )}
                  {kinds && (
                    <>
                      {kinds.warnings.map((w) => (
                        <div key={w} className="warn">
                          ⚠ {w}
                        </div>
                      ))}
                      <table className="grid" style={{ marginTop: 6 }}>
                        <thead>
                          <tr>
                            <th>Poziția</th>
                            <th>Felul</th>
                            <th>TVA %</th>
                            <th>Suma cu TVA</th>
                            <th>Nomenclator</th>
                          </tr>
                        </thead>
                        <tbody>
                          {kinds.rows.map((k) => (
                            <tr key={k.line}>
                              <td>{k.description}</td>
                              <td title={k.reason}>
                                {editable && !sel.is_posted ? (
                                  <select
                                    className={`kind-sel${k.confidence !== "high" ? " check" : ""}`}
                                    aria-label={`Felul: ${k.description}`}
                                    value={k.kind}
                                    disabled={busy}
                                    onChange={(e) =>
                                      setInvoiceKind(k, e.target.value)
                                    }
                                  >
                                    {Object.entries(KIND_LABELS).map(
                                      ([v, t]) => (
                                        <option key={v} value={v}>
                                          {t}
                                        </option>
                                      ),
                                    )}
                                  </select>
                                ) : (
                                  (KIND_LABELS[k.kind] ?? k.kind)
                                )}
                                {k.confidence !== "high" && (
                                  <div className="late small">verificați</div>
                                )}
                              </td>
                              <td className="num">{k.vat_rate ?? ""}</td>
                              <td className="num">{money(k.amount)}</td>
                              <td>
                                {k.item ? (
                                  <>
                                    {k.item.name}
                                    {k.matched_by && (
                                      <span
                                        className={
                                          k.matched_by === "nou"
                                            ? "late"
                                            : "muted"
                                        }
                                      >
                                        {" "}
                                        ({MATCHED[k.matched_by]})
                                      </span>
                                    )}
                                    {!relink[k.line] ? (
                                      editable &&
                                      !sel.is_posted && (
                                        <div>
                                          <button
                                            className="link small"
                                            title="Dacă bunul există deja în nomenclator sub alt nume, legați rândul de el (fără să se mai adauge unul nou)"
                                            onClick={() =>
                                              setRelink((m) => ({
                                                ...m,
                                                [k.line]: true,
                                              }))
                                            }
                                          >
                                            Schimbă articolul…
                                          </button>
                                        </div>
                                      )
                                    ) : (
                                      <div style={{ marginTop: 3 }}>
                                        <select
                                          aria-label="Alt articol din nomenclator"
                                          value={pick[k.line]?.id ?? ""}
                                          onChange={(e) =>
                                            setPick((p) => ({
                                              ...p,
                                              [k.line]: {
                                                id: e.target.value,
                                                factor:
                                                  p[k.line]?.factor ??
                                                  k.factor ??
                                                  "1",
                                              },
                                            }))
                                          }
                                        >
                                          <option value="">
                                            — alegeți articolul existent —
                                          </option>
                                          {[
                                            ...(found[k.line] ?? []),
                                            ...(k.candidates ?? []),
                                          ]
                                            .filter(
                                              (c, i, a) =>
                                                a.findIndex(
                                                  (x) => x.id === c.id,
                                                ) === i && c.id !== k.item?.id,
                                            )
                                            .map((c) => (
                                              <option key={c.id} value={c.id}>
                                                {c.name} ({c.unit}){" "}
                                                {c.score !== undefined
                                                  ? `${c.score}%`
                                                  : ""}
                                              </option>
                                            ))}
                                        </select>{" "}
                                        <button
                                          className="b"
                                          disabled={busy}
                                          onClick={() => searchItems(k)}
                                        >
                                          Caută
                                        </button>
                                        {pick[k.line]?.id && (
                                          <>
                                            {" "}
                                            1 unitate de pe factură ={" "}
                                            <input
                                              aria-label="Unități de evidență într-o unitate de pe factură"
                                              style={{ width: 50 }}
                                              value={pick[k.line].factor}
                                              onChange={(e) =>
                                                setPick((p) => ({
                                                  ...p,
                                                  [k.line]: {
                                                    ...p[k.line],
                                                    factor: e.target.value,
                                                  },
                                                }))
                                              }
                                            />{" "}
                                            <button
                                              className="b primary"
                                              disabled={busy}
                                              onClick={() => matchLine(k)}
                                            >
                                              Leagă
                                            </button>
                                          </>
                                        )}
                                      </div>
                                    )}
                                  </>
                                ) : (
                                  <span className="muted">—</span>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </>
                  )}
                </div>
                <div className="scard">
                  <h3 className="step">3. Înregistrările contabile</h3>
                  {kinds ? (
                    <PostingView
                      key={`${sel.id}-${sel.is_posted}-${postKey}`}
                      route="invoices"
                      documentId={sel.id}
                      title={sel.file_name ?? ""}
                      compact
                    />
                  ) : (
                    <div className="muted">
                      Apar aici după „Creează factura”, înainte de înregistrare.
                    </div>
                  )}
                </div>
              </>
            )}

            {editable && (
              <div className="bar scan-actions">
                {isInvoiceType &&
                  sel.status !== "rejected" &&
                  !sel.is_posted && (
                    <>
                      {!kinds ? (
                        <button
                          className="b primary big"
                          onClick={() => toInvoice(sel)}
                          disabled={busy}
                        >
                          Creează factura →
                        </button>
                      ) : (
                        <button
                          className="b primary big"
                          onClick={() => postInvoice(sel)}
                          disabled={busy}
                        >
                          ✓ Înregistrează
                        </button>
                      )}
                      {!kinds && (
                        <label
                          className="check"
                          title="Ex.: 7 000 cu TVA 8% și 5 000 cu TVA 20% — fără poziții în nomenclator"
                        >
                          <input
                            type="checkbox"
                            checked={byVat}
                            onChange={(e) => {
                              setByVat(e.target.checked ? "1" : "0");
                              localStorage.setItem(
                                "contahub.scan.byVat",
                                e.target.checked ? "1" : "0",
                              );
                            }}
                          />
                          <span>un rând pe cotă de TVA</span>
                        </label>
                      )}
                    </>
                  )}
                {sel.is_posted && (
                  <b className="ok">✓ Factura e înregistrată</b>
                )}
                {!isInvoiceType && !locked && (
                  <button
                    className="b primary"
                    onClick={() =>
                      post(sel, "validate", "Documentul a fost validat.", true)
                    }
                    disabled={busy}
                  >
                    Validează
                  </button>
                )}
                {!locked && !invoiceMade && (
                  <button className="b" onClick={save} disabled={busy}>
                    Salvează
                  </button>
                )}
                {!locked && !invoiceMade && (
                  <button
                    className="b"
                    onClick={() =>
                      post(sel, "reject", "Documentul a fost respins.")
                    }
                    disabled={busy}
                  >
                    Respinge
                  </button>
                )}
                {(locked || sel.status === "rejected") &&
                  !sel.is_posted &&
                  !invoiceMade && (
                    <button
                      className="b"
                      onClick={() =>
                        post(
                          sel,
                          "reopen",
                          "Documentul a fost redeschis pentru verificare.",
                        )
                      }
                      disabled={busy}
                    >
                      Redeschide
                    </button>
                  )}
                {!locked && !invoiceMade && (
                  <button
                    className="b"
                    onClick={() => remove(sel)}
                    disabled={busy}
                  >
                    Șterge
                  </button>
                )}
              </div>
            )}
          </div>
        </section>
      )}
    </>
  );
}
