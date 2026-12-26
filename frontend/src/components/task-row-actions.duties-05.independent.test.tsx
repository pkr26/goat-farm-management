/**
 * duties-05, independent tester (round 1): the web duty board (RowActions)
 * never offers Complete on a duty the server marks `requires_form`, whichever
 * way the board draws it.
 *
 * The implementer's test reads the desktop table on the Today tab. The board
 * also draws every duty as a phone card (`touch`), and a generated scan or
 * kidding duty that lost its link sits on the Overdue and Upcoming tabs as
 * well; each of these must say that no form is linked instead of offering a
 * Complete the server refuses (409 "Use the linked form to complete this
 * duty").
 */

import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut, TaskTabsOut } from "@/api/generated/models";
import TasksPage from "@/app/(app)/tasks/page";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

const { search } = vi.hoisted(() => ({ search: { value: "" } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => new URLSearchParams(search.value),
  useParams: () => ({}),
}));

const TODAY = "2026-12-16";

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

// Generated form duties whose breeding record link is gone.
const UNLINKED_KIDDING = duty(91, "Kidding due (link lost)", { category: "KIDDING_DUE", requires_form: true });
// Animal-linked generated scan: the server refuses its bare skip too.
const UNLINKED_SCAN = duty(92, "Pregnancy check (link lost)", {
  category: "ULTRASOUND",
  animal_id: 6,
  requires_form: true,
});
const OVERDUE_KIDDING = duty(93, "Kidding due last week (link lost)", {
  category: "KIDDING_DUE",
  due_date: "2026-12-09",
  requires_form: true,
});
const UPCOMING_SCAN = duty(94, "Pregnancy check next week (link lost)", {
  category: "ULTRASOUND",
  due_date: "2026-12-23",
  requires_form: true,
});
// A linked dose due next week: its form opens on the due date (unchanged).
const UPCOMING_VACCINE = duty(95, "CCPP round (2027)", {
  category: "VACCINE",
  due_date: "2026-12-23",
  action_url: "/health/new?task_id=95",
  requires_form: true,
});
const PLAIN = duty(96, "Fix the gate", { auto_generated: false });

function board(rows: Partial<Pick<TaskTabsOut, "today" | "overdue" | "upcoming">>): TaskTabsOut {
  const today = rows.today ?? [];
  const overdue = rows.overdue ?? [];
  const upcoming = rows.upcoming ?? [];
  return {
    today,
    overdue,
    upcoming,
    awaiting: [],
    completed: [],
    today_total: today.length,
    today_offset: 0,
    overdue_total: overdue.length,
    overdue_offset: 0,
    upcoming_total: upcoming.length,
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
  vi.setSystemTime(new Date("2026-12-16T04:00:00Z"));
  window.localStorage.clear();
  search.value = "";
  server.use(
    http.get("/api/tasks", () =>
      HttpResponse.json(
        board({
          today: [UNLINKED_KIDDING, UNLINKED_SCAN, PLAIN],
          overdue: [OVERDUE_KIDDING],
          upcoming: [UPCOMING_SCAN, UPCOMING_VACCINE],
        }),
      ),
    ),
  );
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function renderIn(language: "en" | "te", tab = "") {
  search.value = tab;
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const view = renderWithProviders(
    <LanguageProvider>
      <TasksPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
  await view.waitForAuthIdle();
}

/** The duty's desktop table row and its phone card: the board draws both. */
async function bothViews(title: string): Promise<{ row: HTMLElement; card: HTMLElement }> {
  const titles = await screen.findAllByText(title);
  const inTable = titles.find((element) => element.closest("table") !== null);
  const inCards = titles.find((element) => element.closest("table") === null);
  const row = inTable?.closest("tr");
  // The phone card: the title's paragraph sits in the card's text block.
  const card = inCards?.parentElement?.parentElement;
  if (!row || !card) throw new Error(`${title}: expected a table row and a phone card`);
  return { row: row as HTMLElement, card };
}

describe("form duties with no usable link on the web duty board (duties-05, independent)", () => {
  it("offers no Complete in the table or on the phone card, and says why in both", async () => {
    await renderIn("en");
    for (const task of [UNLINKED_KIDDING, UNLINKED_SCAN]) {
      const { row, card } = await bothViews(task.title);
      for (const [where, scope] of [
        ["table", row],
        ["card", card],
      ] as const) {
        const label = `${task.title} (${where})`;
        expect(within(scope).queryByRole("button", { name: /Complete/ }), label).not.toBeInTheDocument();
        expect(within(scope).getByText("No form is linked to this duty."), label).toBeInTheDocument();
        expect(within(scope).queryByRole("link"), label).not.toBeInTheDocument();
      }
    }
    // The kidding duty keeps its typed-reason Skip; the animal-linked scan,
    // whose bare skip the server refuses too, offers nothing to press.
    for (const scope of Object.values(await bothViews(UNLINKED_KIDDING.title))) {
      expect(within(scope).getByRole("button", { name: "Skip" })).toBeEnabled();
    }
    for (const scope of Object.values(await bothViews(UNLINKED_SCAN.title))) {
      expect(within(scope).queryAllByRole("button")).toEqual([]);
    }
    // The plain duty still completes from both.
    for (const scope of Object.values(await bothViews(PLAIN.title))) {
      expect(within(scope).getByRole("button", { name: "Complete" })).toBeEnabled();
      expect(within(scope).queryByText("No form is linked to this duty.")).not.toBeInTheDocument();
    }
  });

  it("offers no Complete on the Overdue tab", async () => {
    await renderIn("en", "tab=overdue");
    const { row, card } = await bothViews(OVERDUE_KIDDING.title);
    for (const scope of [row, card]) {
      expect(within(scope).queryByRole("button", { name: /Complete/ })).not.toBeInTheDocument();
      expect(within(scope).getByText("No form is linked to this duty.")).toBeInTheDocument();
    }
  });

  it("offers no Complete on the Upcoming tab, and a linked dose still waits for its due date", async () => {
    await renderIn("en", "tab=upcoming");
    const scan = await bothViews(UPCOMING_SCAN.title);
    for (const scope of [scan.row, scan.card]) {
      expect(within(scope).queryByRole("button", { name: /Complete/ })).not.toBeInTheDocument();
      expect(within(scope).queryByRole("link")).not.toBeInTheDocument();
    }
    const vaccine = await bothViews(UPCOMING_VACCINE.title);
    for (const scope of [vaccine.row, vaccine.card]) {
      expect(within(scope).queryByRole("button", { name: /Complete/ })).not.toBeInTheDocument();
      expect(within(scope).queryByRole("link", { name: "Open form" })).not.toBeInTheDocument();
      expect(
        within(scope).getByText("Not due yet — the linked form opens on the due date."),
      ).toBeInTheDocument();
    }
  });

  it("says it in Telugu on the phone card too", async () => {
    await renderIn("te");
    const { row, card } = await bothViews(UNLINKED_KIDDING.title);
    for (const scope of [row, card]) {
      expect(await within(scope).findByText("ఈ పనికి వివరాలు నమోదు చేసే లింక్ లేదు.")).toBeInTheDocument();
      expect(within(scope).queryByRole("button", { name: "పూర్తి చేయండి" })).not.toBeInTheDocument();
    }
  });
});
