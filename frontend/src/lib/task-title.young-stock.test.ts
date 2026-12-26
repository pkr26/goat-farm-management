/**
 * health-03: young-stock vaccination rounds name their programmes in a
 * server-owned `components` list; the title renders each programme in the
 * worker's language and joins them, and the litter's parasite checks render
 * from the catalog in both languages.
 */

// dated-repeats-and-young-stock-guards re-baseline: the booster round is the
// 'Booster and repeat round' (register KNOWN-GAP: it also lists dated repeats).

import { describe, expect, it } from "vitest";

import { programmeLabel, resolveTaskTitle } from "./task-title";

const FIRST_DOSE = {
  title:
    "Kids' first vaccinations at 3 months (December 2025): FMD, PPR, Goat Pox — listed kids only (younger kids get theirs in a later month's round)",
  title_key: "young_stock_first_dose_round",
  title_args: {
    components: ["FMD", "PPR", "Goat Pox"],
    age_months: 3,
    month: "December",
    year: 2025,
    due_date: "2025-12-01",
  },
};

describe("young-stock round titles", () => {
  it("renders the English title exactly like the server's fallback", () => {
    expect(resolveTaskTitle(FIRST_DOSE, "en")).toBe(FIRST_DOSE.title);
    expect(
      resolveTaskTitle(
        {
          title: "Booster and repeat round (January 2026): Enterotoxaemia (ET) — listed animals only (their second dose or a dated repeat is due; animals first dosed in the last few weeks are not due yet)",
          title_key: "young_stock_booster_round",
          title_args: { components: ["Enterotoxaemia (ET)"], month: "January", year: 2026 },
        },
        "en",
      ),
    ).toBe(
      "Booster and repeat round (January 2026): Enterotoxaemia (ET) — listed animals only (their second dose or a dated repeat is due; animals first dosed in the last few weeks are not due yet)",
    );
  });

  it("renders the components list and month in Telugu", () => {
    const rendered = resolveTaskTitle(FIRST_DOSE, "te");
    expect(rendered).toBe(
      "మేక పిల్లలకు 3 నెలల మొదటి టీకాలు (డిసెంబర్ 2025): గాలికుంటు (FMD), PPR, మేకల మశూచి (గోట్ పాక్స్) — లిస్టులో ఉన్న పిల్లలకు మాత్రమే (ఇంకా వయసు రాని పిల్లలకు తర్వాతి నెలల రౌండ్లలో వేస్తారు)",
    );
    expect(rendered).not.toContain("Goat Pox");
    expect(rendered).not.toContain("December");
  });

  it("renders an unknown programme as sent and never shows a raw array", () => {
    const rendered = resolveTaskTitle(
      { ...FIRST_DOSE, title_args: { ...FIRST_DOSE.title_args, components: ["FMD", "Lumpy skin"] } },
      "te",
    );
    expect(rendered).toContain("గాలికుంటు (FMD), Lumpy skin");
    expect(programmeLabel("toString", "en")).toBe("toString");
    expect(programmeLabel("Enterotoxaemia (ET)", "te")).toBe("చిటుకు రోగం (ET)");
  });

  it("renders the litter's coccidiosis and weaning parasite checks in both languages", () => {
    for (const title_key of ["kid_coccidiosis_check", "kid_weaning_parasite_check"]) {
      const task = { title: `FALLBACK ${title_key}`, title_key, title_args: { tag: "G-101", due_date: "2026-09-20" } };
      const en = resolveTaskTitle(task, "en");
      const te = resolveTaskTitle(task, "te");
      expect(en).toContain("G-101");
      expect(te).toContain("G-101");
      expect(en).not.toBe(task.title);
      expect(te).not.toBe(task.title);
      expect(te).not.toBe(en);
    }
    expect(
      resolveTaskTitle(
        { title: "x", title_key: "kid_coccidiosis_check", title_args: { tag: "G-101" } },
        "en",
      ),
    ).toBe(
      // kidding-litter-and-colostrum re-baseline (register LITTER-CHECKS).
      "Kid coccidiosis check: G-101's litter at 4 weeks — pooled kid dung for oocysts; watery/bloody scours: coccidiosis drug + fluids today; 5,000+/g, no scours: new bedding, recount in 7 days",
    );
  });
});
