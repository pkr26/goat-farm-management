/**
 * feeding-05 independent verification (tester round 1): the Farm Manager's
 * grouped "Buy feed" duty on the duty board, beyond feed-reorder.feeding-05.
 *
 * - Telugu end to end on the board: title (plural and singular), category
 *   and the "Open stock" link.
 * - Only FEED_REORDER carries the stock link: a retired per-ingredient FEED
 *   reminder still in someone's history does not.
 * - Finished rows carry no stock link; a reminder a person skipped shows its
 *   reason and never the app's "closed by the app" note.
 */

import { screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import TasksPage from "./page";

const nav = vi.hoisted(() => ({ params: new URLSearchParams() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => nav.params,
  useParams: () => ({}),
}));

const TODAY = farmToday();

function makeTask(overrides: Partial<TaskOut>): TaskOut {
  return {
    id: 1,
    title: "Task",
    title_key: null,
    title_args: {},
    due_date: TODAY,
    status: "PENDING",
    category: "OTHER",
    auto_generated: false,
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
    created_at: "2026-11-27T00:00:00Z",
    created_by_id: null,
    action_url: null,
    ...overrides,
  };
}

const BUY_TWO = makeTask({
  id: 51,
  title: "Buy feed: 2 items below their alert level",
  title_key: "feed_reorder_group",
  title_args: { count: 2 },
  category: "FEED_REORDER",
  auto_generated: true,
});
const BUY_ONE = makeTask({
  id: 52,
  title: "Buy feed: 1 item below its alert level",
  title_key: "feed_reorder_group",
  title_args: { count: 1 },
  category: "FEED_REORDER",
  auto_generated: true,
});
// A retired per-ingredient reminder (category FEED), as history keeps it.
const LEGACY = makeTask({
  id: 53,
  title: "Reorder Salt: 0 kg on hand (reorder level 100 kg)",
  title_key: "feed_reorder",
  title_args: { ingredient: "Salt", qty_on_hand: 0, reorder_level: 100 },
  category: "FEED",
  auto_generated: true,
});

function board(today: TaskOut[], completed: TaskOut[] = []) {
  return {
    today,
    overdue: [],
    upcoming: [],
    awaiting: [],
    completed,
    today_total: today.length,
    today_offset: 0,
    overdue_total: 0,
    overdue_offset: 0,
    upcoming_total: 0,
    upcoming_offset: 0,
    awaiting_total: 0,
    awaiting_offset: 0,
    active_limit: 50,
    completed_total: completed.length,
    completed_limit: 50,
    completed_offset: 0,
  };
}

function renderTasks(language: "en" | "te" = "en") {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  return renderWithProviders(
    <LanguageProvider>
      <TasksPage />
    </LanguageProvider>,
  );
}

function desktopRow(title: string): HTMLElement {
  const table = screen.getByRole("table");
  return within(table).getByText(title).closest("tr") as HTMLElement;
}

afterEach(() => {
  nav.params = new URLSearchParams();
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("the Buy feed duty in Telugu", () => {
  it("renders title, category and the stock link in Telugu, singular and plural", async () => {
    server.use(http.get("/api/tasks", () => HttpResponse.json(board([BUY_TWO, BUY_ONE]))));
    renderTasks("te");
    const plural = "మేత కొనండి: 2 రకాలు హెచ్చరిక స్థాయి కంటే తక్కువ ఉన్నాయి";
    const singular = "మేత కొనండి: 1 రకం హెచ్చరిక స్థాయి కంటే తక్కువ ఉంది";
    await screen.findAllByText(plural);

    for (const [title, id] of [
      [plural, 51],
      [singular, 52],
    ] as const) {
      const row = desktopRow(title);
      expect(within(row).getByText("మేత నిల్వ")).toBeInTheDocument();
      const link = within(row).getByRole("link", { name: "నిల్వ చూడండి" });
      expect(link).toHaveAttribute("href", "/feeding/inventory?low=1");
      expect(link).toHaveAttribute("data-testid", `open-stock-${id}`);
    }
    // No English leaks for the new duty on the Telugu board.
    expect(screen.queryAllByText("Open stock")).toHaveLength(0);
    expect(screen.queryAllByText(/Buy feed/)).toHaveLength(0);
  });
});

describe("which rows carry the stock link", () => {
  it("a retired per-ingredient FEED reminder has none", async () => {
    server.use(http.get("/api/tasks", () => HttpResponse.json(board([LEGACY, BUY_TWO]))));
    renderTasks();
    await screen.findAllByText("Buy feed: 2 items below their alert level");
    const legacy = desktopRow("Reorder Salt: 0 kg on hand (reorder level 100 kg)");
    expect(within(legacy).queryByRole("link", { name: "Open stock" })).toBeNull();
    expect(screen.queryAllByTestId("open-stock-53")).toHaveLength(0);
    expect(screen.getAllByTestId("open-stock-51").length).toBeGreaterThan(0);
  });

  it("finished rows have none, and a person's skip shows its reason, not the app's note", async () => {
    nav.params = new URLSearchParams("tab=completed");
    const skipped = {
      ...BUY_TWO,
      id: 61,
      status: "SKIPPED" as const,
      skipped_by_id: 7,
      skipped_at: "2026-11-27T05:00:00Z",
      skip_reason: "Ordered by phone",
    };
    const appClosed = {
      ...BUY_ONE,
      id: 62,
      status: "DONE" as const,
      completed_at: "2026-11-27T06:00:00Z",
      title_args: { count: 1, system_note: "Stock is above the alert level" },
    };
    server.use(
      http.get("/api/tasks", () => HttpResponse.json(board([], [skipped, appClosed]))),
    );
    renderTasks();
    await waitFor(() => expect(screen.getAllByTestId("auto-closed-62").length).toBeGreaterThan(0));
    expect(screen.queryAllByTestId("auto-closed-61")).toHaveLength(0);
    expect(screen.getAllByText("Reason: Ordered by phone").length).toBeGreaterThan(0);
    expect(screen.queryAllByRole("link", { name: "Open stock" })).toHaveLength(0);
    expect(screen.queryAllByTestId(/^open-stock-/)).toHaveLength(0);
  });
});
