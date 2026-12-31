import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { english } from "../src/english";
import { GROUPS, PAGES } from "../src/nav";

const here = path.dirname(fileURLToPath(import.meta.url));
const STRING = String.raw`"((?:[^"\\]|\\.)*)"`;
const unescape = (literal: string) => JSON.parse(`"${literal}"`) as string;

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    return entry.isDirectory() ? sources(full) : /\.tsx?$/.test(entry.name) && entry.name !== "english.ts" ? [readFileSync(full, "utf8")] : [];
  });
}

/** Every text given to t(): the first argument, with both sides of t(x ? "a" : "b"). Strings that are only compared (x === "a") are not shown. */
function messages(source: string): string[] {
  const found: string[] = [];
  for (const call of source.matchAll(/\bt\(/g)) {
    const from = call.index + call[0].length;
    let depth = 0;
    let end = from;
    for (let quoted = false; end < source.length; end++) {
      const c = source[end];
      if (quoted) {
        if (c === "\\") end++;
        else if (c === '"') quoted = false;
      } else if (c === '"') quoted = true;
      else if ("([{".includes(c)) depth++;
      else if (")]}".includes(c) && depth-- === 0) break;
      else if (c === "," && depth === 0) break;
    }
    const argument = source.slice(from, end).replace(/(?<=\w)\[[^\]]*\]/g, ""); // LABEL[key ?? "other"] shows the label
    found.push(...[...argument.matchAll(new RegExp(String.raw`(?:^|[?:]|\?\?|&&|\|\|)\s*${STRING}`, "g"))].map((m) => unescape(m[1])));
  }
  return found;
}

const missing = (texts: string[]) => [...new Set(texts)].filter((text) => /[a-zà-ú]{3}/i.test(text) && !Object.hasOwn(english, text)).sort();

describe("English", () => {
  it("covers every text of the dashboard", () => {
    expect(missing([...sources(path.join(here, "../src")).flatMap(messages), ...PAGES.map((p) => p.label), ...GROUPS.map((g) => g.label)])).toEqual([]);
  });

  it("covers what the server's function check says", () => {
    const python = readFileSync(path.join(here, "../../api/assetforge_api/diagnostics.py"), "utf8");
    const results = [...python.matchAll(new RegExp(String.raw`\b(?:passed|warn|fail|skip)\(${STRING}`, "g"))].map((m) => m[1]);
    const titles = [...python.matchAll(new RegExp(String.raw`@check\("[^"]+", ${STRING}, ${STRING}\)`, "g"))].flatMap((m) => [m[1], m[2]]);
    const constants = [...python.matchAll(new RegExp(String.raw`^AI_OFF = ${STRING}`, "gm"))].map((m) => m[1]);
    expect(titles.length).toBeGreaterThan(30);
    expect(missing([...results, ...titles, ...constants].map(unescape))).toEqual([]);
  });
});
