/**
 * Dashboard advisory + localized duty titles: the Bakrid advice (planning-02:
 * bakrid_hold counts the males of Qurbani age on the day, with the ones
 * finishing too young beside them; bakrid_too_young when only those finish)
 * renders as localized sentences (unknown keys, and an older server's
 * pre-planning-02 payload, are ignored), and task previews render generated
 * titles through the taskGen catalog when the payload carries
 * title_key/title_args.
 */

import { screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { DashboardOut, TaskOut } from "@/api/generated/models";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { farmToday } from "@/lib/format";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";

import DashboardPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/dashboard",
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

function payload(overrides: Record<string, unknown> = {}) {
  return {
    buckets: [],
    total_active: 5,
    sex_counts: { F: 3, M: 2 },
    status_totals: {},
    todays_tasks: [],
    overdue_tasks: [],
    ultrasounds_due: [],
    kiddings_due: [],
    cull_candidates: [],
    suggestions: [],
    restricted_animals: [],
    recent_weights: [],
    insurance_expiring: [],
    todays_tasks_total: 0,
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
    ...overrides,
  } as DashboardOut;
}

function useDashboard(body: DashboardOut | Record<string, unknown>) {
  server.use(http.get("/api/dashboard", () => HttpResponse.json(body)));
}

describe("DashboardPage — advisories", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  it("renders the Qurbani-age advice from a bakrid_hold advisory", async () => {
    useDashboard(
      payload({
        advisory: {
          key: "bakrid_hold",
          args: { count: 7, festival_date: "2027-05-17", min_age_months: 12, too_young_count: 0 },
        },
      }),
    );
    renderWithProviders(<DashboardPage />);

    const advice = await screen.findByTestId("dashboard-bakrid-advice");
    expect(advice).toHaveTextContent(
      "7 males will be at least 12 months old on Bakrid (17 May 2027): old enough for Qurbani buyers. Sell them in the 1–3 weeks before the festival.",
    );
    // The old 'hold for the festival price' advice for 9-11 month finishers is gone.
    expect(advice).not.toHaveTextContent(/hold for the festival price/);
    expect(advice.querySelectorAll("p")).toHaveLength(1);
  });

  it("adds the too-young notice beside it, singular forms included", async () => {
    useDashboard(
      payload({
        advisory: {
          key: "bakrid_hold",
          args: { count: 1, festival_date: "2027-05-17", min_age_months: 12, too_young_count: 4 },
        },
      }),
    );
    renderWithProviders(<DashboardPage />);

    const advice = await screen.findByTestId("dashboard-bakrid-advice");
    const lines = [...advice.querySelectorAll("p")].map((line) => line.textContent);
    expect(lines).toEqual([
      "1 male will be at least 12 months old on Bakrid (17 May 2027): old enough for Qurbani buyers. Sell him in the 1–3 weeks before the festival.",
      "4 males reach selling age before Bakrid (17 May 2027) but will be under 12 months old on the day: Qurbani buyers will not take them. Sell them when they are ready; do not hold them for the festival.",
    ]);
  });

  it("renders the too-young notice alone from a bakrid_too_young advisory", async () => {
    useDashboard(
      payload({
        advisory: {
          key: "bakrid_too_young",
          args: { count: 1, festival_date: "2027-05-17", min_age_months: 12 },
        },
      }),
    );
    renderWithProviders(<DashboardPage />);

    const advice = await screen.findByTestId("dashboard-bakrid-advice");
    expect([...advice.querySelectorAll("p")].map((line) => line.textContent)).toEqual([
      "1 male reaches selling age before Bakrid (17 May 2027) but will be under 12 months old on the day: Qurbani buyers will not take him. Sell him when he is ready; do not hold him for the festival.",
    ]);
  });

  it("ignores unknown advisory keys, a missing advisory field and an older server's hold advice", async () => {
    useDashboard(payload({ advisory: { key: "future_kind", args: {} } }));
    const first = renderWithProviders(<DashboardPage />);

    expect(await screen.findByText(/Dashboard/)).toBeInTheDocument();
    expect(screen.queryByText(/Bakrid/)).not.toBeInTheDocument();
    first.unmount();

    // A pre-planning-02 server's payload carries no min_age_months: its count
    // is the 9-11 month finishers it told the owner to hold, exactly the
    // advice planning-02 withdrew, so nothing renders.
    useDashboard(
      payload({ advisory: { key: "bakrid_hold", args: { count: 7, festival_date: "2027-05-17" } } }),
    );
    renderWithProviders(<DashboardPage />);
    expect(await screen.findByText(/Dashboard/)).toBeInTheDocument();
    expect(screen.queryByTestId("dashboard-bakrid-advice")).not.toBeInTheDocument();
    expect(screen.queryByText(/Bakrid/)).not.toBeInTheDocument();
  });

  it("renders the advice in Telugu when the worker switched languages", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    useDashboard(
      payload({
        advisory: {
          key: "bakrid_hold",
          args: { count: 3, festival_date: "2027-05-17", min_age_months: 12, too_young_count: 2 },
        },
      }),
    );
    renderWithProviders(
      <LanguageProvider>
        <DashboardPage />
      </LanguageProvider>,
    );

    await waitFor(() =>
      expect(
        screen.getByText(/^3 మగ మేకలు బక్రీద్ .* కనీసం 12 నెలల వయస్సుకు వస్తాయి: ఖుర్బానీకి కొనేవాళ్లు తీసుకునే వయస్సు\. పండుగకు 1–3 వారాల ముందు అమ్మండి\.$/),
      ).toBeInTheDocument(),
    );
    expect(
      screen.getByText(/^2 మగ మేకలు బక్రీద్ .* లోపే అమ్మకానికి సిద్ధమవుతాయి, కానీ ఆ రోజుకు 12 నెలల లోపే ఉంటాయి: .* పండుగ కోసం ఆపి ఉంచకుండా, సిద్ధమైనప్పుడే అమ్మండి\.$/),
    ).toBeInTheDocument();
    // The old Telugu 'hold for the festival price' line is gone.
    expect(screen.queryByText(/పండుగ ధర కోసం ఆపి ఉంచండి/)).not.toBeInTheDocument();
  });
});

describe("DashboardPage — generated duty titles", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  it("renders a keyed duty through the taskGen catalog (Telugu session)", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    useDashboard(
      payload({
        todays_tasks_total: 1,
        todays_tasks: [
          makeTask({
            id: 9,
            title: "Kidding watch: G-101 (due 20-09) — check udder fill",
            title_key: "kidding_watch",
            title_args: { tag: "G-101", kidding_date: "2026-09-20", days_before: 3 },
          } as Partial<TaskOut>),
        ],
      }),
    );
    renderWithProviders(
      <LanguageProvider>
        <DashboardPage />
      </LanguageProvider>,
    );

    await waitFor(() =>
      expect(
        screen.getByText(/పిల్లల గమనింపు: G-101 \(.+ సెప్టెం 2026 నాటికి\)/),
      ).toBeInTheDocument(),
    );
    // The raw English payload title is not what renders.
    expect(screen.queryByText(/Kidding watch: G-101/)).not.toBeInTheDocument();
  });

  it("falls back to the payload title for unkeyed duties", async () => {
    useDashboard(
      payload({
        todays_tasks_total: 1,
        todays_tasks: [makeTask({ id: 10, title: "Clean water troughs" })],
      }),
    );
    renderWithProviders(<DashboardPage />);

    expect(await screen.findByText(/Clean water troughs/)).toBeInTheDocument();
  });
});
