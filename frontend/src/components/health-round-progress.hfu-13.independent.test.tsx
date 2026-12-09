/**
 * hfu-13 independent verification: the round panel's batch-quarantine note
 * and add warning say what the release really does.
 *
 * Written by the cluster's independent tester from the spec. It checks:
 * - which note each round status shows (open, closed, later), whatever an
 *   older or newer server says about quarantine_joins_on_release: only a
 *   PENDING round says the release takes the batch, only a DONE or VERIFIED
 *   round promises a catch-up, and a SKIPPED round (never a catch-up source)
 *   says a later round lists them;
 * - the rewritten open note and add warning in full, in English and in
 *   Telugu, singular and plural (the te strings await the owner's
 *   native-speaker review);
 * - that the closed and later notes and the "later" add warning are
 *   unchanged, and that a closed round offers no add control at all.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut } from "@/api/generated/models";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const ccppRound: HealthRoundOut = {
  task_id: 91,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2027-01-01T00:30:00Z",
  required_components: ["CCPP"],
  total_targets: 1,
  excluded_targets: 0,
  covered_targets: 0,
  remaining_units: 1,
  available_additions: 0,
  quarantine_animals: 20,
  quarantine_joins_on_release: true,
  young_stock_animals: 0,
  young_stock_gap_components: [],
  young_stock_min_age_months: null,
  limit: 50,
  offset: 0,
  targets: [
    {
      animal_id: 4,
      animal_tag: "HERD-1",
      animal_status: "ACTIVE",
      current_bucket: "FOUNDATION",
      covered_components: [],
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

// The spec's copy, verbatim (hfu-13 STRINGS).
const OPEN_EN =
  "20 animals in purchase-batch quarantine are not on this list: their batch's 45-day schedule vaccinates them. "
  + "If this round is still open when the batch is released, those old enough join it automatically and their "
  + "quarantine doses are counted; if it has closed by then, the release puts a catch-up round on the duty board "
  + "for any CCPP or HS this round gave. Do not add them before release.";
const OPEN_TE =
  "కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉన్న 20 మేకలు ఈ లిస్టులో లేవు: వాటికి బ్యాచ్ 45 రోజుల షెడ్యూల్ ప్రకారం టీకాలు వేస్తారు. "
  + "బ్యాచ్ విడుదలయ్యే నాటికి ఈ రౌండ్ ఇంకా తెరిచి ఉంటే, వయసు సరిపోయిన మేకలు ఇందులో ఆటోమేటిక్‌గా చేరతాయి, "
  + "క్వారంటైన్ మోతాదులు లెక్కలోకి వస్తాయి; అప్పటికే రౌండ్ ముగిసి ఉంటే, ఈ రౌండ్ వేసిన CCPP లేదా HS కోసం విడుదల రోజున "
  + "ఒక క్యాచ్-అప్ రౌండ్ పనుల బోర్డులో వస్తుంది. విడుదలకు ముందు వాటిని చేర్చకండి.";
const OPEN_ONE_EN =
  "1 animal in purchase-batch quarantine is not on this list: its batch's 45-day schedule vaccinates it. "
  + "If this round is still open when the batch is released, it joins automatically if old enough and its "
  + "quarantine doses are counted; if it has closed by then, the release puts a catch-up round on the duty board "
  + "for any CCPP or HS this round gave. Do not add it before release.";
const OPEN_ONE_TE =
  "కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉన్న 1 మేక ఈ లిస్టులో లేదు: దానికి బ్యాచ్ 45 రోజుల షెడ్యూల్ ప్రకారం టీకాలు వేస్తారు. "
  + "బ్యాచ్ విడుదలయ్యే నాటికి ఈ రౌండ్ ఇంకా తెరిచి ఉంటే, వయసు సరిపోతే అది ఇందులో ఆటోమేటిక్‌గా చేరుతుంది, "
  + "క్వారంటైన్ మోతాదులు లెక్కలోకి వస్తాయి; అప్పటికే రౌండ్ ముగిసి ఉంటే, ఈ రౌండ్ వేసిన CCPP లేదా HS కోసం విడుదల రోజున "
  + "ఒక క్యాచ్-అప్ రౌండ్ పనుల బోర్డులో వస్తుంది. విడుదలకు ముందు దాన్ని చేర్చకండి.";
const ADD_EN =
  "B7-0002 is in purchase-batch quarantine. Its batch schedule gives deworming, PPR, ET + Tetanus, Goat Pox and FMD. "
  + "If this round is still open when the batch is released, it joins by itself if its age allows; if the round "
  + "closes first, a catch-up round asks for any CCPP or HS it gave. Add it now only if the vet orders a vaccine "
  + "its schedule does not give.";
// te-fu-02: the schedule's list uses the glossary's deworming word and the
// duty titles' programme names (చిటుకు రోగం (ET), గాలికుంటు (FMD)).
const ADD_TE =
  "B7-0002 కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉంది. దాని బ్యాచ్ షెడ్యూల్‌లో నులిపురుగుల మందు, PPR, చిటుకు రోగం (ET) + ధనుర్వాతం, "
  + "మేకల మశూచి (గోట్ పాక్స్), గాలికుంటు (FMD) వేస్తారు. బ్యాచ్ విడుదలయ్యే నాటికి ఈ రౌండ్ ఇంకా తెరిచి ఉంటే, వయసు సరిపోతే ఇది "
  + "ఇందులో తనంతట తానే చేరుతుంది; రౌండ్ ముందే ముగిస్తే, ఈ రౌండ్ వేసిన CCPP లేదా HS ను ఒక క్యాచ్-అప్ రౌండ్ అడుగుతుంది. "
  + "షెడ్యూల్‌లో లేని టీకాను పశువైద్యుడు చెబితేనే ఇప్పుడు చేర్చండి.";
// health-fu-01: the closed-round notes say the catch-up lists only those old
// enough (past the source round's age gate: a kid below it is on no catch-up).
const CLOSED_EN = {
  "health.round.quarantineNoteClosed":
    "{count} animals in purchase-batch quarantine were not on this list: their batch's schedule vaccinates them. "
    + "If this round gave a vaccine their schedule does not give (CCPP, HS), their release puts a catch-up round on "
    + "the duty board for those old enough.",
  "health.round.quarantineNoteClosedOne":
    "{count} animal in purchase-batch quarantine was not on this list: its batch's schedule vaccinates it. "
    + "If this round gave a vaccine its schedule does not give (CCPP, HS), its release puts a catch-up round on the "
    + "duty board if it is old enough.",
} as const;
const CLOSED_TE = {
  "health.round.quarantineNoteClosed":
    "కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉన్న {count} మేకలు ఈ లిస్టులో లేవు: వాటికి బ్యాచ్ షెడ్యూల్ ప్రకారం టీకాలు వేస్తారు. "
    + "షెడ్యూల్‌లో లేని టీకా (CCPP, HS) ఈ రౌండ్‌లో వేసి ఉంటే, అవి విడుదలైనప్పుడు, వయసు సరిపోయిన వాటికి ఒక క్యాచ్-అప్ "
    + "రౌండ్ పనుల బోర్డులో వస్తుంది.",
  "health.round.quarantineNoteClosedOne":
    "కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉన్న {count} మేక ఈ లిస్టులో లేదు: దానికి బ్యాచ్ షెడ్యూల్ ప్రకారం టీకాలు వేస్తారు. "
    + "షెడ్యూల్‌లో లేని టీకా (CCPP, HS) ఈ రౌండ్‌లో వేసి ఉంటే, అది విడుదలైనప్పుడు, వయసు సరిపోతే, దానికి ఒక క్యాచ్-అప్ "
    + "రౌండ్ పనుల బోర్డులో వస్తుంది.",
} as const;
// hfu-13 leaves these as they were (with its rule they become accurate).
const UNCHANGED_EN = {
  "health.round.quarantineNoteLater":
    "{count} animals in purchase-batch quarantine are not on this list: their batch's 45-day schedule vaccinates "
    + "them, and after release a later round lists them when a dose is due.",
  "health.round.quarantineNoteLaterOne":
    "{count} animal in purchase-batch quarantine is not on this list: its batch's 45-day schedule vaccinates it, "
    + "and after release a later round lists it when a dose is due.",
  "health.round.quarantineAddWarningLater":
    "{tag} is in purchase-batch quarantine. Its batch schedule gives deworming, PPR, ET + Tetanus, Goat Pox and FMD, "
    + "and after release a later round lists it when a dose is due. Add it now only if the vet orders a vaccine its "
    + "schedule does not give.",
} as const;

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}

function renderPanel(body: HealthRoundOut, language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(http.get("/api/health/rounds/91", () => HttpResponse.json(body)));
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={91} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

describe("which quarantine note each round status shows (hfu-13)", () => {
  it.each([
    ["PENDING", true, "open", "health.round.quarantineNote"],
    ["DONE", true, "closed", "health.round.quarantineNoteClosed"],
    ["VERIFIED", true, "closed", "health.round.quarantineNoteClosed"],
    // The server now says false for a SKIPPED round ...
    ["SKIPPED", false, "later", "health.round.quarantineNoteLater"],
    // ... and an older one that still says true never makes it promise a catch-up.
    ["SKIPPED", true, "later", "health.round.quarantineNoteLater"],
    ["DONE", false, "later", "health.round.quarantineNoteLater"],
    ["PENDING", false, "later", "health.round.quarantineNoteLater"],
  ] as const)("%s with joins=%s shows the %s note", async (status, joins, kind, key) => {
    renderPanel({ ...ccppRound, task_status: status, quarantine_joins_on_release: joins });
    const note = await screen.findByTestId("round-quarantine-note");
    expect(note).toHaveAttribute("data-note", kind);
    expect(note).toHaveTextContent(fill(en[key], { count: 20 }));
    const text = note.textContent ?? "";
    if (kind !== "open") {
      // Only an open round can still take the batch on release.
      expect(text).not.toMatch(/automatically|by itself|still open/i);
    }
    if (kind === "later") expect(text).not.toContain("catch-up");
  });

  it("gives the open round's note in full in English, the singular too", async () => {
    const { unmount } = renderPanel(ccppRound);
    expect(await screen.findByTestId("round-quarantine-note")).toHaveTextContent(OPEN_EN);
    expect(fill(en["health.round.quarantineNote"], { count: 20 })).toBe(OPEN_EN);
    unmount();
    renderPanel({ ...ccppRound, quarantine_animals: 1 });
    const one = await screen.findByTestId("round-quarantine-note");
    expect(one).toHaveTextContent(OPEN_ONE_EN);
    expect(fill(en["health.round.quarantineNoteOne"], { count: 1 })).toBe(OPEN_ONE_EN);
    // Never the old unconditional promise.
    expect(one.textContent ?? "").not.toContain("When the batch is released it joins this round automatically");
  });

  it("gives the open round's note in full in Telugu, with no English left in it", async () => {
    const { unmount } = renderPanel(ccppRound, "te");
    const note = await screen.findByTestId("round-quarantine-note");
    await waitFor(() => expect(note).toHaveTextContent(OPEN_TE));
    expect(note.textContent ?? "").not.toMatch(/purchase|released|catch-up round/);
    unmount();
    renderPanel({ ...ccppRound, quarantine_animals: 1 }, "te");
    const one = await screen.findByTestId("round-quarantine-note");
    await waitFor(() => expect(one).toHaveTextContent(OPEN_ONE_TE));
    expect(te["health.round.quarantineNote"]).toBe(OPEN_TE.replace("20 మేకలు", "{count} మేకలు"));
  });

  it("tells the crew in Telugu that a SKIPPED round leaves the batch to a later round", async () => {
    renderPanel({ ...ccppRound, task_status: "SKIPPED", quarantine_joins_on_release: false, quarantine_animals: 1 },
      "te");
    const note = await screen.findByTestId("round-quarantine-note");
    await waitFor(() =>
      expect(note).toHaveTextContent(fill(te["health.round.quarantineNoteLaterOne"] ?? "", { count: 1 })));
    expect(note).toHaveAttribute("data-note", "later");
    expect(note.textContent ?? "").not.toContain("క్యాచ్-అప్");
  });

  it("keeps the later copy the spec leaves unchanged", () => {
    for (const [key, value] of Object.entries(UNCHANGED_EN)) {
      expect(en[key as keyof typeof UNCHANGED_EN]).toBe(value);
    }
  });

  it("promises a closed round's catch-up only for those old enough, in both languages (health-fu-01)", async () => {
    for (const [key, value] of Object.entries(CLOSED_EN)) {
      expect(en[key as keyof typeof CLOSED_EN]).toBe(value);
    }
    for (const [key, value] of Object.entries(CLOSED_TE)) {
      expect(te[key as keyof typeof CLOSED_TE]).toBe(value);
    }
    const { unmount } = renderPanel({ ...ccppRound, task_status: "DONE" });
    const note = await screen.findByTestId("round-quarantine-note");
    expect(note).toHaveAttribute("data-note", "closed");
    expect(note).toHaveTextContent(fill(CLOSED_EN["health.round.quarantineNoteClosed"], { count: 20 }));
    unmount();
    renderPanel({ ...ccppRound, task_status: "VERIFIED", quarantine_animals: 1 }, "te");
    const one = await screen.findByTestId("round-quarantine-note");
    await waitFor(() =>
      expect(one).toHaveTextContent(fill(CLOSED_TE["health.round.quarantineNoteClosedOne"], { count: 1 })));
    expect(one.textContent ?? "").toContain("వయసు సరిపోతే");
  });
});

describe("the quarantine add warning (hfu-13)", () => {
  const animals = [
    { id: 32, tag_number: "B7-0002", name: null, current_bucket: "QUARANTINE", movement_restricted: false,
      restriction_version: 0, in_batch_quarantine: true },
  ];

  function withAnimals(body: HealthRoundOut) {
    server.use(
      http.get("/api/health/rounds/91", () => HttpResponse.json(body)),
      http.get("/api/health/animals", () => HttpResponse.json({ animals, total: 1, limit: 50, offset: 0 })),
    );
  }

  async function pickBatchAnimal(user: ReturnType<typeof userEvent.setup>, label: string) {
    await user.click(screen.getByRole("button", { name: label }));
    await user.click(await screen.findByRole("option", { name: /B7-0002/ }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  }

  it("says in English that it joins only while the round is open and its age allows", async () => {
    withAnimals(ccppRound);
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <HealthRoundProgress taskId={91} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
      </LanguageProvider>,
    );
    await screen.findByText("HERD-1");
    await pickBatchAnimal(user, "Animal to add");
    const warning = await screen.findByTestId("round-quarantine-add-warning");
    expect(warning).toHaveTextContent(ADD_EN);
    expect(warning.textContent ?? "").not.toContain("it joins this round by itself when the batch is released");
    expect(screen.getByTestId("round-add")).toBeDisabled();
  });

  it("says the same in Telugu", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    withAnimals(ccppRound);
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <HealthRoundProgress taskId={91} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
      </LanguageProvider>,
    );
    await screen.findByText("HERD-1");
    await pickBatchAnimal(user, "చేర్చాల్సిన మేక");
    const warning = await screen.findByTestId("round-quarantine-add-warning");
    await waitFor(() => expect(warning).toHaveTextContent(ADD_TE));
    expect(warning.textContent ?? "").not.toMatch(/quarantine|released|catch-up/);
  });

  it.each(["DONE", "VERIFIED", "SKIPPED"] as const)("offers no add control on a %s round", async (status) => {
    renderPanel({ ...ccppRound, task_status: status });
    await screen.findByTestId("round-quarantine-note");
    await screen.findByText("HERD-1");
    expect(screen.queryByRole("button", { name: "Animal to add" })).not.toBeInTheDocument();
    expect(screen.queryByTestId("round-quarantine-add-warning")).not.toBeInTheDocument();
  });
});
