/**
 * duties-fu-03 on the web duty board (RowActions): a bare Complete on the
 * monthly weighing round is refused while no weight is recorded (409, backend
 * api/tasks.py WEIGHING_NEEDS_WEIGHTS_DETAIL). The web board keeps its own
 * sentence (serverErrors.weighingNeedsWeights): here the animal pages exist,
 * so "open each animal and use Record weight" can be followed.
 *
 * Trying again changes nothing until a weight is recorded, so the button
 * keeps its "Complete" label (not "Retry complete") and the inline error
 * leaves out "Review the duty, then try again." (tasks.actionErrorSuffix).
 * Any other refusal keeps both.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut, TaskTabsOut } from "@/api/generated/models";
import TasksPage from "@/app/(app)/tasks/page";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({
  toast: { success: vi.fn(), info: vi.fn(), error: vi.fn(), warning: vi.fn() },
}));

/** Byte-exact backend detail (api/tasks.py WEIGHING_NEEDS_WEIGHTS_DETAIL). */
const DETAIL =
  "Record the weights first (animal page › Record weight), or skip this round with a reason";
const TODAY = "2026-12-07";

function weighingRound(overrides: Partial<TaskOut> = {}): TaskOut {
  return {
    id: 91,
    title: "Monthly weighing round — record weights; grow-out buckets first",
    title_key: "monthly_weighing_round",
    title_args: { due_date: TODAY },
    due_date: TODAY,
    status: "PENDING",
    category: "WEIGHING",
    auto_generated: true,
    animal_id: null,
    purchase_batch_id: null,
    breeding_record_id: null,
    assigned_role_id: 2,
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

let completeCalls = 0;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  // 09:30 in Nizamabad: the manager enters the Mover's weigh sheet.
  vi.setSystemTime(new Date("2026-12-07T04:00:00Z"));
  window.localStorage.clear();
  completeCalls = 0;
  vi.mocked(toast.error).mockClear();
  vi.mocked(toast.success).mockClear();
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

function serve(task: TaskOut, refusal: { detail: string; code?: string }) {
  server.use(
    http.get("/api/tasks", () => HttpResponse.json(board(task))),
    http.post("/api/tasks/:id/complete", () => {
      completeCalls += 1;
      return HttpResponse.json(refusal, { status: 409 });
    }),
  );
}

async function renderBoardIn(language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const view = renderWithProviders(
    <LanguageProvider>
      <TasksPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
  await view.waitForAuthIdle();
  return view;
}

async function rowTitled(title: string): Promise<HTMLElement> {
  const table = await screen.findByRole("table");
  const cell = await within(table).findByText(title);
  const row = cell.closest("tr");
  if (!row) throw new Error(`no row for ${title}`);
  return row;
}

describe("the weighing refusal on the web board (duties-fu-03)", () => {
  it.each(["en", "te"] as const)(
    "%s: shows the web sentence, keeps the Complete label and leaves out the retry suffix",
    async (language) => {
      serve(weighingRound(), { detail: DETAIL, code: "LIFECYCLE_CONFLICT" });
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      await renderBoardIn(language);
      const row = await rowTitled(translate(language, "taskGen.monthly_weighing_round"));
      const complete = translate(language, "tasks.complete");

      await user.click(within(row).getByRole("button", { name: complete }));

      const alert = await within(row).findByRole("alert");
      const sentence = translate(language, "serverErrors.weighingNeedsWeights");
      expect(alert.textContent?.trim()).toBe(sentence);
      expect(alert.textContent).not.toContain(translate(language, "tasks.actionErrorSuffix"));
      // The tablet's sentence is for the tablet only.
      expect(alert.textContent).not.toContain(translate(language, "worker.weighingNeedsWeights"));
      await waitFor(() => expect(toast.error).toHaveBeenCalledWith(sentence));
      expect(completeCalls).toBe(1);
      expect(within(row).getByRole("button", { name: complete })).toBeEnabled();
      expect(
        within(row).queryByRole("button", { name: translate(language, "tasks.retryComplete") }),
      ).toBeNull();
    },
  );

  it("handles a manual herd-level weighing duty the same way, without a code", async () => {
    serve(
      weighingRound({
        id: 92,
        title: "Weigh the growers before the morning feed",
        title_key: null,
        title_args: {},
        auto_generated: false,
      }),
      { detail: DETAIL },
    );
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await renderBoardIn("en");
    const row = await rowTitled("Weigh the growers before the morning feed");

    await user.click(within(row).getByRole("button", { name: "Complete" }));

    const alert = await within(row).findByRole("alert");
    expect(alert.textContent?.trim()).toBe(translate("en", "serverErrors.weighingNeedsWeights"));
    expect(within(row).getByRole("button", { name: "Complete" })).toBeEnabled();
  });

  it("leaves out the suffix in a repeating duty's confirmation too", async () => {
    serve(
      weighingRound({
        id: 93,
        title: "Weigh the growers every fortnight",
        title_key: null,
        title_args: {},
        auto_generated: false,
        recur_days: 14,
        recurring_series_id: "series-93",
      }),
      { detail: DETAIL, code: "LIFECYCLE_CONFLICT" },
    );
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await renderBoardIn("en");
    const row = await rowTitled("Weigh the growers every fortnight");

    await user.click(within(row).getByRole("button", { name: "Complete" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(
      within(dialog).getByRole("button", { name: translate("en", "tasks.recurConfirm.confirm") }),
    );

    // The in-flight row re-renders its dialog: look it up again.
    const sentence = translate("en", "serverErrors.weighingNeedsWeights");
    const alert = await waitFor(() => {
      const found = within(screen.getByRole("dialog")).getByRole("alert");
      expect(found.textContent?.trim()).toBe(sentence);
      return found;
    });
    expect(alert.textContent).not.toContain(translate("en", "tasks.actionErrorSuffix"));
    expect(completeCalls).toBe(1);
  });

  it("keeps Retry complete and the suffix for any other refusal", async () => {
    serve(weighingRound(), { detail: "Task is not pending", code: "LIFECYCLE_CONFLICT" });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await renderBoardIn("en");
    const row = await rowTitled(translate("en", "taskGen.monthly_weighing_round"));

    await user.click(within(row).getByRole("button", { name: "Complete" }));

    const alert = await within(row).findByRole("alert");
    expect(alert.textContent).toContain(translate("en", "serverErrors.taskNotPending"));
    expect(alert.textContent).toContain(translate("en", "tasks.actionErrorSuffix"));
    expect(
      within(row).getByRole("button", { name: translate("en", "tasks.retryComplete") }),
    ).toBeEnabled();
  });
});
