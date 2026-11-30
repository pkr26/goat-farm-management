/**
 * One name per page (frontend-03, UI decision 8): every sidebar label equals
 * the browser-tab title and the page heading of the route it opens, in
 * English and in Telugu. A Telugu owner who taps 'దొడ్లు' must land on a page
 * headed 'దొడ్లు', not 'బకెట్‌లు'.
 *
 * A heading may add a qualifier after an em dash ("Feeding — today",
 * "{farm} — Dashboard"); the page is still named by the nav label.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { routeTitleKey } from "@/components/document-title-sync";
import { translate, type Language, type MessageKey } from "@/lib/i18n";

import { NAV_GROUPS } from "./app-layout-client";

/** The PageHeader title key(s) each nav route renders. A new nav entry must
 * add its route here; the test reads the page source to keep it honest. */
const PAGE_HEADINGS: Readonly<Record<string, readonly MessageKey[]>> = {
  "/dashboard": ["dashboard.title", "dashboard.titleFarm"],
  "/owner": ["owner.title"],
  "/animals": ["animals.pageTitle"],
  "/buckets": ["buckets.title"],
  "/breeding": ["breeding.title"],
  "/kidding": ["kidding.title"],
  "/health": ["health.page.title"],
  "/screening": ["screening.title"],
  "/feeding": ["feeding.plan.title"],
  "/purchases": ["purchases.page.title"],
  "/tasks": ["tasks.title"],
  "/finance": ["finance.title"],
  "/planner": ["planner.page.title"],
  "/simulation": ["simulation.page.title"],
  "/ops-simulation": ["opsSim.title"],
  "/reports": ["reports.title"],
  "/team": ["team.title"],
};

const NAV_ITEMS = NAV_GROUPS.flatMap((group) => group.items);
const LANGUAGES: readonly Language[] = ["en", "te"];

function pageSource(href: string): string {
  return readFileSync(join(import.meta.dirname, `.${href}`, "page.tsx"), "utf8");
}

/** The heading names the page by `label`: equal, or `label` plus an
 * em-dash qualifier on either side. */
function namesPage(heading: string, label: string): boolean {
  return heading.split(" — ").includes(label);
}

describe("nav labels equal the titles of the pages they open", () => {
  it("knows the heading of every nav route, as rendered by that page's PageHeader", () => {
    expect(NAV_ITEMS.length).toBeGreaterThan(0);
    for (const { href } of NAV_ITEMS) {
      const keys = PAGE_HEADINGS[href];
      expect(keys, `${href}: add its PageHeader title key to PAGE_HEADINGS`).toBeDefined();
      const source = pageSource(href);
      expect(source, href).toContain("<PageHeader");
      for (const key of keys ?? []) {
        expect(source, `${href} renders ${key} as a page title`).toMatch(
          new RegExp(`title=\\{[^\\n]*\\bt\\("${key.replace(/\./g, "\\.")}"`),
        );
      }
    }
  });

  for (const language of LANGUAGES) {
    it(`matches the browser-tab title and the page heading in ${language === "en" ? "English" : "Telugu"}`, () => {
      const problems: string[] = [];
      for (const { href, labelKey } of NAV_ITEMS) {
        const label = translate(language, labelKey);
        const titleKey = routeTitleKey(href);
        if (titleKey === null) {
          problems.push(`${href}: no browser-tab title`);
        } else if (translate(language, titleKey) !== label) {
          problems.push(`${href}: nav '${label}' vs tab title '${translate(language, titleKey)}'`);
        }
        for (const key of PAGE_HEADINGS[href] ?? []) {
          const heading = translate(language, key);
          if (!namesPage(heading, label)) {
            problems.push(`${href}: nav '${label}' vs heading '${heading}' (${key})`);
          }
        }
      }
      expect(problems).toEqual([]);
    });
  }
});
