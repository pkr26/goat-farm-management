/**
 * planning-01: sales.festival_months_anchor is the one optional assumption
 * whose explicit null the server reads differently from an absent key
 * (backend/tests/test_planning_15_independent.py PRESENCE_SENSITIVE). Absent
 * (a document older than the key) lets the server infer whether the festival
 * list is the Bakrid calendar; null says the list is the user's own. The
 * result identity keeps that null, and still treats every other optional
 * key's null and absence as one input.
 */

import { describe, expect, it } from "vitest";

import type { SimulationAssumptions } from "@/api/generated/models";
import { assumptionsIdentity } from "@/lib/simulation-result-basis";

function withSales(sales: Record<string, unknown>): SimulationAssumptions {
  return {
    meta: { horizon_months: 120, start_year_month: "2026-11" },
    sales: { festival_sale_months: [10, 22], festival_date_source: null, ...sales },
    events: [],
  } as SimulationAssumptions;
}

describe("assumptionsIdentity and the festival anchor (planning-01)", () => {
  it("tells an explicit null anchor from an absent one", () => {
    const absent = assumptionsIdentity(withSales({}));
    const ownList = assumptionsIdentity(withSales({ festival_months_anchor: null }));
    const calendar = assumptionsIdentity(withSales({ festival_months_anchor: "2026-08" }));
    expect(ownList).not.toBe(absent);
    expect(calendar).not.toBe(absent);
    expect(calendar).not.toBe(ownList);
    // undefined is how the editor spells "absent": it never reaches the wire.
    expect(assumptionsIdentity(withSales({ festival_months_anchor: undefined }))).toBe(absent);
  });

  it("still gives every other optional key's null and absence one identity", () => {
    const spelled = assumptionsIdentity(withSales({ festival_months_anchor: null }));
    const dropped = assumptionsIdentity({
      meta: { horizon_months: 120, start_year_month: "2026-11" },
      sales: { festival_sale_months: [10, 22], festival_months_anchor: null },
      events: [],
    } as SimulationAssumptions);
    expect(dropped).toBe(spelled);
  });

  it("keeps a key of the same name elsewhere out of the exception", () => {
    const nested = (value: null | undefined) =>
      assumptionsIdentity({
        ...withSales({}),
        finance: { festival_months_anchor: value },
      } as unknown as SimulationAssumptions);
    expect(nested(null)).toBe(nested(undefined));
  });
});
