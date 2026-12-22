import { useCallback, useEffect, useRef, useState } from "react";
import { api, openFile } from "../../api/client";
import { OriginalButton } from "../../components/OriginalButton";
import type { DocSource, Scan } from "../../api/fix6";
import { refreshCatalogs, useCatalogs } from "../../catalog/useCatalogs";
import { day, money, parseAmount } from "../../lib/format";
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
}

export function ScannedDocuments() {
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
  const editable = can(role, POSTING_ROLES);
  const base = `/organizations/${orgId}/scanned-documents`;

  const load = useCallback(() => {
    api<Scan[]>(`${base}${filter ? `?status_filter=${filter}` : ""}`)
      .then(setRows)
      .catch((e: Error) => setError(e.message));
  }, [base, filter, setError]);
  useEffect(load, [load]);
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
      if (s.status === "validated")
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
  };

  const upload = (files: FileList | null) =>
    run(async () => {
      const list = Array.from(files ?? []);
      if (list.length === 0) return;
      let ok = 0;
      const problems: string[] = [];
      for (const f of list) {
        const ext = f.name.split(".").pop()?.toLowerCase() ?? "";
        const mime = MIME_BY_EXT[ext];
        if (!mime) {
          problems.push(`${f.name}: se acceptă PDF, PNG sau JPEG`);
          continue;
        }
        if (f.size > 10 * 1024 * 1024) {
          problems.push(`${f.name}: depășește 10 MB`);
          continue;
        }
        try {
          await api(base, {
            method: "POST",
            body: {
              file_name: f.name,
              mime_type: mime,
              content_base64: toBase64(await f.arrayBuffer()),
              source_id: sourceId || null,
            },
          });
          ok += 1;
        } catch (e) {
          problems.push(`${f.name}: ${(e as Error).message}`);
        }
      }
      if (fileInput.current) fileInput.current.value = "";
      load();
      if (problems.length)
        throw new Error(`${ok} încărcate. ${problems.join("; ")}`);
      return `${ok} documente încărcate.`;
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
        " Deschideți-o din „Facturi primite” pentru înregistrare."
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
      return "Documentul a fost șters.";
    });

  const locked = sel?.status === "validated";

  return (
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
                const r = await api<DriveInbox>(`${base}/drive-inbox`, {
                  method: "POST",
                });
                load();
                const parts = [
                  `${r.imported} preluate din Drive`,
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
                Nu sunt documente scanate. Încărcați PDF, PNG sau JPEG (până la
                10 MB).
              </td>
            </tr>
          )}
        </tbody>
      </table>
      {sel && (
        <section>
          <h2>{sel.file_name}</h2>
          <div className="bar">
            <button
              className="b"
              onClick={() => run(() => openFile(`${base}/${sel.id}/file`))}
            >
              Vezi scanul
            </button>
            <OriginalButton orgId={orgId} documentId={sel.id} />
            {editable && !locked && (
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
                Citește cu AI
              </button>
            )}
          </div>
          {sel.ai_fields && (
            <div className="hint keep">
              Propus de AI:{" "}
              {Object.entries(sel.ai_fields)
                .filter(
                  ([k]) =>
                    !["lines", "vat_breakdown", "confidence"].includes(k),
                )
                .map(([k, v]) => `${AI_LABELS[k] ?? k}: ${String(v)}`)
                .join("; ")}
              {Array.isArray(sel.ai_fields.lines) &&
                sel.ai_fields.lines.length > 0 && (
                  <table className="grid" style={{ marginTop: 6 }}>
                    <thead>
                      <tr>
                        <th>Poziția</th>
                        <th>Cant.</th>
                        <th>U.m.</th>
                        <th>Preț</th>
                        <th>TVA %</th>
                        <th>Suma cu TVA</th>
                        <th>Felul (AI)</th>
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
                          <td>
                            {l.kind ? (KIND_LABELS[l.kind] ?? l.kind) : ""}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
            </div>
          )}
          {kinds && (
            <div className="hint keep">
              <b>Rândurile facturii create:</b>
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
                    <th>De ce</th>
                  </tr>
                </thead>
                <tbody>
                  {kinds.rows.map((k) => (
                    <tr key={k.line}>
                      <td>{k.description}</td>
                      <td>
                        {KIND_LABELS[k.kind] ?? k.kind}
                        {k.confidence !== "high" && (
                          <span className="late"> (verificați)</span>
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
                                  k.matched_by === "nou" ? "late" : "muted"
                                }
                              >
                                {" "}
                                ({MATCHED[k.matched_by]})
                              </span>
                            )}
                            <div style={{ marginTop: 3 }}>
                              <select
                                aria-label="Alt bun din nomenclator"
                                value={pick[k.line]?.id ?? ""}
                                onChange={(e) =>
                                  setPick((p) => ({
                                    ...p,
                                    [k.line]: {
                                      id: e.target.value,
                                      factor:
                                        p[k.line]?.factor ?? k.factor ?? "1",
                                    },
                                  }))
                                }
                              >
                                <option value="">— alt bun —</option>
                                {[
                                  ...(found[k.line] ?? []),
                                  ...(k.candidates ?? []),
                                ]
                                  .filter(
                                    (c, i, a) =>
                                      a.findIndex((x) => x.id === c.id) === i &&
                                      c.id !== k.item?.id,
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
                          </>
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </td>
                      <td className="muted">{k.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {sel.new_supplier && editable && !locked && (
            <div className="hint keep">
              Furnizor nou, nu e în catalog: <b>{sel.new_supplier.name}</b>{" "}
              {sel.new_supplier.idno
                ? `(IDNO ${sel.new_supplier.idno})`
                : "(fără IDNO)"}
              .{" "}
              <button
                className="b"
                disabled={busy}
                onClick={() => addSupplier(sel)}
              >
                Verific și adaug furnizorul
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
            <label htmlFor="sc-nr">Număr</label>
            <input
              id="sc-nr"
              value={form.doc_number}
              disabled={!editable || locked}
              onChange={(e) => setForm({ ...form, doc_number: e.target.value })}
            />
            <label htmlFor="sc-date">Data</label>
            <input
              id="sc-date"
              type="date"
              value={form.doc_date}
              disabled={!editable || locked}
              onChange={(e) => setForm({ ...form, doc_date: e.target.value })}
            />
            <label htmlFor="sc-sum">Suma</label>
            <input
              id="sc-sum"
              className="num"
              value={form.total_amount}
              disabled={!editable || locked}
              onChange={(e) =>
                setForm({ ...form, total_amount: e.target.value })
              }
            />
            <label htmlFor="sc-cur">Valuta</label>
            <input
              id="sc-cur"
              value={form.currency}
              maxLength={3}
              disabled={!editable || locked}
              onChange={(e) => setForm({ ...form, currency: e.target.value })}
            />
          </div>
          {editable && (
            <div className="bar">
              {!locked && (
                <>
                  <button className="b" onClick={save} disabled={busy}>
                    Salvează
                  </button>
                  <button
                    className="b primary"
                    onClick={() =>
                      post(sel, "validate", "Documentul a fost validat.", true)
                    }
                    disabled={busy}
                  >
                    Validează
                  </button>
                  <button
                    className="b"
                    onClick={() =>
                      post(sel, "reject", "Documentul a fost respins.")
                    }
                    disabled={busy}
                  >
                    Respinge
                  </button>
                </>
              )}
              {sel.status !== "rejected" && !sel.is_posted && (
                <>
                  <button
                    className="b"
                    onClick={() => toInvoice(sel)}
                    disabled={busy}
                  >
                    Factură din scan
                  </button>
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
                </>
              )}
              {(locked || sel.status === "rejected") && !sel.is_posted && (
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
              {!locked && (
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
        </section>
      )}
    </>
  );
}
