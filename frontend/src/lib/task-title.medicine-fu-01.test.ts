/**
 * medicine-fu-01 (F10): the tick and prescription duties' titles, localized
 * with their dates, pens and drug names; the external-parasite check in the
 * farm's tick state; an acaricide value this catalog does not know renders
 * the payload's own title.
 */

import { describe, expect, it } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { formatDate } from "@/lib/format";
import { translate } from "@/lib/i18n";

import { resolveTaskTitle } from "./task-title";

const recheck = (args: Record<string, unknown>) => ({
  title: "FALLBACK recheck",
  title_key: "tick_recheck",
  title_args: { from_date: "2027-04-15", to_date: "2027-04-17", check_id: 4, ...args },
});

describe("the tick duties' titles", () => {
  it("renders a counted recheck by pen and by batch, its tags bounded", () => {
    const counted = recheck({ tags: ["T-1", "T-2", "T-3", "T-4", "T-5"], more: 0, counted: true, bucket: "FOUNDATION" });
    expect(resolveTaskTitle(counted, "en")).toBe(
      translate("en", "taskGen.tick_recheck", {
        pen: enumLabel("bucket", "FOUNDATION", "en"),
        tags: "T-1, T-2, T-3, T-4, T-5",
        from_date: formatDate("2027-04-15", "en"),
        to_date: formatDate("2027-04-17", "en"),
      }),
    );
    const telugu = resolveTaskTitle(counted, "te");
    expect(telugu).toContain(enumLabel("bucket", "FOUNDATION", "te"));
    expect(telugu).toContain(formatDate("2027-04-15", "te"));
    const batch = recheck({ tags: ["B12-01"], more: 2, counted: true, batch: 12 });
    expect(resolveTaskTitle(batch, "en")).toContain(translate("en", "tickCheck.batch", { id: "12" }));
    expect(resolveTaskTitle(batch, "en")).toContain("B12-01 +2");
  });

  it("renders an uncounted recheck without tags", () => {
    const uncounted = recheck({ tags: [], more: 0, counted: false, bucket: "MALE_KIDS" });
    expect(resolveTaskTitle(uncounted, "en")).toBe(
      translate("en", "taskGen.tick_recheck_uncounted", {
        pen: enumLabel("bucket", "MALE_KIDS", "en"),
        from_date: formatDate("2027-04-15", "en"),
        to_date: formatDate("2027-04-17", "en"),
      }),
    );
  });

  it("renders the re-treat duty with each next drug, and the buy duty", () => {
    for (const next of ["PYRETHROID", "AMITRAZ", "VET"] as const) {
      const task = {
        title: "FALLBACK retreat",
        title_key: "tick_retreat",
        title_args: { failed: ["deltamethrin"], date: "2027-04-16", next, check_id: 4, bucket: "FOUNDATION" },
      };
      for (const language of ["en", "te"] as const) {
        expect(resolveTaskTitle(task, language)).toBe(
          translate(language, "taskGen.tick_retreat", {
            pen: enumLabel("bucket", "FOUNDATION", language),
            failed: translate(language, "medicine.substance.deltamethrin"),
            date: formatDate("2027-04-16", language),
            next: translate(language, `taskGen.tick_next.${next}`),
          }),
        );
      }
    }
    const unknownNext = {
      title: "FALLBACK retreat",
      title_key: "tick_retreat",
      title_args: { failed: ["deltamethrin"], date: "2027-04-16", next: "SOMETHING", check_id: 4, bucket: "FOUNDATION" },
    };
    expect(resolveTaskTitle(unknownNext, "en")).toBe("FALLBACK retreat");
    const buy = { title: "FALLBACK buy", title_key: "buy_tick_drug", title_args: { failed: ["cypermethrin", "deltamethrin"], date: "2027-04-16", check_id: 4 } };
    expect(resolveTaskTitle(buy, "te")).toBe(
      translate("te", "taskGen.buy_tick_drug", {
        failed: `${translate("te", "medicine.substance.cypermethrin")}, ${translate("te", "medicine.substance.deltamethrin")}`,
        date: formatDate("2027-04-16", "te"),
      }),
    );
  });

  it("renders the vet's prescription review with its drugs and goats", () => {
    const task = {
      title: "FALLBACK review",
      title_key: "prescription_review",
      title_args: { drugs: ["oxytetracycline", "meloxicam"], dose_date: "2027-04-09", tags: ["T-1", "T-2"], more: 3, entry_id: 9 },
    };
    expect(resolveTaskTitle(task, "en")).toBe(
      translate("en", "taskGen.prescription_review", {
        drugs: "Oxytetracycline, Meloxicam",
        dose_date: formatDate("2027-04-09", "en"),
        tags: "T-1, T-2 +3",
      }),
    );
    expect(resolveTaskTitle(task, "te")).toContain(translate("te", "medicine.substance.meloxicam"));
  });

  it("renders the external-parasite check in the farm's tick state", () => {
    const check = (acaricide?: unknown) => ({
      title: "FALLBACK check",
      title_key: "ectoparasite_check_round",
      title_args: { month: "February", year: 2027, ...(acaricide === undefined ? {} : { acaricide }) },
    });
    const month = translate("en", "taskGen.month.2");
    expect(resolveTaskTitle(check(), "en")).toBe(translate("en", "taskGen.ectoparasite_check_round", { month, year: "2027" }));
    expect(resolveTaskTitle(check("AMITRAZ"), "en")).toBe(
      translate("en", "taskGen.ectoparasite_check_round_amitraz", { month, year: "2027" }),
    );
    expect(resolveTaskTitle(check("VET"), "te")).toBe(
      translate("te", "taskGen.ectoparasite_check_round_vet", { month: translate("te", "taskGen.month.2"), year: "2027" }),
    );
    expect(resolveTaskTitle(check("SOMETHING"), "en")).toBe("FALLBACK check");
    expect(resolveTaskTitle(check(), "te")).toContain("పైరెథ్రాయిడ్");
  });
});

describe("a quarantine batch's re-treat duty (medicine-fu-01 repair, F3)", () => {
  it("names the batch from its title_args, with no batch link, in English and Telugu", () => {
    // A batch's tick duties are no steps of its quarantine protocol: they
    // carry no purchase_batch_id (the link the day-45 release waits for)
    // and name the batch in title_args.batch instead.
    const task = {
      title: "FALLBACK retreat",
      title_key: "tick_retreat",
      title_args: { failed: ["cypermethrin"], date: "2027-04-16", next: "AMITRAZ", check_id: 9, batch: 12 },
      purchase_batch_id: null,
    };
    for (const language of ["en", "te"] as const) {
      const rendered = resolveTaskTitle(task, language);
      expect(rendered).toContain(translate(language, "tickCheck.batch", { id: "12" }));
      expect(rendered).toContain(translate(language, "taskGen.tick_next.AMITRAZ"));
      expect(rendered).toBe(
        translate(language, "taskGen.tick_retreat", {
          pen: translate(language, "tickCheck.batch", { id: "12" }),
          failed: translate(language, "medicine.substance.cypermethrin"),
          date: formatDate("2027-04-16", language),
          next: translate(language, "taskGen.tick_next.AMITRAZ"),
        }),
      );
    }
  });
});
