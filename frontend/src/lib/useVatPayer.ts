import { useEffect, useState } from "react";
import { api } from "../api/client";

/** Organizația e plătitoare de TVA azi? `null` cât timp nu se știe (atunci se arată coloanele TVA). */
export function useVatPayer(orgId: string): boolean | null {
  const [vat, setVat] = useState<boolean | null>(null);
  useEffect(() => {
    api<{ vat_payer_from?: string | null }>(`/organizations/${orgId}/info`)
      .then((i) =>
        setVat(
          !!i.vat_payer_from &&
            i.vat_payer_from <= new Date().toISOString().slice(0, 10),
        ),
      )
      .catch(() => undefined);
  }, [orgId]);
  return vat;
}
