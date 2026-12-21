import { useState } from "react";
import type { Section } from "./sections";
import { countOpen, stars as readStars, toggleStar, usage } from "./menuPrefs";
import { useProfile } from "./profile";
import { tabForLink, useShell } from "./tabs";

const KEY = "contahub.menu.closed";

function readClosed(): string[] {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) ?? "[]");
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

function writeClosed(ids: string[]) {
  try {
    localStorage.setItem(KEY, JSON.stringify(ids));
  } catch {
    // fără stocare locală meniul se deschide la fel de fiecare dată
  }
}

export function SectionPanel({ section }: { section: Section }) {
  const { openTab } = useShell();
  const profile = useProfile();
  const [closed, setClosed] = useState<string[]>(readClosed);
  const [starred, setStarred] = useState<string[]>(readStars);
  const [used, setUsed] = useState<Record<string, number>>(usage);
  const groups = Object.entries(section.groups ?? {});
  const all = [...new Set([...(section.top ?? []), ...groups.flatMap(([, l]) => l)])].filter((t) => profile.screenVisible(t));
  // sus, mari: cele cu stea, apoi cele mai deschise (de cel puțin 3 ori), cel mult 8
  const main = [
    ...all.filter((t) => starred.includes(t)),
    ...all.filter((t) => !starred.includes(t) && (used[t] ?? 0) >= 3).sort((a, b) => (used[b] ?? 0) - (used[a] ?? 0)),
  ].slice(0, Math.max(8, all.filter((t) => starred.includes(t)).length));
  const open = (title: string) => {
    countOpen(title);
    setUsed(usage());
    openTab(tabForLink(title, section.id));
  };
  const star = (title: string) => (
    <button
      className={`star ${starred.includes(title) ? "on" : ""}`}
      title={starred.includes(title) ? "Scoate din principale" : "Pune la principale (sus, mare)"}
      aria-label={`Stea: ${title}`}
      onClick={() => setStarred(toggleStar(title))}
    >
      {starred.includes(title) ? "★" : "☆"}
    </button>
  );

  const toggle = (id: string, open: boolean) =>
    setClosed((c) => {
      const next = open ? c.filter((x) => x !== id) : c.includes(id) ? c : [...c, id];
      if (next.length !== c.length) writeClosed(next);
      return next;
    });

  const link = (title: string) => {
    const tab = tabForLink(title, section.id);
    return (
      <li key={title}>
        {star(title)}
        <button className="link" onClick={() => open(title)}>
          {title}
        </button>
        {tab.kind === "placeholder" && <span className="muted"> · în lucru</span>}
      </li>
    );
  };

  return (
    <>
      <h1>{section.title}</h1>
      {groups.length === 0 && <p className="muted">Secțiunea se completează odată cu modulele ei.</p>}
      {main.length > 0 && (
        <div className="navtiles">
          {main.map((t) => (
            <div key={t} className="navtile">
              <button className="tile" onClick={() => open(t)}>{t}</button>
              {star(t)}
            </div>
          ))}
        </div>
      )}
      {main.length === 0 && <p className="muted">Puneți ☆ la ecranele folosite des: apar sus, mari. Cele deschise des urcă singure.</p>}
      {section.top && <ul className="navtop">{section.top.filter((t) => profile.screenVisible(t) && !main.includes(t)).map(link)}</ul>}
      <div className="navgroups small">
        {groups.map(([group, links]) => {
          const id = `${section.id}:${group}`;
          const shown = links.filter((title) => profile.screenVisible(title) && !main.includes(title));
          if (links.length > 0 && shown.length === 0) return null;
          return (
            <details key={group} open={!closed.includes(id)} onToggle={(e) => toggle(id, (e.currentTarget as HTMLDetailsElement).open)}>
              <summary>{group}</summary>
              {links.length === 0 ? (
                <p className="muted">Niciun raport încă.</p>
              ) : (
                <ul>{shown.map(link)}</ul>
              )}
            </details>
          );
        })}
      </div>
    </>
  );
}
