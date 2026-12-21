/**
 * health-08-worm-checks, verification round 4 repair: the round panel says,
 * beside Exclude, when a worm check's goats may be excluded.
 *
 * A pen's drench is decided by its pooled egg count, which comes back from
 * the lab after the check day (register CAL-DEWORMING: a pen at or over its
 * limit is dewormed, all but its spared healthy adult does). A herd round's
 * exclusion is final (adding the goat again is refused) and the check closes
 * once every listed goat is dewormed or excluded (backend
 * tests/test_health_08_worm_checks_independent.py::test_r4_a_pens_egg_count_
 * comes_back_after_the_check_day_and_an_exclusion_is_final). So on a worm
 * check (the three WORM_CHECK_ROUND_KEYS), as soon as a goat is ticked, the
 * panel says before Exclude: exclude a goat checked and not dewormed only
 * once its pen's egg count is back from the lab; the exclusion cannot be
 * undone. The note describes the Exclude button. Every other round, and a
 * panel given no key, keeps its notes as before. Its first line (the
 * explainer) says the same on a worm check.
 * The Telugu strings await the owner's native-speaker review.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut, HealthRoundTargetOut } from "@/api/generated/models";
import { LanguageProvider, LANGUAGE_STORAGE_KEY, translate, type Language } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";
import { WORM_CHECK_ROUND_KEYS } from "./worm-check-guide";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const TASK_ID = 94;

function target(overrides: Partial<HealthRoundTargetOut>): HealthRoundTargetOut {
  return {
    animal_id: 5,
    animal_tag: "F-0005",
    animal_status: "ACTIVE",
    current_bucket: "FOUNDATION",
    covered_components: [],
    earlier_dose_components: [],
    exclusion_reason: null,
    excluded_by_id: null,
    excluded_at: null,
    inclusion_reason: null,
    added_at: "2027-08-01T00:30:00Z",
    also_asked_by: [],
    pregnancy_notes: [],
    ...overrides,
  };
}

const check: HealthRoundOut = {
  task_id: TASK_ID,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2027-08-01T00:30:00Z",
  required_components: ["Deworming"],
  total_targets: 2,
  excluded_targets: 0,
  covered_targets: 0,
  remaining_units: 2,
  available_additions: 0,
  quarantine_animals: 0,
  quarantine_joins_on_release: true,
  young_stock_animals: 0,
  young_stock_gap_components: [],
  young_stock_min_age_months: null,
  limit: 50,
  offset: 0,
  targets: [
    target({}),
    target({ animal_id: 6, animal_tag: "F-0006" }),
  ],
};

function renderPanel(body: HealthRoundOut, roundKey: string | null | undefined, language: Language = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(
    http.get(`/api/health/rounds/${TASK_ID}`, () => HttpResponse.json(body)),
    http.get("/api/health/animals", () => HttpResponse.json({ animals: [], total: 0, limit: 50, offset: 0 })),
  );
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress
        taskId={TASK_ID}
        component=""
        roundKey={roundKey}
        onComponentChange={vi.fn()}
        onCohortChange={vi.fn()}
      />
    </LanguageProvider>,
  );
}

afterEach(() => {
  localStorage.clear();
  document.documentElement.lang = "en";
});

/** The words that tie an exclusion to the pen's egg count from the lab, and
 *  that say it is final, in each language. */
const WAIT: Record<Language, { count: RegExp; final: RegExp }> = {
  en: { count: /egg count is back from the lab/, final: /cannot be undone/ },
  te: { count: /గుడ్ల లెక్క ల్యాబ్ నుంచి వచ్చిన తర్వాతే/, final: /మళ్లీ ఈ పరీక్ష లిస్టులో చేర్చలేరు/ },
};

describe("a worm check's note beside Exclude (round 4)", () => {
  for (const language of ["en", "te"] as const) {
    it.each([...WORM_CHECK_ROUND_KEYS])(
      `%s: once a goat is ticked, says to wait for its pen's egg count, and describes Exclude (${language})`,
      async (key) => {
        const user = userEvent.setup();
        renderPanel(check, key, language);
        await screen.findByText("F-0005");
        // Nothing ticked: no note, and Exclude has no description.
        expect(screen.queryByTestId("round-exclude-worm-check")).not.toBeInTheDocument();
        expect(screen.getByTestId("round-exclude")).not.toHaveAttribute("aria-describedby");

        await user.click(screen.getByTestId("round-target-5"));
        const note = screen.getByTestId("round-exclude-worm-check");
        await waitFor(() => expect(note.textContent).toBe(translate(language, "health.round.excludeWormCheck")));
        expect(note.textContent).toMatch(WAIT[language].count);
        expect(note.textContent).toMatch(WAIT[language].final);
        expect(note).toHaveAttribute("role", "note");
        expect(note).toHaveAttribute("data-tone", "warning");
        expect((screen.getByTestId("round-exclude").getAttribute("aria-describedby") ?? "").split(" "))
          .toContain(note.id);
        // Said before the button it describes.
        expect(note.compareDocumentPosition(screen.getByTestId("round-exclude"))
          & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

        // Untick: the note goes with the selection.
        await user.click(screen.getByTestId("round-target-5"));
        expect(screen.queryByTestId("round-exclude-worm-check")).not.toBeInTheDocument();
        expect(screen.getByTestId("round-exclude")).not.toHaveAttribute("aria-describedby");
      },
    );
  }

  it.each([undefined, null, "", "fmd_vaccination_round", "famacha_round", "young_stock_first_dose_round"])(
    "is never said on another round or a panel given no key (%s)",
    async (key) => {
      const user = userEvent.setup();
      renderPanel(check, key);
      await screen.findByText("F-0005");
      await user.click(screen.getByTestId("round-target-5"));
      expect(screen.getByTestId("round-target-5")).toBeChecked();
      expect(screen.queryByTestId("round-exclude-worm-check")).not.toBeInTheDocument();
      expect(screen.getByTestId("round-exclude")).not.toHaveAttribute("aria-describedby");
    },
  );

  it("has no Exclude, and so no note, once the check is closed", async () => {
    renderPanel({ ...check, task_status: "DONE" }, "deworming_round");
    await screen.findByText("F-0005");
    expect(screen.queryByTestId("round-exclude")).not.toBeInTheDocument();
    expect(screen.queryByTestId("round-exclude-worm-check")).not.toBeInTheDocument();
  });
});

describe("a worm check's explainer waits for the pen's egg count (round 4)", () => {
  /** The explainer's words, in each language: the check day's drench on the
   *  goat itself, then the exclusions only once the pen's count is back and
   *  before the pen is recorded, and that an exclusion is final. */
  const WORDS: Record<Language, { onTheGoat: string; beforeRecord: string; count: string; exclude: string;
    final: string }> = {
    en: {
      onTheGoat: "record a goat dewormed on the check day on the goat itself",
      beforeRecord: "Before you record a pen",
      count: "only once its egg count is back from the lab",
      exclude: "exclude with a reason",
      final: "an exclusion cannot be undone",
    },
    te: {
      onTheGoat: "పరీక్ష రోజున మందు ఇచ్చిన మేకను ఆ మేక మీదే నమోదు చేయండి",
      beforeRecord: "దొడ్డి నమోదు చేసే ముందు",
      count: "గుడ్ల లెక్క ల్యాబ్ నుంచి వచ్చిన తర్వాతే",
      exclude: "కారణంతో లిస్టు నుంచి తీసివేయండి",
      final: "తీసివేసిన మేకను మళ్లీ లిస్టులో చేర్చలేరు",
    },
  };

  for (const language of ["en", "te"] as const) {
    it.each([...WORM_CHECK_ROUND_KEYS])(`%s (${language})`, async (key) => {
      renderPanel(check, key, language);
      const explainer = await screen.findByTestId("round-explainer");
      await waitFor(() => expect(explainer.textContent).toBe(translate(language, "health.round.explainerWormCheck")));
      const text = explainer.textContent ?? "";
      const words = WORDS[language];
      const onTheGoat = text.indexOf(words.onTheGoat);
      const beforeRecord = text.indexOf(words.beforeRecord);
      const count = text.indexOf(words.count);
      const exclude = text.indexOf(words.exclude);
      expect(onTheGoat, text).toBeGreaterThan(-1);
      expect(beforeRecord, text).toBeGreaterThan(onTheGoat);
      expect(count, text).toBeGreaterThan(beforeRecord);
      expect(exclude, text).toBeGreaterThan(count);
      expect(text.indexOf(words.final), text).toBeGreaterThan(exclude);
    });
  }
});
