/**
 * herd-vaccines-01-cadence verification round 1 (HV-R1-F2): the skip dialog
 * of a farm's first PPR and goat pox rounds, on the web duty board, says in
 * the owner's language that the skip puts the round off (its goats, one
 * added by hand too, are listed again at the next 1st or 15th) but never
 * undoes a person's 'Not eligible' or 'No dose owed': the first rounds leave
 * such a goat to the 15 December round or a list she is added to.
 */

import { screen, within } from "@testing-library/react";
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

// A real first-round session: 15 March 2027 (March is no worm-check month).
const TODAY = "2027-03-15";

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

const PPR_FIRST = duty(
  81,
  "First PPR round (2027-03-15) — listed animals only (young kids get it in the kids' rounds); next: 15 December",
  {
    category: "VACCINE",
    title_key: "ppr_first_round",
    title_args: { session: TODAY, due_date: TODAY, components: ["PPR"] },
    action_url: "/health/new?task_id=81",
    requires_form: true,
  },
);
const POX_FIRST = duty(
  82,
  "First Goat Pox round (2027-03-15) — listed animals only (young kids get it in the kids' rounds); next: 15 December",
  {
    category: "VACCINE",
    title_key: "goat_pox_first_round",
    title_args: { session: TODAY, due_date: TODAY, components: ["Goat Pox"] },
    action_url: "/health/new?task_id=82",
    requires_form: true,
  },
);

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
  vi.setSystemTime(new Date("2027-03-15T04:00:00Z"));
  window.localStorage.clear();
  server.use(http.get("/api/tasks", () => HttpResponse.json(board([PPR_FIRST, POX_FIRST]))));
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

async function rowOf(pattern: RegExp): Promise<HTMLElement> {
  const table = await screen.findByRole("table");
  const cell = await within(table).findByText(pattern);
  const found = cell.closest("tr");
  if (!found) throw new Error(`no row for ${pattern}`);
  return found;
}

describe("a farm's first round's skip dialog (HV-R1-F2)", () => {
  it.each(["en", "te"] as const)("says the skip keeps a person's decision (%s)", async (language) => {
    const user = userEvent.setup();
    await renderIn(language);
    const rows: [RegExp, number][] = language === "en"
      ? [[/^First PPR round/, 81], [/^First Goat Pox round/, 82]]
      : [[/^మొదటి PPR టీకా రౌండ్/, 81], [/^మొదటి మేకల మశూచి/, 82]];
    // The decided kinds, as the round panel's picker names them.
    const decided = language === "en"
      ? ["'Not eligible' or 'No dose owed'"]
      : [
        `'${translate("te", "health.round.exclusionKind.NOT_ELIGIBLE").split(" (")[0]}'`,
        `'${translate("te", "health.round.exclusionKind.NO_DOSE_OWED").split(" (")[0]}'`,
      ];
    for (const [pattern, id] of rows) {
      const row = await rowOf(pattern);
      await user.click(within(row).getByRole("button", { name: translate(language, "tasks.skip") }));
      const dialog = await screen.findByRole("dialog");
      const hint = within(dialog).getByTestId(`skip-vaccine-hint-${id}`);
      expect(hint).toHaveTextContent(translate(language, "tasks.skip.firstRoundHint"));
      for (const words of decided) expect(hint.textContent).toContain(words);
      await user.click(within(dialog).getByRole("button", { name: translate(language, "common.cancel") }));
      await vi.waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    }
  });
});
