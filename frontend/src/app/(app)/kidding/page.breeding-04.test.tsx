/**
 * breeding-04 phase A (UI-024): Record kidding pre-fills nothing a worker
 * might save unread. Kidding records cannot be edited and an animal's sex
 * cannot be changed, so a pre-selected "Female" / "Alive" / "Normal" left
 * untouched became a permanent record.
 *
 * - The kid rows start from the scan's kid count (1-4), else one row.
 * - Each kid's sex (Male/Female) and status (alive, stillborn, died) and
 *   the ease of the birth are required, with nothing selected.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut, KiddingListOut } from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import KiddingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/kidding",
  useSearchParams: () => new URLSearchParams(""),
  useParams: () => ({}),
}));

type User = ReturnType<typeof userEvent.setup>;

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

function pregnancy(kidCount: number | null): BreedingRecordOut {
  return {
    id: 12,
    doe_id: 10,
    buck_id: 20,
    semen_sire_name: null,
    breeding_date: addDays(TODAY, -148),
    method: "NATURAL",
    heat_cycle_number: 1,
    ultrasound_date: addDays(TODAY, -116),
    ultrasound_result_date: addDays(TODAY, -116),
    ultrasound_done: true,
    pregnant: true,
    kid_count_detected: kidCount,
    expected_kidding_date: addDays(TODAY, 2),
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
}

async function pick(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

describe("breeding-04: Record kidding pre-fills nothing", () => {
  let record: BreedingRecordOut;
  let bodies: Record<string, unknown>[];

  beforeEach(() => {
    record = pregnancy(1);
    bodies = [];
    server.use(
      http.get("/api/kidding", () => {
        const payload: KiddingListOut = {
          records: [],
          upcoming: [record],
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
        return HttpResponse.json(payload);
      }),
      http.post("/api/kidding", async ({ request }) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json(
          {
            id: 99,
            doe_id: 10,
            date: TODAY,
            breeding_record_id: 12,
            ease: "NORMAL",
            parity: 1,
            placenta_passed: null,
            mastitis_suspected: false,
            notes: null,
            created_at: "2026-01-01T00:00:00Z",
            kids: [],
            doe_tag: "G-010",
          },
          { status: 201 },
        );
      }),
    );
  });

  async function openDialog() {
    const user = userEvent.setup();
    renderWithProviders(<KiddingPage />);
    const upcoming = (await screen.findByText("Upcoming (next 30 days)")).closest(
      "[data-slot='card']",
    ) as HTMLElement;
    // ui-bug-08: the header's Record kidding is a doe picker; the row's opens this pregnancy.
    const [button] = within(upcoming).getAllByRole("button", { name: "Record kidding" });
    await user.click(button);
    return { user, dialog: await screen.findByRole("dialog") };
  }

  it("opens one row for a single kid seen on the scan, and refuses a kid with no sex", async () => {
    const { user, dialog } = await openDialog();
    expect(within(dialog).getAllByLabelText(/^Kid \d+ sex$/)).toHaveLength(1);
    // No mismatch warning: the rows already match the scan.
    expect(within(dialog).queryByText(/ultrasound detected/)).not.toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));

    expect(await within(dialog).findByText("Choose male or female.")).toBeInTheDocument();
    expect(within(dialog).getByText("Choose alive, stillborn or died.")).toBeInTheDocument();
    expect(within(dialog).getByText("Choose how the birth went.")).toBeInTheDocument();
    expect(bodies).toEqual([]);
  });

  it("posts only the answers the worker chose", async () => {
    const { user, dialog } = await openDialog();
    await pick(user, within(dialog).getByLabelText("Ease"), "Assisted");
    await pick(user, within(dialog).getByLabelText("Kid 1 sex"), "Male");
    await pick(user, within(dialog).getByLabelText("Kid 1 status"), "Alive");
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({
      breeding_record_id: 12,
      ease: "ASSISTED",
      kids: [expect.objectContaining({ sex: "M", status: "ALIVE" })],
    });
  });

  it.each([
    [3, 3],
    [4, 4],
    [null, 1],
  ])("starts with the scan's %s kid(s) as %i row(s)", async (detected, rows) => {
    record = pregnancy(detected);
    const { dialog } = await openDialog();
    expect(within(dialog).getAllByLabelText(/^Kid \d+ sex$/)).toHaveLength(rows);
    for (const trigger of within(dialog).getAllByLabelText(/^Kid \d+ (sex|status)$/)) {
      expect(trigger).toHaveTextContent("Choose");
    }
    expect(within(dialog).getByLabelText("Ease")).toHaveTextContent("Choose");
  });
});
