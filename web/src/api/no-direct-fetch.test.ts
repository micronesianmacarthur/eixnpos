import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it } from "vitest";

/**
 * frontend.md §4: "Nothing but the client talks to `fetch`. A component that calls `fetch`
 * directly is a defect."
 *
 * There is no separate lint step in this project, so the rule is a test: every source file is
 * scanned, and the only file allowed to name `fetch(` is `api/client.ts`. Test files are excluded —
 * they exercise the client through MSW, never the network.
 */

const SRC = join(process.cwd(), "src");

function sourceFiles(directory: string): string[] {
  const found: string[] = [];
  for (const entry of readdirSync(directory)) {
    const full = join(directory, entry);
    if (statSync(full).isDirectory()) {
      found.push(...sourceFiles(full));
    } else if (/\.(ts|tsx)$/.test(entry) && !/\.test\.(ts|tsx)$/.test(entry)) {
      found.push(full);
    }
  }
  return found;
}

/** `fetch(` and `window.fetch(` both match; a string or comment mentioning fetch does not. */
const FETCH_CALL = /\bfetch\s*\(/;

describe("fetch is called in one place (frontend.md §4)", () => {
  const files = sourceFiles(SRC);

  it("finds the sources it claims to scan", () => {
    expect(files.length).toBeGreaterThan(20);
    expect(files.map((file) => relative(SRC, file))).toContain("api/client.ts");
  });

  it("has no fetch call outside api/client.ts", () => {
    const offenders = files
      .filter((file) => relative(SRC, file) !== "api/client.ts")
      .filter((file) => FETCH_CALL.test(readFileSync(file, "utf8")))
      .map((file) => relative(SRC, file));

    expect(offenders).toEqual([]);
  });
});
