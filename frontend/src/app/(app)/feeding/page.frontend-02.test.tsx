/**
 * frontend-02 (UI-017): a dispense refused for short ready-mixed stock shows
 * the translated sentence in the dispense dialog, with a way to mix more.
 *
 * The 400 used to toast the raw backend line ("MAINTENANCE_75_25: need
 * 14.000 kg ready feed, have 3.000 kg") with the recipe code, in English on a
 * Telugu crew's screen, and the toast vanished. The refusal now carries
 * FEED_SHORTAGE {recipe_code, needed_kg, available_kg}: the dialog names the
 * mix by its catalog name and both amounts, and links to Feed stock where the
 * mix is made (WCAG 2.2 SC 3.3.1, 3.3.3).
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { formatPersistedKg } from "@/lib/persisted-numbers";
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

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Object.assign(window.HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
});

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

const ENTRY = {
  id: 1,
  date: farmToday(),
  shift: "MORNING",
  bucket: "BREEDING",
  recipe_code: "MAINTENANCE_75_25",
  qty_kg: 10,
  created_at: "2026-11-27T01:00:00",
  created_by_id: TEST_USER.id,
  voided_at: null,
  void_reason: null,
  replaced_by_id: null,
};

function shortage(needed: number, available: number) {
  return HttpResponse.json(
    {
      detail: `MAINTENANCE_75_25: need ${needed.toFixed(3)} kg ready feed, have ${available.toFixed(3)} kg`,
      reason: "FEED_SHORTAGE",
      params: { recipe_code: "MAINTENANCE_75_25", needed_kg: needed, available_kg: available },
    },
    { status: 400 },
  );
}

beforeEach(() => {
  vi.clearAllMocks();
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
        records: [ENTRY],
        records_total: 1,
        records_limit: 200,
        dispensed_totals: [],
        ration_settings: [],
      }),
    ),
    http.post("/api/feeding/dispense", () => shortage(14, 3)),
    http.post("/api/feeding/records/:id/void", () => shortage(15, 13)),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function renderIn(language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <FeedingPage />
    </LanguageProvider>,
  );
  await screen.findAllByText("Maintenance 75:25");
  await screen.findByTestId("entry-1");
  return user;
}

describe.each(["en", "te"] as const)("a dispense beyond the ready mix (%s)", (language) => {
  it("shows the shortage in the dialog with the mix name, both kg and a Mix feed link", async () => {
    const user = await renderIn(language);
    await user.click(
      screen.getByRole("button", { name: translate(language, "feeding.recordDispensing") }),
    );
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(translate(language, "feeding.dispense.qtyLabel")), "14");
    await user.click(within(dialog).getByRole("button", { name: translate(language, "feeding.record") }));

    const alert = await within(dialog).findByTestId("dispense-shortage");
    expect(alert).toHaveAttribute("role", "alert");
    expect(alert).toHaveTextContent(
      translate(language, "serverErrors.feedShortage", {
        mix: "Maintenance 75:25",
        available: formatPersistedKg(3),
        needed: formatPersistedKg(14),
      }),
    );
    expect(alert).not.toHaveTextContent(/MAINTENANCE_75_25|ready feed/);
    const link = within(alert).getByRole("link", {
      name: translate(language, "feeding.dispense.mixFeed"),
    });
    expect(link).toHaveAttribute("href", "/feeding/inventory");
    expect(toast.error).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });
});

describe("the shortage in the dispense dialog", () => {
  it("shows on a correction too, and is gone when the dialog opens again", async () => {
    const user = await renderIn("en");
    await user.click(screen.getByTestId("entry-correct-1"));
    let dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    await user.clear(qty);
    // Within 1.5x the morning plan (12 kg), so no over-plan check first.
    await user.type(qty, "15");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));

    const alert = await within(dialog).findByTestId("dispense-shortage");
    expect(alert).toHaveTextContent(
      translate("en", "serverErrors.feedShortage", {
        mix: "Maintenance 75:25",
        available: formatPersistedKg(13),
        needed: formatPersistedKg(15),
      }),
    );
    expect(toast.error).not.toHaveBeenCalled();

    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await user.click(screen.getByRole("button", { name: "Record dispensing" }));
    dialog = await screen.findByRole("dialog", { name: "Record dispensing" });
    expect(within(dialog).queryByTestId("dispense-shortage")).not.toBeInTheDocument();
  });
});
