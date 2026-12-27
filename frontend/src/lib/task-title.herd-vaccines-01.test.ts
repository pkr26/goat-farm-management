/**
 * herd-vaccines-01-cadence (HV-F03, R20): the 15 December PPR and Goat Pox
 * rounds, the 1 May ET round and a farm's first PPR and Goat Pox rounds render
 * in both languages from their server-owned args, the English byte for byte
 * the backend's (backend services/cadence _SERIES_ROUND_TITLES and
 * _FIRST_ROUND_TITLES); a row whose args leave a placeholder unfilled (a PPR
 * round without its month) renders the payload's own title, never raw braces.
 */

import { describe, expect, it } from "vitest";

import { installLanguageCatalog, translate } from "@/lib/i18n";
import te from "@/lib/i18n/te";

import { resolveTaskTitle } from "./task-title";

installLanguageCatalog("te", te);

const LISTED = "— listed animals only (young kids get it in the kids' rounds)";

describe("the herd-vaccines-01-cadence titles", () => {
  it("render the backend's English byte for byte", () => {
    expect(resolveTaskTitle(
      { title: "x", title_key: "ppr_vaccination_round", title_args: { month: "December", year: 2027 } },
      "en",
    )).toBe(`PPR round (December 2027) ${LISTED}`);
    expect(resolveTaskTitle(
      { title: "x", title_key: "goat_pox_round", title_args: { month: "December", year: 2027 } },
      "en",
    )).toBe(`Goat Pox round (December 2027) ${LISTED}`);
    expect(resolveTaskTitle(
      { title: "x", title_key: "et_hs_premonsoon_round", title_args: { year: 2027 } },
      "en",
    )).toBe(`ET pre-monsoon round (2027) ${LISTED}; finish by 31 May`);
    for (const [key, name] of [["ppr_first_round", "PPR"], ["goat_pox_first_round", "Goat Pox"]] as const) {
      const rendered = resolveTaskTitle(
        { title: "x", title_key: key, title_args: { session: "2027-03-15" } },
        "en",
      );
      expect(rendered).toMatch(new RegExp(`^First ${name} round \\(.+\\) ${LISTED.replace(/[()]/g, "\\$&")}; next: 15 December$`));
      expect(rendered).not.toContain("2027-03-15");
    }
  });

  it("render in Telugu with the month's and the session's Telugu", () => {
    const december = translate("te", "taskGen.month.12");
    const ppr = resolveTaskTitle(
      { title: "x", title_key: "ppr_vaccination_round", title_args: { month: "December", year: 2027 } },
      "te",
    );
    expect(ppr).toContain(december);
    expect(ppr).toContain("PPR టీకా రౌండ్");
    const first = resolveTaskTitle(
      { title: "x", title_key: "goat_pox_first_round", title_args: { session: "2027-03-15" } },
      "te",
    );
    expect(first).toContain("మొదటి మేకల మశూచి");
    expect(first).not.toMatch(/\{\w+\}/);
    const may = resolveTaskTitle(
      { title: "x", title_key: "et_hs_premonsoon_round", title_args: { year: 2027 } },
      "te",
    );
    expect(may).toContain("చిటుకు రోగం (ET)");
    expect(may).not.toContain("HS");
  });

  it("renders the payload's title when a placeholder is left unfilled", () => {
    for (const language of ["en", "te"] as const) {
      expect(resolveTaskTitle(
        { title: "PPR annual vaccination round (2025)", title_key: "ppr_vaccination_round", title_args: { year: 2025 } },
        language,
      )).toBe("PPR annual vaccination round (2025)");
    }
  });
});
