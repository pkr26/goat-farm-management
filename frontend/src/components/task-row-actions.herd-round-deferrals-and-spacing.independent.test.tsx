/**
 * herd-round-deferrals-and-spacing, independent tester (verification round 3).
 *
 * The round-2 repair's skip line (P2 step 4) on the web duty board, for the
 * herd-level lists the implementer's test leaves out: a young-stock booster
 * round and a quarantine catch-up round are vaccine lists, so their skip
 * dialog says the herd skips that dose (to put it off, leave it open), in
 * English and in Telugu; a worm check is a drench list (never owed), so its
 * skip dialog has no vaccine line. The line sits before the reason box, so
 * the owner reads it before typing a reason and confirming.
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut, TaskTabsOut } from "@/api/generated/models";
import TasksPage from "@/app/(app)/tasks/page";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { resolveTaskTitle } from "@/lib/task-title";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const TODAY = "2027-03-01";

function duty(id: number, title: string, overrides: Partial<TaskOut>): TaskOut {
  return {
    id,
    title,
    title_key: null,
    title_args: {},
    due_date: TODAY,
    status: "PENDING",
    category: "OTHER",
    auto_generated: true,
    animal_id: null,
    purchase_batch_id: null,
    breeding_record_id: null,
    assigned_role_id: null,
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
    created_at: `${TODAY}T00:30:00Z`,
    created_by_id: null,
    action_url: null,
    requires_form: false,
    ...overrides,
  };
}

const WORM_CHECK = duty(81, "Worm check (March 2027)", {
  category: "DEWORMING",
  title_key: "deworming_round",
  title_args: { year: 2027, month: "March", due_date: TODAY },
  action_url: "/health/new?task_id=81",
  requires_form: true,
});
const BOOSTER = duty(82, "Booster round (March 2027): FMD — listed animals only", {
  category: "VACCINE",
  title_key: "young_stock_booster_round",
  title_args: { year: 2027, month: "March", components: ["FMD"], due_date: TODAY },
  action_url: "/health/new?task_id=82",
  requires_form: true,
});
const CATCH_UP = duty(83, "Catch-up after quarantine (batch #4): CCPP — listed animals only", {
  category: "VACCINE",
  title_key: "quarantine_release_catch_up_round",
  title_args: { batch_id: 4, components: ["CCPP"], source_task_ids: [9], due_date: TODAY },
  action_url: "/health/new?task_id=83",
  requires_form: true,
});

function board(today: TaskOut[]): TaskTabsOut {
  return {
    today,
    overdue: [],
    upcoming: [],
    awaiting: [],
    completed: [],
    today_total: today.length,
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

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2027-03-01T04:00:00Z"));
  window.localStorage.clear();
  server.use(
    http.get("/api/tasks", () => HttpResponse.json(board([WORM_CHECK, BOOSTER, CATCH_UP]))),
  );
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function renderIn(language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const view = renderWithProviders(
    <LanguageProvider>
      <TasksPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
  await view.waitForAuthIdle();
}

/** The duty's row, found by the title the board renders in ``language``. */
async function rowOfDuty(task: TaskOut, language: "en" | "te"): Promise<HTMLElement> {
  const table = await screen.findByRole("table");
  const cell = await within(table).findByText(resolveTaskTitle(task, language));
  const found = cell.closest("tr");
  if (!found) throw new Error(`no row for duty ${task.id}`);
  return found;
}

describe("the skip line on the other herd-level lists (verification round 3)", () => {
  it.each(["en", "te"] as const)(
    "a booster or catch-up vaccine round says it before the reason; a worm check does not (%s)",
    async (language) => {
      const user = userEvent.setup();
      await renderIn(language);
      const cases: [TaskOut, boolean][] = [
        [BOOSTER, true],
        [CATCH_UP, true],
        [WORM_CHECK, false],
      ];
      for (const [task, vaccineList] of cases) {
        const id = task.id;
        const row = await rowOfDuty(task, language);
        await user.click(
          within(row).getByRole("button", { name: translate(language, "tasks.skip") }),
        );
        const dialog = await screen.findByRole("dialog");
        const hint = within(dialog).queryByTestId(`skip-vaccine-hint-${id}`);
        if (vaccineList) {
          expect(hint).toHaveTextContent(translate(language, "tasks.skip.vaccineRoundHint"));
          expect(dialog).not.toHaveTextContent(translate(language, "tasks.skip.owedRoundHint"));
          // Read before the reason box: the line precedes the reason field.
          const reason = within(dialog).getByLabelText(translate(language, "tasks.skip.reason"));
          expect(
            hint?.compareDocumentPosition(reason) ?? 0,
          ).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
        } else {
          expect(hint).not.toBeInTheDocument();
          expect(dialog).not.toHaveTextContent(translate(language, "tasks.skip.vaccineRoundHint"));
        }
        await user.click(
          within(dialog).getByRole("button", { name: translate(language, "common.cancel") }),
        );
        await vi.waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      }
    },
  );
});
