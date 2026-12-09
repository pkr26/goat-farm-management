/**
 * health-fu-01 independent verification: a closed round's quarantine note
 * promises the release's catch-up round only for the batch animals old
 * enough for it (a kid below the round's age gate is on no catch-up).
 *
 * Written by the cluster's independent tester from the spec. It checks:
 * - the DONE and VERIFIED notes in full, plural and singular, in English and
 *   in Telugu, with the spec's exact wording (the te strings await the
 *   owner's native-speaker review);
 * - that the Telugu note carries no English left over;
 * - that the open and SKIPPED notes never borrow the closed-round promise;
 * - that the native-review packet carries both changed rows with the new
 *   Telugu and a health-fu-01 flag, and the committed packet shows them.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut } from "@/api/generated/models";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import { NATIVE_REVIEW_FLAGS, REVIEW_PACKET_PATH, markdownCell, reviewSections } from "@/lib/i18n/review-packet";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const TASK_ID = 4711;

const closedRound: HealthRoundOut = {
  task_id: TASK_ID,
  task_status: "DONE",
  initialized: true,
  snapshot_at: "2027-01-01T00:30:00Z",
  required_components: ["CCPP"],
  total_targets: 1,
  excluded_targets: 0,
  covered_targets: 1,
  remaining_units: 0,
  available_additions: 0,
  quarantine_animals: 7,
  quarantine_joins_on_release: true,
  young_stock_animals: 0,
  young_stock_gap_components: [],
  young_stock_min_age_months: null,
  limit: 50,
  offset: 0,
  targets: [
    {
      animal_id: 12,
      animal_tag: "HERD-12",
      animal_status: "ACTIVE",
      current_bucket: "FOUNDATION",
      covered_components: ["CCPP"],
      earlier_dose_components: [],
      exclusion_reason: null,
      excluded_by_id: null,
      excluded_at: null,
      inclusion_reason: null,
      added_at: "2027-01-01T00:30:00Z",
      also_asked_by: [],
    },
  ],
};

// The spec's copy, verbatim, with the count filled in.
const CLOSED_EN_7 =
  "7 animals in purchase-batch quarantine were not on this list: their batch's schedule vaccinates them. "
  + "If this round gave a vaccine their schedule does not give (CCPP, HS), their release puts a catch-up round on "
  + "the duty board for those old enough.";
const CLOSED_ONE_EN =
  "1 animal in purchase-batch quarantine was not on this list: its batch's schedule vaccinates it. "
  + "If this round gave a vaccine its schedule does not give (CCPP, HS), its release puts a catch-up round on the "
  + "duty board if it is old enough.";
const CLOSED_TE_7 =
  "కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉన్న 7 మేకలు ఈ లిస్టులో లేవు: వాటికి బ్యాచ్ షెడ్యూల్ ప్రకారం టీకాలు వేస్తారు. "
  + "షెడ్యూల్‌లో లేని టీకా (CCPP, HS) ఈ రౌండ్‌లో వేసి ఉంటే, అవి విడుదలైనప్పుడు, వయసు సరిపోయిన వాటికి ఒక "
  + "క్యాచ్-అప్ రౌండ్ పనుల బోర్డులో వస్తుంది.";
const CLOSED_ONE_TE =
  "కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉన్న 1 మేక ఈ లిస్టులో లేదు: దానికి బ్యాచ్ షెడ్యూల్ ప్రకారం టీకాలు వేస్తారు. "
  + "షెడ్యూల్‌లో లేని టీకా (CCPP, HS) ఈ రౌండ్‌లో వేసి ఉంటే, అది విడుదలైనప్పుడు, వయసు సరిపోతే, దానికి ఒక "
  + "క్యాచ్-అప్ రౌండ్ పనుల బోర్డులో వస్తుంది.";

function renderPanel(body: HealthRoundOut, language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(http.get(`/api/health/rounds/${TASK_ID}`, () => HttpResponse.json(body)));
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={TASK_ID} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

describe("a closed round's quarantine note (health-fu-01)", () => {
  it("keeps the catalog values the spec gives, in both languages", () => {
    expect(en["health.round.quarantineNoteClosed"].replace("{count}", "7")).toBe(CLOSED_EN_7);
    expect(en["health.round.quarantineNoteClosedOne"].replace("{count}", "1")).toBe(CLOSED_ONE_EN);
    expect(te["health.round.quarantineNoteClosed"]?.replace("{count}", "7")).toBe(CLOSED_TE_7);
    expect(te["health.round.quarantineNoteClosedOne"]?.replace("{count}", "1")).toBe(CLOSED_ONE_TE);
  });

  it.each([["DONE"], ["VERIFIED"]] as const)(
    "a %s round promises the catch-up for those old enough, plural and singular, in English",
    async (status) => {
      const { unmount } = renderPanel({ ...closedRound, task_status: status });
      const note = await screen.findByTestId("round-quarantine-note");
      expect(note).toHaveAttribute("data-note", "closed");
      expect(note.textContent).toBe(CLOSED_EN_7);
      unmount();
      renderPanel({ ...closedRound, task_status: status, quarantine_animals: 1 });
      const one = await screen.findByTestId("round-quarantine-note");
      expect(one).toHaveAttribute("data-note", "closed");
      expect(one.textContent).toBe(CLOSED_ONE_EN);
    },
  );

  it.each([["DONE"], ["VERIFIED"]] as const)(
    "a %s round says it in Telugu with no English left in the note",
    async (status) => {
      const { unmount } = renderPanel({ ...closedRound, task_status: status }, "te");
      const note = await screen.findByTestId("round-quarantine-note");
      await waitFor(() => expect(note.textContent).toBe(CLOSED_TE_7));
      expect(note.textContent ?? "").not.toMatch(/purchase|release|catch-up|old enough/i);
      unmount();
      renderPanel({ ...closedRound, task_status: status, quarantine_animals: 1 }, "te");
      const one = await screen.findByTestId("round-quarantine-note");
      await waitFor(() => expect(one.textContent).toBe(CLOSED_ONE_TE));
      expect(one.textContent ?? "").toContain("వయసు సరిపోతే");
    },
  );

  it.each([
    ["PENDING", true, "open"],
    ["SKIPPED", false, "later"],
  ] as const)("a %s round never borrows the closed round's promise", async (status, joins, kind) => {
    renderPanel({ ...closedRound, task_status: status, quarantine_joins_on_release: joins });
    const note = await screen.findByTestId("round-quarantine-note");
    expect(note).toHaveAttribute("data-note", kind);
    expect(note.textContent ?? "").not.toContain("duty board for those old enough");
  });
});

describe("the native-review packet carries the changed notes (health-fu-01)", () => {
  const rows = reviewSections().flatMap((section) => section.rows);
  const packet = readFileSync(join(import.meta.dirname, "..", "..", "..", REVIEW_PACKET_PATH), "utf8");

  it.each([
    ["health.round.quarantineNoteClosed", "వయసు సరిపోయిన వాటికి"],
    ["health.round.quarantineNoteClosedOne", "వయసు సరిపోతే"],
  ] as const)("%s: one row, the new Telugu, a health-fu-01 flag watching %s", (key, watch) => {
    const matching = rows.filter((row) => row.key === key);
    expect(matching).toHaveLength(1);
    const [row] = matching;
    expect(row.te).toBe(te[key]);
    expect(row.te).toContain(watch);
    expect(row.flags.some((flag) => flag.includes("health-fu-01"))).toBe(true);
    const flag = NATIVE_REVIEW_FLAGS.find((item) => item.key === key && item.note.includes("health-fu-01"));
    expect(flag?.watch).toBe(watch);
    // The committed packet shows the reviewer the new Telugu.
    expect(packet).toContain(`| \`${key}\` | ${markdownCell(en[key])} | ${markdownCell(te[key] ?? "")} |`);
  });
});
