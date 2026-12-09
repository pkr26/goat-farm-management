/**
 * REGRESSION — the kg/head confirmation echoed the raw typed value while the
 * API quantises feed quantities to 0.001 kg with ROUND_HALF_UP, so the toast
 * reported a ration that was never stored. (feeding-02: the editor is the
 * bucket card's "Daily ration" action and the toast names the bucket, the
 * stored amount and its heads.)
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "@/lib/toast";

import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { scoped } from "@/test/toast-scope";

import FeedingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/feeding",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const LINE_BREEDING = {
  bucket: "BREEDING",
  recipe_code: "LACTATING_60_40",
  recipe_name: "Lactating 60/40",
  heads: 20,
  kg_per_head: 1,
  daily_kg: 20,
  shifts: [
    { shift: "MORNING", pct: 40, kg: 8, time: "6:30 AM" },
    { shift: "AFTERNOON", pct: 20, kg: 4, time: "1:30 PM" },
    { shift: "NIGHT", pct: 40, kg: 8, time: "7:30 PM" },
  ],
};

describe("FeedingPage kg/head confirmation", () => {
  let savedKg: number | null;

  beforeEach(() => {
    vi.mocked(toast.success).mockClear();
    savedKg = null;
    server.use(
      // ui-bug-03: the Daily ration dialog is the ration setter's
      // (feeding.rations), not the crew's feeding.manage.
      permissionsHandler(["feeding.view", "feeding.manage", "feeding.rations"]),
      http.get("/api/feeding/plan", () =>
        HttpResponse.json({
          lines: [LINE_BREEDING],
          records: [],
          records_total: 0,
          records_limit: 200,
          dispensed_totals: [],
        }),
      ),
      http.get("/api/feeding/records", () =>
        HttpResponse.json({ records: [], total: 0, limit: 50, offset: 0 }),
      ),
      http.get("/api/feeding/recipes", () =>
        HttpResponse.json({ recipes: [], allocation: [] }),
      ),
      // The endpoint answers 204, so the confirmation can only be truthful by
      // applying the server's own rounding to the typed value.
      http.post("/api/feeding/settings", async ({ request }) => {
        const body = (await request.json()) as { daily_kg_per_head: number };
        savedKg = body.daily_kg_per_head;
        return new HttpResponse(null, { status: 204 });
      }),
    );
  });

  async function saveRation(typed: string) {
    const user = userEvent.setup();
    renderWithProviders(<FeedingPage />);
    await screen.findByText("Lactating 60/40");

    await user.click(screen.getByRole("button", { name: "Daily ration — Breeding" }));
    const dialog = await screen.findByRole("dialog");
    const input = within(dialog).getByLabelText(/kg per head per day/);
    await user.clear(input);
    await user.type(input, typed);
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(savedKg).not.toBeNull());
  }

  it("reports the quantised ration, not the raw keystrokes", async () => {
    await saveRation("1.2345");
    expect(savedKg).toBe(1.2345);
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Saved: Breeding is fixed at 1.235 kg/head (20 head).", scoped("feeding:ration")),
    );
  });

  it("rounds half up exactly as the server does, not as the binary double does", async () => {
    // (1.0005).toFixed(3) is "1.000" — the double sits just below the tie —
    // while Decimal("1.0005") rounds half up to 1.001.
    await saveRation("1.0005");
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Saved: Breeding is fixed at 1.001 kg/head (20 head).", scoped("feeding:ration")),
    );
  });

  it("rounds down when the first discarded digit is below five", async () => {
    await saveRation("1.2344");
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Saved: Breeding is fixed at 1.234 kg/head (20 head).", scoped("feeding:ration")),
    );
  });

  it("leaves a value already at storage precision untouched", async () => {
    await saveRation("1.8");
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Saved: Breeding is fixed at 1.8 kg/head (20 head).", scoped("feeding:ration")),
    );
  });
});
