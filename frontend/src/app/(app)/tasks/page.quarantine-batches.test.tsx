/**
 * frontend-04 (fe-i18n-telugu-1): on the Duties page a batch duty has no
 * animal tag (its animal column shows '—'), so the title is the only place
 * that says which purchase batch a quarantine duty belongs to. Two batches in
 * the quarantine ward at once must give distinguishable rows in English and
 * Telugu.
 */

import { screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { farmToday } from "@/lib/format";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import TasksPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const TODAY = farmToday();

/** A quarantine duty exactly as services/purchases.py writes it. */
function batchDuty(id: number, batchId: number, key: string, day: number, english: string, category: string): TaskOut {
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
  } as TaskOut;
}

// quarantine-v2 re-baseline: the protocol v2's backend titles; the arrival
// check and the drench rows show the catalog's whole instruction, which the
// backend's column shortens.
const PPR =
  "Day 11: PPR vaccine (live), 1 ml under the skin, for the goats listed — fitness check first; the vet supervises";
const DEWORM =
  "Day 4: quarantine drench by each goat's own weight, by mouth, one drug after another, never mixed, no fasting: fenbendazole, levamisole, ivermectin, closantel";
const INSPECTION =
  "Day 1: after rest in shade with water: temperature, weight, FAMACHA, body score and teeth of every goat; skin, mouth, lumps, feet; footbath";
const DEWORM_SHOWN = `${DEWORM} (leave out a drug the app marks for a goat; no levamisole for a doe whose udder is filling)`;
const INSPECTION_SHOWN =
  "Day 1: once they have drunk and rested in shade — every goat's temperature, weight, eyelid (FAMACHA), body score and age by teeth; skin, ears, legs, udder or scrotum (pull ticks with gloves), lips, lumps, testicles and feet; then the 10% zinc sulfate footbath (5-10 minutes, then 1 hour on a dry floor); handle quarantine animals LAST (their own boots and tools)";

const TODAY_DUTIES = [
  batchDuty(61, 12, "quarantine_ppr_vaccine", 11, PPR, "VACCINE"),
  batchDuty(62, 13, "quarantine_deworm", 4, DEWORM, "DEWORMING"),
  // Same protocol line for two batches that arrived the same day.
  batchDuty(63, 14, "quarantine_arrival_inspection", 1, INSPECTION, "QUARANTINE"),
  batchDuty(64, 15, "quarantine_arrival_inspection", 1, INSPECTION, "QUARANTINE"),
];

beforeEach(() => {
  server.use(
    http.get("/api/tasks", () =>
      HttpResponse.json({
        today: TODAY_DUTIES,
        overdue: [],
        upcoming: [],
        awaiting: [],
        completed: [],
        today_total: TODAY_DUTIES.length,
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
      }),
    ),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function tableTitles(language: "en" | "te"): Promise<string[]> {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  renderWithProviders(
    <LanguageProvider>
      <TasksPage />
    </LanguageProvider>,
  );
  const table = await screen.findByRole("table");
  const marker = language === "en" ? /^\[Batch #15\]/ : /^\[బ్యాచ్ #15\]/;
  await within(table).findByText(marker);
  return within(table)
    .getAllByText((_, element) => element?.tagName === "SPAN" && element.getAttribute("dir") === "auto")
    .map((element) => element.textContent ?? "");
}

describe("Duties page quarantine rows for two batches (frontend-04)", () => {
  it("names each row's batch in English", async () => {
    const titles = await tableTitles("en");
    expect(titles).toEqual(
      expect.arrayContaining([
        `[Batch #12] ${PPR}`,
        `[Batch #13] ${DEWORM_SHOWN}`,
        `[Batch #14] ${INSPECTION_SHOWN}`,
        `[Batch #15] ${INSPECTION_SHOWN}`,
      ]),
    );
  });

  it("names each row's batch in Telugu, so same-day batches differ", async () => {
    const titles = await tableTitles("te");
    expect(titles).toHaveLength(4);
    expect(new Set(titles).size).toBe(4);
    expect(titles.find((title) => title.startsWith("[బ్యాచ్ #12] రోజు 11: PPR టీకా"))).toBeDefined();
    expect(titles.find((title) => title.startsWith("[బ్యాచ్ #13] రోజు 4: "))).toBeDefined();
    expect(titles.find((title) => title.startsWith("[బ్యాచ్ #14] రోజు 1: "))).toBeDefined();
    expect(titles.find((title) => title.startsWith("[బ్యాచ్ #15] రోజు 1: "))).toBeDefined();
    for (const title of titles) expect(title).not.toMatch(/Batch|Day /);
  });
});
