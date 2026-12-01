// Security audit 2026-12, F6-03. A Next static export always emits inline bootstrap
// scripts (the chunk list and the `self.__next_f.push(...)` RSC payload) that differ per
// page and per build, so a script CSP sent as a header cannot list them. The post-build
// step in scripts/csp-meta.mjs hashes each page's inline scripts and writes a
// <meta http-equiv="Content-Security-Policy"> into that page. These tests pin it.
import { describe, it, expect } from "vitest";
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
  scriptHash,
  inlineScripts,
  injectCspMeta,
  verifyCspMeta,
  processDir,
} from "../scripts/csp-meta.mjs";

const page = (head: string, body = "") =>
  `<!DOCTYPE html><html lang="en"><head><meta charSet="utf-8"/>${head}</head><body>${body}</body></html>`;

describe("scriptHash", () => {
  it("matches the CSP spec's worked example (computed outside this code)", () => {
    // CSP Level 3 §2.3.1 example; also `printf %s "alert('Hello, world.');" | openssl dgst -sha256 -binary | base64`.
    expect(scriptHash("alert('Hello, world.');")).toBe(
      "'sha256-qznLcsROx4GACP2dm0UCKCzCG+HiZ1guq6ZZDob/Tng='",
    );
  });

  it("hashes CRLF as LF, because the HTML parser normalises line breaks before the browser hashes", () => {
    expect(scriptHash("a();\r\nb();\rc();")).toBe(scriptHash("a();\nb();\nc();"));
  });
});

describe("inlineScripts", () => {
  it("returns bodies of scripts without src, and skips external scripts", () => {
    const html = page(
      `<script src="/a.js" async=""></script><script>one()</script><script id="_R_">two()</script>`,
    );
    expect(inlineScripts(html).map((s) => s.body)).toEqual(["one()", "two()"]);
  });

  it("is not fooled by a > inside a quoted attribute", () => {
    const html = page(`<script data-x="a>b">x()</script>`);
    expect(inlineScripts(html).map((s) => s.body)).toEqual(["x()"]);
  });
});

describe("injectCspMeta", () => {
  it("puts the meta before every script and lists each inline script's hash", () => {
    const html = page(`<script src="/a.js"></script><script>one()</script>`, `<script>two()</script>`);
    const out = injectCspMeta(html).html;
    const metaAt = out.indexOf('http-equiv="Content-Security-Policy"');
    expect(metaAt).toBeGreaterThan(-1);
    expect(metaAt).toBeLessThan(out.indexOf("<script"));
    expect(out).toContain(scriptHash("one()"));
    expect(out).toContain(scriptHash("two()"));
    expect(out).toMatch(
      /content="script-src 'self' https:\/\/www\.youtube\.com 'sha256-[^"]*; object-src 'none'; base-uri 'self'"/,
    );
    expect(verifyCspMeta(out)).toEqual([]);
  });

  it("keeps <meta charset> first so it stays inside the first 1024 bytes", () => {
    const out = injectCspMeta(page(`<script>one()</script>`)).html;
    expect(out.indexOf("<meta charSet")).toBeLessThan(out.indexOf("Content-Security-Policy"));
  });

  it("hashes a JSON data block too; it never runs, so listing it is harmless", () => {
    const out = injectCspMeta(page(`<script type="application/ld+json">{"a":1}</script>`)).html;
    expect(out).toContain(scriptHash('{"a":1}'));
    expect(verifyCspMeta(out)).toEqual([]);
  });

  it("lists the same hash once when two pages scripts are identical", () => {
    const { hashes } = injectCspMeta(page(`<script>x()</script><script>x()</script>`));
    expect(hashes).toEqual([scriptHash("x()")]);
  });

  it("refuses a page with no <head>", () => {
    expect(() => injectCspMeta(`<html><body><script>x()</script></body></html>`)).toThrow(/head/);
  });

  it("refuses inline event handler attributes, which no hash can allow", () => {
    expect(() => injectCspMeta(page("", `<img src="/x.png" onerror="alert(1)">`))).toThrow(/onerror/);
    expect(() => injectCspMeta(page("", `<button ONCLICK='go()'>x</button>`))).toThrow(/onclick/i);
  });

  it("refuses javascript: URLs", () => {
    expect(() => injectCspMeta(page("", `<a href=" javascript:alert(1)">x</a>`))).toThrow(/javascript:/);
  });

  it("does not mistake handler-like text inside a script body for an attribute", () => {
    const html = page(`<script>self.__next_f.push([1,"<button onClick=\\"x\\">"])</script>`);
    expect(() => injectCspMeta(html)).not.toThrow();
  });

  it("refuses to run twice on the same page", () => {
    const once = injectCspMeta(page(`<script>x()</script>`)).html;
    expect(() => injectCspMeta(once)).toThrow(/already/);
  });
});

describe("verifyCspMeta — positive controls", () => {
  it("reports a script whose body changed after hashing", () => {
    const out = injectCspMeta(page(`<script>one()</script>`)).html;
    const tampered = out.replace("<script>one()</script>", "<script>one();evil()</script>");
    expect(tampered).not.toBe(out); // the tamper applied
    const problems = verifyCspMeta(tampered);
    expect(problems).toHaveLength(1);
    expect(problems[0]).toContain(scriptHash("one();evil()"));
  });

  it("reports a page with no CSP meta", () => {
    expect(verifyCspMeta(page(`<script>one()</script>`))[0]).toMatch(/no CSP meta/);
  });

  it("reports a meta that comes after a script", () => {
    const out = injectCspMeta(page(`<script>one()</script>`)).html;
    const meta = out.match(/<meta http-equiv="Content-Security-Policy"[^>]*>/)![0];
    const moved = out.replace(meta, "").replace("</head>", `${meta}</head>`);
    expect(verifyCspMeta(moved).join(" ")).toMatch(/after a script/);
  });
});

describe("processDir", () => {
  const tree = (files: Record<string, string>) => {
    const dir = mkdtempSync(join(tmpdir(), "csp-meta-"));
    for (const [rel, text] of Object.entries(files)) {
      mkdirSync(join(dir, rel, ".."), { recursive: true });
      writeFileSync(join(dir, rel), text);
    }
    return dir;
  };

  it("writes the meta into every .html file, nested ones included", () => {
    const dir = tree({
      "index.html": page(`<script>a()</script>`),
      "meetings/view/index.html": page(`<script>b()</script>`),
      "index.txt": "not html",
    });
    const report = processDir(dir);
    expect(report.errors).toEqual([]);
    expect(report.files).toHaveLength(2);
    expect(readFileSync(join(dir, "meetings/view/index.html"), "utf8")).toContain(scriptHash("b()"));
    expect(readFileSync(join(dir, "index.txt"), "utf8")).toBe("not html");
  });

  it("reports an error for a page with no <head>, and for an empty folder", () => {
    const bad = tree({ "index.html": page(`<script>a()</script>`), "x.html": "<p>hi</p>" });
    expect(processDir(bad).errors.join(" ")).toMatch(/x\.html.*head/);
    expect(processDir(tree({})).errors.join(" ")).toMatch(/no \.html files/);
  });
});
