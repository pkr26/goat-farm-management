/**
 * Independent checks for breeding-02 (be-breeding-kidding-2): the 400 that
 * POST /api/breeding returns for a service dated on or after the day its buck
 * left the herd ("{tag} left the herd on {YYYY-MM-DD} — only services dated
 * before that can be recorded", backend api/breeding.py SIRE_LEFT_HERD_DETAIL)
 * reaches the worker as the catalog sentence with the real tag and a
 * localized date, whatever the tag looks like, and near-miss details are not
 * mistaken for it.
 */

import { afterEach, describe, expect, it } from "vitest";

import { getActiveLanguage, setActiveLanguage } from "@/lib/active-language";
import { formatDate } from "@/lib/format";
import { translate, type MessageKey } from "@/lib/i18n";
import { mapServerError, SIRE_LEFT_HERD_PATTERN } from "@/lib/server-error-phrases";

const LEFT_ON = "2026-11-20";

function detailFor(tag: string, isoDate: string = LEFT_ON): string {
  return `${tag} left the herd on ${isoDate} — only services dated before that can be recorded`;
}

function inLanguage(language: "en" | "te") {
  return (key: MessageKey, vars?: Record<string, string | number>) =>
    translate(language, key, vars);
}

const initialLanguage = getActiveLanguage();

afterEach(() => {
  setActiveLanguage(initialLanguage);
});

describe("left-the-herd refusal (breeding-02)", () => {
  it.each([
    ["B-1"],
    ["B 7 — Raja"],
    ["OSM/2026/014"],
    ["బోతు-3"],
  ])("keeps the tag %s whole and names the day he left", (tag) => {
    setActiveLanguage("en");
    const mapped = mapServerError(inLanguage("en"), detailFor(tag), 400);
    expect(mapped).toBe(
      translate("en", "serverErrors.sireLeftHerd", { tag, date: formatDate(LEFT_ON, "en") }),
    );
    expect(mapped.startsWith(`${tag} left the herd on 20 Nov 2026.`)).toBe(true);
    expect(mapped).not.toContain(LEFT_ON);
    expect(mapped).not.toMatch(/[{}]/);
  });

  it("reads in Telugu with a Telugu date and no English left over", () => {
    setActiveLanguage("te");
    const mapped = mapServerError(inLanguage("te"), detailFor("B 7 — Raja"), 400);
    expect(mapped).toBe(
      translate("te", "serverErrors.sireLeftHerd", {
        tag: "B 7 — Raja",
        date: formatDate(LEFT_ON, "te"),
      }),
    );
    expect(mapped).toContain("B 7 — Raja");
    expect(mapped).toContain(formatDate(LEFT_ON, "te"));
    expect(mapped).not.toMatch(/left the herd|Nov|[{}]/);
  });

  it.each([
    ["a trailing full stop", `${detailFor("B-1")}.`],
    ["a day-first date", detailFor("B-1", "20-11-2026")],
    ["no tag", detailFor("")],
    ["the generic refusal", "Doe or buck is not eligible for breeding"],
    ["the kinship refusal", "B-1 and D-1 are close kin — use another sire"],
  ])("does not take %s for the left-the-herd refusal", (_label, detail) => {
    expect(SIRE_LEFT_HERD_PATTERN.test(detail)).toBe(false);
    expect(mapServerError((key) => key, detail, 400)).not.toBe("serverErrors.sireLeftHerd");
  });
});
