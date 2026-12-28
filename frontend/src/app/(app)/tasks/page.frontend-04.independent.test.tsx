/**
 * frontend-04 independent verification (round 1): the Duties page must tell
 * overlapping quarantine batches apart on every surface it renders a duty
 * title (fe-i18n-telugu-1): the phone card list as well as the desktop
 * table, and the completed history as well as the open tabs. Batch duties
 * carry no animal tag, so the title is their only batch cue.
 */

import { screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import TasksPage from "./page";

let search = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => search,
  useParams: () => ({}),
}));

const TODAY = farmToday();

function duty(
  id: number,
  batchId: number,
  key: string,
  day: number,
  english: string,
  category: string,
  overrides: Partial<TaskOut> = {},
): TaskOut {
  return {
    id,
    title: `[Batch #${batchId}] ${english}`,
    title_key: key,
    title_args: { batch_id: batchId, day, due_date: TODAY },
    due_date: TODAY,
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
    ...overrides,
  } as TaskOut;
}

const LIVER = "Days 5–9: liver tonic in water + Vitamin AD3E injection";
// quarantine-v2 re-baseline: the day-13 fecal exam and the day-30 review
// became the day-18 dung counts and the day-30 vet visit.
const COUNTS =
  "Day 18: a dung sample from each goat drenched 14 or more days ago, in her own numbered pot, to the lab for a worm egg count";
const REVIEW =
  "Day 30: vet visit — brucellosis blood test of every female 6 months+ and breeding male; scan every female 3 months+; eyelid and body score; check the males are still penned apart";

let payload: Record<string, unknown>;

function tabs(sections: Partial<Record<"today" | "overdue" | "upcoming" | "awaiting" | "completed", TaskOut[]>>) {
  const pick = (name: keyof typeof sections) => sections[name] ?? [];
  return {
    today: pick("today"),
    overdue: pick("overdue"),
    upcoming: pick("upcoming"),
    awaiting: pick("awaiting"),
    completed: pick("completed"),
    today_total: pick("today").length,
    today_offset: 0,
    overdue_total: pick("overdue").length,
    overdue_offset: 0,
    upcoming_total: pick("upcoming").length,
    upcoming_offset: 0,
    awaiting_total: pick("awaiting").length,
    awaiting_offset: 0,
    active_limit: 50,
    completed_total: pick("completed").length,
    completed_limit: 50,
    completed_offset: 0,
  };
}

beforeEach(() => {
  search = new URLSearchParams();
  server.use(http.get("/api/tasks", () => HttpResponse.json(payload)));
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

function renderPage(language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  renderWithProviders(
    <LanguageProvider>
      <TasksPage />
    </LanguageProvider>,
  );
}

/** Title texts, split into the phone card list (<p>) and the table (<span>). */
function titleTexts(): { cards: string[]; rows: string[] } {
  const pick = (tag: string) =>
    screen
      .getAllByText((_, element) => element?.tagName === tag && element.getAttribute("dir") === "auto")
      .map((element) => element.textContent ?? "");
  return { cards: pick("P"), rows: pick("SPAN") };
}

describe("Duties page batch labels on every title surface (frontend-04, independent)", () => {
  it("labels the phone cards as well as the table rows in Telugu", async () => {
    // Three batches on day 5 at once: #20 and #21 arrived the same day.
    payload = tabs({
      today: [
        duty(81, 20, "quarantine_liver_tonic", 5, LIVER, "QUARANTINE"),
        duty(82, 21, "quarantine_liver_tonic", 5, LIVER, "QUARANTINE"),
        duty(83, 22, "quarantine_dung_counts", 18, COUNTS, "QUARANTINE"),
      ],
    });
    renderPage("te");
    await screen.findAllByText(/^\[బ్యాచ్ #21\] రోజులు 5–9: /);

    const { cards, rows } = titleTexts();
    for (const list of [cards, rows]) {
      expect(list).toHaveLength(3);
      expect(new Set(list).size).toBe(3);
      expect(list.filter((title) => title.startsWith("[బ్యాచ్ #20] రోజులు 5–9: "))).toHaveLength(1);
      expect(list.filter((title) => title.startsWith("[బ్యాచ్ #21] రోజులు 5–9: "))).toHaveLength(1);
      expect(list.filter((title) => title.startsWith("[బ్యాచ్ #22] రోజు 18: "))).toHaveLength(1);
      for (const title of list) expect(title).not.toMatch(/Batch|Day \d/);
    }
    // Phone card and table row say the same thing for each duty.
    expect([...cards].sort()).toEqual([...rows].sort());
  });

  it("keeps the label on finished duties in the completed history", async () => {
    search = new URLSearchParams("tab=completed");
    const done = { status: "VERIFIED", completed_at: "2030-01-01T05:00:00Z", verified_at: "2030-01-01T06:00:00Z" };
    payload = tabs({
      completed: [
        duty(91, 30, "quarantine_vet_visit", 30, REVIEW, "QUARANTINE", {
          ...done,
          due_date: addDays(TODAY, -2),
        } as Partial<TaskOut>),
        duty(92, 31, "quarantine_vet_visit", 30, REVIEW, "QUARANTINE", {
          status: "SKIPPED",
          skipped_at: "2030-01-01T05:00:00Z",
          skip_reason: "Vet visit moved",
          due_date: addDays(TODAY, -2),
        } as Partial<TaskOut>),
      ],
    });
    renderPage("en");
    await screen.findAllByText(`[Batch #31] ${REVIEW}`);

    const { cards, rows } = titleTexts();
    for (const list of [cards, rows]) {
      expect(list).toEqual(expect.arrayContaining([`[Batch #30] ${REVIEW}`, `[Batch #31] ${REVIEW}`]));
    }
    // Finished rows still carry their semantic done state.
    const rowsTable = screen.getByRole("table");
    for (const id of [30, 31]) {
      expect(within(rowsTable).getByText(`[Batch #${id}] ${REVIEW}`)).toHaveAttribute("data-done", "true");
    }
  });
});
