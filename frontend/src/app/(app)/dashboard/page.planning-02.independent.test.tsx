/**
 * planning-02 (domain-osmanabadi-telangana-9), independent check of the
 * dashboard's Bakrid advice. The server now sends `bakrid_hold` for males of
 * Qurbani age on Bakrid day (at least 12 months) with `too_young_count` for
 * the males finishing by then but under 12, and `bakrid_too_young` when only
 * those finish. Aimed at what the implementer's tests leave out: the Telugu
 * singular forms of both sentences, a payload without a festival date or
 * without `too_young_count`, a too-young-only notice in Telugu, no advisory
 * at all, and the old 'hold for the festival price' copy never coming back.
 */

import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { DashboardOut } from "@/api/generated/models";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { LanguageProvider, LANGUAGE_STORAGE_KEY, translate } from "@/lib/i18n";

import DashboardPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/dashboard",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

function payload(advisory: unknown): DashboardOut {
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
    advisory,
  } as DashboardOut;
}

function serve(advisory: unknown) {
  server.use(http.get("/api/dashboard", () => HttpResponse.json(payload(advisory))));
}

function renderIn(language: "en" | "te") {
  if (language === "te") {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    return renderWithProviders(
      <LanguageProvider>
        <DashboardPage />
      </LanguageProvider>,
    );
  }
  return renderWithProviders(<DashboardPage />);
}

async function adviceLines(): Promise<string[]> {
  const advice = await screen.findByTestId("dashboard-bakrid-advice");
  return [...advice.querySelectorAll("p")].map((line) => line.textContent ?? "");
}

describe("Dashboard Bakrid advice at Qurbani age (planning-02, independent)", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  it("uses the Telugu singular sentences for one male of each kind", async () => {
    serve({
      key: "bakrid_hold",
      args: { count: 1, festival_date: "2028-05-05", min_age_months: 12, too_young_count: 1 },
    });
    renderIn("te");
    const lines = await adviceLines();
    expect(lines).toHaveLength(2);
    expect(lines[0]).toMatch(
      /^1 మగ మేక బక్రీద్ \(.+\) నాటికి కనీసం 12 నెలల వయస్సుకు వస్తుంది: ఖుర్బానీకి కొనేవాళ్లు తీసుకునే వయస్సు\. పండుగకు 1–3 వారాల ముందు అమ్మండి\.$/,
    );
    expect(lines[1]).toMatch(
      /^1 మగ మేక బక్రీద్ \(.+\) లోపే అమ్మకానికి సిద్ధమవుతుంది, కానీ ఆ రోజుకు 12 నెలల లోపే ఉంటుంది: ఖుర్బానీకి కొనేవాళ్లు దాన్ని తీసుకోరు\. పండుగ కోసం ఆపి ఉంచకుండా, సిద్ధమైనప్పుడే అమ్మండి\.$/,
    );
    // The date is the farm's festival date in Telugu month words, not raw ISO.
    expect(lines.join(" ")).not.toContain("2028-05-05");
    expect(lines.join(" ")).toContain("2028");
    // No English is left in a Telugu session's advice.
    expect(lines.join(" ")).not.toMatch(/[A-Za-z]/);
  });

  it("renders the too-young notice alone in Telugu for several males", async () => {
    serve({
      key: "bakrid_too_young",
      args: { count: 5, festival_date: "2027-05-17", min_age_months: 12 },
    });
    renderIn("te");
    const lines = await adviceLines();
    expect(lines).toEqual([
      translate("te", "dashboard.advisory.bakridTooYoung", {
        count: 5,
        minAge: 12,
        date: lines[0].match(/బక్రీద్ \((.+?)\)/)?.[1] ?? "",
      }),
    ]);
    expect(lines[0]).toContain("ఖుర్బానీకి కొనేవాళ్లు వాటిని తీసుకోరు");
    // Never the old Telugu 'hold it for the festival price' sentence.
    expect(lines[0]).not.toContain("పండుగ ధర కోసం ఆపి ఉంచండి");
  });

  it("shows a dash for a missing festival date and one line without too_young_count", async () => {
    serve({ key: "bakrid_hold", args: { count: 3, min_age_months: 12 } });
    renderIn("en");
    expect(await adviceLines()).toEqual([
      "3 males will be at least 12 months old on Bakrid (—): old enough for Qurbani buyers. Sell them in the 1–3 weeks before the festival.",
    ]);
  });

  it("follows the server's minimum age in both sentences", async () => {
    serve({
      key: "bakrid_hold",
      args: { count: 2, festival_date: "2027-05-17", min_age_months: 13, too_young_count: 2 },
    });
    renderIn("en");
    const lines = await adviceLines();
    expect(lines).toEqual([
      "2 males will be at least 13 months old on Bakrid (17 May 2027): old enough for Qurbani buyers. Sell them in the 1–3 weeks before the festival.",
      "2 males reach selling age before Bakrid (17 May 2027) but will be under 13 months old on the day: Qurbani buyers will not take them. Sell them when they are ready; do not hold them for the festival.",
    ]);
    expect(lines.join(" ")).not.toMatch(/hold for the festival price|within 2 months/);
  });

  it("shows no Bakrid banner when the server sends no advisory", async () => {
    serve(null);
    renderIn("en");
    expect(await screen.findByText(/Dashboard/)).toBeInTheDocument();
    expect(screen.queryByTestId("dashboard-bakrid-advice")).not.toBeInTheDocument();
    expect(screen.queryByText(/Bakrid/)).not.toBeInTheDocument();
  });
});
