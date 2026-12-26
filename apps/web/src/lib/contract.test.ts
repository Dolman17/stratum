/// <reference types="node" />
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, it } from "vitest";

type Op = { parameters?: { in: string; name: string }[] };
const contract = JSON.parse(readFileSync(join(process.cwd(), "../../packages/contracts/openapi.json"), "utf8")) as { paths: Record<string, Record<string, Op>> };
const files = (dir: string): string[] => readdirSync(dir, { withFileTypes: true }).flatMap((f) => (f.isDirectory() ? files(join(dir, f.name)) : /\.tsx?$/.test(f.name) && !/\.test\./.test(f.name) ? [join(dir, f.name)] : []));

/** Top-level arguments of a call, given the text just after its opening bracket. */
function count(text: string) {
  let depth = 1, args = 1, quote = "";
  for (let i = 0; depth > 0 && i < text.length; i++) {
    const c = text[i];
    if (quote) { if (c === "\\") i++; else if (c === quote) quote = ""; }
    else if ("\"'`".includes(c)) quote = c;
    else if ("([{".includes(c)) depth++;
    else if (")]}".includes(c)) depth--;
    else if (c === "," && depth === 1) args++;
  }
  return args;
}

it("sends the record version wherever the API guards against overwriting", () => {
  const missing: string[] = [];
  for (const file of files(join(process.cwd(), "src"))) {
    const text = readFileSync(file, "utf8");
    for (const m of text.matchAll(/\b(post|patch|put)\(("([^"]+)")/g)) {
      const op = contract.paths[`/api/v1${m[3]}`]?.[m[1]];
      if (op?.parameters?.some((p) => p.in === "header" && p.name.toLowerCase() === "if-match") && count(text.slice(m.index + m[1].length + 1)) < 4) missing.push(`${file}: ${m[1]} ${m[3]}`);
    }
  }
  expect(missing).toEqual([]);
});
