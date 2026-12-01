// Security audit 2026-12, F6-03. The root layout used to carry the theme resolver as an
// inline <script dangerouslySetInnerHTML>. It now loads public/theme-init.js as a plain
// blocking <script src>, so the site's own code needs no inline script at all. These
// tests fail on the old layout.
import { describe, it, expect } from "vitest";
import { readFileSync, existsSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { fileURLToPath } from "node:url";

const at = (rel: string) => fileURLToPath(new URL(rel, import.meta.url));
const layout = readFileSync(at("../app/layout.tsx"), "utf8");
const themeInitPath = at("../public/theme-init.js");

describe("app/layout.tsx has no inline script", () => {
  it("uses no dangerouslySetInnerHTML", () => {
    expect(layout).not.toMatch(/dangerouslySetInnerHTML/);
  });

  it("every <script> in the layout has a src", () => {
    const tags = layout.match(/<script\b[^>]*>/g) ?? [];
    expect(tags.length).toBeGreaterThan(0);
    for (const tag of tags) expect(tag, tag).toMatch(/\bsrc=/);
  });

  it("loads /theme-init.js inside <head>, as a plain blocking script", () => {
    const head = layout.slice(layout.indexOf("<head>"), layout.indexOf("</head>"));
    const tag = head.match(/<script\b[^>]*src="\/theme-init\.js"[^>]*>/)?.[0];
    expect(tag).toBeTruthy();
    // No async/defer/module: it must run before first paint, or a dark-mode visitor sees a light flash.
    expect(tag).not.toMatch(/\basync\b|\bdefer\b|type="module"|strategy=/);
  });
});

describe("public/theme-init.js still picks the theme", () => {
  const run = (stored: string | null, prefersDark: boolean) => {
    const attrs: Record<string, string> = {};
    runInNewContext(readFileSync(themeInitPath, "utf8"), {
      localStorage: { getItem: () => stored },
      window: { matchMedia: () => ({ matches: prefersDark }) },
      document: { documentElement: { setAttribute: (k: string, v: string) => (attrs[k] = v) } },
    });
    return attrs["data-theme"];
  };

  it("exists", () => {
    expect(existsSync(themeInitPath)).toBe(true);
  });

  it("follows a stored choice", () => {
    expect(run("dark", false)).toBe("dark");
    expect(run("light", true)).toBe("light");
  });

  it("follows the system setting when nothing is stored", () => {
    expect(run(null, true)).toBe("dark");
    expect(run(null, false)).toBeUndefined();
  });
});
