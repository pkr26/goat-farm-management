/**
 * ui-bug-04 (UI-018): a mistyped dispensing entry can be undone or corrected,
 * and the save toast says what was recorded.
 *
 * Before this fix 'Today's entries' had no action at all: 144 kg typed for
 * 14.4 marked the shift done for good, debited that much ready mix and stayed
 * in history, and the toast only said "Dispensing recorded.".
 *
 * - Undo: on each of my own entries dated today (the API's rule), with the
 *   reason prefilled "Entered by mistake" and editable.
 * - Correct: for feeding.rations holders (owner, farm manager), on any entry:
 *   the dispense fields prefilled; the entry is cancelled and replaced.
 * - Cancelled entries stay listed, struck through (data-voided) with the reason.
 * - The success toast names kg, ration, pen and shift.
 * - Soft guard (WCAG 2.2 SC 3.3.4, "checked"): more than 1.5 x what the plan
 *   still asks for that ration and shift today needs a confirmation.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { addDays, farmToday } from "@/lib/format";
import { toast } from "@/lib/toast";
import { permissionsHandler, server, TEST_USER } from "@/test/msw-server";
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

beforeAll(() => {
  Object.assign(window.HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
});

/** The seeded presets' feeding-relevant bundles (backend app/permissions.py). */
const FEEDER = ["dashboard.view", "feeding.view", "feeding.manage", "buckets.view", "tasks.view"];
const MANAGER = [...FEEDER, "animals.view", "feeding.rations"];

const ME = TEST_USER.id;
const SOMEONE_ELSE = ME + 41;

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

const RECIPES = {
  recipes: [
    { id: 1, code: "MAINTENANCE_75_25", name: "Maintenance 75:25", description: null, lines: [] },
  ],
  allocation: [],
  acidifier_caution_buckets: [],
};

type Entry = {
  id: number;
  date: string;
  shift: string;
  bucket: string;
  recipe_code: string | null;
  qty_kg: number;
  created_at: string;
  created_by_id: number | null;
  voided_at?: string | null;
  void_reason?: string | null;
  replaced_by_id?: number | null;
};

function entry(id: number, qty: number, overrides: Partial<Entry> = {}): Entry {
  return {
    id,
    date: farmToday(),
    shift: "MORNING",
    bucket: "BREEDING",
    recipe_code: "MAINTENANCE_75_25",
    qty_kg: qty,
    created_at: "2026-11-27T01:00:00",
    created_by_id: ME,
    voided_at: null,
    void_reason: null,
    replaced_by_id: null,
    ...overrides,
  };
}

function totals(entries: Entry[]) {
  const sums = new Map<string, number>();
  for (const row of entries) {
    if (row.voided_at) continue;
    const key = JSON.stringify([row.bucket, row.recipe_code, row.shift]);
    sums.set(key, (sums.get(key) ?? 0) + row.qty_kg);
  }
  return [...sums].map(([key, qty_kg]) => {
    const [bucket, recipe_code, shift] = JSON.parse(key) as [string, string, string];
    return { bucket, recipe_code, shift, qty_kg };
  });
}

function planHandler(entries: Entry[]) {
  return http.get("/api/feeding/plan", () =>
    HttpResponse.json({
      lines: [LINE],
      records: entries,
      records_total: entries.length,
      records_limit: 200,
      dispensed_totals: totals(entries),
      ration_settings: [],
    }),
  );
}

let voidCalls: { id: string; body: Record<string, unknown> }[];
let dispenseBodies: Record<string, unknown>[];

beforeEach(() => {
  voidCalls = [];
  dispenseBodies = [];
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  server.use(
    http.get("/api/feeding/recipes", () => HttpResponse.json(RECIPES)),
    http.get("/api/feeding/records", () =>
      HttpResponse.json({ records: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.post("/api/feeding/records/:id/void", async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      voidCalls.push({ id: String(params.id), body });
      const replacement = body.replacement as Record<string, unknown> | null | undefined;
      return HttpResponse.json({
        voided: entry(Number(params.id), 144, {
          voided_at: "2026-11-27T02:00:00",
          void_reason: String(body.reason),
          replaced_by_id: replacement ? 99 : null,
        }),
        replacement: replacement
          ? entry(99, Number(replacement.qty_kg), {
              bucket: String(replacement.bucket),
              shift: String(replacement.shift),
              recipe_code: String(replacement.recipe_code),
            })
          : null,
        restored_kg: 144,
      });
    }),
    http.post("/api/feeding/dispense", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      dispenseBodies.push(body);
      return HttpResponse.json(entry(50, Number(body.qty_kg)), { status: 201 });
    }),
  );
});

async function renderPage(perms: string[] | null, entries: Entry[]) {
  if (perms) server.use(permissionsHandler(perms));
  server.use(planHandler(entries));
  renderWithProviders(<FeedingPage />);
  await screen.findAllByText("Maintenance 75:25");
  for (const row of entries) await screen.findByTestId(`entry-${row.id}`);
}

describe("ui-bug-04: Undo and Correct on today's entries", () => {
  it("offers Undo only on my own entries dated today, and no Correct to the crew", async () => {
    const mine = entry(1, 144);
    const theirs = entry(2, 6, { created_by_id: SOMEONE_ELSE });
    const mineEarlier = entry(3, 4, { date: addDays(farmToday(), -1) });
    const legacy = entry(4, 2, { created_by_id: null });
    await renderPage(FEEDER, [mine, theirs, mineEarlier, legacy]);

    expect(screen.getByTestId("entry-undo-1")).toHaveTextContent("Undo");
    expect(screen.queryByTestId("entry-undo-2")).toBeNull();
    expect(screen.queryByTestId("entry-undo-3")).toBeNull();
    expect(screen.queryByTestId("entry-undo-4")).toBeNull();
    // feeding-fu-04: the button's name is "Correct: <the entry>".
    expect(screen.queryAllByRole("button", { name: /^Correct\b/ })).toHaveLength(0);
  });

  it("offers Correct on every entry to a feeding.rations holder", async () => {
    await renderPage(MANAGER, [
      entry(1, 144),
      entry(2, 6, { created_by_id: SOMEONE_ELSE }),
      entry(3, 4, { date: addDays(farmToday(), -1) }),
    ]);
    for (const id of [1, 2, 3]) {
      expect(screen.getByTestId(`entry-correct-${id}`)).toHaveTextContent("Correct");
    }
    expect(screen.getByTestId("entry-undo-1")).toBeInTheDocument();
    expect(screen.queryByTestId("entry-undo-2")).toBeNull();
  });

  it("gives a viewer without feeding.manage neither action", async () => {
    await renderPage(["feeding.view", "feeding.rations"], [entry(1, 144)]);
    expect(screen.queryByTestId("entry-undo-1")).toBeNull();
    expect(screen.queryByTestId("entry-correct-1")).toBeNull();
  });

  it("strikes a cancelled entry through, with its reason and no actions", async () => {
    await renderPage(MANAGER, [
      entry(1, 144, { voided_at: "2026-11-27T02:00:00", void_reason: "144 typed for 14.4" }),
      entry(2, 14.4),
    ]);
    const cancelled = screen.getByTestId("entry-1");
    expect(cancelled).toHaveAttribute("data-voided", "true");
    expect(within(cancelled).getByTestId("entry-voided-1")).toHaveTextContent(
      "Cancelled: 144 typed for 14.4",
    );
    expect(within(cancelled).queryAllByRole("button")).toHaveLength(0);
    expect(screen.getByTestId("entry-2")).toHaveAttribute("data-voided", "false");
  });

  it("undoes my entry with the prefilled reason and says how much went back to stock", async () => {
    const user = userEvent.setup();
    await renderPage(FEEDER, [entry(1, 144)]);

    await user.click(screen.getByTestId("entry-undo-1"));
    const dialog = await screen.findByRole("dialog", { name: "Cancel this entry?" });
    expect(within(dialog).getByTestId("undo-entry")).toHaveTextContent(
      "144.0 kg Maintenance 75:25 → Breeding, Morning",
    );
    expect(within(dialog).getByLabelText("Why?")).toHaveValue("Entered by mistake");
    await user.click(within(dialog).getByRole("button", { name: "Cancel entry" }));

    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0]).toEqual({ id: "1", body: { reason: "Entered by mistake" } });
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Entry cancelled; 144.0 kg returned to stock.", scoped("feeding:entry")),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("sends an edited reason and refuses a blank one", async () => {
    const user = userEvent.setup();
    await renderPage(FEEDER, [entry(1, 144)]);
    await user.click(screen.getByTestId("entry-undo-1"));
    const dialog = await screen.findByRole("dialog");
    const reason = within(dialog).getByLabelText("Why?");

    await user.clear(reason);
    await user.type(reason, "   ");
    await user.click(within(dialog).getByRole("button", { name: "Cancel entry" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Say why the entry is cancelled",
    );
    expect(voidCalls).toHaveLength(0);

    await user.clear(reason);
    await user.type(reason, "Wrong pen");
    await user.click(within(dialog).getByRole("button", { name: "Cancel entry" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0].body).toEqual({ reason: "Wrong pen" });
  });

  it("shows a refusal in the worker's words", async () => {
    server.use(
      http.post("/api/feeding/records/:id/void", () =>
        HttpResponse.json(
          {
            detail:
              "Only a manager can cancel another worker's feeding entry or one from an earlier day",
            code: "PERMISSION_DENIED",
          },
          { status: 403 },
        ),
      ),
    );
    const user = userEvent.setup();
    await renderPage(FEEDER, [entry(1, 144)]);
    await user.click(screen.getByTestId("entry-undo-1"));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Cancel entry" }));
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "Only a manager can cancel another worker's entry or one from an earlier day.",
        scoped("feeding:entry"),
      ),
    );
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("corrects an entry: the fields are prefilled and the replacement is sent with the reason", async () => {
    const user = userEvent.setup();
    await renderPage(MANAGER, [entry(1, 144, { created_by_id: SOMEONE_ELSE })]);

    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    expect(within(dialog).getByTestId("correct-original")).toHaveTextContent(
      "Recorded now: 144.0 kg Maintenance 75:25 → Breeding, Morning",
    );
    expect(within(dialog).getByLabelText("Why?")).toHaveValue("Entered by mistake");
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    expect(qty).toHaveValue(144);
    expect(within(dialog).getByLabelText("Date")).toHaveValue(farmToday());
    expect(within(dialog).getByLabelText("Date")).toHaveAttribute("readonly");

    await user.clear(qty);
    await user.type(qty, "14.4");
    // The typo itself is being cancelled, so 14.4 kg against a 12 kg morning
    // plan is within 1.5x: no over-plan question.
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));

    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0]).toEqual({
      id: "1",
      body: {
        reason: "Entered by mistake",
        replacement: {
          bucket: "BREEDING",
          shift: "MORNING",
          recipe_code: "MAINTENANCE_75_25",
          qty_kg: 14.4,
        },
      },
    });
    expect(dispenseBodies).toHaveLength(0);
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        "Entry cancelled; 144.0 kg returned to stock. Recorded 14.4 kg Maintenance 75:25 → Breeding, Morning",
        scoped("feeding:entry"),
      ),
    );
  });

  it("can only cancel when nothing else was fed", async () => {
    const user = userEvent.setup();
    await renderPage(MANAGER, [entry(1, 144, { created_by_id: SOMEONE_ELSE })]);
    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    await user.click(within(dialog).getByTestId("correct-only-cancel"));
    expect(within(dialog).queryByLabelText("Quantity (kg) *")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Cancel entry" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0].body).toEqual({ reason: "Entered by mistake" });
  });
});

describe("ui-bug-04: what the save toast says, and the over-plan check", () => {
  async function openDispense(entries: Entry[] = []) {
    const user = userEvent.setup();
    await renderPage(null, entries);
    await user.click(screen.getByRole("button", { name: "Record dispensing" }));
    const dialog = await screen.findByRole("dialog", { name: "Record dispensing" });
    return { user, dialog };
  }

  it("names the kg, ration, pen and shift recorded", async () => {
    const { user, dialog } = await openDispense();
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "12");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        "Recorded 12.0 kg Maintenance 75:25 → Breeding, Morning",
        scoped("feeding:dispense"),
      ),
    );
    expect(dispenseBodies).toHaveLength(1);
  });

  it("asks before recording more than 1.5x the shift's plan, and records on Yes", async () => {
    const { user, dialog } = await openDispense();
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "144");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));

    const warning = await within(dialog).findByTestId("dispense-over-plan");
    expect(warning).toHaveTextContent("Only 12.0 kg of this shift's plan is left. Record 144.0 kg?");
    expect(dispenseBodies).toHaveLength(0);

    await user.click(within(dialog).getByRole("button", { name: "Yes, record 144.0 kg" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0].qty_kg).toBe(144);
  });

  it("records 1.5x the plan without asking", async () => {
    const { user, dialog } = await openDispense();
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "18");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(within(dialog).queryByTestId("dispense-over-plan")).toBeNull();
  });

  it("measures against what is still to feed, and drops the question when the amount changes", async () => {
    // 10 of the 12 morning kg already recorded: 2 kg remain, so 4 kg asks.
    const { user, dialog } = await openDispense([entry(1, 10)]);
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    await user.type(qty, "4");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    expect(await within(dialog).findByTestId("dispense-over-plan")).toHaveTextContent(
      "Only 2.0 kg of this shift's plan is left. Record 4.0 kg?",
    );
    await user.clear(qty);
    await user.type(qty, "2");
    expect(within(dialog).queryByTestId("dispense-over-plan")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0].qty_kg).toBe(2);
  });

  it("does not check a backdated entry against today's plan", async () => {
    const { user, dialog } = await openDispense();
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "144");
    const date = within(dialog).getByLabelText("Date");
    await user.clear(date);
    await user.type(date, addDays(farmToday(), -1));
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
  });
});
