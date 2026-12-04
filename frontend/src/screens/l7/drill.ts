import type { ShellApi } from "../../shell/tabs";

/** Ce se deschide la click pe o cifră (decriptarea datelor raportului, cap. 11.1.3). */
export interface Drill {
  kind: "account-card" | "document" | "report" | "screen" | "tax-cell";
  account_id?: string;
  document_id?: string;
  date_from?: string;
  date_to?: string;
  grant_id?: string;
  counterparty_id?: string;
  code?: string;
  params?: Record<string, string>;
  screen?: string;
  title?: string;
}

export function reportTab(code: string, title: string, preset: Record<string, string>) {
  const key = JSON.stringify(preset);
  let h = 0;
  for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) | 0;
  return { id: `rpt:${code}:${(h >>> 0).toString(36)}`, title, kind: "rpt" as const, params: { code, preset: key } };
}

export function openDrill(shell: ShellApi, d: Drill, titles: Record<string, string> = {}) {
  switch (d.kind) {
    case "account-card": {
      const params: Record<string, string> = { accountId: d.account_id ?? "" };
      for (const [k, v] of [["from", d.date_from], ["to", d.date_to], ["grantId", d.grant_id], ["counterpartyId", d.counterparty_id]] as const) if (v) params[k] = v;
      shell.openTab({ id: `account-card:${d.account_id}:${d.date_from ?? ""}:${d.date_to ?? ""}`, title: "Fișa contului", kind: "account-card", params });
      return;
    }
    case "document":
      shell.openTab({ id: `dtkt:${d.document_id}`, title: "Înregistrările documentului", kind: "dtkt", params: { route: "documents", documentId: d.document_id ?? "" } });
      return;
    case "report": {
      const code = d.code ?? "osv";
      shell.openTab(reportTab(code, titles[code] ?? code, d.params ?? {}));
      return;
    }
    case "screen":
      if (d.screen === "ipc21") shell.openTab({ id: "ipc21", title: d.title ?? "IPC21", kind: "ipc21" });
      if (d.screen === "local-tax-levies") shell.openTab({ id: "local-tax-levies", title: d.title ?? "Taxe locale — TL13", kind: "local-tax-levies" });
      if (d.screen === "local-tax-objects") shell.openTab({ id: "local-tax-objects", title: d.title ?? "Taxe locale — obiecte", kind: "local-tax-objects" });
      return;
    default:
      return;
  }
}
