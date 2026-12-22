/**
 * kidding-litter-and-colostrum independent verification (tester, round 1):
 * the Kidding page.
 *
 * - A kidding recorded before this release carries no dam status and no kid
 *   flag: the history states none of them (never "not boosted" or "no
 *   protection" for a fact that was never stored), and a stillborn kid never
 *   reads as protected or unprotected.
 * - The record dialog says what the colostrum answer decides, in English and
 *   Telugu.
 * - On a narrow screen the litter card offers the coccidiosis confirmation
 *   too, and it opens for that litter.
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  BreedingRecordOut,
  KiddingListOut,
  KiddingRecordOut,
} from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { ALL_PERMISSIONS, permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import KiddingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/kidding",
  useSearchParams: () => new URLSearchParams(""),
  useParams: () => ({}),
}));

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

const TODAY = farmToday();

/** A kidding as a server before this release stored it: no dam status, no
 * kid flag, no coccidiosis confirmation. */
const OLD_RECORD = {
  id: 61,
  doe_id: 6,
  date: addDays(TODAY, -40),
  breeding_record_id: 16,
  ease: "NORMAL",
  parity: 1,
  placenta_passed: true,
  mastitis_suspected: false,
  notes: null,
  created_at: "2026-01-01T00:00:00Z",
  kids: [
    {
      id: 7,
      tag: "G-006-K1",
      sex: "F",
      birth_weight: 2.6,
      status: "ALIVE",
      mortality_reported_at: null,
      colostrum_within_2h: true,
      navel_dipped: true,
      dam_rejected: false,
      animal_id: 160,
      created_at: "2026-01-01T00:00:00Z",
    },
  ],
  doe_tag: "G-006",
} as unknown as KiddingRecordOut;

const NEW_RECORD: KiddingRecordOut = {
  id: 62,
  doe_id: 8,
  date: addDays(TODAY, -10),
  breeding_record_id: 18,
  ease: "NORMAL",
  parity: 1,
  placenta_passed: true,
  mastitis_suspected: false,
  notes: null,
  created_at: "2026-01-01T00:00:00Z",
  dam_et_status: "NOT_BOOSTED",
  dam_tt_status: "NOT_BOOSTED",
  coccidiosis_confirmed_on: null,
  kids: [
    {
      id: 9,
      tag: null,
      sex: "M",
      birth_weight: null,
      status: "STILLBORN",
      mortality_reported_at: null,
      colostrum_within_2h: null,
      navel_dipped: null,
      dam_rejected: false,
      colostral_et_protected: null,
      animal_id: null,
      created_at: "2026-01-01T00:00:00Z",
    },
  ],
  doe_tag: "G-008",
};

const UPCOMING: BreedingRecordOut = {
  id: 12,
  doe_id: 10,
  buck_id: 20,
  semen_sire_name: null,
  breeding_date: addDays(TODAY, -140),
  method: "NATURAL",
  heat_cycle_number: 1,
  ultrasound_date: addDays(TODAY, -100),
  ultrasound_result_date: null,
  ultrasound_done: true,
  pregnant: true,
  kid_count_detected: 2,
  expected_kidding_date: addDays(TODAY, 10),
  outcome: "CONFIRMED_PREGNANT",
  loss_date: null,
  loss_cause: null,
  loss_notes: null,
  loss_recorded_by_id: null,
  loss_recorded_at: null,
  created_at: "2026-01-01T00:00:00Z",
  has_kidding: false,
  doe_tag: "G-010",
  buck_tag: "G-020",
};

function listing(): KiddingListOut {
  return {
    records: [OLD_RECORD, NEW_RECORD],
    upcoming: [UPCOMING],
    upcoming_total: 1,
    upcoming_limit: 25,
    upcoming_offset: 0,
    overdue: [],
    overdue_total: 0,
    overdue_limit: 25,
    overdue_offset: 0,
    total: 2,
    limit: 50,
    offset: 0,
  };
}

beforeEach(() => {
  server.use(
    permissionsHandler(ALL_PERMISSIONS),
    http.get("/api/kidding", () => HttpResponse.json(listing())),
    http.get("/api/kidding/pregnancies/:recordId", () => HttpResponse.json(UPCOMING)),
  );
});

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

function historyCard(): HTMLElement {
  return screen.getByText("Recent kiddings").closest("[data-slot='card']") as HTMLElement;
}

function desktopHistory(): HTMLElement {
  return historyCard().querySelector('[class~="md:block"] table') as HTMLElement;
}

function rowOf(table: HTMLElement, doeTag: string): HTMLElement {
  return within(table).getByText(doeTag).closest("tr") as HTMLElement;
}

const STATUS_FACTS = [
  en["kidding.history.damEtBoosted"],
  en["kidding.history.damEtNotBoosted"],
  en["kidding.history.damTtBoosted"],
  en["kidding.history.damTtNotBoosted"],
  en["kidding.history.etProtected"],
  en["kidding.history.etUnprotected"],
];

describe("the history states only what the kidding stored", () => {
  it("a kidding from before the release names no status, and a stillborn kid no protection", async () => {
    renderWithProviders(<KiddingPage />);
    await screen.findByText("Recent kiddings");
    const table = desktopHistory();
    const old = rowOf(table, "G-006");
    for (const fact of STATUS_FACTS) expect(old).not.toHaveTextContent(fact);
    const stillborn = rowOf(table, "G-008");
    expect(stillborn).toHaveTextContent(en["kidding.history.damEtNotBoosted"]);
    expect(stillborn).not.toHaveTextContent(en["kidding.history.etProtected"]);
    expect(stillborn).not.toHaveTextContent(en["kidding.history.etUnprotected"]);
  });
});

describe("the record dialog's colostrum hint", () => {
  it.each(["en", "te"] as const)("says what the colostrum answer decides (%s)", async (language) => {
    if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <KiddingPage />
      </LanguageProvider>,
    );
    const upcomingTitle = translate(language, "kidding.upcoming.title");
    const upcoming = (await screen.findByText(upcomingTitle)).closest(
      "[data-slot='card']",
    ) as HTMLElement;
    const table = upcoming.querySelector('[class~="md:block"] table') as HTMLElement;
    const recordLabel = translate(language, "kidding.record", {
      parturition: translate(language, "kidding.noun.parturition"),
    });
    await user.click(within(table).getByRole("button", { name: recordLabel }));
    const dialog = await screen.findByRole("dialog");
    const hint = within(dialog).getByTestId("kidding-colostrum-hint");
    const expected = language === "te" ? te["kidding.dialog.colostrumHint"] : en["kidding.dialog.colostrumHint"];
    expect(hint).toHaveTextContent(expected as string);
  });
});

describe("the narrow-screen litter card", () => {
  it("offers the coccidiosis confirmation for that litter", async () => {
    const user = userEvent.setup();
    renderWithProviders(<KiddingPage />);
    await screen.findByText("Recent kiddings");
    await user.click(within(historyCard()).getByTestId("kidding-coccidiosis-card-62"));
    const dialog = await screen.findByRole("dialog", { name: en["kidding.coccidiosis.title"] });
    expect(dialog).toHaveTextContent("G-008");
    expect(dialog).not.toHaveTextContent("G-006");
  });
});
