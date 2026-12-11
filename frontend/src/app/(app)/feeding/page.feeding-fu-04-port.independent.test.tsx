/**
 * feeding-fu-04-port, independent tester round 1: the feeding page.
 *
 * Built from the spec's "tests that must fail" and their neighbours, not
 * from the implementer's files:
 * - item 1: the over-plan question names what is LEFT of the shift's plan,
 *   with its boundaries (5.0 left, 0.001 left, exactly full, over-full), in
 *   English and Telugu;
 * - item 2: the plan is fetched again before the check when the cached one
 *   is older than 30 s (not when it is 29 s old); a failed fetch never
 *   blocks the save; a fresh plan without the shift lets it through; a Yes
 *   holds only for the plan it was asked with; a double Yes posts once;
 * - item 3: a view-only crew member is told to tell the farm manager;
 * - item 6: a feeder's own Undo is named, and a feeder sees no Correct;
 * - corrections: an earlier day's entry refused for the acidifier after the
 *   dialog closed (Telugu) names the entry with its date and never says to
 *   record; following it, the refused ration is tagged for that pen; a
 *   correction question dismissed in Telugu; 'only cancel it' then leaving
 *   the page says nothing; an open-dialog quota refusal is "still recorded"
 *   with no refetch.
 *
 * Only Date is faked (timers stay real); vi.setSystemTime ages the cache.
 */

import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { formatDate } from "@/lib/format";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { formatPersistedKg } from "@/lib/persisted-numbers";
import { ACIDIFIER_FOR_DOES_DETAIL } from "@/lib/server-error-phrases";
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

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Object.assign(window.HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
});

/** 10:00 at the farm (Asia/Kolkata) on 9 Dec 2026. */
const NOW = new Date("2026-12-09T04:30:00Z");
const TODAY = "2026-12-09";
const YESTERDAY = "2026-12-08";

const VIEWER = ["dashboard.view", "feeding.view", "buckets.view", "tasks.view"];
const FEEDER = [...VIEWER, "feeding.manage"];
const MANAGER = [...FEEDER, "animals.view", "feeding.rations"];
const ME = TEST_USER.id;
const ELSEWHERE = ME + 40;

// 20 does in Breeding: 20 kg in the morning, 10 in the afternoon, 20 at night.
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
const MALES = {
  ...LINE,
  line_id: "MALE_KIDS:FATTENING_50_50:ALL",
  allocation_id: "MALE_KIDS:FATTENING_50_50",
  segment: "ALL",
  bucket: "MALE_KIDS",
  recipe_code: "FATTENING_50_50",
  recipe_name: "Fattening 50:50",
};
const DOES_LATE = {
  ...LINE,
  line_id: "PREGNANCY_LATE:LACTATING_60_40:ALL",
  allocation_id: "PREGNANCY_LATE:LACTATING_60_40",
  segment: "ALL",
  bucket: "PREGNANCY_LATE",
  recipe_code: "LACTATING_60_40",
  recipe_name: "Lactating 60:40",
};
// A fixed amount at 40% of the dry-matter need.
const STARVED = {
  ...LINE,
  kg_per_head: 0.6,
  daily_kg: 12,
  shifts: [
    { shift: "MORNING", pct: 40, kg: 4.8, time: "6:30 AM" },
    { shift: "AFTERNOON", pct: 20, kg: 2.4, time: "1:30 PM" },
    { shift: "NIGHT", pct: 40, kg: 4.8, time: "7:30 PM" },
  ],
  creep_band: null,
  basis: "flat",
  mean_weight_kg: 30,
  note: null,
  dm_kg_per_head: 0.361,
  recipe_dm_pct: 60.15,
  dmi_target_kg_per_head: 0.9,
  editable: true,
  setting_source: "override",
  setting_kg_per_head: 0.6,
  setting_updated_at: "2026-11-24T05:30:00",
  automatic_kg_per_head: 1.5,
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
  voided_at: string | null;
  void_reason: string | null;
  replaced_by_id: number | null;
};

function entry(id: number, qty: number, overrides: Partial<Entry> = {}): Entry {
  return {
    id,
    date: TODAY,
    shift: "MORNING",
    bucket: "BREEDING",
    recipe_code: "MAINTENANCE_75_25",
    qty_kg: qty,
    created_at: "2026-12-09T03:00:00",
    created_by_id: ME,
    voided_at: null,
    void_reason: null,
    replaced_by_id: null,
    ...overrides,
  };
}

const other = { created_by_id: ELSEWHERE };

function planBody(lines: unknown[], entries: Entry[]) {
  const sums = new Map<string, number>();
  for (const row of entries) {
    if (row.voided_at || row.date !== TODAY) continue;
    const key = JSON.stringify([row.bucket, row.recipe_code, row.shift]);
    sums.set(key, (sums.get(key) ?? 0) + row.qty_kg);
  }
  const today = entries.filter((row) => row.date === TODAY);
  return {
    lines,
    records: today,
    records_total: today.length,
    records_limit: 200,
    dispensed_totals: [...sums].map(([key, qty_kg]) => {
      const [bucket, recipe_code, shift] = JSON.parse(key) as [string, string, string];
      return { bucket, recipe_code, shift, qty_kg };
    }),
    ration_settings: [],
  };
}

let planFetches: number;
let dispenseBodies: Record<string, unknown>[];
let voidBodies: Record<string, unknown>[];
/** How many plan fetches had been made when each dispense arrived. */
let fetchesAtDispense: number[];
/** Correction cases: every toast.error and captured dialog text is swept. */
let sweep: boolean;
let captured: string[];

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOW });
  planFetches = 0;
  dispenseBodies = [];
  voidBodies = [];
  fetchesAtDispense = [];
  sweep = false;
  captured = [];
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  server.use(
    http.get("/api/feeding/recipes", () => HttpResponse.json(RECIPES)),
    http.get("/api/feeding/records", () =>
      HttpResponse.json({ records: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.post("/api/feeding/dispense", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      dispenseBodies.push(body);
      fetchesAtDispense.push(planFetches);
      return HttpResponse.json(entry(70, Number(body.qty_kg)), { status: 201 });
    }),
  );
});

afterEach(() => {
  if (sweep) {
    const open = screen.queryByRole("dialog");
    if (open) captured.push(open.textContent ?? "");
    for (const call of vi.mocked(toast.error).mock.calls) {
      expect(readsAsNewEntry(String(call[0])), String(call[0])).toBe(false);
    }
    for (const text of captured) expect(readsAsNewEntry(text), text).toBe(false);
  }
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  vi.useRealTimers();
});

/** One answer per plan fetch; the last one repeats. */
function servePlans(...answers: Array<() => Response | Promise<Response>>) {
  server.use(
    http.get("/api/feeding/plan", () => {
      const answer = answers[Math.min(planFetches, answers.length - 1)];
      planFetches += 1;
      return answer();
    }),
  );
}

const plan =
  (entries: Entry[], lines: unknown[] = [LINE]) =>
  () =>
    HttpResponse.json(planBody(lines, entries));

let releaseVoid: () => void = () => {};

/** Void POSTs answered by `answer`; with `hold`, each waits for releaseVoid(). */
function serveVoid(answer: () => Response, hold = false) {
  let gate: Promise<void> = Promise.resolve();
  if (hold) {
    gate = new Promise<void>((resolve) => {
      releaseVoid = resolve;
    });
  }
  server.use(
    http.post("/api/feeding/records/:id/void", async ({ request }) => {
      voidBodies.push((await request.json()) as Record<string, unknown>);
      await gate;
      return answer();
    }),
  );
}

async function renderPage({
  perms = MANAGER,
  telugu = false,
  waitFor: ration = "Maintenance 75:25",
}: { perms?: string[]; telugu?: boolean; waitFor?: string } = {}) {
  server.use(permissionsHandler(perms));
  if (telugu) localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const rendered = renderWithProviders(
    <LanguageProvider>
      <FeedingPage />
    </LanguageProvider>,
  );
  await screen.findAllByText(ration);
  return rendered;
}

type User = ReturnType<typeof userEvent.setup>;

const WORDS = {
  en: {
    recordDispensing: "Record dispensing",
    record: "Record",
    correctTitle: "Correct entry",
    save: "Save correction",
    qty: "Quantity (kg) *",
  },
  te: {
    recordDispensing: "మేత నమోదు చేయండి",
    record: "నమోదు చేయండి",
    correctTitle: "నమోదు సరిచేయండి",
    save: "సవరణ సేవ్ చేయండి",
    qty: "పరిమాణం (కి.గ్రా) *",
  },
};

async function openRecord(user: User, telugu = false) {
  const words = WORDS[telugu ? "te" : "en"];
  await user.click(screen.getByRole("button", { name: words.recordDispensing }));
  return screen.findByRole("dialog", { name: words.recordDispensing });
}

async function typeQty(user: User, dialog: HTMLElement, kg: string, telugu = false) {
  const qty = within(dialog).getByLabelText(WORDS[telugu ? "te" : "en"].qty);
  await user.clear(qty);
  await user.type(qty, kg);
}

async function pressRecord(user: User, dialog: HTMLElement, telugu = false) {
  await user.click(within(dialog).getByRole("button", { name: WORDS[telugu ? "te" : "en"].record }));
}

async function pick(user: User, dialog: HTMLElement, index: number, option: string) {
  await user.click(within(dialog).getAllByRole("combobox")[index]);
  await user.click(await screen.findByRole("option", { name: option }));
}

function waitOnScreen(ms: number) {
  vi.setSystemTime(new Date(Date.now() + ms));
}

async function pause(ms = 150) {
  await new Promise((resolve) => setTimeout(resolve, ms));
}

// ---------------------------------------------------------------------------
// Item 1: the question names what is left of the shift's plan
// ---------------------------------------------------------------------------
describe("item 1: the over-plan question names what is left", () => {
  async function ask(recorded: Entry[], kg: string, telugu = false) {
    servePlans(plan(recorded));
    const user = userEvent.setup();
    await renderPage({ telugu });
    const dialog = await openRecord(user, telugu);
    await typeQty(user, dialog, kg, telugu);
    await pressRecord(user, dialog, telugu);
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    return { user, dialog, warning };
  }

  it("20 planned, 15 recorded elsewhere, 8 typed: only 5.0 kg left; Yes records 8 kg once", async () => {
    const { user, warning } = await ask([entry(2, 15, other)], "8");
    expect(warning).toHaveTextContent("Only 5.0 kg of this shift's plan is left. Record 8.0 kg?");
    expect(warning).not.toHaveTextContent(/more than the plan/);
    expect(dispenseBodies).toHaveLength(0);
    await user.click(within(warning).getByRole("button", { name: "Yes, record 8.0 kg" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0]).toMatchObject({ bucket: "BREEDING", shift: "MORNING", qty_kg: 8 });
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("the same in Telugu", async () => {
    const { warning } = await ask([entry(2, 15, other)], "8", true);
    expect(warning).toHaveTextContent(
      "ఈ షిఫ్ట్ ప్రణాళికలో 5.0 కిలోలు మాత్రమే మిగిలాయి. 8.0 కిలోలు నమోదు చేయాలా?",
    );
  });

  it("exactly full (12 + 8 of 20), 4 typed: the 'recorded in full' question, en and te", async () => {
    const { warning } = await ask([entry(2, 12, other), entry(3, 8, other)], "4");
    expect(warning).toHaveTextContent(
      "This shift's plan is already recorded in full. Record 4.0 kg more?",
    );
    expect(warning).not.toHaveTextContent(/Only/);
  });

  it("over-full (25 of 20), 4 typed, Telugu: the 'recorded in full' question", async () => {
    const { warning } = await ask([entry(2, 25, other)], "4", true);
    expect(warning).toHaveTextContent(
      "ఈ షిఫ్ట్ ప్రణాళిక మొత్తం ఇప్పటికే నమోదైంది. ఇంకా 4.0 కిలోలు నమోదు చేయాలా?",
    );
  });

  it("one gram left (19.999 of 20), 1 typed: 'Only 0.001 kg', not the full form", async () => {
    const { warning } = await ask([entry(2, 19.999, other)], "1");
    expect(warning).toHaveTextContent(
      `Only ${formatPersistedKg(0.001)} kg of this shift's plan is left. Record 1.0 kg?`,
    );
    expect(warning).not.toHaveTextContent(/recorded in full/);
  });

  it("7.5 kg with 5.0 left (exactly 1.5x) is not asked and records", async () => {
    servePlans(plan([entry(2, 15, other)]));
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openRecord(user);
    await typeQty(user, dialog, "7.5");
    await pressRecord(user, dialog);
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(within(document.body).queryByTestId("dispense-over-plan")).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// Item 2: a fresh plan before the check
// ---------------------------------------------------------------------------
describe("item 2: the check reads a fresh plan", () => {
  it("a 31 s old plan is fetched again: 15 kg recorded meanwhile elsewhere brings the question", async () => {
    servePlans(plan([]), plan([entry(2, 15, other)]));
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(31_000);
    const dialog = await openRecord(user);
    await typeQty(user, dialog, "8");
    await pressRecord(user, dialog);
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    expect(planFetches).toBe(2);
    expect(warning).toHaveTextContent("Only 5.0 kg of this shift's plan is left. Record 8.0 kg?");
    await pause();
    expect(dispenseBodies).toHaveLength(0);
    expect(toast.error).not.toHaveBeenCalled();

    // Answered within 30 s of that fetch: no third fetch, one record.
    await user.click(within(warning).getByRole("button", { name: "Yes, record 8.0 kg" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0]).toMatchObject({ qty_kg: 8 });
    expect(toast.success).toHaveBeenCalledTimes(1);
  });

  it("a 29 s old plan is trusted: no fetch before the save", async () => {
    servePlans(plan([]), plan([entry(2, 15, other)]));
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(29_000);
    const dialog = await openRecord(user);
    await typeQty(user, dialog, "8");
    await pressRecord(user, dialog);
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    // The page refreshes its data after the save; nothing before it.
    expect(fetchesAtDispense).toEqual([1]);
    expect(within(document.body).queryByTestId("dispense-over-plan")).toBeNull();
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("the fresh fetch fails: the save goes through on the cached plan, once, with no error", async () => {
    servePlans(plan([]), () =>
      HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 }),
    );
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(31_000);
    const dialog = await openRecord(user);
    await typeQty(user, dialog, "8");
    await pressRecord(user, dialog);
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(planFetches).toBeGreaterThanOrEqual(2);
    await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(1));
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("the fresh plan no longer plans this pen (the does moved out): nothing to ask, saved", async () => {
    servePlans(plan([]), plan([], [MALES]));
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(31_000);
    const dialog = await openRecord(user);
    await typeQty(user, dialog, "40");
    await pressRecord(user, dialog);
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(planFetches).toBeGreaterThanOrEqual(2);
    expect(dispenseBodies[0]).toMatchObject({ bucket: "BREEDING", qty_kg: 40 });
  });

  it("a Yes holds only for the plan it was asked with: 2 kg more recorded meanwhile asks again", async () => {
    servePlans(plan([entry(2, 15, other)]), plan([entry(2, 15, other), entry(3, 2, other)]));
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openRecord(user);
    await typeQty(user, dialog, "8");
    await pressRecord(user, dialog);
    const first = await within(dialog).findByTestId("dispense-over-plan");
    expect(first).toHaveTextContent("Only 5.0 kg of this shift's plan is left. Record 8.0 kg?");
    expect(planFetches).toBe(1);

    // The worker reads it for 31 s; another device records 2 kg.
    waitOnScreen(31_000);
    await user.click(within(first).getByRole("button", { name: "Yes, record 8.0 kg" }));
    await waitFor(() =>
      expect(within(dialog).getByTestId("dispense-over-plan")).toHaveTextContent(
        "Only 3.0 kg of this shift's plan is left. Record 8.0 kg?",
      ),
    );
    expect(planFetches).toBe(2);
    await pause();
    expect(dispenseBodies).toHaveLength(0);

    await user.click(
      within(within(dialog).getByTestId("dispense-over-plan")).getByRole("button", {
        name: "Yes, record 8.0 kg",
      }),
    );
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    await pause();
    expect(dispenseBodies).toHaveLength(1);
  });

  it("Yes pressed twice in a row on an aged plan: one fetch, one record", async () => {
    servePlans(plan([entry(2, 15, other)]));
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openRecord(user);
    await typeQty(user, dialog, "8");
    await pressRecord(user, dialog);
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    waitOnScreen(31_000);
    const yes = within(warning).getByRole("button", { name: "Yes, record 8.0 kg" });
    await user.dblClick(yes);
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    await pause(300);
    expect(dispenseBodies).toHaveLength(1);
    expect(planFetches).toBeLessThanOrEqual(3);
    expect(toast.success).toHaveBeenCalledTimes(1);
  });

  it("a backdated entry is never measured against today's plan, however old the cache", async () => {
    servePlans(plan([entry(2, 20, other)]), plan([entry(2, 40, other)]));
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(120_000);
    const dialog = await openRecord(user);
    await typeQty(user, dialog, "30");
    fireEvent.change(within(dialog).getByLabelText("Date"), { target: { value: YESTERDAY } });
    const fetchesBefore = planFetches;
    await pressRecord(user, dialog);
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0]).toMatchObject({ date: YESTERDAY, qty_kg: 30 });
    expect(fetchesAtDispense).toEqual([fetchesBefore]);
  });
});

// ---------------------------------------------------------------------------
// Item 3 and item 6: who is told what
// ---------------------------------------------------------------------------
describe("item 3: the fixed-ration warning for someone who can only look", () => {
  it("a view-only crew member is told to tell the farm manager, en and te", async () => {
    servePlans(plan([], [STARVED]));
    await renderPage({ perms: VIEWER });
    const warnings = await screen.findAllByTestId("ration-below-need");
    expect(warnings.length).toBeGreaterThan(0);
    for (const warning of warnings) {
      expect(warning).toHaveTextContent("— tell the farm manager");
      expect(warning).not.toHaveTextContent(/check the ration/);
    }
  });

  it("in Telugu", async () => {
    servePlans(plan([], [STARVED]));
    await renderPage({ perms: VIEWER, telugu: true });
    const warnings = await screen.findAllByTestId("ration-below-need");
    for (const warning of warnings) {
      expect(warning).toHaveTextContent("ఫారం మేనేజర్‌కు చెప్పండి");
      expect(warning).not.toHaveTextContent(/మేత సరిచూడండి/);
    }
  });

  it("the farm manager (feeding.rations) is told to check the ration", async () => {
    servePlans(plan([], [STARVED]));
    await renderPage({ perms: MANAGER });
    const warnings = await screen.findAllByTestId("ration-below-need");
    for (const warning of warnings) {
      expect(warning).toHaveTextContent("— check the ration");
      expect(warning).not.toHaveTextContent(/farm manager/);
    }
  });
});

describe("item 6: per-row names", () => {
  it("a feeder's own entry: Undo is named; there is no Correct (feeding.rations only)", async () => {
    servePlans(plan([entry(1, 14.4), entry(2, 3, { ...other, shift: "AFTERNOON" })]));
    await renderPage({ perms: FEEDER });
    await screen.findByTestId("entry-1");
    const undo = screen.getByRole("button", { name: /Undo: 14\.4 kg/ });
    expect(undo).toHaveAccessibleName("Undo: 14.4 kg Maintenance 75:25 → Breeding, Morning");
    expect(undo).toHaveTextContent(/^Undo$/);
    // Another worker's entry: no Undo for this feeder.
    expect(screen.getAllByRole("button", { name: /^Undo: / })).toHaveLength(1);
    expect(screen.queryAllByRole("button", { name: /^Correct/ })).toHaveLength(0);
  });

  it("in Telugu, the feeder's Undo reads the Telugu summary", async () => {
    servePlans(plan([entry(1, 14.4)]));
    await renderPage({ perms: FEEDER, telugu: true });
    await screen.findByTestId("entry-1");
    const pen = enumLabel("bucket", "BREEDING", "te");
    const morning = enumLabel("shift", "MORNING", "te");
    expect(screen.getByTestId("entry-undo-1")).toHaveAccessibleName(
      `రద్దు చేయి: ${pen} — ${morning}: Maintenance 75:25 14.4 కిలోలు`,
    );
  });
});

// ---------------------------------------------------------------------------
// Corrections
// ---------------------------------------------------------------------------
describe("corrections", () => {
  beforeEach(() => {
    sweep = true;
  });

  it("an earlier day's entry refused for the acidifier after the dialog closed (te): dated, no 'record', then tagged", async () => {
    // The catalog failed: only the API's refusal tells the page.
    server.use(
      http.get("/api/feeding/recipes", () =>
        HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 }),
      ),
    );
    const old = entry(5, 3, { date: YESTERDAY, bucket: "MALE_KIDS", recipe_code: "FATTENING_50_50" });
    server.use(
      http.get("/api/feeding/records", () =>
        HttpResponse.json({ records: [old], total: 1, limit: 50, offset: 0 }),
      ),
    );
    servePlans(plan([], [MALES, DOES_LATE]));
    serveVoid(
      () =>
        HttpResponse.json(
          { detail: ACIDIFIER_FOR_DOES_DETAIL, code: "VALIDATION_ERROR" },
          { status: 422 },
        ),
      true,
    );
    const user = userEvent.setup();
    await renderPage({ telugu: true, waitFor: "Fattening 50:50" });
    await user.click((await screen.findAllByTestId("history-correct-5"))[0]);
    const dialog = await screen.findByRole("dialog", { name: WORDS.te.correctTitle });
    captured.push(dialog.textContent ?? "");
    const lateDoes = enumLabel("bucket", "PREGNANCY_LATE", "te");
    await pick(user, dialog, 0, lateDoes);
    await pick(user, dialog, 2, "Fattening 50:50");
    await user.click(within(dialog).getByRole("button", { name: WORDS.te.save }));
    await waitFor(() => expect(voidBodies).toHaveLength(1));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    releaseVoid();

    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    const males = enumLabel("bucket", "MALE_KIDS", "te");
    const morning = enumLabel("shift", "MORNING", "te");
    const label = `${males} — ${morning}: Fattening 50:50 3.0 కిలోలు, ${formatDate(YESTERDAY, "te")}`;
    const expected = te["feeding.correct.notSavedAcidifier"]
      ?.replace("{entry}", label)
      .replace("{bucket}", lateDoes);
    expect(vi.mocked(toast.error).mock.calls[0]).toEqual([expected, { scope: "feeding:entry:5" }]);
    const text = String(vi.mocked(toast.error).mock.calls[0][0]);
    expect(text).not.toMatch(/మళ్లీ నమోదు|నమోదు కాలేదు|record it again/);
    expect(dispenseBodies).toHaveLength(0);
    expect(voidBodies).toHaveLength(1);

    // Following the toast: Correct on that entry again, the doe pen and the
    // ration again: the ration is tagged there and the box is the
    // correction's own.
    await waitFor(() => expect(screen.getAllByTestId("history-correct-5")[0]).toBeEnabled());
    await user.click(screen.getAllByTestId("history-correct-5")[0]);
    const again = await screen.findByRole("dialog", { name: WORDS.te.correctTitle });
    await pick(user, again, 0, lateDoes);
    await user.click(within(again).getAllByRole("combobox")[2]);
    const tagged = await screen.findByRole("option", {
      name: `Fattening 50:50 — ${te["feeding.dispense.acidifierTag"]}`,
    });
    expect(tagged).toHaveAttribute("data-acidifier", "true");
    await user.click(tagged);
    expect(
      within(again).getByText(`ఇది నిజంగానే ${lateDoes} దొడ్డికి పెట్టాం: అయినా సవరణ సేవ్ చేయండి.`),
    ).toBeInTheDocument();
    captured.push(again.textContent ?? "");
  });

  it("a correction's question dismissed with Escape, in Telugu: one toast, worded as a correction", async () => {
    servePlans(plan([entry(1, 3), entry(2, 15, other)]));
    serveVoid(() => HttpResponse.json({ detail: "unexpected" }, { status: 500 }));
    const user = userEvent.setup();
    await renderPage({ telugu: true });
    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", { name: WORDS.te.correctTitle });
    await typeQty(user, dialog, "8", true);
    await user.click(within(dialog).getByRole("button", { name: WORDS.te.save }));
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    expect(warning).toHaveTextContent(
      "ఈ నమోదును లెక్కలోకి తీసుకోకుండా, ఈ షిఫ్ట్ ప్రణాళికలో 5.0 కిలోలు మాత్రమే మిగిలాయి. దీన్ని 8.0 కిలోలుగా సరిచేయాలా?",
    );
    expect(within(warning).getByRole("button", { name: "అవును, 8.0 కిలోలుగా సరిచేయండి" })).toBeVisible();
    captured.push(dialog.textContent ?? "");

    await user.keyboard("{Escape}");
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    const pen = enumLabel("bucket", "BREEDING", "te");
    const morning = enumLabel("shift", "MORNING", "te");
    const expected = te["feeding.correct.notSavedOverPlan"]
      ?.replace("{entry}", `${pen} — ${morning}: Maintenance 75:25 3.0 కిలోలు`)
      .replace("{plan}", "5.0")
      .replace("{qty}", "8.0");
    expect(vi.mocked(toast.error).mock.calls[0]).toEqual([expected, { scope: "feeding:entry:1" }]);
    await pause();
    expect(voidBodies).toHaveLength(0);
    expect(toast.error).toHaveBeenCalledTimes(1);
  });

  it("the question, then 'only cancel it' ticked, then the page left: nothing said, nothing sent", async () => {
    servePlans(plan([entry(1, 3), entry(2, 15, other)]));
    serveVoid(() => HttpResponse.json({ detail: "unexpected" }, { status: 500 }));
    const user = userEvent.setup();
    const { unmount } = await renderPage();
    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", { name: WORDS.en.correctTitle });
    await typeQty(user, dialog, "8");
    await user.click(within(dialog).getByRole("button", { name: WORDS.en.save }));
    await within(dialog).findByTestId("dispense-over-plan");
    await user.click(within(dialog).getByTestId("correct-only-cancel"));
    expect(within(dialog).queryByTestId("dispense-over-plan")).toBeNull();
    captured.push(dialog.textContent ?? "");
    act(() => unmount());
    await pause();
    expect(toast.error).not.toHaveBeenCalled();
    expect(voidBodies).toHaveLength(0);
  });

  it("an open-dialog quota refusal: still recorded as it was, with the reason, and no refetch", async () => {
    servePlans(plan([entry(1, 3)]));
    serveVoid(() =>
      HttpResponse.json(
        {
          detail:
            "Too many idempotent mutations are still inside their retention window for this account — retry later as earlier records expire",
          code: "STANDING_QUOTA_CONFLICT",
        },
        { status: 409 },
      ),
    );
    const user = userEvent.setup();
    await renderPage();
    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", { name: WORDS.en.correctTitle });
    await typeQty(user, dialog, "4");
    const fetchesBefore = planFetches;
    await user.click(within(dialog).getByRole("button", { name: WORDS.en.save }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    const [text, options] = vi.mocked(toast.error).mock.calls[0];
    expect(String(text)).toMatch(
      /^Not corrected: 3\.0 kg Maintenance 75:25 → Breeding, Morning is still recorded as it was\. \S/,
    );
    expect(String(text)).not.toMatch(/may not have been saved|press Correct|already cancelled/);
    expect(options).toEqual({ scope: "feeding:entry:1" });
    expect(screen.getByRole("dialog", { name: WORDS.en.correctTitle })).toBeInTheDocument();
    captured.push(dialog.textContent ?? "");
    await pause(200);
    expect(planFetches).toBe(fetchesBefore);
    expect(voidBodies).toHaveLength(1);
    expect(dispenseBodies).toHaveLength(0);
  });

  it("an open-dialog network failure: may not have been saved, the plan is fetched again", async () => {
    servePlans(plan([entry(1, 3)]));
    serveVoid(() => HttpResponse.error());
    const user = userEvent.setup();
    await renderPage();
    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", { name: WORDS.en.correctTitle });
    await typeQty(user, dialog, "4");
    const fetchesBefore = planFetches;
    await user.click(within(dialog).getByRole("button", { name: WORDS.en.save }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    expect(vi.mocked(toast.error).mock.calls[0]).toEqual([
      "The correction may not have been saved: 3.0 kg Maintenance 75:25 → Breeding, Morning. Press Save correction again: if it was saved, it is not saved twice.",
      { scope: "feeding:entry:1" },
    ]);
    await waitFor(() => expect(planFetches).toBeGreaterThan(fetchesBefore));
    expect(dispenseBodies).toHaveLength(0);
    captured.push(dialog.textContent ?? "");
  });
});
