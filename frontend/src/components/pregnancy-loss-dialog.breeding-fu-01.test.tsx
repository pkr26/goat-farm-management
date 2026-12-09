/**
 * breeding-fu-01 (D2): a loss is accepted for as long as a kidding is.
 *
 * A pregnancy recorded from an estimated service date (a doe sold as "six
 * months pregnant": the estimate about 183 days before her confirmation) can
 * kid from its confirmation C to C + 200 (record_kidding). The loss dialog
 * capped it at the estimate + 200, about 17 days after C, the same line
 * mark_aborted held, so the doe stayed recorded pregnant once that passed.
 * The dialog now caps an estimated record at min(today, C + 200), matching
 * the server; a farm service keeps breeding-05's service + 200.
 *
 * The farm clock is pinned (Asia/Kolkata noon), so the dates never depend on
 * the day the suite runs.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { addDays, formatDate } from "@/lib/format";
import { lossCeilingAnchor } from "@/lib/gestation-ceiling";
import { translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { PregnancyLossDialog } from "./pregnancy-loss-dialog";

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/breeding",
  useSearchParams: () => new URLSearchParams(""),
  useParams: () => ({}),
}));

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

/** Noon on 8 December 2026 at the farm (IST). */
const NOON = new Date("2026-12-08T06:30:00.000Z");
const TODAY = "2026-12-08";
const MAX = 200;

function bought(confirmedOn: string, monthsDays = 183): BreedingRecordOut {
  const estimate = addDays(confirmedOn, -monthsDays);
  return {
    id: 9,
    doe_id: 90,
    buck_id: null,
    semen_sire_name: null,
    breeding_date: estimate,
    method: "NATURAL",
    heat_cycle_number: 1,
    ultrasound_date: confirmedOn,
    ultrasound_result_date: confirmedOn,
    ultrasound_done: true,
    pregnant: true,
    kid_count_detected: null,
    expected_kidding_date: addDays(estimate, 150),
    outcome: "CONFIRMED_PREGNANT",
    loss_date: null,
    loss_cause: null,
    loss_notes: null,
    loss_recorded_by_id: null,
    loss_recorded_at: null,
    created_at: "2026-06-01T00:00:00Z",
    has_kidding: false,
    doe_tag: "Q-090",
    buck_tag: null,
    service_origin: "EXTERNAL",
    service_date_estimated: true,
  };
}

let posts: Record<string, unknown>[];

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOON);
  posts = [];
  server.use(
    http.post("/api/breeding/:id/abort", async ({ request }) => {
      posts.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ outcome: "ABORTED" });
    }),
  );
});

afterEach(() => {
  vi.useRealTimers();
});

function open(record: BreedingRecordOut) {
  renderWithProviders(<PregnancyLossDialog record={record} onClose={vi.fn()} onSaved={vi.fn()} />);
  return screen.findByRole("dialog", { name: "Record pregnancy loss" });
}

describe("PregnancyLossDialog — an estimated service (breeding-fu-01)", () => {
  it("accepts a loss at the estimate + 210, inside her kidding window", async () => {
    const confirmedOn = addDays(TODAY, -30);
    const record = bought(confirmedOn);
    const lossDay = addDays(record.breeding_date, 210);
    expect(lossDay < TODAY).toBe(true);
    const dialog = await open(record);
    const input = within(dialog).getByLabelText("Loss date *");
    // Not capped at the estimate + 200 (17 days after she was confirmed).
    expect(input).toHaveValue(TODAY);
    expect(input).toHaveAttribute("min", confirmedOn);
    expect(input).toHaveAttribute("max", TODAY);
    expect(within(dialog).queryByTestId("loss-ceiling-hint")).not.toBeInTheDocument();

    fireEvent.change(input, { target: { value: lossDay } });
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Record pregnancy loss" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({ loss_date: lossDay, cause: "UNKNOWN", notes: null });
  });

  it("caps her loss at the confirmation + 200 once that day has passed, and says why", async () => {
    const confirmedOn = addDays(TODAY, -210);
    const record = bought(confirmedOn);
    const ceiling = addDays(confirmedOn, MAX);
    const dialog = await open(record);
    const input = within(dialog).getByLabelText("Loss date *");
    expect(input).toHaveValue(ceiling);
    expect(input).toHaveAttribute("max", ceiling);
    const hint = within(dialog).getByTestId("loss-ceiling-hint");
    expect(hint).toHaveTextContent(
      translate("en", "breeding.loss.estimatedWindow", {
        date: formatDate(ceiling),
        days: MAX,
      }),
    );
    expect(hint).not.toHaveTextContent("No goat pregnancy lasts longer");

    fireEvent.change(input, { target: { value: addDays(ceiling, 1) } });
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      translate("en", "breeding.loss.validation.afterCeiling", {
        date: formatDate(ceiling),
        days: MAX,
      }),
    );
    expect(within(dialog).getByRole("button", { name: "Record pregnancy loss" })).toBeDisabled();
  });

  it("keeps a farm service on its service date + 200", async () => {
    const bred = addDays(TODAY, -230);
    const record: BreedingRecordOut = {
      ...bought(addDays(bred, 150)),
      breeding_date: bred,
      buck_id: 20,
      buck_tag: "G-020",
      service_origin: "HERD",
      service_date_estimated: false,
    };
    expect(lossCeilingAnchor(record)).toBe(bred);
    const dialog = await open(record);
    expect(within(dialog).getByLabelText("Loss date *")).toHaveValue(addDays(bred, MAX));
    expect(within(dialog).getByTestId("loss-ceiling-hint")).toHaveTextContent(
      translate("en", "breeding.loss.ceilingHint", {
        date: formatDate(addDays(bred, MAX)),
        days: MAX,
      }),
    );
  });

  it("anchors on the confirmation only for an estimated record with one", () => {
    const record = bought(addDays(TODAY, -30));
    expect(lossCeilingAnchor(record)).toBe(record.ultrasound_result_date);
    expect(lossCeilingAnchor({ ...record, ultrasound_result_date: null })).toBe(
      record.breeding_date,
    );
    expect(lossCeilingAnchor({ ...record, service_date_estimated: false })).toBe(
      record.breeding_date,
    );
  });
});
