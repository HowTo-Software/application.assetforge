import { useSyncExternalStore } from "react";

export type Theme = "system" | "light" | "dark";
const KEY = "assetforge.theme";
const NEXT: Record<Theme, Theme> = { system: "light", light: "dark", dark: "system" };
const listeners = new Set<() => void>();
const systemDark = () => window.matchMedia("(prefers-color-scheme: dark)");

function stored(): Theme {
  try {
    const value = localStorage.getItem(KEY);
    return value === "light" || value === "dark" ? value : "system";
  } catch {
    return "system";
  }
}

let theme: Theme = "system";

/** Before the first paint, so the page does not flash in the other theme. */
export function applyStoredTheme(): void {
  theme = stored();
  apply();
  systemDark().addEventListener("change", () => listeners.forEach((notify) => notify()));
}

function apply(): void {
  if (theme === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
}

export function cycleTheme(): void {
  theme = NEXT[theme];
  try {
    if (theme === "system") localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, theme);
  } catch {
    /* the choice lasts until reload */
  }
  apply();
  listeners.forEach((notify) => notify());
}

const subscribe = (notify: () => void) => {
  listeners.add(notify);
  return () => listeners.delete(notify);
};
export const useTheme = () => useSyncExternalStore(subscribe, () => theme);
export const useIsDark = () => useSyncExternalStore(subscribe, () => (theme === "system" ? systemDark().matches : theme === "dark"));

/** The colour a CSS variable has now, as rgb(). The variables use light-dark(), which only the browser can resolve. */
export function themeColor(name: string): string {
  const probe = document.createElement("i");
  probe.style.color = `var(${name})`;
  document.body.append(probe);
  const color = getComputedStyle(probe).color;
  probe.remove();
  return color;
}
