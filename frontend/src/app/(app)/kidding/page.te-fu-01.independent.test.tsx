/**
 * te-fu-01 independent verification (round 1): the kidding history names
 * the colostrum window it records.
 *
 * The fact is colostrum_within_2h, so a kid fed at 5 h is a "no". Before the
 * fix the history said only "colostrum yes / no", which reads as whether the
 * kid ever had colostrum. Each recorded state must name the 2-hour window in
 * English and Telugu, and an unrecorded state must say nothing at all.
 */

import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { KidEntryOut, KiddingListOut, KiddingRecordOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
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

function kid(overrides: Partial<KidEntryOut>): KidEntryOut {
  return {
    id: 1,
    tag: "NZB-301",
    sex: "F",
    birth_weight: 2.3,
    status: "ALIVE",
    mortality_reported_at: null,
    colostrum_within_2h: null,
    navel_dipped: null,
    dam_rejected: false,
    animal_id: null,
    created_at: "2026-11-02T06:00:00Z",
    ...overrides,
  };
}

const KIDDING: KiddingRecordOut = {
  id: 41,
  doe_id: 10,
  date: "2026-11-02",
  breeding_record_id: 7,
  ease: "NORMAL",
  parity: 2,
  placenta_passed: true,
  mastitis_suspected: false,
  notes: "triplets, night delivery",
  created_at: "2026-11-02T06:00:00Z",
  doe_tag: "NZB-210",
  kids: [
    kid({ id: 1, tag: "NZB-301", colostrum_within_2h: true, navel_dipped: true }),
    kid({ id: 2, tag: "NZB-302", sex: "M", colostrum_within_2h: false }),
    kid({ id: 3, tag: "NZB-303", sex: "M", colostrum_within_2h: null }),
  ],
};

const PAYLOAD: KiddingListOut = {
  records: [KIDDING],
  total: 1,
  limit: 50,
  offset: 0,
  upcoming: [],
  upcoming_total: 0,
  upcoming_limit: 25,
  upcoming_offset: 0,
  overdue: [],
  overdue_total: 0,
  overdue_limit: 25,
  overdue_offset: 0,
};

beforeEach(() => {
  server.use(http.get("/api/kidding", () => HttpResponse.json(PAYLOAD)));
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

/** The kids' parenthetical for one tag, across the table and the card list. */
function factsFor(tag: string): string[] {
  const texts = screen
    .getAllByText((_content, element) => {
      if (element === null || element.tagName !== "SPAN") return false;
      // Each kid is one span: ", " between kids, then the tag, then its facts.
      const text = (element.textContent ?? "").replace(/^, /, "");
      return text.startsWith(tag) && text.includes("(") && element.querySelector("span") === null;
    })
    .map((element) => (element.textContent ?? "").replace(/\s+/g, " ").trim());
  expect(texts.length, tag).toBeGreaterThan(0);
  return texts;
}

describe("kidding history colostrum facts (te-fu-01)", () => {
  it("names the 2-hour window for a yes and a no in English, and says nothing when unrecorded", async () => {
    renderWithProviders(<KiddingPage />);
    await screen.findAllByText("triplets, night delivery");

    for (const text of factsFor("NZB-301")) {
      expect(text).toContain("colostrum within 2 h: yes");
      expect(text).toContain("navel dipped yes");
    }
    for (const text of factsFor("NZB-302")) {
      expect(text).toContain("colostrum within 2 h: no");
      expect(text).not.toContain("colostrum within 2 h: yes");
    }
    for (const text of factsFor("NZB-303")) {
      expect(text).not.toContain("colostrum");
      expect(text).not.toContain("2 h");
    }
    // The old ambiguous wording is gone everywhere on the page.
    expect(document.body.textContent).not.toMatch(/colostrum (yes|no)\b/);
  });

  it("names the 2-hour window in Telugu, and says nothing when unrecorded", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <KiddingPage />
      </LanguageProvider>,
    );
    await screen.findAllByText("triplets, night delivery");

    for (const text of factsFor("NZB-301")) {
      expect(text).toContain("2 గంటల్లో జున్ను పాలు తాగింది");
    }
    for (const text of factsFor("NZB-302")) {
      expect(text).toContain("2 గంటల్లో జున్ను పాలు తాగలేదు");
    }
    for (const text of factsFor("NZB-303")) {
      expect(text).not.toContain("జున్ను పాలు");
      expect(text).not.toContain("గంటల్లో");
    }
    // No English fact leaks into the Telugu history.
    expect(document.body.textContent).not.toContain("colostrum");
    // The 'never given' wording frontend-06 proposed is not what a 'no' means.
    expect(document.body.textContent).not.toContain("జున్ను పాలు ఇవ్వలేదు");
  });
});
