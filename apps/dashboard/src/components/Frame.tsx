import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LogOut, Menu, Monitor, Moon, PanelLeft, Pause, Play, Plus, Search, Sun } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { api, useMe } from "../api";
import { LanguageSelect, useLocale } from "../i18n";
import { GROUPS, pageAt, visiblePages } from "../nav";
import { cycleTheme, useTheme } from "../theme";
import { CommandPalette, type Command } from "./CommandPalette";
import { useDialogs } from "./dialogs";

const COLLAPSED = "assetforge.sidebar";
const THEME_LABEL = { system: "Tema: do sistema", light: "Tema: claro", dark: "Tema: escuro" } as const;
const THEME_ICON = { system: Monitor, light: Sun, dark: Moon } as const;

function remembered(): boolean {
  try {
    return localStorage.getItem(COLLAPSED) === "hidden";
  } catch {
    return false;
  }
}

/** Sidebar, top bar, search and shortcuts around every page. */
export function Frame({ live, onSignOut, children }: { live: boolean; onSignOut: () => void; children: ReactNode }) {
  const { t } = useLocale();
  const { toast } = useDialogs();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const { me, isAdmin, canOperate } = useMe();
  const theme = useTheme();
  const [collapsed, setCollapsed] = useState(remembered);
  const [open, setOpen] = useState(false); // the menu on a narrow screen
  const [searching, setSearching] = useState(false);
  const page = pageAt(pathname);
  const title = page ? t(page.label) : "AssetForge";

  const queue = useQuery({ queryKey: ["queue"], queryFn: () => api<{ paused: boolean }>("/queue/state"), refetchInterval: 8000 });
  const gateway = useQuery({ queryKey: ["ai-status"], queryFn: () => api<{ configured: boolean; ready: boolean }>("/ai/status"), refetchInterval: 60_000 });
  const paused = !!queue.data?.paused;
  const pause = useMutation({
    mutationFn: () => api(paused ? "/queue/resume" : "/queue/pause", { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["queue"] }),
    onError: (error) => toast(t(error.message)),
  });

  const toggleSidebar = () => {
    if (window.matchMedia("(max-width: 860px)").matches) {
      setOpen((now) => !now);
      return;
    }
    setCollapsed((now) => {
      try {
        localStorage.setItem(COLLAPSED, now ? "shown" : "hidden");
      } catch {
        /* the choice lasts until reload */
      }
      return !now;
    });
  };

  useEffect(() => setOpen(false), [pathname]);
  useEffect(() => { document.title = `${title} · AssetForge`; }, [title]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.shiftKey || event.altKey) return;
      const key = event.key.toLowerCase();
      if (key === "k") {
        event.preventDefault();
        if (!document.querySelector("dialog[open]")) setSearching(true);
      } else if (key === "b") {
        event.preventDefault();
        toggleSidebar();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const actions: Command[] = [
    { id: "new", label: t("Novo modelo 3D"), icon: Plus, run: () => navigate("/engines") },
    { id: "theme", label: t("Mudar o tema"), icon: THEME_ICON[theme], run: cycleTheme },
    ...(canOperate ? [{ id: "pause", label: paused ? t("Retomar a fila") : t("Pausar a fila"), icon: paused ? Play : Pause, run: () => pause.mutate() }] : []),
    { id: "out", label: t("Sair"), icon: LogOut, run: onSignOut },
  ];
  const ThemeIcon = THEME_ICON[theme];

  return (
    <div className={`app${collapsed ? " collapsed" : ""}${open ? " side-open" : ""}`}>
      <aside className="side">
        <div className="brand">
          <Link to="/engines" aria-label="AssetForge"><img src="/logo.svg" alt="" /><span>Asset<i>Forge</i></span></Link>
          <button className="icon ghost" onClick={toggleSidebar} aria-label={t("Esconder o menu")} title={`${t("Esconder o menu")} (Ctrl B)`}><PanelLeft size={17} /></button>
        </div>
        <Link className="side-new" to="/engines"><span className="plus"><Plus size={15} strokeWidth={2.4} /></span>{t("Novo modelo 3D")}</Link>
        <button className="side-search" onClick={() => setSearching(true)}><Search size={16} /><span>{t("Buscar")}</span><kbd>Ctrl K</kbd></button>
        <nav aria-label={t("Navegação")}>
          {GROUPS.map((group) => (
            <div key={group.id} className="nav-group" role="group" aria-label={t(group.label)}>
              <h2>{t(group.label)}</h2>
              {visiblePages(isAdmin).filter((item) => item.group === group.id).map((item) => (
                <NavLink key={item.path} to={item.path} className="nav-item">
                  <item.icon size={17} /><span>{t(item.label)}</span>
                  {item.path === "/gateway" && gateway.data && (
                    <i className={`dot ${gateway.data.ready ? "ok" : gateway.data.configured ? "err" : ""}`} role="img"
                      aria-label={t(gateway.data.ready ? "conectado" : gateway.data.configured ? "sem conexão" : "não configurado")} />
                  )}
                </NavLink>
              ))}
            </div>
          ))}
        </nav>
        {me && (
          <div className="account">
            <span className="avatar" aria-hidden="true">{me.username[0].toUpperCase()}</span>
            <div><strong>{me.username}</strong><small>{t(me.role === "admin" ? "Administrador" : me.role === "operator" ? "Operador" : "Leitor")} · v{__APP_VERSION__}</small></div>
            <button className="icon ghost" onClick={onSignOut} aria-label={t("Sair")} title={t("Sair")}><LogOut size={16} /></button>
          </div>
        )}
      </aside>
      <button className="scrim" tabIndex={-1} aria-label={t("Fechar o menu")} onClick={() => setOpen(false)} />
      <div className="main">
        <header className="topbar">
          <button className="icon ghost menu-button" onClick={toggleSidebar} aria-label={t("Abrir o menu")}><Menu size={18} /></button>
          <h1>{title}</h1>
          <span className={`live ${live ? "ok" : "warn"}`} title={t("Atualizações em tempo real (SSE)")}>{live ? t("ao vivo") : t("reconectando")}</span>
          <div className="spacer" />
          {canOperate && (
            <button className={paused ? "attention" : "ghost"} disabled={pause.isPending} onClick={() => pause.mutate()} title={t("Pausar/retomar o despacho de novos jobs")}>
              {paused ? <Play size={15} /> : <Pause size={15} />}<span className="wide">{paused ? t("Fila pausada — retomar") : t("Pausar despacho")}</span>
            </button>
          )}
          <LanguageSelect />
          <button className="icon ghost" onClick={cycleTheme} aria-label={t(THEME_LABEL[theme])} title={t(THEME_LABEL[theme])}><ThemeIcon size={17} /></button>
        </header>
        <main className={`content${page?.flush ? " flush" : ""}`}>{children}</main>
      </div>
      {searching && <CommandPalette actions={actions} onClose={() => setSearching(false)} />}
    </div>
  );
}
