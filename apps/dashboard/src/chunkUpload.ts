/** Resumable, parallel, chunked upload of one large file (archive of images) to /api/v1/uploads.
 *
 * The file is sliced by bytes (`File.slice`, no copy in memory beyond the chunks in flight) and several slices travel at once. Nothing is re-compressed.
 * Each slice carries its SHA-256 when the browser allows it (`crypto.subtle` exists only in secure contexts: https or localhost; on plain http over the
 * LAN the header is simply omitted and the server still checks the exact length of every slice). Failed slices are retried with backoff;
 * `resumeId` continues an interrupted upload by asking the server which slices it already has.
 */
import { ApiError, api, getToken } from "./api";

export interface UploadInfo {
  id: string;
  size: number;
  chunk_size: number;
  total_chunks: number;
  received: number[];
}

export interface ChunkUploadOptions {
  chunkMb?: number;
  parallel?: number;
  retries?: number;
  resumeId?: string;
  signal?: AbortSignal;
  onProgress?: (p: { sentBytes: number; totalBytes: number; mibPerSecond: number; done: number; total: number }) => void;
  fetchImpl?: typeof fetch; // injected by the tests
  now?: () => number;
  sleep?: (ms: number) => Promise<void>;
}

const MIB = 1024 * 1024;

export async function sha256Hex(data: ArrayBuffer): Promise<string | null> {
  const subtle = globalThis.crypto?.subtle;
  if (!subtle) return null;
  const digest = new Uint8Array(await subtle.digest("SHA-256", data));
  return Array.from(digest, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function missingChunks(total: number, received: number[]): number[] {
  const have = new Set(received);
  return Array.from({ length: total }, (_, i) => i).filter((i) => !have.has(i));
}

async function sendChunk(file: Blob, info: UploadInfo, index: number, o: Required<Pick<ChunkUploadOptions, "retries" | "fetchImpl" | "sleep">> & { signal?: AbortSignal }): Promise<number> {
  const start = index * info.chunk_size;
  const buffer = await file.slice(start, Math.min(start + info.chunk_size, info.size)).arrayBuffer();
  const headers: Record<string, string> = { "Content-Type": "application/octet-stream" };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const digest = await sha256Hex(buffer);
  if (digest) headers["X-Chunk-SHA256"] = digest;
  let last = "";
  for (let attempt = 0; attempt <= o.retries; attempt++) {
    if (o.signal?.aborted) throw new DOMException("upload cancelado", "AbortError");
    try {
      const res = await o.fetchImpl(`/api/v1/uploads/${info.id}/chunks/${index}`, { method: "PUT", headers, body: buffer, signal: o.signal });
      if (res.ok) return buffer.byteLength;
      last = `HTTP ${res.status}`;
      if ([401, 403, 404, 409, 410, 413, 507].includes(res.status)) throw new ApiError(res.status, `parte ${index}: ${last}`);
    } catch (error) {
      if (error instanceof ApiError || (error as Error).name === "AbortError") throw error;
      last = (error as Error).message;
    }
    await o.sleep(Math.min(2 ** attempt * 500, 15000));
  }
  throw new ApiError(0, `parte ${index} falhou após ${o.retries + 1} tentativas (${last})`);
}

/** Uploads `file` and returns the completed upload id. */
export async function uploadInChunks(file: File, options: ChunkUploadOptions = {}): Promise<string> {
  const { parallel = 4, retries = 6, chunkMb = 8, resumeId, signal, onProgress } = options;
  const fetchImpl = options.fetchImpl ?? fetch.bind(globalThis);
  const now = options.now ?? (() => Date.now());
  const sleep = options.sleep ?? ((ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms)));
  let info: UploadInfo;
  if (resumeId) {
    info = await api<UploadInfo>(`/uploads/${resumeId}`);
    if (info.size !== file.size) throw new ApiError(409, "o arquivo é diferente do envio interrompido; inicie um novo envio");
  } else {
    info = await api<UploadInfo>("/uploads", { method: "POST", json: { filename: file.name, size: file.size, chunk_size: chunkMb * MIB } });
  }
  const queue = missingChunks(info.total_chunks, info.received ?? []);
  const total = info.total_chunks;
  const chunkBytes = (i: number) => Math.min(info.chunk_size, info.size - i * info.chunk_size);
  const toSend = Math.max(queue.reduce((acc, i) => acc + chunkBytes(i), 0), 1);
  let done = total - queue.length;
  let sent = 0;
  const started = now();
  const worker = async () => {
    for (;;) {
      if (signal?.aborted) throw new DOMException("upload cancelado", "AbortError");
      const index = queue.shift();
      if (index === undefined) return;
      sent += await sendChunk(file, info, index, { retries, fetchImpl, sleep, signal });
      done += 1;
      const seconds = Math.max((now() - started) / 1000, 0.001);
      onProgress?.({ sentBytes: sent, totalBytes: toSend, mibPerSecond: sent / MIB / seconds, done, total });
    }
  };
  await Promise.all(Array.from({ length: Math.max(1, Math.min(parallel, 6)) }, worker));
  await api(`/uploads/${info.id}/complete`, { method: "POST" });
  return info.id;
}
