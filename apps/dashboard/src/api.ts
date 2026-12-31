import { useQuery } from "@tanstack/react-query";
import { record } from "./trace";

const KEY = "assetforge.token";

export function getToken(): string | null {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
}
export function setToken(t: string | null): void {
  try {
    if (t) localStorage.setItem(KEY, t);
    else localStorage.removeItem(KEY);
  } catch {
    /* storage unavailable (private mode) — session lasts until reload */
  }
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    /** Finds the cause in the server log. */
    public requestId = "",
  ) {
    super(message);
  }
}

function detailText(d: unknown): string {
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((e) => `${(e.loc ?? []).slice(1).join(".")}: ${e.msg}`).join("; ");
  return JSON.stringify(d);
}

export type RequestOptions = RequestInit & { json?: unknown };

/** Every call to the server goes through here: session token, readable errors and the trace shown in Diagnostics. */
export async function request(path: string, init: RequestOptions = {}): Promise<Response> {
  const { json, ...rest } = init;
  const headers = new Headers(rest.headers);
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (json !== undefined) {
    headers.set("Content-Type", "application/json");
    rest.body = JSON.stringify(json);
  }
  const method = rest.method ?? "GET";
  const started = performance.now();
  const ms = () => Math.round(performance.now() - started);
  let res: Response;
  try {
    res = await fetch(`/api/v1${path}`, { ...rest, headers });
  } catch (error) {
    if ((error as Error).name === "AbortError") throw error;
    record({ method, path, status: 0, ms: ms(), requestId: "", error: (error as Error).message });
    throw new ApiError(0, "O servidor não respondeu. Confira a conexão e tente de novo.");
  }
  const requestId = res.headers.get("X-Request-ID") ?? "";
  if (res.ok) {
    record({ method, path, status: res.status, ms: ms(), requestId });
    return res;
  }
  let message = res.statusText || `HTTP ${res.status}`;
  try {
    message = detailText((await res.json()).detail ?? message);
  } catch {
    /* non-JSON error body */
  }
  record({ method, path, status: res.status, ms: ms(), requestId, error: message });
  if (res.status === 401) {
    setToken(null);
    window.dispatchEvent(new Event("assetforge:logout"));
  }
  throw new ApiError(res.status, message, requestId);
}

export async function api<T>(path: string, init: RequestOptions = {}): Promise<T> {
  const res = await request(path, init);
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
}

/** Sends one reference image and returns its id. */
export async function uploadReference(file: File): Promise<string> {
  const body = new FormData();
  body.append("file", file);
  return (await api<{ id: string }>("/references", { method: "POST", body })).id;
}

export function saveBlob(blob: Blob, filename: string): void {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
}

export interface Me {
  username: string;
  role: "viewer" | "operator" | "admin";
}

export function useMe() {
  const q = useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/auth/me"), enabled: !!getToken(), staleTime: 60_000 });
  const role = q.data?.role;
  return { me: q.data, isAdmin: role === "admin", canOperate: role === "admin" || role === "operator" };
}

/** Short-lived token for <img>, <a download>, WebGL loaders and EventSource (which cannot send headers). */
export function useDownloadToken(): string | undefined {
  const q = useQuery({
    queryKey: ["download-token"],
    queryFn: () => api<{ token: string; expires_in: number }>("/auth/download-token", { method: "POST" }),
    staleTime: 4 * 60 * 1000,
    refetchInterval: 4 * 60 * 1000,
    enabled: !!getToken(),
  });
  return q.data?.token;
}

function withToken(path: string, token: string | undefined, params: Record<string, string | undefined> = {}): string {
  const p = new URLSearchParams();
  if (token) p.set("token", token);
  for (const [key, value] of Object.entries(params)) if (value) p.set(key, value);
  return `/api/v1${path}?${p.toString()}`;
}

export const fileUrl = (assetId: string, path: string, token: string | undefined, version?: number, download = false) =>
  withToken(`/assets/${assetId}/files/${path}`, token, { version: version ? String(version) : undefined, download: download ? "true" : undefined });

export const packageUrl = (assetId: string, token: string | undefined, version?: number) =>
  withToken(`/assets/${assetId}/package`, token, { version: version ? String(version) : undefined });

export const referenceUrl = (referenceId: string, token: string | undefined) => withToken(`/references/${encodeURIComponent(referenceId)}`, token);
