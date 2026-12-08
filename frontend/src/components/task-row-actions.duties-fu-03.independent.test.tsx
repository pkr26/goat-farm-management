/**
 * duties-fu-03, independent tester: the web duty board (RowActions) keeps its
 * own sentence for a weighing round refused because no weight is recorded
 * (serverErrors.weighingNeedsWeights), with the plain "Complete" label and no
 * "Review the duty, then try again." suffix. These tests follow the manager's
 * whole path: the refusal, then a weight recorded, then Complete again; and
 * check that the non-retry styling never sticks to a later, different
 * refusal.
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

type Answer =
  | { kind: "refuse"; detail: string; code?: string; status?: number }
  | { kind: "network" }
  | { kind: "ok" };

function weighingRound(overrides: Partial<TaskOut> = {}): TaskOut {
  return {
    id: 191,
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

let answers: Answer[];
let completeCalls = 0;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  // 09:30 in Nizamabad on the December weigh day.
  vi.setSystemTime(new Date("2026-12-07T04:00:00Z"));
  window.localStorage.clear();
  completeCalls = 0;
  answers = [];
  vi.mocked(toast.error).mockClear();
  vi.mocked(toast.success).mockClear();
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

/** Serve the task; each Complete takes the next answer (the last repeats). */
function serve(task: TaskOut) {
  server.use(
    http.get("/api/tasks", () => HttpResponse.json(board(task))),
    http.post("/api/tasks/:id/complete", () => {
      const answer = answers[Math.min(completeCalls, answers.length - 1)];
      completeCalls += 1;
      if (answer.kind === "network") return HttpResponse.error();
      if (answer.kind === "ok") {
        return HttpResponse.json({ ...task, status: "DONE", completed_at: "2026-12-07T04:00:00Z" });
      }
      const body: Record<string, string> = { detail: answer.detail };
      if (answer.code !== undefined) body.code = answer.code;
      return HttpResponse.json(body, { status: answer.status ?? 409 });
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

describe("duties-fu-03 independent: the weighing refusal on the web board", () => {
  it.each(["en", "te"] as const)(
    "%s: refused, then a weight is recorded, then Complete closes the round",
    async (language) => {
      answers = [{ kind: "refuse", detail: DETAIL, code: "LIFECYCLE_CONFLICT" }, { kind: "ok" }];
      serve(weighingRound());
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      await renderBoardIn(language);
      const row = await rowTitled(translate(language, "taskGen.monthly_weighing_round"));
      const complete = translate(language, "tasks.complete");

      await user.click(within(row).getByRole("button", { name: complete }));
      const alert = await within(row).findByRole("alert");
      expect(alert.textContent?.trim()).toBe(translate(language, "serverErrors.weighingNeedsWeights"));
      // The web board is where the animal pages are: its sentence, not the tablet's.
      expect(alert.textContent).not.toContain(translate(language, "worker.weighingNeedsWeights"));

      // The manager records a weight on an animal page, then comes back.
      await user.click(within(row).getByRole("button", { name: complete }));

      await waitFor(() =>
        expect(toast.success).toHaveBeenCalledWith(translate(language, "tasks.toast.completed")),
      );
      expect(completeCalls).toBe(2);
      expect(within(row).queryByRole("alert")).toBeNull();
    },
  );

  it("a later, different refusal gets Retry complete and the suffix back", async () => {
    answers = [
      { kind: "refuse", detail: DETAIL, code: "LIFECYCLE_CONFLICT" },
      { kind: "refuse", detail: "Task is not pending", code: "LIFECYCLE_CONFLICT" },
    ];
    serve(weighingRound());
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await renderBoardIn("en");
    const row = await rowTitled(translate("en", "taskGen.monthly_weighing_round"));

    await user.click(within(row).getByRole("button", { name: "Complete" }));
    await within(row).findByRole("alert");
    expect(within(row).queryByRole("button", { name: "Retry complete" })).toBeNull();

    await user.click(within(row).getByRole("button", { name: "Complete" }));

    await waitFor(() =>
      expect(within(row).getByRole("alert").textContent).toContain(
        translate("en", "serverErrors.taskNotPending"),
      ),
    );
    expect(within(row).getByRole("alert").textContent).toContain(
      translate("en", "tasks.actionErrorSuffix"),
    );
    expect(within(row).getByRole("button", { name: "Retry complete" })).toBeEnabled();
  });

  it("a network failure after the weighing refusal is offered as a retry again", async () => {
    answers = [{ kind: "refuse", detail: DETAIL, code: "LIFECYCLE_CONFLICT" }, { kind: "network" }];
    serve(weighingRound());
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await renderBoardIn("te");
    const row = await rowTitled(translate("te", "taskGen.monthly_weighing_round"));
    const complete = translate("te", "tasks.complete");

    await user.click(within(row).getByRole("button", { name: complete }));
    await within(row).findByRole("alert");
    await user.click(within(row).getByRole("button", { name: complete }));

    await waitFor(() =>
      expect(
        within(row).getByRole("button", { name: translate("te", "tasks.retryComplete") }),
      ).toBeEnabled(),
    );
    expect(within(row).getByRole("alert").textContent).toContain(
      translate("te", "tasks.actionErrorSuffix"),
    );
    expect(within(row).getByRole("alert").textContent).not.toContain(
      translate("te", "serverErrors.weighingNeedsWeights"),
    );
  });

  it.each([
    ["a detail that only starts with the weighing words", `${DETAIL} today`],
    ["the web board's own translated sentence", translate("en", "serverErrors.weighingNeedsWeights")],
  ])("%s keeps the retry styling", async (_label, detail) => {
    answers = [{ kind: "refuse", detail, code: "LIFECYCLE_CONFLICT" }];
    serve(weighingRound());
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await renderBoardIn("en");
    const row = await rowTitled(translate("en", "taskGen.monthly_weighing_round"));

    await user.click(within(row).getByRole("button", { name: "Complete" }));

    const alert = await within(row).findByRole("alert");
    expect(alert.textContent).toContain(translate("en", "tasks.actionErrorSuffix"));
    expect(within(row).getByRole("button", { name: "Retry complete" })).toBeEnabled();
  });

  it("an animal-linked weighing duty refused for another reason keeps the retry styling", async () => {
    answers = [{ kind: "refuse", detail: "Task is not pending", code: "LIFECYCLE_CONFLICT" }];
    serve(
      weighingRound({
        id: 192,
        title: "Weigh doe G-14",
        title_key: null,
        title_args: {},
        auto_generated: false,
        animal_id: 14,
      }),
    );
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await renderBoardIn("en");
    const row = await rowTitled("Weigh doe G-14");

    await user.click(within(row).getByRole("button", { name: "Complete" }));

    const alert = await within(row).findByRole("alert");
    expect(alert.textContent).toContain(translate("en", "tasks.actionErrorSuffix"));
    expect(within(row).getByRole("button", { name: "Retry complete" })).toBeEnabled();
  });
});
