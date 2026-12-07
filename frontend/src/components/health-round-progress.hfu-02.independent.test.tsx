/**
 * hfu-02 independent verification: the round panel's batch-quarantine note.
 *
 * Written from the spec, not the implementation: the open-round note must
 * read exactly the copy the spec fixes (English and Telugu, plural and
 * singular), a closed whole-herd round must point to the catch-up round
 * with no add instruction, and a round the release leaves alone (a
 * young-stock or catch-up round, open or closed) must never promise either.
 * No count, no note; no raw placeholder in any variant.
 */

import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const TASK_ID = 4321;

const baseRound = {
  task_id: TASK_ID,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2026-01-01T00:30:00Z",
  required_components: ["CCPP"],
  total_targets: 1,
  excluded_targets: 0,
  covered_targets: 0,
  remaining_units: 1,
  available_additions: 0,
  quarantine_animals: 20,
  quarantine_joins_on_release: true,
  young_stock_animals: 0,
  limit: 50,
  offset: 0,
  targets: [
    {
      animal_id: 7,
      animal_tag: "NZB-HERD-07",
      animal_status: "ACTIVE",
      current_bucket: "FOUNDATION",
      covered_components: [],
      earlier_dose_components: [],
      exclusion_reason: null,
      excluded_by_id: null,
      excluded_at: null,
      inclusion_reason: null,
      added_at: "2026-01-01T00:30:00Z",
    },
  ],
};

// The spec's copy, verbatim (hfu-02 EXPECTED (c)). hfu-13 re-baseline: the
// open-round copy is hfu-13's (STRINGS): only those old enough join, and
// only while the round is still open at release; a round that closed first
// is caught up instead. health-fu-01 re-baseline: the closed-round copy
// adds "for those old enough" (a kid below the round's age gate is on no
// catch-up round).
const SPEC = {
  openEn: (count: number) =>
    `${count} animals in purchase-batch quarantine are not on this list: their batch's 45-day schedule vaccinates them. If this round is still open when the batch is released, those old enough join it automatically and their quarantine doses are counted; if it has closed by then, the release puts a catch-up round on the duty board for any CCPP or HS this round gave. Do not add them before release.`,
  openOneEn:
    "1 animal in purchase-batch quarantine is not on this list: its batch's 45-day schedule vaccinates it. If this round is still open when the batch is released, it joins automatically if old enough and its quarantine doses are counted; if it has closed by then, the release puts a catch-up round on the duty board for any CCPP or HS this round gave. Do not add it before release.",
  openTe: (count: number) =>
    `కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉన్న ${count} మేకలు ఈ లిస్టులో లేవు: వాటికి బ్యాచ్ 45 రోజుల షెడ్యూల్ ప్రకారం టీకాలు వేస్తారు. బ్యాచ్ విడుదలయ్యే నాటికి ఈ రౌండ్ ఇంకా తెరిచి ఉంటే, వయసు సరిపోయిన మేకలు ఇందులో ఆటోమేటిక్‌గా చేరతాయి, క్వారంటైన్ మోతాదులు లెక్కలోకి వస్తాయి; అప్పటికే రౌండ్ ముగిసి ఉంటే, ఈ రౌండ్ వేసిన CCPP లేదా HS కోసం విడుదల రోజున ఒక క్యాచ్-అప్ రౌండ్ పనుల బోర్డులో వస్తుంది. విడుదలకు ముందు వాటిని చేర్చకండి.`,
  openOneTe:
    "కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉన్న 1 మేక ఈ లిస్టులో లేదు: దానికి బ్యాచ్ 45 రోజుల షెడ్యూల్ ప్రకారం టీకాలు వేస్తారు. బ్యాచ్ విడుదలయ్యే నాటికి ఈ రౌండ్ ఇంకా తెరిచి ఉంటే, వయసు సరిపోతే అది ఇందులో ఆటోమేటిక్‌గా చేరుతుంది, క్వారంటైన్ మోతాదులు లెక్కలోకి వస్తాయి; అప్పటికే రౌండ్ ముగిసి ఉంటే, ఈ రౌండ్ వేసిన CCPP లేదా HS కోసం విడుదల రోజున ఒక క్యాచ్-అప్ రౌండ్ పనుల బోర్డులో వస్తుంది. విడుదలకు ముందు దాన్ని చేర్చకండి.",
  closedEn: (count: number) =>
    `${count} animals in purchase-batch quarantine were not on this list: their batch's schedule vaccinates them. If this round gave a vaccine their schedule does not give (CCPP, HS), their release puts a catch-up round on the duty board for those old enough.`,
  closedTe: (count: number) =>
    `కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉన్న ${count} మేకలు ఈ లిస్టులో లేవు: వాటికి బ్యాచ్ షెడ్యూల్ ప్రకారం టీకాలు వేస్తారు. షెడ్యూల్‌లో లేని టీకా (CCPP, HS) ఈ రౌండ్‌లో వేసి ఉంటే, అవి విడుదలైనప్పుడు, వయసు సరిపోయిన వాటికి ఒక క్యాచ్-అప్ రౌండ్ పనుల బోర్డులో వస్తుంది.`,
};

function renderPanel(payload: Record<string, unknown>, language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(http.get(`/api/health/rounds/${TASK_ID}`, () => HttpResponse.json(payload)));
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={TASK_ID} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
}

async function noteText(language: "en" | "te", expected: string): Promise<HTMLElement> {
  const note = await screen.findByTestId("round-quarantine-note");
  if (language === "te") {
    await waitFor(() => expect(note.textContent).toBe(expected));
  } else {
    expect(note.textContent).toBe(expected);
  }
  return note;
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

describe("HealthRoundProgress quarantine note, independent (hfu-02)", () => {
  it("reads the spec's open-round copy for the scenario's 20-head batch", async () => {
    renderPanel(baseRound);
    const note = await noteText("en", SPEC.openEn(20));
    expect(note).toHaveAttribute("data-note", "open");
  });

  it("reads the spec's singular open-round copy for one animal", async () => {
    renderPanel({ ...baseRound, quarantine_animals: 1 });
    await noteText("en", SPEC.openOneEn);
  });

  it("reads the spec's Telugu open-round copy, plural and singular", async () => {
    renderPanel(baseRound, "te");
    await noteText("te", SPEC.openTe(20));
  });

  it("reads the spec's singular Telugu copy for one animal", async () => {
    renderPanel({ ...baseRound, quarantine_animals: 1 }, "te");
    await noteText("te", SPEC.openOneTe);
  });

  it("reads the spec's closed-round copy on a DONE whole-herd round", async () => {
    renderPanel({ ...baseRound, task_status: "DONE", quarantine_animals: 2 });
    const note = await noteText("en", SPEC.closedEn(2));
    expect(note).toHaveAttribute("data-note", "closed");
  });

  it("reads the spec's Telugu closed-round copy on a DONE whole-herd round", async () => {
    renderPanel({ ...baseRound, task_status: "DONE", quarantine_animals: 2 }, "te");
    await noteText("te", SPEC.closedTe(2));
  });

  it.each(["PENDING", "DONE", "SKIPPED"])(
    "never promises a join or a catch-up on a %s round the release leaves alone",
    async (status) => {
      renderPanel({ ...baseRound, task_status: status, quarantine_joins_on_release: false });
      const note = await screen.findByTestId("round-quarantine-note");
      expect(note).toHaveAttribute("data-note", "later");
      const text = note.textContent ?? "";
      expect(text).not.toMatch(/automatically|catch-up/i);
      expect(text).not.toMatch(/\badd\b/i);
    },
  );

  it.each([0, null, undefined])("shows no note when the quarantine count is %s", async (count) => {
    const payload: Record<string, unknown> = { ...baseRound, quarantine_animals: count };
    if (count === undefined) delete payload.quarantine_animals;
    renderPanel(payload);
    await screen.findByText("NZB-HERD-07");
    expect(screen.queryByTestId("round-quarantine-note")).toBeNull();
  });

  it.each([
    ["en", "PENDING", true],
    ["en", "DONE", true],
    ["en", "PENDING", false],
    ["te", "PENDING", true],
    ["te", "DONE", true],
    ["te", "DONE", false],
  ] as const)(
    "leaves no raw placeholder in the %s note of a %s round (joins: %s), singular or plural",
    async (language, status, joins) => {
      for (const count of [1, 7]) {
        const view = renderPanel(
          { ...baseRound, task_status: status, quarantine_joins_on_release: joins, quarantine_animals: count },
          language,
        );
        const note = await screen.findByTestId("round-quarantine-note");
        await waitFor(() => expect(note.textContent ?? "").toContain(String(count)));
        const text = note.textContent ?? "";
        expect(text).not.toMatch(/\{[a-z_]+\}/);
        if (language === "en") {
          expect(text).not.toContain(count === 1 ? "1 animals" : `${count} animal `);
        } else {
          expect(text).not.toContain(count === 1 ? "1 మేకలు" : `${count} మేక `);
        }
        view.unmount();
        localStorage.removeItem(LANGUAGE_STORAGE_KEY);
      }
    },
  );
});
