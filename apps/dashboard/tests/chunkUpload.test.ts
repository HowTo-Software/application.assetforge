import { afterEach, describe, expect, it, vi } from "vitest";
import { missingChunks, uploadInChunks } from "../src/chunkUpload";

const MIB = 1024 * 1024;

function stubServer(received: number[] = [], failFirst = new Set<number>()) {
  const log: string[] = [];
  const seen = new Set<number>();
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (url.endsWith("/uploads") && method === "POST") {
      return new Response(JSON.stringify({ id: "upl_aaaaaaaaaaaa", size: 3 * MIB + 10, chunk_size: MIB, total_chunks: 4, received }), { status: 201 });
    }
    if (url.includes("/uploads/upl_aaaaaaaaaaaa") && !url.includes("/chunks/") && !url.endsWith("/complete") && method === "GET") {
      return new Response(JSON.stringify({ id: "upl_aaaaaaaaaaaa", size: 3 * MIB + 10, chunk_size: MIB, total_chunks: 4, received }), { status: 200 });
    }
    const chunk = /chunks\/(\d+)$/.exec(url);
    if (chunk && method === "PUT") {
      const i = Number(chunk[1]);
      if (failFirst.has(i) && !seen.has(i)) {
        seen.add(i);
        return new Response("boom", { status: 503 });
      }
      log.push(`put ${i} ${(init!.body as ArrayBuffer).byteLength}`);
      return new Response("{}", { status: 200 });
    }
    if (url.endsWith("/complete")) {
      log.push("complete");
      return new Response("{}", { status: 200 });
    }
    throw new Error(`unexpected ${method} ${url}`);
  });
  return { fetchMock, log };
}

describe("chunked upload", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("lists only the chunks the server still misses", () => {
    expect(missingChunks(5, [0, 2, 4])).toEqual([1, 3]);
    expect(missingChunks(2, [0, 1])).toEqual([]);
  });

  it("sends every chunk with the right sizes, retries a failed one and completes", async () => {
    const { fetchMock, log } = stubServer([], new Set([2]));
    vi.stubGlobal("fetch", fetchMock);
    const file = new File([new Uint8Array(3 * MIB + 10)], "lote.zip");
    const progress: number[] = [];
    const id = await uploadInChunks(file, { chunkMb: 1, parallel: 2, sleep: async () => {}, onProgress: (p) => progress.push(p.done) });
    expect(id).toBe("upl_aaaaaaaaaaaa");
    const puts = log.filter((l) => l.startsWith("put")).sort();
    expect(puts).toEqual([`put 0 ${MIB}`, `put 1 ${MIB}`, `put 2 ${MIB}`, "put 3 10"]);
    expect(log.at(-1)).toBe("complete");
    expect(Math.max(...progress)).toBe(4);
  });

  it("resumes: only missing chunks are sent", async () => {
    const { fetchMock, log } = stubServer([0, 1, 3]);
    vi.stubGlobal("fetch", fetchMock);
    const file = new File([new Uint8Array(3 * MIB + 10)], "lote.zip");
    await uploadInChunks(file, { resumeId: "upl_aaaaaaaaaaaa", sleep: async () => {} });
    expect(log.filter((l) => l.startsWith("put"))).toEqual([`put 2 ${MIB}`]);
  });

  it("refuses to resume with a different file", async () => {
    const { fetchMock } = stubServer([0]);
    vi.stubGlobal("fetch", fetchMock);
    await expect(uploadInChunks(new File([new Uint8Array(5)], "x.zip"), { resumeId: "upl_aaaaaaaaaaaa" })).rejects.toThrow(/diferente/);
  });
});
