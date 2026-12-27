import { useState } from "react";
import { VerificationsScreen } from "../verifications/VerificationsScreen";
import { AccountingCheck } from "./AccountingCheck";

/** Verificarea contabilității — un singur ecran: controalele automate de coerență și regulile contabilului-șef. */
export function CheckHub({ initial = "auto" }: { initial?: "auto" | "rules" }) {
  const [tab, setTab] = useState(initial);
  return (
    <>
      <div className="seg" role="tablist" style={{ marginBottom: 8 }}>
        <button
          role="tab"
          aria-selected={tab === "auto"}
          className={`b ${tab === "auto" ? "primary" : ""}`}
          onClick={() => setTab("auto")}
        >
          Controale automate
        </button>
        <button
          role="tab"
          aria-selected={tab === "rules"}
          className={`b ${tab === "rules" ? "primary" : ""}`}
          onClick={() => setTab("rules")}
        >
          Regulile contabilului-șef
        </button>
      </div>
      {tab === "auto" ? <AccountingCheck /> : <VerificationsScreen />}
    </>
  );
}
