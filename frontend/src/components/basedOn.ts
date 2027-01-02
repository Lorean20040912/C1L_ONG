// „Creează pe baza” (ca „Ввод на основании” din 1C): documentele care urmează firesc după documentul ales,
// deschise cu partenerul, suma și destinația deja completate.
import { day } from "../lib/format";
import { newId, type Tab } from "../shell/tabs";
import type { MenuItem } from "./ListKit";

export type BaseKind =
  | "purchase"
  | "sales"
  | "bank_payment"
  | "bank_receipt"
  | "cash_payment"
  | "cash_receipt"
  | "other";

export interface BaseDoc {
  kind: BaseKind;
  id: string;
  number: string | null;
  date: string | null;
  partnerId: string | null;
  amount: string | null;
  currency?: string;
  copy?: boolean; // copia se poate face doar din ordinele de plată
}

type Open = (t: Tab) => void;

const prefill = (o: Record<string, string | null | undefined>) =>
  JSON.stringify(Object.fromEntries(Object.entries(o).filter(([, v]) => v)));

export function basedOn(d: BaseDoc, openTab: Open): MenuItem[] {
  // suma în valută nu se pune într-un document în lei: rămâne de completat, după cursul zilei plății
  if (d.currency && d.currency !== "MDL") d = { ...d, amount: null };
  const nr = [d.number, d.date ? `din ${day(d.date)}` : ""]
    .filter(Boolean)
    .join(" ");
  const cash = (
    kind: "cash_receipt" | "cash_payment",
    operation: string,
    purpose: string,
  ) =>
    openTab({
      id: newId("treasury-doc"),
      title:
        kind === "cash_receipt"
          ? "Încasare în numerar (nouă)"
          : "Plată în numerar (nouă)",
      kind: "treasury-doc",
      params: {
        kind,
        prefill: prefill({
          counterpartyId: d.partnerId,
          amount: d.amount,
          purpose,
          operation,
        }),
      },
    });
  const bank = (direction: "incoming" | "outgoing", purpose: string) =>
    openTab({
      id: newId("payment"),
      title:
        direction === "incoming"
          ? "Încasare în bancă (nouă)"
          : "Ordin de plată (nou)",
      kind: "payment",
      params: {
        direction,
        prefill: prefill({
          counterpartyId: d.partnerId,
          amount: d.amount,
          purpose,
        }),
      },
    });
  switch (d.kind) {
    case "purchase":
      return [
        {
          icon: "🏦",
          label: "Ordin de plată (plata facturii)",
          run: () =>
            openTab({
              id: newId("payment"),
              title: "Ordin de plată (nou)",
              kind: "payment",
              params: { invoiceId: d.id },
            }),
        },
        {
          icon: "💵",
          label: "Plată din casă",
          run: () => cash("cash_payment", "supplier", `Plata facturii ${nr}`),
        },
        {
          icon: "⧉",
          label: "Factură de cumpărare (copie)",
          run: () =>
            openTab({
              id: newId("invoice"),
              title: "Factură primită (nouă)",
              kind: "invoice",
              params: { copyFrom: d.id },
            }),
        },
      ];
    case "sales":
      return [
        {
          icon: "🏦",
          label: "Încasare în bancă",
          run: () => bank("incoming", `Achitarea facturii ${nr}`),
        },
        {
          icon: "💵",
          label: "Încasare în casă",
          run: () =>
            cash("cash_receipt", "customer", `Achitarea facturii ${nr}`),
        },
        {
          icon: "⧉",
          label: "Factură de vânzare (copie)",
          run: () =>
            openTab({
              id: newId("sales"),
              title: "Factură de vânzare (nouă)",
              kind: "sales-invoice",
              params: { copyFrom: d.id },
            }),
        },
      ];
    case "bank_payment":
    case "bank_receipt":
      return (
        [
          d.copy !== false && {
            icon: "⧉",
            label:
              d.kind === "bank_payment"
                ? "Ordin de plată (copie)"
                : "Încasare în bancă (copie)",
            run: () =>
              openTab({
                id: newId("payment"),
                title: "Plată (nouă)",
                kind: "payment",
                params: { copyFrom: d.id },
              }),
          },
          d.kind === "bank_payment"
            ? {
                icon: "↩",
                label: "Încasare în bancă (restituire de la partener)",
                run: () => bank("incoming", `Restituire la plata ${nr}`),
              }
            : {
                icon: "↩",
                label: "Ordin de plată (restituire către partener)",
                run: () => bank("outgoing", `Restituire la încasarea ${nr}`),
              },
        ] as (MenuItem | false)[]
      ).filter(Boolean) as MenuItem[];
    case "cash_payment":
      return [
        {
          icon: "↩",
          label: "Încasare în casă (restituire)",
          run: () => cash("cash_receipt", "", `Restituire la ${nr}`),
        },
      ];
    case "cash_receipt":
      return [
        {
          icon: "↩",
          label: "Plată din casă (restituire)",
          run: () => cash("cash_payment", "", `Restituire la ${nr}`),
        },
      ];
    default:
      return [];
  }
}
