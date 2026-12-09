/**
 * feeding-05: the Farm Manager's one grouped "Buy feed" duty (FEED_REORDER)
 * on the duty board and the dashboard.
 *
 * - Its title renders from title_key feed_reorder_group + {count}, in both
 *   languages, with a singular form for one item; its category reads "Feed
 *   stock".
 * - Its rows carry an "Open stock" link to the stock page filtered to the low
 *   items (/feeding/inventory?low=1) for anyone who can open Stock. The link is
 *   not the duty's action_url: Complete and Skip stay on the row.
 * - A duty the app closed itself (nothing below its alert level any more)
 *   says so on the Completed tab.
 */

import { screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DashboardOut, TaskOut } from "@/api/generated/models";
import DashboardPage from "@/app/(app)/dashboard/page";
import TasksPage from "@/app/(app)/tasks/page";
import { enumLabel } from "@/lib/enum-labels";
import { closedByStockRecovery, LOW_STOCK_PATH } from "@/lib/feed-reorder";
import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { resolveTaskTitle } from "@/lib/task-title";
import { ALL_PERMISSIONS, permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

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
    created_at: "2026-01-01T00:00:00Z",
    created_by_id: null,
    action_url: null,
    ...overrides,
  };
}

const BUY_FEED = makeTask({
  id: 41,
  title: "Buy feed: 3 items below their alert level",
  title_key: "feed_reorder_group",
  title_args: { count: 3 },
  category: "FEED_REORDER",
  auto_generated: true,
  assigned_role_name: "Farm Manager",
} as Partial<TaskOut>);

const FEED_ROUTINE = makeTask({
  id: 42,
  title: "Morning routine: sweep bunks before the 6:30 AM feeding",
  title_key: "morning_feed_routine",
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

afterEach(() => {
  nav.params = new URLSearchParams();
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

function renderTasks() {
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

describe("the grouped feed reminder's title and category", () => {
  it("renders the count in both languages, singular for one item", () => {
    expect(resolveTaskTitle(BUY_FEED, "en")).toBe("Buy feed: 3 items below their alert level");
    expect(resolveTaskTitle(BUY_FEED, "te")).toBe(
      "మేత కొనండి: 3 రకాలు హెచ్చరిక స్థాయి కంటే తక్కువ ఉన్నాయి",
    );
    const one = { ...BUY_FEED, title_args: { count: 1 } };
    expect(resolveTaskTitle(one, "en")).toBe("Buy feed: 1 item below its alert level");
    expect(resolveTaskTitle(one, "te")).toBe(
      "మేత కొనండి: 1 రకం హెచ్చరిక స్థాయి కంటే తక్కువ ఉంది",
    );
    // No quantities: the title never freezes a balance.
    expect(resolveTaskTitle(BUY_FEED, "en")).not.toMatch(/kg/);
  });

  it("labels the category Feed stock", () => {
    expect(enumLabel("taskCategory", "FEED_REORDER", "en")).toBe("Feed stock");
    expect(enumLabel("taskCategory", "FEED_REORDER", "te")).toBe("మేత నిల్వ");
  });

  it("recognises only the app's own closure", () => {
    const closed = {
      ...BUY_FEED,
      status: "DONE" as const,
      completed_at: "2026-11-27T05:00:00Z",
      title_args: { count: 1, system_note: "Stock is above the alert level" },
    };
    expect(closedByStockRecovery(closed)).toBe(true);
    expect(closedByStockRecovery({ ...closed, completed_by_id: 9 })).toBe(false);
    expect(closedByStockRecovery({ ...closed, title_args: { count: 1 } })).toBe(false);
    expect(closedByStockRecovery({ ...closed, category: "FEED" })).toBe(false);
    expect(closedByStockRecovery({ ...closed, status: "SKIPPED" })).toBe(false);
  });
});

describe("Open stock on the duty board", () => {
  it("links the Buy feed duty to the low items and keeps Complete and Skip", async () => {
    server.use(http.get("/api/tasks", () => HttpResponse.json(board([BUY_FEED, FEED_ROUTINE]))));
    renderTasks();
    await screen.findAllByText("Buy feed: 3 items below their alert level");

    const row = desktopRow("Buy feed: 3 items below their alert level");
    const link = within(row).getByRole("link", { name: "Open stock" });
    expect(link).toHaveAttribute("href", LOW_STOCK_PATH);
    expect(LOW_STOCK_PATH).toBe("/feeding/inventory?low=1");
    expect(within(row).getByRole("button", { name: "Complete" })).toBeEnabled();
    expect(within(row).getByRole("button", { name: "Skip" })).toBeEnabled();
    expect(within(row).getByText("Feed stock")).toBeInTheDocument();
    // Not a form-linked duty.
    expect(within(row).queryByRole("link", { name: "Open form" })).toBeNull();

    // The feed-room routine (category FEED) has no stock link.
    const routine = desktopRow("Morning routine: sweep bunks before the 6:30 AM feeding");
    expect(within(routine).queryByRole("link", { name: "Open stock" })).toBeNull();

    // The phone card carries the link too, at touch size.
    const cardLinks = screen.getAllByTestId("open-stock-41");
    expect(cardLinks.length).toBe(2);
  });

  it("offers no link to someone who cannot open Stock", async () => {
    server.use(
      permissionsHandler(["dashboard.view", "tasks.view", "tasks.complete"]),
      http.get("/api/tasks", () => HttpResponse.json(board([BUY_FEED]))),
    );
    renderTasks();
    await screen.findAllByText("Buy feed: 3 items below their alert level");
    expect(screen.queryAllByRole("link", { name: "Open stock" })).toHaveLength(0);
  });

  it("says on the Completed tab when the app closed it", async () => {
    nav.params = new URLSearchParams("tab=completed");
    const closed = {
      ...BUY_FEED,
      id: 43,
      status: "DONE" as const,
      completed_at: "2026-11-27T05:00:00Z",
      title_args: { count: 2, system_note: "Stock is above the alert level" },
    };
    const byManager = {
      ...BUY_FEED,
      id: 44,
      status: "DONE" as const,
      completed_at: "2026-11-26T05:00:00Z",
      completed_by_id: 7,
    };
    server.use(http.get("/api/tasks", () => HttpResponse.json(board([], [closed, byManager]))));
    renderTasks();
    await waitFor(() => expect(screen.getAllByTestId("auto-closed-43").length).toBeGreaterThan(0));
    // feed-reorder-fu-01: a row stored before the closure cause (this one: the
    // old note, no closure) reads the neutral note; nothing low is not stock
    // being fine.
    expect(screen.getAllByTestId("auto-closed-43")[0]).toHaveTextContent(
      "Closed by the app: nothing is below its alert level now",
    );
    expect(screen.queryAllByTestId("auto-closed-44")).toHaveLength(0);
  });
});

describe("Open stock on the dashboard", () => {
  function dashboard(): DashboardOut {
    return {
      buckets: [],
      total_active: 0,
      sex_counts: {},
      status_totals: {},
      todays_tasks: [BUY_FEED],
      overdue_tasks: [],
      ultrasounds_due: [],
      kiddings_due: [],
      cull_candidates: [],
      suggestions: [],
      restricted_animals: [],
      recent_weights: [],
      insurance_expiring: [],
      todays_tasks_total: 1,
      overdue_tasks_total: 0,
      ultrasounds_due_total: 0,
      kiddings_due_total: 0,
      cull_candidates_total: 0,
      suggestions_total: 0,
      restricted_animals_total: 0,
      recent_weights_total: 0,
      insurance_expiring_total: 0,
      preview_limit: 20,
      recent_weights_limit: 10,
    } as DashboardOut;
  }

  it("opens the low stock from today's Buy feed row", async () => {
    server.use(http.get("/api/dashboard", () => HttpResponse.json(dashboard())));
    renderWithProviders(
      <LanguageProvider>
        <DashboardPage />
      </LanguageProvider>,
    );
    const title = await screen.findByText("Buy feed: 3 items below their alert level");
    const row = title.closest("tr") as HTMLElement;
    expect(within(row).getByRole("link", { name: "Open stock" })).toHaveAttribute(
      "href",
      "/feeding/inventory?low=1",
    );
  });

  it("falls back to View without feeding.view", async () => {
    server.use(
      permissionsHandler(ALL_PERMISSIONS.filter((code) => !code.startsWith("feeding."))),
      http.get("/api/dashboard", () => HttpResponse.json(dashboard())),
    );
    renderWithProviders(
      <LanguageProvider>
        <DashboardPage />
      </LanguageProvider>,
    );
    const title = await screen.findByText("Buy feed: 3 items below their alert level");
    const row = title.closest("tr") as HTMLElement;
    expect(within(row).queryByRole("link", { name: "Open stock" })).toBeNull();
    expect(within(row).getByRole("link", { name: "View" })).toBeInTheDocument();
  });
});
