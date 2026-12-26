import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";

export interface ColumnDef {
  key: string;
  label: string;
}

/** Ordinea și vizibilitatea coloanelor unei liste, salvate per utilizator (setări personale, 3.8). */
export function useColumnPrefs(orgId: string, listKey: string, all: ColumnDef[]) {
  const [order, setOrder] = useState<string[]>(all.map((c) => c.key));
  const [hidden, setHidden] = useState<string[]>([]);

  useEffect(() => {
    api<{ scope: string; key: string; value: { order?: string[]; hidden?: string[] } }[]>(`/organizations/${orgId}/prefs?scope=columns`)
      .then((rows) => {
        const v = rows.find((r) => r.key === listKey)?.value;
        if (!v) return;
        const known = new Set(all.map((c) => c.key));
        const saved = (v.order ?? []).filter((k) => known.has(k));
        setOrder([...saved, ...all.map((c) => c.key).filter((k) => !saved.includes(k))]);
        setHidden((v.hidden ?? []).filter((k) => known.has(k)));
      })
      .catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orgId, listKey]);

  const save = useCallback(
    (o: string[], h: string[]) => {
      setOrder(o);
      setHidden(h);
      api(`/organizations/${orgId}/prefs/columns/${listKey}`, { method: "PUT", body: { value: { order: o, hidden: h } } }).catch(() => undefined);
    },
    [orgId, listKey],
  );

  const byKey = new Map(all.map((c) => [c.key, c]));
  const visible = order.filter((k) => !hidden.includes(k)).map((k) => byKey.get(k)!).filter(Boolean);
  const move = (key: string, dir: -1 | 1) => {
    const i = order.indexOf(key);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= order.length) return;
    const next = [...order];
    [next[i], next[j]] = [next[j], next[i]];
    save(next, hidden);
  };
  const toggle = (key: string) => save(order, hidden.includes(key) ? hidden.filter((k) => k !== key) : [...hidden, key]);
  const reset = () => save(all.map((c) => c.key), []);
  return { visible, order, hidden, move, toggle, reset, byKey };
}
