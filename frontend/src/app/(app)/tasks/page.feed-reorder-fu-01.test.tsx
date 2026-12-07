/**
 * feed-reorder-fu-01: the Buy-feed duty's closing note says why the app
 * closed it.
 *
 * The app closes the Farm Manager's Buy-feed duty whenever nothing is below
 * its alert level, for any cause. The Completed tab used to say "stock is
 * above the alert level" every time, so when the owner turned off the alert of
 * Salt at 0 kg the manager read that the stock was fine and did not buy. Now:
 *
 * - closure `alert_level` (an alert level changed or turned off) says so and
 *   asks him to check the stock before he stops buying, in English and Telugu;
 * - closure `stock`, and a row stored before this change (a system note and no
 *   closure), read the neutral "nothing is below its alert level now";
 * - no row ever says the stock is above its level, on the phone card or the
 *   desktop table.
 */

import { screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { closedByAlertLevelChange, closedByStockRecovery } from "@/lib/feed-reorder";
import { farmToday } from "@/lib/format";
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

const EN_LEVEL =
  "Closed by the app after an alert level was changed or turned off — check the stock before you stop buying";
const TE_LEVEL =
  "హెచ్చరిక స్థాయిని మార్చినందుకు లేదా ఆపినందుకు యాప్ దీన్ని మూసేసింది — కొనడం ఆపే ముందు నిల్వ చూడండి";
const EN_NEUTRAL = "Closed by the app: nothing is below its alert level now";
const TE_NEUTRAL = "యాప్ దీన్ని మూసేసింది: ఇప్పుడు ఏ రకమూ హెచ్చరిక స్థాయి కంటే తక్కువ లేదు";

function closedDuty(id: number, titleArgs: Record<string, unknown>): TaskOut {
  return {
    id,
    title: "Buy feed: 1 item below its alert level",
    title_key: "feed_reorder_group",
    title_args: titleArgs,
    due_date: farmToday(),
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
    completed_at: "2026-12-01T05:00:00Z",
    verified_by_id: null,
    verified_at: null,
    verification_note: null,
    skipped_by_id: null,
    skipped_at: null,
    skip_reason: null,
    rejected_by_id: null,
    rejected_at: null,
    created_at: "2026-12-01T00:00:00Z",
    created_by_id: null,
    action_url: null,
  };
}

// Salt's alert turned off at 0 kg (PATCH reorder_level null).
const LEVEL = closedDuty(71, {
  count: 1,
  system_note: "Closed after an alert level was changed or turned off",
  closure: "alert_level",
});
// A delivery cleared the last low item.
const STOCK = closedDuty(72, {
  count: 1,
  system_note: "Nothing is below its alert level",
  closure: "stock",
});
// Stored before this change: the old note and no closure.
const LEGACY = closedDuty(73, { count: 1, system_note: "Stock is above the alert level" });

function board(completed: TaskOut[]) {
  return {
    today: [],
    overdue: [],
    upcoming: [],
    awaiting: [],
    completed,
    today_total: 0,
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

function renderCompleted(language: "en" | "te") {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(http.get("/api/tasks", () => HttpResponse.json(board([LEVEL, STOCK, LEGACY]))));
  return renderWithProviders(
    <LanguageProvider>
      <TasksPage />
    </LanguageProvider>,
  );
}

/** The note on both the phone card and the desktop table row. */
async function notes(id: number): Promise<string[]> {
  await waitFor(() => expect(screen.getAllByTestId(`auto-closed-${id}`)).toHaveLength(2));
  return screen.getAllByTestId(`auto-closed-${id}`).map((node) => node.textContent ?? "");
}

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("why the app closed the Buy feed duty", () => {
  it("tells the cause apart from the row's title_args", () => {
    expect(closedByAlertLevelChange(LEVEL)).toBe(true);
    expect(closedByAlertLevelChange(STOCK)).toBe(false);
    expect(closedByAlertLevelChange(LEGACY)).toBe(false);
    // Only the app's own closure: a manager's Done is never the app's note.
    expect(closedByAlertLevelChange({ ...LEVEL, completed_by_id: 9 })).toBe(false);
    expect(closedByAlertLevelChange({ ...LEVEL, category: "FEED" })).toBe(false);
    for (const row of [LEVEL, STOCK, LEGACY]) expect(closedByStockRecovery(row)).toBe(true);
  });

  it("says an alert level was changed or turned off, and to check the stock (English)", async () => {
    renderCompleted("en");
    expect(await notes(LEVEL.id)).toEqual([EN_LEVEL, EN_LEVEL]);
    expect(await notes(STOCK.id)).toEqual([EN_NEUTRAL, EN_NEUTRAL]);
    expect(await notes(LEGACY.id)).toEqual([EN_NEUTRAL, EN_NEUTRAL]);
    expect(document.body.textContent).not.toMatch(/stock is above/i);
  });

  it("says the same in Telugu", async () => {
    renderCompleted("te");
    expect(await notes(LEVEL.id)).toEqual([TE_LEVEL, TE_LEVEL]);
    expect(await notes(STOCK.id)).toEqual([TE_NEUTRAL, TE_NEUTRAL]);
    expect(await notes(LEGACY.id)).toEqual([TE_NEUTRAL, TE_NEUTRAL]);
    // The old Telugu claimed the stock is above its level ("… కంటే ఎక్కువ ఉంది").
    expect(document.body.textContent).not.toContain("కంటే ఎక్కువ ఉంది");
    expect(document.body.textContent).not.toMatch(/Closed by the app/);
  });
});
