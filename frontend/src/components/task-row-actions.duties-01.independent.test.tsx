/**
 * duties-01 independent tests (be-tasks-1, fe-operations-2): the recurring
 * confirmation must tell a cleaner the truth.
 *
 * Completing a recurring duty schedules its next occurrence for
 * max(due, farm today) + N days, cleaning included: the supervisor's later
 * check no longer holds the next scrub back or re-dates it. A cleaning adds a
 * line saying so; a scrub sent back for rework already scheduled the next one
 * when it was first completed, so its confirmation promises no new date. The
 * cleaner works from the tablet card (touch) as well as the table, in Telugu
 * as well as English.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut, TaskTabsOut } from "@/api/generated/models";
import TasksPage from "@/app/(app)/tasks/page";
import { formatDate } from "@/lib/format";
import en from "@/lib/i18n/en";
import { interpolate, LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

const navigation = vi.hoisted(() => ({ search: "" }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => new URLSearchParams(navigation.search),
  useParams: () => ({}),
}));

const TODAY = "2026-11-24";

function teText(key: keyof typeof en): string {
  const value = te[key];
  if (value === undefined) throw new Error(`no Telugu for ${key}`);
  return value;
}

function scrub(overrides: Partial<TaskOut> = {}): TaskOut {
  return {
    id: 77,
    title: "Kidding-pen scrub",
    title_key: null,
    title_args: {},
    due_date: TODAY,
    status: "PENDING",
    category: "CLEANING",
    auto_generated: false,
    animal_id: null,
    purchase_batch_id: null,
    breeding_record_id: null,
    assigned_role_id: null,
    assigned_user_id: null,
    recur_days: 1,
    recurring_series_id: "pen-scrub-series",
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
    created_at: "2026-11-20T00:35:00Z",
    created_by_id: null,
    action_url: null,
    ...overrides,
  };
}

function boardWith(task: TaskOut, tab: "today" | "overdue"): TaskTabsOut {
  return {
    today: tab === "today" ? [task] : [],
    overdue: tab === "overdue" ? [task] : [],
    upcoming: [],
    awaiting: [],
    completed: [],
    today_total: tab === "today" ? 1 : 0,
    today_offset: 0,
    overdue_total: tab === "overdue" ? 1 : 0,
    overdue_offset: 0,
    upcoming_total: 0,
    upcoming_offset: 0,
    awaiting_total: 0,
    awaiting_offset: 0,
    active_limit: 50,
    completed_total: 0,
    completed_limit: 50,
    completed_offset: 0,
  };
}

let completed: string[] = [];

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  // 08:30 on the farm in Nizamabad.
  vi.setSystemTime(new Date(`${TODAY}T03:00:00Z`));
  window.localStorage.clear();
  completed = [];
  navigation.search = "";
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  document.documentElement.lang = "en";
  navigation.search = "";
});

type Surface = "table" | "card";

async function openComplete(
  task: TaskOut,
  {
    tab = "today",
    language = "en",
    surface = "table",
  }: { tab?: "today" | "overdue"; language?: "en" | "te"; surface?: Surface } = {},
) {
  navigation.search = tab === "today" ? "" : `tab=${tab}`;
  server.use(
    http.get("/api/tasks", () => HttpResponse.json(boardWith(task, tab))),
    http.post("/api/tasks/:id/complete", ({ params }) => {
      completed.push(String(params.id));
      return HttpResponse.json({ ...task, status: "DONE", completed_at: `${TODAY}T03:01:00Z` });
    }),
  );
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  const view = renderWithProviders(
    <LanguageProvider>
      <TasksPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
  await view.waitForAuthIdle();
  const completeName = language === "te" ? teText("tasks.complete") : en["tasks.complete"];
  await screen.findAllByText(task.title);
  const buttons = await screen.findAllByRole("button", { name: completeName });
  const button = buttons.find((candidate) =>
    surface === "table" ? candidate.closest("table") !== null : candidate.closest("table") === null,
  );
  if (!button) throw new Error(`no ${surface} complete button for the duty`);
  await user.click(button);
  return { user, dialog: screen.queryByRole("dialog") };
}

describe("the recurring cleaning confirmation (duties-01, independent)", () => {
  it("dates an overdue scrub's successor from today, not its stale due date, and says the check does not move it", async () => {
    const { user, dialog } = await openComplete(scrub({ due_date: "2026-11-21" }), {
      tab: "overdue",
    });
    if (!dialog) throw new Error("no confirmation");

    expect(dialog).toHaveTextContent(
      "This duty repeats every 1 days. Completing it now schedules the next occurrence for 25 Nov 2026.",
    );
    expect(dialog).not.toHaveTextContent("22 Nov 2026");
    expect(within(dialog).getByTestId("recur-verify-note-77")).toHaveTextContent(
      en["tasks.recurConfirm.verifyNote"],
    );
    // The old promise for cleaning ("created when a supervisor verifies")
    // must not come back: the schedule no longer waits for the check.
    expect(dialog).not.toHaveTextContent(/when a supervisor verifies/i);

    await user.click(within(dialog).getByRole("button", { name: en["tasks.recurConfirm.confirm"] }));
    await waitFor(() => expect(completed).toEqual(["77"]));
  });

  it("shows the cleaner's tablet card the Telugu promise and note for a weekly deep clean", async () => {
    const { user, dialog } = await openComplete(
      scrub({ title: "Weekly deep clean", recur_days: 7 }),
      { language: "te", surface: "card" },
    );
    if (!dialog) throw new Error("no confirmation");

    expect(dialog).toHaveTextContent(
      interpolate(teText("tasks.recurConfirm.body"), {
        days: 7,
        date: formatDate("2026-12-01", "te"),
      }),
    );
    expect(within(dialog).getByTestId("recur-verify-note-77")).toHaveTextContent(
      teText("tasks.recurConfirm.verifyNote"),
    );
    expect(dialog).not.toHaveTextContent(/supervisor|Completing|rework/);

    await user.click(
      within(dialog).getByRole("button", { name: teText("tasks.recurConfirm.confirm") }),
    );
    await waitFor(() => expect(completed).toEqual(["77"]));
  });

  it("promises no new date in Telugu for a scrub sent back for rework", async () => {
    const reworkBody = teText("tasks.recurConfirm.reworkBody");
    const { user, dialog } = await openComplete(
      scrub({
        due_date: "2026-11-22",
        verification_note: "మూలలు శుభ్రంగా లేవు",
        rejected_by_id: 2,
        rejected_at: `${TODAY}T02:40:00Z`,
        completed_by_id: 3,
        completed_at: "2026-11-22T12:00:00Z",
      }),
      { tab: "overdue", language: "te", surface: "card" },
    );
    if (!dialog) throw new Error("no confirmation");

    expect(dialog).toHaveTextContent(reworkBody);
    // No date promise at all: neither the plain body nor any formatted date.
    const plainBodyHead = teText("tasks.recurConfirm.body").split("{date}")[0];
    expect(dialog).not.toHaveTextContent(plainBodyHead.trim());
    expect(dialog).not.toHaveTextContent(formatDate("2026-11-25", "te"));
    expect(dialog).not.toHaveTextContent(formatDate("2026-11-23", "te"));
    expect(within(dialog).getByTestId("recur-verify-note-77")).toHaveTextContent(
      teText("tasks.recurConfirm.verifyNote"),
    );
    expect(dialog).not.toHaveTextContent(/sent back|supervisor/);
    // The row the cleaner tapped still shows why it came back.
    expect(
      screen.getAllByText(interpolate(teText("tasks.sentBack"), { note: "మూలలు శుభ్రంగా లేవు" })),
    ).not.toHaveLength(0);

    await user.click(
      within(dialog).getByRole("button", { name: teText("tasks.recurConfirm.confirm") }),
    );
    await waitFor(() => expect(completed).toEqual(["77"]));
  });

  it("adds no supervisor line to a recurring feed duty", async () => {
    const { dialog } = await openComplete(
      scrub({ title: "Refill the mineral lick", category: "FEED", recur_days: 3 }),
    );
    if (!dialog) throw new Error("no confirmation");

    expect(dialog).toHaveTextContent(
      "This duty repeats every 3 days. Completing it now schedules the next occurrence for 27 Nov 2026.",
    );
    expect(within(dialog).queryByTestId("recur-verify-note-77")).toBeNull();
    expect(dialog).not.toHaveTextContent(/supervisor|rework/);
  });

  it("shows only the refresh alert when the cached interval is unusable, even for a reworked scrub", async () => {
    const { dialog } = await openComplete(
      scrub({
        recur_days: 0,
        verification_note: "Redo",
        rejected_by_id: 2,
        rejected_at: `${TODAY}T02:40:00Z`,
      }),
    );
    if (!dialog) throw new Error("no confirmation");

    expect(within(dialog).getByRole("alert")).toHaveTextContent(en["tasks.recurConfirm.invalid"]);
    expect(within(dialog).queryByTestId("recur-verify-note-77")).toBeNull();
    expect(dialog).not.toHaveTextContent(/rework|schedules the next occurrence/);
    expect(
      within(dialog).getByRole("button", { name: en["tasks.recurConfirm.confirm"] }),
    ).toBeDisabled();
    expect(completed).toEqual([]);
  });

  it("completes a one-off cleaning without any recurring confirmation", async () => {
    const { dialog } = await openComplete(scrub({ recur_days: null, recurring_series_id: null }));

    expect(dialog).toBeNull();
    await waitFor(() => expect(completed).toEqual(["77"]));
    expect(screen.queryByTestId("recur-verify-note-77")).toBeNull();
  });
});

describe("the new duties-01 strings", () => {
  it("are real Telugu, not English left in te.ts", () => {
    for (const key of ["tasks.recurConfirm.reworkBody", "tasks.recurConfirm.verifyNote"] as const) {
      const telugu = teText(key);
      expect(telugu).not.toEqual(en[key]);
      expect(telugu).toMatch(/[ఀ-౿]/);
      expect(telugu).not.toMatch(/[A-Za-z]/);
    }
  });

  it("keep the English promise honest about cleaning and rework", () => {
    expect(en["tasks.recurConfirm.verifyNote"]).toMatch(/does not change the next date/);
    expect(en["tasks.recurConfirm.reworkBody"]).toMatch(/sent back for rework/);
    expect(en["tasks.recurConfirm.reworkBody"]).not.toMatch(/\{date\}/);
  });
});
