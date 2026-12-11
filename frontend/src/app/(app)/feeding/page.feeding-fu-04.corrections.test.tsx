/**
 * feeding-fu-04: every exit of a dispensing save, for a new entry and for a
 * correction, ends in exactly one thing the person sees, and a correction's
 * words never send the reader to record a new entry (which would count the
 * corrected entry's feed twice).
 *
 * The parked rounds fixed one exit at a time. Here the exits are a matrix
 * (P-21): the dialog open or gone, the page left, the plan allowing or
 * not, the farm switched or the session ended while the plan is fetched
 * again. A question dismissed unanswered is reported (P-27). A correction's
 * failure is classified by what the API's answer proves (P-17, P-18, P-23,
 * P-26), names its entry with its date when it is not today's (P-20), and is
 * worded only from feeding.correct.* (P-14 to P-16, P-19). Every toast and
 * every Correct dialog text of a correction case is swept for new-entry
 * wording (P-22).
 *
 * The clock is pinned (Date only; timers stay real) and moved with
 * vi.setSystemTime to age the cached plan.
 */

import { QueryObserver } from "@tanstack/react-query";
import { useEffect } from "react";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { getFeedingTodayApiFeedingPlanGetQueryKey } from "@/api/generated/endpoints";
import { setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { enumLabel } from "@/lib/enum-labels";
import { formatDate } from "@/lib/format";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { ACIDIFIER_FOR_DOES_DETAIL } from "@/lib/server-error-phrases";
import { toast } from "@/lib/toast";
import { permissionsHandler, server, TEST_FARMS, TEST_USER } from "@/test/msw-server";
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

/** 09:00 at the farm (Asia/Kolkata) on 8 Dec 2026. */
const NOW = new Date("2026-12-08T03:30:00Z");
const TODAY = "2026-12-08";
const YESTERDAY = "2026-12-07";

const FEEDER = ["dashboard.view", "feeding.view", "feeding.manage", "buckets.view", "tasks.view"];
const MANAGER = [...FEEDER, "animals.view", "feeding.rations"];
const ME = TEST_USER.id;
const OTHER_DEVICE = ME + 17;
const FARM = String(TEST_FARMS[0].id);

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

const elsewhere = { created_by_id: OTHER_DEVICE };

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

type Write = { path: string; farmId: string | null; key: string | null; body: Record<string, unknown> };

let kind: "new" | "correction" | null;
let captured: string[];
let dispenseBodies: Record<string, unknown>[];
let voidWrites: Write[];
let writes: Write[];
let planFetches: number;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOW });
  kind = null;
  captured = [];
  dispenseBodies = [];
  voidWrites = [];
  writes = [];
  planFetches = 0;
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
      writes.push({
        path: "dispense",
        farmId: request.headers.get("X-Farm-Id"),
        key: request.headers.get("Idempotency-Key"),
        body,
      });
      return HttpResponse.json(entry(70, Number(body.qty_kg)), { status: 201 });
    }),
  );
  serveVoids(() => voided(1, 8));
});

afterEach(() => {
  // P-22: a correction case never shows new-entry wording, in a toast or in
  // the Correct dialog, in any state it was captured in.
  if (kind === "correction") {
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

/** A plan fetch held until `release()`; `fail` answers 500. */
function held(entries: Entry[], { fail = false, lines = [LINE] as unknown[] } = {}) {
  let release: () => void = () => {};
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const answer = async () => {
    await gate;
    return fail
      ? HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 })
      : HttpResponse.json(planBody(lines, entries));
  };
  return { answer, release: () => release() };
}

/** The void's success body: `id` cancelled, a replacement of `qty` kg. */
function voided(id: number, qty: number) {
  return HttpResponse.json({
    voided: entry(id, 3, { voided_at: "2026-12-08T03:40:00", void_reason: "Entered by mistake" }),
    replacement: entry(99, qty),
    restored_kg: 3,
  });
}

let releaseVoids: () => void = () => {};

/** Void POSTs answered by `answers` in turn (the last one repeats); with
 *  `hold`, each waits until `releaseVoids()`. */
function serveVoids(...answers: Array<() => Response | Promise<Response>>) {
  serveVoidsHeld(false, ...answers);
}

function serveVoidsHeld(hold: boolean, ...answers: Array<() => Response | Promise<Response>>) {
  let gate: Promise<void> = Promise.resolve();
  releaseVoids = () => {};
  if (hold) {
    gate = new Promise<void>((resolve) => {
      releaseVoids = resolve;
    });
  }
  server.use(
    http.post("/api/feeding/records/:id/void", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      const write = {
        path: "void",
        farmId: request.headers.get("X-Farm-Id"),
        key: request.headers.get("Idempotency-Key"),
        body,
      };
      voidWrites.push(write);
      writes.push(write);
      const answer = answers[Math.min(voidWrites.length - 1, answers.length - 1)];
      await gate;
      return answer();
    }),
  );
}

/** The worker reads the screen for `ms`: the cached plan grows older. */
function waitOnScreen(ms: number) {
  vi.setSystemTime(new Date(Date.now() + ms));
}

/** The app's own farm switcher, as the header's farm menu calls it. */
let selectFarm: (farmId: number) => void = () => {};
function FarmMenu() {
  const { selectFarm: select } = useAuth();
  useEffect(() => {
    selectFarm = select;
  });
  return null;
}

async function renderPage({
  perms = MANAGER as string[] | null,
  telugu = false,
  ration = "Maintenance 75:25",
}: { perms?: string[] | null; telugu?: boolean; ration?: string } = {}) {
  if (perms) server.use(permissionsHandler(perms));
  if (telugu) localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const rendered = renderWithProviders(
    <LanguageProvider>
      <FeedingPage />
      <FarmMenu />
    </LanguageProvider>,
  );
  await screen.findAllByText(ration);
  return rendered;
}

type User = ReturnType<typeof userEvent.setup>;

const L = {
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

async function typeQty(user: User, dialog: HTMLElement, kg: string, telugu = false) {
  const qty = within(dialog).getByLabelText(L[telugu ? "te" : "en"].qty);
  await user.clear(qty);
  await user.type(qty, kg);
}

/** Open the kind's dialog: Record dispensing, or Correct on `id`. */
async function openFor(user: User, k: "new" | "correction", id = 1, telugu = false) {
  const words = L[telugu ? "te" : "en"];
  if (k === "new") {
    await user.click(screen.getByRole("button", { name: words.recordDispensing }));
    return screen.findByRole("dialog", { name: words.recordDispensing });
  }
  await user.click(screen.getByTestId(`entry-correct-${id}`));
  const dialog = await screen.findByRole("dialog", { name: words.correctTitle });
  captured.push(dialog.textContent ?? "");
  return dialog;
}

async function submit(user: User, dialog: HTMLElement, k: "new" | "correction", telugu = false) {
  const words = L[telugu ? "te" : "en"];
  await user.click(within(dialog).getByRole("button", { name: k === "new" ? words.record : words.save }));
}

async function closeDialog(user: User) {
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
}

async function settled() {
  await waitFor(() => expect(screen.getByRole("button", { name: "Record dispensing" })).toBeEnabled());
}

const pen = (language: "en" | "te") => enumLabel("bucket", "BREEDING", language);
const morning = (language: "en" | "te") => enumLabel("shift", "MORNING", language);

const MINE_EN = "3.0 kg Maintenance 75:25 → Breeding, Morning";
const MINE_TE = () => `${pen("te")} — ${morning("te")}: Maintenance 75:25 3.0 కిలోలు`;
const DISPENSE_SCOPE = `feeding:dispense:${TODAY}:MORNING:BREEDING:MAINTENANCE_75_25`;
const ENTRY_SCOPE = "feeding:entry:1";

const GONE_OVER = {
  new: "Not recorded: only 5.0 kg of this shift's plan is left. If 8.0 kg was really fed, record it again and choose Yes.",
  correction: `Not corrected: ${MINE_EN} is still recorded as it was. Leaving it out, only 5.0 kg of this shift's plan is left. If 8.0 kg was really fed instead, press Correct on that entry again and choose Yes.`,
};
const QUESTION = {
  new: "Only 5.0 kg of this shift's plan is left. Record 8.0 kg?",
  correction: "Leaving this entry out, only 5.0 kg of this shift's plan is left. Correct it to 8.0 kg?",
};
const YES = { new: "Yes, record 8.0 kg", correction: "Yes, correct it to 8.0 kg" };
const FARM_CHANGED = {
  new: "Not recorded: 8.0 kg Maintenance 75:25 → Breeding, Morning. The farm changed (or you signed out) before it was saved. Open that farm again and record it there.",
  correction: `Not corrected: ${MINE_EN} is still recorded as it was. The farm changed (or you signed out) before the correction was saved. Open that farm again and correct it there.`,
};
const SCOPE = { new: DISPENSE_SCOPE, correction: ENTRY_SCOPE };
const MAYBE_GONE = `The correction may not have been saved: ${MINE_EN}. Check the feeding entries: if it still shows as it was, press Correct on it again.`;
const MAYBE_DIALOG = `The correction may not have been saved: ${MINE_EN}. Press Save correction again: if it was saved, it is not saved twice.`;
const ALREADY_CANCELLED = `This correction changed nothing: ${MINE_EN} was already cancelled, perhaps by an earlier correction of yours that was saved. Check the feeding entries to see what is recorded now.`;

const mine = () => entry(1, 3);
/** The cached plan the page loads with, by kind: my 3 kg, or nothing. */
const cachedFor = (k: "new" | "correction") => (k === "correction" ? [mine()] : []);
/** A fresh plan where 15 kg more was fed elsewhere: 8 kg is over (5 left). */
const overFor = (k: "new" | "correction") => [...cachedFor(k), entry(2, 15, elsewhere)];
/** A fresh plan where 5 kg more was fed elsewhere: 8 kg is within it. */
const allowsFor = (k: "new" | "correction") => [...cachedFor(k), entry(2, 5, elsewhere)];

function errorCalls() {
  return vi.mocked(toast.error).mock.calls;
}

// ---------------------------------------------------------------------------
// P-21: every exit, both kinds
// ---------------------------------------------------------------------------
describe.each(["new", "correction"] as const)("P-21 every exit of a %s save ends in one outcome", (k) => {
  beforeEach(() => {
    kind = k;
  });

  /** Type 8 kg and save against a plan cached 31 s ago; the fresh fetch is
   *  held until `fresh.release()`. */
  async function start(fresh: ReturnType<typeof held>) {
    servePlans(plan(cachedFor(k)), fresh.answer);
    const user = userEvent.setup();
    const rendered = await renderPage();
    waitOnScreen(31_000);
    const dialog = await openFor(user, k);
    await typeQty(user, dialog, "8");
    await submit(user, dialog, k);
    await waitFor(() => expect(planFetches).toBe(2));
    return { user, dialog, ...rendered };
  }

  async function oneError(text: string, scoped: boolean) {
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    expect(errorCalls()[0]).toEqual(scoped ? [text, { scope: SCOPE[k] }] : [text]);
    expect(writes).toEqual([]);
    expect(toast.success).not.toHaveBeenCalled();
  }

  async function onePost() {
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].path).toBe(k === "new" ? "dispense" : "void");
    expect(writes[0].body).toMatchObject(k === "new" ? { qty_kg: 8 } : { replacement: { qty_kg: 8 } });
    await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(1));
    expect(toast.error).not.toHaveBeenCalled();
  }

  it("1. open, and the fresh plan allows it: one save, one success", async () => {
    const fresh = held(allowsFor(k));
    await start(fresh);
    fresh.release();
    await onePost();
  });

  it("2. open, and the fresh plan is over: the question, in the kind's words, nothing sent", async () => {
    const fresh = held(overFor(k));
    const { dialog } = await start(fresh);
    fresh.release();
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    captured.push(dialog.textContent ?? "");
    expect(warning).toHaveTextContent(QUESTION[k]);
    expect(within(warning).getByRole("button", { name: YES[k] })).toBeVisible();
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(writes).toEqual([]);
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("3. open, over, then Escape as soon as the question is in: one toast, nothing sent", async () => {
    const fresh = held(overFor(k));
    const { user, dialog } = await start(fresh);
    fresh.release();
    await within(dialog).findByTestId("dispense-over-plan");
    await closeDialog(user);
    await oneError(GONE_OVER[k], true);

    // Opened again: no stale question (P-27 f).
    const again = await openFor(user, k);
    expect(within(again).queryByTestId("dispense-over-plan")).toBeNull();
  });

  it("4. open, over, then the page left: one toast, nothing sent", async () => {
    const fresh = held(overFor(k));
    const { dialog, unmount } = await start(fresh);
    fresh.release();
    await within(dialog).findByTestId("dispense-over-plan");
    captured.push(dialog.textContent ?? "");
    unmount();
    await oneError(GONE_OVER[k], true);
  });

  it("5. closed during the fetch, over: one toast, nothing sent", async () => {
    const fresh = held(overFor(k));
    const { user } = await start(fresh);
    await closeDialog(user);
    fresh.release();
    await oneError(GONE_OVER[k], true);
    await settled();
  });

  it("6. the page left during the fetch (another view keeps the plan), over: one toast", async () => {
    const fresh = held(overFor(k));
    const { queryClient, unmount } = await start(fresh);
    const view = new QueryObserver(queryClient, {
      queryKey: getFeedingTodayApiFeedingPlanGetQueryKey(),
      enabled: false,
    });
    const stop = view.subscribe(() => {});
    try {
      unmount();
      fresh.release();
      await oneError(GONE_OVER[k], true);
    } finally {
      stop();
    }
  });

  it("7. closed during the fetch, and the fresh plan allows it: saved, as before", async () => {
    const fresh = held(allowsFor(k));
    const { user } = await start(fresh);
    await closeDialog(user);
    fresh.release();
    await onePost();
  });

  it("8. closed during the fetch, and the fetch fails: the cached plan allows it, saved", async () => {
    const fresh = held([], { fail: true });
    const { user } = await start(fresh);
    await closeDialog(user);
    fresh.release();
    await onePost();
  });

  it("9. the farm switched during the fetch: one unscoped toast, nothing sent to any farm", async () => {
    const fresh = held(allowsFor(k));
    await start(fresh);
    try {
      act(() => selectFarm(TEST_FARMS[0].id + 1));
      fresh.release();
      await oneError(FARM_CHANGED[k], false);
      await new Promise((resolve) => setTimeout(resolve, 200));
      expect(writes).toEqual([]);
      expect(errorCalls()).toHaveLength(1);
    } finally {
      act(() => selectFarm(TEST_FARMS[0].id));
    }
  });

  it("10. signed out during the fetch: one unscoped toast, nothing sent", async () => {
    const fresh = held(allowsFor(k));
    await start(fresh);
    try {
      act(() => setCurrentFarmId(null));
      fresh.release();
      await oneError(FARM_CHANGED[k], false);
      await new Promise((resolve) => setTimeout(resolve, 200));
      expect(writes).toEqual([]);
    } finally {
      act(() => setCurrentFarmId(FARM));
    }
  });
});

// ---------------------------------------------------------------------------
// P-27: a question dismissed unanswered, and the dismissals that are answers
// ---------------------------------------------------------------------------
describe.each(["new", "correction"] as const)("P-27 the over-plan question of a %s save", (k) => {
  beforeEach(() => {
    kind = k;
  });

  /** The question at once: the cached plan is fresh and already over. */
  async function asked() {
    servePlans(plan(overFor(k)));
    const user = userEvent.setup();
    const rendered = await renderPage();
    const dialog = await openFor(user, k);
    await typeQty(user, dialog, "8");
    await submit(user, dialog, k);
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    expect(warning).toHaveTextContent(QUESTION[k]);
    captured.push(dialog.textContent ?? "");
    return { user, dialog, warning, ...rendered };
  }

  it("a. 'Change the amount', then Escape: nothing is said, nothing sent", async () => {
    const { user, warning } = await asked();
    await user.click(within(warning).getByRole("button", { name: "Change the amount" }));
    await closeDialog(user);
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(toast.error).not.toHaveBeenCalled();
    expect(writes).toEqual([]);
  });

  it("b. the amount edited (the question hides), then Escape: nothing is said", async () => {
    const { user, dialog } = await asked();
    await typeQty(user, dialog, "6");
    expect(within(dialog).queryByTestId("dispense-over-plan")).toBeNull();
    await closeDialog(user);
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(toast.error).not.toHaveBeenCalled();
    expect(writes).toEqual([]);
  });

  it("c. Yes, a refusal, then Escape: only the refusal's own toast", async () => {
    server.use(
      http.post("/api/feeding/dispense", async ({ request }) => {
        writes.push({ path: "dispense", farmId: null, key: null, body: {} });
        await request.json();
        return HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 });
      }),
    );
    serveVoids(() =>
      HttpResponse.json(
        {
          detail:
            "Only a manager can cancel another worker's feeding entry or one from an earlier day",
        },
        { status: 403 },
      ),
    );
    const { user, warning, dialog } = await asked();
    await user.click(within(warning).getByRole("button", { name: YES[k] }));
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    captured.push(dialog.textContent ?? "");
    await closeDialog(user);
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(errorCalls()).toHaveLength(1);
    expect(writes).toHaveLength(1);
    if (k === "correction") {
      expect(errorCalls()[0]).toEqual([
        `Not corrected: ${MINE_EN} is still recorded as it was. Only a manager can cancel another worker's entry or one from an earlier day.`,
        { scope: ENTRY_SCOPE },
      ]);
    }
  });

  it("d. pressed again on an aged plan, closed during that fetch: one toast, not two", async () => {
    const fresh = held(overFor(k));
    servePlans(plan(overFor(k)), fresh.answer);
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openFor(user, k);
    await typeQty(user, dialog, "8");
    await submit(user, dialog, k);
    expect(await within(dialog).findByTestId("dispense-over-plan")).toHaveTextContent(QUESTION[k]);
    waitOnScreen(31_000);
    await submit(user, dialog, k);
    await waitFor(() => expect(planFetches).toBe(2));
    await closeDialog(user);
    fresh.release();
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    await new Promise((resolve) => setTimeout(resolve, 200));
    expect(errorCalls()).toEqual([[GONE_OVER[k], { scope: SCOPE[k] }]]);
    expect(writes).toEqual([]);
  });

  it("g. the close button: one toast, as for Escape", async () => {
    const { user, dialog } = await asked();
    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    expect(errorCalls()[0]).toEqual([GONE_OVER[k], { scope: SCOPE[k] }]);
    expect(writes).toEqual([]);
  });

  it("g. a press outside the dialog: one toast, as for Escape", async () => {
    const { user } = await asked();
    const backdrop = document.querySelector<HTMLElement>('[data-slot="dialog-overlay"]');
    expect(backdrop).not.toBeNull();
    await user.click(backdrop as HTMLElement);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    expect(errorCalls()[0]).toEqual([GONE_OVER[k], { scope: SCOPE[k] }]);
  });

  if (k === "correction") {
    it("e. 'only cancel it' ticked, then Escape: nothing is said, nothing sent", async () => {
      const { user, dialog } = await asked();
      await user.click(within(dialog).getByTestId("correct-only-cancel"));
      expect(within(dialog).queryByTestId("dispense-over-plan")).toBeNull();
      await closeDialog(user);
      await new Promise((resolve) => setTimeout(resolve, 100));
      expect(toast.error).not.toHaveBeenCalled();
      expect(writes).toEqual([]);
    });
  }
});

// ---------------------------------------------------------------------------
// P-3: a Record pressed while the previous save's plan refresh is running
// ---------------------------------------------------------------------------
describe("P-3 the check waits for the plan refresh a save started", () => {
  it("records 15 of 20 kg, then 8 kg right away: asked against the refreshed plan, one fetch", async () => {
    kind = "new";
    const refreshed = held([entry(70, 15)]);
    servePlans(plan([]), refreshed.answer);
    server.use(
      http.post("/api/feeding/dispense", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        dispenseBodies.push(body);
        return HttpResponse.json(entry(70, Number(body.qty_kg)), { status: 201 });
      }),
    );
    const user = userEvent.setup();
    await renderPage();
    let dialog = await openFor(user, "new");
    await typeQty(user, dialog, "15");
    await submit(user, dialog, "new");
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    await waitFor(() => expect(planFetches).toBe(2));
    await settled();

    dialog = await openFor(user, "new");
    await typeQty(user, dialog, "8");
    await submit(user, dialog, "new");
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(dispenseBodies).toHaveLength(1);
    refreshed.release();
    expect(await within(dialog).findByTestId("dispense-over-plan")).toHaveTextContent(
      "Only 5.0 kg of this shift's plan is left. Record 8.0 kg?",
    );
    expect(planFetches).toBe(2);
    expect(dispenseBodies).toHaveLength(1);
  });
});

// ---------------------------------------------------------------------------
// P-12 and P-15: the correction's question, in the dialog and after it
// ---------------------------------------------------------------------------
describe("P-15 a correction's question asks to correct, never to record", () => {
  beforeEach(() => {
    kind = "correction";
  });

  it("in Telugu, with what is left, and its Yes saves one correction", async () => {
    servePlans(plan([entry(1, 15, elsewhere)]));
    const user = userEvent.setup();
    await renderPage({ telugu: true });
    const dialog = await openFor(user, "correction", 1, true);
    await typeQty(user, dialog, "31", true);
    await submit(user, dialog, "correction", true);
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    captured.push(dialog.textContent ?? "");
    expect(warning).toHaveTextContent(
      "ఈ నమోదును లెక్కలోకి తీసుకోకుండా, ఈ షిఫ్ట్ ప్రణాళికలో 20.0 కిలోలు మాత్రమే మిగిలాయి. దీన్ని 31.0 కిలోలుగా సరిచేయాలా?",
    );
    await user.click(within(warning).getByRole("button", { name: "అవును, 31.0 కిలోలుగా సరిచేయండి" }));
    await waitFor(() => expect(voidWrites).toHaveLength(1));
    expect(voidWrites[0].body).toMatchObject({ replacement: { qty_kg: 31 } });
    expect(dispenseBodies).toHaveLength(0);
  });

  it("the Done form for a correction asks to correct it, never for kg more", async () => {
    servePlans(plan([entry(1, 20, elsewhere), entry(2, 3)]));
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openFor(user, "correction", 2);
    await typeQty(user, dialog, "4");
    await submit(user, dialog, "correction");
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    captured.push(dialog.textContent ?? "");
    expect(warning).toHaveTextContent(
      "Leaving this entry out, this shift's plan is already recorded in full. Correct it to 4.0 kg?",
    );
    expect(within(warning).getByRole("button", { name: "Yes, correct it to 4.0 kg" })).toBeVisible();
    expect(dialog).not.toHaveTextContent(/\bRecord\b|kg more/);
    await closeDialog(user);
    // The close is reported (nothing was saved), in the correction's words.
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    expect(errorCalls()[0]).toEqual([
      "Not corrected: 3.0 kg Maintenance 75:25 → Breeding, Morning is still recorded as it was. Leaving it out, this shift's plan is already recorded in full. If 4.0 kg was really fed instead, press Correct on that entry again and choose Yes.",
      { scope: "feeding:entry:2" },
    ]);
  });

  it("a new entry on the same full shift still asks for the kg more", async () => {
    kind = "new";
    servePlans(plan([entry(1, 20, elsewhere), entry(2, 3)]));
    const user = userEvent.setup();
    await renderPage();
    const record = await openFor(user, "new");
    await typeQty(user, record, "4");
    await submit(user, record, "new");
    expect(await within(record).findByTestId("dispense-over-plan")).toHaveTextContent(
      "This shift's plan is already recorded in full. Record 4.0 kg more?",
    );
  });
});

// ---------------------------------------------------------------------------
// P-14 and P-16: the ammonium-chloride confirmation on a correction
// ---------------------------------------------------------------------------
describe("P-14 a correction refused for the ammonium-chloride ration", () => {
  const refusal = () =>
    HttpResponse.json({ detail: ACIDIFIER_FOR_DOES_DETAIL, code: "VALIDATION_ERROR" }, { status: 422 });

  beforeEach(() => {
    kind = "correction";
    server.use(
      http.get("/api/feeding/recipes", () =>
        HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 }),
      ),
    );
    servePlans(plan([mine()], [LINE, MALES]));
  });

  async function correctToFattening(user: User, telugu: boolean) {
    const dialog = await openFor(user, "correction", 1, telugu);
    await user.click(within(dialog).getAllByRole("combobox")[2]);
    await user.click(await screen.findByRole("option", { name: "Fattening 50:50" }));
    await submit(user, dialog, "correction", telugu);
    return dialog;
  }

  it.each([false, true])("closed (telugu: %s): the built message, no server sentence", async (telugu) => {
    serveVoidsHeld(true, refusal);
    const user = userEvent.setup();
    await renderPage({ telugu });
    await correctToFattening(user, telugu);
    await waitFor(() => expect(voidWrites).toHaveLength(1));
    await closeDialog(user);
    releaseVoids();
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    const text = telugu
      ? `సవరణ సేవ్ కాలేదు: ${MINE_TE()} ముందు ఉన్నట్టే నమోదై ఉంది. కొత్త మేతలో అమ్మోనియం క్లోరైడ్ ఉంది, ${pen("te")} దొడ్డిలో చూడి మేకలు లేదా పాలిచ్చే మేకలు ఉండొచ్చు. నిజంగానే అదే పెట్టి ఉంటే, ఆ నమోదు దగ్గర మళ్లీ ‘సరిచేయి’ నొక్కి నిర్ధారణ పెట్టెను టిక్ చేయండి.`
      : `Not corrected: ${MINE_EN} is still recorded as it was. The new ration contains ammonium chloride, and Breeding can hold pregnant or nursing does. If it was really fed, press Correct on that entry again and tick the confirmation.`;
    expect(errorCalls()[0]).toEqual([text, { scope: ENTRY_SCOPE }]);
    expect(dispenseBodies).toHaveLength(0);
  });

  it.each([false, true])(
    "open (telugu: %s): the dialog's words, the box in the same dialog, and the ticked retry",
    async (telugu) => {
      serveVoids(refusal, () => voided(1, 3));
      const user = userEvent.setup();
      await renderPage({ telugu });
      const dialog = await correctToFattening(user, telugu);
      await within(dialog).findByTestId("dispense-acidifier-warning");
      await waitFor(() => expect(errorCalls()).toHaveLength(1));
      captured.push(dialog.textContent ?? "");
      const text = telugu
        ? `సవరణ సేవ్ కాలేదు: ${MINE_TE()} ముందు ఉన్నట్టే నమోదై ఉంది. కొత్త మేతలో అమ్మోనియం క్లోరైడ్ ఉంది, ${pen("te")} దొడ్డిలో చూడి మేకలు లేదా పాలిచ్చే మేకలు ఉండొచ్చు. నిజంగానే అదే పెట్టి ఉంటే, కింద నిర్ధారణ పెట్టెను టిక్ చేసి ‘సవరణ సేవ్ చేయండి’ నొక్కండి.`
        : `Not corrected: ${MINE_EN} is still recorded as it was. The new ration contains ammonium chloride, and Breeding can hold pregnant or nursing does. If it was really fed, tick the confirmation below and press Save correction.`;
      expect(errorCalls()[0]).toEqual([text, { scope: ENTRY_SCOPE }]);
      expect(within(dialog).getByTestId("correct-original")).toHaveTextContent(
        telugu ? MINE_TE() : MINE_EN,
      );
      const box = within(dialog).getByTestId("dispense-acidifier-ack");
      expect(
        within(dialog).getByText(
          telugu
            ? `ఇది నిజంగానే ${pen("te")} దొడ్డికి పెట్టాం: అయినా సవరణ సేవ్ చేయండి.`
            : "It was really fed to Breeding: save the correction anyway.",
        ),
      ).toBeInTheDocument();
      await submit(user, dialog, "correction", telugu);
      expect(
        await within(dialog).findByText(
          telugu
            ? "ఈ సవరణ సేవ్ చేయాలంటే నిర్ధారణ పెట్టెను టిక్ చేయండి."
            : "Tick the confirmation to save this correction.",
        ),
      ).toBeInTheDocument();
      captured.push(dialog.textContent ?? "");
      expect(voidWrites).toHaveLength(1);
      await user.click(box);
      await submit(user, dialog, "correction", telugu);
      await waitFor(() => expect(voidWrites).toHaveLength(2));
      expect(voidWrites[1].body).toMatchObject({ replacement: { acidifier_acknowledged: true } });
      expect(voidWrites[1].key).not.toBe(voidWrites[0].key);
      await waitFor(() =>
        expect(toast.success).toHaveBeenCalledWith(expect.any(String), { scope: ENTRY_SCOPE }),
      );
      expect(dispenseBodies).toHaveLength(0);
    },
  );
});

describe("P-16 with the catalog loaded, the correction's tick box is its own", () => {
  const CATALOG = {
    recipes: [
      { id: 1, code: "MAINTENANCE_75_25", name: "Maintenance 75:25", description: null, lines: [], urinary_acidifier: false },
      { id: 2, code: "FATTENING_50_50", name: "Fattening 50:50", description: null, lines: [], urinary_acidifier: true },
    ],
    allocation: [],
    acidifier_caution_buckets: ["BREEDING"],
  };
  const TAGGED = "Fattening 50:50 — contains ammonium chloride, not for does";
  const TAGGED_TE = `Fattening 50:50 — ${te["feeding.dispense.acidifierTag"]}`;

  beforeEach(() => {
    server.use(http.get("/api/feeding/recipes", () => HttpResponse.json(CATALOG)));
  });

  it.each([false, true])("from Today's entries (telugu: %s): no void before the tick, one after", async (telugu) => {
    kind = "correction";
    servePlans(plan([mine()], [LINE, MALES]));
    serveVoids(() => voided(1, 3));
    const user = userEvent.setup();
    await renderPage({ telugu });
    const dialog = await openFor(user, "correction", 1, telugu);
    await user.click(within(dialog).getAllByRole("combobox")[2]);
    await user.click(await screen.findByRole("option", { name: telugu ? TAGGED_TE : TAGGED }));
    await within(dialog).findByTestId("dispense-acidifier-warning");
    captured.push(dialog.textContent ?? "");
    await submit(user, dialog, "correction", telugu);
    expect(
      await within(dialog).findByText(
        telugu ? "ఈ సవరణ సేవ్ చేయాలంటే నిర్ధారణ పెట్టెను టిక్ చేయండి." : "Tick the confirmation to save this correction.",
      ),
    ).toBeInTheDocument();
    captured.push(dialog.textContent ?? "");
    expect(voidWrites).toHaveLength(0);
    await user.click(within(dialog).getByTestId("dispense-acidifier-ack"));
    await submit(user, dialog, "correction", telugu);
    await waitFor(() => expect(voidWrites).toHaveLength(1));
    expect(dispenseBodies).toHaveLength(0);
  });

  it("from Dispensing history: the same correction words", async () => {
    kind = "correction";
    const old = entry(5, 3, { date: YESTERDAY });
    servePlans(plan([], [LINE, MALES]));
    server.use(
      http.get("/api/feeding/records", () =>
        HttpResponse.json({ records: [old], total: 1, limit: 50, offset: 0 }),
      ),
    );
    serveVoids(() => voided(5, 3));
    const user = userEvent.setup();
    await renderPage();
    await user.click((await screen.findAllByTestId("history-correct-5"))[0]);
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    await user.click(within(dialog).getAllByRole("combobox")[2]);
    await user.click(await screen.findByRole("option", { name: TAGGED }));
    expect(
      within(dialog).getByText("It was really fed to Breeding: save the correction anyway."),
    ).toBeInTheDocument();
    captured.push(dialog.textContent ?? "");
    await submit(user, dialog, "correction");
    expect(await within(dialog).findByText("Tick the confirmation to save this correction.")).toBeInTheDocument();
    captured.push(dialog.textContent ?? "");
    expect(voidWrites).toHaveLength(0);
  });

  it("a new entry in the same pen keeps the Record words", async () => {
    kind = "new";
    servePlans(plan([], [LINE, MALES]));
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openFor(user, "new");
    await user.click(within(dialog).getAllByRole("combobox")[2]);
    await user.click(await screen.findByRole("option", { name: TAGGED }));
    expect(within(dialog).getByText("It was really fed to Breeding: record it anyway.")).toBeInTheDocument();
    await typeQty(user, dialog, "2");
    await submit(user, dialog, "new");
    expect(await within(dialog).findByText("Tick the confirmation to record this feed.")).toBeInTheDocument();
    expect(dispenseBodies).toHaveLength(0);
  });
});

// ---------------------------------------------------------------------------
// P-17, P-18, P-19, P-23, P-24: what a correction's answer proves
// ---------------------------------------------------------------------------
describe("a correction's answer, read for what it proves", () => {
  beforeEach(() => {
    kind = "correction";
    servePlans(plan([mine()]));
  });

  /** Correct my 3 kg entry to 8 kg; with `close`, Escape while the void is
   *  held, then let it answer. */
  async function correctTo8({ close, telugu = false }: { close: boolean; telugu?: boolean }) {
    const user = userEvent.setup();
    const rendered = await renderPage({ telugu });
    const dialog = await openFor(user, "correction", 1, telugu);
    await typeQty(user, dialog, "8", telugu);
    await submit(user, dialog, "correction", telugu);
    await waitFor(() => expect(voidWrites.length).toBeGreaterThan(0));
    if (close) await closeDialog(user);
    releaseVoids();
    return { user, dialog, ...rendered };
  }

  const STALE = [
    "Idempotency-Key was already used with a different request",
    "Idempotency result is incomplete; retry with a new key",
    "This Idempotency-Key recorded a response from an older API version; retry with a new key",
  ];
  const UNKNOWN: [string, () => Response][] = [
    ["401 (the session renewed, the retry 401 again)", () => HttpResponse.json({ detail: "Not authenticated" }, { status: 401 })],
    ["404", () => HttpResponse.json({ detail: "Feeding record not found" }, { status: 404 })],
    ["408", () => HttpResponse.json({ detail: "Request Timeout" }, { status: 408 })],
    ...STALE.map((detail): [string, () => Response] => [
      `409 STALE_STATE (${detail})`,
      () => HttpResponse.json({ detail, code: "STALE_STATE_CONFLICT" }, { status: 409 }),
    ]),
    ["425", () => HttpResponse.json({ detail: "Too Early" }, { status: 425 })],
    [
      "429",
      () =>
        HttpResponse.json(
          { detail: "Too many requests", code: "RATE_LIMITED" },
          { status: 429, headers: { "Retry-After": "1" } },
        ),
    ],
    ["500", () => HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 })],
    ["503", () => HttpResponse.json({ detail: "Service Unavailable" }, { status: 503 })],
    ["no answer", () => HttpResponse.error()],
  ];

  it.each(UNKNOWN)("P-17 %s after the dialog closed: may not have been saved", async (_name, answer) => {
    serveVoidsHeld(true, answer);
    await correctTo8({ close: true });
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    expect(errorCalls()[0]).toEqual([MAYBE_GONE, { scope: ENTRY_SCOPE }]);
    expect(String(errorCalls()[0][0])).not.toContain("still recorded as it was");
    // The entries are fetched again, so they show whether it saved.
    await waitFor(() => expect(planFetches).toBeGreaterThan(1));
    expect(dispenseBodies).toHaveLength(0);
  });

  it("P-18 409 STANDING_QUOTA after the dialog closed: refused, still recorded, with the reason", async () => {
    serveVoidsHeld(true, () =>
      HttpResponse.json(
        {
          detail:
            "Too many idempotent mutations are still inside their retention window for this account — retry later as earlier records expire",
          code: "STANDING_QUOTA_CONFLICT",
        },
        { status: 409 },
      ),
    );
    await correctTo8({ close: true });
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    expect(errorCalls()[0]).toEqual([
      `Not corrected: ${MINE_EN} is still recorded as it was. ${en["serverErrors.quotaExceeded"]} To correct it, press Correct on that entry again.`,
      { scope: ENTRY_SCOPE },
    ]);
  });

  it.each([true, false])(
    "P-18 409 already cancelled (dialog closed: %s): changed nothing, never 'Not corrected'",
    async (close) => {
      serveVoidsHeld(true, () =>
        HttpResponse.json(
          { detail: "This feeding entry was already cancelled", code: "LIFECYCLE_CONFLICT" },
          { status: 409 },
        ),
      );
      const { dialog } = await correctTo8({ close });
      await waitFor(() => expect(errorCalls()).toHaveLength(1));
      if (!close) captured.push(dialog.textContent ?? "");
      expect(errorCalls()[0]).toEqual([ALREADY_CANCELLED, { scope: ENTRY_SCOPE }]);
      expect(String(errorCalls()[0][0])).not.toMatch(/Not corrected|still recorded/);
      await waitFor(() => expect(planFetches).toBeGreaterThan(1));
    },
  );

  it("P-19 403 with the dialog open: the reason, the entry unchanged, no step", async () => {
    serveVoids(() =>
      HttpResponse.json(
        {
          detail:
            "Only a manager can cancel another worker's feeding entry or one from an earlier day",
        },
        { status: 403 },
      ),
    );
    const { dialog } = await correctTo8({ close: false });
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    captured.push(dialog.textContent ?? "");
    expect(errorCalls()[0]).toEqual([
      `Not corrected: ${MINE_EN} is still recorded as it was. Only a manager can cancel another worker's entry or one from an earlier day.`,
      { scope: ENTRY_SCOPE },
    ]);
  });

  it.each([false, true])("P-19 a short mix with the dialog open (telugu: %s): in the dialog, framed as a correction", async (telugu) => {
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
    const { dialog } = await correctTo8({ close: false, telugu });
    const box = await within(dialog).findByTestId("dispense-shortage");
    captured.push(dialog.textContent ?? "");
    expect(box).toHaveTextContent(
      telugu
        ? `సవరణ సేవ్ కాలేదు: ${MINE_TE()} ముందు ఉన్నట్టే నమోదై ఉంది. Maintenance 75:25 3.0 కిలోలు మాత్రమే కలిపి ఉంది; దీనికి 8.0 కిలోలు కావాలి. ముందుగా ఇంకా కలపండి.`
        : `Not corrected: ${MINE_EN} is still recorded as it was. Only 3.0 kg of Maintenance 75:25 is mixed; this needs 8.0 kg. Mix more first.`,
    );
    expect(within(dialog).getByTestId("dispense-mix-feed")).toBeInTheDocument();
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("P-23 an unknown answer in the open dialog, then Save correction again: the same key, one success", async () => {
    serveVoids(
      () => HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 }),
      () => voided(1, 8),
    );
    const { user, dialog } = await correctTo8({ close: false });
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    captured.push(dialog.textContent ?? "");
    expect(errorCalls()[0]).toEqual([MAYBE_DIALOG, { scope: ENTRY_SCOPE }]);
    await waitFor(() => expect(planFetches).toBeGreaterThan(1));
    await submit(user, dialog, "correction");
    await waitFor(() => expect(voidWrites).toHaveLength(2));
    expect(voidWrites[1].key).toBe(voidWrites[0].key);
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(expect.any(String), { scope: ENTRY_SCOPE }),
    );
    expect(toast.success).toHaveBeenCalledTimes(1);
    expect(dispenseBodies).toHaveLength(0);
  });

  it.each([
    ["200", () => voided(1, 8)],
    ["500", () => HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 })],
  ] as [string, () => Response][])(
    "P-24 a farm switch after the correction was sent (%s): it went to its own farm; farm 2 hears nothing",
    async (_name, answer) => {
      serveVoidsHeld(true, answer);
      const user = userEvent.setup();
      await renderPage();
      const dialog = await openFor(user, "correction");
      await typeQty(user, dialog, "8");
      await submit(user, dialog, "correction");
      await waitFor(() => expect(voidWrites).toHaveLength(1));
      try {
        act(() => selectFarm(TEST_FARMS[0].id + 1));
        releaseVoids();
        await new Promise((resolve) => setTimeout(resolve, 300));
        expect(voidWrites.map((write) => write.farmId)).toEqual([FARM]);
        expect(toast.error).not.toHaveBeenCalled();
        expect(toast.success).not.toHaveBeenCalled();
      } finally {
        act(() => selectFarm(TEST_FARMS[0].id));
      }
    },
  );
});

// ---------------------------------------------------------------------------
// P-20: an entry from an earlier day is named with its date
// ---------------------------------------------------------------------------
describe("P-20 a history entry from an earlier day is named with its date", () => {
  const old = entry(5, 3, { date: YESTERDAY });

  beforeEach(() => {
    kind = "correction";
    servePlans(plan([]));
    server.use(
      http.get("/api/feeding/records", () =>
        HttpResponse.json({ records: [old], total: 1, limit: 50, offset: 0 }),
      ),
    );
  });

  async function correctOld(close: boolean, telugu = false) {
    const user = userEvent.setup();
    await renderPage({ telugu });
    await user.click((await screen.findAllByTestId("history-correct-5"))[0]);
    const dialog = await screen.findByRole("dialog", { name: L[telugu ? "te" : "en"].correctTitle });
    captured.push(dialog.textContent ?? "");
    await typeQty(user, dialog, "4", telugu);
    await submit(user, dialog, "correction", telugu);
    await waitFor(() => expect(voidWrites).toHaveLength(1));
    if (close) await closeDialog(user);
    releaseVoids();
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    return errorCalls()[0];
  }

  const refused403 = () =>
    HttpResponse.json(
      { detail: "Only a manager can cancel another worker's feeding entry or one from an earlier day" },
      { status: 403 },
    );

  it.each([false, true])("closed 403 (telugu: %s)", async (telugu) => {
    serveVoidsHeld(true, refused403);
    const [text, options] = await correctOld(true, telugu);
    const label = telugu
      ? `${MINE_TE()}, ${formatDate(YESTERDAY, "te")}`
      : `${MINE_EN}, ${formatDate(YESTERDAY, "en")}`;
    expect(options).toEqual({ scope: "feeding:entry:5" });
    expect(String(text)).toContain(label);
    expect(String(text)).toContain(telugu ? "ముందు ఉన్నట్టే నమోదై ఉంది" : "is still recorded as it was");
  });

  it.each([false, true])("closed 500 (telugu: %s)", async (telugu) => {
    serveVoidsHeld(true, () => HttpResponse.json({ detail: "boom" }, { status: 500 }));
    const [text] = await correctOld(true, telugu);
    const label = telugu
      ? `${MINE_TE()}, ${formatDate(YESTERDAY, "te")}`
      : `${MINE_EN}, ${formatDate(YESTERDAY, "en")}`;
    expect(String(text)).toContain(label);
    expect(String(text)).toContain(telugu ? "సేవ్ అయ్యిందో లేదో తెలియలేదు" : "may not have been saved");
  });

  it("open 403: the same date label as the history Correct button", async () => {
    serveVoids(refused403);
    const [text, options] = await correctOld(false);
    expect(options).toEqual({ scope: "feeding:entry:5" });
    expect(text).toBe(
      `Not corrected: ${MINE_EN}, ${formatDate(YESTERDAY, "en")} is still recorded as it was. Only a manager can cancel another worker's entry or one from an earlier day.`,
    );
    const button = screen.getAllByTestId("history-correct-5")[0];
    expect(button).toHaveAccessibleName(`Correct: ${MINE_EN}, ${formatDate(YESTERDAY, "en")}`);
  });

  it("today's entry is named without a date", async () => {
    servePlans(plan([mine()]));
    serveVoidsHeld(true, refused403);
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openFor(user, "correction");
    await typeQty(user, dialog, "4");
    await submit(user, dialog, "correction");
    await waitFor(() => expect(voidWrites).toHaveLength(1));
    await closeDialog(user);
    releaseVoids();
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    expect(String(errorCalls()[0][0])).toMatch(
      new RegExp(`^Not corrected: ${MINE_EN} is still recorded as it was\\. `),
    );
  });
});

// ---------------------------------------------------------------------------
// P-26: my own earlier correction saved, its answer lost
// ---------------------------------------------------------------------------
describe("P-26 an earlier correction of mine that saved, though its answer was lost", () => {
  beforeEach(() => {
    kind = "correction";
  });

  /** The server's records, changed by the void handler as the API would. */
  function serveFarm() {
    let records: Entry[] = [mine()];
    let firstKey: string | null = null;
    servePlans(() => HttpResponse.json(planBody([LINE], records)));
    server.use(
      http.post("/api/feeding/records/:id/void", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        const write = {
          path: "void",
          farmId: request.headers.get("X-Farm-Id"),
          key: request.headers.get("Idempotency-Key"),
          body,
        };
        voidWrites.push(write);
        writes.push(write);
        // The first send commits, and its answer is lost; so is the answer
        // to the client's automatic replay of it (the same key).
        if (firstKey === null) {
          firstKey = write.key;
          const replacement = body.replacement as Record<string, unknown>;
          records = [
            entry(1, 3, {
              voided_at: "2026-12-08T03:31:00",
              void_reason: "Entered by mistake",
              replaced_by_id: 99,
            }),
            entry(99, Number(replacement.qty_kg)),
          ];
          return HttpResponse.error();
        }
        if (write.key === firstKey) return HttpResponse.error();
        return HttpResponse.json(
          { detail: "This feeding entry was already cancelled", code: "LIFECYCLE_CONFLICT" },
          { status: 409 },
        );
      }),
    );
  }

  it("the second press, past the 2-minute key, is told the entry was already cancelled", async () => {
    serveFarm();
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openFor(user, "correction");
    await typeQty(user, dialog, "8");
    await submit(user, dialog, "correction");
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    expect(errorCalls()[0]).toEqual([MAYBE_DIALOG, { scope: ENTRY_SCOPE }]);
    captured.push(dialog.textContent ?? "");
    const sentFirst = voidWrites.length;
    await waitFor(() => expect(planFetches).toBeGreaterThan(1));

    waitOnScreen(121_000);
    const fetchesBefore = planFetches;
    await submit(user, dialog, "correction");
    await waitFor(() => expect(errorCalls()).toHaveLength(2));
    expect(planFetches).toBeGreaterThan(fetchesBefore);
    expect(within(dialog).queryByTestId("dispense-over-plan")).toBeNull();
    expect(voidWrites.length).toBe(sentFirst + 1);
    expect(voidWrites.at(-1)?.key).not.toBe(voidWrites[0].key);
    expect(errorCalls()[1]).toEqual([ALREADY_CANCELLED, { scope: ENTRY_SCOPE }]);
    await waitFor(() => expect(screen.getByTestId("entry-99")).toHaveTextContent("8.0"));
    expect(screen.getByTestId("entry-1")).toHaveAttribute("data-voided", "true");
    expect(dispenseBodies).toHaveLength(0);
  });

  it("an amount over the plan is measured against the entry as the fresh plan shows it", async () => {
    serveFarm();
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openFor(user, "correction");
    await typeQty(user, dialog, "8");
    await submit(user, dialog, "correction");
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    await waitFor(() => expect(planFetches).toBeGreaterThan(1));

    waitOnScreen(121_000);
    await typeQty(user, dialog, "25");
    await submit(user, dialog, "correction");
    // Entry 1 is already cancelled in the fresh plan: 8 kg (entry 99) of 20
    // is recorded, so 12 kg is left (the stale entry would have said 15).
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    captured.push(dialog.textContent ?? "");
    expect(warning).toHaveTextContent(
      "Leaving this entry out, only 12.0 kg of this shift's plan is left. Correct it to 25.0 kg?",
    );
    await user.click(within(warning).getByRole("button", { name: "Yes, correct it to 25.0 kg" }));
    await waitFor(() => expect(errorCalls()).toHaveLength(2));
    expect(errorCalls()[1]).toEqual([ALREADY_CANCELLED, { scope: ENTRY_SCOPE }]);
    expect(dispenseBodies).toHaveLength(0);
  });
});

// ---------------------------------------------------------------------------
// P-25: a new entry's refusals keep their base words
// ---------------------------------------------------------------------------
describe("P-25 a new entry's refusals are unchanged", () => {
  beforeEach(() => {
    kind = "new";
    servePlans(plan([]));
  });

  it("a 500, the dialog open: the server's words, scoped to the dispense", async () => {
    server.use(
      http.post("/api/feeding/dispense", () =>
        HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 }),
      ),
    );
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openFor(user, "new");
    await typeQty(user, dialog, "8");
    await submit(user, dialog, "new");
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    expect(errorCalls()[0][1]).toEqual({ scope: DISPENSE_SCOPE });
    expect(within(dialog).queryByTestId("dispense-over-plan")).toBeNull();
  });

  it("the acidifier refusal, the dialog closed: the server's sentence, scoped to the dispense", async () => {
    server.use(
      http.get("/api/feeding/recipes", () =>
        HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 }),
      ),
    );
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.post("/api/feeding/dispense", async () => {
        dispenseBodies.push({});
        await gate;
        return HttpResponse.json(
          { detail: ACIDIFIER_FOR_DOES_DETAIL, code: "VALIDATION_ERROR" },
          { status: 422 },
        );
      }),
    );
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openFor(user, "new");
    await typeQty(user, dialog, "8");
    await submit(user, dialog, "new");
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    await closeDialog(user);
    release();
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    expect(errorCalls()[0]).toEqual([en["serverErrors.acidifierForDoes"], { scope: DISPENSE_SCOPE }]);
  });

  it("a short mix, the dialog closed: the bare shortage sentence", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.post("/api/feeding/dispense", async () => {
        dispenseBodies.push({});
        await gate;
        return HttpResponse.json(
          {
            detail: "MAINTENANCE_75_25: need 8.000 kg ready feed, have 3.000 kg",
            reason: "FEED_SHORTAGE",
            params: { recipe_code: "MAINTENANCE_75_25", needed_kg: 8, available_kg: 3 },
          },
          { status: 400 },
        );
      }),
    );
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openFor(user, "new");
    await typeQty(user, dialog, "8");
    await submit(user, dialog, "new");
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    await closeDialog(user);
    release();
    await waitFor(() => expect(errorCalls()).toHaveLength(1));
    expect(errorCalls()[0]).toEqual([
      "Only 3.0 kg of Maintenance 75:25 is mixed; this needs 8.0 kg. Mix more first.",
      { scope: DISPENSE_SCOPE },
    ]);
  });
});
