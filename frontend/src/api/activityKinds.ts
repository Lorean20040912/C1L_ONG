import { useCallback, useEffect, useState } from "react";
import { api } from "./client";

export interface ActivityKind {
  id: string;
  code: string;
  name: string;
  report_activity_type: string | null;
  is_active: boolean;
  is_default: boolean;
  sort_order: number;
  in_use: boolean;
}

export const REPORT_TYPE_LABELS: Record<string, string> = {
  special_purpose: "Destinație specială (granturi, proiecte)",
  economic: "Activitate economică",
  other: "Alte mijloace / necomercială",
};

const cache = new Map<string, Promise<ActivityKind[]>>();

/** Genurile active ale organizației (se încarcă o dată pe organizație; `refresh` după modificări în Setări). */
export function useActivityKinds(orgId: string): { kinds: ActivityKind[]; refresh: () => void } {
  const [kinds, setKinds] = useState<ActivityKind[]>([]);
  const [version, setVersion] = useState(0);
  useEffect(() => {
    let alive = true;
    if (!cache.has(orgId)) cache.set(orgId, api<ActivityKind[]>(`/organizations/${orgId}/activity-kinds?only_active=true`));
    cache.get(orgId)!.then(
      (k) => alive && setKinds(k),
      () => {
        cache.delete(orgId);
        if (alive) setKinds([]);
      },
    );
    return () => {
      alive = false;
    };
  }, [orgId, version]);
  const refresh = useCallback(() => {
    cache.delete(orgId);
    setVersion((v) => v + 1);
  }, [orgId]);
  return { kinds, refresh };
}

/** Genul de activitate al unui document (antet): se citește la deschidere, se scrie la salvare. */
export function useDocumentActivityKind(orgId: string, documentId: string | null | undefined) {
  const { kinds } = useActivityKinds(orgId);
  const [kindId, setKindId] = useState("");
  const [loaded, setLoaded] = useState(false);
  useEffect(() => {
    if (!documentId) return;
    api<{ activity_kind_id: string | null }>(`/organizations/${orgId}/documents/${documentId}`).then(
      (d) => {
        setKindId(d.activity_kind_id ?? "");
        setLoaded(true);
      },
      () => setLoaded(true),
    );
  }, [orgId, documentId]);
  // documentul nou: genul implicit al organizației
  useEffect(() => {
    if (!documentId && !kindId) setKindId(kinds.find((k) => k.is_default)?.id ?? "");
  }, [documentId, kinds, kindId]);
  const save = useCallback(
    (id: string) =>
      api(`/organizations/${orgId}/documents/${id}/activity-kind`, {
        method: "PUT",
        body: { activity_kind_id: kindId || null },
      }),
    [orgId, kindId],
  );
  return { kinds, kindId, setKindId, save, loaded };
}
