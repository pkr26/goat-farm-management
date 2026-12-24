/**
 * medicine-fu-01 (F09) on the web duty board: a tick recheck duty opens its
 * check's page (its form) and never offers 'Record a treatment' or Complete;
 * the external-parasite check and the re-treat duty keep Complete and
 * 'Record a treatment', with the hint to count 5 goats' ticks first.
 */

import { screen, within } from "@testing-library/react";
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

const RECHECK = duty(71, "Tick recheck", {
  title_key: "tick_recheck",
  title_args: { tags: ["T-1"], more: 0, counted: true, from_date: TODAY, to_date: TODAY, check_id: 4, bucket: "FOUNDATION" },
  category: "SPRAYING",
  requires_form: true,
  action_url: "/health/tick-checks/4",
  treatment_record_url: null,
});
const CHECK = duty(72, "External parasite check", {
  title_key: "ectoparasite_check_round",
  title_args: { month: "February", year: 2027, acaricide: "AMITRAZ" },
  category: "SPRAYING",
  treatment_record_url: "/health/new?create=1&type=TREATMENT",
});
const RETREAT = duty(73, "Re-treat the pen", {
  title_key: "tick_retreat",
  title_args: { failed: ["deltamethrin"], date: TODAY, next: "AMITRAZ", check_id: 4, bucket: "FOUNDATION" },
  category: "SPRAYING",
  treatment_record_url: "/health/new?create=1&type=TREATMENT",
});
// medicine-fu-01 repair: a quarantine batch's tick duties name the batch in
// title_args and carry no purchase_batch_id (no step of its protocol); the
// batch's protocol duty carries the link.
const BATCH_RECHECK = duty(81, "Tick recheck (batch #12)", {
  title_key: "tick_recheck",
  title_args: { tags: ["B12-01"], more: 0, counted: true, from_date: TODAY, to_date: TODAY, check_id: 9, batch: 12 },
  category: "SPRAYING",
  requires_form: true,
  action_url: "/health/tick-checks/9",
  treatment_record_url: null,
});
const BATCH_RETREAT = duty(82, "Re-treat batch #12", {
  title_key: "tick_retreat",
  title_args: { failed: ["cypermethrin"], date: TODAY, next: "AMITRAZ", check_id: 9, batch: 12 },
  category: "SPRAYING",
  treatment_record_url: "/health/new?create=1&type=TREATMENT",
});
const PROTOCOL = duty(83, "[Batch #12] Days 1–3: rest", {
  title_key: "quarantine_rest",
  title_args: { batch_id: 12, day: 1, due_date: TODAY },
  category: "QUARANTINE",
  purchase_batch_id: 12,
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
  server.use(http.get("/api/tasks", () => HttpResponse.json(board([RECHECK, CHECK, RETREAT]))));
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

async function row(task: TaskOut, language: "en" | "te" = "en"): Promise<HTMLElement> {
  const table = await screen.findByRole("table");
  const cell = await within(table).findByText(resolveTaskTitle(task, language));
  const found = cell.closest("tr");
  if (!found) throw new Error(`no row for ${task.title}`);
  return found;
}

describe("the tick duties on the web duty board (medicine-fu-01, F09)", () => {
  it("opens the recheck's page, and gives the check and the re-treat duty the ticks hint", async () => {
    await renderIn("en");
    const recheck = await row(RECHECK);
    const open = within(recheck).getByRole("link", { name: translate("en", "tasks.openForm") });
    expect(open.getAttribute("href")).toMatch(/^\/health\/tick-checks\/4\?returnTo=/);
    expect(within(recheck).queryByTestId("treat-71")).not.toBeInTheDocument();
    expect(within(recheck).queryByRole("button", { name: translate("en", "tasks.complete") })).not.toBeInTheDocument();
    for (const task of [CHECK, RETREAT]) {
      const found = await row(task);
      expect(within(found).getByTestId(`treat-${task.id}`)).toBeInTheDocument();
      expect(within(found).getByTestId(`treat-hint-${task.id}`)).toHaveTextContent(
        translate("en", "tasks.recordTreatmentHintTicks"),
      );
    }
  });

  it("reads in Telugu", async () => {
    await renderIn("te");
    const check = await row(CHECK, "te");
    expect(within(check).getByTestId("treat-hint-72")).toHaveTextContent(translate("te", "tasks.recordTreatmentHintTicks"));
  });
});

describe("a quarantine batch's tick duties are not its protocol duties (medicine-fu-01 repair, F1)", () => {
  beforeEach(() => {
    server.use(
      http.get("/api/tasks", () => HttpResponse.json(board([BATCH_RECHECK, BATCH_RETREAT, PROTOCOL]))),
    );
  });

  it("names the batch and keeps Skip on the tick duties, never on the protocol duty", async () => {
    await renderIn("en");
    for (const task of [BATCH_RECHECK, BATCH_RETREAT]) {
      expect(resolveTaskTitle(task, "en")).toContain(translate("en", "tickCheck.batch", { id: "12" }));
      const found = await row(task);
      expect(within(found).getByRole("button", { name: translate("en", "tasks.skip") })).toBeInTheDocument();
    }
    const protocol = await row(PROTOCOL);
    expect(
      within(protocol).queryByRole("button", { name: translate("en", "tasks.skip") }),
    ).not.toBeInTheDocument();
  });

  it("reads in Telugu", async () => {
    await renderIn("te");
    for (const task of [BATCH_RECHECK, BATCH_RETREAT]) {
      expect(resolveTaskTitle(task, "te")).toContain(translate("te", "tickCheck.batch", { id: "12" }));
      const found = await row(task, "te");
      expect(within(found).getByRole("button", { name: translate("te", "tasks.skip") })).toBeInTheDocument();
    }
    const protocol = await row(PROTOCOL, "te");
    expect(
      within(protocol).queryByRole("button", { name: translate("te", "tasks.skip") }),
    ).not.toBeInTheDocument();
  });
});
