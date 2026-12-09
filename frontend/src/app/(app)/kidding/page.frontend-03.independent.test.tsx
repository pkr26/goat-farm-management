/**
 * frontend-03 independent verification (round 1): the record-kidding dialog
 * in the crew's words.
 *
 * The navel-dip and colostrum fields transliterated the English ('నాభి డిప్');
 * the page heading said one thing and the sidebar another ('పిల్లల పుట్టుక'
 * vs 'పుట్టుకలు'). The dialog must name the dip with ముంచ and the cord as the
 * crew says it (బొడ్డు తాడు), colostrum as జున్ను పాలు, the kids' pen with
 * the RECOVERY pen's own label and the glossary pen word, and the page must
 * be headed with the sidebar's own label.
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut, KiddingListOut } from "@/api/generated/models";
import { enumLabel } from "@/lib/enum-labels";
import { addDays, farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { TE_CORE_TERMS, TE_PEN } from "@/lib/i18n/te-glossary";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import KiddingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/kidding",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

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

/** Dates relative to the farm's today: MIN_GESTATION_DAYS is 100, so a doe
 * bred 120 days ago may deliver today, whatever the calendar says. */
const BRED_ON = addDays(farmToday(), -120);

const UPCOMING: BreedingRecordOut = {
  id: 14,
  doe_id: 10,
  buck_id: 20,
  semen_sire_name: null,
  breeding_date: BRED_ON,
  method: "NATURAL",
  heat_cycle_number: 1,
  ultrasound_date: addDays(BRED_ON, 32),
  ultrasound_result_date: null,
  ultrasound_done: true,
  pregnant: true,
  kid_count_detected: 1,
  expected_kidding_date: addDays(farmToday(), 10),
  outcome: "CONFIRMED_PREGNANT",
  loss_date: null,
  loss_cause: null,
  loss_notes: null,
  loss_recorded_by_id: null,
  loss_recorded_at: null,
  created_at: "2026-01-01T00:00:00Z",
  has_kidding: false,
  doe_tag: "NZB-210",
  buck_tag: "NZB-020",
};

const PAYLOAD: KiddingListOut = {
  records: [],
  upcoming: [UPCOMING],
  upcoming_total: 1,
  upcoming_limit: 25,
  upcoming_offset: 0,
  overdue: [],
  overdue_total: 0,
  overdue_limit: 25,
  overdue_offset: 0,
  total: 0,
  limit: 50,
  offset: 0,
};

beforeEach(() => {
  server.use(http.get("/api/kidding", () => HttpResponse.json(PAYLOAD)));
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function openRecordDialog(language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <KiddingPage />
    </LanguageProvider>,
  );
  const record = language === "te" ? "ప్రసవం నమోదు చేయండి" : "Record kidding";
  // ui-bug-08: the header's Record kidding is a doe picker; a queue row's opens the dialog.
  const buttons = (await screen.findAllByRole("button", { name: record })).filter((button) =>
    button.closest("[data-slot='card']"),
  );
  await user.click(buttons[0]!);
  const dialog = await screen.findByRole("dialog", { name: record });
  return dialog;
}

describe("record-kidding dialog words (frontend-03, independent round 1)", () => {
  it("heads the Telugu page with the sidebar's kidding label", async () => {
    await openRecordDialog("te");
    const heading = screen.getByText(translate("te", "nav.kidding"), { selector: "h1" });
    expect(heading.textContent).toBe(translate("te", "doc.title.births"));
  });

  it("asks about the navel dip and colostrum in the crew's words, never the English loanwords", async () => {
    const dialog = await openRecordDialog("te");
    const { word: dip } = TE_CORE_TERMS.dip;

    // te-fu-02: a question over the yes / no choice, not a statement that the dip was done.
    const navelText = `పిల్ల 1 బొడ్డు తాడును 7% అయోడిన్‌లో ${dip}ారా?`;
    expect(within(dialog).getByText(navelText)).toBeInTheDocument();
    // The label still names its own select, so the answer is recorded against it.
    expect(within(dialog).getByLabelText(navelText)).toBeInTheDocument();

    const colostrumText = "పిల్ల 1 2 గంటల్లో జున్ను పాలు";
    expect(within(dialog).getByText(colostrumText)).toBeInTheDocument();
    expect(within(dialog).getByLabelText(colostrumText)).toBeInTheDocument();

    expect(dialog.textContent).not.toMatch(/డిప్|నాభి|కొల[ొో]?స్ట్ర|పెంట|బకెట్|పెన్/u);
  });

  it("says the born kids stay in the RECOVERY pen, by that pen's own label", async () => {
    const dialog = await openRecordDialog("te");
    const recovery = enumLabel("bucket", "RECOVERY", "te");
    expect(within(dialog).getByText(new RegExp(`${recovery} ${TE_PEN.in} తల్లితో పాటు`, "u"))).toBeInTheDocument();
  });

  it("keeps the English dialog and heading as they were", async () => {
    const dialog = await openRecordDialog("en");
    expect(screen.getByText("Kidding", { selector: "h1" })).toBeInTheDocument();
    expect(translate("en", "nav.kidding")).toBe("Kidding");
    expect(within(dialog).getByText("Kid 1 navel dipped (7% iodine)")).toBeInTheDocument();
    expect(within(dialog).getByText("Kid 1 colostrum within 2 h")).toBeInTheDocument();
  });
});
