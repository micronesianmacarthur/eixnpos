#!/usr/bin/env node
/**
 * The build-time half of the offline guarantee (base.md "Theme", deployment.md §5, frontend.md §8):
 * the built HTML, CSS and JS may not reference an external URL. A reintroduced CDN, a Google Fonts
 * link or an icon service fails the build here instead of silently 404ing on the shop's network.
 *
 *   node scripts/check-external-urls.mjs [build-dir]     # default: dist
 *
 * Exit 0 clean, 1 when a reference is found or the build is missing.
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { pathToFileURL } from "node:url";

/**
 * XML namespace identifiers are not network references: a browser never fetches
 * `http://www.w3.org/2000/svg` — it is the SVG namespace name. React itself emits them in the
 * bundle, so the alternative to this short list is no build at all.
 */
export const NAMESPACE_IDENTIFIERS = new Set([
  "http://www.w3.org/2000/svg",
  "http://www.w3.org/1998/Math/MathML",
  "http://www.w3.org/1999/xhtml",
  "http://www.w3.org/1999/xlink",
  "http://www.w3.org/XML/1998/namespace",
]);

/** An origin on this machine is not "another origin": the shop LAN is where the app lives. */
const LOCAL_ORIGIN = /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(?::\d+)?(?:[/?]|$)/;

/**
 * URLs that a bundled dependency prints inside a message it throws or logs — never in an
 * attribute, a `url()`, an `import()` or a `fetch()`, so nothing resolves them. Each pattern names
 * its source so a reader can check the claim in `dist/`, and each is narrow on purpose: a new CDN,
 * icon service or font host matches none of them and fails the build.
 */
export const INERT_MESSAGE_URLS = [
  [/^https?:\/\/react\.dev\/errors\//, "React: the error-decoder link inside a thrown error"],
  [/^https?:\/\/reactrouter\.com\//, "React Router: doc links inside its hook errors"],
  [
    /^https?:\/\/github\.com\/ungap\/url-search-params/,
    "React Router: the polyfill link inside useSearchParams' unsupported-browser error",
  ],
  [/^https?:\/\/mui\.com\/(?:production-error|system|r|material-ui)\//, "MUI: minified-error and sx docs links"],
  [/^https?:\/\/fb\.me\//, "prop-types: the invariant's doc link"],
  [
    /^https?:\/\/bootstrapdemos\.adminmart\.com\//,
    "react-mui-sidebar's default avatar prop, never rendered (Sidebar showProfile={false})",
  ],
];

/** HTML, CSS and JS, plus the other text a build can ship (an SVG, a manifest, a JSON blob). */
const SCANNED_EXTENSIONS = [".html", ".css", ".js", ".mjs", ".svg", ".json", ".webmanifest", ".txt"];

const URL_PATTERN = /https?:\/\/[^\s"'`()<>\\]+/g;

export function isInert(url) {
  if (NAMESPACE_IDENTIFIERS.has(url) || LOCAL_ORIGIN.test(url)) {
    return true;
  }
  return INERT_MESSAGE_URLS.some(([pattern]) => pattern.test(url));
}

function* walk(directory) {
  for (const entry of readdirSync(directory)) {
    const path = join(directory, entry);
    if (statSync(path).isDirectory()) {
      yield* walk(path);
    } else if (SCANNED_EXTENSIONS.some((extension) => entry.endsWith(extension))) {
      yield path;
    }
  }
}

function lineOf(text, index) {
  return text.slice(0, index).split("\n").length;
}

/** @returns {{file: string, line: number, url: string}[]} */
export function findExternalReferences(buildDirectory) {
  const root = resolve(buildDirectory);
  const findings = [];

  for (const file of walk(root)) {
    const text = readFileSync(file, "utf8");
    for (const match of text.matchAll(URL_PATTERN)) {
      const url = match[0];
      if (isInert(url)) {
        continue;
      }
      findings.push({ file: relative(root, file), line: lineOf(text, match.index), url });
    }
  }

  return findings;
}

function main() {
  const buildDirectory = resolve(process.argv[2] ?? "dist");

  try {
    if (!statSync(buildDirectory).isDirectory()) {
      throw new Error("not a directory");
    }
  } catch {
    console.error(`check-external-urls: no build at ${buildDirectory} — run vite build first.`);
    process.exit(1);
  }

  const findings = findExternalReferences(buildDirectory);
  if (findings.length === 0) {
    return;
  }

  console.error(
    `check-external-urls: the built SPA references ${findings.length} external URL(s). ` +
      "Nothing may load from another origin at runtime (base.md “Theme”).",
  );
  for (const finding of findings) {
    console.error(`  ${finding.file}:${finding.line}  ${finding.url}`);
  }
  process.exit(1);
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) {
  main();
}
