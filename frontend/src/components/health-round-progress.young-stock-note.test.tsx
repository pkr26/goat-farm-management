/**
 * health-03 remediation round 3: whole-herd vaccination rounds leave young
 * kids to the kids' rounds, so neither the duty title nor the round panel may
 * read as "dose the whole pen".
 *
 * The FMD, PPR and ET + HS herd rounds used to be titled "— all animals"
 * ("— అన్ని మేకలకు") while leaving out kids in the same MALE_KIDS and
 * FEMALE_KIDS pens: kids below the first-dose age, and kids due that dose in
 * a kids' round this month or next. A worker dosing the whole pen gave those
 * kids an unrecorded dose (too young to count, or a premature second dose),
 * and a manager skipping the kids' round as redundant left kids with no ask.
 * The titles now say "listed animals only", and the panel reports how many
 * animals were left to the kids' and booster rounds (young_stock_animals).
 */

import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { TE_PEN } from "@/lib/i18n/te-glossary";
import { resolveTaskTitle } from "@/lib/task-title";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const herdRound = {
  task_id: 91,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2025-09-01T00:30:00Z",
  required_components: ["PPR"],
  total_targets: 1,
  excluded_targets: 0,
  covered_targets: 0,
  remaining_units: 1,
  available_additions: 0,
  quarantine_animals: 0,
  young_stock_animals: 3,
  limit: 50,
  offset: 0,
  targets: [
    {
      animal_id: 1,
      animal_tag: "ADULT",
      animal_status: "ACTIVE",
      current_bucket: "FOUNDATION",
      covered_components: [],
      earlier_dose_components: [],
      exclusion_reason: null,
      excluded_by_id: null,
      excluded_at: null,
      inclusion_reason: null,
      added_at: "2025-09-01T00:30:00Z",
    },
  ],
};

function renderPanel(language: "en" | "te", body: Record<string, unknown> = herdRound) {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(http.get("/api/health/rounds/91", () => HttpResponse.json(body)));
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={91} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("HealthRoundProgress young-stock note (health-03)", () => {
  it("tells the manager how many animals the kids' rounds vaccinate and not to dose them here", async () => {
    renderPanel("en");
    const note = await screen.findByTestId("round-young-stock-note");
    const text = note.textContent ?? "";
    expect(text).toContain("3 animals are not on this round's list");
    expect(text).toContain("kids too young for this round");
    expect(text).toContain("this month or next");
    expect(text).toContain("Do not vaccinate them in this round, even if they share a pen");
  });

  it("says the same to the crew in Telugu", async () => {
    renderPanel("te");
    const note = await screen.findByTestId("round-young-stock-note");
    await waitFor(() => expect(note.textContent ?? "").toContain("3 మేకలు ఈ రౌండ్ లిస్టులో లేవు"));
    const text = note.textContent ?? "";
    expect(text).toContain(`ఒకే ${TE_PEN.in} ఉన్నా, వాటికి ఈ రౌండ్‌లో టీకా వేయకండి`);
    expect(te["health.round.youngStockNote"]).toContain("{count}");
  });

  it("stays hidden when the round leaves nobody to the kids' rounds or the field is absent", async () => {
    const { unmount } = renderPanel("en", { ...herdRound, young_stock_animals: 0 });
    expect(await screen.findByText("ADULT")).toBeInTheDocument();
    expect(screen.queryByTestId("round-young-stock-note")).not.toBeInTheDocument();
    unmount();
    const legacy: Record<string, unknown> = { ...herdRound };
    delete legacy.young_stock_animals;
    renderPanel("en", legacy);
    expect(await screen.findByText("ADULT")).toBeInTheDocument();
    expect(screen.queryByTestId("round-young-stock-note")).not.toBeInTheDocument();
  });
});

describe("whole-herd vaccination round titles (health-03)", () => {
  const rounds = [
    { title_key: "fmd_vaccination_round", title_args: { month: "September", year: 2025 } },
    // herd-vaccines-01-cadence re-baseline: the PPR and Goat Pox rounds come
    // on 15 December (their args name the month), and a farm's first rounds
    // name their session; the May round asks ET only.
    { title_key: "ppr_vaccination_round", title_args: { month: "December", year: 2025 } },
    { title_key: "goat_pox_round", title_args: { month: "December", year: 2025 } },
    { title_key: "ppr_first_round", title_args: { session: "2027-03-15" } },
    { title_key: "goat_pox_first_round", title_args: { session: "2027-03-15" } },
    { title_key: "et_hs_premonsoon_round", title_args: { year: 2026 } },
  ];

  it("say to dose the listed animals only, in English and Telugu", () => {
    for (const round of rounds) {
      const english = resolveTaskTitle({ title: "fallback", ...round }, "en");
      expect(english, round.title_key).toContain("— listed animals only (");
      expect(english, round.title_key).toContain("in the kids' rounds");
      expect(english, round.title_key).not.toContain("all animals");
      const telugu = resolveTaskTitle({ title: "fallback", ...round }, "te");
      expect(telugu, round.title_key).toContain("లిస్టులో ఉన్న మేకలకు మాత్రమే");
      expect(telugu, round.title_key).toContain("మేక పిల్లల టీకా రౌండ్లలో");
      expect(telugu, round.title_key).not.toContain("అన్ని మేకలకు");
    }
    expect(en["taskGen.et_hs_premonsoon_round"]).toContain("finish by 31 May");
    expect(en["taskGen.et_hs_premonsoon_round"]).not.toMatch(/\bHS\b/);
  });
});
