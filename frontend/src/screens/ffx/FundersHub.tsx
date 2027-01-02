import { useState } from "react";
import { DonorsScreen } from "../grants/DonorsScreen";
import { FundersScreen } from "./FundersScreen";

/** Finanțatori și donatori — un ecran: finanțatorii proiectelor (analitica 537 / 425 / 243) și donatorii pentru ONG17. */
export function FundersHub({
  initial = "funders",
}: {
  initial?: "funders" | "donors";
}) {
  const [tab, setTab] = useState(initial);
  return (
    <>
      <div className="seg" role="tablist" style={{ marginBottom: 8 }}>
        <button
          role="tab"
          aria-selected={tab === "funders"}
          className={`b ${tab === "funders" ? "primary" : ""}`}
          onClick={() => setTab("funders")}
        >
          Finanțatori (proiecte, 537 / 425)
        </button>
        <button
          role="tab"
          aria-selected={tab === "donors"}
          className={`b ${tab === "donors" ? "primary" : ""}`}
          onClick={() => setTab("donors")}
        >
          Donatori (ONG17)
        </button>
      </div>
      {tab === "funders" ? <FundersScreen /> : <DonorsScreen />}
    </>
  );
}
