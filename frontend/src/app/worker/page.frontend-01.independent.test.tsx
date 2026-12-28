/**
 * frontend-01 independent verification (round 1): the worker tablet's duty
 * cards, end to end from the board payload the backend sends.
 *
 * Kidding-watch and stall-cleanout duties route to the CLEANER role, whose
 * Telugu-first tablet is where the mistranslations did their damage (udder as
 * sorghum, bedding as a crowbar, feed bunks as clumps, 'walk quarantine goats
 * last'). Each card must render the keyed title in the farm words, never the
 * payload's English title, and in English the pen codes the backend's legacy
 * titles carry (DELIVERY, FOUNDATION) and the FECAL_EXAM event code must not
 * reach the card.
 */

import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { IDBFactory } from "fake-indexeddb";

import { permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import { setAccessToken, setCurrentFarmId } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { TE_PEN } from "@/lib/i18n/te-glossary";

import WorkerBoardPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/worker",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({
  toast: { success: vi.fn(), info: vi.fn(), error: vi.fn() },
}));

vi.mock("@/lib/auth-context", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => ({
    signIn: vi.fn(),
    signOut: vi.fn(),
    user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
    farmId: 3,
    farms: [{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }],
    loading: false,
    selectFarm: vi.fn(),
    refreshFarms: vi.fn(),
    updateUser: vi.fn(),
    getFarms: vi.fn(() => []),
  }),
}));

const TAG = "NZB-014";
const KIDDING_DATE = "2030-01-20";
// Fixed, far-future dates: the assertions never depend on today.
const DUE = "2030-01-17";

function duty(id: number, overrides: Record<string, unknown>) {
  return {
    id,
    title: "fallback",
    due_date: DUE,
    category: "OTHER",
    status: "PENDING",
    priority: null,
    notes: null,
    animal_id: null,
    animal_tag: null,
    assigned_role_id: null,
    assigned_user_id: 7,
    assigned_role_name: null,
    breeding_record_id: null,
    purchase_batch_id: null,
    recurring_series_id: null,
    recur_days: null,
    auto_generated: true,
    action_url: null,
    completed_by_id: null,
    completed_at: null,
    verified_by_id: null,
    verified_at: null,
    verification_note: null,
    rejected_by_id: null,
    rejected_at: null,
    skip_reason: null,
    skipped_by_id: null,
    skipped_at: null,
    created_at: "2030-01-01T00:30:00Z",
    updated_at: "2030-01-01T00:30:00Z",
    title_key: null,
    title_args: {},
    ...overrides,
  };
}

// The backend's English titles (services/breeding.py, kidding.py, cadence.py,
// models/helpers.py), which a card must never fall back to while it has a key.
const EN_TITLES = {
  watch: `Kidding watch: ${TAG} (due ${KIDDING_DATE}) — check udder fill, tail-head ligaments, vulva discharge`,
  damCheck: `Post-kidding dam check: ${TAG} — placenta passed? udder/mastitis check, warm water, light feed, clean hindquarters`,
  stall: `Clean & disinfect kidding stall: ${TAG} — remove soiled bedding, disinfect, re-bed dry`,
  kit: `Birthing kit check: ${TAG} due ${KIDDING_DATE} — 7% iodine+cup, towels, disinfected scissors, lubricant, gloves, lamp, thermometer, tube+syringe, colostrum+electrolytes, weigh sling, ear tags+applicator`,
  delivery: `Move ${TAG} to DELIVERY (kidding in ~2 weeks)`,
  wean: `Wean kids of ${TAG}; doe → RESTING`,
  morning: "Morning routine: sweep bunks before the 6:30 AM feeding; check and refill water troughs",
  shed: "Shed disinfection round — disinfect + lime; extra attention to kidding pens",
  // quarantine-v2 re-baseline: the protocol v2's backend titles (the day-13
  // fecal exam became the day-18 dung counts).
  rest: "Days 1–3: rest — stover to appetite, electrolyte or jaggery water; feed what the feeding plan shows",
  inspection:
    "Day 1: after rest in shade with water: temperature, weight, FAMACHA, body score and teeth of every goat; skin, mouth, lumps, feet; footbath",
  counts:
    "Day 18: a dung sample from each goat drenched 14 or more days ago, in her own numbered pot, to the lab for a worm egg count",
  ppr: "Day 11: PPR vaccine (live), 1 ml under the skin, for the goats listed — fitness check first; the vet supervises",
  release: "Day 45: 10% zinc sulfate footbath → release to FOUNDATION",
} as const;

const batch = (day: number) => ({ batch_id: 9, day, due_date: DUE });

const BOARD = {
  today: [
    duty(31, {
      title: EN_TITLES.watch,
      category: "KIDDING_WATCH",
      animal_id: 70,
      breeding_record_id: 12,
      title_key: "kidding_watch",
      title_args: { tag: TAG, kidding_date: KIDDING_DATE, days_before: 3, due_date: DUE },
    }),
    duty(32, {
      title: EN_TITLES.damCheck,
      category: "HEALTH_CHECK",
      animal_id: 70,
      breeding_record_id: 12,
      title_key: "post_kidding_dam_check",
      title_args: { tag: TAG, due_date: DUE },
    }),
    duty(33, {
      title: EN_TITLES.stall,
      category: "CLEANING",
      animal_id: 70,
      breeding_record_id: 12,
      title_key: "kidding_stall_cleanout",
      title_args: { tag: TAG, due_date: DUE },
    }),
    duty(34, {
      title: EN_TITLES.kit,
      category: "BIRTHING_KIT",
      animal_id: 70,
      breeding_record_id: 12,
      title_key: "birthing_kit_check",
      title_args: { tag: TAG, kidding_date: KIDDING_DATE, due_date: DUE },
    }),
    duty(35, {
      title: EN_TITLES.delivery,
      category: "BUCKET_MOVE",
      animal_id: 70,
      breeding_record_id: 12,
      title_key: "move_to_delivery",
      title_args: { tag: TAG, kidding_date: KIDDING_DATE, due_date: DUE },
    }),
    duty(36, {
      title: EN_TITLES.wean,
      category: "WEANING",
      animal_id: 70,
      breeding_record_id: 12,
      title_key: "wean_kids",
      title_args: { tag: TAG, due_date: DUE },
    }),
    duty(37, {
      title: EN_TITLES.morning,
      category: "FEED",
      recur_days: 1,
      title_key: "morning_feed_routine",
      title_args: { due_date: DUE },
    }),
    duty(38, {
      title: EN_TITLES.shed,
      category: "DISINFECTION",
      title_key: "shed_disinfection_round",
      title_args: { due_date: DUE },
    }),
    duty(39, {
      title: EN_TITLES.rest,
      category: "QUARANTINE",
      purchase_batch_id: 9,
      title_key: "quarantine_rest",
      title_args: batch(1),
    }),
    duty(40, {
      title: EN_TITLES.inspection,
      category: "QUARANTINE",
      purchase_batch_id: 9,
      title_key: "quarantine_arrival_inspection",
      title_args: batch(1),
    }),
    duty(41, {
      title: EN_TITLES.counts,
      category: "QUARANTINE",
      purchase_batch_id: 9,
      title_key: "quarantine_dung_counts",
      title_args: batch(18),
    }),
    duty(42, {
      title: EN_TITLES.ppr,
      category: "VACCINE",
      purchase_batch_id: 9,
      title_key: "quarantine_ppr_vaccine",
      title_args: batch(11),
    }),
    duty(43, {
      title: EN_TITLES.release,
      category: "BUCKET_MOVE",
      purchase_batch_id: 9,
      title_key: "quarantine_release",
      title_args: batch(45),
    }),
  ],
  overdue: [],
  upcoming: [],
  awaiting: [],
  completed: [],
  totals: { today: 13, overdue: 0, upcoming: 0, awaiting: 0, completed: 0 },
};

const RAW_CODE = /\b(DELIVERY|RESTING|FOUNDATION|FECAL_EXAM|PREGNANCY_LATE|MALE_KIDS)\b/;

function renderBoard() {
  return renderWithProviders(
    <LanguageProvider>
      <WorkerBoardPage />
    </LanguageProvider>,
    createTestQueryClient(),
  );
}

async function cardText(id: number): Promise<string> {
  const card = await screen.findByTestId(`worker-duty-${id}`);
  // The title is the card's first paragraph.
  const title = within(card).getAllByText((_, element) => element?.tagName === "P")[0];
  return title.textContent ?? "";
}

beforeEach(() => {
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal("structuredClone", (value: unknown) => JSON.parse(JSON.stringify(value)));
  setAccessToken("worker-test-token", 7);
  setCurrentFarmId("3");
  window.localStorage.clear();
  server.use(
    http.post("/api/auth/refresh", () =>
      HttpResponse.json({
        access_token: "worker-test-token",
        user: { id: 7, email: "pin@farm.in", name: "Pin Worker", must_change_password: false },
      }),
    ),
    http.get("/api/auth/farms", () =>
      HttpResponse.json([{ id: 3, name: "Tablet Farm", location: null, timezone: "Asia/Kolkata", role: null }]),
    ),
    permissionsHandler(["tasks.view", "tasks.complete"]),
    http.get("/api/tasks", () => HttpResponse.json(BOARD)),
  );
});

describe("worker tablet duty cards (frontend-01, independent round 1)", () => {
  it("shows the kidding duties' husbandry checks in Telugu farm words", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderBoard();

    const watch = await cardText(31);
    expect(watch).toContain("పొదుగు నిండిందా");
    expect(watch).toContain("తోక మొదలు");
    expect(watch).not.toContain("జొన్న");

    const damCheck = await cardText(32);
    expect(damCheck).toContain("మాయ పడిందా");
    expect(damCheck).toContain("పొదుగు వాపు");
    expect(damCheck).not.toMatch(/జొన్న|ప్లాసెంటా/);

    const stall = await cardText(33);
    expect(stall).toContain("మురికైన గడ్డి పరుపు తీసేయండి");
    expect(stall).toContain("పొడి గడ్డి పరుపు వేయండి");
    expect(stall).not.toContain("గడ్డపార");

    const kit = await cardText(34);
    expect(kit).toContain("జున్ను పాలు");
    expect(kit).toContain("బరువు తూచే జోలె");
    expect(kit).not.toContain("బరువు వేలు");

    expect(await cardText(35)).toBe(`${TAG} ను ప్రసూతి ${TE_PEN.to} మార్చండి (సుమారు 2 వారాల్లో ప్రసవం)`);
    expect(await cardText(36)).toBe(`${TAG} పిల్లలకు పాలు మాన్పించండి; తల్లి మేక → విశ్రాంతి`);

    // None of the cards falls back to the backend's English title.
    for (const english of Object.values(EN_TITLES)) {
      expect(screen.queryByText(english)).not.toBeInTheDocument();
    }
  });

  it("shows the routine and quarantine instructions in Telugu a worker can act on", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderBoard();

    const morning = await cardText(37);
    expect(morning).toContain("దాణా తొట్లు ఊడ్చండి");
    expect(morning).not.toContain("దుబ్బులు");

    expect(await cardText(38)).toBe(
      `షెడ్ క్రిమిసంహారక రౌండ్ — క్రిమిసంహారక మందు + సున్నం; ప్రసూతి ${TE_PEN.onMany} ప్రత్యేక శ్రద్ధ`,
    );

    const rest = await cardText(39);
    expect(rest).toContain("మేత ప్రణాళికలో చూపినదే పెట్టండి");
    expect(rest).not.toContain("దృఢమేత");

    const inspection = await cardText(40);
    expect(inspection).toContain("క్వారంటైన్ మేకల పనులు మిగతా అన్ని మేకల తర్వాత చివర్లో చేయండి");
    expect(inspection).not.toContain("చివరగా నడపండి");

    const counts = await cardText(41);
    expect(counts).toContain("పురుగుల గుడ్ల లెక్క");
    expect(counts).not.toContain("FECAL_EXAM");

    const ppr = await cardText(42);
    expect(ppr).toContain("చర్మం కింద");
    expect(ppr).not.toMatch(/\bSC\b/);

    // frontend-04: batch duties lead with their batch label.
    // animals-01-fu re-baseline: the release takes the pen word (దొడ్డికి).
    expect(await cardText(43)).toBe(
      "[బ్యాచ్ #9] రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ఫౌండేషన్ దొడ్డికి విడుదల",
    );

    for (const id of [31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43]) {
      expect(await cardText(id), String(id)).not.toMatch(RAW_CODE);
    }
  });

  it("names pens by their labels in English, never the wire codes", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    renderBoard();

    expect(await cardText(35)).toBe(`Move ${TAG} to Delivery (kidding in ~2 weeks)`);
    expect(await cardText(36)).toBe(`Wean kids of ${TAG}; doe → Resting`);
    // frontend-04: batch duties lead with their batch label, the same prefix
    // the backend's own English titles carry.
    // animals-fu-01 (rider 5): one English pattern for the release keys.
    expect(await cardText(43)).toBe(
      "[Batch #9] Day 45: 10% zinc sulfate footbath → release to the Foundation pen",
    );
    expect(await cardText(41)).toBe(`[Batch #9] ${EN_TITLES.counts}`);
    // The untouched English duties still read exactly as before.
    expect(await cardText(38)).toBe(EN_TITLES.shed);
    expect(await cardText(39)).toBe(`[Batch #9] ${EN_TITLES.rest}`);
    // quarantine-v2: the arrival check shows its whole instruction, which the
    // backend's 200-character title shortens.
    expect(await cardText(40)).toContain("[Batch #9] Day 1: once they have drunk and rested in shade");
    expect(await cardText(40)).toContain("handle quarantine animals LAST");
    expect(await cardText(42)).toBe(`[Batch #9] ${EN_TITLES.ppr}`);
    expect(await cardText(33)).toBe(EN_TITLES.stall);
    expect(await cardText(32)).toBe(EN_TITLES.damCheck);
    for (const id of [31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43]) {
      expect(await cardText(id), String(id)).not.toMatch(RAW_CODE);
    }
  });
});
