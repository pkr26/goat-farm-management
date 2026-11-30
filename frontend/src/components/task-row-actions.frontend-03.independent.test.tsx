/**
 * frontend-03 independent verification (round 1): the manager duty board's
 * form-linked actions in Telugu.
 *
 * 'ఫారం తెరవండి' on this board read as 'Open farm'. Each of the three states a
 * form-linked duty can be in — openable, not due yet, not permitted — must now
 * say what the user does (వివరాలు నమోదు చేయండి), never ఫారం, and the
 * openable one must still link to the linked form.
 */

import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut, TaskTabsOut } from "@/api/generated/models";
import TasksPage from "@/app/(app)/tasks/page";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { TE_CORE_TERMS } from "@/lib/i18n/te-glossary";
import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const TODAY = "2026-10-08";
const TOMORROW = "2026-10-09";

function vaccineDuty(id: number, dueDate: string): TaskOut {
  return {
    id,
    title: `PPR vaccine: NZB-0${id}`,
    title_key: null,
    title_args: {},
    due_date: dueDate,
    status: "PENDING",
    category: "VACCINE",
    auto_generated: true,
    animal_id: 70 + id,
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
    created_at: `${TODAY}T03:00:00Z`,
    created_by_id: null,
    action_url: `/health/new?task_id=${id}&animal_id=${70 + id}&event_type=VACCINE`,
  };
}

function board(today: TaskOut[], upcoming: TaskOut[]): TaskTabsOut {
  return {
    today,
    overdue: [],
    upcoming,
    awaiting: [],
    completed: [],
    today_total: today.length,
    today_offset: 0,
    overdue_total: 0,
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
  vi.setSystemTime(new Date("2026-10-08T06:30:00Z"));
  window.localStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function renderBoardIn(language: "en" | "te", tasks: TaskTabsOut) {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  server.use(http.get("/api/tasks", () => HttpResponse.json(tasks)));
  const view = renderWithProviders(
    <LanguageProvider>
      <TasksPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
  await view.waitForAuthIdle();
  return view;
}

async function rowOf(title: string): Promise<HTMLElement> {
  const table = await screen.findByRole("table");
  const cell = await within(table).findByText(title);
  const row = cell.closest("tr");
  if (!row) throw new Error(`no row for ${title}`);
  return row;
}

describe("form-linked duty actions on the manager board (frontend-03, independent round 1)", () => {
  it("offers a due form-linked duty as 'వివరాలు నమోదు చేయండి' and links to its form", async () => {
    await renderBoardIn("te", board([vaccineDuty(61, TODAY)], []));
    const row = await rowOf("PPR vaccine: NZB-061");
    const link = within(row).getByRole("link", { name: TE_CORE_TERMS.recordDetails.word });
    expect(link.getAttribute("href") ?? "").toMatch(/^\/health\/new\?task_id=61&/);
    expect(row.textContent).not.toMatch(/ఫార/u);
  });

  it("tells the user a not-yet-due form opens on its due date, without calling it ఫారం", async () => {
    // The row's own due date drives the hint, whichever list carries it.
    await renderBoardIn("te", board([vaccineDuty(61, TODAY), vaccineDuty(62, TOMORROW)], []));
    const row = await rowOf("PPR vaccine: NZB-062");
    expect(within(row).getByText("ఇంకా గడువు రాలేదు — గడువు రోజున వివరాలు నమోదు చేయవచ్చు.")).toBeInTheDocument();
    expect(within(row).queryByRole("link", { name: TE_CORE_TERMS.recordDetails.word })).not.toBeInTheDocument();
    expect(row.textContent).not.toMatch(/ఫార/u);
    const due = await rowOf("PPR vaccine: NZB-061");
    expect(within(due).getByRole("link", { name: TE_CORE_TERMS.recordDetails.word })).toBeInTheDocument();
  });

  it("explains a form the user may not open as a duty they cannot record, without ఫారం", async () => {
    server.use(permissionsHandler(["tasks.view", "tasks.complete"]));
    await renderBoardIn("te", board([vaccineDuty(61, TODAY)], []));
    const row = await rowOf("PPR vaccine: NZB-061");
    expect(within(row).getByText("మీ అనుమతులతో ఈ పని వివరాలు నమోదు చేయలేరు.")).toBeInTheDocument();
    expect(within(row).queryByRole("link", { name: TE_CORE_TERMS.recordDetails.word })).not.toBeInTheDocument();
    expect(row.textContent).not.toMatch(/ఫార/u);
  });

  it("keeps 'Open form' in English", async () => {
    await renderBoardIn("en", board([vaccineDuty(61, TODAY)], []));
    const row = await rowOf("PPR vaccine: NZB-061");
    expect(within(row).getByRole("link", { name: "Open form" })).toBeInTheDocument();
  });
});
