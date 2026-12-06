/**
 * ui-bug-02-fu (D1) on the feeding page, with the real toaster.
 *
 * The first Save of a dispensing failed on a signal drop ("Something went
 * wrong", which stays until closed); the retry worked, the dialog closed and
 * its 4 s confirmation timed out. Only "Something went wrong" was left, so
 * the feeder entered the feed again and the server debited the stock twice.
 * A failure now closes once the same save goes through; a failure of another
 * save stays.
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { Toaster } from "@/components/ui/sonner";
import { farmToday } from "@/lib/format";
import { toast } from "@/lib/toast";
import { server, TEST_USER } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import FeedingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/feeding",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

beforeAll(() => {
  Object.assign(window.HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
  // sonner's system-theme detection needs matchMedia, which jsdom lacks.
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
  }));
});

// 20 does in Breeding: 30 kg a day, 12 kg in the morning.
const LINE = {
  line_id: "BREEDING:MAINTENANCE_75_25:FEMALE",
  allocation_id: "BREEDING:MAINTENANCE_75_25",
  segment: "FEMALE",
  bucket: "BREEDING",
  recipe_code: "MAINTENANCE_75_25",
  recipe_name: "Maintenance 75:25",
  heads: 20,
  kg_per_head: 1.5,
  daily_kg: 30,
  shifts: [
    { shift: "MORNING", pct: 40, kg: 12, time: "6:30 AM" },
    { shift: "AFTERNOON", pct: 20, kg: 6, time: "1:30 PM" },
    { shift: "NIGHT", pct: 40, kg: 12, time: "7:30 PM" },
  ],
};

function entry(id: number, qty: number) {
  return {
    id,
    date: farmToday(),
    shift: "MORNING",
    bucket: "BREEDING",
    recipe_code: "MAINTENANCE_75_25",
    qty_kg: qty,
    created_at: "2026-11-27T01:00:00",
    created_by_id: TEST_USER.id,
    voided_at: null,
    void_reason: null,
    replaced_by_id: null,
  };
}

let dispenseCalls: number;
let voidCalls: number;
/** While true, the signal is down: every attempt fails, the client's own
 *  same-key network retry included. */
let dispenseDown: boolean;
let voidDown: boolean;

beforeEach(() => {
  dispenseCalls = 0;
  voidCalls = 0;
  dispenseDown = false;
  voidDown = false;
  server.use(
    http.get("/api/feeding/recipes", () =>
      HttpResponse.json({
        recipes: [
          { id: 1, code: "MAINTENANCE_75_25", name: "Maintenance 75:25", description: null, lines: [] },
        ],
        allocation: [],
        acidifier_caution_buckets: [],
      }),
    ),
    http.get("/api/feeding/records", () =>
      HttpResponse.json({ records: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.get("/api/feeding/plan", () =>
      HttpResponse.json({
        lines: [LINE],
        records: [entry(1, 144)],
        records_total: 1,
        records_limit: 200,
        dispensed_totals: [],
        ration_settings: [],
      }),
    ),
    http.post("/api/feeding/dispense", async ({ request }) => {
      dispenseCalls += 1;
      // The signal drops: fetch rejects with a TypeError.
      if (dispenseDown) return HttpResponse.error();
      const body = (await request.json()) as Record<string, unknown>;
      return HttpResponse.json({ ...entry(50, Number(body.qty_kg)) }, { status: 201 });
    }),
    http.post("/api/feeding/records/:id/void", () => {
      voidCalls += 1;
      if (voidDown) return HttpResponse.error();
      return HttpResponse.json({
        voided: { ...entry(1, 144), voided_at: "2026-11-27T02:00:00", void_reason: "Entered by mistake" },
        replacement: null,
        restored_kg: 144,
      });
    }),
  );
});

afterEach(() => {
  act(() => {
    toast.dismiss();
  });
  vi.useRealTimers();
});

function errorToasts(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[data-sonner-toast][data-type="error"]'));
}

async function renderPage() {
  renderWithProviders(
    <>
      <FeedingPage />
      <Toaster />
    </>,
  );
  await screen.findAllByText("Maintenance 75:25");
  await screen.findByTestId("entry-1");
}

describe("a feeding save's failure closes once the same save goes through (ui-bug-02-fu)", () => {
  it("leaves no error after a failed dispensing is saved on the retry and its confirmation times out", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    dispenseDown = true;
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await renderPage();

    await user.click(screen.getByRole("button", { name: "Record dispensing" }));
    const dialog = await screen.findByRole("dialog", { name: "Record dispensing" });
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "12");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    expect(errorToasts()[0]).toHaveTextContent("Something went wrong");

    // The signal is back: the retry, from the dialog still open with the
    // same entry.
    const failedCalls = dispenseCalls;
    dispenseDown = false;
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseCalls).toBe(failedCalls + 1));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    act(() => {
      vi.advanceTimersByTime(5_000);
    });
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
    expect(screen.queryByText("Something went wrong")).not.toBeInTheDocument();
  });

  it("closes an Undo's failure once that entry's Undo goes through", async () => {
    voidDown = true;
    const user = userEvent.setup();
    await renderPage();

    await user.click(screen.getByTestId("entry-undo-1"));
    const dialog = await screen.findByRole("dialog", { name: "Cancel this entry?" });
    await user.click(within(dialog).getByRole("button", { name: "Cancel entry" }));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));

    const failedCalls = voidCalls;
    voidDown = false;
    await user.click(within(dialog).getByRole("button", { name: "Cancel entry" }));
    await waitFor(() => expect(voidCalls).toBe(failedCalls + 1));
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
  });

  it("keeps an Undo's failure when a different save, a new dispensing, goes through", async () => {
    voidDown = true;
    const user = userEvent.setup();
    await renderPage();

    await user.click(screen.getByTestId("entry-undo-1"));
    const undo = await screen.findByRole("dialog", { name: "Cancel this entry?" });
    await user.click(within(undo).getByRole("button", { name: "Cancel entry" }));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    await user.click(within(undo).getByRole("button", { name: "Keep it" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: "Record dispensing" }));
    const dialog = await screen.findByRole("dialog", { name: "Record dispensing" });
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "6");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseCalls).toBe(1));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(errorToasts()).toHaveLength(1);
  });
});
