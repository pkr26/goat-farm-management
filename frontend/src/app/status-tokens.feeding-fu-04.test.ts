/**
 * feeding-fu-04 (item 7): every status colour utility in the app names a
 * token globals.css defines.
 *
 * Tailwind v4 generates a colour utility only for a `--color-*` theme token;
 * a class naming a token that does not exist compiles to nothing and the
 * element silently keeps its default. `border-warning-tint-border` was such a
 * class on the feed-stock low banner, the low phone cards and the planner's
 * missed-deadline rows: they showed the plain border instead of the warning
 * one, in light and in dark. This scans the shipped source for utilities of
 * the status ramp (success, warning, info, destructive) and checks each
 * against globals.css, in both themes.
 */

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

const SRC = join(import.meta.dirname, "..");
const GLOBALS = readFileSync(join(SRC, "app", "globals.css"), "utf8");

function sourceFiles(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    if (entry === "node_modules" || entry === "generated" || entry.startsWith(".")) continue;
    const path = join(dir, entry);
    if (statSync(path).isDirectory()) out.push(...sourceFiles(path));
    else if (/\.tsx?$/.test(entry) && !/\.test\.tsx?$/.test(entry)) out.push(path);
  }
  return out;
}

/** Colour utilities of the status ramp, with an optional variant prefix
 *  (`dark:`, `data-[low=true]:`) and opacity (`/40`). */
const STATUS_UTILITY =
  /(?<![\w-])(?:bg|text|border(?:-[trblxyse])?|ring|outline|fill|stroke|divide|from|via|to|decoration|caret|accent|shadow)-((?:success|warning|info|destructive)(?:-[a-z]+)*)(?:\/\d+)?(?![\w-])/g;

/** `--color-<name>` tokens the theme defines. */
const THEME_COLORS = new Set(
  [...GLOBALS.matchAll(/--color-([a-z0-9-]+)\s*:/g)].map((match) => match[1]),
);

function themeVariables(selector: ":root" | ".dark"): Set<string> {
  const start = GLOBALS.indexOf(`${selector} {\n  --background`);
  const block = GLOBALS.slice(start, GLOBALS.indexOf("}", start));
  return new Set([...block.matchAll(/--([a-z0-9-]+)\s*:/g)].map((match) => match[1]));
}

describe("status colour utilities", () => {
  const uses = new Map<string, string[]>();
  for (const file of sourceFiles(SRC)) {
    const source = readFileSync(file, "utf8");
    const relative = file.slice(SRC.length + 1);
    for (const match of source.matchAll(STATUS_UTILITY)) {
      const files = uses.get(match[1]) ?? [];
      if (!files.includes(relative)) files.push(relative);
      uses.set(match[1], files);
    }
  }

  it("finds the status ramp in use (the scan itself works)", () => {
    for (const name of ["warning", "warning-tint", "warning-tint-foreground", "destructive"]) {
      expect(uses.has(name), name).toBe(true);
    }
  });

  it("names only tokens globals.css defines", () => {
    const undefinedTokens = [...uses]
      .filter(([name]) => !THEME_COLORS.has(name))
      .map(([name, files]) => `${name}: ${files.join(", ")}`);
    expect(undefinedTokens).toEqual([]);
  });

  it("each of those tokens has a light and a dark value", () => {
    const light = themeVariables(":root");
    const dark = themeVariables(".dark");
    expect(light.size).toBeGreaterThan(20);
    expect(dark.size).toBeGreaterThan(20);
    for (const name of uses.keys()) {
      expect(light.has(name), `${name} (light)`).toBe(true);
      expect(dark.has(name), `${name} (dark)`).toBe(true);
    }
  });

  it("no longer uses the undefined warning-tint-border", () => {
    expect(uses.has("warning-tint-border")).toBe(false);
  });
});
