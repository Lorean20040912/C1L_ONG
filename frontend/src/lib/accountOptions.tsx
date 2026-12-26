/** Lista conturilor pentru <select>: subconturile sub contul lor sintetic, iar contul sintetic care are
 *  subconturi e marcat „alegeți subcontul” (se poate alege, dar formula e mai clară pe subcont: 534.4, 713.3). */
interface Acc {
  id: string;
  code: string;
  name: string;
  is_group?: boolean | null;
}

export function hasSubaccounts(accounts: Acc[], code: string): boolean {
  return (
    !code.includes(".") && accounts.some((a) => a.code.startsWith(code + "."))
  );
}

export function AccountOptions({
  accounts,
  names = true,
}: {
  accounts: Acc[];
  names?: boolean;
}) {
  return (
    <>
      {accounts
        .filter((a) => !a.is_group)
        .map((a) => {
          const parent = hasSubaccounts(accounts, a.code);
          const sub = a.code.includes(".");
          return (
            <option
              key={a.id}
              value={a.id}
              title={a.name}
              style={parent ? { color: "#888" } : undefined}
            >
              {sub ? "\u00a0\u00a0" : ""}
              {a.code}
              {names ? ` ${a.name}` : ""}
              {parent ? " — alegeți subcontul" : ""}
            </option>
          );
        })}
    </>
  );
}

/** Nota de sub câmp când e ales un cont sintetic care are subconturi. */
export function SubaccountHint({
  accounts,
  id,
}: {
  accounts: Acc[];
  id: string | null | undefined;
}) {
  const a = accounts.find((x) => x.id === id);
  if (!a || !hasSubaccounts(accounts, a.code)) return null;
  const subs = accounts
    .filter((x) => x.code.startsWith(a.code + "."))
    .slice(0, 4)
    .map((x) => x.code)
    .join(", ");
  return (
    <span className="sub-hint" role="note">
      Contul {a.code} are subconturi ({subs}…) — alegeți subcontul pentru o
      formulă clară.
    </span>
  );
}
