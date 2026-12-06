/**
 * duties-01 (be-tasks-1, fe-operations-2): the recurring-duty confirmation
 * tells the truth for every category.
 *
 * Completing a recurring duty now schedules its next occurrence for
 * max(due, today) + N days, CLEANING included (it used to wait for the
 * supervisor's verification and be dated from that day). A cleaning adds a
 * line that the supervisor's later check does not move that date. A duty the
 * supervisor sent back already scheduled its successor when it was first
 * completed, so its confirmation promises no new date. Other categories keep
 * the plain promise.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut, TaskTabsOut } from "@/api/generated/models";
import TasksPage from "@/app/(app)/tasks/page";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const TODAY = "2026-11-24";

function duty(overrides: Partial<TaskOut> = {}): TaskOut {
  return {
    id: 41,
    title: "Daily kidding-pen scrub",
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
    recurring_series_id: "kidding-pen-scrub",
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
    created_at: `${TODAY}T00:35:00Z`,
    created_by_id: null,
    action_url: null,
    ...overrides,
  };
}

function board(task: TaskOut): TaskTabsOut {
  return {
    today: [task],
    overdue: [],
    upcoming: [],
    awaiting: [],
    completed: [],
    today_total: 1,
    today_offset: 0,
    overdue_total: 0,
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
  // 08:30 in Nizamabad.
  vi.setSystemTime(new Date(`${TODAY}T03:00:00Z`));
  window.localStorage.clear();
  completed = [];
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function openConfirmation(task: TaskOut, language: "en" | "te" = "en") {
  server.use(
    http.get("/api/tasks", () => HttpResponse.json(board(task))),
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
  const table = await screen.findByRole("table");
  const row = (await within(table).findByText(task.title)).closest("tr");
  if (!row) throw new Error("no row for the duty");
  await user.click(within(row).getByRole("button", { name: translate(language, "tasks.complete") }));
  const dialog = await screen.findByRole("dialog");
  return { dialog, user };
}

describe("the recurring-duty confirmation (duties-01)", () => {
  it("promises tomorrow's cleaning and says the supervisor's check does not move it", async () => {
    const { dialog, user } = await openConfirmation(duty());

    expect(dialog).toHaveTextContent(
      "This duty repeats every 1 days. Completing it now schedules the next occurrence for 25 Nov 2026.",
    );
    expect(within(dialog).getByTestId("recur-verify-note-41")).toHaveTextContent(
      "A supervisor still checks this cleaning. The check does not change the next date.",
    );
    expect(dialog).not.toHaveTextContent("sent back for rework");

    await user.click(within(dialog).getByRole("button", { name: "Complete duty" }));
    await waitFor(() => expect(completed).toEqual(["41"]));
  });

  it("shows the Telugu note to a Telugu reader", async () => {
    const { dialog } = await openConfirmation(duty(), "te");

    expect(within(dialog).getByTestId("recur-verify-note-41")).toHaveTextContent(
      translate("te", "tasks.recurConfirm.verifyNote"),
    );
    expect(dialog).not.toHaveTextContent("supervisor");
  });

  it("promises no new date for a cleaning sent back for rework", async () => {
    const { dialog, user } = await openConfirmation(
      duty({
        due_date: "2026-11-23",
        verification_note: "Corners still dirty",
        rejected_by_id: 2,
        rejected_at: `${TODAY}T02:40:00Z`,
        completed_by_id: 3,
        completed_at: "2026-11-23T12:00:00Z",
      }),
    );

    expect(dialog).toHaveTextContent(
      "This duty was sent back for rework. Completing it again keeps the existing schedule.",
    );
    expect(dialog).not.toHaveTextContent("schedules the next occurrence for");
    expect(within(dialog).getByTestId("recur-verify-note-41")).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Complete duty" }));
    await waitFor(() => expect(completed).toEqual(["41"]));
  });

  it("keeps the plain promise for a duty no supervisor checks", async () => {
    const { dialog } = await openConfirmation(
      duty({ title: "Refill the water troughs", category: "OTHER", recur_days: 7 }),
    );

    expect(dialog).toHaveTextContent(
      "This duty repeats every 7 days. Completing it now schedules the next occurrence for 1 Dec 2026.",
    );
    expect(within(dialog).queryByTestId("recur-verify-note-41")).toBeNull();
    expect(dialog).not.toHaveTextContent("supervisor");
    expect(dialog).not.toHaveTextContent("sent back for rework");
  });
});
