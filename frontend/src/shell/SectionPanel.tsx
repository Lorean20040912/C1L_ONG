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
  const start = (section.start ?? []).filter((x) => profile.screenVisible(x.link));
  const [find, setFind] = useState("");
  const norm = (x: string) => x.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  // sus, mari: cele cu stea, apoi cele mai deschise (de cel puțin 3 ori), cel mult 8
  const main = [
    ...all.filter((t) => starred.includes(t)),
    ...all.filter((t) => !starred.includes(t) && (used[t] ?? 0) >= 3).sort((a, b) => (used[b] ?? 0) - (used[a] ?? 0)),
  ]
    .filter((t) => !start.some((x) => x.link === t))
    .slice(0, Math.max(8, all.filter((t) => starred.includes(t)).length));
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
      {start.length > 0 && (
        <>
          <h2 className="sec-q">Ce vreți să faceți?</h2>
          <div className="start-tiles">
            {start.map((x) => (
              <button key={x.link} className="tile start-tile" onClick={() => open(x.link)}>
                <span className="ic">{x.icon}</span>
                <b>{x.link}</b>
                <small>{x.desc}</small>
              </button>
            ))}
          </div>
        </>
      )}
      {groups.length === 0 && <p className="muted">Secțiunea se completează odată cu modulele ei.</p>}
      {main.length > 0 && (
        <>
          <h2 className="sec-q">Folosite des</h2>
          <div className="navtiles">
            {main.map((t) => (
              <div key={t} className="navtile">
                <button className="tile" onClick={() => open(t)}>{t}</button>
                {star(t)}
              </div>
            ))}
          </div>
        </>
      )}
      <div className="sec-all-head">
        <h2 className="sec-q">Toate ecranele secțiunii</h2>
        <input className="search" placeholder="🔍 Caută un ecran" value={find} onChange={(e) => setFind(e.target.value)} aria-label="Caută un ecran" />
        <span className="muted small">☆ = pune ecranul sus, la „Folosite des”</span>
      </div>
      {section.top && <ul className="navtop">{section.top.filter((t) => profile.screenVisible(t) && !start.some((x) => x.link === t)).map(link)}</ul>}
      <div className="navgroups small">
        {groups.map(([group, links]) => {
          const id = `${section.id}:${group}`;
          const shown = links.filter((title) => profile.screenVisible(title) && (!find.trim() || norm(title).includes(norm(find.trim()))));
          if (links.length > 0 && shown.length === 0) return null;
          return (
            // „Mai rar folosite” stă închis până îl deschideți (se ține minte)
            <details
              key={group}
              open={!!find.trim() || (group.startsWith("Mai rar") ? closed.includes(`open:${id}`) : !closed.includes(id))}
              onToggle={(e) => {
                const o = (e.currentTarget as HTMLDetailsElement).open;
                if (!group.startsWith("Mai rar")) return toggle(id, o);
                if (find.trim()) return;
                toggle(`open:${id}`, !o);
              }}
            >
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
