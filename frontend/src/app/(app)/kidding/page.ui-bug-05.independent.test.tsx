/**
 * ui-bug-05 independent verification (round 1): a kid's typed tag in a
 * purchase batch's B12-01 shape is refused by the server (422). The kidding
 * form must say why in the worker's words and keep the dialog open, so the
 * vet fixes the tag instead of losing the litter's entry.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut, KiddingListOut } from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { chooseKiddingAnswers } from "@/test/explicit-choices";
import { scoped } from "@/test/toast-scope";

import KiddingPage from "./page";

const { toastMock } = vi.hoisted(() => ({
  toastMock: { success: vi.fn(), error: vi.fn() },
}));

vi.mock("@/lib/toast", () => ({ toast: toastMock }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/kidding",
  useSearchParams: () => new URLSearchParams(),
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

const TODAY = farmToday();

const UPCOMING: BreedingRecordOut = {
  id: 12,
  doe_id: 10,
  buck_id: 20,
  semen_sire_name: null,
  breeding_date: addDays(TODAY, -140),
  method: "NATURAL",
  heat_cycle_number: 1,
  ultrasound_date: addDays(TODAY, -90),
  ultrasound_result_date: null,
  ultrasound_done: true,
  pregnant: true,
  kid_count_detected: 2,
  expected_kidding_date: addDays(TODAY, 10),
  outcome: "CONFIRMED_PREGNANT",
  loss_date: null,
  loss_cause: null,
  loss_notes: null,
  loss_recorded_by_id: null,
  loss_recorded_at: null,
  created_at: "2026-01-01T00:00:00Z",
  has_kidding: false,
  doe_tag: "G-010",
  buck_tag: "G-020",
};

const LIST: KiddingListOut = {
  records: [],
  upcoming: [UPCOMING],
  upcoming_total: 1,
  upcoming_limit: 25,
  upcoming_offset: 0,
  overdue: [],
  overdue_total: 0,
  overdue_limit: 25,
  overdue_offset: 0,
  total: 0,
  limit: 50,
  offset: 0,
};

let posts: Record<string, unknown>[];

beforeEach(() => {
  posts = [];
  toastMock.success.mockClear();
  toastMock.error.mockClear();
  server.use(
    http.get("/api/kidding", () => HttpResponse.json(LIST)),
    http.get("/api/kidding/pregnancies/:recordId", () => HttpResponse.json(UPCOMING)),
    http.post("/api/kidding", async ({ request }) => {
      posts.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(
        { detail: "Tags like B12-01 are reserved for purchase batches", code: "VALIDATION_ERROR" },
        { status: 422 },
      );
    }),
  );
});

describe("kidding: a kid tag in the batch shape (ui-bug-05 independent)", () => {
  it("says the B12-01 shape belongs to purchase batches and keeps the dialog open", async () => {
    const user = userEvent.setup();
    renderWithProviders(<KiddingPage />);
    const upcoming = (await screen.findByText("Upcoming (next 30 days)")).closest(
      "[data-slot='card']",
    ) as HTMLElement;
    const table = upcoming.querySelector('[class~="md:block"] table') as HTMLElement;
    await user.click(within(table).getByRole("button", { name: "Record kidding" }));
    const dialog = await screen.findByRole("dialog");
    // breeding-04: the ease and each kid's sex and status are answered.
    await chooseKiddingAnswers(user, dialog);

    fireEvent.change(within(dialog).getByLabelText("Kid 1 tag (auto if blank)"), {
      target: { value: "B5-01" },
    });
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));

    await waitFor(() => expect(posts).toHaveLength(1));
    await waitFor(() =>
      expect(toastMock.error).toHaveBeenCalledWith(
        "Tags like B12-01 are reserved for purchase batches.",
        scoped("kidding"),
      ),
    );
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Kid 1 tag (auto if blank)")).toHaveValue("B5-01");
  });
});
