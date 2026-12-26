/**
 * health-08-worm-checks, verification round 1 repair: the round panel's notes
 * on a worm check, which the panel knows by the linked duty's title key.
 *
 * - From June to October (WET_SEASON_WORM_CHECK_KEYS) a worm check is also the
 *   fortnight's eyelid scoring of every goat from 1 month (CAL-FAMACHA), so its
 *   young-stock note never calls the kids it leaves out too young: it tells the
 *   crew to score those from 1 month with the rest, and gives the young kid's
 *   own rule (on its own, fenbendazole then levamisole by its own weighed
 *   weight, recorded on the kid).
 * - An open worm check's batch-quarantine note never says the batch's doses
 *   count: a worm check credits no earlier deworming (Q1). From June to
 *   October it also tells the crew to score the batch's goats and report one at
 *   eyelid 4-5 or with bottle jaw to the owner.
 * - Round 2: wherever a June-October note sends the crew to the quarantine pen
 *   (the batch's goats; a kid born there, counted with the young kids), it
 *   keeps the batch's arrival-duty rule: that pen last, after all the other
 *   pens, with its own boots and tools. The batch note never says "with the
 *   rest"; the young-stock note keeps it for the herd's kids and makes the
 *   quarantine pen's kid its exception.
 * - The February check, the kid-pen count, a closed check, any other round and
 *   a panel given no key keep their earlier notes.
 */

import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut } from "@/api/generated/models";
import { LanguageProvider, LANGUAGE_STORAGE_KEY, translate, type Language } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const round: HealthRoundOut = {
  task_id: 92,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2027-08-01T00:30:00Z",
  required_components: ["Deworming"],
  total_targets: 1,
  excluded_targets: 0,
  covered_targets: 0,
  remaining_units: 1,
  available_additions: 0,
  quarantine_animals: 2,
  quarantine_joins_on_release: true,
  young_stock_animals: 3,
  young_stock_gap_components: ["Deworming"],
  young_stock_min_age_months: 2,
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

function renderPanel(body: HealthRoundOut, roundKey: string | undefined, language: Language = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(
    http.get("/api/health/rounds/92", () => HttpResponse.json(body)),
    http.get("/api/health/animals", () => HttpResponse.json({ animals: [], total: 0, limit: 50, offset: 0 })),
  );
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress
        taskId={92}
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

/** The batch's arrival-duty rule (taskGen.quarantine_arrival_inspection:
 *  "handle quarantine animals LAST (dedicated boots/tools)"), as the
 *  June-October notes word it, and the wording that mixed them with the herd. */
const QUARANTINE_RULE: Record<Language, { last: string; kit: string; mixed: string }> = {
  en: { last: "last, after all the other pens", kit: "that pen's own boots and tools", mixed: "with the rest" },
  te: { last: "మిగతా దొడ్లు అన్నీ అయ్యాక చివర్లో", kit: "వేరు బూట్లు, పనిముట్లతో", mixed: "మిగతా మేకలతో పాటే" },
};

function expectQuarantineRule(text: string, language: Language, label: string, { mixedAllowed = false } = {}) {
  expect(text, label).toContain(QUARANTINE_RULE[language].last);
  expect(text, label).toContain(QUARANTINE_RULE[language].kit);
  if (!mixedAllowed) expect(text, label).not.toContain(QUARANTINE_RULE[language].mixed);
}

/** The young-stock note's exception for a kid in the quarantine pen. */
const QUARANTINE_KID: Record<Language, readonly [string, string]> = {
  en: ["(in the quarantine pen: there, last", "(a kid in the quarantine pen: there, last"],
  te: ["(క్వారంటైన్ దొడ్డిలో ఉంటే అక్కడే", "(క్వారంటైన్ దొడ్డిలో ఉన్న పిల్లకు అక్కడే"],
};

describe("a June-October worm check's young-stock note (T28)", () => {
  for (const language of ["en", "te"] as const) {
    it(`says the check also scores them from 1 month, never that they are too young (${language})`, async () => {
      for (const count of [3, 1]) {
        const view = renderPanel({ ...round, young_stock_animals: count }, "deworming_round", language);
        const note = await screen.findByTestId("round-young-stock-note");
        expect(note).toHaveAttribute("data-note", "wet-check");
        const key = count === 1 ? "health.round.youngStockNoteWetCheckOne" : "health.round.youngStockNoteWetCheck";
        expect(note.textContent).toBe(fill(translate(language, key), { count, age: 2 }));
        if (language === "en") {
          expect(note.textContent).not.toContain("too young");
          expect(note.textContent).toContain(count === 1 ? "score it with the rest" : "score those 1 month and older with the rest");
          expect(note.textContent).toContain("fenbendazole then levamisole by its own weighed weight");
          expect(note.textContent).toContain("record it on the kid");
        } else {
          expect(note.textContent).toContain(count === 1 ? "ఈ పరీక్షే దానికీ" : "ఈ పరీక్షే వాటికీ");
          expect(note.textContent).not.toContain("ఇంకా చిన్న");
        }
        // A kid born in quarantine belongs to no batch, so this note counts
        // it: one in the quarantine pen is scored there, last, with that
        // pen's own boots and tools (round 2), the exception to "with the rest".
        expectQuarantineRule(note.textContent ?? "", language, `${language} ${count}`, { mixedAllowed: true });
        const exception = note.textContent!.indexOf(QUARANTINE_KID[language][count === 1 ? 0 : 1]);
        expect(exception, `${language} ${count}`).toBeGreaterThan(note.textContent!.indexOf(QUARANTINE_RULE[language].mixed));
        view.unmount();
        localStorage.clear();
      }
    });
  }

  it("keeps the too-young note on the February check, the kid-pen count and a panel given no key", async () => {
    for (const language of ["en", "te"] as const) {
      for (const key of ["prekidding_worm_check", "kid_pen_worm_count", undefined]) {
        const view = renderPanel(round, key, language);
        const note = await screen.findByTestId("round-young-stock-note");
        expect(note).toHaveAttribute("data-note", "gap");
        expect(note.textContent).toBe(fill(translate(language, "health.round.youngStockNoteTooYoung"), { count: 3, age: 2 }));
        view.unmount();
        localStorage.clear();
      }
    }
  });
});

describe("an open worm check's batch-quarantine note (T29)", () => {
  it("June-October: score the batch's goats too, report a 4-5, an earlier deworming does not count", async () => {
    for (const language of ["en", "te"] as const) {
      for (const count of [2, 1]) {
        const view = renderPanel({ ...round, quarantine_animals: count }, "deworming_round", language);
        const note = await screen.findByTestId("round-quarantine-note");
        expect(note).toHaveAttribute("data-note", "wet-check");
        const key = count === 1 ? "health.round.quarantineNoteWetCheckOne" : "health.round.quarantineNoteWetCheck";
        expect(note.textContent).toBe(fill(translate(language, key), { count }));
        if (language === "en") {
          expect(note.textContent).not.toContain("doses are counted");
          expect(note.textContent).toContain("does not count on this check");
          expect(note.textContent).toContain("tell the owner at once");
          expect(note.textContent).toContain("in the quarantine pen, last");
        }
        // Round 2: the batch's goats are scored in their own pen, last, with
        // its own boots and tools (the arrival duty's rule), never with the herd.
        expectQuarantineRule(note.textContent ?? "", language, `${language} ${count}`);
        view.unmount();
        localStorage.clear();
      }
    }
  });

  it("the February check and the kid-pen count: joins on release, uncredited", async () => {
    for (const key of ["prekidding_worm_check", "kid_pen_worm_count"]) {
      for (const count of [2, 1]) {
        const view = renderPanel({ ...round, quarantine_animals: count }, key);
        const note = await screen.findByTestId("round-quarantine-note");
        expect(note).toHaveAttribute("data-note", "worm-check");
        const message = count === 1 ? "health.round.quarantineNoteWormCheckOne" : "health.round.quarantineNoteWormCheck";
        expect(note.textContent).toBe(fill(translate("en", message), { count }));
        expect(note.textContent).not.toContain("doses are counted");
        // These checks send nobody to the quarantine pen: they only say the
        // batch joins on release.
        expect(note.textContent).not.toContain("Five Point Check");
        view.unmount();
      }
    }
  });

  it("a closed worm check, any other round and a panel given no key keep the hfu-02 notes", async () => {
    let view = renderPanel({ ...round, task_status: "DONE" }, "deworming_round");
    let note = await screen.findByTestId("round-quarantine-note");
    expect(note).toHaveAttribute("data-note", "closed");
    expect(note.textContent).toBe(fill(translate("en", "health.round.quarantineNoteClosed"), { count: 2 }));
    view.unmount();
    view = renderPanel({ ...round, required_components: ["PPR"] }, "ppr_round");
    note = await screen.findByTestId("round-quarantine-note");
    expect(note).toHaveAttribute("data-note", "open");
    expect(note.textContent).toBe(fill(translate("en", "health.round.quarantineNote"), { count: 2 }));
    view.unmount();
    view = renderPanel(round, undefined);
    note = await screen.findByTestId("round-quarantine-note");
    expect(note).toHaveAttribute("data-note", "open");
    view.unmount();
  });
});
