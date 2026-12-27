/**
 * herd-vaccines-01-cadence, independent tests (verification round 3): what
 * the web board's Skip dialog tells the owner about each herd vaccine round
 * of the new calendar, in English and Telugu.
 *
 * - A farm's first PPR and goat pox rounds show the first-round line
 *   (tasks.skip.firstRoundHint): the skip puts the round off, and since
 *   verification round 2 the only remedies it names for a goat a person left
 *   out are ones the app has: an open first round she is added to by hand,
 *   or the vet's dose on her own record (never a 'later list').
 * - The 15 December PPR and goat pox rounds and the 1 May ET round are not
 *   first rounds: a skip there means the herd does not get the dose this time
 *   (tasks.skip.vaccineRoundHint), so their dialog must never promise that the
 *   goats come back at the next 1st or 15th.
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut, TaskTabsOut } from "@/api/generated/models";
import TasksPage from "@/app/(app)/tasks/page";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate, type Language } from "@/lib/i18n";
import type { MessageKey } from "@/lib/i18n/en";
import { resolveTaskTitle } from "@/lib/task-title";
import { server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

// 15 December 2027: the farm's first 15 December rounds are issued while its
// 15 November first rounds are still open (both on the board that day).
const TODAY = "2027-12-15";
const SESSION = "2027-11-15";

function duty(id: number, title: string, overrides: Partial<TaskOut>): TaskOut {
  return {
    id,
    title,
    title_key: null,
    title_args: {},
    due_date: TODAY,
    status: "PENDING",
    category: "VACCINE",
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
    action_url: `/health/new?task_id=${id}`,
    requires_form: true,
    ...overrides,
  };
}

const PPR_FIRST = duty(
  91,
  `First PPR round (${SESSION}) — listed animals only (young kids get it in the kids' rounds); next: 15 December`,
  {
    title_key: "ppr_first_round",
    title_args: { session: SESSION, due_date: SESSION, components: ["PPR"] },
    due_date: SESSION,
  },
);
const POX_FIRST = duty(
  92,
  `First Goat Pox round (${SESSION}) — listed animals only (young kids get it in the kids' rounds); next: 15 December`,
  {
    title_key: "goat_pox_first_round",
    title_args: { session: SESSION, due_date: SESSION, components: ["Goat Pox"] },
    due_date: SESSION,
  },
);
const PPR_DECEMBER = duty(
  93,
  "PPR round (December 2027) — listed animals only (young kids get it in the kids' rounds)",
  {
    title_key: "ppr_vaccination_round",
    title_args: { month: "December", year: 2027, due_date: TODAY, components: ["PPR"] },
  },
);
const POX_DECEMBER = duty(
  94,
  "Goat Pox round (December 2027) — listed animals only (young kids get it in the kids' rounds)",
  {
    title_key: "goat_pox_round",
    title_args: { month: "December", year: 2027, due_date: TODAY, components: ["Goat Pox"] },
  },
);
const ET_MAY = duty(
  95,
  "ET pre-monsoon round (2027) — listed animals only (young kids get it in the kids' rounds); finish by 31 May",
  {
    title_key: "et_hs_premonsoon_round",
    title_args: {
      month: "May",
      year: 2027,
      due_date: "2027-05-01",
      components: ["Enterotoxaemia (ET)"],
    },
    due_date: "2027-05-01",
  },
);
const DUTIES = [PPR_FIRST, POX_FIRST, PPR_DECEMBER, POX_DECEMBER, ET_MAY];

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
  vi.setSystemTime(new Date("2027-12-15T04:00:00Z"));
  window.localStorage.clear();
  server.use(http.get("/api/tasks", () => HttpResponse.json(board(DUTIES))));
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function renderIn(language: Language) {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const view = renderWithProviders(
    <LanguageProvider>
      <TasksPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
  await view.waitForAuthIdle();
}

function escaped(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** The board row whose title cell starts with this duty's title in ``language``. */
async function rowOf(task: TaskOut, language: Language): Promise<HTMLElement> {
  const table = await screen.findByRole("table");
  const title = resolveTaskTitle(task, language);
  const cell = await within(table).findByText(new RegExp(`^${escaped(title.slice(0, 24))}`));
  const found = cell.closest("tr");
  if (!found) throw new Error(`no row for ${task.title_key}`);
  return found;
}

// The round-2 remedy clause, in each language (an open first round she is
// added to by hand; the vet's dose on her own record), and the phrase it
// replaced ('add her by hand to a later list').
const REMEDY: Record<Language, { must: string[]; never: string[] }> = {
  en: {
    must: ["add her by hand to an open first round", "give the dose on her own record"],
    never: ["later list"],
  },
  te: {
    must: ["తెరిచి ఉన్న మొదటి రౌండ్‌లో", "సొంత నమోదులో"],
    never: ["తర్వాతి లిస్టులో ఆమెను"],
  },
};

describe("the skip dialog of each round of the new calendar (herd-vaccines-01-cadence, independent)", () => {
  it.each(["en", "te"] as const)(
    "puts off only a farm's first rounds, with remedies the app has (%s)",
    async (language) => {
      const user = userEvent.setup();
      await renderIn(language);
      const expected: [TaskOut, MessageKey][] = [
        [PPR_FIRST, "tasks.skip.firstRoundHint"],
        [POX_FIRST, "tasks.skip.firstRoundHint"],
        [PPR_DECEMBER, "tasks.skip.vaccineRoundHint"],
        [POX_DECEMBER, "tasks.skip.vaccineRoundHint"],
        [ET_MAY, "tasks.skip.vaccineRoundHint"],
      ];
      const firstRoundLine = translate(language, "tasks.skip.firstRoundHint");
      for (const [task, key] of expected) {
        const row = await rowOf(task, language);
        await user.click(within(row).getByRole("button", { name: translate(language, "tasks.skip") }));
        const dialog = await screen.findByRole("dialog");
        const hint = within(dialog).getByTestId(`skip-vaccine-hint-${task.id}`);
        expect(hint).toHaveTextContent(translate(language, key));
        const text = hint.textContent ?? "";
        if (key === "tasks.skip.firstRoundHint") {
          for (const words of REMEDY[language].must) expect(text).toContain(words);
          for (const words of REMEDY[language].never) expect(text).not.toContain(words);
        } else {
          // A skipped 15 December or May round is not put off: the dialog never
          // says its goats come back at the next session.
          expect(text).not.toContain(firstRoundLine);
        }
        await user.click(within(dialog).getByRole("button", { name: translate(language, "common.cancel") }));
        await vi.waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      }
    },
  );
});
