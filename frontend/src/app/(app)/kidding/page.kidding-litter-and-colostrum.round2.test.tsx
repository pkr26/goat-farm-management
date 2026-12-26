/**
 * kidding-litter-and-colostrum, the repair after verification round 1
 * (R2-FE-02): the coccidiosis confirmation dialog states the register's
 * LITTER-CHECKS rules as the server applies them. Every kid of 3 weeks to 6
 * months in the confirmed litter's pen is treated now by the scours rule;
 * the window's other litters still to have their 4-week check, and the same
 * window next year, get toltrazuril 20 mg/kg once at it, for each kid up to
 * 6 weeks and 20 kg not yet given a coccidiosis drug; the litter's own check
 * keeps the sample rule unless its kids were under 3 weeks old on the day it
 * was confirmed. Saving and withdrawing work as before.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { KiddingListOut, KiddingRecordOut } from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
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
const BORN = addDays(TODAY, -18);

function record(overrides: Partial<KiddingRecordOut> = {}): KiddingRecordOut {
  return {
    id: 72,
    doe_id: 8,
    date: BORN,
    breeding_record_id: 32,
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
        id: 3,
        tag: "G-008-K1",
        sex: "F",
        birth_weight: null,
        status: "ALIVE",
        mortality_reported_at: null,
        colostrum_within_2h: true,
        navel_dipped: null,
        dam_rejected: false,
        colostral_et_protected: false,
        animal_id: 103,
        created_at: "2026-01-01T00:00:00Z",
      },
    ],
    doe_tag: "G-008",
    ...overrides,
  };
}

function listing(records: KiddingRecordOut[]): KiddingListOut {
  return {
    records,
    upcoming: [],
    upcoming_total: 0,
    upcoming_limit: 25,
    upcoming_offset: 0,
    overdue: [],
    overdue_total: 0,
    overdue_limit: 25,
    overdue_offset: 0,
    total: records.length,
    limit: 50,
    offset: 0,
  };
}

let current: KiddingRecordOut;
let posts: { id: string; body: Record<string, unknown> }[];

beforeEach(() => {
  current = record();
  posts = [];
  server.use(
    permissionsHandler(ALL_PERMISSIONS),
    http.get("/api/kidding", () => HttpResponse.json(listing([current]))),
    http.post("/api/kidding/:id/coccidiosis", async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      posts.push({ id: String(params.id), body });
      current = {
        ...current,
        coccidiosis_confirmed_on: (body.confirmed_on as string | null) ?? null,
      };
      return HttpResponse.json(current);
    }),
  );
});

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

async function openDialog(language: "en" | "te") {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <KiddingPage />
    </LanguageProvider>,
  );
  const button = await screen.findByTestId("kidding-coccidiosis-72", {}, { timeout: 5000 });
  await user.click(button);
  const title = language === "te" ? te["kidding.coccidiosis.title"] : en["kidding.coccidiosis.title"];
  return { user, dialog: await screen.findByRole("dialog", { name: title }) };
}

describe("the coccidiosis confirmation dialog states the per-kid rules", () => {
  it("says who is treated now, who gets toltrazuril and when the litter's own check does", async () => {
    const { user, dialog } = await openDialog("en");
    for (const phrase of [
      "Treat every kid 3 weeks to 6 months old in this litter's pen now",
      "Every other litter",
      "toltrazuril 20 mg/kg once",
      "not yet given a coccidiosis drug",
      "under 3 weeks old on the day it was confirmed",
    ]) {
      expect(dialog).toHaveTextContent(phrase);
    }
    const input = within(dialog).getByLabelText(en["kidding.coccidiosis.dateLabel"]);
    await user.clear(input);
    await user.type(input, TODAY);
    await user.click(within(dialog).getByTestId("coccidiosis-save"));
    await waitFor(() => expect(posts).toEqual([{ id: "72", body: { confirmed_on: TODAY } }]));
  });

  it("reads the same rules in Telugu and still withdraws", async () => {
    current = record({ coccidiosis_confirmed_on: addDays(TODAY, -1) });
    const { user, dialog } = await openDialog("te");
    expect(dialog).toHaveTextContent("మిగతా ఈతల పిల్లలకు");
    expect(dialog).toHaveTextContent("3 వారాల కంటే చిన్నవైతే");
    expect(dialog).toHaveTextContent("టోల్ట్రాజురిల్");
    await user.click(within(dialog).getByTestId("coccidiosis-withdraw"));
    await waitFor(() => expect(posts).toEqual([{ id: "72", body: { confirmed_on: null } }]));
  });
});
