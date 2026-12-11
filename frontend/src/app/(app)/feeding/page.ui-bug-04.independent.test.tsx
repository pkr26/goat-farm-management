/**
 * ui-bug-04, independent verification (written by the tester, not the
 * implementer): Undo / Correct on Today's entries, the named save toast and
 * the 1.5x over-plan check.
 *
 * Aimed at what page.ui-bug-04.test.tsx does not pin:
 * - a closed Correct dialog never turns the next "Record dispensing" into a
 *   silent cancel-and-replace of the old entry;
 * - the over-plan check inside a correction (measured without the entry being
 *   cancelled, but WITH it when the correction moves to another shift);
 * - a shift that is already fully fed asks before any more is recorded;
 * - "Change the amount" sends nothing;
 * - an acidifier ration in a doe pen still needs the tick in a correction;
 * - a 409 (cancelled elsewhere) reads in the worker's words and refreshes;
 * - "Keep it" sends nothing;
 * - cancelled entries in the dispensing history are marked too;
 * - Telugu rendering of every new control, row mark, toast and question.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { farmToday } from "@/lib/format";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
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

const FEEDER = ["dashboard.view", "feeding.view", "feeding.manage", "buckets.view", "tasks.view"];
const MANAGER = [...FEEDER, "animals.view", "feeding.rations"];

const ME = TEST_USER.id;
const SOMEONE_ELSE = ME + 7;

// 20 does in Breeding: 30 kg a day; 12 kg morning, 6 kg afternoon, 12 kg night.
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
    {
      id: 2,
      code: "FATTENING_50_50",
      name: "Fattening 50:50",
      description: null,
      lines: [],
      urinary_acidifier: true,
    },
  ],
  allocation: [],
  acidifier_caution_buckets: ["BREEDING"],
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

let planRequests: number;
let voidCalls: { id: string; body: Record<string, unknown> }[];
let dispenseBodies: Record<string, unknown>[];

function planHandler(entries: Entry[]) {
  return http.get("/api/feeding/plan", () => {
    planRequests += 1;
    return HttpResponse.json({
      lines: [LINE],
      records: entries,
      records_total: entries.length,
      records_limit: 200,
      dispensed_totals: totals(entries),
      ration_settings: [],
    });
  });
}

beforeEach(() => {
  planRequests = 0;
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

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

async function renderPage(perms: string[] | null, entries: Entry[], telugu = false) {
  if (perms) server.use(permissionsHandler(perms));
  server.use(planHandler(entries));
  if (telugu) localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  renderWithProviders(
    <LanguageProvider>
      <FeedingPage />
    </LanguageProvider>,
  );
  await screen.findAllByText("Maintenance 75:25");
  for (const row of entries) await screen.findByTestId(`entry-${row.id}`);
}

describe("ui-bug-04 (independent): a correction never leaks into the next entry", () => {
  it("records a plain dispense after a Correct dialog was closed without saving", async () => {
    const user = userEvent.setup();
    // The entry is the night feed: the morning plan below is untouched.
    await renderPage(MANAGER, [entry(1, 144, { created_by_id: SOMEONE_ELSE, shift: "NIGHT" })]);

    await user.click(screen.getByTestId("entry-correct-1"));
    const correcting = await screen.findByRole("dialog", { name: "Correct entry" });
    await user.keyboard("{Escape}");
    await waitFor(() => expect(correcting).not.toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: "Record dispensing" }));
    const dialog = await screen.findByRole("dialog", { name: "Record dispensing" });
    expect(within(dialog).queryByTestId("correct-entry")).toBeNull();
    expect(within(dialog).getByLabelText("Date")).not.toHaveAttribute("readonly");
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    expect(qty).toHaveValue(null);
    await user.type(qty, "12");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));

    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(voidCalls).toHaveLength(0);
    expect(dispenseBodies[0]).toMatchObject({ qty_kg: 12, bucket: "BREEDING", shift: "MORNING" });
  });

  it("'Keep it' closes the Undo dialog and sends nothing", async () => {
    const user = userEvent.setup();
    await renderPage(FEEDER, [entry(1, 144)]);
    await user.click(screen.getByTestId("entry-undo-1"));
    const dialog = await screen.findByRole("dialog", { name: "Cancel this entry?" });
    await user.click(within(dialog).getByRole("button", { name: "Keep it" }));
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(voidCalls).toHaveLength(0);
    expect(toast.success).not.toHaveBeenCalled();
  });
});

describe("ui-bug-04 (independent): the over-plan check", () => {
  it("in a correction, measures against the plan without the entry it cancels", async () => {
    const user = userEvent.setup();
    await renderPage(MANAGER, [entry(1, 144, { created_by_id: SOMEONE_ELSE })]);
    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    await user.clear(qty);
    await user.type(qty, "30");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));

    // 144 is being cancelled: 12 kg of the morning plan remain, so 30 asks.
    // feeding-fu-04: a correction is asked to correct its entry, never to
    // "Record" (which reads as a new entry beside it).
    expect(await within(dialog).findByTestId("dispense-over-plan")).toHaveTextContent(
      "Leaving this entry out, only 12.0 kg of this shift's plan is left. Correct it to 30.0 kg?",
    );
    expect(voidCalls).toHaveLength(0);
    await user.click(within(dialog).getByRole("button", { name: "Yes, correct it to 30.0 kg" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0].body).toEqual({
      reason: "Entered by mistake",
      replacement: {
        bucket: "BREEDING",
        shift: "MORNING",
        recipe_code: "MAINTENANCE_75_25",
        qty_kg: 30,
      },
    });
  });

  it("in a correction to another shift, still counts what that shift was already fed", async () => {
    const user = userEvent.setup();
    await renderPage(MANAGER, [
      entry(1, 10, { shift: "NIGHT" }),
      entry(2, 144, { created_by_id: SOMEONE_ELSE }),
    ]);
    await user.click(screen.getByTestId("entry-correct-2"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    await user.click(within(dialog).getAllByRole("combobox")[1]);
    await user.click(await screen.findByRole("option", { name: "Night" }));
    const qty = within(dialog).getByLabelText("Quantity (kg) *");
    await user.clear(qty);
    await user.type(qty, "4");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));

    // Night: 12 planned, 10 already fed, 2 remain: 4 kg is over 1.5x.
    // feeding-fu-04: the correction's own question.
    expect(await within(dialog).findByTestId("dispense-over-plan")).toHaveTextContent(
      "Leaving this entry out, only 2.0 kg of this shift's plan is left. Correct it to 4.0 kg?",
    );
    expect(voidCalls).toHaveLength(0);
  });

  it("asks before anything more is recorded on a shift already fully fed", async () => {
    const user = userEvent.setup();
    await renderPage(null, [entry(1, 12)]);
    await user.click(screen.getByRole("button", { name: "Record dispensing" }));
    const dialog = await screen.findByRole("dialog", { name: "Record dispensing" });
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "1");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    // feeding-fu-04: a shift recorded in full asks about the kg more, not
    // against a 0.0 kg plan.
    expect(await within(dialog).findByTestId("dispense-over-plan")).toHaveTextContent(
      "This shift's plan is already recorded in full. Record 1.0 kg more?",
    );
    expect(dispenseBodies).toHaveLength(0);
  });

  it("'Change the amount' sends nothing, and asking again still asks", async () => {
    const user = userEvent.setup();
    await renderPage(null, []);
    await user.click(screen.getByRole("button", { name: "Record dispensing" }));
    const dialog = await screen.findByRole("dialog", { name: "Record dispensing" });
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "144");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await within(dialog).findByTestId("dispense-over-plan");

    await user.click(within(dialog).getByRole("button", { name: "Change the amount" }));
    expect(within(dialog).queryByTestId("dispense-over-plan")).toBeNull();
    expect(within(dialog).getByLabelText("Quantity (kg) *")).toHaveFocus();
    expect(dispenseBodies).toHaveLength(0);

    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    expect(await within(dialog).findByTestId("dispense-over-plan")).toBeInTheDocument();
    expect(dispenseBodies).toHaveLength(0);
  });

  it("records once when 'Yes, record' is double-clicked", async () => {
    let release: () => void = () => {};
    server.use(
      http.post("/api/feeding/dispense", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        dispenseBodies.push(body);
        await new Promise<void>((resolve) => {
          release = resolve;
        });
        return HttpResponse.json(entry(50, Number(body.qty_kg)), { status: 201 });
      }),
    );
    const user = userEvent.setup();
    await renderPage(null, []);
    await user.click(screen.getByRole("button", { name: "Record dispensing" }));
    const dialog = await screen.findByRole("dialog", { name: "Record dispensing" });
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "144");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    const yes = await within(dialog).findByRole("button", { name: "Yes, record 144.0 kg" });
    await user.dblClick(yes);
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    release();
    await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(1));
    expect(dispenseBodies).toHaveLength(1);
  });

  it("cancels once when the Undo confirmation is double-clicked", async () => {
    let release: () => void = () => {};
    server.use(
      http.post("/api/feeding/records/:id/void", async ({ params, request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        voidCalls.push({ id: String(params.id), body });
        await new Promise<void>((resolve) => {
          release = resolve;
        });
        return HttpResponse.json({
          voided: entry(Number(params.id), 144, {
            voided_at: "2026-11-27T02:00:00",
            void_reason: String(body.reason),
          }),
          replacement: null,
          restored_kg: 144,
        });
      }),
    );
    const user = userEvent.setup();
    await renderPage(FEEDER, [entry(1, 144)]);
    await user.click(screen.getByTestId("entry-undo-1"));
    const dialog = await screen.findByRole("dialog", { name: "Cancel this entry?" });
    await user.dblClick(within(dialog).getByTestId("undo-confirm"));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    release();
    await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(1));
    expect(voidCalls).toHaveLength(1);
  });

  it("does not ask for a ration that is not on today's plan for that pen", async () => {
    const user = userEvent.setup();
    await renderPage(null, []);
    await user.click(screen.getByRole("button", { name: "Record dispensing" }));
    const dialog = await screen.findByRole("dialog", { name: "Record dispensing" });
    await user.click(within(dialog).getAllByRole("combobox")[0]);
    await user.click(await screen.findByRole("option", { name: "Male kids" }));
    await user.click(within(dialog).getAllByRole("combobox")[2]);
    await user.click(await screen.findByRole("option", { name: /Maintenance 75:25/ }));
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "144");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(within(dialog).queryByTestId("dispense-over-plan")).toBeNull();
  });
});

describe("ui-bug-04 (independent): guards and refusals inside a correction", () => {
  it("still needs the acidifier tick to correct to an ammonium-chloride ration in a doe pen", async () => {
    const user = userEvent.setup();
    await renderPage(MANAGER, [entry(1, 6, { created_by_id: SOMEONE_ELSE })]);
    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    await user.click(within(dialog).getAllByRole("combobox")[2]);
    await user.click(await screen.findByRole("option", { name: /Fattening 50:50/ }));
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    expect(await within(dialog).findByTestId("dispense-acidifier-warning")).toBeInTheDocument();
    expect(voidCalls).toHaveLength(0);

    await user.click(within(dialog).getByTestId("dispense-acidifier-ack"));
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0].body).toEqual({
      reason: "Entered by mistake",
      replacement: {
        bucket: "BREEDING",
        shift: "MORNING",
        recipe_code: "FATTENING_50_50",
        qty_kg: 6,
        acidifier_acknowledged: true,
      },
    });
  });

  it("keeps the prefilled replacement after 'only cancel' is ticked and unticked", async () => {
    const user = userEvent.setup();
    await renderPage(MANAGER, [entry(1, 9.5, { created_by_id: SOMEONE_ELSE })]);
    await user.click(screen.getByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    await user.click(within(dialog).getByTestId("correct-only-cancel"));
    expect(within(dialog).queryByLabelText("Quantity (kg) *")).toBeNull();
    await user.click(within(dialog).getByTestId("correct-only-cancel"));
    expect(within(dialog).getByLabelText("Quantity (kg) *")).toHaveValue(9.5);
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0].body).toEqual({
      reason: "Entered by mistake",
      replacement: {
        bucket: "BREEDING",
        shift: "MORNING",
        recipe_code: "MAINTENANCE_75_25",
        qty_kg: 9.5,
      },
    });
  });

  it("reads 'already cancelled' in the worker's words and refreshes Today's entries", async () => {
    server.use(
      http.post("/api/feeding/records/:id/void", () =>
        HttpResponse.json(
          { detail: "This feeding entry was already cancelled", code: "LIFECYCLE_CONFLICT" },
          { status: 409 },
        ),
      ),
    );
    const user = userEvent.setup();
    await renderPage(FEEDER, [entry(1, 144)]);
    const before = planRequests;
    await user.click(screen.getByTestId("entry-undo-1"));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Cancel entry" }));
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith("This entry was already cancelled.", scoped("feeding:entry")),
    );
    expect(toast.success).not.toHaveBeenCalled();
    await waitFor(() => expect(planRequests).toBeGreaterThan(before));
  });

  it("an owner with every right gets Undo on their own entry and Correct on all", async () => {
    await renderPage(null, [entry(1, 3), entry(2, 4, { created_by_id: SOMEONE_ELSE })]);
    expect(screen.getByTestId("entry-undo-1")).toBeInTheDocument();
    expect(screen.queryByTestId("entry-undo-2")).toBeNull();
    expect(screen.getByTestId("entry-correct-1")).toBeInTheDocument();
    expect(screen.getByTestId("entry-correct-2")).toBeInTheDocument();
  });
});

describe("ui-bug-04 (independent): the dispensing history marks cancelled entries", () => {
  it("strikes a cancelled history row through and gives its reason", async () => {
    server.use(
      http.get("/api/feeding/records", () =>
        HttpResponse.json({
          records: [
            entry(7, 144, { voided_at: "2026-11-27T02:00:00", void_reason: "144 for 14.4" }),
            entry(8, 14.4),
          ],
          total: 2,
          limit: 50,
          offset: 0,
        }),
      ),
    );
    await renderPage(null, []);
    const marks = await screen.findAllByText("Cancelled: 144 for 14.4");
    expect(marks.length).toBeGreaterThan(0);
    for (const mark of marks) {
      expect(mark.closest("[data-voided]")).toHaveAttribute("data-voided", "true");
    }
    const struck = document.querySelectorAll('[data-voided="true"]');
    const active = document.querySelectorAll('[data-voided="false"]');
    expect(struck.length).toBe(marks.length);
    expect(active.length).toBe(marks.length);
  });
});

describe("ui-bug-04 (independent): Telugu", () => {
  const pen = enumLabel("bucket", "BREEDING", "te");
  const morning = enumLabel("shift", "MORNING", "te");

  it("labels Undo, Correct and a cancelled row in Telugu", async () => {
    await renderPage(
      MANAGER,
      [
        entry(1, 144),
        entry(2, 9, { voided_at: "2026-11-27T02:00:00", void_reason: "పొరపాటున నమోదైంది" }),
      ],
      true,
    );
    expect(screen.getByTestId("entry-undo-1")).toHaveTextContent("రద్దు చేయి");
    expect(screen.getByTestId("entry-correct-1")).toHaveTextContent("సరిచేయి");
    expect(screen.getByTestId("entry-voided-2")).toHaveTextContent("రద్దయింది: పొరపాటున నమోదైంది");
  });

  it("asks the Telugu Undo question with a Telugu reason and toasts in Telugu", async () => {
    const user = userEvent.setup();
    await renderPage(FEEDER, [entry(1, 144)], true);
    await user.click(screen.getByTestId("entry-undo-1"));
    const dialog = await screen.findByRole("dialog", { name: "ఈ నమోదు రద్దు చేయాలా?" });
    expect(within(dialog).getByLabelText("ఎందుకు?")).toHaveValue("పొరపాటున నమోదైంది");
    await user.click(within(dialog).getByRole("button", { name: "నమోదు రద్దు చేయండి" }));
    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0].body).toEqual({ reason: "పొరపాటున నమోదైంది" });
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        "నమోదు రద్దయింది; 144.0 కిలోలు నిల్వకు తిరిగి చేరింది.",
        scoped("feeding:entry"),
      ),
    );
  });

  it("asks the over-plan question and names the entry in Telugu", async () => {
    const user = userEvent.setup();
    await renderPage(null, [], true);
    await user.click(screen.getByRole("button", { name: "మేత నమోదు చేయండి" }));
    const dialog = await screen.findByRole("dialog", { name: "మేత నమోదు చేయండి" });
    await user.type(within(dialog).getByLabelText("పరిమాణం (కి.గ్రా) *"), "144");
    await user.click(within(dialog).getByRole("button", { name: "నమోదు చేయండి" }));
    // feeding-fu-04: what is left of the shift's plan.
    expect(await within(dialog).findByTestId("dispense-over-plan")).toHaveTextContent(
      "ఈ షిఫ్ట్ ప్రణాళికలో 12.0 కిలోలు మాత్రమే మిగిలాయి. 144.0 కిలోలు నమోదు చేయాలా?",
    );
    await user.click(
      within(dialog).getByRole("button", { name: "అవును, 144.0 కిలోలు నమోదు చేయండి" }),
    );
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        `${pen} — ${morning}: Maintenance 75:25 144.0 కిలోలు నమోదైంది`,
        scoped("feeding:dispense"),
      ),
    );
  });
});
