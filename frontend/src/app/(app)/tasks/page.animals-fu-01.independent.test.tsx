/**
 * animals-fu-01 independent verification (round 2): the owner's and the
 * Farm Manager's Duties page names, after the pens, every goat the day-45
 * release places elsewhere, on the phone card list and on the desktop table,
 * in Telugu and English, and the completed history keeps the list the
 * release used. Each pen is its label, never a raw code.
 */

import { screen } from "@testing-library/react";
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
const BATCH_ID = 57;
const STEP_EN = "Day 45: 10% zinc sulfate footbath → ";
const STEP_TE = "రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ";
const RAW_PEN_CODE =
  /\b(FOUNDATION|MALE_KIDS|FEMALE_KIDS|RECOVERY|PREGNANCY_EARLY|PREGNANCY_LATE|DELIVERY)\b/;

function release(titleArgs: Record<string, unknown>, overrides: Partial<TaskOut> = {}): TaskOut {
  return {
    id: 700,
    title: `[Batch #${BATCH_ID}] ${STEP_EN}release to FOUNDATION; except: B57-02 -> DELIVERY`,
    title_key: "quarantine_release",
    title_args: { batch_id: BATCH_ID, day: 45, ...titleArgs },
    due_date: TODAY,
    status: "PENDING",
    category: "BUCKET_MOVE",
    auto_generated: true,
    animal_id: null,
    purchase_batch_id: BATCH_ID,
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

type Tab = "today" | "overdue" | "upcoming" | "awaiting" | "completed";

function tabs(sections: Partial<Record<Tab, TaskOut[]>>) {
  const pick = (name: Tab) => sections[name] ?? [];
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

let payload: Record<string, unknown>;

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

describe("the Duties page names the goats the release places elsewhere (animals-fu-01)", () => {
  it("tells the Telugu reader, on the cards and the table, which goats go where", async () => {
    payload = tabs({
      today: [
        release({
          destinations: ["FOUNDATION"],
          exceptions: [
            { tag: "B57-02", bucket: "DELIVERY" },
            { tag: "B57-05", bucket: "RECOVERY" },
            { tag: "K-31", bucket: "RECOVERY" },
          ],
        }),
      ],
    });
    renderPage("te");
    const expected =
      `[బ్యాచ్ #${BATCH_ID}] ${STEP_TE}ఫౌండేషన్ దొడ్డికి విడుదల; ఇవి తప్ప: ` +
      "B57-02 → ప్రసూతి, B57-05 → కోలుకునే దశ, K-31 → కోలుకునే దశ";
    await screen.findAllByText(expected);
    const { cards, rows } = titleTexts();
    expect(cards).toEqual([expected]);
    expect(rows).toEqual([expected]);
    expect(expected).not.toMatch(RAW_PEN_CODE);
  });

  it("names the one pen of a batch nobody leaves by sex, then the other goats, in English", async () => {
    // A batch of two does in kid, one past day 135 and one at day 110.
    payload = tabs({
      overdue: [
        release(
          {
            destinations: ["DELIVERY"],
            exceptions: [{ tag: "B57-01", bucket: "PREGNANCY_LATE" }],
          },
          { due_date: addDays(TODAY, -2) },
        ),
      ],
    });
    search = new URLSearchParams("tab=overdue");
    renderPage("en");
    const expected =
      `[Batch #${BATCH_ID}] ${STEP_EN}release to the Delivery pen; except: B57-01 → Pregnancy B`;
    await screen.findAllByText(expected);
    const { cards, rows } = titleTexts();
    expect(cards).toEqual([expected]);
    expect(rows).toEqual([expected]);
  });

  it("keeps the goats a completed release placed elsewhere in the history", async () => {
    search = new URLSearchParams("tab=completed");
    payload = tabs({
      completed: [
        release(
          {
            destinations: ["FOUNDATION", "MALE_KIDS"],
            exceptions: [{ tag: "B57-03", bucket: "PREGNANCY_EARLY" }],
          },
          {
            status: "DONE",
            completed_at: "2030-01-01T05:00:00Z",
            due_date: addDays(TODAY, -1),
          },
        ),
      ],
    });
    renderPage("te");
    const expected =
      `[బ్యాచ్ #${BATCH_ID}] ${STEP_TE}ఆడ మేకలు ఫౌండేషన్ దొడ్డికి, మగ మేకలు మగ పిల్లలు దొడ్డికి విడుదల; ` +
      "ఇవి తప్ప: B57-03 → గర్భం A";
    await screen.findAllByText(expected);
    const { cards, rows } = titleTexts();
    expect(cards).toEqual([expected]);
    expect(rows).toEqual([expected]);
  });
});
