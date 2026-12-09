/**
 * ui-bug-08: the pregnancy-loss dialog moved out of the Breeding page into
 * components/pregnancy-loss-dialog.tsx so the Kidding page's overdue rows can
 * open it too. It must still record a loss on its own and from the Breeding
 * register, posting to the same POST /api/breeding/{id}/abort.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BreedingPage from "@/app/(app)/breeding/page";
import { PregnancyLossDialog } from "./pregnancy-loss-dialog";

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

const TODAY = farmToday();
const BRED = addDays(TODAY, -90);

const RECORD: BreedingRecordOut = {
  id: 7,
  doe_id: 70,
  buck_id: 20,
  semen_sire_name: null,
  breeding_date: BRED,
  method: "NATURAL",
  heat_cycle_number: 1,
  ultrasound_date: addDays(BRED, 32),
  ultrasound_result_date: addDays(BRED, 32),
  ultrasound_done: true,
  pregnant: true,
  kid_count_detected: 2,
  expected_kidding_date: addDays(BRED, 150),
  outcome: "CONFIRMED_PREGNANT",
  loss_date: null,
  loss_cause: null,
  loss_notes: null,
  loss_recorded_by_id: null,
  loss_recorded_at: null,
  created_at: "2026-01-01T00:00:00Z",
  has_kidding: false,
  doe_tag: "G-070",
  buck_tag: "G-020",
};

let posts: { id: string; body: Record<string, unknown> }[];

beforeEach(() => {
  posts = [];
  server.use(
    http.get("/api/breeding", () =>
      HttpResponse.json({
        records: [RECORD],
        candidate_availability: { eligible_doe_count: 0, eligible_buck_count: 0 },
        total: 1,
        limit: 50,
        offset: 0,
      }),
    ),
    http.post("/api/breeding/:id/abort", async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      posts.push({ id: String(params.id), body });
      return HttpResponse.json({ ...RECORD, outcome: "ABORTED", loss_date: body.loss_date });
    }),
  );
});

describe("PregnancyLossDialog (shared, ui-bug-08)", () => {
  it("records a loss with its date, cause and notes, then closes and refreshes", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const onSaved = vi.fn();
    renderWithProviders(<PregnancyLossDialog record={RECORD} onClose={onClose} onSaved={onSaved} />);

    const dialog = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    expect(dialog).toHaveTextContent("G-070");
    const date = within(dialog).getByLabelText("Loss date *");
    expect(date).toHaveAttribute("min", addDays(BRED, 32));
    expect(date).toHaveAttribute("max", TODAY);
    await user.type(within(dialog).getByLabelText("Notes"), "  Found aborted foetus  ");
    await user.click(within(dialog).getByRole("button", { name: "Record pregnancy loss" }));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({
      id: "7",
      body: { loss_date: TODAY, cause: "UNKNOWN", notes: "Found aborted foetus" },
    });
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(onSaved).toHaveBeenCalledTimes(1);
  });

  it("is the dialog the Breeding register's Record loss opens", async () => {
    const user = userEvent.setup();
    renderWithProviders(<BreedingPage />);
    const table = await screen.findByRole("table");
    await user.click(within(table).getByRole("button", { name: "Record loss" }));

    const dialog = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    expect(dialog).toHaveAttribute("data-testid", "pregnancy-loss-dialog");
    await user.click(within(dialog).getByRole("button", { name: "Record pregnancy loss" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({
      id: "7",
      body: { loss_date: TODAY, cause: "UNKNOWN", notes: null },
    });
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Record pregnancy loss" })).not.toBeInTheDocument(),
    );
  });
});
