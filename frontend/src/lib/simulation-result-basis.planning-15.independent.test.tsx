/**
 * planning-15 (independent tester): assumptionsIdentity treats an absent,
 * undefined or null optional value as one input, because every nullable
 * assumption defaults to None on the server
 * (backend/tests/test_planning_15_independent.py pins that invariant). The
 * plan's named risk is the other direction: dropping null keys must never
 * hide a real change. Every nullable assumption is exercised here at its own
 * depth (sales, finance, optimization, and each herd event), together with
 * the values that look "empty" but are real inputs: 0 (free animals, a zero
 * funding gap), [] (an explicit "no festival months" / "no confirmed dates").
 */

import { describe, expect, it } from "vitest";

import type { SimulationAssumptions } from "@/api/generated/models";
import { assumptionsIdentity } from "@/lib/simulation-result-basis";

type Json = null | undefined | boolean | number | string | Json[] | { [key: string]: Json };

function identity(value: Json): string {
  return assumptionsIdentity(value as unknown as SimulationAssumptions);
}

/** The shape the server's defaults and echoes use: every nullable key is
 * spelled out as null (pydantic dumps without exclude_none). */
function base(): { [key: string]: Json } {
  return {
    meta: { horizon_months: 120, start_year_month: "2026-08" },
    herd: { does: 50, bucks: 2 },
    sales: {
      meat_price_per_kg: 370,
      festival_sale_months: [10, 22, 33, 45, 57, 68, 80, 91, 103, 115],
      festival_date_overrides: null,
      festival_date_source: null,
    },
    finance: {
      interest_rate_annual: 0.11,
      nlm_subsidy: false,
      nlm_unit_females: null,
      nlm_unit_males: null,
      nlm_eligible_capital_cost: null,
      nlm_approved_subsidy_amount: null,
      nlm_subsidy_receipts: [],
    },
    optimization: { maximum_project_cost: null, maximum_funding_gap: null },
    events: [
      {
        month: 12,
        kind: "purchase",
        animal_class: "female_grower",
        count: 10,
        price_per_head: null,
        age_months: null,
      },
    ],
  };
}

/** Copy with every null replaced by `spelling` (undefined) or removed. */
function respell(value: Json, mode: "drop" | "undefined"): Json {
  if (Array.isArray(value)) return value.map((item) => respell(item, mode));
  if (value !== null && value !== undefined && typeof value === "object") {
    const out: { [key: string]: Json } = {};
    for (const [key, item] of Object.entries(value)) {
      if (item === null) {
        if (mode === "undefined") out[key] = undefined;
        continue;
      }
      out[key] = respell(item, mode);
    }
    return out;
  }
  return value;
}

/** One nullable assumption, addressed by its section (or "event") and key. */
type NullablePath = readonly [section: string, key: string];

function withValue(path: NullablePath, value: Json): { [key: string]: Json } {
  const next = base();
  const [section, key] = path;
  if (section === "event") {
    const events = next.events as { [key: string]: Json }[];
    events[0] = { ...events[0], [key]: value };
  } else {
    next[section] = { ...(next[section] as { [key: string]: Json }), [key]: value };
  }
  return next;
}

function withoutKey(path: NullablePath): { [key: string]: Json } {
  const next = base();
  const [section, key] = path;
  const holder =
    section === "event"
      ? (next.events as { [key: string]: Json }[])[0]
      : (next[section] as { [key: string]: Json });
  delete holder[key];
  return next;
}

/** Every nullable field of SimulationAssumptions today (assumptions.py),
 * each with a realistic non-null value. */
const REAL_VALUES: readonly [NullablePath, Json][] = [
  [["sales", "festival_sale_months"], [10]],
  [["sales", "festival_date_overrides"], ["2027-05-27"]],
  [["sales", "festival_date_source"], "Hyderabad moon-sighting committee"],
  [["finance", "nlm_unit_females"], 100],
  [["finance", "nlm_unit_males"], 5],
  [["finance", "nlm_eligible_capital_cost"], 500000],
  [["finance", "nlm_approved_subsidy_amount"], 250000],
  [["optimization", "maximum_project_cost"], 1500000],
  [["optimization", "maximum_funding_gap"], 200000],
  [["event", "price_per_head"], 8000],
  [["event", "age_months"], 6],
];

describe("assumptionsIdentity: absent and null are one input (planning-15)", () => {
  it("gives the server's null spelling, an undefined key and a missing key one identity at every depth", () => {
    const spelled = base();
    const expected = identity(spelled);
    expect(identity(respell(spelled, "drop"))).toBe(expected);
    expect(identity(respell(spelled, "undefined"))).toBe(expected);
    // Mixed: the editor leaves an event's age out while the echo spells it.
    const mixed = base();
    const events = mixed.events as { [key: string]: Json }[];
    delete events[0].age_months;
    (mixed.finance as { [key: string]: Json }).nlm_unit_males = undefined;
    expect(identity(mixed)).toBe(expected);
  });

  it("changes the identity whenever a real value replaces null, for every nullable field", () => {
    const seen = new Map<string, string>();
    for (const [path, value] of REAL_VALUES) {
      const label = path.join(".");
      const asNull = identity(withValue(path, null));
      // null, undefined and a missing key are the same absent input ...
      expect(identity(withValue(path, undefined)), label).toBe(asNull);
      expect(identity(withoutKey(path)), label).toBe(asNull);
      // ... and a real value is never confused with it, in either direction.
      const valued = identity(withValue(path, value));
      expect(valued, label).not.toBe(asNull);
      // No two different inputs collapse into one identity.
      expect(seen.get(valued), label).toBeUndefined();
      seen.set(valued, label);
    }
    expect(seen.size).toBe(REAL_VALUES.length);
  });

  it("keeps zero, false and empty lists as values, never as absences", () => {
    const nullIdentity = identity(base());
    // A purchase at ₹0 a head (a gift) is not the default valuation.
    expect(identity(withValue(["event", "price_per_head"], 0))).not.toBe(nullIdentity);
    // An NLM unit of 0 females is not "use the herd's does".
    expect(identity(withValue(["finance", "nlm_unit_females"], 0))).not.toBe(nullIdentity);
    // A zero funding-gap ceiling is a constraint, not "no ceiling".
    expect(identity(withValue(["optimization", "maximum_funding_gap"], 0))).not.toBe(nullIdentity);
    // [] switches the Bakrid uplift off; null asks for the calendar.
    const noFestivals = identity(withValue(["sales", "festival_sale_months"], []));
    const autoFestivals = identity(withValue(["sales", "festival_sale_months"], null));
    expect(noFestivals).not.toBe(autoFestivals);
    // [] confirmed dates disables festival sales; null uses the month list.
    expect(identity(withValue(["sales", "festival_date_overrides"], []))).not.toBe(nullIdentity);
    // A false flag stays a value: switching it on is a change.
    expect(identity(withValue(["finance", "nlm_subsidy"], true))).not.toBe(nullIdentity);
  });

  it("does not let a value move unnoticed from one optional key to another", () => {
    const priced = base();
    (priced.events as { [key: string]: Json }[])[0].price_per_head = 6;
    const aged = base();
    (aged.events as { [key: string]: Json }[])[0].age_months = 6;
    expect(identity(priced)).not.toBe(identity(aged));
  });

  it("keeps array positions, including a null element, and still tells events apart", () => {
    const one = base();
    const two = base();
    two.events = [
      ...(two.events as Json[]),
      { month: 30, kind: "sale", animal_class: "doe", count: 10, price_per_head: null, age_months: null },
    ];
    expect(identity(two)).not.toBe(identity(one));
    // A missing list and an empty list are the same plan (pre-existing rule).
    const none = base();
    delete none.events;
    const empty = base();
    empty.events = [];
    expect(identity(none)).toBe(identity(empty));
    // Positions are kept: a null element is neither dropped nor moved.
    const holes = base();
    (holes.sales as { [key: string]: Json }).festival_sale_months = [null, 10];
    const shifted = base();
    (shifted.sales as { [key: string]: Json }).festival_sale_months = [10];
    expect(identity(holes)).not.toBe(identity(shifted));
  });

  it("ignores key order at every depth and never mutates the assumptions it reads", () => {
    const ordered = base();
    const before = structuredClone(ordered);
    const reversed: { [key: string]: Json } = {};
    for (const key of Object.keys(ordered).reverse()) {
      const value = ordered[key];
      reversed[key] =
        value !== null && typeof value === "object" && !Array.isArray(value)
          ? Object.fromEntries(Object.entries(value).reverse())
          : Array.isArray(value)
            ? value.map((item) =>
                item !== null && typeof item === "object" && !Array.isArray(item)
                  ? Object.fromEntries(Object.entries(item).reverse())
                  : item,
              )
            : value;
    }
    expect(identity(reversed)).toBe(identity(ordered));
    // The page fingerprints live React state; reading it must not drop keys.
    expect(ordered).toEqual(before);
    expect((ordered.finance as { [key: string]: Json }).nlm_unit_females).toBeNull();
    expect((ordered.events as { [key: string]: Json }[])[0]).toHaveProperty("age_months", null);
  });
});
