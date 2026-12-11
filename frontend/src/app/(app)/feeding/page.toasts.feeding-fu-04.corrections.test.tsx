/**
 * feeding-fu-04 (P-23, with the REAL toaster): a correction whose answer was
 * lost says it may not have been saved, and the same correction saved on the
 * next press closes that error (its scope is the entry's), as the app mounts
 * the toaster (components/providers.tsx).
 *
 * The clock is pinned (Date only; timers stay real).
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { ToastScopeFence } from "@/components/toast-scope-fence";
import { Toaster } from "@/components/ui/sonner";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { permissionsHandler, server, TEST_USER } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import FeedingPage from "./page";
import { readsAsNewEntry } from "./save-messages";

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

/** 09:00 at the farm (Asia/Kolkata) on 8 Dec 2026. */
const NOW = new Date("2026-12-08T03:30:00Z");
const TODAY = "2026-12-08";
const MANAGER = [
  "dashboard.view",
  "feeding.view",
  "feeding.manage",
  "buckets.view",
  "tasks.view",
  "animals.view",
  "feeding.rations",
];

const LINE = {
  line_id: "BREEDING:MAINTENANCE_75_25:FEMALE",
  allocation_id: "BREEDING:MAINTENANCE_75_25",
  segment: "FEMALE",
  bucket: "BREEDING",
  recipe_code: "MAINTENANCE_75_25",
  recipe_name: "Maintenance 75:25",
  heads: 20,
  kg_per_head: 2.5,
  daily_kg: 50,
  shifts: [
    { shift: "MORNING", pct: 40, kg: 20, time: "6:30 AM" },
    { shift: "AFTERNOON", pct: 20, kg: 10, time: "1:30 PM" },
    { shift: "NIGHT", pct: 40, kg: 20, time: "7:30 PM" },
  ],
};

function entry(id: number, qty: number, voided = false) {
  return {
    id,
    date: TODAY,
    shift: "MORNING",
    bucket: "BREEDING",
    recipe_code: "MAINTENANCE_75_25",
    qty_kg: qty,
    created_at: "2026-12-08T02:00:00",
    created_by_id: TEST_USER.id,
    voided_at: voided ? "2026-12-08T03:40:00" : null,
    void_reason: voided ? "Entered by mistake" : null,
    replaced_by_id: null,
  };
}

const MINE = "3.0 kg Maintenance 75:25 → Breeding, Morning";
const MAYBE_DIALOG = `The correction may not have been saved: ${MINE}. Press Save correction again: if it was saved, it is not saved twice.`;

let voidKeys: (string | null)[];

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOW });
  voidKeys = [];
  server.use(
    permissionsHandler(MANAGER),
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
        records: [entry(1, 3)],
        records_total: 1,
        records_limit: 200,
        dispensed_totals: [
          { bucket: "BREEDING", recipe_code: "MAINTENANCE_75_25", shift: "MORNING", qty_kg: 3 },
        ],
        ration_settings: [],
      }),
    ),
    http.post("/api/feeding/records/:id/void", async ({ request }) => {
      voidKeys.push(request.headers.get("Idempotency-Key"));
      await request.json();
      if (voidKeys.length === 1) {
        return HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 });
      }
      return HttpResponse.json({
        voided: entry(1, 3, true),
        replacement: entry(99, 8),
        restored_kg: 3,
      });
    }),
  );
});

afterEach(async () => {
  act(() => {
    toast.dismiss();
  });
  vi.useRealTimers();
  await new Promise((resolve) => setTimeout(resolve, 400));
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

function errorToasts(): HTMLElement[] {
  return Array.from(
    document.querySelectorAll<HTMLElement>('[data-sonner-toast][data-type="error"]'),
  ).filter((item) => item.getAttribute("data-removed") !== "true");
}

describe("feeding-fu-04 P-23: a correction's unknown answer, on the real toaster", () => {
  it("says it may not have been saved, then closes once the same correction saves", async () => {
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
        <Toaster />
        <ToastScopeFence />
      </LanguageProvider>,
    );
    await screen.findAllByText("Maintenance 75:25");
    const user = userEvent.setup();
    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    await user.clear(qty);
    await user.type(qty, "8");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));

    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    const [shown] = errorToasts();
    expect(shown).toHaveTextContent(MAYBE_DIALOG);
    expect(readsAsNewEntry(shown.textContent ?? "")).toBe(false);
    expect(within(shown).getByRole("button", { name: /close/i })).toBeInTheDocument();

    // Press Save correction again, unchanged: the same key, and it saves.
    await waitFor(() =>
      expect(within(dialog).getByRole("button", { name: "Save correction" })).toBeEnabled(),
    );
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(voidKeys).toHaveLength(2));
    expect(voidKeys[1]).toBe(voidKeys[0]);
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });
});
