/**
 * ui-bug-02-fu (D1) on the feeding page, independent checks with the real
 * toaster.
 *
 * A failed save's toast closes once the SAME save goes through, and only
 * then. A morning feed that never saved must stay reported when the feeder
 * goes on to record the afternoon feed of the same pen, or the morning
 * record is silently missing from the stock and the ration history. A retry
 * that fixes the amount of the same feed is the same save. A Correct that
 * failed is settled by the same entry's "only cancel it".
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

// 20 does in Breeding: 30 kg a day, 12 kg in the morning, 6 kg in the afternoon.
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

function entry(id: number, qty: number, shift = "MORNING") {
  return {
    id,
    date: farmToday(),
    shift,
    bucket: "BREEDING",
    recipe_code: "MAINTENANCE_75_25",
    qty_kg: qty,
    created_at: "2026-12-06T01:00:00",
    created_by_id: TEST_USER.id,
    voided_at: null,
    void_reason: null,
    replaced_by_id: null,
  };
}

let dispenseBodies: Record<string, unknown>[];
let voidBodies: Record<string, unknown>[];
/** While true, the signal is down and every attempt fails. */
let dispenseDown: boolean;
let voidDown: boolean;

beforeEach(() => {
  dispenseBodies = [];
  voidBodies = [];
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
        records: [entry(1, 10)],
        records_total: 1,
        records_limit: 200,
        dispensed_totals: [],
        ration_settings: [],
      }),
    ),
    http.post("/api/feeding/dispense", async ({ request }) => {
      if (dispenseDown) return HttpResponse.error();
      const body = (await request.json()) as Record<string, unknown>;
      dispenseBodies.push(body);
      return HttpResponse.json(
        { ...entry(50, Number(body.qty_kg), String(body.shift)) },
        { status: 201 },
      );
    }),
    http.post("/api/feeding/records/:id/void", async ({ request }) => {
      if (voidDown) return HttpResponse.error();
      const body = (await request.json()) as Record<string, unknown>;
      voidBodies.push(body);
      return HttpResponse.json({
        voided: { ...entry(1, 10), voided_at: "2026-12-06T02:00:00", void_reason: "Entered by mistake" },
        replacement: null,
        restored_kg: 10,
      });
    }),
  );
});

afterEach(async () => {
  act(() => {
    toast.dismiss();
  });
  await new Promise((resolve) => setTimeout(resolve, 400));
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

describe("only the same feeding save settles its failure (ui-bug-02-fu independent)", () => {
  it("keeps the morning feed's failure when the afternoon feed of the same pen saves", async () => {
    dispenseDown = true;
    const user = userEvent.setup();
    await renderPage();

    await user.click(screen.getByRole("button", { name: "Record dispensing" }));
    const dialog = await screen.findByRole("dialog", { name: "Record dispensing" });
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "12");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    expect(dispenseBodies).toHaveLength(0);

    // The signal is back; the feeder moves on to the afternoon feed.
    dispenseDown = false;
    await user.click(within(dialog).getAllByRole("combobox")[1]);
    await user.click(await screen.findByRole("option", { name: "Afternoon" }));
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    await user.clear(qty);
    await user.type(qty, "6");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0]).toMatchObject({ shift: "AFTERNOON", bucket: "BREEDING" });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // The morning feed was never recorded: its failure is still on screen.
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(errorToasts()).toHaveLength(1);
    expect(errorToasts()[0]).toHaveTextContent("Something went wrong");
  });

  it("closes the failure when the retry saves the same feed with a fixed amount", async () => {
    dispenseDown = true;
    const user = userEvent.setup();
    await renderPage();

    await user.click(screen.getByRole("button", { name: "Record dispensing" }));
    const dialog = await screen.findByRole("dialog", { name: "Record dispensing" });
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "12");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));

    dispenseDown = false;
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    await user.clear(qty);
    await user.type(qty, "11.5");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0]).toMatchObject({ shift: "MORNING", bucket: "BREEDING", qty_kg: 11.5 });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
  });

  it("closes a failed correction once the same entry is cancelled with 'only cancel it'", async () => {
    voidDown = true;
    const user = userEvent.setup();
    await renderPage();

    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    await user.clear(qty);
    await user.type(qty, "8");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    expect(voidBodies).toHaveLength(0);

    voidDown = false;
    await user.click(within(dialog).getByTestId("correct-only-cancel"));
    await user.click(within(dialog).getByRole("button", { name: "Cancel entry" }));
    await waitFor(() => expect(voidBodies).toHaveLength(1));
    expect(voidBodies[0]).not.toHaveProperty("replacement");
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
  });

  it("keeps entry 1's failed Undo when a different entry's Undo goes through", async () => {
    voidDown = true;
    server.use(
      http.get("/api/feeding/plan", () =>
        HttpResponse.json({
          lines: [LINE],
          records: [entry(1, 10), entry(2, 5, "AFTERNOON")],
          records_total: 2,
          records_limit: 200,
          dispensed_totals: [],
          ration_settings: [],
        }),
      ),
    );
    const user = userEvent.setup();
    await renderPage();
    await screen.findByTestId("entry-2");

    await user.click(screen.getByTestId("entry-undo-1"));
    const first = await screen.findByRole("dialog", { name: "Cancel this entry?" });
    await user.click(within(first).getByRole("button", { name: "Cancel entry" }));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    await user.click(within(first).getByRole("button", { name: "Keep it" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    voidDown = false;
    await user.click(screen.getByTestId("entry-undo-2"));
    const second = await screen.findByRole("dialog", { name: "Cancel this entry?" });
    await user.click(within(second).getByRole("button", { name: "Cancel entry" }));
    await waitFor(() => expect(voidBodies).toHaveLength(1));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(errorToasts()).toHaveLength(1);
  });
});

/** A bucket line the ration editor can fix (feeding-02's shape). */
function editableLine(bucket: string, recipeCode: string, recipeName: string, heads: number, kg: number) {
  const daily = heads * kg;
  return {
    line_id: `${bucket}:${recipeCode}:FEMALE`,
    allocation_id: `${bucket}:${recipeCode}`,
    segment: "FEMALE",
    bucket,
    recipe_code: recipeCode,
    recipe_name: recipeName,
    heads,
    kg_per_head: kg,
    daily_kg: daily,
    shifts: [
      { shift: "MORNING", pct: 40, kg: daily * 0.4, time: "6:30 AM" },
      { shift: "AFTERNOON", pct: 20, kg: daily * 0.2, time: "1:30 PM" },
      { shift: "NIGHT", pct: 40, kg: daily * 0.4, time: "7:30 PM" },
    ],
    creep_band: null,
    basis: "flat",
    mean_weight_kg: null,
    note: null,
    dm_kg_per_head: null,
    recipe_dm_pct: 60.15,
    dmi_target_kg_per_head: null,
    weaning_overdue: false,
    editable: true,
    setting_source: "default",
    setting_kg_per_head: null,
    setting_updated_at: null,
    automatic_kg_per_head: kg,
    supplement_kg: null,
    archived_setting_kg_per_head: null,
    archived_setting_at: null,
  };
}

describe("ration settings: only the same pen's save settles its failure (ui-bug-02-fu independent, round 3)", () => {
  /** Buckets whose ration save cannot reach the server. */
  let unreachable: Set<string>;
  let settingsBodies: Record<string, unknown>[];

  beforeEach(() => {
    unreachable = new Set();
    settingsBodies = [];
    server.use(
      http.get("/api/feeding/plan", () =>
        HttpResponse.json({
          lines: [
            editableLine("BREEDING", "MAINTENANCE_75_25", "Maintenance 75:25", 20, 1.5),
            editableLine("RECOVERY", "LACTATING_60_40", "Lactating 60:40", 4, 1.95),
          ],
          records: [],
          records_total: 0,
          records_limit: 200,
          dispensed_totals: [],
          ration_settings: [],
        }),
      ),
      http.post("/api/feeding/settings", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        if (unreachable.has(String(body.bucket))) return HttpResponse.error();
        settingsBodies.push(body);
        return new HttpResponse(null, { status: 204 });
      }),
    );
  });

  async function renderRations() {
    renderWithProviders(
      <>
        <FeedingPage />
        <Toaster />
      </>,
    );
    await screen.findAllByText("Lactating 60:40");
  }

  async function fixRation(user: ReturnType<typeof userEvent.setup>, bucketLabel: string, kg: string) {
    await user.click(screen.getByRole("button", { name: `Daily ration — ${bucketLabel}` }));
    const dialog = await screen.findByRole("dialog");
    const input = within(dialog).getByLabelText(/kg per head per day/);
    await user.clear(input);
    await user.type(input, kg);
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    return dialog;
  }

  it("keeps Recovery's failed ration when Breeding's ration saves, and closes it once Recovery's saves", async () => {
    unreachable.add("RECOVERY");
    const user = userEvent.setup();
    await renderRations();

    await fixRation(user, "Recovery", "2.2");
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    expect(settingsBodies).toEqual([]);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // Another pen's ration saves: the lactating does' amount is still the old one.
    await fixRation(user, "Breeding", "1.6");
    await waitFor(() =>
      expect(settingsBodies).toEqual([{ bucket: "BREEDING", daily_kg_per_head: 1.6 }]),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(errorToasts()).toHaveLength(1);

    // Recovery's ration saves on the retry: its failure closes.
    unreachable.delete("RECOVERY");
    await fixRation(user, "Recovery", "2.2");
    await waitFor(() => expect(settingsBodies).toHaveLength(2));
    expect(settingsBodies[1]).toEqual({ bucket: "RECOVERY", daily_kg_per_head: 2.2 });
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
  });
});
