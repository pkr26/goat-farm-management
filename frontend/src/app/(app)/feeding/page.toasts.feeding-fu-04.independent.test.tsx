/**
 * feeding-fu-04, independent verification (tester round 3), with the REAL
 * toaster and the session fence.
 *
 * Every earlier feeding-fu-04 test mocks lib/toast, so none of them shows
 * that the remediations' "Not recorded" toasts reach the screen the way the
 * app mounts them: one Toaster for every route, and the ToastScopeFence
 * that closes every open error toast when the person signs out or the farm
 * changes (ui-bug-02). This file mounts both, as components/providers.tsx
 * does, and checks:
 * - a dialog closed while the plan is fetched again: the "Not recorded"
 *   toast is on screen, closable, and stays;
 * - it closes once the same entry is recorded with Yes (its scope), and
 *   stays when another shift's entry is recorded;
 * - Log out pressed while the plan is fetched again (the shell's button
 *   calls signOut in the click): nothing is posted, and the "Not recorded
 *   ... (or you signed out)" toast is still on screen after the fence ran,
 *   while an error raised before the sign-out is closed by it.
 *
 * The clock is pinned (Date only; timers stay real) and moved with
 * vi.setSystemTime to age the cached plan.
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { ToastScopeFence } from "@/components/toast-scope-fence";
import { Toaster } from "@/components/ui/sonner";
import { setCurrentFarmId } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { enumLabel } from "@/lib/enum-labels";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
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

/** 09:00 at the farm (Asia/Kolkata) on 8 Dec 2026. */
const NOW = new Date("2026-12-08T03:30:00Z");
const TODAY = "2026-12-08";

const FEEDER = ["dashboard.view", "feeding.view", "feeding.manage", "buckets.view", "tasks.view"];
const OTHER_DEVICE = TEST_USER.id + 17;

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
    created_by_id: OTHER_DEVICE,
    voided_at: null,
    void_reason: null,
    replaced_by_id: null,
    ...overrides,
  };
}

function planBody(entries: Entry[]) {
  const sums = new Map<string, number>();
  for (const row of entries) {
    if (row.voided_at) continue;
    const key = JSON.stringify([row.bucket, row.recipe_code, row.shift]);
    sums.set(key, (sums.get(key) ?? 0) + row.qty_kg);
  }
  return {
    lines: [LINE],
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
let farmIdsOnPost: (string | null)[];
let planFetches: number;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOW });
  dispenseBodies = [];
  farmIdsOnPost = [];
  planFetches = 0;
  server.use(
    permissionsHandler(FEEDER),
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
    http.post("/api/feeding/dispense", async ({ request }) => {
      farmIdsOnPost.push(request.headers.get("X-Farm-Id"));
      const body = (await request.json()) as Record<string, unknown>;
      dispenseBodies.push(body);
      return HttpResponse.json(
        entry(70, Number(body.qty_kg), {
          shift: String(body.shift),
          created_by_id: TEST_USER.id,
        }),
        { status: 201 },
      );
    }),
    http.post("/api/auth/logout", () => new HttpResponse(null, { status: 204 })),
    http.post("/api/auth/logout-session", () => new HttpResponse(null, { status: 204 })),
  );
});

afterEach(async () => {
  act(() => {
    toast.dismiss();
  });
  vi.useRealTimers();
  await new Promise((resolve) => setTimeout(resolve, 400));
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  act(() => setCurrentFarmId(String(TEST_FARMS[0].id)));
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

const plan = (entries: Entry[]) => () => HttpResponse.json(planBody(entries));

/** A plan fetch held until `release()`. */
function heldPlan(entries: Entry[]) {
  let release: () => void = () => {};
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const answer = async () => {
    await gate;
    return HttpResponse.json(planBody(entries));
  };
  return { answer, release: () => release() };
}

/** The worker reads the screen for `ms`: the cached plan grows older. */
function waitOnScreen(ms: number) {
  vi.setSystemTime(new Date(Date.now() + ms));
}

/** The shell's Log out button (app-layout-client): signOut in the click. */
function LogOutButton() {
  const { signOut } = useAuth();
  return (
    <button type="button" onClick={() => void signOut()}>
      Shell log out
    </button>
  );
}

async function renderPage() {
  renderWithProviders(
    <LanguageProvider>
      <LogOutButton />
      <FeedingPage />
      <Toaster />
      <ToastScopeFence />
    </LanguageProvider>,
  );
  await screen.findAllByText("Maintenance 75:25");
}

type User = ReturnType<typeof userEvent.setup>;

async function openDispense(user: User): Promise<HTMLElement> {
  await user.click(screen.getByRole("button", { name: "Record dispensing" }));
  return screen.findByRole("dialog", { name: "Record dispensing" });
}

async function record(user: User, dialog: HTMLElement, kg: string) {
  const qty = within(dialog).getByLabelText("Quantity (kg) *");
  await user.clear(qty);
  await user.type(qty, kg);
  await user.click(within(dialog).getByRole("button", { name: "Record" }));
}

async function closeDialog(user: User) {
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
}

function errorToasts(): HTMLElement[] {
  return Array.from(
    document.querySelectorAll<HTMLElement>('[data-sonner-toast][data-type="error"]'),
  ).filter((item) => item.getAttribute("data-removed") !== "true");
}

const NOT_RECORDED_5_OF_8 =
  "Not recorded: only 5.0 kg of this shift's plan is left. If 8.0 kg was really fed, record it again and choose Yes.";

describe("feeding-fu-04 round 3: the 'Not recorded' toasts on the real toaster", () => {
  it("a dialog closed mid-fetch: the toast is on screen, closable, and stays", async () => {
    const fresh = heldPlan([entry(1, 15)]);
    servePlans(plan([]), fresh.answer);
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(31_000);
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    await waitFor(() => expect(planFetches).toBe(2));
    await closeDialog(user);
    fresh.release();

    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    const [shown] = errorToasts();
    expect(shown).toHaveTextContent(NOT_RECORDED_5_OF_8);
    expect(within(shown).getByRole("button", { name: /close/i })).toBeInTheDocument();
    expect(dispenseBodies).toHaveLength(0);
    // Errors do not time out (lib/toast): still there well after a success
    // toast's lifetime would have begun to run.
    await new Promise((resolve) => setTimeout(resolve, 600));
    expect(errorToasts()).toHaveLength(1);
  });

  it("closes once the same entry is recorded with Yes", async () => {
    const fresh = heldPlan([entry(1, 15)]);
    servePlans(plan([]), fresh.answer);
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(31_000);
    const first = await openDispense(user);
    await record(user, first, "8");
    await waitFor(() => expect(planFetches).toBe(2));
    await closeDialog(user);
    fresh.release();
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Record dispensing" })).toBeEnabled(),
    );

    // The plan was just fetched: the question is asked in the dialog.
    const again = await openDispense(user);
    await record(user, again, "8");
    const warning = await within(again).findByTestId("dispense-over-plan");
    expect(warning).toHaveTextContent("Only 5.0 kg of this shift's plan is left. Record 8.0 kg?");
    await user.click(within(warning).getByRole("button", { name: "Yes, record 8.0 kg" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0]).toMatchObject({ shift: "MORNING", bucket: "BREEDING", qty_kg: 8 });
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
  });

  it("stays when the feeder records another shift's feed of the same pen", async () => {
    const fresh = heldPlan([entry(1, 15)]);
    servePlans(plan([]), fresh.answer);
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(31_000);
    const first = await openDispense(user);
    await record(user, first, "8");
    await waitFor(() => expect(planFetches).toBe(2));
    await closeDialog(user);
    fresh.release();
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Record dispensing" })).toBeEnabled(),
    );

    const afternoon = await openDispense(user);
    await user.click(within(afternoon).getAllByRole("combobox")[1]);
    await user.click(await screen.findByRole("option", { name: "Afternoon" }));
    await record(user, afternoon, "6");
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0]).toMatchObject({ shift: "AFTERNOON", qty_kg: 6 });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // The morning's 8 kg was never recorded: its toast is still there.
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(errorToasts()).toHaveLength(1);
    expect(errorToasts()[0]).toHaveTextContent(NOT_RECORDED_5_OF_8);
  });

  it("Log out mid-fetch: nothing is posted, and the 'Not recorded' toast outlives the session fence", async () => {
    const fresh = heldPlan([]);
    servePlans(plan([]), fresh.answer);
    const user = userEvent.setup();
    await renderPage();
    waitOnScreen(31_000);
    const dialog = await openDispense(user);
    await record(user, dialog, "8");
    await waitFor(() => expect(planFetches).toBe(2));
    await closeDialog(user);
    // An error on screen from before the sign-out: the fence must close it,
    // which shows the fence is live in this tree.
    act(() => {
      toast.error("An earlier failure");
    });
    await waitFor(() => expect(screen.getByText("An earlier failure")).toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: "Shell log out" }));
    fresh.release();

    const pen = enumLabel("bucket", "BREEDING", "en");
    const notRecorded = `Not recorded: 8.0 kg Maintenance 75:25 → ${pen}, Morning. The farm changed (or you signed out) before it was saved. Open that farm again and record it there.`;
    await waitFor(() => expect(errorToasts().map((item) => item.textContent)).toContain(notRecorded));
    await waitFor(() => expect(screen.queryByText("An earlier failure")).not.toBeInTheDocument());
    // Settle anything a late continuation would still do.
    await new Promise((resolve) => setTimeout(resolve, 600));
    expect(errorToasts().map((item) => item.textContent)).toContain(notRecorded);
    expect(dispenseBodies).toHaveLength(0);
    expect(farmIdsOnPost).toEqual([]);
  });
});
