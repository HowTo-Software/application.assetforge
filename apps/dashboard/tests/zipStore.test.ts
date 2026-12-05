import { describe, expect, it } from "vitest";
import { crc32, zipNames, zipStored } from "../src/zipStore";

describe("zipStore", () => {
  it("computes the standard CRC-32", () => {
    expect(crc32(new TextEncoder().encode("123456789"))).toBe(0xcbf43926);
  });
  it("keeps names safe and unique", () => {
    expect(zipNames([{ name: "a/b.png" }, { name: "A/B.png" }, { name: "..x.png" }])).toEqual(["a_b.png", "A_B (2).png", "_x.png"]);
  });
  it("writes a stored zip whose directory lists every file", async () => {
    const blob = await zipStored([new File([new Uint8Array([1, 2, 3])], "um.png"), new File([new Uint8Array([4, 5])], "dois.png")]);
    const bytes = new Uint8Array(await blob.arrayBuffer());
    const view = new DataView(bytes.buffer);
    expect(view.getUint32(0, true)).toBe(0x04034b50);
    const end = bytes.length - 22;
    expect(view.getUint32(end, true)).toBe(0x06054b50);
    expect(view.getUint16(end + 10, true)).toBe(2);
    expect(view.getUint32(end + 16, true) + view.getUint32(end + 12, true)).toBe(end);
  });
});
