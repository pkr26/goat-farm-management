/**
 * duties-05 on the web duty board (RowActions): a duty the server marks
 * `requires_form` closes only through its record form, so the board never
 * offers a Complete for it, even when it has no usable form link.
 *
 * A generated kidding or scan duty whose link to its breeding record is gone
 * (legacy or out-of-process damage) used to fall through to Complete, which
 * the server always refuses (409 "Use the linked form to complete this
 * duty"). It now says that no form is linked; its Skip with a typed reason
 * stays where the server allows one.
 */

import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut, TaskTabsOut } from "@/api/generated/models";
import TasksPage from "@/app/(app)/tasks/page";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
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

const UNLINKED_KIDDING = duty(51, "Kidding due: D-503", { category: "KIDDING_DUE", requires_form: true });
// A link the board refuses to follow (not a same-origin app path).
const UNSAFE_SCAN = duty(52, "Pregnancy check: D-502", {
  category: "ULTRASOUND",
  action_url: "javascript:alert(1)",
  requires_form: true,
});
const VACCINE = duty(53, "CCPP round (2027)", {
  category: "VACCINE",
  action_url: "/health/new?task_id=53",
  requires_form: true,
});
const PLAIN = duty(54, "Fix the gate", { auto_generated: false });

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
  server.use(
    http.get("/api/tasks", () => HttpResponse.json(board([UNLINKED_KIDDING, UNSAFE_SCAN, VACCINE, PLAIN]))),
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

async function row(title: string): Promise<HTMLElement> {
  const table = await screen.findByRole("table");
  const cell = await within(table).findByText(title);
  const found = cell.closest("tr");
  if (!found) throw new Error(`no row for ${title}`);
  return found;
}

describe("form duties on the web duty board (duties-05)", () => {
  it("offers no Complete for a form duty with no usable link, and says why", async () => {
    await renderIn("en");
    for (const task of [UNLINKED_KIDDING, UNSAFE_SCAN]) {
      const item = await row(task.title);
      expect(within(item).queryByRole("button", { name: "Complete" }), task.title).not.toBeInTheDocument();
      expect(within(item).getByText("No form is linked to this duty."), task.title).toBeInTheDocument();
      expect(within(item).queryByRole("link"), task.title).not.toBeInTheDocument();
      // The typed-reason Skip stays: the server allows it for these.
      expect(within(item).getByRole("button", { name: "Skip" }), task.title).toBeEnabled();
    }
  });

  it("keeps the linked form for a form duty and Complete for a plain one", async () => {
    await renderIn("en");
    const vaccine = await row(VACCINE.title);
    expect(within(vaccine).getByRole("link", { name: "Open form" })).toHaveAttribute(
      "href",
      "/health/new?task_id=53&returnTo=%2Ftasks%3Ftab%3Dtoday",
    );
    expect(within(vaccine).queryByRole("button", { name: "Complete" })).not.toBeInTheDocument();
    const plain = await row(PLAIN.title);
    expect(within(plain).getByRole("button", { name: "Complete" })).toBeEnabled();
    expect(within(plain).queryByText("No form is linked to this duty.")).not.toBeInTheDocument();
  });

  it("says it in Telugu with the record word, never ఫారం", async () => {
    await renderIn("te");
    const item = await row(UNLINKED_KIDDING.title);
    const hint = await within(item).findByText("ఈ పనికి వివరాలు నమోదు చేసే లింక్ లేదు.");
    expect(hint.textContent).not.toMatch(/ఫార/u);
    expect(within(item).queryByRole("button", { name: "పూర్తి చేయండి" })).not.toBeInTheDocument();
  });
});
