/**
 * health-08-worm-checks independent verification (round 2): the round panel's
 * notes on a worm check, which the panel knows by the linked duty's title key
 * (the round-1 repair).
 *
 * Written by the cluster's independent tester from the register (Q8,
 * CAL-FAMACHA, Q1) and the farm's standing quarantine rule (the batch's
 * arrival duty: "handle quarantine animals LAST (dedicated boots/tools)"):
 * - June to October the open worm check's batch note tells the crew to score
 *   the goats in purchase-batch quarantine too; it must keep the quarantine
 *   rule (last, with their own boots and tools), never "with the rest";
 * - every status and release answer of each worm check gets the note its kind
 *   calls for, in English and Telugu: an open check its worm-check note, a
 *   closed one hfu-02's closed note, a skipped one or one the release does not
 *   join hfu-02's later note; the young-stock course note is unchanged.
 * The Telugu strings await the owner's native-speaker review.
 */

import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut } from "@/api/generated/models";
import { LanguageProvider, LANGUAGE_STORAGE_KEY, translate, type Language } from "@/lib/i18n";
import type { MessageKey } from "@/lib/i18n/en";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const TASK_ID = 93;

const base: HealthRoundOut = {
  task_id: TASK_ID,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2027-08-01T00:30:00Z",
  required_components: ["Deworming"],
  total_targets: 4,
  excluded_targets: 0,
  covered_targets: 0,
  remaining_units: 4,
  available_additions: 0,
  quarantine_animals: 2,
  quarantine_joins_on_release: true,
  young_stock_animals: 0,
  young_stock_gap_components: [],
  young_stock_min_age_months: null,
  limit: 50,
  offset: 0,
  targets: [],
};

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}

function renderPanel(body: HealthRoundOut, roundKey: string | undefined, language: Language) {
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

/** The farm's quarantine rule, as the batch's own arrival duty words it
 *  (taskGen.quarantine_arrival_inspection): handle them last, with their own
 *  boots and tools. */
const QUARANTINE_RULE: Record<Language, { last: RegExp; boots: RegExp; together: string }> = {
  en: { last: /\blast\b/i, boots: /boots|tools/, together: "with the rest" },
  te: { last: /చివర/, boots: /బూట్|పనిముట్/, together: "మిగతా మేకలతో పాటే" },
};

describe("the June-October check's batch note keeps the quarantine rule (round 2)", () => {
  it("the arrival duty the rule comes from says it in both languages", () => {
    for (const language of ["en", "te"] as const) {
      const arrival = translate(language, "taskGen.quarantine_arrival_inspection");
      expect(arrival, language).toMatch(QUARANTINE_RULE[language].last);
      expect(arrival, language).toMatch(QUARANTINE_RULE[language].boots);
    }
  });

  for (const language of ["en", "te"] as const) {
    it(`tells the crew to score the batch's goats last, with their own boots and tools (${language})`, async () => {
      for (const count of [2, 1]) {
        const view = renderPanel({ ...base, quarantine_animals: count }, "deworming_round", language);
        const note = await screen.findByTestId("round-quarantine-note");
        expect(note).toHaveAttribute("data-note", "wet-check");
        const text = note.textContent ?? "";
        // The note does send the crew to these goats on this check ...
        expect(text, `${language} ${count}`).toContain(language === "en" ? "Five Point Check" : "ఐదు అంశాల పరీక్ష");
        // ... so it must keep the farm's quarantine rule, and never mix them
        // in with the herd.
        expect(text, `${language} ${count}`).not.toContain(QUARANTINE_RULE[language].together);
        expect(text, `${language} ${count}`).toMatch(QUARANTINE_RULE[language].last);
        expect(text, `${language} ${count}`).toMatch(QUARANTINE_RULE[language].boots);
        view.unmount();
        localStorage.clear();
      }
    });
  }
});

type Case = {
  status: string;
  joins: boolean | undefined;
  kind: string;
  keys: Record<string, readonly [MessageKey, MessageKey]>;
};

/** hfu-02's open-round promise that a worm check must never make. */
const COUNTED: Record<Language, string> = {
  en: "doses are counted",
  te: "క్వారంటైన్ మోతాదులు లెక్కలోకి వస్తాయి",
};

const HFU02_CLOSED = ["health.round.quarantineNoteClosed", "health.round.quarantineNoteClosedOne"] as const;
const HFU02_LATER = ["health.round.quarantineNoteLater", "health.round.quarantineNoteLaterOne"] as const;
const WORM_KEYS = ["deworming_round", "prekidding_worm_check", "kid_pen_worm_count"] as const;
const OPEN_NOTES: Record<(typeof WORM_KEYS)[number], readonly [MessageKey, MessageKey]> = {
  deworming_round: ["health.round.quarantineNoteWetCheck", "health.round.quarantineNoteWetCheckOne"],
  prekidding_worm_check: ["health.round.quarantineNoteWormCheck", "health.round.quarantineNoteWormCheckOne"],
  kid_pen_worm_count: ["health.round.quarantineNoteWormCheck", "health.round.quarantineNoteWormCheckOne"],
};

function every(keys: readonly [MessageKey, MessageKey]): Record<string, readonly [MessageKey, MessageKey]> {
  return Object.fromEntries(WORM_KEYS.map((key) => [key, keys]));
}

const CASES: readonly Case[] = [
  { status: "DONE", joins: true, kind: "closed", keys: every(HFU02_CLOSED) },
  { status: "VERIFIED", joins: true, kind: "closed", keys: every(HFU02_CLOSED) },
  { status: "SKIPPED", joins: true, kind: "later", keys: every(HFU02_LATER) },
  { status: "PENDING", joins: false, kind: "later", keys: every(HFU02_LATER) },
  // An older server that does not say whether the release joins the batch.
  { status: "PENDING", joins: undefined, kind: "later", keys: every(HFU02_LATER) },
];

describe("each worm check's batch note by status and release answer (round 2)", () => {
  it("an open check, joined on release, gets its own worm-check note, singular and plural", async () => {
    for (const language of ["en", "te"] as const) {
      for (const key of WORM_KEYS) {
        for (const count of [3, 1]) {
          const view = renderPanel({ ...base, quarantine_animals: count }, key, language);
          const note = await screen.findByTestId("round-quarantine-note");
          expect(note, key).toHaveAttribute("data-note", key === "deworming_round" ? "wet-check" : "worm-check");
          const message = OPEN_NOTES[key][count === 1 ? 1 : 0];
          expect(note.textContent, `${language} ${key} ${count}`).toBe(fill(translate(language, message), { count }));
          // A worm check credits no earlier deworming (Q1): never hfu-02's
          // "their quarantine doses are counted".
          expect(note.textContent).not.toContain(COUNTED[language]);
          view.unmount();
          localStorage.clear();
        }
      }
    }
  });

  it("a closed, skipped or not-joining check keeps the hfu-02 notes", async () => {
    for (const language of ["en", "te"] as const) {
      for (const { status, joins, kind, keys } of CASES) {
        for (const key of WORM_KEYS) {
          const body: HealthRoundOut = { ...base, task_status: status };
          if (joins === undefined) delete body.quarantine_joins_on_release;
          else body.quarantine_joins_on_release = joins;
          const view = renderPanel(body, key, language);
          const note = await screen.findByTestId("round-quarantine-note");
          expect(note, `${status} ${joins} ${key}`).toHaveAttribute("data-note", kind);
          expect(note.textContent).toBe(fill(translate(language, keys[key]![0]), { count: 2 }));
          view.unmount();
          localStorage.clear();
        }
      }
    }
  });

  it("the young-stock course note is the same on a worm check as on any round", async () => {
    // A round with no age-gated programme gap: the general course note,
    // whatever key the linked duty has.
    const body = { ...base, quarantine_animals: 0, young_stock_animals: 2 };
    for (const language of ["en", "te"] as const) {
      for (const key of [...WORM_KEYS, undefined]) {
        const view = renderPanel(body, key, language);
        const note = await screen.findByTestId("round-young-stock-note");
        expect(note, String(key)).toHaveAttribute("data-note", "course");
        expect(note.textContent).toBe(fill(translate(language, "health.round.youngStockNote"), { count: 2 }));
        expect(screen.queryByTestId("round-quarantine-note")).not.toBeInTheDocument();
        view.unmount();
        localStorage.clear();
      }
    }
  });
});

// ---------------------------------------------------------------------------
// Verification round 4 (independent tester)
// ---------------------------------------------------------------------------
// The panel's first line on a worm check (the round-3 repair) tells the crew
// to exclude, before a pen is recorded, each listed goat checked and not to be
// dewormed. A pen at or over its egg limit is dewormed, all but its healthy
// adult does, and its pooled count comes back from the lab after the check day
// (CAL-DEWORMING: kid pens by the 3rd, every pen by the 5th). The panel's
// exclusions cannot be taken back, and the check closes once every listed goat
// is dewormed or excluded (backend tests/test_health_08_worm_checks_
// independent.py::test_r4_a_pens_egg_count_comes_back_after_the_check_day_and_
// an_exclusion_is_final). So the line that asks for the exclusions must keep a
// pen's goats on the check until its egg count is back.
const EGG_COUNT: Record<Language, RegExp> = {
  en: /\begg counts?\b|\blab\b|\bresults?\b|\bcounts? (?:is|are) back\b/i,
  te: /గుడ్ల లెక్క|ల్యాబ్|ఫలిత|రిపోర్ట్|నివేదిక/,
};
const EXCLUDE: Record<Language, RegExp> = { en: /\bexclud/i, te: /తీసివే/ };

describe("a worm check's explainer keeps a pen's goats on the check until its egg count is back (round 4)", () => {
  for (const language of ["en", "te"] as const) {
    it.each(["deworming_round", "prekidding_worm_check", "kid_pen_worm_count"])(
      `%s (${language})`,
      async (key) => {
        renderPanel({ ...base, quarantine_animals: 0 }, key, language);
        const explainer = await screen.findByTestId("round-explainer");
        expect(explainer).toHaveAttribute("data-note", "worm-check");
        const text = explainer.textContent ?? "";
        const sentences = text.split(/(?<=[.!?])\s+/);
        const at = sentences.findIndex((sentence) => EXCLUDE[language].test(sentence));
        expect(at, text).toBeGreaterThan(-1);
        const sentence = sentences.slice(Math.max(at - 1, 0), at + 1).join(" ");
        expect(sentence).toMatch(EGG_COUNT[language]);
      },
    );
  }
});
