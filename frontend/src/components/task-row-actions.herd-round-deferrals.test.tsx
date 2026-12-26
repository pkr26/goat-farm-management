/**
 * herd-round-deferrals-and-spacing (F5) on the web duty board: an owed-doses
 * round is a vaccine herd round, recorded only through its form (no Done);
 * the vet's fitness review is a plain health check with its own Done and a
 * 'Record a treatment' link that opens a deworming record for the goat.
 * Both titles read in the worker's language. Verification round 2 (P2 step
 * 4): a herd-level vaccine list's skip dialog says what the skip does to the
 * goats it left out (an owed list keeps them owed; any other vaccine round
 * owes none of them, so to put it off leave it open); a goat's own vaccine
 * duty, which leaves nobody out, has no such line.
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

const TODAY = "2026-12-15";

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

const OWED = duty(71, "Owed PPR doses (2026-12-15) — listed animals only", {
  category: "VACCINE",
  title_key: "owed_vaccine_dose_session",
  title_args: { session: "2026-12-15", components: ["PPR"], animal_ids: [4], part: 1, due_date: TODAY },
  action_url: "/health/new?task_id=71",
  requires_form: true,
});
const REVIEW = duty(72, "Vet: examine G-7 — failed the vaccination fitness check 2 times (PPR)", {
  category: "HEALTH_CHECK",
  animal_id: 7,
  title_key: "vaccine_fitness_vet_review",
  title_args: { tag: "G-7", count: 2, programmes: ["PPR"], since: "2026-12-01", signs: ["FAMACHA_4_5"] },
  treatment_record_url: "/health/new?create=1&type=DEWORMING&animal_id=7",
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
  vi.setSystemTime(new Date("2026-12-15T04:00:00Z"));
  window.localStorage.clear();
  server.use(http.get("/api/tasks", () => HttpResponse.json(board([OWED, REVIEW]))));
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

describe("the owed-doses round and the vet's review on the board", () => {
  it("records the owed round through its form and offers the vet a treatment link", async () => {
    await renderIn("en");
    const owed = await rowOf(/^Owed PPR doses/);
    expect(owed).toHaveTextContent("listed animals only: each was left out of an earlier vaccination");
    expect(within(owed).queryByTestId("complete-71")).not.toBeInTheDocument();
    expect(within(owed).queryByTestId("treat-71")).not.toBeInTheDocument();
    const reviewRow = await rowOf(/^Vet: examine G-7/);
    const link = within(reviewRow).getByTestId("treat-72");
    const href = new URL(link.getAttribute("href") ?? "", "https://farm.invalid");
    expect(href.searchParams.get("type")).toBe("DEWORMING");
    expect(href.searchParams.get("animal_id")).toBe("7");
  });

  it("reads both titles in Telugu", async () => {
    await renderIn("te");
    expect(await rowOf(/^బాకీ PPR టీకాలు/)).toBeInTheDocument();
    const reviewRow = await rowOf(/టీకా ముందు పరీక్షలో 2 సార్లు తగలేదు/);
    expect(within(reviewRow).getByTestId("treat-72")).toHaveTextContent(translate("te", "tasks.recordTreatment"));
  });
});

const FMD_ROUND = duty(73, "FMD vaccination round (March 2027) — listed animals only", {
  category: "VACCINE",
  title_key: "fmd_vaccination_round",
  title_args: { year: 2027, month: "March", due_date: TODAY },
  action_url: "/health/new?task_id=73",
  requires_form: true,
});
const OWN_DUTY = duty(74, "Pre-kidding ET+TT vaccine: G-9", {
  category: "VACCINE",
  animal_id: 9,
  title_key: "pre_kidding_vaccine",
  title_args: { tag: "G-9" },
  action_url: "/health/new?task_id=74&animal_id=9",
  requires_form: true,
});

describe("what a skip does to a vaccine list's left-out goats (P2 step 4)", () => {
  beforeEach(() => {
    server.use(
      http.get("/api/tasks", () => HttpResponse.json(board([OWED, FMD_ROUND, OWN_DUTY]))),
    );
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F10-SKIP-HINT
  it.each(["en", "te"] as const)(
    "the skip dialog says it before the owner confirms (%s)",
    async (language) => {
      const user = userEvent.setup();
      await renderIn(language);
      const skipLabel = translate(language, "tasks.skip");
      const expected: [RegExp, number, "tasks.skip.owedRoundHint" | "tasks.skip.vaccineRoundHint" | null][] = [
        [language === "en" ? /^Owed PPR doses/ : /^బాకీ PPR టీకాలు/, 71, "tasks.skip.owedRoundHint"],
        [/^FMD/, 73, "tasks.skip.vaccineRoundHint"],
        [/G-9$/, 74, null],
      ];
      for (const [pattern, id, hint] of expected) {
        const row = await rowOf(pattern);
        await user.click(within(row).getByRole("button", { name: skipLabel }));
        const dialog = await screen.findByRole("dialog");
        if (hint === null) {
          expect(within(dialog).queryByTestId(`skip-vaccine-hint-${id}`)).not.toBeInTheDocument();
        } else {
          expect(within(dialog).getByTestId(`skip-vaccine-hint-${id}`)).toHaveTextContent(
            translate(language, hint),
          );
        }
        await user.click(within(dialog).getByRole("button", { name: translate(language, "common.cancel") }));
        await vi.waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      }
    },
  );
});
