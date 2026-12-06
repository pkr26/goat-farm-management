/**
 * feeding-fu-03: a feeding entry from an earlier day, or a backdated one, can
 * be corrected or cancelled from the Dispensing history.
 *
 * Before this fix Undo and Correct lived only in "Today's entries", which
 * lists the entries dated the farm's today (GET /api/feeding/plan). The
 * history rendered no action at all. A feeder who typed 144 kg for 14.4 at
 * 21:00 left the manager no button the next morning, and the ready mix stayed
 * 129.6 kg short; a backdated entry never showed in Today's entries, so even
 * its author could not touch it. The API already lets a feeding.rations
 * holder (the owner, the Farm Manager) cancel or correct any entry, any day.
 *
 * - Correct on every history row that still counts, for feeding.manage +
 *   feeding.rations (Today's own rule), on the md table (an Actions column)
 *   and on the phone card.
 * - No Undo in the history: the author's same-day Undo is in Today's
 *   entries, and the API refuses the author on any other day.
 * - The correction is recorded for the entry's own date (no date is sent),
 *   and today's over-plan check does not apply to it.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { addDays, farmToday, formatDate } from "@/lib/format";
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

/** The seeded presets' feeding-relevant bundles (backend app/permissions.py). */
const FEEDER = ["dashboard.view", "feeding.view", "feeding.manage", "buckets.view", "tasks.view"];
const MANAGER = [...FEEDER, "animals.view", "feeding.rations"];

const ME = TEST_USER.id;
const SOMEONE_ELSE = ME + 41;
const THE_FEEDER = ME + 7;

const TODAY = farmToday();
const YESTERDAY = addDays(TODAY, -1);

// 20 does in Breeding: 12 kg in the morning.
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
    date: TODAY,
    shift: "MORNING",
    bucket: "BREEDING",
    recipe_code: "MAINTENANCE_75_25",
    qty_kg: qty,
    created_at: `${TODAY}T01:00:00`,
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

let voidCalls: { id: string; body: Record<string, unknown> }[];
let dispenseBodies: Record<string, unknown>[];
/** The server's ledger behind GET /api/feeding/records: a cancel stamps the
 *  row and a correction adds the replacement on the entry's own date. */
let ledger: Entry[];
/** When set, the void request waits for it (an in-flight correction). */
let voidGate: Promise<void> | null;

beforeEach(() => {
  voidCalls = [];
  dispenseBodies = [];
  ledger = [];
  voidGate = null;
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  server.use(
    http.get("/api/feeding/recipes", () => HttpResponse.json(RECIPES)),
    http.get("/api/feeding/records", () =>
      HttpResponse.json({
        records: ledger.map((row) => ({ ...row })),
        total: ledger.length,
        limit: 50,
        offset: 0,
      }),
    ),
    http.post("/api/feeding/records/:id/void", async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      voidCalls.push({ id: String(params.id), body });
      if (voidGate) await voidGate;
      const target = ledger.find((row) => row.id === Number(params.id));
      if (!target) return HttpResponse.json({ detail: "Feeding record not found" }, { status: 404 });
      const replacement = body.replacement as Record<string, unknown> | null | undefined;
      const added = replacement
        ? entry(99, Number(replacement.qty_kg), {
            date: target.date,
            bucket: String(replacement.bucket),
            shift: String(replacement.shift),
            recipe_code: String(replacement.recipe_code),
          })
        : null;
      target.voided_at = `${TODAY}T02:00:00`;
      target.void_reason = String(body.reason);
      target.replaced_by_id = added ? added.id : null;
      if (added) ledger.unshift(added);
      return HttpResponse.json({ voided: { ...target }, replacement: added, restored_kg: target.qty_kg });
    }),
    http.post("/api/feeding/dispense", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      dispenseBodies.push(body);
      return HttpResponse.json(entry(50, Number(body.qty_kg)), { status: 201 });
    }),
  );
});

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

/** The Dispensing history card. */
function historySection(): HTMLElement {
  const from = document.getElementById("feeding-history-from");
  expect(from).not.toBeNull();
  return from!.closest("[data-slot='card']") as HTMLElement;
}

/** The history's below-md card list. */
function historyCards(): HTMLElement {
  const list = historySection().querySelector('[class~="md:hidden"]');
  expect(list).not.toBeNull();
  return list as HTMLElement;
}

/** The history's md table. */
function historyTable(): HTMLElement {
  const table = historySection().querySelector('[class~="md:block"] table');
  expect(table).not.toBeNull();
  return table as HTMLElement;
}

/**
 * Today's plan holds `today` (GET /api/feeding/plan is scoped to the farm's
 * today); the history ledger holds `history`.
 */
async function renderPage(
  perms: string[] | null,
  today: Entry[],
  history: Entry[],
  telugu = false,
) {
  if (perms) server.use(permissionsHandler(perms));
  ledger = history;
  server.use(
    http.get("/api/feeding/plan", () =>
      HttpResponse.json({
        lines: [LINE],
        records: today,
        records_total: today.length,
        records_limit: 200,
        dispensed_totals: totals(today),
        ration_settings: [],
      }),
    ),
  );
  if (telugu) localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  renderWithProviders(
    <LanguageProvider>
      <FeedingPage />
    </LanguageProvider>,
  );
  await screen.findAllByText("Maintenance 75:25");
  for (const row of today) await screen.findByTestId(`entry-${row.id}`);
  await waitFor(() => expect(historySection().querySelector('[class~="md:hidden"]')).not.toBeNull());
}

describe("feeding-fu-03: Correct in the Dispensing history", () => {
  it("lets the manager correct yesterday's entry by another worker, on its own date, with no over-plan question", async () => {
    const user = userEvent.setup();
    // This morning's 12 kg is already fed, so today's check would ask about
    // any more Breeding morning feed: it must not ask about yesterday's.
    const typo = entry(21, 144, { date: YESTERDAY, created_by_id: SOMEONE_ELSE });
    await renderPage(MANAGER, [entry(1, 12)], [typo]);

    // Yesterday's entry is not in Today's entries: the history is its only home.
    expect(screen.queryByTestId("entry-21")).toBeNull();
    expect(within(historyTable()).getByRole("columnheader", { name: "Actions" })).toBeInTheDocument();
    const inTable = within(historyTable()).getByTestId("history-correct-21");
    const onCard = within(historyCards()).getByTestId("history-correct-21");
    const name = `Correct: 144.0 kg Maintenance 75:25 → Breeding, Morning, ${formatDate(YESTERDAY, "en")}`;
    for (const button of [inTable, onCard]) {
      expect(button).toHaveTextContent("Correct");
      expect(button).toHaveAccessibleName(name);
      expect(button).toBeEnabled();
    }
    // No Undo in the history.
    expect(within(historySection()).queryAllByRole("button", { name: /^Undo/ })).toHaveLength(0);

    await user.click(inTable);
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    expect(within(dialog).getByTestId("correct-original")).toHaveTextContent(
      "Recorded now: 144.0 kg Maintenance 75:25 → Breeding, Morning",
    );
    const date = within(dialog).getByLabelText("Date");
    expect(date).toHaveValue(YESTERDAY);
    expect(date).toHaveAttribute("readonly");
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    expect(qty).toHaveValue(144);
    await user.clear(qty);
    await user.type(qty, "14.4");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));

    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(screen.queryByTestId("dispense-over-plan")).toBeNull();
    expect(voidCalls[0]).toEqual({
      id: "21",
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
    expect(voidCalls[0].body).not.toHaveProperty("date");
    expect(voidCalls[0].body.replacement).not.toHaveProperty("date");
    expect(dispenseBodies).toHaveLength(0);
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        "Entry cancelled; 144.0 kg returned to stock. Recorded 14.4 kg Maintenance 75:25 → Breeding, Morning",
        scoped("feeding:entry"),
      ),
    );

    // The history refetches: the typo is struck through with its reason and
    // no button, and the replacement (dated yesterday) can be corrected.
    await waitFor(() =>
      expect(within(historyTable()).getByText("Cancelled: Entered by mistake")).toBeInTheDocument(),
    );
    const cancelledRow = within(historyTable())
      .getByText("Cancelled: Entered by mistake")
      .closest("tr") as HTMLElement;
    expect(cancelledRow).toHaveAttribute("data-voided", "true");
    expect(within(cancelledRow).queryAllByRole("button")).toHaveLength(0);
    for (const surface of [historyTable(), historyCards()]) {
      expect(within(surface).queryByTestId("history-correct-21")).toBeNull();
      expect(within(surface).getByTestId("history-correct-99")).toHaveAccessibleName(
        `Correct: 14.4 kg Maintenance 75:25 → Breeding, Morning, ${formatDate(YESTERDAY, "en")}`,
      );
    }
  });

  it("only cancels a history entry, from the phone card, when nothing else was fed", async () => {
    const user = userEvent.setup();
    await renderPage(MANAGER, [], [entry(22, 144, { date: YESTERDAY, created_by_id: SOMEONE_ELSE })]);

    await user.click(within(historyCards()).getByTestId("history-correct-22"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    await user.click(within(dialog).getByTestId("correct-only-cancel"));
    expect(within(dialog).queryByLabelText("Quantity (kg) *")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Cancel entry" }));

    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0]).toEqual({ id: "22", body: { reason: "Entered by mistake" } });
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Entry cancelled; 144.0 kg returned to stock.", scoped("feeding:entry")),
    );
    await waitFor(() =>
      expect(within(historyCards()).getByText("Cancelled: Entered by mistake")).toBeInTheDocument(),
    );
    const card = within(historyCards())
      .getByText("Cancelled: Entered by mistake")
      .closest("[data-voided]") as HTMLElement;
    expect(card).toHaveAttribute("data-voided", "true");
    expect(within(card).queryAllByRole("button")).toHaveLength(0);
  });

  it("lets the manager correct an entry the feeder backdated to yesterday today", async () => {
    const user = userEvent.setup();
    const backdated = entry(23, 40, {
      date: YESTERDAY,
      shift: "NIGHT",
      created_by_id: THE_FEEDER,
      created_at: `${TODAY}T03:30:00`,
    });
    await renderPage(MANAGER, [], [backdated]);

    // Dated yesterday, so Today's entries never list it.
    expect(screen.queryByTestId("entry-23")).toBeNull();
    await user.click(within(historyTable()).getByTestId("history-correct-23"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    expect(within(dialog).getByLabelText("Date")).toHaveValue(YESTERDAY);
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    await user.clear(qty);
    await user.type(qty, "4");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));

    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0]).toEqual({
      id: "23",
      body: {
        reason: "Entered by mistake",
        replacement: {
          bucket: "BREEDING",
          shift: "NIGHT",
          recipe_code: "MAINTENANCE_75_25",
          qty_kg: 4,
        },
      },
    });
  });

  it("gives the Feeder no history action and no Actions column", async () => {
    // Even the feeder's own entry from yesterday: the API refuses the author
    // on any day but the entry's own.
    await renderPage(
      FEEDER,
      [entry(1, 12)],
      [entry(1, 12), entry(24, 144, { date: YESTERDAY }), entry(25, 6, { date: YESTERDAY, created_by_id: SOMEONE_ELSE })],
    );
    // Today's entries still give the feeder Undo on today's own entry.
    expect(screen.getByTestId("entry-undo-1")).toBeInTheDocument();

    const headers = within(historyTable()).getAllByRole("columnheader");
    expect(headers.map((header) => header.textContent)).toEqual([
      "Date",
      "Shift",
      "Bucket",
      "Recipe",
      "Qty (kg)",
    ]);
    expect(historySection().querySelector('[data-testid^="history-correct-"]')).toBeNull();
    expect(within(historySection()).queryAllByRole("button", { name: /^(Correct|Undo)/ })).toHaveLength(0);
  });

  it("gives a feeding.rations holder without feeding.manage no history action", async () => {
    await renderPage(["feeding.view", "feeding.rations"], [], [entry(24, 144, { date: YESTERDAY })]);
    expect(within(historyTable()).queryByRole("columnheader", { name: "Actions" })).toBeNull();
    expect(historySection().querySelector('[data-testid^="history-correct-"]')).toBeNull();
  });

  it("puts no button on a cancelled history row, on either layout", async () => {
    await renderPage(
      MANAGER,
      [],
      [
        entry(26, 14.4, { date: YESTERDAY }),
        entry(25, 144, {
          date: YESTERDAY,
          voided_at: `${TODAY}T02:00:00`,
          void_reason: "144 typed for 14.4",
          replaced_by_id: 26,
        }),
      ],
    );
    for (const surface of [historyTable(), historyCards()]) {
      expect(within(surface).queryByTestId("history-correct-25")).toBeNull();
      expect(within(surface).getByTestId("history-correct-26")).toBeInTheDocument();
      const cancelled = within(surface)
        .getByText("Cancelled: 144 typed for 14.4")
        .closest("[data-voided]") as HTMLElement;
      expect(cancelled).toHaveAttribute("data-voided", "true");
      expect(within(cancelled).queryAllByRole("button")).toHaveLength(0);
    }
  });

  it("disables the history's Correct while a correction is in flight", async () => {
    const user = userEvent.setup();
    let release!: () => void;
    voidGate = new Promise<void>((resolve) => {
      release = resolve;
    });
    await renderPage(
      MANAGER,
      [],
      [
        entry(27, 144, { date: YESTERDAY, created_by_id: SOMEONE_ELSE }),
        entry(28, 6, { date: YESTERDAY, shift: "AFTERNOON" }),
      ],
    );
    await user.click(within(historyTable()).getByTestId("history-correct-27"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    await user.clear(qty);
    await user.type(qty, "14.4");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));

    for (const surface of [historyTable(), historyCards()]) {
      expect(within(surface).getByTestId("history-correct-28")).toBeDisabled();
    }
    release();
    await waitFor(() =>
      expect(within(historyTable()).getByTestId("history-correct-28")).toBeEnabled(),
    );
    expect(voidCalls).toHaveLength(1);
  });

  it("labels the history's Correct in Telugu, with the entry and its date", async () => {
    const pen = enumLabel("bucket", "BREEDING", "te");
    const morning = enumLabel("shift", "MORNING", "te");
    const teDate = formatDate(YESTERDAY, "te");
    await renderPage(
      MANAGER,
      [],
      [entry(29, 144, { date: YESTERDAY, created_by_id: SOMEONE_ELSE })],
      true,
    );
    expect(within(historyTable()).getByRole("columnheader", { name: "చర్యలు" })).toBeInTheDocument();
    for (const surface of [historyTable(), historyCards()]) {
      const button = within(surface).getByTestId("history-correct-29");
      expect(button).toHaveTextContent("సరిచేయి");
      expect(button.getAttribute("aria-label")).toContain(teDate);
      expect(button).toHaveAccessibleName(
        `సరిచేయి: ${pen} — ${morning}: Maintenance 75:25 144.0 కిలోలు, ${teDate}`,
      );
    }
  });
});
