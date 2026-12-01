#!/usr/bin/env node
// Post-build step (F6-03): give every exported page a script CSP that allows its own
// inline scripts by hash and nothing else inline.
//
// Why a <meta> and not the Render header: a Next static export always emits inline
// bootstrap scripts (the chunk list and the `self.__next_f.push(...)` RSC payload), and
// their bodies differ per page and per build. A header in ev-infra's render.yaml is one
// string for every page, so it cannot list them. The header can still carry
// `script-src 'self' 'unsafe-inline'`: a browser enforces BOTH policies, so this meta,
// which has no 'unsafe-inline', is what actually blocks an injected inline script.
//
// Usage: node scripts/csp-meta.mjs [outDir]   (default: out). Exits 1 on any problem, so
// `npm run build` fails rather than publishing a page whose scripts would be blocked.
import { createHash } from "node:crypto";
import { readdirSync, readFileSync, writeFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const META_MARK = 'http-equiv="Content-Security-Policy"';
// An attribute list that a quoted ">" cannot end early.
const ATTRS = `((?:[^>"']|"[^"]*"|'[^']*')*)`;
const SCRIPT_RE = new RegExp(`<script\\b${ATTRS}>([\\s\\S]*?)</script\\s*>`, "gi");

/** The CSP source for a script body, hashed the way the browser hashes it. */
export function scriptHash(body) {
  // The HTML parser turns CRLF and lone CR into LF before the browser sees the text.
  const text = body.replace(/\r\n?/g, "\n");
  return `'sha256-${createHash("sha256").update(text, "utf8").digest("base64")}'`;
}

/** Inline scripts in document order: those with no src attribute. */
export function inlineScripts(html) {
  const found = [];
  for (const m of html.matchAll(SCRIPT_RE)) {
    if (/(^|\s)src\s*=/i.test(m[1])) continue;
    found.push({ attrs: m[1], body: m[2], index: m.index });
  }
  return found;
}

/** The HTML with script bodies, comments and style blocks blanked, so only real tags remain. */
function markupOnly(html) {
  return html
    .replace(SCRIPT_RE, (_m, attrs) => `<script${attrs}></script>`)
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/<style\b[^>]*>[\s\S]*?<\/style\s*>/gi, "<style></style>");
}

/** Problems no hash can fix: inline event handlers and javascript: URLs. */
function unhashableProblems(html) {
  const problems = [];
  const markup = markupOnly(html);
  for (const tag of markup.matchAll(new RegExp(`<[a-zA-Z][\\w:-]*${ATTRS}>`, "g"))) {
    const attrs = tag[1];
    for (const a of attrs.matchAll(/(?:^|\s)(on[a-z]+)\s*=/gi)) {
      problems.push(`inline event handler ${a[1]} in ${tag[0].slice(0, 80)}`);
    }
    if (/=\s*["']?\s*javascript:/i.test(attrs)) {
      problems.push(`javascript: URL in ${tag[0].slice(0, 80)}`);
    }
  }
  return problems;
}

// Script hosts the site loads files from, besides itself. Keep in step with the
// header's script-src in ev-infra render.yaml: a browser enforces both policies.
//   https://www.youtube.com — the IFrame Player API (/iframe_api, then /s/player/...),
//   loaded by app/meetings/[meetingId]/players/YouTubePlayer.tsx.
export const SCRIPT_HOSTS = ["https://www.youtube.com"];

function cspFor(hashes) {
  return ["script-src 'self'", ...SCRIPT_HOSTS, ...hashes].join(" ") + "; object-src 'none'; base-uri 'self'";
}

/**
 * Insert the CSP meta into one page. Throws if the page cannot be made safe.
 * Returns { html, hashes }.
 */
export function injectCspMeta(html) {
  if (html.includes(META_MARK)) throw new Error("page already has a CSP meta (run on a fresh build)");
  const head = html.match(/<head\b[^>]*>/i);
  if (!head) throw new Error("page has no <head>, so a CSP meta cannot go before its scripts");
  const bad = unhashableProblems(html);
  if (bad.length) throw new Error(bad.join("; "));

  const hashes = [...new Set(inlineScripts(html).map((s) => scriptHash(s.body)))];
  const meta = `<meta ${META_MARK} content="${cspFor(hashes)}"/>`;

  // Right after <head>, or after a leading <meta charset>, which must stay inside the
  // first 1024 bytes and runs nothing. Either way it precedes every script on the page.
  let at = head.index + head[0].length;
  const charset = html.slice(at).match(/^\s*<meta\s+charset\s*=[^>]*>/i);
  if (charset) at += charset[0].length;
  const out = html.slice(0, at) + meta + html.slice(at);

  const problems = verifyCspMeta(out);
  if (problems.length) throw new Error(problems.join("; "));
  return { html: out, hashes };
}

/** Check a finished page. Returns a list of problems; empty means every inline script is allowed. */
export function verifyCspMeta(html) {
  const metaRe = new RegExp(`<meta\\s+${META_MARK}\\s+content="([^"]*)"\\s*/?>`, "i");
  const meta = html.match(metaRe);
  if (!meta) return ["no CSP meta in page"];
  const problems = [];
  const firstScript = html.search(/<script\b/i);
  if (firstScript !== -1 && firstScript < meta.index) {
    problems.push("CSP meta comes after a script, so it does not govern that script");
  }
  const allowed = new Set(meta[1].split(/[\s;]+/));
  for (const s of inlineScripts(html)) {
    const h = scriptHash(s.body);
    if (!allowed.has(h)) problems.push(`inline script ${h} is not in the CSP meta: ${s.body.slice(0, 60)}`);
  }
  problems.push(...unhashableProblems(html));
  return problems;
}

function htmlFiles(dir) {
  const files = [];
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) files.push(...htmlFiles(p));
    else if (name.endsWith(".html")) files.push(p);
  }
  return files.sort();
}

/** Process every .html file under dir in place. Returns { files, errors }. */
export function processDir(dir) {
  const files = [];
  const errors = [];
  const paths = htmlFiles(dir);
  if (paths.length === 0) errors.push(`no .html files under ${dir}`);
  for (const p of paths) {
    const rel = relative(dir, p);
    try {
      const { html, hashes } = injectCspMeta(readFileSync(p, "utf8"));
      writeFileSync(p, html);
      files.push({ file: rel, hashes: hashes.length });
    } catch (e) {
      errors.push(`${rel}: ${e.message}`);
    }
  }
  return { files, errors };
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  const dir = resolve(process.argv[2] ?? "out");
  const { files, errors } = processDir(dir);
  for (const f of files) console.log(`csp-meta: ${f.file} — ${f.hashes} inline script hash(es)`);
  if (errors.length) {
    for (const e of errors) console.error(`csp-meta: ERROR ${e}`);
    process.exit(1);
  }
  console.log(`csp-meta: ${files.length} page(s) carry a script CSP meta`);
}
