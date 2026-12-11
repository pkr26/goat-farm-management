/**
 * hfu-09 (F03): who sees "Void record", mirroring the API's rule. The owner
 * on any live row; the recorder on their own row entered today (the farm's
 * day, not UTC's) with no withdrawal through today and no suspicion; nobody
 * on a voided row or without health.manage. And (I25) the quarantine and age
 * lines never tell the crew to give the dose now.
 */

import { afterEach, describe, expect, it } from "vitest";

import type { HealthEventOut } from "@/api/generated/models";
import { addDays, farmDateOfInstant, farmToday, setActiveFarmTimezone } from "@/lib/format";
import { canVoidHealthEvent, holdsCurrentWithdrawal, unaskedMessageKey } from "@/lib/health-void";

const today = farmToday();

function event(overrides: Partial<HealthEventOut> = {}): HealthEventOut {
  return {
    id: 1, animal_id: 3, purchase_batch_id: null, date: today, type: "VACCINE",
    product_name: "Raksha PPR", disease_target: "PPR", dose: null, route: null, vet_name: null,
    cost: null, next_due_date: null, schedule_template_name: "PPR", next_due_authority: null,
    product_lot: null, product_manufactured_on: null, product_expires_on: null,
    vaccine_valid_until: null, certificate_number: null, official_tag_number: null,
    administered_by: null, withdrawal_until: null, suspected_scheduled_disease: false,
    authority_notified_at: null, isolation_started_at: null, notes: null,
    created_at: new Date().toISOString().replace("Z", ""),
    animal_tag: "G-3", created_by_id: 7, voided_at: null, void_reason: null, voided_by_id: null,
    entry_id: 1,
    ...overrides,
  };
}

const creator = { canManage: true, isOwner: false, userId: 7, today };
const owner = { canManage: true, isOwner: true, userId: 1, today };

describe("canVoidHealthEvent (F03)", () => {
  it("lets the owner void any live row, any day, held or suspected", () => {
    expect(canVoidHealthEvent(event({ created_by_id: 5 }), owner)).toBe(true);
    expect(canVoidHealthEvent(event({ created_at: "2025-01-01T00:00:00" }), owner)).toBe(true);
    expect(canVoidHealthEvent(event({ withdrawal_until: addDays(today, 5) }), owner)).toBe(true);
    expect(canVoidHealthEvent(event({ suspected_scheduled_disease: true }), owner)).toBe(true);
  });

  it("lets the recorder void their own row the same farm day only", () => {
    expect(canVoidHealthEvent(event(), creator)).toBe(true);
    const yesterday = new Date(Date.now() - 36 * 3600 * 1000).toISOString().replace("Z", "");
    expect(canVoidHealthEvent(event({ created_at: yesterday }), creator)).toBe(false);
    expect(canVoidHealthEvent(event({ created_by_id: 8 }), creator)).toBe(false);
  });

  it("refuses the recorder a held or suspected record", () => {
    expect(canVoidHealthEvent(event({ withdrawal_until: today }), creator)).toBe(false);
    expect(canVoidHealthEvent(event({ withdrawal_until: addDays(today, -1) }), creator)).toBe(true);
    expect(canVoidHealthEvent(event({ suspected_scheduled_disease: true }), creator)).toBe(false);
  });

  it("never offers a voided row, nor anyone without health.manage", () => {
    const voided = event({ voided_at: "2026-11-27T05:00:00", void_reason: "Wrong goat" });
    expect(canVoidHealthEvent(voided, owner)).toBe(false);
    expect(canVoidHealthEvent(event(), { ...owner, canManage: false })).toBe(false);
    expect(canVoidHealthEvent(event(), { ...creator, canManage: false })).toBe(false);
  });

  it("holds a withdrawal that runs through today", () => {
    expect(holdsCurrentWithdrawal(event({ withdrawal_until: today }), today)).toBe(true);
    expect(holdsCurrentWithdrawal(event({ withdrawal_until: addDays(today, -1) }), today)).toBe(false);
  });
});

describe("farmDateOfInstant reads the farm's calendar, not UTC's", () => {
  afterEach(() => setActiveFarmTimezone("Asia/Kolkata"));

  it("dates 20:00 UTC as the next farm day in India", () => {
    setActiveFarmTimezone("Asia/Kolkata");
    expect(farmDateOfInstant("2026-12-09T20:00:00")).toBe("2026-12-10");
    expect(farmDateOfInstant("2026-12-09T20:00:00Z")).toBe("2026-12-10");
    expect(farmDateOfInstant("not a date")).toBeNull();
    expect(farmDateOfInstant(null)).toBeNull();
  });
});

describe("unaskedMessageKey (I25)", () => {
  it("words quarantine and age lines on their own", () => {
    expect(unaskedMessageKey("QUARANTINE")).toBe("health.void.unaskedQuarantine");
    expect(unaskedMessageKey("AGE")).toBe("health.void.unaskedAge");
    for (const reason of ["ASK_AGAIN_OFF", "NOT_ASKED_AGAIN", "EXCLUDED", "OVER_LIMIT"] as const) {
      expect(unaskedMessageKey(reason)).toBe("health.void.unasked");
    }
  });
});
