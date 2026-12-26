/**
 * dated-repeats-and-young-stock-guards repair 1 (RT-24): nextDueAuthorityLabel
 * translates only the server's own authorities (the table's own keys), so a
 * typed authority that happens to be an object prototype's name is shown as
 * typed, never as an undefined lookup.
 */

import { describe, expect, it } from "vitest";

import { translate } from "@/lib/i18n";
import en from "@/lib/i18n/en";

import { nextDueAuthorityLabel } from "./next-due-authority";

const t = (key: keyof typeof en, args?: Record<string, string | number>) =>
  translate("te", key, args);

describe("nextDueAuthorityLabel", () => {
  it("shows a prototype's name as typed", () => {
    for (const typed of ["toString", "constructor", "__proto__", "hasOwnProperty"]) {
      expect(nextDueAuthorityLabel(typed, t as never)).toBe(typed);
    }
  });

  it("translates the finisher authority, trimmed", () => {
    expect(nextDueAuthorityLabel(" Farm protocol: finisher ET ", t as never)).toBe(
      translate("te", "health.log.nextDueAuthority.finisherEt"),
    );
  });
});
