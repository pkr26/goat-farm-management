/**
 * feeding-fu-04: feeding page polish.
 *
 * 1. The over-plan question named the shift's REMAINING plan "the plan":
 *    20 kg planned, 15 kg recorded and 8 kg typed read "more than the plan
 *    (5.0 kg)". It now says how much of the shift's plan is left, and a
 *    shift already recorded in full says so.
 * 2. The check read the cached plan: an entry made on another device moments
 *    earlier was not counted. A plan older than 30 s is fetched again first;
 *    a failed or hung fetch never blocks the save.
 * 3. The fixed-ration warning told everyone to "check the ration"; only
 *    feeding.rations holders can change it, so the crew is told to tell the
 *    farm manager.
 * 4. The automatic ration's status said "no weighed adult or weaned animal"
 *    to a pen whose weighed kid was weaned early (the line's mean weight
 *    counts only animals 60 days or older).
 * 5. After the API refused an ammonium-chloride ration for a doe pen (422),
 *    the warning and the tick appeared but the ration's option did not carry
 *    the acidifier tag nor move last.
 * 6. Today's entries' Undo and Correct buttons say which entry they act on.
 *
 * Round 2: a farm switch or sign-out while the over-plan check fetched the
 * plan again dropped the entry without a word; the feeder is now told.
 *
 * Round 3 (and the port): a correction is never answered with "record it
 * again" or "Record {qty} kg?": its question asks to correct the entry, and
 * its failures say the entry is unchanged (or that the outcome is unknown,
 * or that it was already cancelled) and point back to Correct. Every built
 * message is checked in save-messages.test.ts and the exits matrix in
 * page.feeding-fu-04.corrections.test.tsx.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { QueryObserver } from "@tanstack/react-query";
import { useEffect } from "react";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, delay, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { getFeedingTodayApiFeedingPlanGetQueryKey } from "@/api/generated/endpoints";
import { setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { enumLabel } from "@/lib/enum-labels";
import { farmToday } from "@/lib/format";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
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

/** The seeded presets' feeding-relevant bundles (backend app/permissions.py). */
const FEEDER = ["dashboard.view", "feeding.view", "feeding.manage", "buckets.view", "tasks.view"];
const MANAGER = [...FEEDER, "animals.view", "feeding.rations"];

// 20 does in Breeding on 2.5 kg/head: 50 kg a day, 20 kg in the morning.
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
    date: farmToday(),
    shift: "MORNING",
    bucket: "BREEDING",
    recipe_code: "MAINTENANCE_75_25",
    qty_kg: qty,
    created_at: "2026-12-08T01:00:00",
    created_by_id: TEST_USER.id,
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
let planFetches: number;
/** How many plan fetches had been made when each dispense was posted. */
let planFetchesAtDispense: number[];

beforeEach(() => {
  dispenseBodies = [];
  planFetches = 0;
  planFetchesAtDispense = [];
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
      planFetchesAtDispense.push(planFetches);
      return HttpResponse.json(entry(50, Number(body.qty_kg)), { status: 201 });
    }),
  );
});

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  vi.useRealTimers();
});

/** The plan the page fetches, one answer per fetch (the last one repeats). */
function servePlans(...answers: Array<() => Response | Promise<Response>>) {
  server.use(
    http.get("/api/feeding/plan", () => {
      const answer = answers[Math.min(planFetches, answers.length - 1)];
      planFetches += 1;
      return answer();
    }),
  );
}

const plan = (entries: Entry[], lines: unknown[] = [LINE]) => () =>
  HttpResponse.json(planBody(lines, entries));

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

async function openDispense(
  user: ReturnType<typeof userEvent.setup>,
  telugu = false,
): Promise<HTMLElement> {
  const name = telugu ? "మేత నమోదు చేయండి" : "Record dispensing";
  await user.click(screen.getByRole("button", { name }));
  return screen.findByRole("dialog", { name });
}

async function record(
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
  kg: string,
  telugu = false,
) {
  await user.type(
    within(dialog).getByLabelText(telugu ? "పరిమాణం (కి.గ్రా) *" : "Quantity (kg) *"),
    kg,
  );
  await user.click(within(dialog).getByRole("button", { name: telugu ? "నమోదు చేయండి" : "Record" }));
}

describe("1. the over-plan question says how much of the shift's plan is left", () => {
  it("20 kg planned, 15 kg recorded, 8 kg typed: only 5.0 kg is left", async () => {
    servePlans(plan([entry(1, 15)]));
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    expect(warning).toHaveTextContent("Only 5.0 kg of this shift's plan is left. Record 8.0 kg?");
    expect(warning).not.toHaveTextContent(/more than the plan/);
    expect(dispenseBodies).toHaveLength(0);
  });

  it("says it in Telugu", async () => {
    servePlans(plan([entry(1, 15)]));
    const user = userEvent.setup();
    await renderPage({ telugu: true });
    const dialog = await openDispense(user, true);
    await record(user, dialog, "8", true);
    expect(await within(dialog).findByTestId("dispense-over-plan")).toHaveTextContent(
      "ఈ షిఫ్ట్ ప్రణాళికలో 5.0 కిలోలు మాత్రమే మిగిలాయి. 8.0 కిలోలు నమోదు చేయాలా?",
    );
  });

  it("a shift already recorded in full asks for the kg MORE, not against a 0.0 kg plan", async () => {
    servePlans(plan([entry(1, 20)]));
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openDispense(user);
    await record(user, dialog, "3");
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    expect(warning).toHaveTextContent(
      "This shift's plan is already recorded in full. Record 3.0 kg more?",
    );
    expect(warning).not.toHaveTextContent(/0\.0 kg/);
    await user.click(within(dialog).getByRole("button", { name: "Yes, record 3.0 kg" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0].qty_kg).toBe(3);
  });

  it("an over-recorded shift reads the same in Telugu", async () => {
    servePlans(plan([entry(1, 22)]));
    const user = userEvent.setup();
    await renderPage({ telugu: true });
    const dialog = await openDispense(user, true);
    await record(user, dialog, "3", true);
    expect(await within(dialog).findByTestId("dispense-over-plan")).toHaveTextContent(
      "ఈ షిఫ్ట్ ప్రణాళిక మొత్తం ఇప్పటికే నమోదైంది. ఇంకా 3.0 కిలోలు నమోదు చేయాలా?",
    );
  });
});

describe("2. the over-plan check counts what other devices recorded", () => {
  /** Age the cached plan past the 30 s the check trusts it for. */
  function ageCachedPlan(queryClient: ReturnType<typeof renderWithProviders>["queryClient"]) {
    const key = getFeedingTodayApiFeedingPlanGetQueryKey();
    act(() => {
      queryClient.setQueryData(key, queryClient.getQueryData(key), {
        updatedAt: Date.now() - 31_000,
      });
    });
  }

  it("fetches a plan older than 30 s again, and asks against the fresh one", async () => {
    // Loaded with nothing recorded; meanwhile another device recorded 15 kg.
    servePlans(plan([]), plan([entry(1, 15, { created_by_id: TEST_USER.id + 3 })]));
    const user = userEvent.setup();
    const { queryClient } = await renderPage();
    expect(planFetches).toBe(1);
    ageCachedPlan(queryClient);

    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    // Against the cached 20 kg, 8 kg is well within 1.5x and would be saved.
    expect(await within(dialog).findByTestId("dispense-over-plan")).toHaveTextContent(
      "Only 5.0 kg of this shift's plan is left. Record 8.0 kg?",
    );
    expect(planFetches).toBe(2);
    expect(dispenseBodies).toHaveLength(0);

    // The plan was just fetched: Yes records without fetching again.
    await user.click(within(dialog).getByRole("button", { name: "Yes, record 8.0 kg" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0].qty_kg).toBe(8);
    expect(planFetchesAtDispense).toEqual([2]);
  });

  it("trusts a plan fetched within 30 s and does not fetch it again", async () => {
    servePlans(plan([]), plan([entry(1, 15)]));
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    // Only the page's own load came before the POST (the save's refresh
    // comes after it).
    expect(planFetchesAtDispense).toEqual([1]);
    expect(dispenseBodies[0].qty_kg).toBe(8);
  });

  it("asks again when the plan changed between the question and Yes", async () => {
    servePlans(
      plan([]),
      plan([entry(1, 15, { created_by_id: TEST_USER.id + 3 })]),
      plan([entry(1, 15, { created_by_id: TEST_USER.id + 3 }), entry(2, 5, { created_by_id: TEST_USER.id + 3 })]),
    );
    const user = userEvent.setup();
    const { queryClient } = await renderPage();
    ageCachedPlan(queryClient);
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    expect(await within(dialog).findByTestId("dispense-over-plan")).toHaveTextContent(
      "Only 5.0 kg of this shift's plan is left. Record 8.0 kg?",
    );

    // The worker reads it for more than 30 s; the rest is fed elsewhere.
    ageCachedPlan(queryClient);
    await user.click(within(dialog).getByRole("button", { name: "Yes, record 8.0 kg" }));
    expect(
      await within(dialog).findByText(
        "This shift's plan is already recorded in full. Record 8.0 kg more?",
      ),
    ).toBeInTheDocument();
    expect(dispenseBodies).toHaveLength(0);

    await user.click(within(dialog).getByRole("button", { name: "Yes, record 8.0 kg" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(planFetchesAtDispense).toEqual([3]);
  });

  it("saves against the cached plan when the fresh fetch fails", async () => {
    servePlans(plan([]), () =>
      HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 }),
    );
    const user = userEvent.setup();
    const { queryClient } = await renderPage();
    ageCachedPlan(queryClient);
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    // The failed fetch came first; the cached 20 kg plan let 8 kg through.
    expect(planFetchesAtDispense).toEqual([2]);
    expect(dispenseBodies[0].qty_kg).toBe(8);
  });

  it("does not hold the save for a plan fetch that never answers", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    servePlans(plan([]), async () => {
      await delay("infinite");
      return HttpResponse.json({});
    });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const { queryClient } = await renderPage();
    ageCachedPlan(queryClient);
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    await waitFor(() => expect(planFetches).toBe(2));
    expect(dispenseBodies).toHaveLength(0);
    await act(() => vi.advanceTimersByTimeAsync(5_000));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0].qty_kg).toBe(8);
  });

  describe("an over-plan answer that lands after the dialog is gone", () => {
    // The fresh fetch can take seconds on a rural line, and closing the
    // dialog mid-save stays allowed (page.races.test.tsx). The question then
    // has nowhere to show: the feeder is told the entry was NOT recorded.
    const SCOPE = `feeding:dispense:${farmToday()}:MORNING:BREEDING:MAINTENANCE_75_25`;

    /** A plan answer held until `release` is called. */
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

    const elsewhere = { created_by_id: TEST_USER.id + 3 };

    it("closed with Escape while the plan was fetched again: a toast says it was not recorded, and why", async () => {
      const fresh = heldPlan([entry(1, 15, elsewhere)]);
      servePlans(plan([]), fresh.answer);
      const user = userEvent.setup();
      const { queryClient } = await renderPage();
      ageCachedPlan(queryClient);
      const dialog = await openDispense(user);
      await record(user, dialog, "8");
      await waitFor(() => expect(planFetches).toBe(2));
      expect(within(dialog).getByRole("button", { name: "Recording…" })).toBeDisabled();

      await user.keyboard("{Escape}");
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      fresh.release();

      await waitFor(() =>
        expect(toast.error).toHaveBeenCalledWith(
          "Not recorded: only 5.0 kg of this shift's plan is left. If 8.0 kg was really fed, record it again and choose Yes.",
          { scope: SCOPE },
        ),
      );
      await waitFor(() =>
        expect(screen.getByRole("button", { name: "Record dispensing" })).toBeEnabled(),
      );
      expect(dispenseBodies).toHaveLength(0);
      expect(toast.success).not.toHaveBeenCalled();

      // Opening the form again starts clean: no stale question from before.
      const again = await openDispense(user);
      expect(within(again).queryByTestId("dispense-over-plan")).not.toBeInTheDocument();
    });

    it("says it in Telugu for a shift already recorded in full", async () => {
      const fresh = heldPlan([entry(1, 20, elsewhere)]);
      servePlans(plan([]), fresh.answer);
      const user = userEvent.setup();
      const { queryClient } = await renderPage({ telugu: true });
      ageCachedPlan(queryClient);
      const dialog = await openDispense(user, true);
      await record(user, dialog, "3", true);
      await waitFor(() => expect(planFetches).toBe(2));
      await user.keyboard("{Escape}");
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      fresh.release();

      await waitFor(() =>
        expect(toast.error).toHaveBeenCalledWith(
          "నమోదు కాలేదు: ఈ షిఫ్ట్ ప్రణాళిక మొత్తం ఇప్పటికే నమోదైంది. నిజంగానే ఇంకా 3.0 కిలోలు పెట్టి ఉంటే, మళ్లీ నమోదు చేసి ‘అవును’ నొక్కండి.",
          { scope: SCOPE },
        ),
      );
      expect(dispenseBodies).toHaveLength(0);
    });

    it("a correction closed mid-fetch is reported against the entry it would have corrected", async () => {
      // Mine: 3 kg. Meanwhile another device recorded 15 kg of the same shift.
      const mine = entry(1, 3);
      const fresh = heldPlan([mine, entry(2, 15, elsewhere)]);
      servePlans(plan([mine]), fresh.answer);
      let voids = 0;
      server.use(
        http.post("/api/feeding/records/:id/void", () => {
          voids += 1;
          return HttpResponse.json({ detail: "not expected" }, { status: 500 });
        }),
      );
      const user = userEvent.setup();
      const { queryClient } = await renderPage();
      ageCachedPlan(queryClient);
      await user.click(screen.getByTestId("entry-correct-1"));
      const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
      const qty = within(dialog).getByLabelText("Quantity (kg) *");
      await user.clear(qty);
      await user.type(qty, "8");
      await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
      await waitFor(() => expect(planFetches).toBe(2));
      await user.keyboard("{Escape}");
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      fresh.release();

      // The cached plan left 20 kg for the corrected 8 kg; the fresh one 5.
      // Round 3: the 3 kg entry is still recorded, so the toast says so and
      // sends the manager back to Correct. "Record it again" would add 8 kg
      // beside the uncorrected 3 kg and count those 3 kg twice.
      await waitFor(() =>
        expect(toast.error).toHaveBeenCalledWith(
          "Not corrected: 3.0 kg Maintenance 75:25 → Breeding, Morning is still recorded as it was. Leaving it out, only 5.0 kg of this shift's plan is left. If 8.0 kg was really fed instead, press Correct on that entry again and choose Yes.",
          { scope: "feeding:entry:1" },
        ),
      );
      const [message] = vi.mocked(toast.error).mock.calls[0];
      expect(String(message)).not.toMatch(/record it again|Not recorded|kg more/i);
      expect(voids).toBe(0);
      expect(toast.success).not.toHaveBeenCalled();
    });

    it("a correction closed mid-fetch on a shift the others fed in full: Telugu, no 'kg more', no 'record it again'", async () => {
      const mine = entry(1, 3);
      const fresh = heldPlan([mine, entry(2, 20, elsewhere)]);
      servePlans(plan([mine]), fresh.answer);
      const user = userEvent.setup();
      const { queryClient } = await renderPage({ telugu: true });
      ageCachedPlan(queryClient);
      await user.click(screen.getByTestId("entry-correct-1"));
      const dialog = await screen.findByRole("dialog", { name: "నమోదు సరిచేయండి" });
      const qty = within(dialog).getByLabelText("పరిమాణం (కి.గ్రా) *");
      await user.clear(qty);
      await user.type(qty, "4");
      await user.click(within(dialog).getByRole("button", { name: "సవరణ సేవ్ చేయండి" }));
      await waitFor(() => expect(planFetches).toBe(2));
      await user.keyboard("{Escape}");
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      fresh.release();

      const pen = enumLabel("bucket", "BREEDING", "te");
      const shift = enumLabel("shift", "MORNING", "te");
      await waitFor(() =>
        expect(toast.error).toHaveBeenCalledWith(
          `సవరణ సేవ్ కాలేదు: ${pen} — ${shift}: Maintenance 75:25 3.0 కిలోలు ముందు ఉన్నట్టే నమోదై ఉంది. దాన్ని లెక్కలోకి తీసుకోకుండానే ఈ షిఫ్ట్ ప్రణాళిక మొత్తం ఇప్పటికే నమోదైంది. దానికి బదులు నిజంగా 4.0 కిలోలు పెట్టి ఉంటే, ఆ నమోదు దగ్గర మళ్లీ ‘సరిచేయి’ నొక్కి ‘అవును’ నొక్కండి.`,
          { scope: "feeding:entry:1" },
        ),
      );
      const [message] = vi.mocked(toast.error).mock.calls[0];
      expect(String(message)).not.toContain("మళ్లీ నమోదు చేసి");
      expect(String(message)).not.toContain("ఇంకా");
      expect(dispenseBodies).toHaveLength(0);
    });

    it("after the correction's toast, Correct on the same entry asks in the dialog and the Yes saves one correction", async () => {
      const mine = entry(1, 3);
      const fresh = heldPlan([mine, entry(2, 15, elsewhere)]);
      servePlans(plan([mine]), fresh.answer);
      const voidBodies: Record<string, unknown>[] = [];
      server.use(
        http.post("/api/feeding/records/:id/void", async ({ request }) => {
          const body = (await request.json()) as Record<string, unknown>;
          voidBodies.push(body);
          return HttpResponse.json({
            voided: { ...mine, voided_at: "2026-12-08T02:00:00", void_reason: "Entered by mistake" },
            replacement: entry(60, 8),
            restored_kg: 3,
          });
        }),
      );
      const user = userEvent.setup();
      const { queryClient } = await renderPage();
      ageCachedPlan(queryClient);
      await user.click(screen.getByTestId("entry-correct-1"));
      let dialog = await screen.findByRole("dialog", { name: "Correct entry" });
      let qty = within(dialog).getByLabelText("Quantity (kg) *");
      await user.clear(qty);
      await user.type(qty, "8");
      await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
      await waitFor(() => expect(planFetches).toBe(2));
      await user.keyboard("{Escape}");
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      fresh.release();
      await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));

      // Following the toast: Correct on the same entry, not Record dispensing.
      await waitFor(() => expect(screen.getByTestId("entry-correct-1")).toBeEnabled());
      await user.click(screen.getByTestId("entry-correct-1"));
      dialog = await screen.findByRole("dialog", { name: "Correct entry" });
      qty = within(dialog).getByLabelText("Quantity (kg) *");
      await user.clear(qty);
      await user.type(qty, "8");
      await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
      const warning = await within(dialog).findByTestId("dispense-over-plan");
      // The correction's own question (the port): never "Record 8.0 kg?".
      expect(warning).toHaveTextContent(
        "Leaving this entry out, only 5.0 kg of this shift's plan is left. Correct it to 8.0 kg?",
      );
      await user.click(within(warning).getByRole("button", { name: "Yes, correct it to 8.0 kg" }));
      await waitFor(() => expect(voidBodies).toHaveLength(1));
      expect(voidBodies[0]).toMatchObject({ replacement: { qty_kg: 8 } });
      // One correction: the 3 kg entry is replaced, nothing recorded beside it.
      expect(dispenseBodies).toHaveLength(0);
      await waitFor(() =>
        expect(toast.success).toHaveBeenCalledWith(expect.any(String), { scope: "feeding:entry:1" }),
      );
    });

    it("a page left while the plan was fetched again still says so", async () => {
      const fresh = heldPlan([entry(1, 15, elsewhere)]);
      servePlans(plan([]), fresh.answer);
      const user = userEvent.setup();
      const { queryClient, unmount } = await renderPage();
      // The page the feeder moves to still shows today's plan, so leaving
      // this one does not cancel the plan fetch (TanStack Query cancels it
      // only with its last observer; the next test is that case).
      const elsewhereView = new QueryObserver(queryClient, {
        queryKey: getFeedingTodayApiFeedingPlanGetQueryKey(),
        enabled: false,
      });
      const stopWatching = elsewhereView.subscribe(() => {});
      try {
        ageCachedPlan(queryClient);
        const dialog = await openDispense(user);
        await record(user, dialog, "8");
        await waitFor(() => expect(planFetches).toBe(2));

        // The feeder taps another page in the sidebar mid-save.
        unmount();
        fresh.release();

        await waitFor(() =>
          expect(toast.error).toHaveBeenCalledWith(
            "Not recorded: only 5.0 kg of this shift's plan is left. If 8.0 kg was really fed, record it again and choose Yes.",
            { scope: SCOPE },
          ),
        );
        expect(dispenseBodies).toHaveLength(0);
        expect(toast.success).not.toHaveBeenCalled();
      } finally {
        stopWatching();
      }
    });

    it("a page left with nothing else watching the plan: the fetch is cancelled and the cached plan decides, as before", async () => {
      const fresh = heldPlan([entry(1, 15, elsewhere)]);
      servePlans(plan([]), fresh.answer);
      const user = userEvent.setup();
      const { queryClient, unmount } = await renderPage();
      ageCachedPlan(queryClient);
      const dialog = await openDispense(user);
      await record(user, dialog, "8");
      await waitFor(() => expect(planFetches).toBe(2));

      unmount();
      fresh.release();

      // The cached 20 kg allows 8 kg: it is recorded and confirmed, the
      // same as a save the page left before this check fetched anything.
      await waitFor(() => expect(dispenseBodies).toHaveLength(1));
      expect(dispenseBodies[0].qty_kg).toBe(8);
      await waitFor(() => expect(toast.success).toHaveBeenCalled());
      expect(toast.error).not.toHaveBeenCalled();
    });

    it("an entry the fresh plan still allows is recorded even though the dialog was closed, as before", async () => {
      const fresh = heldPlan([entry(1, 5, elsewhere)]);
      servePlans(plan([]), fresh.answer);
      const user = userEvent.setup();
      const { queryClient } = await renderPage();
      ageCachedPlan(queryClient);
      const dialog = await openDispense(user);
      await record(user, dialog, "8");
      await waitFor(() => expect(planFetches).toBe(2));
      await user.keyboard("{Escape}");
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      fresh.release();

      // 15 kg left: 8 kg is within the plan, so it is posted and confirmed.
      await waitFor(() => expect(dispenseBodies).toHaveLength(1));
      expect(dispenseBodies[0].qty_kg).toBe(8);
      await waitFor(() => expect(toast.success).toHaveBeenCalled());
      expect(toast.error).not.toHaveBeenCalled();
    });

    it("with the dialog still open, the question is asked in it and nothing is toasted", async () => {
      const fresh = heldPlan([entry(1, 15, elsewhere)]);
      servePlans(plan([]), fresh.answer);
      const user = userEvent.setup();
      const { queryClient } = await renderPage();
      ageCachedPlan(queryClient);
      const dialog = await openDispense(user);
      await record(user, dialog, "8");
      await waitFor(() => expect(planFetches).toBe(2));
      fresh.release();

      expect(await within(dialog).findByTestId("dispense-over-plan")).toHaveTextContent(
        "Only 5.0 kg of this shift's plan is left. Record 8.0 kg?",
      );
      expect(toast.error).not.toHaveBeenCalled();
      expect(dispenseBodies).toHaveLength(0);
    });
  });

  describe("a farm switch or sign-out while the plan is fetched again (round 2)", () => {
    // Before feeding-fu-04 the POST left in the same tick as Record. The plan
    // fetch now sits between them, and a farm switch or sign-out inside it
    // fences the save: nothing is sent (it would carry the other farm's
    // X-Farm-Id). It used to return silently, so the entry was neither
    // recorded nor reported. The feeder is now told, by the entry.
    const elsewhere = { created_by_id: TEST_USER.id + 3 };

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

    /** Posts and their X-Farm-Id, for both the dispense and the correction. */
    function watchWrites() {
      const farmIds: (string | null)[] = [];
      server.use(
        http.post("/api/feeding/dispense", async ({ request }) => {
          farmIds.push(request.headers.get("X-Farm-Id"));
          const body = (await request.json()) as Record<string, unknown>;
          dispenseBodies.push(body);
          return HttpResponse.json(entry(50, Number(body.qty_kg)), { status: 201 });
        }),
        http.post("/api/feeding/records/:id/void", ({ request }) => {
          farmIds.push(request.headers.get("X-Farm-Id"));
          return HttpResponse.json({ detail: "not expected" }, { status: 500 });
        }),
      );
      return farmIds;
    }

    /** The app's own farm switcher (AuthState.selectFarm), as the header's
     *  farm menu calls it: cancel the queries, clear them, then switch. */
    let selectFarm: (farmId: number) => void = () => {};
    function FarmMenu() {
      const { selectFarm: select } = useAuth();
      useEffect(() => {
        selectFarm = select;
      });
      return null;
    }

    it("switched farms with the app's farm menu: nothing is posted, and a toast names the entry not recorded", async () => {
      const farmIds = watchWrites();
      // Nothing recorded either way: without the switch, 8 kg would be saved.
      const fresh = heldPlan([]);
      servePlans(plan([]), fresh.answer);
      const user = userEvent.setup();
      const { queryClient } = renderWithProviders(
        <LanguageProvider>
          <FeedingPage />
          <FarmMenu />
        </LanguageProvider>,
      );
      await screen.findAllByText("Maintenance 75:25");
      ageCachedPlan(queryClient);
      const dialog = await openDispense(user);
      await record(user, dialog, "8");
      await waitFor(() => expect(planFetches).toBe(2));
      await user.keyboard("{Escape}");
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      try {
        act(() => selectFarm(TEST_FARMS[0].id + 1));
        fresh.release();

        await waitFor(() =>
          expect(toast.error).toHaveBeenCalledWith(
            "Not recorded: 8.0 kg Maintenance 75:25 → Breeding, Morning. The farm changed (or you signed out) before it was saved. Open that farm again and record it there.",
          ),
        );
        await new Promise((resolve) => setTimeout(resolve, 200));
        expect(farmIds).toEqual([]);
        expect(dispenseBodies).toHaveLength(0);
        expect(toast.success).not.toHaveBeenCalled();
        expect(toast.error).toHaveBeenCalledTimes(1);
      } finally {
        act(() => selectFarm(TEST_FARMS[0].id));
      }
    });

    it("signed out mid-fetch (the session teardown clears the farm): the same toast, nothing posted", async () => {
      const farmIds = watchWrites();
      const fresh = heldPlan([]);
      servePlans(plan([]), fresh.answer);
      const user = userEvent.setup();
      const { queryClient } = await renderPage();
      ageCachedPlan(queryClient);
      const dialog = await openDispense(user);
      await record(user, dialog, "8");
      await waitFor(() => expect(planFetches).toBe(2));
      try {
        // clearSession's farm step (auth-context.tsx): the farm epoch moves.
        act(() => setCurrentFarmId(null));
        fresh.release();

        await waitFor(() =>
          expect(toast.error).toHaveBeenCalledWith(
            expect.stringMatching(/^Not recorded: 8\.0 kg Maintenance 75:25 → Breeding, Morning\. /),
          ),
        );
        expect(farmIds).toEqual([]);
        expect(toast.success).not.toHaveBeenCalled();
      } finally {
        act(() => setCurrentFarmId(String(TEST_FARMS[0].id)));
      }
    });

    it("a correction cut off by a farm switch says, in Telugu, that the entry is unchanged", async () => {
      const farmIds = watchWrites();
      const mine = entry(1, 3);
      // The fresh plan would allow the corrected 8 kg: only the switch stops it.
      const fresh = heldPlan([mine, entry(2, 2, elsewhere)]);
      servePlans(plan([mine]), fresh.answer);
      const user = userEvent.setup();
      const { queryClient } = await renderPage({ telugu: true });
      ageCachedPlan(queryClient);
      await user.click(screen.getByTestId("entry-correct-1"));
      const dialog = await screen.findByRole("dialog", { name: "నమోదు సరిచేయండి" });
      const qty = within(dialog).getByLabelText("పరిమాణం (కి.గ్రా) *");
      await user.clear(qty);
      await user.type(qty, "8");
      await user.click(within(dialog).getByRole("button", { name: "సవరణ సేవ్ చేయండి" }));
      await waitFor(() => expect(planFetches).toBe(2));
      try {
        act(() => setCurrentFarmId(String(TEST_FARMS[0].id + 1)));
        fresh.release();

        const pen = enumLabel("bucket", "BREEDING", "te");
        const shift = enumLabel("shift", "MORNING", "te");
        await waitFor(() =>
          expect(toast.error).toHaveBeenCalledWith(
            `సవరణ సేవ్ కాలేదు: ${pen} — ${shift}: Maintenance 75:25 3.0 కిలోలు ముందు ఉన్నట్టే నమోదై ఉంది. సవరణ సేవ్ అయ్యేలోపే ఫారం మారింది (లేదా మీరు సైన్ అవుట్ అయ్యారు). ఆ ఫారం మళ్లీ తెరిచి అక్కడ ఈ నమోదును సరిచేయండి.`,
          ),
        );
        await new Promise((resolve) => setTimeout(resolve, 200));
        expect(farmIds).toEqual([]);
        expect(toast.success).not.toHaveBeenCalled();
      } finally {
        act(() => setCurrentFarmId(String(TEST_FARMS[0].id)));
      }
    });

    it("the new strings exist in both catalogs, each naming the entry", () => {
      for (const key of [
        "feeding.dispense.notRecordedFarmChanged",
        "feeding.correct.notSavedFarmChanged",
      ] as const) {
        expect(en[key], key).toContain("{entry}");
        expect(te[key], key).toContain("{entry}");
      }
    });
  });
});

describe("round 3: a correction is never answered with 'record it again'", () => {
  // A correction cancels and replaces an entry; until it saves, the entry
  // stands as it was. Every message about a correction that did not save
  // says so and sends the manager back to Correct: a new entry beside the
  // uncorrected one would count its feed twice.
  const SUMMARY = "3.0 kg Maintenance 75:25 → Breeding, Morning";

  it("the in-dialog question for a shift the others fed in full asks to correct, not for kg more", async () => {
    // 20 kg fed from another device, plus my 3 kg; I correct my 3 kg to 4 kg.
    servePlans(plan([entry(1, 20, { created_by_id: TEST_USER.id + 3 }), entry(2, 3)]));
    const voidBodies: Record<string, unknown>[] = [];
    server.use(
      http.post("/api/feeding/records/:id/void", async ({ request }) => {
        voidBodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({
          voided: entry(2, 3, { voided_at: "2026-12-08T02:00:00", void_reason: "Entered by mistake" }),
          replacement: entry(60, 4),
          restored_kg: 3,
        });
      }),
    );
    const user = userEvent.setup();
    await renderPage({ perms: MANAGER });
    await user.click(screen.getByTestId("entry-correct-2"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    await user.clear(qty);
    await user.type(qty, "4");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    const warning = await within(dialog).findByTestId("dispense-over-plan");
    expect(warning).toHaveTextContent(
      "Leaving this entry out, this shift's plan is already recorded in full. Correct it to 4.0 kg?",
    );
    expect(warning).not.toHaveTextContent(/more/i);
    expect(voidBodies).toHaveLength(0);

    await user.click(within(warning).getByRole("button", { name: "Yes, correct it to 4.0 kg" }));
    await waitFor(() => expect(voidBodies).toHaveLength(1));
    expect(voidBodies[0]).toMatchObject({ replacement: { qty_kg: 4 } });
    expect(dispenseBodies).toHaveLength(0);
  });

  it("a new entry on the same shift still asks for the kg more", async () => {
    servePlans(plan([entry(1, 20, { created_by_id: TEST_USER.id + 3 }), entry(2, 3)]));
    const user = userEvent.setup();
    await renderPage({ perms: MANAGER });
    const dialog = await openDispense(user);
    await record(user, dialog, "4");
    expect(await within(dialog).findByTestId("dispense-over-plan")).toHaveTextContent(
      "This shift's plan is already recorded in full. Record 4.0 kg more?",
    );
  });

  /** Correct my 3 kg morning entry to 8 kg on a fresh plan (so no plan fetch
   *  first), close the dialog while the correction is posted, then let the
   *  API answer with `answer`. Returns the one error toast's text and options. */
  async function correctThenCloseMidPost(
    answer: () => Response | Promise<Response>,
    telugu = false,
  ) {
    const mine = entry(1, 3);
    servePlans(plan([mine]));
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    let posts = 0;
    server.use(
      http.post("/api/feeding/records/:id/void", async () => {
        posts += 1;
        await gate;
        return answer();
      }),
    );
    const user = userEvent.setup();
    await renderPage({ perms: MANAGER, telugu });
    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", {
      name: telugu ? "నమోదు సరిచేయండి" : "Correct entry",
    });
    const qty = within(dialog).getByLabelText(telugu ? "పరిమాణం (కి.గ్రా) *" : "Quantity (kg) *");
    await user.clear(qty);
    await user.type(qty, "8");
    await user.click(
      within(dialog).getByRole("button", { name: telugu ? "సవరణ సేవ్ చేయండి" : "Save correction" }),
    );
    await waitFor(() => expect(posts).toBe(1));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    release();
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    const [message, options] = vi.mocked(toast.error).mock.calls[0];
    expect(dispenseBodies).toHaveLength(0);
    expect(toast.success).not.toHaveBeenCalled();
    return { message: String(message), options };
  }

  const shortage = () =>
    HttpResponse.json(
      {
        detail: "MAINTENANCE_75_25: need 8.000 kg ready feed, have 3.000 kg",
        reason: "FEED_SHORTAGE",
        params: { recipe_code: "MAINTENANCE_75_25", needed_kg: 8, available_kg: 3 },
      },
      { status: 400 },
    );

  it("short ready mix after the dialog closed: the entry is unchanged, mix more, then Correct again", async () => {
    const { message, options } = await correctThenCloseMidPost(shortage);
    expect(message).toBe(
      `Not corrected: ${SUMMARY} is still recorded as it was. Only 3.0 kg of Maintenance 75:25 is mixed; this needs 8.0 kg. Mix more first. To correct it, press Correct on that entry again.`,
    );
    expect(options).toEqual({ scope: "feeding:entry:1" });
  });

  it("says it in Telugu", async () => {
    const { message } = await correctThenCloseMidPost(shortage, true);
    const pen = enumLabel("bucket", "BREEDING", "te");
    const shift = enumLabel("shift", "MORNING", "te");
    expect(message).toBe(
      `సవరణ సేవ్ కాలేదు: ${pen} — ${shift}: Maintenance 75:25 3.0 కిలోలు ముందు ఉన్నట్టే నమోదై ఉంది. Maintenance 75:25 3.0 కిలోలు మాత్రమే కలిపి ఉంది; దీనికి 8.0 కిలోలు కావాలి. ముందుగా ఇంకా కలపండి. సరిచేయాలంటే, ఆ నమోదు దగ్గర మళ్లీ ‘సరిచేయి’ నొక్కండి.`,
    );
    expect(message).not.toContain("మళ్లీ నమోదు చేసి");
  });

  it("a refusal with a bare reason gets its full stop before the next sentence", async () => {
    const { message } = await correctThenCloseMidPost(() =>
      HttpResponse.json({ detail: "Unknown recipe MAINTENANCE_75_25" }, { status: 400 }),
    );
    expect(message).toBe(
      `Not corrected: ${SUMMARY} is still recorded as it was. Unknown recipe MAINTENANCE_75_25. To correct it, press Correct on that entry again.`,
    );
  });

  it("a server fault after the dialog closed: the correction may have saved, so check before correcting again", async () => {
    const { message, options } = await correctThenCloseMidPost(() =>
      HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 }),
    );
    expect(message).toBe(
      `The correction may not have been saved: ${SUMMARY}. Check the feeding entries: if it still shows as it was, press Correct on it again.`,
    );
    expect(options).toEqual({ scope: "feeding:entry:1" });
    // The entries are fetched again, so they show whether it saved.
    await waitFor(() => expect(planFetches).toBeGreaterThan(1));
  });

  it("no answer at all (the connection dropped): the same 'may not have been saved', never 'still recorded'", async () => {
    const { message } = await correctThenCloseMidPost(() => HttpResponse.error());
    expect(message).toBe(
      `The correction may not have been saved: ${SUMMARY}. Check the feeding entries: if it still shows as it was, press Correct on it again.`,
    );
    expect(message).not.toMatch(/still recorded as it was/);
  });

  it("already cancelled (409): this correction changed nothing; never 'Not corrected' or 'still recorded'", async () => {
    const { message, options } = await correctThenCloseMidPost(() =>
      HttpResponse.json(
        { detail: "This feeding entry was already cancelled", code: "LIFECYCLE_CONFLICT" },
        { status: 409 },
      ),
    );
    // The reader's own earlier correction, whose answer was lost, may be
    // what cancelled it: the message does not claim this one failed.
    expect(message).toBe(
      `This correction changed nothing: ${SUMMARY} was already cancelled, perhaps by an earlier correction of yours that was saved. Check the feeding entries to see what is recorded now.`,
    );
    expect(message).not.toMatch(/Not corrected|still recorded/);
    expect(options).toEqual({ scope: "feeding:entry:1" });
  });

  it("with the dialog still open, a short mix shows in the dialog, as before", async () => {
    const mine = entry(1, 3);
    servePlans(plan([mine]));
    server.use(http.post("/api/feeding/records/:id/void", shortage));
    const user = userEvent.setup();
    await renderPage({ perms: MANAGER });
    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    await user.clear(qty);
    await user.type(qty, "8");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    expect(await within(dialog).findByTestId("dispense-shortage")).toHaveTextContent(
      "Only 3.0 kg of Maintenance 75:25 is mixed; this needs 8.0 kg. Mix more first.",
    );
    expect(toast.error).not.toHaveBeenCalled();
  });
});

describe("3. the fixed-ration warning tells the crew whom to tell", () => {
  // 20 does fixed at 0.6 kg: 0.361 kg dry matter against a 0.9 kg need (40%).
  const FIXED_STARVED_DOES = {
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

  it("a feeder is told to tell the farm manager", async () => {
    servePlans(plan([], [FIXED_STARVED_DOES]));
    await renderPage({ perms: FEEDER });
    const warnings = await screen.findAllByTestId("ration-below-need");
    // The desktop row and the phone card.
    expect(warnings).toHaveLength(2);
    for (const warning of warnings) {
      expect(warning).toHaveTextContent(
        "Fixed amount gives 40% of the dry-matter need — tell the farm manager",
      );
      expect(warning).not.toHaveTextContent(/check the ration/);
      expect(warning).toHaveAttribute("data-tone", "warning");
    }
  });

  it("a manager, who can change the ration, is told to check it", async () => {
    servePlans(plan([], [FIXED_STARVED_DOES]));
    await renderPage({ perms: MANAGER });
    const warnings = await screen.findAllByTestId("ration-below-need");
    expect(warnings).toHaveLength(2);
    for (const warning of warnings) {
      expect(warning).toHaveTextContent(
        "Fixed amount gives 40% of the dry-matter need — check the ration",
      );
    }
  });

  it("a feeder reads it in Telugu", async () => {
    servePlans(plan([], [FIXED_STARVED_DOES]));
    await renderPage({ perms: FEEDER, telugu: true });
    const warnings = await screen.findAllByTestId("ration-below-need");
    for (const warning of warnings) {
      expect(warning).toHaveTextContent(
        "నిర్ణయించిన మోతాదు పొడి పదార్థం అవసరంలో 40% మాత్రమే — ఫారం మేనేజర్‌కు చెప్పండి",
      );
    }
  });
});

describe("4. the automatic status of a pen with no animal 60 days or older weighed", () => {
  // Male kids moved in early: the line's mean weight counts only animals 60
  // days or older, so a weighed 55-day kid leaves it unweighed.
  const EARLY_MALES = {
    ...LINE,
    line_id: "MALE_KIDS:MAINTENANCE_75_25:ALL",
    allocation_id: "MALE_KIDS:MAINTENANCE_75_25",
    segment: "ALL",
    bucket: "MALE_KIDS",
    heads: 6,
    kg_per_head: 0.5,
    daily_kg: 3,
    basis: "flat",
    mean_weight_kg: null,
    recipe_dm_pct: 60.15,
    editable: true,
    setting_source: "default",
    automatic_kg_per_head: 0.5,
  };

  it("says no animal 60 days or older has been weighed, in English", async () => {
    servePlans(plan([], [EARLY_MALES]));
    const user = userEvent.setup();
    await renderPage();
    await user.click((await screen.findAllByTestId("ration-edit-MALE_KIDS"))[0]);
    const status = within(await screen.findByRole("dialog")).getByTestId("ration-status");
    expect(status).toHaveTextContent(
      "Now automatic: the standard amount for this bucket, on a dry-matter basis. No animal 60 days or older has been weighed here yet.",
    );
    expect(status).not.toHaveTextContent(/weaned/);
  });

  it("names the age the plan's mean weight counts from (backend weaning_days)", () => {
    const backend = join(process.cwd(), "..", "backend", "app");
    const species = readFileSync(join(backend, "models", "species.py"), "utf8");
    const weaningDays = Number(/^\s*weaning_days\s*=\s*(\d+)/m.exec(species)?.[1]);
    expect(weaningDays).toBe(60);
    // services/feeding.py averages a line's weights over animals at least
    // weaning_days old: the copy's "60 days or older".
    const feeding = readFileSync(join(backend, "services", "feeding.py"), "utf8");
    expect(feeding).toContain("weaning_days = GOAT_PROFILE.weaning_days");
    expect(feeding).toContain(".filter(contexts.c.age_days >= weaning_days)");
    expect(en["feeding.ration.statusAutomatic"]).toContain(`${weaningDays} days or older`);
    expect(te["feeding.ration.statusAutomatic"]).toContain(`${weaningDays} రోజులు నిండిన`);
  });

  it("and in Telugu", async () => {
    servePlans(plan([], [EARLY_MALES]));
    const user = userEvent.setup();
    await renderPage({ telugu: true });
    await user.click((await screen.findAllByTestId("ration-edit-MALE_KIDS"))[0]);
    const status = within(await screen.findByRole("dialog")).getByTestId("ration-status");
    expect(status).toHaveTextContent(
      "ఇప్పుడు ఆటోమేటిక్: ఈ దొడ్డికి ఉన్న మామూలు మోతాదు, పొడి పదార్థం లెక్కతో. ఇక్కడ 60 రోజులు నిండిన ఏ మేకకూ ఇంకా బరువు తూచలేదు.",
    );
  });
});

describe("5. a ration the API refused for a doe pen is tagged in the list", () => {
  // services/feeding.py ACIDIFIER_FOR_DOES_DETAIL, byte-exact.
  const ACIDIFIER_FOR_DOES_DETAIL =
    "This ration contains ammonium chloride (a urine acidifier for male kids) and this bucket can hold pregnant or lactating does, who must not be fed it. If it was really fed, record it again with acidifier_acknowledged set to true.";
  const TAG = "contains ammonium chloride, not for does";
  const DOES_LATE = {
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

  async function pick(
    user: ReturnType<typeof userEvent.setup>,
    dialog: HTMLElement,
    index: number,
    option: string | RegExp,
  ) {
    await user.click(within(dialog).getAllByRole("combobox")[index]);
    await user.click(await screen.findByRole("option", { name: option }));
  }

  async function recipeOptions(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement) {
    await user.click(within(dialog).getAllByRole("combobox")[2]);
    const options = await screen.findAllByRole("option");
    await user.keyboard("{Escape}");
    return options;
  }

  beforeEach(() => {
    server.use(
      // The catalog did not load: the page cannot tell an acidifier ration
      // until the API refuses one.
      http.get("/api/feeding/recipes", () =>
        HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 }),
      ),
      http.post("/api/feeding/dispense", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        dispenseBodies.push(body);
        return HttpResponse.json(
          { detail: ACIDIFIER_FOR_DOES_DETAIL, code: "VALIDATION_ERROR" },
          { status: 422 },
        );
      }),
    );
  });

  it("tags the refused ration and lists it last for that pen only", async () => {
    servePlans(plan([], [MALES, DOES_LATE]));
    const user = userEvent.setup();
    await renderPage({ ration: "Fattening 50:50" });
    await screen.findByText(/Could not load the recipe catalog/);
    const dialog = await openDispense(user);
    await pick(user, dialog, 0, "Pregnancy B");
    await pick(user, dialog, 2, "Fattening 50:50");
    await record(user, dialog, "4");
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    await within(dialog).findByTestId("dispense-acidifier-warning");

    // The closed select names the ration with its tag.
    expect(within(dialog).getAllByRole("combobox")[2]).toHaveTextContent(
      `Fattening 50:50 — ${TAG}`,
    );
    const options = await recipeOptions(user, dialog);
    const names = options.map((option) => option.textContent ?? "");
    expect(names.at(-1)).toBe(`Fattening 50:50 — ${TAG}`);
    expect(options.at(-1)).toHaveAttribute("data-acidifier", "true");
    expect(names.filter((name) => name.includes(TAG))).toHaveLength(1);

    // Male kids is not the pen it was refused for: no tag there.
    await pick(user, dialog, 0, "Male kids");
    const maleOptions = await recipeOptions(user, dialog);
    const maleNames = maleOptions.map((option) => option.textContent ?? "");
    expect(maleNames).toContain("Fattening 50:50");
    expect(maleNames.some((name) => name.includes(TAG))).toBe(false);
  });
});

describe("6. Today's entries name the entry on Undo and Correct", () => {
  it("in English", async () => {
    servePlans(plan([entry(1, 14.4)]));
    await renderPage({ perms: MANAGER });
    await screen.findByTestId("entry-1");
    const undo = screen.getByRole("button", {
      name: "Undo: 14.4 kg Maintenance 75:25 → Breeding, Morning",
    });
    expect(undo).toBe(screen.getByTestId("entry-undo-1"));
    expect(undo).toHaveTextContent(/^Undo$/);
    expect(screen.getByRole("button", { name: /Undo: 14\.4 kg/ })).toBe(undo);
    const correct = screen.getByRole("button", {
      name: "Correct: 14.4 kg Maintenance 75:25 → Breeding, Morning",
    });
    expect(correct).toBe(screen.getByTestId("entry-correct-1"));
    expect(correct).toHaveTextContent(/^Correct$/);
  });

  it("in Telugu", async () => {
    const pen = enumLabel("bucket", "BREEDING", "te");
    const morning = enumLabel("shift", "MORNING", "te");
    servePlans(plan([entry(1, 14.4)]));
    await renderPage({ perms: MANAGER, telugu: true });
    await screen.findByTestId("entry-1");
    const undo = screen.getByRole("button", {
      name: `రద్దు చేయి: ${pen} — ${morning}: Maintenance 75:25 14.4 కిలోలు`,
    });
    expect(undo).toBe(screen.getByTestId("entry-undo-1"));
    expect(screen.getByRole("button", { name: /రద్దు చేయి: .*14\.4 కిలోలు/ })).toBe(undo);
    expect(
      screen.getByRole("button", {
        name: `సరిచేయి: ${pen} — ${morning}: Maintenance 75:25 14.4 కిలోలు`,
      }),
    ).toBe(screen.getByTestId("entry-correct-1"));
  });

  it("tells two entries of the same day apart", async () => {
    servePlans(plan([entry(1, 14.4), entry(2, 6, { shift: "AFTERNOON" })]));
    await renderPage({ perms: MANAGER });
    await screen.findByTestId("entry-2");
    expect(
      screen.getByRole("button", { name: "Undo: 6.0 kg Maintenance 75:25 → Breeding, Afternoon" }),
    ).toBe(screen.getByTestId("entry-undo-2"));
    expect(screen.getAllByRole("button", { name: /^Undo: / })).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: /^Correct: / })).toHaveLength(2);
  });
});
