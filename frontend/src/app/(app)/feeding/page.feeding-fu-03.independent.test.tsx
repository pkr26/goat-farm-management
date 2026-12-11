/**
 * feeding-fu-03, independent verification (written by the tester, not the
 * implementer): Correct on the Dispensing history.
 *
 * Aimed at what page.feeding-fu-03.test.tsx does not pin:
 * - the spec's scenario end to end against a ledger that keeps ready-mix
 *   stock: the night feeder's 144 kg typo leaves too little mix, the next
 *   morning's dispense is refused, the manager corrects the typo from the
 *   history, the stock comes back and the same dispense then goes through;
 * - the owner (every right) gets the action too;
 * - a history row dated TODAY keeps today's over-plan question, exactly like
 *   Today's own Correct (only other dates skip it);
 * - an entry backdated weeks ago is corrected on its own date;
 * - an ammonium-chloride ration in a doe pen still needs the tick;
 * - the dry-roughage ration and a legacy entry with no ration;
 * - the reason is still required;
 * - a refusal (403) and an entry cancelled elsewhere (409) from the history;
 * - Today's Undo in flight disables the history's Correct;
 * - a closed history correction never turns the next "Record dispensing"
 *   into a cancel of the old entry;
 * - a whole correction in Telugu.
 *
 * The clock is pinned (only Date is faked) to 06:30 IST on 5 Dec 2026.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { addDays, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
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

/** 06:30 IST on 5 Dec 2026: the morning after the feeder's typo. */
const PINNED_NOW = new Date("2026-12-05T01:00:00Z");
const TODAY = "2026-12-05";
const YESTERDAY = "2026-12-04";
const WEEKS_AGO = addDays(TODAY, -40);

/** The seeded presets' feeding-relevant bundles (backend app/permissions.py). */
const FEEDER = ["dashboard.view", "feeding.view", "feeding.manage", "buckets.view", "tasks.view"];
const MANAGER = [...FEEDER, "animals.view", "feeding.rations"];

const ME = TEST_USER.id;
const THE_FEEDER = ME + 12;

const MIX = "MAINTENANCE_75_25";
const ACIDIFIER = "FATTENING_50_50";
const DRY_ROUGHAGE = "DRY_ROUGHAGE_ONLY";

// 20 does in Breeding: 12 kg morning, 6 kg afternoon, 12 kg night.
const LINE = {
  line_id: `BREEDING:${MIX}:FEMALE`,
  allocation_id: `BREEDING:${MIX}`,
  segment: "FEMALE",
  bucket: "BREEDING",
  recipe_code: MIX,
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
    { id: 1, code: MIX, name: "Maintenance 75:25", description: null, lines: [] },
    {
      id: 2,
      code: ACIDIFIER,
      name: "Fattening 50:50",
      description: null,
      lines: [],
      urinary_acidifier: true,
    },
  ],
  allocation: [],
  acidifier_caution_buckets: ["BREEDING", "PREGNANCY_LATE"],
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
  voided_at: string | null;
  void_reason: string | null;
  replaced_by_id: number | null;
};

function entry(id: number, qty: number, overrides: Partial<Entry> = {}): Entry {
  return {
    id,
    date: YESTERDAY,
    shift: "NIGHT",
    bucket: "BREEDING",
    recipe_code: MIX,
    qty_kg: qty,
    // 21:00 IST yesterday.
    created_at: `${YESTERDAY}T15:30:00Z`,
    created_by_id: THE_FEEDER,
    voided_at: null,
    void_reason: null,
    replaced_by_id: null,
    ...overrides,
  };
}

/** Grams, so the stock arithmetic stays exact. */
const g = (kg: number) => Math.round(kg * 1000);

let ledger: Entry[];
let nextId: number;
/** Ready-mix balance in grams by recipe code (the server's FeedFinishedStock). */
let readyStock: Map<string, number>;
let voidCalls: { id: string; body: Record<string, unknown> }[];
let dispenseBodies: Record<string, unknown>[];
let historyRequests: number;
/** When set, the void request waits for it. */
let voidGate: Promise<void> | null;
/** When set, the void request answers with it instead. */
let voidRefusal: (() => Response) | null;

function shortage(code: string, needKg: number): Response | null {
  const have = readyStock.get(code) ?? 0;
  if (code === DRY_ROUGHAGE || g(needKg) <= have) return null;
  return HttpResponse.json(
    {
      detail: `${code}: need ${needKg.toFixed(3)} kg ready feed, have ${(have / 1000).toFixed(3)} kg`,
    },
    { status: 400 },
  );
}

function debit(code: string, kg: number) {
  if (code === DRY_ROUGHAGE) return;
  readyStock.set(code, (readyStock.get(code) ?? 0) - g(kg));
}

function totals(rows: Entry[]) {
  const sums = new Map<string, number>();
  for (const row of rows) {
    if (row.voided_at) continue;
    const key = JSON.stringify([row.bucket, row.recipe_code, row.shift]);
    sums.set(key, (sums.get(key) ?? 0) + row.qty_kg);
  }
  return [...sums].map(([key, qty_kg]) => {
    const [bucket, recipe_code, shift] = JSON.parse(key) as [string, string, string];
    return { bucket, recipe_code, shift, qty_kg };
  });
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(PINNED_NOW);
  ledger = [];
  nextId = 500;
  readyStock = new Map([[MIX, g(200)]]);
  voidCalls = [];
  dispenseBodies = [];
  historyRequests = 0;
  voidGate = null;
  voidRefusal = null;
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  server.use(
    http.get("/api/feeding/recipes", () => HttpResponse.json(RECIPES)),
    // GET /api/feeding/plan lists only the entries dated the farm's today.
    http.get("/api/feeding/plan", () => {
      const today = ledger.filter((row) => row.date === TODAY);
      return HttpResponse.json({
        lines: [LINE],
        records: today.map((row) => ({ ...row })),
        records_total: today.length,
        records_limit: 200,
        dispensed_totals: totals(today),
        ration_settings: [],
      });
    }),
    http.get("/api/feeding/records", () => {
      historyRequests += 1;
      const rows = [...ledger].sort((a, b) => (a.date === b.date ? b.id - a.id : a.date < b.date ? 1 : -1));
      return HttpResponse.json({
        records: rows.map((row) => ({ ...row })),
        total: rows.length,
        limit: 50,
        offset: 0,
      });
    }),
    http.post("/api/feeding/records/:id/void", async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      voidCalls.push({ id: String(params.id), body });
      if (voidGate) await voidGate;
      if (voidRefusal) return voidRefusal();
      const target = ledger.find((row) => row.id === Number(params.id));
      if (!target) return HttpResponse.json({ detail: "Feeding record not found" }, { status: 404 });
      if (target.voided_at) {
        return HttpResponse.json(
          { detail: "This feeding entry was already cancelled", code: "LIFECYCLE_CONFLICT" },
          { status: 409 },
        );
      }
      // One transaction: the stock comes back, then the replacement debits.
      const code = target.recipe_code ?? "";
      const restoredGrams = code === DRY_ROUGHAGE ? 0 : g(target.qty_kg);
      if (code && code !== DRY_ROUGHAGE) readyStock.set(code, (readyStock.get(code) ?? 0) + restoredGrams);
      const replacement = body.replacement as Record<string, unknown> | undefined;
      let added: Entry | null = null;
      if (replacement) {
        const refused = shortage(String(replacement.recipe_code), Number(replacement.qty_kg));
        if (refused) {
          if (code && code !== DRY_ROUGHAGE) readyStock.set(code, (readyStock.get(code) ?? 0) - restoredGrams);
          return refused;
        }
        debit(String(replacement.recipe_code), Number(replacement.qty_kg));
        added = entry(nextId++, Number(replacement.qty_kg), {
          date: target.date,
          bucket: String(replacement.bucket),
          shift: String(replacement.shift),
          recipe_code: String(replacement.recipe_code),
          created_at: PINNED_NOW.toISOString(),
          created_by_id: ME,
        });
        ledger.push(added);
      }
      target.voided_at = PINNED_NOW.toISOString();
      target.void_reason = String(body.reason);
      target.replaced_by_id = added ? added.id : null;
      return HttpResponse.json({
        voided: { ...target },
        replacement: added,
        restored_kg: target.qty_kg,
      });
    }),
    http.post("/api/feeding/dispense", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      dispenseBodies.push(body);
      const refused = shortage(String(body.recipe_code), Number(body.qty_kg));
      if (refused) return refused;
      debit(String(body.recipe_code), Number(body.qty_kg));
      const added = entry(nextId++, Number(body.qty_kg), {
        date: String(body.date ?? TODAY),
        bucket: String(body.bucket),
        shift: String(body.shift),
        recipe_code: String(body.recipe_code),
        created_at: PINNED_NOW.toISOString(),
        created_by_id: ME,
      });
      ledger.push(added);
      return HttpResponse.json(added, { status: 201 });
    }),
  );
});

afterEach(() => {
  vi.useRealTimers();
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

/** The Dispensing history card. */
function historySection(): HTMLElement {
  const from = document.getElementById("feeding-history-from");
  expect(from).not.toBeNull();
  return from!.closest("[data-slot='card']") as HTMLElement;
}

/** The history's md table (the cards are not a table). Found by tag, not
 *  role: an open dialog hides the page from the accessibility tree. */
function historyTable(): HTMLElement {
  const table = historySection().querySelector("table");
  expect(table).not.toBeNull();
  return table as HTMLElement;
}

/** The history's Correct for one entry on the md table row. */
function tableCorrect(id: number): HTMLElement {
  return within(historyTable()).getByTestId(`history-correct-${id}`);
}

/** The history's Correct for one entry on the below-md card. */
function cardCorrect(id: number): HTMLElement {
  const outside = within(historySection())
    .getAllByTestId(`history-correct-${id}`)
    .filter((button) => button.closest("table") === null);
  expect(outside).toHaveLength(1);
  return outside[0]!;
}

async function renderPage(perms: string[] | null, rows: Entry[], telugu = false) {
  if (perms) server.use(permissionsHandler(perms));
  ledger = rows;
  if (telugu) localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  renderWithProviders(
    <LanguageProvider>
      <FeedingPage />
    </LanguageProvider>,
  );
  await screen.findAllByText("Maintenance 75:25");
  await waitFor(() => expect(historySection().querySelector("table")).not.toBeNull());
}

async function openHistoryCorrect(user: ReturnType<typeof userEvent.setup>, id: number, title = "Correct entry") {
  await user.click(tableCorrect(id));
  return screen.findByRole("dialog", { name: title });
}

describe("feeding-fu-03 (independent): the 21:00 typo, end to end", () => {
  it("frees the ready mix the typo held, so the next morning's feed is recorded", async () => {
    // The night feeder typed 144 kg for 14.4 at 21:00 yesterday: 200 - 144
    // leaves 56 kg of ready mix, 129.6 kg short of what is really there.
    readyStock.set(MIX, g(200 - 144));
    const user = userEvent.setup();
    await renderPage(MANAGER, [entry(31, 144)]);

    // The typo is dated yesterday, so Today's entries never list it.
    expect(screen.queryByTestId("entry-31")).toBeNull();
    expect(screen.queryByTestId("entry-correct-31")).toBeNull();

    // This morning's 60 kg for the pen is refused: only 56 kg of mix shows.
    await user.click(screen.getByRole("button", { name: "Record dispensing" }));
    let dialog = await screen.findByRole("dialog", { name: "Record dispensing" });
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "60");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    // 60 kg is over 1.5 x the 12 kg morning plan: confirm it.
    await user.click(await within(dialog).findByTestId("dispense-over-plan-confirm"));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    expect(toast.success).not.toHaveBeenCalled();
    expect(readyStock.get(MIX)).toBe(g(56));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(dialog).not.toBeInTheDocument());

    // The manager finds the typo in the history and corrects it.
    dialog = await openHistoryCorrect(user, 31);
    expect(within(dialog).getByLabelText("Date")).toHaveValue(YESTERDAY);
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    expect(qty).toHaveValue(144);
    await user.clear(qty);
    await user.type(qty, "14.4");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0]).toEqual({
      id: "31",
      body: {
        reason: "Entered by mistake",
        replacement: { bucket: "BREEDING", shift: "NIGHT", recipe_code: MIX, qty_kg: 14.4 },
      },
    });
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    // 56 + 144 - 14.4: the 129.6 kg is back.
    expect(readyStock.get(MIX)).toBe(g(185.6));
    // The replacement is on yesterday's date, the typo is cancelled.
    expect(ledger.find((row) => row.id === 31)?.voided_at).not.toBeNull();
    const replacement = ledger.find((row) => row.replaced_by_id === null && row.id !== 31);
    expect(replacement).toMatchObject({ date: YESTERDAY, qty_kg: 14.4, shift: "NIGHT" });

    // The history shows the typo cancelled with no button, and the
    // replacement correctable.
    await waitFor(() =>
      expect(within(historyTable()).queryByTestId("history-correct-31")).toBeNull(),
    );
    expect(within(historyTable()).getByText("Cancelled: Entered by mistake")).toBeInTheDocument();
    expect(tableCorrect(replacement!.id)).toBeEnabled();

    // The same morning feed now goes through.
    await user.click(screen.getByRole("button", { name: "Record dispensing" }));
    dialog = await screen.findByRole("dialog", { name: "Record dispensing" });
    expect(within(dialog).getByLabelText("Date")).toHaveValue(TODAY);
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "60");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await user.click(await within(dialog).findByTestId("dispense-over-plan-confirm"));
    await waitFor(() => expect(dispenseBodies).toHaveLength(2));
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(dispenseBodies[1]).toMatchObject({ bucket: "BREEDING", shift: "MORNING", qty_kg: 60, date: TODAY });
    expect(readyStock.get(MIX)).toBe(g(125.6));
    expect(voidCalls).toHaveLength(1);
  });
});

describe("feeding-fu-03 (independent): who gets the history's Correct", () => {
  it("gives the owner (every right) Correct on an earlier day's entry, with no Undo", async () => {
    await renderPage(null, [entry(32, 20), entry(33, 5, { date: TODAY, shift: "MORNING", created_by_id: ME })]);
    expect(within(historyTable()).getByRole("columnheader", { name: "Actions" })).toBeInTheDocument();
    for (const button of [tableCorrect(32), cardCorrect(32), tableCorrect(33), cardCorrect(33)]) {
      expect(button).toBeEnabled();
      expect(button).toHaveTextContent("Correct");
    }
    expect(
      within(historySection()).queryAllByRole("button", { name: /^(Undo|రద్దు చేయి)/ }),
    ).toHaveLength(0);
    // Today's own entry still has its Undo, in Today's entries only.
    expect(screen.getByTestId("entry-undo-33")).toBeInTheDocument();
  });

  it("gives a feeder's own backdated entry no history action: the API refuses the author on any other day", async () => {
    await renderPage(FEEDER, [
      entry(34, 40, { created_by_id: ME, created_at: PINNED_NOW.toISOString() }),
    ]);
    expect(screen.queryByTestId("entry-34")).toBeNull();
    expect(within(historySection()).queryByTestId("history-correct-34")).toBeNull();
    expect(within(historyTable()).queryByRole("columnheader", { name: "Actions" })).toBeNull();
  });
});

describe("feeding-fu-03 (independent): the correction keeps every guard", () => {
  it("still asks the over-plan question for a history row dated today, as Today's Correct does", async () => {
    const user = userEvent.setup();
    // This morning's 12 kg is fed already (by someone else).
    await renderPage(MANAGER, [
      entry(41, 12, { date: TODAY, shift: "MORNING", created_at: PINNED_NOW.toISOString() }),
    ]);
    const dialog = await openHistoryCorrect(user, 41);
    expect(within(dialog).getByLabelText("Date")).toHaveValue(TODAY);
    expect(within(dialog).getByLabelText("Date")).toHaveAttribute("readonly");
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    // 18 kg replaces the 12 kg: within 1.5 x the 12 kg plan, no question.
    await user.clear(qty);
    await user.type(qty, "30");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    expect(await within(dialog).findByTestId("dispense-over-plan")).toBeInTheDocument();
    expect(voidCalls).toHaveLength(0);
    await user.click(within(dialog).getByTestId("dispense-over-plan-confirm"));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0]!.body).toEqual({
      reason: "Entered by mistake",
      replacement: { bucket: "BREEDING", shift: "MORNING", recipe_code: MIX, qty_kg: 30 },
    });
  });

  it("corrects an entry backdated weeks ago on its own date, with no date sent and no question", async () => {
    const user = userEvent.setup();
    await renderPage(MANAGER, [
      entry(42, 90, { date: WEEKS_AGO, shift: "MORNING", created_at: `${addDays(TODAY, -2)}T04:00:00Z` }),
    ]);
    expect(tableCorrect(42)).toHaveAccessibleName(
      `Correct: 90.0 kg Maintenance 75:25 → Breeding, Morning, ${formatDate(WEEKS_AGO, "en")}`,
    );
    const dialog = await openHistoryCorrect(user, 42);
    const date = within(dialog).getByLabelText("Date");
    expect(date).toHaveValue(WEEKS_AGO);
    expect(date).toHaveAttribute("readonly");
    // Typing into the read-only date changes nothing.
    await user.type(date, "2026-12-01");
    expect(date).toHaveValue(WEEKS_AGO);
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    await user.clear(qty);
    await user.type(qty, "9");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(screen.queryByTestId("dispense-over-plan")).toBeNull();
    expect(voidCalls[0]!.body).toEqual({
      reason: "Entered by mistake",
      replacement: { bucket: "BREEDING", shift: "MORNING", recipe_code: MIX, qty_kg: 9 },
    });
    expect(JSON.stringify(voidCalls[0]!.body)).not.toContain("date");
    expect(ledger.find((row) => row.qty_kg === 9)?.date).toBe(WEEKS_AGO);
    expect(dispenseBodies).toHaveLength(0);
  });

  it("still needs the acidifier tick to correct yesterday's ammonium-chloride feed in a doe pen", async () => {
    readyStock.set(ACIDIFIER, g(50));
    const user = userEvent.setup();
    await renderPage(MANAGER, [entry(43, 8, { recipe_code: ACIDIFIER })]);
    const dialog = await openHistoryCorrect(user, 43);
    expect(await within(dialog).findByTestId("dispense-acidifier-warning")).toBeInTheDocument();
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    await user.clear(qty);
    await user.type(qty, "4");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    // feeding-fu-04: the correction's own words ("record this feed" read as
    // a new entry beside the corrected one).
    expect(
      await within(dialog).findByText("Tick the confirmation to save this correction."),
    ).toBeInTheDocument();
    expect(voidCalls).toHaveLength(0);

    await user.click(within(dialog).getByTestId("dispense-acidifier-ack"));
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0]!.body).toEqual({
      reason: "Entered by mistake",
      replacement: {
        bucket: "BREEDING",
        shift: "NIGHT",
        recipe_code: ACIDIFIER,
        qty_kg: 4,
        acidifier_acknowledged: true,
      },
    });
  });

  it("corrects yesterday's dry-roughage entry with the dry-roughage ration", async () => {
    const user = userEvent.setup();
    await renderPage(MANAGER, [entry(44, 200, { recipe_code: DRY_ROUGHAGE })]);
    expect(cardCorrect(44)).toHaveAccessibleName(
      `Correct: 200.0 kg Dry roughage only → Breeding, Night, ${formatDate(YESTERDAY, "en")}`,
    );
    await user.click(cardCorrect(44));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    expect(within(dialog).getAllByRole("combobox")[2]).toHaveTextContent("Dry roughage only");
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    await user.clear(qty);
    await user.type(qty, "20");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0]!.body).toEqual({
      reason: "Entered by mistake",
      replacement: { bucket: "BREEDING", shift: "NIGHT", recipe_code: DRY_ROUGHAGE, qty_kg: 20 },
    });
  });

  it("asks for a ration to replace a legacy entry that has none, and can still only cancel it", async () => {
    const user = userEvent.setup();
    await renderPage(MANAGER, [entry(45, 30, { recipe_code: null })]);
    const dialog = await openHistoryCorrect(user, 45);
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    expect(await within(dialog).findByText("Pick a recipe")).toBeInTheDocument();
    expect(voidCalls).toHaveLength(0);

    await user.click(within(dialog).getByTestId("correct-only-cancel"));
    await user.click(within(dialog).getByRole("button", { name: "Cancel entry" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0]).toEqual({ id: "45", body: { reason: "Entered by mistake" } });
  });

  it("still needs a reason, and sends nothing without one", async () => {
    const user = userEvent.setup();
    await renderPage(MANAGER, [entry(46, 144)]);
    const dialog = await openHistoryCorrect(user, 46);
    await user.clear(within(dialog).getByLabelText("Why?"));
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    expect(await within(dialog).findByText("Say why the entry is cancelled")).toBeInTheDocument();
    await user.click(within(dialog).getByTestId("correct-only-cancel"));
    await user.click(within(dialog).getByRole("button", { name: "Cancel entry" }));
    expect(within(dialog).getByText("Say why the entry is cancelled")).toBeInTheDocument();
    expect(voidCalls).toHaveLength(0);

    await user.type(within(dialog).getByLabelText("Why?"), "Typed 144 for 14.4");
    await user.click(within(dialog).getByRole("button", { name: "Cancel entry" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0]!.body).toEqual({ reason: "Typed 144 for 14.4" });
  });
});

describe("feeding-fu-03 (independent): refusals from the history", () => {
  it("leaves the entry as it was when the server refuses the correction", async () => {
    voidRefusal = () =>
      HttpResponse.json(
        {
          detail:
            "Only a manager can cancel another worker's feeding entry or one from an earlier day",
        },
        { status: 403 },
      );
    const user = userEvent.setup();
    await renderPage(MANAGER, [entry(51, 144)]);
    const dialog = await openHistoryCorrect(user, 51);
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    await user.clear(qty);
    await user.type(qty, "14.4");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    // feeding-fu-04: a refused correction says its entry (with its date: it
    // is not today's) is still recorded as it was, then the reason.
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        `Not corrected: 144.0 kg Maintenance 75:25 → Breeding, Night, ${formatDate(YESTERDAY, "en")} is still recorded as it was. Only a manager can cancel another worker's entry or one from an earlier day.`,
        scoped("feeding:entry"),
      ),
    );
    expect(toast.success).not.toHaveBeenCalled();
    // The dialog stays open with what was typed, the entry still counts.
    expect(dialog).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Quantity (kg) *")).toHaveValue(14.4);
    expect(ledger.find((row) => row.id === 51)?.voided_at).toBeNull();
    expect(readyStock.get(MIX)).toBe(g(200));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(tableCorrect(51)).toBeEnabled();
  });

  it("shows an entry cancelled elsewhere as cancelled, with no button left", async () => {
    const user = userEvent.setup();
    await renderPage(MANAGER, [entry(52, 144)]);
    const dialog = await openHistoryCorrect(user, 52);
    // Meanwhile the owner cancelled it on another phone.
    const target = ledger.find((row) => row.id === 52)!;
    target.voided_at = PINNED_NOW.toISOString();
    target.void_reason = "Owner: typo";
    const before = historyRequests;
    await user.click(within(dialog).getByTestId("correct-only-cancel"));
    await user.click(within(dialog).getByRole("button", { name: "Cancel entry" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("This entry was already cancelled.", scoped("feeding:entry")));
    await waitFor(() => expect(historyRequests).toBeGreaterThan(before));
    await waitFor(() =>
      expect(within(historySection()).queryAllByTestId("history-correct-52")).toHaveLength(0),
    );
    expect(within(historyTable()).getByText("Cancelled: Owner: typo")).toBeInTheDocument();
    expect(readyStock.get(MIX)).toBe(g(200));
  });

  it("disables the history's Correct while Today's Undo is cancelling an entry", async () => {
    let release!: () => void;
    voidGate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const user = userEvent.setup();
    await renderPage(MANAGER, [
      entry(53, 12, { date: TODAY, shift: "MORNING", created_by_id: ME, created_at: PINNED_NOW.toISOString() }),
      entry(54, 144),
    ]);
    await user.click(await screen.findByTestId("entry-undo-53"));
    const undo = await screen.findByRole("dialog", { name: "Cancel this entry?" });
    await user.click(within(undo).getByRole("button", { name: "Cancel entry" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    for (const button of [tableCorrect(54), cardCorrect(54), tableCorrect(53), cardCorrect(53)]) {
      expect(button).toBeDisabled();
    }
    release();
    await waitFor(() => expect(tableCorrect(54)).toBeEnabled());
    expect(cardCorrect(54)).toBeEnabled();
    expect(voidCalls).toHaveLength(1);
  });
});

describe("feeding-fu-03 (independent): a closed history correction leaves nothing behind", () => {
  it("records a plain dispense for today after a history correction was closed unsaved", async () => {
    const user = userEvent.setup();
    await renderPage(MANAGER, [entry(61, 144)]);
    const correcting = await openHistoryCorrect(user, 61);
    expect(within(correcting).getByLabelText("Date")).toHaveValue(YESTERDAY);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(correcting).not.toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: "Record dispensing" }));
    const dialog = await screen.findByRole("dialog", { name: "Record dispensing" });
    expect(within(dialog).queryByTestId("correct-entry")).toBeNull();
    const date = within(dialog).getByLabelText("Date");
    expect(date).toHaveValue(TODAY);
    expect(date).not.toHaveAttribute("readonly");
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "12");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(voidCalls).toHaveLength(0);
    expect(dispenseBodies[0]).toMatchObject({ qty_kg: 12, shift: "MORNING", date: TODAY });
    expect(ledger.find((row) => row.id === 61)?.voided_at).toBeNull();
  });
});

describe("feeding-fu-03 (independent): Telugu", () => {
  it("corrects yesterday's entry from the phone card in Telugu", async () => {
    const user = userEvent.setup();
    await renderPage(MANAGER, [entry(71, 144)], true);
    const teDate = formatDate(YESTERDAY, "te");
    const pen = enumLabel("bucket", "BREEDING", "te");
    const night = enumLabel("shift", "NIGHT", "te");
    const button = cardCorrect(71);
    expect(button).toHaveTextContent("సరిచేయి");
    expect(button).toHaveAccessibleName(
      `సరిచేయి: ${pen} — ${night}: Maintenance 75:25 144.0 కిలోలు, ${teDate}`,
    );
    expect(within(historyTable()).getByRole("columnheader", { name: "చర్యలు" })).toBeInTheDocument();
    await user.click(button);
    const dialog = await screen.findByRole("dialog", { name: "నమోదు సరిచేయండి" });
    expect(dialog).toHaveTextContent("కింద మీరు రాసినది అదే తేదీకి నమోదవుతుంది");
    const date = within(dialog).getByLabelText("తేదీ");
    expect(date).toHaveValue(YESTERDAY);
    expect(date).toHaveAttribute("readonly");
    const qty = within(dialog).getByLabelText("పరిమాణం (కి.గ్రా) *");
    await user.clear(qty);
    await user.type(qty, "14.4");
    await user.click(within(dialog).getByRole("button", { name: "సవరణ సేవ్ చేయండి" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0]!.body).toEqual({
      reason: "పొరపాటున నమోదైంది",
      replacement: { bucket: "BREEDING", shift: "NIGHT", recipe_code: MIX, qty_kg: 14.4 },
    });
    await waitFor(() =>
      expect(within(historyTable()).getByText("రద్దయింది: పొరపాటున నమోదైంది")).toBeInTheDocument(),
    );
  });
});
