import { useState } from "react";
import type { Section } from "./sections";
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
  const groups = Object.entries(section.groups ?? {});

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
        <button className="link" onClick={() => openTab(tab)}>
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
      {section.top && <ul className="navtop">{section.top.filter((t) => profile.screenVisible(t)).map(link)}</ul>}
      <div className="navgroups">
        {groups.map(([group, links]) => {
          const id = `${section.id}:${group}`;
          return (
            <details key={group} open={!closed.includes(id)} onToggle={(e) => toggle(id, (e.currentTarget as HTMLDetailsElement).open)}>
              <summary>{group}</summary>
              {links.length === 0 ? (
                <p className="muted">Niciun raport încă.</p>
              ) : (
                <ul>{links.filter((title) => profile.screenVisible(title)).map(link)}</ul>
              )}
            </details>
          );
        })}
      </div>
    </>
  );
}
