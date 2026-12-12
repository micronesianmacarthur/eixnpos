import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";

// Vitest runs from the package root (`web/`), which is also where `npm run build` leaves `dist/`.
const WEB_ROOT = process.cwd();
const SCRIPT = join(WEB_ROOT, "scripts", "check-external-urls.mjs");

const created: string[] = [];

function scaffold(files: Record<string, string>): string {
  const directory = mkdtempSync(join(tmpdir(), "external-urls-"));
  created.push(directory);
  for (const [name, contents] of Object.entries(files)) {
    const path = join(directory, name);
    mkdirSync(join(path, ".."), { recursive: true });
    writeFileSync(path, contents);
  }
  return directory;
}

function run(buildDirectory: string): { status: number; stderr: string } {
  try {
    execFileSync(process.execPath, [SCRIPT, buildDirectory], { encoding: "utf8", stdio: "pipe" });
    return { status: 0, stderr: "" };
  } catch (error) {
    const failure = error as { status?: number; stderr?: string };
    return { status: failure.status ?? 1, stderr: failure.stderr ?? "" };
  }
}

afterEach(() => {
  for (const directory of created.splice(0)) {
    rmSync(directory, { recursive: true, force: true });
  }
});

describe("the external-URL build guard (frontend.md §8, deployment.md §5)", () => {
  it("fails a poisoned build and names the file and the URL", () => {
    const poisoned = scaffold({
      "index.html": '<!doctype html><link rel="stylesheet" href="https://fonts.googleapis.com/css?family=Poppins">',
      "assets/app-abc.js": 'console.log("clean");',
    });

    const result = run(poisoned);

    expect(result.status).toBe(1);
    expect(result.stderr).toContain("index.html:1");
    expect(result.stderr).toContain("https://fonts.googleapis.com/css?family=Poppins");
  });

  it("fails a poisoned CSS or JS file too, not just the HTML", () => {
    const poisoned = scaffold({
      "index.html": "<!doctype html><div id=root></div>",
      "assets/app-abc.css": "body{background:url(https://cdn.example.com/bg.png)}",
      "assets/app-abc.js": 'import("http://api.simplesvg.com/icons/solar.js")',
    });

    const result = run(poisoned);

    expect(result.status).toBe(1);
    expect(result.stderr).toContain("https://cdn.example.com/bg.png");
    expect(result.stderr).toContain("http://api.simplesvg.com/icons/solar.js");
  });

  it("passes a clean build, XML namespace identifiers included", () => {
    const clean = scaffold({
      "index.html": '<!doctype html><script type="module" src="/static/assets/app-abc.js"></script>',
      "assets/app-abc.js": 'const ns="http://www.w3.org/2000/svg";const local="/api/auth/me";',
    });

    expect(run(clean).status).toBe(0);
  });

  it("tolerates what a bundled dependency prints in a message, and nothing wider", () => {
    const libraryNoise = scaffold({
      "index.html": "<!doctype html><div id=root></div>",
      "assets/app-abc.js": [
        'throw new Error("see https://react.dev/errors/418")',
        'throw new Error("see https://reactrouter.com/en/main/routers/picking-a-router.")',
        'throw new Error("load a polyfill such as https://github.com/ungap/url-search-params.")',
        'throw new Error("visit https://mui.com/production-error/?code=18")',
        'throw new Error("read http://fb.me/use-check-prop-types")',
        'const origin = "http://localhost";',
        'const avatar = "https://bootstrapdemos.adminmart.com/modernize/user-1.jpg";',
      ].join("\n"),
    });
    expect(run(libraryNoise).status).toBe(0);

    // A host outside those patterns — the icon service the template used to fetch from — fails.
    const iconify = scaffold({
      "index.html": "<!doctype html><div id=root></div>",
      "assets/app-abc.js": 'const solar = "https://api.simplesvg.com/icons/solar.js";',
    });
    expect(run(iconify).status).toBe(1);
  });

  it("fails when there is no build to check", () => {
    const result = run(join(WEB_ROOT, "dist-does-not-exist"));

    expect(result.status).toBe(1);
    expect(result.stderr).toContain("no build");
  });

  it("passes the real build, so the shipped SPA is offline-clean", () => {
    const buildDirectory = join(WEB_ROOT, "dist");
    if (!existsSync(buildDirectory)) {
      // `npm run build` runs the guard itself; this asserts the same thing about the artifact.
      return;
    }

    const result = run(buildDirectory);

    expect(result.stderr).toBe("");
    expect(result.status).toBe(0);
  });
});
