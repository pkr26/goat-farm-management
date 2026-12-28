/**
 * frontend-04 independent verification (round 1): the dashboard's overdue and
 * today's duty previews must tell overlapping quarantine batches apart
 * (fe-i18n-telugu-1). Batch duties carry no animal tag, so the title is the
 * only batch cue on these rows, and on a phone each row is truncated: the
 * batch label must lead the text so it survives the cut.
 */

import { screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DashboardOut, TaskOut } from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import DashboardPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/dashboard",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const TODAY = farmToday();

function duty(
  id: number,
  batchId: number,
  key: string,
  day: number,
  english: string,
  category: TaskOut["category"],
  due: string,
): TaskOut {
  return {
    id,
    title: `[Batch #${batchId}] ${english}`,
    title_key: key,
    title_args: { batch_id: batchId, day, due_date: due },
    due_date: due,
    status: "PENDING",
    category,
    auto_generated: true,
    animal_id: null,
    purchase_batch_id: batchId,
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
    created_at: "2026-01-01T00:00:00Z",
    created_by_id: null,
    action_url: null,
  };
}

// quarantine-v2 round A, repair 1: the English titles as the catalogue renders
// them by title_key (the page never shows the stored title), so a protocol
// change re-baselines this fixture by itself.
const PPR = en["taskGen.quarantine_ppr_vaccine"];
const DEWORM = en["taskGen.quarantine_deworm"];
const LIVER = en["taskGen.quarantine_liver_tonic"];
const REST = en["taskGen.quarantine_rest"];

// Today: #12 day 11, #13 and #14 day 4. Overdue: the liver tonic of #12 and
// the rest period of #13 and #14 (same day, same text).
const TODAYS: [TaskOut, number][] = [
  [duty(1, 12, "quarantine_ppr_vaccine", 11, PPR, "VACCINE", TODAY), 12],
  [duty(2, 13, "quarantine_deworm", 4, DEWORM, "DEWORMING", TODAY), 13],
  [duty(3, 14, "quarantine_deworm", 4, DEWORM, "DEWORMING", TODAY), 14],
];
const OVERDUE: [TaskOut, number][] = [
  [duty(4, 12, "quarantine_liver_tonic", 5, LIVER, "QUARANTINE", addDays(TODAY, -5)), 12],
  [duty(5, 13, "quarantine_rest", 1, REST, "QUARANTINE", addDays(TODAY, -3)), 13],
  [duty(6, 14, "quarantine_rest", 1, REST, "QUARANTINE", addDays(TODAY, -3)), 14],
];

function payload(): DashboardOut {
  return {
    buckets: [],
    total_active: 0,
    sex_counts: {},
    status_totals: {},
    todays_tasks: TODAYS.map(([task]) => task),
    overdue_tasks: OVERDUE.map(([task]) => task),
    ultrasounds_due: [],
    kiddings_due: [],
    cull_candidates: [],
    suggestions: [],
    restricted_animals: [],
    recent_weights: [],
    insurance_expiring: [],
    todays_tasks_total: TODAYS.length,
    overdue_tasks_total: OVERDUE.length,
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

beforeEach(() => {
  server.use(http.get("/api/dashboard", () => HttpResponse.json(payload())));
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

const LABEL = { en: (id: number) => `[Batch #${id}] `, te: (id: number) => `[బ్యాచ్ #${id}] ` };

/** Every rendered duty title that carries a batch label. */
function batchTitles(): string[] {
  return screen
    .getAllByText((_, element) => element?.tagName === "SPAN" && /^\[(?:Batch|బ్యాచ్) #/.test(element.textContent ?? ""))
    .map((element) => element.textContent ?? "");
}

describe("dashboard duty previews for overlapping batches (frontend-04, independent)", () => {
  it.each(["en", "te"] as const)("leads every quarantine row with its own batch (%s)", async (language) => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
    renderWithProviders(
      <LanguageProvider>
        <DashboardPage />
      </LanguageProvider>,
    );
    const marker = language === "en" ? /^\[Batch #14\] Day 4: / : /^\[బ్యాచ్ #14\] రోజు 4: /;
    await screen.findByText(marker);

    const titles = batchTitles();
    expect(titles).toHaveLength(TODAYS.length + OVERDUE.length);
    expect(new Set(titles).size).toBe(titles.length);
    // Each batch shows exactly as many labelled rows as it has open duties.
    for (const batchId of [12, 13, 14]) {
      const expected = [...OVERDUE, ...TODAYS].filter(([, id]) => id === batchId).length;
      expect(titles.filter((title) => title.startsWith(LABEL[language](batchId))), String(batchId)).toHaveLength(
        expected,
      );
    }
    if (language === "te") {
      for (const title of titles) expect(title).not.toMatch(/Batch|Day \d/);
    } else {
      for (const [task] of [...OVERDUE, ...TODAYS]) expect(titles).toContain(task.title);
    }
  });

  it("keeps the two same-day rest rows apart in the overdue table", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <DashboardPage />
      </LanguageProvider>,
    );
    const rest13 = await screen.findByText(/^\[బ్యాచ్ #13\] రోజులు 1–3: /);
    const rest14 = await screen.findByText(/^\[బ్యాచ్ #14\] రోజులు 1–3: /);
    const table13 = rest13.closest("table") as HTMLElement;
    expect(table13).toBe(rest14.closest("table"));
    // Both rows sit in the overdue preview, each with its days-late note.
    for (const row of [rest13.closest("tr"), rest14.closest("tr")]) {
      expect(within(row as HTMLElement).getByText(translate("te", "tasks.daysLate", { days: 3 }))).toBeInTheDocument();
    }
  });
});
