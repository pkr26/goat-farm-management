/**
 * feed-reorder-fu-01, independent tester (verification round 1): the Buy-feed
 * duty's closing note on the Completed tab.
 *
 * Aimed at what the implementer's own page test does not pin:
 *
 * - only the app's own closure of a Buy-feed duty carries a note: a manager's
 *   own Done, a skipped reminder and another category's row carrying the same
 *   title_args stay silent, on the phone card and on the desktop row;
 * - a closure cause the client does not know reads the neutral note, never
 *   the alert-level one;
 * - the note is a Completed-tab affordance: the same row on another tab is
 *   silent;
 * - in Telugu no English leaks and nothing claims the stock is above its
 *   level, and in English the alert-level line asks to check the stock.
 */

import { screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import TasksPage from "./page";

const nav = vi.hoisted(() => ({ params: new URLSearchParams("tab=completed") }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => nav.params,
  useParams: () => ({}),
}));

// Pinned literally from the spec, and checked against the catalogs.
const EN_NEUTRAL = "Closed by the app: nothing is below its alert level now";
const EN_LEVEL =
  "Closed by the app after an alert level was changed or turned off — check the stock before you stop buying";
const TE_NEUTRAL = "యాప్ దీన్ని మూసేసింది: ఇప్పుడు ఏ రకమూ హెచ్చరిక స్థాయి కంటే తక్కువ లేదు";
const TE_LEVEL =
  "హెచ్చరిక స్థాయిని మార్చినందుకు లేదా ఆపినందుకు యాప్ దీన్ని మూసేసింది — కొనడం ఆపే ముందు నిల్వ చూడండి";

const LEVEL_NOTE = "Closed after an alert level was changed or turned off";
const STOCK_NOTE = "Nothing is below its alert level";

// A fixed instant: the rows are history, their dates never "today".
const DUE = "2026-11-30";
const FINISHED = "2026-12-01T05:00:00Z";

function row(id: number, overrides: Partial<TaskOut>): TaskOut {
  return {
    id,
    title: "Buy feed: 1 item below its alert level",
    title_key: "feed_reorder_group",
    title_args: { count: 1 },
    due_date: DUE,
    status: "DONE",
    category: "FEED_REORDER",
    auto_generated: true,
    animal_id: null,
    purchase_batch_id: null,
    breeding_record_id: null,
    assigned_role_id: 2,
    assigned_user_id: null,
    recur_days: null,
    recurring_series_id: null,
    completed_by_id: null,
    completed_at: FINISHED,
    verified_by_id: null,
    verified_at: null,
    verification_note: null,
    skipped_by_id: null,
    skipped_at: null,
    skip_reason: null,
    rejected_by_id: null,
    rejected_at: null,
    created_at: "2026-11-30T00:00:00Z",
    created_by_id: null,
    action_url: null,
    ...overrides,
  };
}

// The app closed it after an alert level was turned off.
const APP_LEVEL = row(81, {
  title_args: { count: 1, system_note: LEVEL_NOTE, closure: "alert_level" },
});
// The app closed it on a delivery.
const APP_STOCK = row(82, {
  title_args: { count: 2, system_note: STOCK_NOTE, closure: "stock" },
});
// A cause this client does not know (a later release): neutral, never the
// alert-level line.
const APP_UNKNOWN = row(83, {
  title_args: { count: 1, system_note: "Some later cause", closure: "something_else" },
});
// The manager pressed Done himself; the args happen to carry the app's keys.
const MANAGER_DONE = row(84, {
  completed_by_id: 9,
  title_args: { count: 1, system_note: LEVEL_NOTE, closure: "alert_level" },
});
// A skipped reminder.
const SKIPPED = row(85, {
  status: "SKIPPED",
  completed_at: null,
  skipped_at: FINISHED,
  skipped_by_id: 9,
  skip_reason: "Ordered by phone",
  title_args: { count: 1, system_note: LEVEL_NOTE, closure: "alert_level" },
});
// Another category's DONE row with the same args.
const OTHER_CATEGORY = row(86, {
  category: "FEED",
  title: "Morning feed round",
  title_key: null,
  title_args: { system_note: LEVEL_NOTE, closure: "alert_level" },
});

const ALL = [APP_LEVEL, APP_STOCK, APP_UNKNOWN, MANAGER_DONE, SKIPPED, OTHER_CATEGORY];

function board(completed: TaskOut[], today: TaskOut[] = []) {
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

function render(language: "en" | "te", tab: string, payload: ReturnType<typeof board>) {
  nav.params = new URLSearchParams(`tab=${tab}`);
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(http.get("/api/tasks", () => HttpResponse.json(payload)));
  return renderWithProviders(
    <LanguageProvider>
      <TasksPage />
    </LanguageProvider>,
  );
}

async function notesOf(id: number): Promise<string[]> {
  await waitFor(() => expect(screen.getAllByTestId(`auto-closed-${id}`)).toHaveLength(2));
  return screen.getAllByTestId(`auto-closed-${id}`).map((node) => node.textContent ?? "");
}

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  nav.params = new URLSearchParams("tab=completed");
});

describe("the Buy-feed closing note (independent)", () => {
  it("uses the spec's strings in both catalogs", () => {
    expect(en["tasks.feedStockAutoClosed"]).toBe(EN_NEUTRAL);
    expect(en["tasks.feedStockAutoClosedLevel"]).toBe(EN_LEVEL);
    expect(te["tasks.feedStockAutoClosed"]).toBe(TE_NEUTRAL);
    expect(te["tasks.feedStockAutoClosedLevel"]).toBe(TE_LEVEL);
  });

  it("notes only the app's own closures, by cause, on both layouts (English)", async () => {
    render("en", "completed", board(ALL));
    expect(await notesOf(APP_LEVEL.id)).toEqual([EN_LEVEL, EN_LEVEL]);
    expect(await notesOf(APP_STOCK.id)).toEqual([EN_NEUTRAL, EN_NEUTRAL]);
    expect(await notesOf(APP_UNKNOWN.id)).toEqual([EN_NEUTRAL, EN_NEUTRAL]);
    for (const silent of [MANAGER_DONE, SKIPPED, OTHER_CATEGORY]) {
      expect(screen.queryAllByTestId(`auto-closed-${silent.id}`)).toHaveLength(0);
    }
    // Exactly the three app closures carry the line: two layouts each.
    expect(screen.getAllByText(EN_LEVEL)).toHaveLength(2);
    expect(screen.getAllByText(EN_NEUTRAL)).toHaveLength(4);
    expect(document.body.textContent).not.toMatch(/above (the|its) alert level/i);
    // The backend's English system note is never shown as such.
    expect(document.body.textContent).not.toContain(LEVEL_NOTE + ".");
    expect(document.body.textContent).not.toContain("Some later cause");
  });

  it("says the same in Telugu with no English and no 'above the level'", async () => {
    render("te", "completed", board(ALL));
    expect(await notesOf(APP_LEVEL.id)).toEqual([TE_LEVEL, TE_LEVEL]);
    expect(await notesOf(APP_STOCK.id)).toEqual([TE_NEUTRAL, TE_NEUTRAL]);
    expect(await notesOf(APP_UNKNOWN.id)).toEqual([TE_NEUTRAL, TE_NEUTRAL]);
    for (const silent of [MANAGER_DONE, SKIPPED, OTHER_CATEGORY]) {
      expect(screen.queryAllByTestId(`auto-closed-${silent.id}`)).toHaveLength(0);
    }
    const body = document.body.textContent ?? "";
    expect(body).not.toContain("కంటే ఎక్కువ ఉంది");
    expect(body).not.toContain("Closed by the app");
    expect(body).not.toContain("alert level");
    expect(body).not.toContain(LEVEL_NOTE);
  });

  it("is a Completed-tab note: the same row elsewhere is silent", async () => {
    render("en", "today", board([], [APP_LEVEL]));
    await waitFor(() =>
      expect(screen.getAllByText("Buy feed: 1 item below its alert level").length).toBeGreaterThan(0),
    );
    expect(screen.queryAllByTestId(`auto-closed-${APP_LEVEL.id}`)).toHaveLength(0);
    expect(document.body.textContent).not.toContain(EN_LEVEL);
  });
});
