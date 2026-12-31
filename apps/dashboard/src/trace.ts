import { useSyncExternalStore } from "react";

/** What this browser asked the server lately, for the Diagnostics page. Kept in memory only; tokens never enter it. */
export interface Trace {
  id: number;
  at: number;
  method: string;
  path: string;
  /** HTTP status; 0 = no answer. For page errors, the method is "page". */
  status: number;
  ms: number;
  requestId: string;
  error?: string;
}

const LIMIT = 300;
const VERBOSE_KEY = "assetforge.verbose";
let entries: Trace[] = [];
let next = 1;
const listeners = new Set<() => void>();

export function isVerbose(): boolean {
  try {
    return localStorage.getItem(VERBOSE_KEY) === "1";
  } catch {
    return false;
  }
}

export function setVerbose(on: boolean): void {
  try {
    if (on) localStorage.setItem(VERBOSE_KEY, "1");
    else localStorage.removeItem(VERBOSE_KEY);
  } catch {
    /* storage unavailable: the console stays quiet */
  }
  listeners.forEach((notify) => notify());
}

export function record(entry: Omit<Trace, "id" | "at" | "path"> & { path: string }): void {
  const trace = { ...entry, path: entry.path.split("?")[0], id: next++, at: Date.now() };
  entries = [trace, ...entries].slice(0, LIMIT);
  if (isVerbose()) console.debug(`[assetforge] ${trace.method} ${trace.path} → ${trace.status || "—"} (${trace.ms} ms) ${trace.requestId} ${trace.error ?? ""}`);
  listeners.forEach((notify) => notify());
}

export function clearTrace(): void {
  entries = [];
  listeners.forEach((notify) => notify());
}

const subscribe = (notify: () => void) => {
  listeners.add(notify);
  return () => listeners.delete(notify);
};
export const useTrace = () => useSyncExternalStore(subscribe, () => entries);
export const useVerbose = () => useSyncExternalStore(subscribe, isVerbose);

/** Errors nobody caught would otherwise only be in the console of the person's browser. */
export function watchPageErrors(): void {
  const page = (error: unknown) => record({ method: "page", path: location.pathname, status: 0, ms: 0, requestId: "", error: error instanceof Error ? `${error.name}: ${error.message}` : String(error) });
  window.addEventListener("error", (event) => page(event.error ?? event.message));
  window.addEventListener("unhandledrejection", (event) => page(event.reason));
}
