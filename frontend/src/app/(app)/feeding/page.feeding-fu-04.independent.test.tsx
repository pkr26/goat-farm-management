/**
 * feeding-fu-04, independent verification (tester round 1).
 *
 * Aimed at what the implementer's own tests leave open:
 * - the over-plan wording on a correction, on two entries of the same shift,
 *   on another shift's entries and at the 1.5x boundary;
 * - the freshness refetch driving the decision both ways (a fresher plan with
 *   LESS recorded lets the entry through), a Yes after 30 s on an unchanged
 *   plan, a double press while the plan is being fetched, a backdated entry,
 *   a network failure, and a correction whose fresh plan shows another
 *   device's entry;
 * - the crew's ration warning for a view-only user, the owner and a manager
 *   in Telugu, and no warning on a line that meets the need;
 * - the automatic-status text next to its weighed sibling;
 * - the refused-acidifier tag next to the catalog-flagged one, and the
 *   acknowledged retry;
 * - the per-row button names on voided rows, for the crew and on the
 *   history rows.
 *
 * The clock is pinned (Date only; timers stay real) and moved with
 * vi.setSystemTime to age the cached plan the way a worker reading the
 * question would.
 *
 * Round 2 (the remediation's closed-dialog toast, and what it leaves open):
 * - a Yes pressed on a stale plan and the dialog closed during the fetch,
 *   both when the plan changed meanwhile and when it did not;
 * - the Telugu "only {plan} kg left" toast;
 * - a closed dialog whose fetch fails: the cached plan decides, as before;
 * - recording again after the toast: asked in the dialog, and the Yes's
 *   success toast carries the toast's scope (so the persistent error closes);
 * - a farm switch during the fetch never posts the entry to the other farm;
 * - the Correct button's name in Telugu.
 *
 * Round 4 (the round-3 correction toasts, and every refusal they compose):
 * - a correction refused for the ammonium-chloride check after its dialog
 *   closed (the catalog had not loaded, so no confirmation was asked), in
 *   English and Telugu: the toast composes the server's sentence into
 *   feeding.correct.notSavedRefused, and that sentence must not send the
 *   manager to record a new entry beside the uncorrected one;
 * - following that toast back to Correct brings the confirmation up and
 *   saves one correction, nothing beside it;
 * - a permission refusal after the dialog closed, and a page left while the
 *   correction was posted: the entry is said to be unchanged.
 */

import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, delay, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { setCurrentFarmId } from "@/lib/api-client";
import { enumLabel } from "@/lib/enum-labels";
import { addDays, farmToday } from "@/lib/format";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import { ACIDIFIER_FOR_DOES_DETAIL } from "@/lib/server-error-phrases";
import { toast } from "@/lib/toast";
import { permissionsHandler, server, TEST_FARMS, TEST_USER } from "@/test/msw-server";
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

/** 09:00 at the farm (Asia/Kolkata) on 8 Dec 2026. */
const NOW = new Date("2026-12-08T03:30:00Z");
const TODAY = "2026-12-08";

const FEEDER = ["dashboard.view", "feeding.view", "feeding.manage", "buckets.view", "tasks.view"];
const MANAGER = [...FEEDER, "animals.view", "feeding.rations"];
const VIEWER = ["dashboard.view", "feeding.view", "buckets.view"];
const ME = TEST_USER.id;
const OTHER_DEVICE = ME + 17;

// 20 does in Breeding: 20 kg in the morning, 10 in the afternoon.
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
    created_at: "2026-12-08T02:00:00",
    created_by_id: ME,
    voided_at: null,
    void_reason: null,
    replaced_by_id: null,
    ...overrides,
  };
}

function planBody(lines: unknown[], entries: Entry[]) {
  const sums = new Map<string, number>();
  for (const row of entries) {
    if (row.voided_at) continue;
    const key = JSON.stringify([row.bucket, row.recipe_code, row.shift]);
    sums.set(key, (sums.get(key) ?? 0) + row.qty_kg);
  }
  return {
    lines,
    records: entries,
    records_total: entries.length,
    records_limit: 200,
    dispensed_totals: [...sums].map(([key, qty_kg]) => {
      const [bucket, recipe_code, shift] = JSON.parse(key) as [string, string, string];
      return { bucket, recipe_code, shift, qty_kg };
    }),
    ration_settings: [],
  };
}

let dispenseBodies: Record<string, unknown>[];
let voidCalls: { id: string; body: Record<string, unknown> }[];
let planFetches: number;
let planFetchesAtSave: number[];

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOW });
  dispenseBodies = [];
  voidCalls = [];
  planFetches = 0;
  planFetchesAtSave = [];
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
      planFetchesAtSave.push(planFetches);
      return HttpResponse.json(entry(70, Number(body.qty_kg)), { status: 201 });
    }),
    http.post("/api/feeding/records/:id/void", async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      voidCalls.push({ id: String(params.id), body });
      planFetchesAtSave.push(planFetches);
      const replacement = body.replacement as Record<string, unknown> | null | undefined;
      return HttpResponse.json({
        voided: entry(Number(params.id), 15, {
          voided_at: "2026-12-08T03:40:00",
          void_reason: String(body.reason),
          replaced_by_id: replacement ? 99 : null,
        }),
        replacement: replacement ? entry(99, Number(replacement.qty_kg)) : null,
        restored_kg: 15,
      });
    }),
  );
});

afterEach(() => {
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

/** The worker reads the screen for `ms`: the cached plan grows older. */
function waitOnScreen(ms: number) {
  vi.setSystemTime(new Date(Date.now() + ms));
}

async function renderPage({
  perms = null,
  telugu = false,
  ration = "Maintenance 75:25",
}: { perms?: string[] | null; telugu?: boolean; ration?: string } = {}) {
  if (perms) server.use(permissionsHandler(perms));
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

async function openDispense(user: User, telugu = false): Promise<HTMLElement> {
  const name = telugu ? "మేత నమోదు చేయండి" : "Record dispensing";
  await user.click(screen.getByRole("button", { name }));
  return screen.findByRole("dialog", { name });
}

async function typeQty(user: User, dialog: HTMLElement, kg: string, telugu = false) {
  const qty = within(dialog).getByLabelText(telugu ? "పరిమాణం (కి.గ్రా) *" : "Quantity (kg) *");
  await user.clear(qty);
  await user.type(qty, kg);
}

async function record(user: User, dialog: HTMLElement, kg: string, telugu = false) {
  await typeQty(user, dialog, kg, telugu);
  await user.click(within(dialog).getByRole("button", { name: telugu ? "నమోదు చేయండి" : "Record" }));
}

async function openCorrect(user: User, id: number): Promise<HTMLElement> {
  await user.click(screen.getByTestId(`entry-correct-${id}`));
  return screen.findByRole("dialog", { name: "Correct entry" });
}

// ---------------------------------------------------------------------------
// 1. Over-plan wording
// ---------------------------------------------------------------------------
describe("1. the over-plan question names what is left of the shift's plan", () => {
  it("sums two entries of the same shift: 10 + 5 of 20 kg leaves 5.0 kg", async () => {
    servePlans(plan([entry(1, 10), entry(2, 5, { created_by_id: OTHER_DEVICE })]));
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    expect(warning).toHaveTextContent("Only 5.0 kg of this shift's plan is left. Record 8.0 kg?");
    expect(warning).not.toHaveTextContent(/more than the plan/);
    expect(within(warning).getByRole("button", { name: "Yes, record 8.0 kg" })).toBeVisible();
    expect(dispenseBodies).toHaveLength(0);
  });

  it("records 1.5x of what is left (7.5 of 5.0 kg) without asking", async () => {
    servePlans(plan([entry(1, 15)]));
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openDispense(user);
    await record(user, dialog, "7.5");
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0].qty_kg).toBe(7.5);
    expect(within(dialog).queryByTestId("dispense-over-plan")).toBeNull();
  });

  it("does not count another shift's entries against the morning", async () => {
    servePlans(plan([entry(1, 15, { shift: "AFTERNOON" })]));
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0]).toMatchObject({ shift: "MORNING", qty_kg: 8 });
  });

  it("an over-recorded shift (25 of 20 kg) asks about the kg more, never a negative plan", async () => {
    servePlans(plan([entry(1, 25)]));
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openDispense(user);
    await record(user, dialog, "2");
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    expect(warning).toHaveTextContent(
      "This shift's plan is already recorded in full. Record 2.0 kg more?",
    );
    expect(warning).not.toHaveTextContent(/-\d|0\.0 kg of/);
  });

  it("1 g left is not 'recorded in full': it names the 0.001 kg", async () => {
    servePlans(plan([entry(1, 19.999)]));
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openDispense(user);
    await record(user, dialog, "1");
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    expect(warning).toHaveTextContent(
      "Only 0.001 kg of this shift's plan is left. Record 1.0 kg?",
    );
  });

  it("a correction leaves out the entry it cancels: 31 kg for a 15 kg typo of a 20 kg shift", async () => {
    servePlans(plan([entry(1, 15, { created_by_id: OTHER_DEVICE })]));
    const user = userEvent.setup();
    await renderPage({ perms: MANAGER });
    const dialog = await openCorrect(user, 1);
    await typeQty(user, dialog, "31");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    // The port: a correction's own question, never "Record 31.0 kg?".
    expect(warning).toHaveTextContent(
      "Leaving this entry out, only 20.0 kg of this shift's plan is left. Correct it to 31.0 kg?",
    );
    expect(voidCalls).toHaveLength(0);

    await user.click(within(warning).getByRole("button", { name: "Yes, correct it to 31.0 kg" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0].body).toMatchObject({ replacement: { qty_kg: 31 } });
  });

  it("a correction where the rest of the shift is fed elsewhere reads 'recorded in full', in Telugu too", async () => {
    // 20 kg fed from another device, plus my 3 kg; I correct my 3 kg to 4 kg.
    servePlans(plan([entry(1, 20, { created_by_id: OTHER_DEVICE }), entry(2, 3)]));
    const user = userEvent.setup();
    await renderPage({ perms: MANAGER, telugu: true });
    await user.click(screen.getByTestId("entry-correct-2"));
    const dialog = await screen.findByRole("dialog", { name: "నమోదు సరిచేయండి" });
    await typeQty(user, dialog, "4", true);
    await user.click(within(dialog).getByRole("button", { name: "సవరణ సేవ్ చేయండి" }));
    // Remediation round 3 (orchestrator's convergence rule): a correction
    // replaces its entry, so its question never asks for 'ఇంకా … కిలోలు'
    // (kg MORE); it asks to correct the entry to the new amount.
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    expect(warning).toHaveTextContent(
      "ఈ నమోదును లెక్కలోకి తీసుకోకుండానే ఈ షిఫ్ట్ ప్రణాళిక మొత్తం ఇప్పటికే నమోదైంది. దీన్ని 4.0 కిలోలుగా సరిచేయాలా?",
    );
    expect(warning).not.toHaveTextContent("ఇంకా");
    expect(voidCalls).toHaveLength(0);
  });
});

// ---------------------------------------------------------------------------
// 2. Over-plan freshness
// ---------------------------------------------------------------------------
describe("2. the over-plan check reads a plan no older than 30 s", () => {
  it("a fresher plan with LESS recorded lets the entry through without a question", async () => {
    // Cached: 15 kg recorded, so 8 kg would be asked about. Meanwhile the
    // 15 kg entry was undone on another device.
    servePlans(
      plan([entry(1, 15, { created_by_id: OTHER_DEVICE })]),
      plan([
        entry(1, 15, {
          created_by_id: OTHER_DEVICE,
          voided_at: "2026-12-08T03:30:10",
          void_reason: "Entered by mistake",
        }),
      ]),
    );
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(31_000);
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(planFetchesAtSave).toEqual([2]);
    expect(within(dialog).queryByTestId("dispense-over-plan")).toBeNull();
  });

  it("30.001 s old is fetched again and asked against", async () => {
    servePlans(plan([]), plan([entry(1, 15, { created_by_id: OTHER_DEVICE })]));
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openDispense(user);
    await typeQty(user, dialog, "8");
    waitOnScreen(30_001);
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    expect(await within(dialog).findByTestId("dispense-over-plan")).toHaveTextContent(
      "Only 5.0 kg of this shift's plan is left. Record 8.0 kg?",
    );
    expect(planFetches).toBe(2);
    expect(dispenseBodies).toHaveLength(0);
  });

  it("exactly 30 s old is still trusted and not fetched again", async () => {
    servePlans(plan([]), plan([entry(1, 15, { created_by_id: OTHER_DEVICE })]));
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openDispense(user);
    await typeQty(user, dialog, "8");
    waitOnScreen(30_000);
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(planFetchesAtSave).toEqual([1]);
  });

  it("a Yes after more than 30 s on an unchanged plan records once, without asking again", async () => {
    servePlans(plan([]), plan([entry(1, 15, { created_by_id: OTHER_DEVICE })]));
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(31_000);
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    expect(warning).toHaveTextContent("Only 5.0 kg of this shift's plan is left. Record 8.0 kg?");
    expect(planFetches).toBe(2);

    waitOnScreen(45_000);
    await user.click(within(warning).getByRole("button", { name: "Yes, record 8.0 kg" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    // Fetched once more before the POST, found the same 5.0 kg left: the Yes held.
    expect(planFetchesAtSave).toEqual([3]);
    expect(dispenseBodies[0].qty_kg).toBe(8);
  });

  it("a second press while the plan is being fetched neither fetches nor posts twice", async () => {
    servePlans(plan([]), async () => {
      await delay(300);
      return HttpResponse.json(planBody([LINE], []));
    });
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(31_000);
    const dialog = await openDispense(user);
    await typeQty(user, dialog, "8");
    const form = dialog.querySelector("form");
    expect(form).not.toBeNull();
    await user.dblClick(within(dialog).getByRole("button", { name: "Record" }));
    fireEvent.submit(form as HTMLFormElement);
    fireEvent.submit(form as HTMLFormElement);
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    // Let anything a second flight would have started settle.
    await new Promise((resolve) => setTimeout(resolve, 600));
    expect(dispenseBodies).toHaveLength(1);
    expect(planFetchesAtSave).toEqual([2]);
  });

  it("a backdated entry is not checked, so a stale plan is not fetched for it", async () => {
    servePlans(plan([entry(1, 20)]), plan([entry(1, 20)]));
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(31_000);
    const dialog = await openDispense(user);
    await typeQty(user, dialog, "40");
    const date = within(dialog).getByLabelText("Date");
    await user.clear(date);
    await user.type(date, addDays(farmToday(), -1));
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(planFetchesAtSave).toEqual([1]);
    expect(dispenseBodies[0]).toMatchObject({ qty_kg: 40, date: addDays(TODAY, -1) });
  });

  it("a network failure on the fresh fetch saves against the cached plan and keeps the page", async () => {
    servePlans(plan([]), () => HttpResponse.error());
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(31_000);
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(planFetchesAtSave).toEqual([2]);
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
    // The cached plan still renders: the failed fetch did not empty the page.
    expect(screen.getAllByText("Maintenance 75:25").length).toBeGreaterThan(0);
  });

  it("a correction against a stale plan counts another device's entry and still leaves out its own", async () => {
    // Cached: only my 15 kg typo (so 25 kg would be within 1.5 x 20 kg).
    // Fresh: another device fed 10 kg as well, leaving 10 kg once the typo goes.
    servePlans(
      plan([entry(1, 15)]),
      plan([entry(1, 15), entry(9, 10, { created_by_id: OTHER_DEVICE })]),
    );
    const user = userEvent.setup();
    await renderPage({ perms: MANAGER });
    waitOnScreen(31_000);
    const dialog = await openCorrect(user, 1);
    await typeQty(user, dialog, "25");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    expect(warning).toHaveTextContent(
      "Leaving this entry out, only 10.0 kg of this shift's plan is left. Correct it to 25.0 kg?",
    );
    expect(voidCalls).toHaveLength(0);
    await user.click(within(warning).getByRole("button", { name: "Yes, correct it to 25.0 kg" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0]).toMatchObject({ id: "1", body: { replacement: { qty_kg: 25 } } });
  });
});

// ---------------------------------------------------------------------------
// 3. The crew's ration warning
// ---------------------------------------------------------------------------
describe("3. who is told to check the ration and who to tell the farm manager", () => {
  // Fixed at 1.2 kg of a 50% DM mix: 0.6 kg DM against a 1.0 kg need (60%).
  const FIXED_SHORT = {
    ...LINE,
    kg_per_head: 1.2,
    daily_kg: 24,
    basis: "flat",
    mean_weight_kg: 33,
    recipe_dm_pct: 50,
    dmi_target_kg_per_head: 1.0,
    editable: true,
    setting_source: "override",
    setting_kg_per_head: 1.2,
    setting_updated_at: "2026-12-01T05:30:00",
    automatic_kg_per_head: 2.0,
  };

  it("a view-only user (no feeding.manage, no feeding.rations) is told to tell the farm manager", async () => {
    servePlans(plan([], [FIXED_SHORT]));
    await renderPage({ perms: VIEWER });
    const warnings = await screen.findAllByTestId("ration-below-need");
    expect(warnings.length).toBeGreaterThan(0);
    for (const warning of warnings) {
      expect(warning).toHaveTextContent(
        "Fixed amount gives 60% of the dry-matter need — tell the farm manager",
      );
    }
  });

  it("the owner (every permission) is told to check the ration", async () => {
    servePlans(plan([], [FIXED_SHORT]));
    await renderPage();
    const warnings = await screen.findAllByTestId("ration-below-need");
    for (const warning of warnings) {
      expect(warning).toHaveTextContent(
        "Fixed amount gives 60% of the dry-matter need — check the ration",
      );
      expect(warning).not.toHaveTextContent(/farm manager/);
    }
  });

  it("a manager reading Telugu gets the check-the-ration form, not the crew's", async () => {
    servePlans(plan([], [FIXED_SHORT]));
    await renderPage({ perms: MANAGER, telugu: true });
    const warnings = await screen.findAllByTestId("ration-below-need");
    for (const warning of warnings) {
      expect(warning).toHaveTextContent(
        "నిర్ణయించిన మోతాదు పొడి పదార్థం అవసరంలో 60% మాత్రమే — మేత సరిచూడండి",
      );
      expect(warning).not.toHaveTextContent(/మేనేజర్‌కు/);
    }
  });

  it("a feeder reading Telugu is told to tell the farm manager", async () => {
    servePlans(plan([], [FIXED_SHORT]));
    await renderPage({ perms: FEEDER, telugu: true });
    const warnings = await screen.findAllByTestId("ration-below-need");
    for (const warning of warnings) {
      expect(warning).toHaveTextContent(
        "నిర్ణయించిన మోతాదు పొడి పదార్థం అవసరంలో 60% మాత్రమే — ఫారం మేనేజర్‌కు చెప్పండి",
      );
    }
  });

  it("a fixed line that meets 90% of the need warns no one", async () => {
    servePlans(
      plan([], [{ ...FIXED_SHORT, kg_per_head: 1.8, setting_kg_per_head: 1.8, daily_kg: 36 }]),
    );
    await renderPage({ perms: FEEDER });
    expect(screen.queryByTestId("ration-below-need")).toBeNull();
    expect(screen.queryByText(/tell the farm manager/)).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// 4. The automatic status
// ---------------------------------------------------------------------------
describe("4. the automatic ration status", () => {
  const AUTO = {
    ...LINE,
    line_id: "MALE_KIDS:MAINTENANCE_75_25:ALL",
    allocation_id: "MALE_KIDS:MAINTENANCE_75_25",
    segment: "ALL",
    bucket: "MALE_KIDS",
    heads: 5,
    kg_per_head: 0.6,
    daily_kg: 3,
    basis: "flat",
    mean_weight_kg: null,
    recipe_dm_pct: 60,
    editable: true,
    setting_source: "default",
    automatic_kg_per_head: 0.6,
  };

  it("a line with a 60-day-or-older weighing keeps the weighed status", async () => {
    servePlans(plan([], [{ ...AUTO, basis: "weight", mean_weight_kg: 14 }]));
    const user = userEvent.setup();
    await renderPage();
    await user.click((await screen.findAllByTestId("ration-edit-MALE_KIDS"))[0]);
    const status = within(await screen.findByRole("dialog")).getByTestId("ration-status");
    expect(status).toHaveTextContent(
      "Now automatic, on a dry-matter basis: lines with weighed animals follow their mean body weight; any other line gets the standard amount for this bucket.",
    );
    expect(status).not.toHaveTextContent(/60 days/);
  });

  it("an unweighed line reads the new Telugu text, with no 'weaned kid' wording left", async () => {
    servePlans(plan([], [AUTO]));
    const user = userEvent.setup();
    await renderPage({ telugu: true });
    await user.click((await screen.findAllByTestId("ration-edit-MALE_KIDS"))[0]);
    const status = within(await screen.findByRole("dialog")).getByTestId("ration-status");
    expect(status).toHaveTextContent(
      "ఇప్పుడు ఆటోమేటిక్: ఈ దొడ్డికి ఉన్న మామూలు మోతాదు, పొడి పదార్థం లెక్కతో. ఇక్కడ 60 రోజులు నిండిన ఏ మేకకూ ఇంకా బరువు తూచలేదు.",
    );
    expect(status).not.toHaveTextContent(/పాలు మానిన/);
  });
});

// ---------------------------------------------------------------------------
// 5. The refused acidifier pair
// ---------------------------------------------------------------------------
describe("5. the acidifier tag: flagged by the catalog, or refused by the API", () => {
  const ACIDIFIER_FOR_DOES_DETAIL =
    "This ration contains ammonium chloride (a urine acidifier for male kids) and this bucket can hold pregnant or lactating does, who must not be fed it. If it was really fed, record it again with acidifier_acknowledged set to true.";
  const TAG = "contains ammonium chloride, not for does";
  const DOES = {
    ...LINE,
    line_id: "PREGNANCY_LATE:LACTATING_60_40:ALL",
    allocation_id: "PREGNANCY_LATE:LACTATING_60_40",
    segment: "ALL",
    bucket: "PREGNANCY_LATE",
    recipe_code: "LACTATING_60_40",
    recipe_name: "Lactating 60:40",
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
  const NURSING = {
    ...DOES,
    line_id: "RECOVERY:LACTATING_60_40:ALL",
    allocation_id: "RECOVERY:LACTATING_60_40",
    bucket: "RECOVERY",
  };

  async function pick(user: User, dialog: HTMLElement, index: number, option: string) {
    await user.click(within(dialog).getAllByRole("combobox")[index]);
    await user.click(await screen.findByRole("option", { name: option }));
  }

  async function rationNames(user: User, dialog: HTMLElement): Promise<string[]> {
    await user.click(within(dialog).getAllByRole("combobox")[2]);
    const options = await screen.findAllByRole("option");
    const names = options.map((option) => option.textContent ?? "");
    await user.keyboard("{Escape}");
    return names;
  }

  it("the catalog's flag still tags and lists the finisher last for a doe pen, and not for male kids", async () => {
    server.use(
      http.get("/api/feeding/recipes", () =>
        HttpResponse.json({
          recipes: [
            { id: 1, code: "LACTATING_60_40", name: "Lactating 60:40", description: null, lines: [], urinary_acidifier: false },
            { id: 2, code: "FATTENING_50_50", name: "Fattening 50:50", description: null, lines: [], urinary_acidifier: true },
          ],
          allocation: [],
          acidifier_caution_buckets: ["PREGNANCY_LATE", "RECOVERY", "BREEDING"],
        }),
      ),
    );
    servePlans(plan([], [MALES, DOES]));
    const user = userEvent.setup();
    await renderPage({ ration: "Fattening 50:50" });
    const dialog = await openDispense(user);
    await pick(user, dialog, 0, "Pregnancy B");
    const doeNames = await rationNames(user, dialog);
    expect(doeNames.at(-1)).toBe(`Fattening 50:50 — ${TAG}`);
    expect(doeNames.filter((name) => name.includes(TAG))).toHaveLength(1);

    await pick(user, dialog, 0, "Male kids");
    const maleNames = await rationNames(user, dialog);
    expect(maleNames).toContain("Fattening 50:50");
    expect(maleNames.some((name) => name.includes(TAG))).toBe(false);
  });

  it("a refusal for Pregnancy B tags that pen only (Recovery stays untagged), and the ticked retry records", async () => {
    let refuse = true;
    server.use(
      http.get("/api/feeding/recipes", () =>
        HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 }),
      ),
      http.post("/api/feeding/dispense", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        dispenseBodies.push(body);
        if (refuse && body.acidifier_acknowledged !== true) {
          return HttpResponse.json(
            { detail: ACIDIFIER_FOR_DOES_DETAIL, code: "VALIDATION_ERROR" },
            { status: 422 },
          );
        }
        return HttpResponse.json(entry(71, Number(body.qty_kg), { bucket: String(body.bucket) }), {
          status: 201,
        });
      }),
    );
    servePlans(plan([], [MALES, DOES, NURSING]));
    const user = userEvent.setup();
    await renderPage({ ration: "Fattening 50:50" });
    const dialog = await openDispense(user);
    await pick(user, dialog, 0, "Pregnancy B");
    await pick(user, dialog, 2, "Fattening 50:50");
    await record(user, dialog, "2");
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    await within(dialog).findByTestId("dispense-acidifier-warning");
    expect(within(dialog).getAllByRole("combobox")[2]).toHaveTextContent(
      `Fattening 50:50 — ${TAG}`,
    );
    const doeNames = await rationNames(user, dialog);
    expect(doeNames.at(-1)).toBe(`Fattening 50:50 — ${TAG}`);

    // Recovery was not refused, and without the catalog the page cannot tell.
    await pick(user, dialog, 0, "Recovery");
    const nursingNames = await rationNames(user, dialog);
    expect(nursingNames.some((name) => name.includes(TAG))).toBe(false);

    // Back to Pregnancy B: the tag, the warning and the tick are back; the
    // ticked retry carries the acknowledgement and records.
    await pick(user, dialog, 0, "Pregnancy B");
    await pick(user, dialog, 2, `Fattening 50:50 — ${TAG}`);
    await within(dialog).findByTestId("dispense-acidifier-warning");
    await user.click(within(dialog).getByTestId("dispense-acidifier-ack"));
    refuse = false;
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(2));
    expect(dispenseBodies[1]).toMatchObject({
      bucket: "PREGNANCY_LATE",
      recipe_code: "FATTENING_50_50",
      acidifier_acknowledged: true,
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});

// ---------------------------------------------------------------------------
// 6. Per-row button names
// ---------------------------------------------------------------------------
describe("6. Today's entries name the entry on each action button", () => {
  it("the spec's queries: /Undo: 14.4 kg/ in English, the Telugu form in Telugu", async () => {
    servePlans(plan([entry(1, 14.4)]));
    const { unmount } = await renderPage({ perms: MANAGER });
    await screen.findByTestId("entry-1");
    expect(screen.getByRole("button", { name: /Undo: 14.4 kg/ })).toBe(
      screen.getByTestId("entry-undo-1"),
    );
    unmount();

    const pen = enumLabel("bucket", "BREEDING", "te");
    servePlans(plan([entry(1, 14.4)]));
    await renderPage({ perms: MANAGER, telugu: true });
    await screen.findByTestId("entry-1");
    const undo = screen.getByRole("button", { name: /^రద్దు చేయి: .*14\.4 కిలోలు$/ });
    expect(undo).toBe(screen.getByTestId("entry-undo-1"));
    expect(undo).toHaveAccessibleName(new RegExp(`^రద్దు చేయి: ${pen} — `));
    expect(undo).toHaveTextContent(/^రద్దు చేయి$/);
  });

  it("a voided entry has no action buttons, named or bare", async () => {
    servePlans(
      plan([
        entry(1, 14.4, { voided_at: "2026-12-08T03:00:00", void_reason: "Entered by mistake" }),
        entry(2, 6),
      ]),
    );
    await renderPage({ perms: MANAGER });
    await screen.findByTestId("entry-voided-1");
    expect(screen.queryByTestId("entry-undo-1")).toBeNull();
    expect(screen.queryByTestId("entry-correct-1")).toBeNull();
    expect(screen.queryByRole("button", { name: /14\.4 kg/ })).toBeNull();
    expect(screen.getAllByRole("button", { name: /^Undo: / })).toHaveLength(1);
  });

  it("the crew sees a named Undo on its own entry only, and no Correct", async () => {
    servePlans(plan([entry(1, 14.4), entry(2, 6, { created_by_id: OTHER_DEVICE })]));
    await renderPage({ perms: FEEDER });
    await screen.findByTestId("entry-2");
    expect(
      screen.getByRole("button", { name: "Undo: 14.4 kg Maintenance 75:25 → Breeding, Morning" }),
    ).toBe(screen.getByTestId("entry-undo-1"));
    expect(screen.queryByTestId("entry-undo-2")).toBeNull();
    expect(screen.queryAllByRole("button", { name: /^Correct\b/ })).toHaveLength(0);
  });

  it("the named Undo opens the cancel dialog for that entry", async () => {
    servePlans(plan([entry(1, 14.4), entry(2, 6, { shift: "AFTERNOON" })]));
    const user = userEvent.setup();
    await renderPage({ perms: MANAGER });
    await screen.findByTestId("entry-2");
    await user.click(
      screen.getByRole("button", { name: "Undo: 6.0 kg Maintenance 75:25 → Breeding, Afternoon" }),
    );
    const dialog = await screen.findByRole("dialog", { name: "Cancel this entry?" });
    expect(within(dialog).getByTestId("undo-entry")).toHaveTextContent(
      "6.0 kg Maintenance 75:25 → Breeding, Afternoon",
    );
    expect(dialog).not.toHaveTextContent("14.4 kg");
  });
});

// ---------------------------------------------------------------------------
// Round 2: an over-plan answer that lands after the dialog was closed
// ---------------------------------------------------------------------------
describe("round 2: a stale plan fetched again while the dialog is closed", () => {
  const SCOPE = `feeding:dispense:${TODAY}:MORNING:BREEDING:MAINTENANCE_75_25`;
  const NOT_RECORDED_5_OF_8 =
    "Not recorded: only 5.0 kg of this shift's plan is left. If 8.0 kg was really fed, record it again and choose Yes.";

  /** A plan fetch held until `release()`; `fail` answers with a network error. */
  function held(entries: Entry[], { fail = false }: { fail?: boolean } = {}) {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const answer = async () => {
      await gate;
      return fail ? HttpResponse.error() : HttpResponse.json(planBody([LINE], entries));
    };
    return { answer, release: () => release() };
  }

  async function closeDialog(user: User) {
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  }

  /** The save has settled: the header trigger is enabled again. */
  async function settled(telugu = false) {
    const name = telugu ? "మేత నమోదు చేయండి" : "Record dispensing";
    await waitFor(() => expect(screen.getByRole("button", { name })).toBeEnabled());
  }

  it("a Yes on a stale plan, dialog closed, more fed meanwhile: nothing posted, the toast names the new figure", async () => {
    const fifteen = entry(1, 15, { created_by_id: OTHER_DEVICE });
    const fresh = held([fifteen, entry(2, 3, { created_by_id: OTHER_DEVICE })]);
    servePlans(plan([fifteen]), fresh.answer);
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    expect(warning).toHaveTextContent("Only 5.0 kg of this shift's plan is left. Record 8.0 kg?");
    expect(planFetches).toBe(1);

    // The feeder reads the question for half a minute, then says Yes.
    waitOnScreen(31_000);
    await user.click(within(warning).getByRole("button", { name: "Yes, record 8.0 kg" }));
    await waitFor(() => expect(planFetches).toBe(2));
    await closeDialog(user);
    fresh.release();

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "Not recorded: only 2.0 kg of this shift's plan is left. If 8.0 kg was really fed, record it again and choose Yes.",
        { scope: SCOPE },
      ),
    );
    await settled();
    expect(dispenseBodies).toHaveLength(0);
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("a Yes on a stale plan, dialog closed, plan unchanged: the Yes holds and the entry is recorded once", async () => {
    const fifteen = entry(1, 15, { created_by_id: OTHER_DEVICE });
    const fresh = held([fifteen]);
    servePlans(plan([fifteen]), fresh.answer);
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    const warning = await within(dialog).findByTestId("dispense-over-plan");

    waitOnScreen(31_000);
    await user.click(within(warning).getByRole("button", { name: "Yes, record 8.0 kg" }));
    await waitFor(() => expect(planFetches).toBe(2));
    await closeDialog(user);
    fresh.release();

    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0]).toMatchObject({ bucket: "BREEDING", shift: "MORNING", qty_kg: 8 });
    expect(planFetchesAtSave).toEqual([2]);
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(expect.any(String), { scope: SCOPE }),
    );
    expect(toast.error).not.toHaveBeenCalled();
    await settled();
    await new Promise((resolve) => setTimeout(resolve, 200));
    expect(dispenseBodies).toHaveLength(1);
  });

  it("says 'only 5.0 kg left' in Telugu when the dialog was closed", async () => {
    const fresh = held([entry(1, 15, { created_by_id: OTHER_DEVICE })]);
    servePlans(plan([]), fresh.answer);
    const user = userEvent.setup();
    await renderPage({ telugu: true });
    waitOnScreen(31_000);
    const dialog = await openDispense(user, true);
    await record(user, dialog, "8", true);
    await waitFor(() => expect(planFetches).toBe(2));
    await closeDialog(user);
    fresh.release();

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "నమోదు కాలేదు: ఈ షిఫ్ట్ ప్రణాళికలో 5.0 కిలోలు మాత్రమే మిగిలాయి. నిజంగానే 8.0 కిలోలు పెట్టి ఉంటే, మళ్లీ నమోదు చేసి ‘అవును’ నొక్కండి.",
        { scope: SCOPE },
      ),
    );
    await settled(true);
    expect(dispenseBodies).toHaveLength(0);
  });

  it("a closed dialog whose fresh fetch fails: the cached plan allows the entry, so it is recorded, as before", async () => {
    const fresh = held([], { fail: true });
    servePlans(plan([entry(1, 5, { created_by_id: OTHER_DEVICE })]), fresh.answer);
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(31_000);
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    await waitFor(() => expect(planFetches).toBe(2));
    await closeDialog(user);
    fresh.release();

    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0].qty_kg).toBe(8);
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(expect.any(String), { scope: SCOPE }),
    );
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("after the toast, recording the same entry again asks in the dialog, and the Yes closes the toast's scope", async () => {
    const fifteen = entry(1, 15, { created_by_id: OTHER_DEVICE });
    const fresh = held([fifteen]);
    servePlans(plan([]), fresh.answer);
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(31_000);
    const first = await openDispense(user);
    await record(user, first, "8");
    await waitFor(() => expect(planFetches).toBe(2));
    await closeDialog(user);
    fresh.release();
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(NOT_RECORDED_5_OF_8, { scope: SCOPE }),
    );
    await settled();

    // The plan was just fetched, so it is trusted: asked at once, in the dialog.
    const again = await openDispense(user);
    await record(user, again, "8");
    const warning = await within(again).findByTestId("dispense-over-plan");
    expect(warning).toHaveTextContent("Only 5.0 kg of this shift's plan is left. Record 8.0 kg?");
    expect(planFetches).toBe(2);
    await user.click(within(warning).getByRole("button", { name: "Yes, record 8.0 kg" }));

    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0].qty_kg).toBe(8);
    // Same scope as the error: lib/toast closes the "Not recorded" toast.
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(expect.any(String), { scope: SCOPE }),
    );
    expect(toast.error).toHaveBeenCalledTimes(1);
  });

  it("a farm switch while the plan is fetched never posts the entry under the other farm's id", async () => {
    const farmIdsOnPost: (string | null)[] = [];
    server.use(
      http.post("/api/feeding/dispense", async ({ request }) => {
        farmIdsOnPost.push(request.headers.get("X-Farm-Id"));
        const body = (await request.json()) as Record<string, unknown>;
        dispenseBodies.push(body);
        return HttpResponse.json(entry(70, Number(body.qty_kg)), { status: 201 });
      }),
    );
    const fresh = held([]);
    servePlans(plan([]), fresh.answer);
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(31_000);
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    await waitFor(() => expect(planFetches).toBe(2));
    await closeDialog(user);
    try {
      act(() => setCurrentFarmId("2"));
      fresh.release();
      await settled();
      await new Promise((resolve) => setTimeout(resolve, 200));
      // Farm 1's entry is never written to farm 2. (It is not posted to
      // farm 1 either: the continuation is fenced, and since remediation
      // round 2 it says the entry was not recorded.)
      expect(farmIdsOnPost).not.toContain("2");
      expect(toast.success).not.toHaveBeenCalled();
    } finally {
      act(() => setCurrentFarmId(String(TEST_FARMS[0].id)));
    }
  });
});

describe("round 2: a farm switch during the plan fetch", () => {
  // BLOCKING (tester round 2). Before feeding-fu-04 the POST left in the same
  // tick as Record, with farm 1's X-Farm-Id, so a farm switch afterwards
  // still recorded the entry on farm 1 (only the confirmation was fenced).
  // The plan fetch now sits between Record and the POST for up to 5 s, and a
  // switch inside it (selectFarm cancels the fetch and bumps the farm epoch)
  // returns before posting and before the closed-dialog toast: the entry is
  // neither recorded nor reported. Either outcome below is acceptable; the
  // silent drop is not.
  it("records the entry on the farm it was typed for, or says it was not recorded", async () => {
    const farmIdsOnPost: (string | null)[] = [];
    server.use(
      http.post("/api/feeding/dispense", async ({ request }) => {
        farmIdsOnPost.push(request.headers.get("X-Farm-Id"));
        const body = (await request.json()) as Record<string, unknown>;
        dispenseBodies.push(body);
        return HttpResponse.json(entry(70, Number(body.qty_kg)), { status: 201 });
      }),
    );
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    servePlans(plan([]), async () => {
      await gate;
      return HttpResponse.json(planBody([LINE], []));
    });
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(31_000);
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    await waitFor(() => expect(planFetches).toBe(2));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const farm = String(TEST_FARMS[0].id);
    try {
      act(() => setCurrentFarmId("2"));
      release();
      await waitFor(() =>
        expect(screen.getByRole("button", { name: "Record dispensing" })).toBeEnabled(),
      );
      await new Promise((resolve) => setTimeout(resolve, 200));
      expect(farmIdsOnPost).not.toContain("2");
      const recordedOnItsFarm = farmIdsOnPost.includes(farm);
      const told = vi.mocked(toast.error).mock.calls.length > 0;
      expect({ recordedOnItsFarm, told }).not.toEqual({ recordedOnItsFarm: false, told: false });
    } finally {
      act(() => setCurrentFarmId(farm));
    }
  });
});

describe("round 2: the Correct button names its entry in Telugu", () => {
  it("సరిచేయి: <the entry>, and its visible text stays the bare word", async () => {
    servePlans(plan([entry(1, 14.4), entry(2, 6, { created_by_id: OTHER_DEVICE })]));
    await renderPage({ perms: MANAGER, telugu: true });
    await screen.findByTestId("entry-2");
    const pen = enumLabel("bucket", "BREEDING", "te");
    const correct = screen.getByRole("button", { name: /^సరిచేయి: .*14\.4 కిలోలు$/ });
    expect(correct).toBe(screen.getByTestId("entry-correct-1"));
    expect(correct).toHaveAccessibleName(new RegExp(`^సరిచేయి: ${pen} — `));
    expect(correct).toHaveTextContent(/^సరిచేయి$/);
    // Another worker's entry: Correct (named), but no Undo for this user.
    expect(screen.getByRole("button", { name: /^సరిచేయి: .*6\.0 కిలోలు$/ })).toBe(
      screen.getByTestId("entry-correct-2"),
    );
    expect(screen.queryByTestId("entry-undo-2")).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// Round 3 (tester): the closed-dialog toast on a CORRECTION
// ---------------------------------------------------------------------------
describe("round 3: a correction the closed dialog could not ask about", () => {
  // Remediation round 1 told a feeder whose dialog closed during the plan
  // fetch: "Not recorded: ... If {qty} kg was really fed, record it again
  // and choose Yes." That is right for a new entry. On a correction the
  // entry being corrected is still recorded as it was; "record it again"
  // sends the feeder to Record dispensing, and a NEW entry beside the
  // uncorrected one counts the feed twice (remediation round 2 wrote a
  // separate correction message for the farm-switch toast for exactly this
  // reason). Before feeding-fu-04 the correction was posted at once, so this
  // toast and its advice are new.

  /** A plan fetch held until `release()`. */
  function heldPlan(entries: Entry[]) {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const answer = async () => {
      await gate;
      return HttpResponse.json(planBody([LINE], entries));
    };
    return { answer, release: () => release() };
  }

  /** Correct my 3 kg morning entry to `kg` on a plan cached 31 s ago, close
   *  the dialog while the plan is fetched again, then let the fetch answer. */
  async function correctThenClose(fresh: ReturnType<typeof heldPlan>, kg: string, telugu = false) {
    const user = userEvent.setup();
    await renderPage({ perms: MANAGER, telugu });
    waitOnScreen(31_000);
    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog");
    await typeQty(user, dialog, kg, telugu);
    await user.click(
      within(dialog).getByRole("button", { name: telugu ? "సవరణ సేవ్ చేయండి" : "Save correction" }),
    );
    await waitFor(() => expect(planFetches).toBe(2));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    fresh.release();
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    const [message, options] = vi.mocked(toast.error).mock.calls[0];
    return { message: String(message), options };
  }

  it("the toast does not say 'record it again': the 3 kg entry it would have corrected still stands", async () => {
    // Cached: only my 3 kg typo. Fresh: another device fed 15 kg of the same
    // shift meanwhile, so 8 kg is over what is left (20 - 15 = 5 kg).
    const mine = entry(1, 3);
    const fresh = heldPlan([mine, entry(2, 15, { created_by_id: OTHER_DEVICE })]);
    servePlans(plan([mine]), fresh.answer);
    const { message, options } = await correctThenClose(fresh, "8");

    expect(options).toEqual({ scope: "feeding:entry:1" });
    expect(voidCalls).toHaveLength(0);
    expect(dispenseBodies).toHaveLength(0);
    expect(toast.success).not.toHaveBeenCalled();
    // Following "record it again" adds 8 kg beside the 3 kg typo: 11 kg
    // counted for 8 kg fed. The toast must point to the correction.
    expect(message).not.toMatch(/record it again/i);
    expect(message).toMatch(/correct/i);
  });

  it("the Telugu toast for a shift recorded in full does not say 'record it again' either", async () => {
    // Fresh: another device fed the whole 20 kg morning meanwhile.
    const mine = entry(1, 3);
    const fresh = heldPlan([mine, entry(2, 20, { created_by_id: OTHER_DEVICE })]);
    servePlans(plan([mine]), fresh.answer);
    const { message, options } = await correctThenClose(fresh, "8", true);

    expect(options).toEqual({ scope: "feeding:entry:1" });
    expect(voidCalls).toHaveLength(0);
    expect(dispenseBodies).toHaveLength(0);
    // 'మళ్లీ నమోదు చేసి' (record it again) and 'ఇంకా … కిలోలు' (kg MORE):
    // a correction replaces the entry, it does not add to it.
    expect(message).not.toContain("మళ్లీ నమోదు చేసి");
    expect(message).toMatch(/సవరణ|సరిచే/);
  });

  it("a NEW entry closed mid-fetch keeps 'record it again' (nothing else stands for it)", async () => {
    const fresh = heldPlan([entry(2, 15, { created_by_id: OTHER_DEVICE })]);
    servePlans(plan([]), fresh.answer);
    const user = userEvent.setup();
    await renderPage({ perms: MANAGER });
    waitOnScreen(31_000);
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    await waitFor(() => expect(planFetches).toBe(2));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    fresh.release();
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "Not recorded: only 5.0 kg of this shift's plan is left. If 8.0 kg was really fed, record it again and choose Yes.",
        { scope: `feeding:dispense:${TODAY}:MORNING:BREEDING:MAINTENANCE_75_25` },
      ),
    );
    expect(dispenseBodies).toHaveLength(0);
  });
});

// ---------------------------------------------------------------------------
// Round 4 (tester): every refusal a closed correction dialog turns into a toast
// ---------------------------------------------------------------------------
describe("round 4: a correction refused after its dialog closed", () => {
  // Remediation round 3 routes every refusal of a correction whose dialog is
  // gone through feeding.correct.notSavedRefused: "Not corrected: {entry} is
  // still recorded as it was. {reason} To correct it, press Correct on that
  // entry again." {reason} is the server's sentence. For the ammonium-
  // chloride refusal that sentence is serverErrors.acidifierForDoes, which
  // ends "tick the confirmation and record it again" (te: "... మళ్లీ నమోదు
  // చేయండి"). On a correction "record it again" sends the manager to Record
  // dispensing, and a new entry beside the uncorrected one counts its feed
  // twice: exactly what the convergence rule forbids.
  const MALES = {
    ...LINE,
    line_id: "MALE_KIDS:FATTENING_50_50:ALL",
    allocation_id: "MALE_KIDS:FATTENING_50_50",
    segment: "ALL",
    bucket: "MALE_KIDS",
    recipe_code: "FATTENING_50_50",
    recipe_name: "Fattening 50:50",
  };
  const SUMMARY = "3.0 kg Maintenance 75:25 → Breeding, Morning";
  const acidifierRefusal = () =>
    HttpResponse.json(
      { detail: ACIDIFIER_FOR_DOES_DETAIL, code: "VALIDATION_ERROR" },
      { status: 422 },
    );

  let voidPosts: Record<string, unknown>[];
  let release: () => void;

  /** Void POSTs are held until `release()`, then answered by `answers` in
   *  turn (the last one repeats). */
  function serveVoids(...answers: Array<() => Response>) {
    voidPosts = [];
    let gate = Promise.resolve();
    release = () => {};
    gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.post("/api/feeding/records/:id/void", async ({ request }) => {
        voidPosts.push((await request.json()) as Record<string, unknown>);
        const answer = answers[Math.min(voidPosts.length - 1, answers.length - 1)];
        await gate;
        return answer();
      }),
    );
  }

  beforeEach(() => {
    // The recipe catalog did not load: the page cannot tell that Fattening
    // 50:50 carries ammonium chloride, so it asks no confirmation and the
    // API refuses the correction (422) for the Breeding pen.
    server.use(
      http.get("/api/feeding/recipes", () =>
        HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 }),
      ),
    );
    // My 3 kg morning entry, recorded as Maintenance by mistake: the does
    // really got 3 kg of the male kids' Fattening 50:50.
    servePlans(plan([entry(1, 3)], [LINE, MALES]));
  });

  async function pickRecipe(user: User, dialog: HTMLElement, name: string) {
    await user.click(within(dialog).getAllByRole("combobox")[2]);
    await user.click(await screen.findByRole("option", { name }));
  }

  /** Correct entry 1 to Fattening 50:50, press Save, close the dialog while
   *  the correction is posted, then let the API answer. */
  async function correctToFatteningThenClose(user: User, telugu = false) {
    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", {
      name: telugu ? "నమోదు సరిచేయండి" : "Correct entry",
    });
    await pickRecipe(user, dialog, "Fattening 50:50");
    expect(within(dialog).queryByTestId("dispense-acidifier-ack")).toBeNull();
    await user.click(
      within(dialog).getByRole("button", { name: telugu ? "సవరణ సేవ్ చేయండి" : "Save correction" }),
    );
    await waitFor(() => expect(voidPosts).toHaveLength(1));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    release();
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    const [message, options] = vi.mocked(toast.error).mock.calls[0];
    return { message: String(message), options };
  }

  it("the ammonium-chloride refusal says the entry is unchanged and never 'record it again'", async () => {
    serveVoids(acidifierRefusal);
    const user = userEvent.setup();
    await renderPage({ perms: MANAGER });
    await screen.findByText(/Could not load the recipe catalog/);
    const { message, options } = await correctToFatteningThenClose(user);

    expect(voidPosts[0]).toMatchObject({
      replacement: { bucket: "BREEDING", recipe_code: "FATTENING_50_50", qty_kg: 3 },
    });
    expect(voidPosts[0].replacement).not.toHaveProperty("acidifier_acknowledged");
    expect(dispenseBodies).toHaveLength(0);
    expect(toast.success).not.toHaveBeenCalled();
    expect(options).toEqual({ scope: "feeding:entry:1" });
    expect(message).toContain(`Not corrected: ${SUMMARY} is still recorded as it was.`);
    expect(message).toContain("press Correct on that entry again");
    // The server's sentence must not undo that advice: following "record it
    // again" adds 3 kg Fattening beside the uncorrected 3 kg Maintenance.
    expect(message).not.toMatch(/record it again/i);
    expect(message).not.toMatch(/Not recorded/);
  });

  it("says it in Telugu without 'మళ్లీ నమోదు చేయండి' (record it again)", async () => {
    serveVoids(acidifierRefusal);
    const user = userEvent.setup();
    await renderPage({ perms: MANAGER, telugu: true });
    const { message, options } = await correctToFatteningThenClose(user, true);

    const pen = enumLabel("bucket", "BREEDING", "te");
    const shift = enumLabel("shift", "MORNING", "te");
    expect(options).toEqual({ scope: "feeding:entry:1" });
    expect(message).toContain(
      `సవరణ సేవ్ కాలేదు: ${pen} — ${shift}: Maintenance 75:25 3.0 కిలోలు ముందు ఉన్నట్టే నమోదై ఉంది.`,
    );
    expect(message).toContain("‘సరిచేయి’");
    expect(message).not.toContain("మళ్లీ నమోదు చేయండి");
    expect(message).not.toContain("మళ్లీ నమోదు చేసి");
    expect(message).not.toContain("నమోదు కాలేదు");
  });

  it("following the toast back to Correct asks for the confirmation and saves one correction, nothing beside it", async () => {
    serveVoids(acidifierRefusal, () =>
      HttpResponse.json({
        voided: entry(1, 3, { voided_at: "2026-12-08T03:40:00", void_reason: "Entered by mistake" }),
        replacement: entry(99, 3, { recipe_code: "FATTENING_50_50" }),
        restored_kg: 3,
      }),
    );
    const user = userEvent.setup();
    await renderPage({ perms: MANAGER });
    await screen.findByText(/Could not load the recipe catalog/);
    await correctToFatteningThenClose(user);

    // Correct on the same entry, as the toast says.
    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    await pickRecipe(user, dialog, "Fattening 50:50 — contains ammonium chloride, not for does");
    await within(dialog).findByTestId("dispense-acidifier-warning");
    await user.click(within(dialog).getByTestId("dispense-acidifier-ack"));
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));

    await waitFor(() => expect(voidPosts).toHaveLength(2));
    expect(voidPosts[1]).toMatchObject({
      replacement: {
        bucket: "BREEDING",
        recipe_code: "FATTENING_50_50",
        qty_kg: 3,
        acidifier_acknowledged: true,
      },
    });
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(expect.any(String), { scope: "feeding:entry:1" }),
    );
    expect(dispenseBodies).toHaveLength(0);
  });

  it("with the dialog still open, the refusal brings the confirmation up in the correction dialog", async () => {
    serveVoids(acidifierRefusal);
    release();
    const user = userEvent.setup();
    await renderPage({ perms: MANAGER });
    await screen.findByText(/Could not load the recipe catalog/);
    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    await pickRecipe(user, dialog, "Fattening 50:50");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(voidPosts).toHaveLength(1));
    // Still the correction of entry 1, now with the warning and the box.
    expect(await within(dialog).findByTestId("dispense-acidifier-warning")).toBeInTheDocument();
    expect(within(dialog).getByTestId("dispense-acidifier-ack")).toBeInTheDocument();
    expect(within(dialog).getByTestId("correct-original")).toHaveTextContent(SUMMARY);
    expect(dispenseBodies).toHaveLength(0);
  });

  it("a permission refusal after the dialog closed says the entry is unchanged", async () => {
    serveVoids(() =>
      HttpResponse.json(
        {
          detail:
            "Only a manager can cancel another worker's feeding entry or one from an earlier day",
        },
        { status: 403 },
      ),
    );
    const user = userEvent.setup();
    await renderPage({ perms: MANAGER });
    await screen.findByText(/Could not load the recipe catalog/);
    const { message, options } = await correctToFatteningThenClose(user);
    expect(options).toEqual({ scope: "feeding:entry:1" });
    expect(message).toMatch(new RegExp(`^Not corrected: ${SUMMARY} is still recorded as it was\\. `));
    expect(message).toMatch(/To correct it, press Correct on that entry again\.$/);
    expect(message).not.toMatch(/record it again|Not recorded/i);
    expect(dispenseBodies).toHaveLength(0);
  });

  it("a page left while the correction was posted, then refused: the toast still says the entry is unchanged", async () => {
    serveVoids(() =>
      HttpResponse.json(
        {
          detail: "MAINTENANCE_75_25: need 8.000 kg ready feed, have 3.000 kg",
          reason: "FEED_SHORTAGE",
          params: { recipe_code: "MAINTENANCE_75_25", needed_kg: 8, available_kg: 3 },
        },
        { status: 400 },
      ),
    );
    const user = userEvent.setup();
    const { unmount } = await renderPage({ perms: MANAGER });
    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    await typeQty(user, dialog, "8");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(voidPosts).toHaveLength(1));
    unmount();
    release();
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    const [message, options] = vi.mocked(toast.error).mock.calls[0];
    expect(options).toEqual({ scope: "feeding:entry:1" });
    expect(String(message)).toBe(
      `Not corrected: ${SUMMARY} is still recorded as it was. Only 3.0 kg of Maintenance 75:25 is mixed; this needs 8.0 kg. Mix more first. To correct it, press Correct on that entry again.`,
    );
    expect(dispenseBodies).toHaveLength(0);
  });
});
