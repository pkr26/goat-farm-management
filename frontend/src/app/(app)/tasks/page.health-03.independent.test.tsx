/**
 * health-03 independent verification: the duty board renders the young-stock
 * vaccination rounds and the litter's parasite checks in the worker's
 * language, with every programme name localized in Telugu.
 */

// dated-repeats-and-young-stock-guards re-baseline: the booster round is the
// 'Booster and repeat round' (register KNOWN-GAP: it also lists dated repeats).

import { screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { farmToday } from "@/lib/format";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";

import TasksPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/tasks",
  useSearchParams: () => new URLSearchParams(),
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
  };
}

function board(tasks: TaskOut[]) {
  return {
    today: tasks,
    overdue: [],
    upcoming: [],
    awaiting: [],
    completed: [],
    today_total: tasks.length,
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

const ROUNDS: TaskOut[] = [
  makeTask({
    id: 31,
    title:
      "Kids' first vaccinations at 3 months (December 2026): FMD, PPR, Goat Pox — listed kids only (younger kids get theirs in a later month's round)",
    category: "VACCINE",
    auto_generated: true,
    title_key: "young_stock_first_dose_round",
    title_args: {
      components: ["FMD", "PPR", "Goat Pox"],
      age_months: 3,
      month: "December",
      year: 2026,
      due_date: TODAY,
    },
    action_url: "/health/new?task_id=31",
  }),
  makeTask({
    id: 32,
    title:
      "Booster and repeat round (December 2026): Enterotoxaemia (ET) — listed animals only (their second dose or a dated repeat is due; animals first dosed in the last few weeks are not due yet)",
    category: "VACCINE",
    auto_generated: true,
    title_key: "young_stock_booster_round",
    title_args: {
      components: ["Enterotoxaemia (ET)"],
      month: "December",
      year: 2026,
      due_date: TODAY,
    },
    action_url: "/health/new?task_id=32",
  }),
  makeTask({
    id: 33,
    // kidding-litter-and-colostrum re-baseline (register LITTER-CHECKS).
    title:
      "Kid coccidiosis check: NZB-7's litter at 4 weeks — pooled kid dung for oocysts; watery/bloody scours: coccidiosis drug + fluids today; 5,000+/g, no scours: new bedding, recount in 7 days",
    category: "HEALTH_CHECK",
    auto_generated: true,
    breeding_record_id: 9,
    title_key: "kid_coccidiosis_check",
    title_args: { tag: "NZB-7", due_date: TODAY },
  }),
];

function serveBoard() {
  server.use(http.get("/api/tasks", () => HttpResponse.json(board(ROUNDS))));
}

describe("TasksPage — young-stock rounds and litter checks (independent)", () => {
  it("shows the server's English titles in an English session", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    try {
      serveBoard();
      renderWithProviders(
        <LanguageProvider>
          <TasksPage />
        </LanguageProvider>,
      );
      for (const task of ROUNDS) {
        await waitFor(() => expect(screen.getAllByText(task.title).length).toBeGreaterThan(0));
      }
    } finally {
      window.localStorage.clear();
      document.documentElement.lang = "en";
    }
  });

  it("localizes the programmes, month and litter check in a Telugu session", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    try {
      serveBoard();
      renderWithProviders(
        <LanguageProvider>
          <TasksPage />
        </LanguageProvider>,
      );
      await waitFor(() =>
        expect(
          screen.getAllByText(
            "మేక పిల్లలకు 3 నెలల మొదటి టీకాలు (డిసెంబర్ 2026): గాలికుంటు (FMD), PPR, మేకల మశూచి (గోట్ పాక్స్) — లిస్టులో ఉన్న పిల్లలకు మాత్రమే (ఇంకా వయసు రాని పిల్లలకు తర్వాతి నెలల రౌండ్లలో వేస్తారు)",
          ).length,
        ).toBeGreaterThan(0),
      );
      expect(
        screen.getAllByText(
          "బూస్టర్, మళ్లీ వేసే టీకాల రౌండ్ (డిసెంబర్ 2026): చిటుకు రోగం (ET) — లిస్టులో ఉన్న మేకలకు మాత్రమే (వాటికి రెండో డోసు లేదా తేదీ ప్రకారం మళ్లీ వేసే డోసు సమయం వచ్చింది; ఈ మధ్యే మొదటి డోసు పడిన మేకలకు ఇంకా సమయం రాలేదు)",
        ).length,
      ).toBeGreaterThan(0);
      expect(screen.getAllByText(/NZB-7 పిల్లలకు 4 వారాలు/).length).toBeGreaterThan(0);
      // No English payload title leaks for the keyed duties.
      for (const task of ROUNDS) {
        expect(screen.queryByText(task.title)).not.toBeInTheDocument();
      }
      expect(screen.queryByText(/Goat Pox|Enterotoxaemia|December/)).not.toBeInTheDocument();
    } finally {
      window.localStorage.clear();
      document.documentElement.lang = "en";
    }
  });
});
