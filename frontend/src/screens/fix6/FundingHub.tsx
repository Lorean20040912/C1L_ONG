import { useState } from "react";
import { FundingReceipt } from "../ffx/CurrencyScreens";
import { FundingReceived } from "./FundingReceived";

/** Finanțare primită — un ecran: tranșele proiectelor legate de încasarea din extras și, separat, intrarea
 *  finanțării fără extras (document Dt 242 / 243 — Kt 537). Programul oprește înregistrarea aceleiași încasări de două ori. */
export function FundingHub({
  initial = "tranches",
}: {
  initial?: "tranches" | "receipt";
}) {
  const [tab, setTab] = useState(initial);
  return (
    <>
      <div className="seg" role="tablist" style={{ marginBottom: 8 }}>
        <button
          role="tab"
          aria-selected={tab === "tranches"}
          className={`b ${tab === "tranches" ? "primary" : ""}`}
          onClick={() => setTab("tranches")}
        >
          Tranșe și extras bancar
        </button>
        <button
          role="tab"
          aria-selected={tab === "receipt"}
          className={`b ${tab === "receipt" ? "primary" : ""}`}
          onClick={() => setTab("receipt")}
        >
          Intrare fără extras (document)
        </button>
      </div>
      {tab === "tranches" ? <FundingReceived /> : <FundingReceipt />}
    </>
  );
}
