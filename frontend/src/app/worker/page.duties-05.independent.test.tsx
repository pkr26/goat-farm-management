/**
 * duties-05, independent tester (round 1): the tablet never offers a bare
 * Done (or Skip) on a duty that closes only through its record form, and the
 * board never saves one (fe-worker-offline-3, product-ux-gaps-1, UI-012).
 *
 * Aimed at what the implementer's tests leave open: the overdue section as
 * well as today, each module's own permission (a vet who may record doses
 * but not scans), a board whose refresh failed, the refusal inside the
 * board's mutation itself (not only the missing button), a mixed board where
 * a plain duty still saves and sends, and the no-signal shift page fed by
 * the snapshot the board writes.
 */

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { IDBFactory } from "fake-indexeddb";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut, TaskTabsOut } from "@/api/generated/models";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { TE_CORE_TERMS } from "@/lib/i18n/te-glossary";
import { readOfflineShift } from "@/lib/worker-offline-shift";
import { readWorkerOutbox } from "@/lib/worker-outbox";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { settle } from "@/test/settle";

import OfflineWorkerPage from "./offline/page";
import WorkerBoardPage from "./page";

const { toastInfo, toastError, toastSuccess, session, predicate } = vi.hoisted(() => ({
  toastInfo: vi.fn(),
  toastError: vi.fn(),
  toastSuccess: vi.fn(),
  session: {
    user: { id: 7, email: "vet@farm.in", name: "Vet", must_change_password: false } as {
      id: number;
      email: string;
      name: string;
      must_change_password: boolean;
    } | null,
  },
  // Set only by the test of the board's own refusal: makes the shared
  // predicate say "form duty" after the card has already rendered a Done.
  predicate: { forceFormDuty: false },
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({
  toast: { success: toastSuccess, info: toastInfo, error: toastError },
}));

vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => ({
    signIn: vi.fn(),
    signOut: vi.fn(),
    user: session.user,
    farmId: session.user === null ? null : 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: vi.fn(() => []),
  }),
}));

vi.mock("@/lib/task-action-access", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/task-action-access")>();
  return {
    ...actual,
    taskRequiresForm: (task: Parameters<typeof actual.taskRequiresForm>[0]) =>
      predicate.forceFormDuty || actual.taskRequiresForm(task),
  };
});

// 16 Dec 2026, 09:30 IST: the farm's day is the 16th.
const NOW = new Date("2026-12-16T04:00:00Z");
const TODAY = "2026-12-16";
const YESTERDAY = "2026-12-15";

function duty(id: number, overrides: Partial<TaskOut>): TaskOut {
  return {
    id,
    title: `Duty ${id}`,
    title_key: null,
    title_args: {},
    due_date: TODAY,
    status: "PENDING",
    category: "OTHER",
    auto_generated: true,
    animal_id: null,
    purchase_batch_id: null,
    breeding_record_id: null,
    assigned_role_id: 4,
    assigned_user_id: null,
    recur_days: null,
    recurring_series_id: null,
    completed_by_id: null,
    completed_at: null,
    verified_by_id: null,
    verified_at: null,
    verification_note: null,
    skipped_by_id: null,
    skipped_at: null,
    skip_reason: null,
    rejected_by_id: null,
    rejected_at: null,
    created_at: "2026-12-01T00:30:00Z",
    created_by_id: null,
    action_url: null,
    requires_form: false,
    ...overrides,
  };
}

// Overdue form duties: one goat's dose and a herd round's drench.
const DOE_VACCINE = duty(71, {
  title: "Pre-kidding ET + TT booster: D-701",
  category: "VACCINE",
  animal_id: 5,
  due_date: YESTERDAY,
  action_url: "/health/new?task_id=71&animal_id=5",
  requires_form: true,
});
const HERD_DEWORMING = duty(72, {
  title: "Deworming round (January 2027)",
  category: "DEWORMING",
  due_date: YESTERDAY,
  action_url: "/health/new?task_id=72",
  requires_form: true,
});
// Today's form duties: a batch dose, a pregnancy check and a kidding.
const BATCH_VACCINE = duty(73, {
  title: "Day 10: vaccinate PPR (live viral, SC)",
  category: "VACCINE",
  purchase_batch_id: 4,
  action_url: "/health/new?task_id=73&purchase_batch_id=4",
  requires_form: true,
});
const SCAN = duty(74, {
  title: "Pregnancy check: D-702",
  category: "ULTRASOUND",
  animal_id: 6,
  breeding_record_id: 9,
  action_url: "/breeding/9/ultrasound",
  requires_form: true,
});
const KIDDING = duty(75, {
  title: "Kidding due: D-703",
  category: "KIDDING_DUE",
  animal_id: 7,
  breeding_record_id: 10,
  action_url: "/kidding/new?breeding_id=10",
  requires_form: true,
});
// A generated kidding duty that lost its link: flagged, no button.
const UNLINKED_KIDDING = duty(76, { title: "Kidding due", category: "KIDDING_DUE", requires_form: true });
// Plain duties: Done (and Skip where the server allows one) stay.
const CLEANING = duty(77, { title: "Scrub the kidding pen", category: "CLEANING", auto_generated: false });
const DOE_MOVE = duty(78, { title: "Move D-703 to the kidding pen", category: "BUCKET_MOVE", animal_id: 7 });

const FORM_LABELS_EN: [TaskOut, string, string][] = [
  [DOE_VACCINE, "Record vaccination", "/health/new?task_id=71&animal_id=5&returnTo=%2Fworker"],
  [HERD_DEWORMING, "Record deworming", "/health/new?task_id=72&returnTo=%2Fworker"],
  [BATCH_VACCINE, "Record vaccination", "/health/new?task_id=73&purchase_batch_id=4&returnTo=%2Fworker"],
  [SCAN, "Record scan result", "/breeding/9/ultrasound?returnTo=%2Fworker"],
  [KIDDING, "Record kidding", "/kidding/new?breeding_id=10&returnTo=%2Fworker"],
];
const FORM_LABELS_TE: [TaskOut, string][] = [
  [DOE_VACCINE, "టీకా నమోదు చేయండి"],
  [HERD_DEWORMING, `${TE_CORE_TERMS.deworm.word} నమోదు చేయండి`],
  [BATCH_VACCINE, "టీకా నమోదు చేయండి"],
  [SCAN, "స్కాన్ ఫలితం నమోదు చేయండి"],
  [KIDDING, "ఈత నమోదు చేయండి"],
];

const EVERY_FORM = ["tasks.view", "tasks.complete", "health.manage", "breeding.manage", "kidding.manage"];

let overdue: TaskOut[] = [];
let todays: TaskOut[] = [];
let boardStatus = 200;
let posts: string[] = [];
let postAnswer: "offline" | "ok" = "offline";

function tabs(): TaskTabsOut {
  return {
    today: todays,
    overdue,
    upcoming: [],
    awaiting: [],
    completed: [],
    today_total: todays.length,
    today_offset: 0,
    overdue_total: overdue.length,
    overdue_offset: 0,
    upcoming_total: 0,
    upcoming_offset: 0,
    awaiting_total: 0,
    awaiting_offset: 0,
    active_limit: 200,
    completed_total: 0,
    completed_limit: 100,
    completed_offset: 0,
  };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  window.sessionStorage.clear();
  toastInfo.mockClear();
  toastError.mockClear();
  toastSuccess.mockClear();
  session.user = { id: 7, email: "vet@farm.in", name: "Vet", must_change_password: false };
  predicate.forceFormDuty = false;
  overdue = [DOE_VACCINE, HERD_DEWORMING];
  todays = [BATCH_VACCINE, SCAN, KIDDING, CLEANING, DOE_MOVE];
  boardStatus = 200;
  posts = [];
  postAnswer = "offline";
  server.use(
    http.post("/api/auth/refresh", () =>
      HttpResponse.json({
        access_token: "worker-test-token",
        user: { id: 7, email: "vet@farm.in", name: "Vet", must_change_password: false },
      }),
    ),
    http.get("/api/auth/farms", () =>
      HttpResponse.json([{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }]),
    ),
    permissionsHandler(EVERY_FORM),
    http.get("/api/tasks", () =>
      boardStatus === 200
        ? HttpResponse.json(tabs())
        : HttpResponse.json({ detail: "Database unavailable" }, { status: boardStatus }),
    ),
    http.post("/api/tasks/:id/:kind", ({ params }) => {
      posts.push(`${String(params.id)}/${String(params.kind)}`);
      if (postAnswer === "offline") return HttpResponse.error();
      const task = [...overdue, ...todays].find((item) => item.id === Number(params.id));
      return HttpResponse.json({ ...task, status: params.kind === "skip" ? "SKIPPED" : "DONE" });
    }),
  );
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  document.documentElement.lang = "en";
});

function renderBoard(language: "en" | "te" = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  return renderWithProviders(
    <LanguageProvider>
      <WorkerBoardPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

async function card(id: number): Promise<HTMLElement> {
  return screen.findByTestId(`worker-duty-${id}`);
}

/** A form duty's card: no Done, no Skip, no button at all. */
function expectNoBareActions(item: HTMLElement, id: number) {
  expect(within(item).queryByTestId(`complete-${id}`), String(id)).not.toBeInTheDocument();
  expect(within(item).queryByTestId(`skip-${id}`), String(id)).not.toBeInTheDocument();
  expect(within(item).queryAllByRole("button"), String(id)).toEqual([]);
}

function cachedStatus(queryClient: ReturnType<typeof createTestQueryClient>, id: number): string[] {
  const statuses: string[] = [];
  for (const [, data] of queryClient.getQueriesData<{ status: number; data: TaskTabsOut }>({
    queryKey: ["/api/tasks"],
  })) {
    const payload = data?.data;
    if (!payload) continue;
    for (const task of [...payload.overdue, ...payload.today]) {
      if (task.id === id) statuses.push(task.status);
    }
  }
  return statuses;
}

describe("form duties on the tablet, overdue and today (duties-05, independent)", () => {
  it("names the job on every form duty in both sections, in English, with no Done or Skip", async () => {
    renderBoard("en");
    const overdueSection = await screen.findByRole("region", { name: "Overdue (2)" });
    const todaySection = screen.getByRole("region", { name: "Today (5)" });
    for (const [task, label, href] of FORM_LABELS_EN) {
      const section = task.due_date === YESTERDAY ? overdueSection : todaySection;
      const item = within(section).getByTestId(`worker-duty-${task.id}`);
      expectNoBareActions(item, task.id);
      // WCAG 2.2 SC 2.4.6: the one control's name is the job, exactly.
      const record = within(item).getByRole("link", { name: label });
      expect(record).toBe(within(item).getByTestId(`open-form-${task.id}`));
      expect(record).toHaveAttribute("href", href);
      expect(within(item).getAllByRole("link")).toHaveLength(1);
    }
    // The old outlined "Open form" is gone from the tablet.
    expect(screen.queryByText(/Open form/)).not.toBeInTheDocument();
    // Plain duties keep Done; Skip only where the server allows one.
    expect(within(await card(CLEANING.id)).getByTestId(`complete-${CLEANING.id}`)).toBeEnabled();
    expect(within(await card(CLEANING.id)).getByTestId(`skip-${CLEANING.id}`)).toBeEnabled();
    expect(within(await card(DOE_MOVE.id)).getByTestId(`complete-${DOE_MOVE.id}`)).toBeEnabled();
    expect(within(await card(DOE_MOVE.id)).queryByTestId(`skip-${DOE_MOVE.id}`)).not.toBeInTheDocument();
    for (const task of [CLEANING, DOE_MOVE]) {
      expect(within(await card(task.id)).queryByTestId(`open-form-${task.id}`)).not.toBeInTheDocument();
    }
  });

  it("names the job in Telugu in both sections, never with the farm word ఫారం", async () => {
    renderBoard("te");
    const overdueSection = await screen.findByRole("region", { name: "ఆలస్యం (2)" });
    const todaySection = screen.getByRole("region", { name: "ఈ రోజు (5)" });
    for (const [task, label] of FORM_LABELS_TE) {
      const section = task.due_date === YESTERDAY ? overdueSection : todaySection;
      const item = within(section).getByTestId(`worker-duty-${task.id}`);
      await waitFor(() => expect(within(item).getByRole("link", { name: label })).toBeInTheDocument());
      expect(within(item).getByTestId(`open-form-${task.id}`)).toHaveTextContent(label);
      expect(within(item).getByTestId(`open-form-${task.id}`).textContent).not.toMatch(/ఫార/u);
      expectNoBareActions(item, task.id);
    }
    expect(`${TE_CORE_TERMS.deworm.word} నమోదు చేయండి`).toBe("నులిపురుగుల మందు నమోదు చేయండి");
    // The plain duty's Done is the Telugu Done.
    expect(within(await card(CLEANING.id)).getByTestId(`complete-${CLEANING.id}`)).toHaveTextContent("పూర్తయింది");
  });

  it("keeps each module's own permission: a vet who may record doses but not scans or kiddings", async () => {
    server.use(permissionsHandler(["tasks.view", "tasks.complete", "health.manage"]));
    renderBoard("en");
    for (const task of [DOE_VACCINE, HERD_DEWORMING, BATCH_VACCINE]) {
      const item = await card(task.id);
      await waitFor(() => expect(within(item).getByTestId(`open-form-${task.id}`)).toBeInTheDocument());
      expectNoBareActions(item, task.id);
    }
    for (const task of [SCAN, KIDDING]) {
      const item = await card(task.id);
      await waitFor(() =>
        expect(within(item).getByTestId(`form-hint-${task.id}`)).toHaveTextContent(
          "Linked form unavailable with your permissions.",
        ),
      );
      expect(within(item).queryByTestId(`open-form-${task.id}`)).not.toBeInTheDocument();
      expect(within(item).queryAllByRole("link")).toEqual([]);
      expectNoBareActions(item, task.id);
    }
  });

  it("says the same in Telugu to a worker who may record none of the forms", async () => {
    server.use(permissionsHandler(["tasks.view", "tasks.complete"]));
    todays = [SCAN, UNLINKED_KIDDING, CLEANING];
    overdue = [DOE_VACCINE];
    renderBoard("te");
    for (const task of [DOE_VACCINE, SCAN]) {
      const item = await card(task.id);
      await waitFor(() =>
        expect(within(item).getByTestId(`form-hint-${task.id}`)).toHaveTextContent(
          "మీ అనుమతులతో ఈ పని వివరాలు నమోదు చేయలేరు.",
        ),
      );
      expectNoBareActions(item, task.id);
    }
    const unlinked = await card(UNLINKED_KIDDING.id);
    await waitFor(() =>
      expect(within(unlinked).getByTestId(`form-hint-${UNLINKED_KIDDING.id}`)).toHaveTextContent(
        "ఈ పనికి వివరాలు నమోదు చేసే లింక్ లేదు.",
      ),
    );
    expectNoBareActions(unlinked, UNLINKED_KIDDING.id);
    expect(within(await card(CLEANING.id)).getByTestId(`complete-${CLEANING.id}`)).toBeEnabled();
  });

  it("never follows a link the board refuses: a form duty with an unsafe link reads that no form is linked", async () => {
    const unsafe = duty(79, {
      title: "Pregnancy check: D-704",
      category: "ULTRASOUND",
      animal_id: 8,
      breeding_record_id: 11,
      action_url: "javascript:alert(1)",
      requires_form: true,
    });
    todays = [unsafe, CLEANING];
    overdue = [];
    renderBoard("en");
    const item = await card(unsafe.id);
    expect(within(item).getByTestId(`form-hint-${unsafe.id}`)).toHaveTextContent("No form is linked to this duty.");
    expect(within(item).queryAllByRole("link")).toEqual([]);
    expect(item.innerHTML).not.toContain("javascript:");
    expectNoBareActions(item, unsafe.id);
  });

  it("treats a duty with a form link as a form duty even when the flag says false", async () => {
    // An answer replayed from before the flag existed reads requires_form
    // false (the schema default) beside its stored link.
    todays = [{ ...BATCH_VACCINE, requires_form: false }, CLEANING];
    overdue = [];
    renderBoard("en");
    const item = await card(BATCH_VACCINE.id);
    expect(within(item).getByRole("link", { name: "Record vaccination" })).toBeInTheDocument();
    expectNoBareActions(item, BATCH_VACCINE.id);
  });

  it("still offers no Done on a form duty when the board's refresh failed", async () => {
    const view = renderBoard("en");
    await card(DOE_VACCINE.id);
    boardStatus = 503;
    await act(async () => {
      await view.queryClient.refetchQueries({ queryKey: ["/api/tasks"] });
    });
    await screen.findByText(/Could not refresh duties/);
    for (const [task, label] of FORM_LABELS_EN) {
      const item = await card(task.id);
      expect(within(item).getByRole("link", { name: label })).toBeInTheDocument();
      expectNoBareActions(item, task.id);
    }
    // A plain duty keeps its Done on the stale board, saying so.
    expect(within(await card(CLEANING.id)).getByTestId(`complete-${CLEANING.id}`)).toHaveTextContent(
      "saved against the last checked board",
    );
  });
});

describe("the board itself refuses a form duty's Done (duties-05, independent)", () => {
  it("writes no outbox record, sends nothing and strikes nothing, even if a card ever offered Done", async () => {
    // A Cleaner-role worker with no signal, the finding's scenario: the card
    // rendered a Done, then the duty turns out to be a form duty (the shared
    // predicate says so at tap time). The mutation itself must refuse.
    server.use(permissionsHandler(["tasks.view", "tasks.complete"]));
    todays = [duty(81, { title: "Day 4: deworm the batch", category: "OTHER", auto_generated: false })];
    overdue = [];
    const view = renderBoard("en");
    const done = await screen.findByTestId("complete-81");
    const skip = screen.getByTestId("skip-81");
    predicate.forceFormDuty = true;
    fireEvent.click(done);
    fireEvent.click(skip);
    await settle(50);
    expect(toastError).toHaveBeenCalledWith("Use the Record button for this duty.", { scope: "task:81" });
    expect(toastError).toHaveBeenCalledTimes(2);
    expect(await readWorkerOutbox({ actorScope: "7", farmScope: "3" })).toEqual([]);
    expect(posts).toEqual([]);
    expect(toastInfo).not.toHaveBeenCalled();
    expect(toastSuccess).not.toHaveBeenCalled();
    // No optimistic strike: the board still holds the duty as PENDING.
    expect(cachedStatus(view.queryClient, 81)).toEqual(["PENDING"]);
  });

  it("refuses in Telugu", async () => {
    todays = [duty(82, { title: "Fix the gate", category: "OTHER", auto_generated: false })];
    overdue = [];
    renderBoard("te");
    const done = await screen.findByTestId("complete-82");
    await waitFor(() => expect(done).toHaveTextContent("పూర్తయింది"));
    predicate.forceFormDuty = true;
    fireEvent.click(done);
    await settle(50);
    expect(toastError).toHaveBeenCalledWith("ఈ పనికి నమోదు బటన్ వాడండి.", { scope: "task:82" });
    expect(await readWorkerOutbox({ actorScope: "7", farmScope: "3" })).toEqual([]);
    expect(posts).toEqual([]);
  });

  it("on a mixed board, a plain duty's Done still saves and sends, and the form duty's card is untouched", async () => {
    postAnswer = "ok";
    todays = [BATCH_VACCINE, CLEANING];
    overdue = [];
    renderBoard("en");
    fireEvent.click(await screen.findByTestId(`complete-${CLEANING.id}`));
    await waitFor(() => expect(toastSuccess).toHaveBeenCalledWith("Marked done.", expect.anything()));
    expect(posts).toEqual([`${CLEANING.id}/complete`]);
    const records = await readWorkerOutbox({ actorScope: "7", farmScope: "3" });
    expect(records.map((record) => record.path)).not.toContain(`/api/tasks/${BATCH_VACCINE.id}/complete`);
    const vaccine = await card(BATCH_VACCINE.id);
    expect(within(vaccine).getByRole("link", { name: "Record vaccination" })).toBeInTheDocument();
    expectNoBareActions(vaccine, BATCH_VACCINE.id);
    expect(toastError).not.toHaveBeenCalled();
  });
});

describe("no signal: the saved shift (duties-05, independent)", () => {
  it("offers Done offline only for the plain duty; every form duty reads that it needs its form", async () => {
    todays = [SCAN, UNLINKED_KIDDING, CLEANING];
    overdue = [DOE_VACCINE];
    const view = renderBoard("en");
    await card(CLEANING.id);
    await waitFor(async () => expect((await readOfflineShift())?.tasks).toHaveLength(4));
    view.unmount();

    // The reload with no signal: the shift page, signed out.
    session.user = null;
    render(
      <LanguageProvider>
        <OfflineWorkerPage />
      </LanguageProvider>,
    );
    const plain = await screen.findByTestId(`offline-duty-${CLEANING.id}`);
    expect(within(plain).getByTestId(`offline-complete-${CLEANING.id}`)).toBeEnabled();
    for (const task of [DOE_VACCINE, SCAN, UNLINKED_KIDDING]) {
      const item = screen.getByTestId(`offline-duty-${task.id}`);
      expect(within(item).queryByTestId(`offline-complete-${task.id}`), String(task.id)).not.toBeInTheDocument();
      expect(within(item).queryByTestId(`offline-skip-${task.id}`), String(task.id)).not.toBeInTheDocument();
      expect(
        within(item).getByText("This duty needs its linked form and an online session."),
        String(task.id),
      ).toBeInTheDocument();
    }
    expect(await readWorkerOutbox({ actorScope: "7", farmScope: "3" })).toEqual([]);
  });
});
