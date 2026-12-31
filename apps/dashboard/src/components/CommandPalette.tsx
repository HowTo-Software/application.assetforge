import { useQuery } from "@tanstack/react-query";
import { Box, ListOrdered, Search, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, useMe } from "../api";
import { useLocale } from "../i18n";
import { visiblePages } from "../nav";
import type { Asset, Job } from "../types";

export interface Command {
  id: string;
  label: string;
  hint?: string;
  icon: LucideIcon;
  run: () => void;
}

/** Ctrl K: go to a page, run an action, or find an asset or a job by name. */
export function CommandPalette({ actions, onClose }: { actions: Command[]; onClose: () => void }) {
  const { t } = useLocale();
  const navigate = useNavigate();
  const { isAdmin } = useMe();
  const ref = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState(0);

  useEffect(() => ref.current?.showModal(), []);
  useEffect(() => {
    const timer = setTimeout(() => setSearch(query.trim()), 200);
    return () => clearTimeout(timer);
  }, [query]);

  const wanted = query.trim().toLowerCase();
  const enabled = search.length >= 2;
  const assets = useQuery({ queryKey: ["palette", "assets", search], enabled, queryFn: () => api<{ items: Asset[] }>(`/assets?limit=6&q=${encodeURIComponent(search)}`) });
  const jobs = useQuery({ queryKey: ["palette", "jobs", search], enabled, queryFn: () => api<{ items: Job[] }>(`/jobs?limit=4&q=${encodeURIComponent(search)}`) });

  const matches = (label: string) => label.toLowerCase().includes(wanted);
  const groups: { title: string; items: Command[] }[] = [
    { title: t("Páginas"), items: visiblePages(isAdmin).map((page) => ({ id: page.path, label: t(page.label), icon: page.icon, run: () => navigate(page.path) })).filter((c) => matches(c.label)) },
    { title: t("Ações"), items: actions.filter((c) => matches(c.label)) },
    { title: t("Biblioteca"), items: enabled ? (assets.data?.items ?? []).map((a) => ({ id: a.id, label: a.name, hint: a.category, icon: Box, run: () => navigate(`/library/${a.id}`) })) : [] },
    { title: t("Fila"), items: enabled ? (jobs.data?.items ?? []).map((j) => ({ id: j.id, label: j.name, hint: j.id, icon: ListOrdered, run: () => navigate(`/queue?job=${j.id}`) })) : [] },
  ].filter((group) => group.items.length);
  const flat = groups.flatMap((group) => group.items);
  const current = Math.min(selected, flat.length - 1);
  const run = (command?: Command) => {
    if (!command) return;
    onClose();
    command.run();
  };

  return (
    <dialog ref={ref} className="palette" aria-label={t("Buscar")} onClose={onClose} onClick={(event) => event.target === ref.current && onClose()}>
      <div className="palette-input">
        <Search size={17} />
        <input autoFocus role="combobox" aria-expanded aria-controls="palette-list" aria-activedescendant={flat[current] ? `cmd-${current}` : undefined}
          value={query} placeholder={t("Buscar páginas, assets e jobs…")} aria-label={t("Buscar páginas, assets e jobs…")}
          onChange={(event) => { setQuery(event.target.value); setSelected(0); }}
          onKeyDown={(event) => {
            const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
            if (step && flat.length) {
              event.preventDefault();
              setSelected((current + step + flat.length) % flat.length);
            } else if (event.key === "Enter") {
              event.preventDefault();
              run(flat[current]);
            }
          }} />
      </div>
      <div id="palette-list" className="palette-list" role="listbox" aria-label={t("Resultados")}>
        {groups.map((group) => (
          <div key={group.title} role="group" aria-label={group.title}>
            <h3>{group.title}</h3>
            {group.items.map((command) => {
              const index = flat.indexOf(command);
              return (
                <div key={command.id} id={`cmd-${index}`} role="option" aria-selected={index === current} ref={(el) => { if (el && index === current) el.scrollIntoView({ block: "nearest" }); }}
                  onPointerMove={() => setSelected(index)} onClick={() => run(command)}>
                  <command.icon size={16} /><span>{command.label}</span>{command.hint && <small>{command.hint}</small>}
                </div>
              );
            })}
          </div>
        ))}
        {!flat.length && <p className="empty">{assets.isFetching || jobs.isFetching ? t("Buscando…") : t("Nada encontrado.")}</p>}
      </div>
      <div className="palette-foot"><span><kbd>↑↓</kbd> {t("navegar")}</span><span><kbd>Enter</kbd> {t("abrir")}</span><span><kbd>Esc</kbd> {t("fechar")}</span></div>
    </dialog>
  );
}
