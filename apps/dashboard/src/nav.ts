import { Archive, Boxes, Cpu, Gauge, Hammer, Layers, ListOrdered, PackageCheck, Router, Stethoscope, Triangle, type LucideIcon } from "lucide-react";

export interface Page {
  path: string;
  label: string;
  icon: LucideIcon;
  group: "create" | "production" | "server";
  adminOnly?: boolean;
  /** Fills the whole area and scrolls inside. */
  flush?: boolean;
  /** Reachable, but not in the menu. */
  hidden?: boolean;
}

export const GROUPS: { id: Page["group"]; label: string }[] = [
  { id: "create", label: "Criar" },
  { id: "production", label: "Produção" },
  { id: "server", label: "Servidor" },
];

export const PAGES: Page[] = [
  { path: "/engines", label: "Reconstrução 3D", icon: Triangle, group: "create", flush: true },
  { path: "/hank", label: "Hank Assets", icon: Archive, group: "create" },
  { path: "/generator", label: "Gerador procedural", icon: Hammer, group: "create" },
  { path: "/batch", label: "Lotes", icon: Layers, group: "create" },
  { path: "/legacy", label: "Estúdio clássico", icon: Triangle, group: "create", flush: true, hidden: true },
  { path: "/dashboard", label: "Visão geral", icon: Gauge, group: "production" },
  { path: "/queue", label: "Fila", icon: ListOrdered, group: "production" },
  { path: "/library", label: "Biblioteca", icon: Boxes, group: "production" },
  { path: "/prepare", label: "Preparação de assets", icon: PackageCheck, group: "production" },
  { path: "/workers", label: "Workers", icon: Cpu, group: "server" },
  { path: "/gateway", label: "HTS AI Gateway", icon: Router, group: "server" },
  { path: "/diagnostics", label: "Diagnóstico", icon: Stethoscope, group: "server", adminOnly: true },
];

export const pageAt = (pathname: string) => PAGES.find((page) => pathname === page.path || pathname.startsWith(`${page.path}/`));
export const visiblePages = (isAdmin: boolean) => PAGES.filter((page) => !page.hidden && (isAdmin || !page.adminOnly));
