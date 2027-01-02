import { useEffect, useState } from "react";
import { api } from "../api/client";

/** Organizația e ONG (asociație, fundație…)? Proiectele, finanțatorii și fondul 341 se arată doar atunci. */
export function useIsNgo(orgId: string): boolean {
  const [isNgo, setIsNgo] = useState(false);
  useEffect(() => {
    api<{ entity_type: string }>(`/organizations/${orgId}/info`)
      .then((i) => setIsNgo(i.entity_type.startsWith("ngo")))
      .catch(() => undefined);
  }, [orgId]);
  return isNgo;
}
