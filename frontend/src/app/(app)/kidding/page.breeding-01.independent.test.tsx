/**
 * breeding-01 (independent): the kidding dialog of a pregnancy recorded from
 * an off-farm or unrecorded service. Its service date is an estimate, so the
 * kidding window is anchored on the confirmation day (record_kidding on the
 * server): from the confirmation to 200 days after it, never past today.
 *
 * These cases aim at what the implementer's own test leaves open: a
 * confirmation so old that its window closed before today (the ceiling is the
 * confirmation + 200 days, and the form must open on a date it accepts), the
 * ceiling's error message, and the window hint in Telugu.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  BreedingRecordOut,
  KiddingListOut,
  KiddingRecordOut,
} from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { chooseKiddingAnswers } from "@/test/explicit-choices";

import KiddingPage from "./page";

// Round 4 opens a deep-linked pregnancy (?breeding_id=); every other case
// runs with no query string.
const { navState } = vi.hoisted(() => ({ navState: { search: "" } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/kidding",
  useSearchParams: () => new URLSearchParams(navState.search),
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
const daysFromToday = (delta: number) => addDays(TODAY, delta);

/** Bought in kid and confirmed on arrival 210 days ago: her window closed 10
 * days ago (confirmation + 200), and the seller's estimate put the service a
 * month before that. */
const CONFIRMED_ON = daysFromToday(-210);
const CEILING = addDays(CONFIRMED_ON, 200);

const ESTIMATED: BreedingRecordOut = {
  id: 31,
  doe_id: 40,
  buck_id: null,
  semen_sire_name: null,
  breeding_date: daysFromToday(-240),
  method: "NATURAL",
  heat_cycle_number: 1,
  ultrasound_date: CONFIRMED_ON,
  ultrasound_result_date: CONFIRMED_ON,
  ultrasound_done: true,
  pregnant: true,
  kid_count_detected: 1,
  expected_kidding_date: daysFromToday(-90),
  outcome: "CONFIRMED_PREGNANT",
  loss_date: null,
  loss_cause: null,
  loss_notes: null,
  loss_recorded_by_id: null,
  loss_recorded_at: null,
  created_at: "2026-01-01T00:00:00Z",
  has_kidding: false,
  doe_tag: "SHANDY-7",
  buck_tag: null,
  service_origin: "EXTERNAL",
  service_date_estimated: true,
  external_sire_note: "Seller's brown buck",
  external_sire_breed: null,
};

const CREATED: KiddingRecordOut = {
  id: 99,
  doe_id: 40,
  date: CEILING,
  breeding_record_id: 31,
  ease: "NORMAL",
  parity: null,
  placenta_passed: null,
  mastitis_suspected: false,
  notes: null,
  created_at: "2026-01-01T00:00:00Z",
  kids: [],
  doe_tag: "SHANDY-7",
};

describe("KiddingPage — an estimated-date pregnancy (breeding-01, independent)", () => {
  let posted: Record<string, unknown>[];

  beforeEach(() => {
    posted = [];
    const payload: KiddingListOut = {
      records: [],
      upcoming: [ESTIMATED],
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
    server.use(
      http.get("/api/kidding", () => HttpResponse.json(payload)),
      http.get("/api/kidding/pregnancies/:recordId", () => HttpResponse.json(ESTIMATED)),
      http.post("/api/kidding", async ({ request }) => {
        posted.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json(CREATED, { status: 201 });
      }),
    );
  });

  afterEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  async function openDialog(recordLabel: string, upcomingTitle: string) {
    const user = userEvent.setup();
    await screen.findByText(upcomingTitle);
    const upcomingCard = screen.getByText(upcomingTitle).closest("[data-slot='card']");
    expect(upcomingCard).not.toBeNull();
    const table = (upcomingCard as HTMLElement).querySelector('[class~="md:block"] table');
    expect(table).not.toBeNull();
    await user.click(within(table as HTMLElement).getByRole("button", { name: recordLabel }));
    return { user, dialog: await screen.findByRole("dialog") };
  }

  it("caps the window at the confirmation + 200 days and opens on a date it accepts", async () => {
    renderWithProviders(<KiddingPage />);
    const { user, dialog } = await openDialog("Record kidding", "Upcoming (next 30 days)");
    // breeding-04: the ease and each kid's sex and status are answered.
    await chooseKiddingAnswers(user, dialog);

    const date = within(dialog).getByLabelText(/kidding date/i);
    expect(date).toHaveAttribute("min", CONFIRMED_ON);
    expect(date).toHaveAttribute("max", CEILING);
    // The form must not open on today, which this record refuses.
    expect(date).toHaveValue(CEILING);
    expect(within(dialog).getByTestId("kidding-estimated-window")).toHaveTextContent(
      `from her pregnancy confirmation (${formatDate(CONFIRMED_ON)}) up to ${formatDate(CEILING)}`,
    );

    // A day past the ceiling is refused on the form, never posted.
    fireEvent.change(date, { target: { value: addDays(CEILING, 1) } });
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    expect(
      await within(dialog).findByText(new RegExp(`cannot be after ${formatDate(CEILING)}`)),
    ).toBeInTheDocument();
    expect(posted).toEqual([]);

    // The ceiling itself is accepted and posted as typed.
    fireEvent.change(date, { target: { value: CEILING } });
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ breeding_record_id: 31, date: CEILING });
  });

  it("explains the confirmation-anchored window in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <KiddingPage />
      </LanguageProvider>,
    );
    const parturition = translate("te", "kidding.noun.parturition");
    const { dialog } = await openDialog(
      translate("te", "kidding.record", { parturition }),
      translate("te", "kidding.upcoming.title"),
    );
    const hint = within(dialog).getByTestId("kidding-estimated-window");
    expect(hint).toHaveTextContent(
      translate("te", "kidding.dialog.estimatedWindow", {
        from: formatDate(CONFIRMED_ON, "te"),
        to: formatDate(CEILING, "te"),
      }),
    );
    expect(hint).not.toHaveTextContent("estimate");
    expect(hint.textContent).not.toBe(
      translate("en", "kidding.dialog.estimatedWindow", {
        from: formatDate(CONFIRMED_ON),
        to: formatDate(CEILING),
      }),
    );
  });
});

// ---------------------------------------------------------------------------
// Round 4: the outcome note says where the kids really go, and links the
// sire only when a herd buck is recorded (record_kidding gives the kids
// sire_id = the record's buck_id; a doe waiting for her batch's release kids
// in QUARANTINE and her kids stay there with her until that release).
// ---------------------------------------------------------------------------
describe("KiddingPage — where the kids go and who is linked (breeding-01 round 4)", () => {
  const NOTE_QUARANTINE_EN =
    "The dam is in quarantine, so they stay with her in the QUARANTINE bucket until her " +
    "batch's quarantine release moves them with her to the RECOVERY bucket. Do not move them " +
    "out before that.";
  const RECOVERY_PEN_EN = "raised alongside the dam in the RECOVERY bucket";
  const RECOVERY_PEN_TE = "కోలుకునే దశ దొడ్డిలో తల్లితో పాటు పెరుగుతాయి";

  /** A doe bought in kid, confirmed on arrival 20 days ago. */
  const bought = (overrides: Partial<BreedingRecordOut>): BreedingRecordOut => ({
    ...ESTIMATED,
    id: 61,
    doe_id: 70,
    doe_tag: "SHANDY-12",
    breeding_date: daysFromToday(-140),
    ultrasound_date: daysFromToday(-20),
    ultrasound_result_date: daysFromToday(-20),
    expected_kidding_date: daysFromToday(10),
    doe_current_bucket: "QUARANTINE",
    ...overrides,
  });

  function serve(lists: { upcoming?: BreedingRecordOut[]; overdue?: BreedingRecordOut[] }) {
    const upcoming = lists.upcoming ?? [];
    const overdue = lists.overdue ?? [];
    const payload: KiddingListOut = {
      records: [],
      upcoming,
      upcoming_total: upcoming.length,
      upcoming_limit: 25,
      upcoming_offset: 0,
      overdue,
      overdue_total: overdue.length,
      overdue_limit: 25,
      overdue_offset: 0,
      total: 0,
      limit: 50,
      offset: 0,
    };
    server.use(http.get("/api/kidding", () => HttpResponse.json(payload)));
  }

  afterEach(() => {
    navState.search = "";
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  async function openFromCard(cardTitle: string | RegExp, recordLabel = "Record kidding") {
    const user = userEvent.setup();
    const title = await screen.findByText(cardTitle);
    const cardEl = title.closest("[data-slot='card']");
    expect(cardEl).not.toBeNull();
    const table = (cardEl as HTMLElement).querySelector('[class~="md:block"] table');
    expect(table).not.toBeNull();
    await user.click(within(table as HTMLElement).getByRole("button", { name: recordLabel }));
    const dialog = await screen.findByRole("dialog");
    return within(dialog).getByTestId("kidding-outcome-note");
  }

  it("keeps an overdue quarantined dam's kids in quarantine and links only the dam", async () => {
    // Her expected date has passed while she still waits for the release:
    // the overdue queue opens the same dialog and must say the same thing.
    serve({ overdue: [bought({ expected_kidding_date: daysFromToday(-3) })] });
    renderWithProviders(<KiddingPage />);
    const note = await openFromCard(/Overdue/);
    expect(note).toHaveAttribute("data-quarantine", "true");
    expect(note).toHaveTextContent(NOTE_QUARANTINE_EN);
    expect(note).toHaveTextContent("dam linked; no herd buck is recorded as sire");
    expect(note).not.toHaveTextContent(RECOVERY_PEN_EN);
    expect(note).not.toHaveTextContent("dam/sire linked");
    expect(note.textContent).not.toMatch(/[{}]/);
  });

  it("gives the quarantine note on a deep link to a pregnancy outside the paged queues", async () => {
    // The duty's deep link fetches the record by id when it is not on the
    // page; that payload carries the doe's pen too.
    navState.search = "breeding_id=61";
    serve({});
    server.use(
      http.get("/api/kidding/pregnancies/:recordId", () => HttpResponse.json(bought({}))),
    );
    renderWithProviders(<KiddingPage />);
    const dialog = await screen.findByRole("dialog");
    const note = within(dialog).getByTestId("kidding-outcome-note");
    expect(note).toHaveAttribute("data-quarantine", "true");
    expect(note).toHaveTextContent(NOTE_QUARANTINE_EN);
    expect(note).not.toHaveTextContent(RECOVERY_PEN_EN);
  });

  it("links dam and sire in quarantine when the owner named the herd buck", async () => {
    serve({
      upcoming: [
        bought({
          buck_id: 5,
          buck_tag: "HERD-BUCK",
          service_origin: "HERD",
          external_sire_note: null,
        }),
      ],
    });
    renderWithProviders(<KiddingPage />);
    const note = await openFromCard("Upcoming (next 30 days)");
    expect(note).toHaveTextContent(NOTE_QUARANTINE_EN);
    expect(note).toHaveTextContent("(source BORN, dam/sire linked)");
    expect(note).not.toHaveTextContent("no herd buck is recorded as sire");
  });

  it("links only the dam for an AI service whose straw names no herd buck", async () => {
    serve({
      upcoming: [
        bought({
          method: "AI",
          buck_id: null,
          buck_tag: null,
          semen_sire_name: "Straw OSM-17",
          service_origin: "HERD",
          service_date_estimated: false,
          external_sire_note: null,
          doe_current_bucket: "DELIVERY",
        }),
      ],
    });
    renderWithProviders(<KiddingPage />);
    const note = await openFromCard("Upcoming (next 30 days)");
    expect(note).not.toHaveAttribute("data-quarantine");
    expect(note).toHaveTextContent(
      "(source BORN, dam linked; no herd buck is recorded as sire, raised alongside the dam in " +
        "the RECOVERY bucket)",
    );
    expect(note).not.toHaveTextContent("dam/sire linked");
  });

  it("falls back to the recovery note for a record that does not say where the doe is", async () => {
    // An older cached payload (the field is optional on the wire) must still
    // render a complete note, never a quarantine claim it cannot know.
    const legacy: BreedingRecordOut = bought({ buck_id: 5, buck_tag: "B-5" });
    delete legacy.doe_current_bucket;
    serve({ upcoming: [legacy] });
    renderWithProviders(<KiddingPage />);
    const note = await openFromCard("Upcoming (next 30 days)");
    expect(note).not.toHaveAttribute("data-quarantine");
    expect(note).toHaveTextContent(`(source BORN, dam/sire linked, ${RECOVERY_PEN_EN})`);
    expect(note.textContent).not.toMatch(/[{}]/);
  });

  it("says in Telugu that an off-farm buck's kids get no sire, outside quarantine", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    serve({ upcoming: [bought({ doe_current_bucket: "DELIVERY" })] });
    renderWithProviders(
      <LanguageProvider>
        <KiddingPage />
      </LanguageProvider>,
    );
    const parturition = translate("te", "kidding.noun.parturition");
    const note = await openFromCard(
      translate("te", "kidding.upcoming.title"),
      translate("te", "kidding.record", { parturition }),
    );
    expect(note).toHaveTextContent(
      translate("te", "kidding.dialog.outcomeNoteWithDam", {
        youngPlural: translate("te", "kidding.noun.youngPlural"),
        parturition,
        days: 60,
        parents: translate("te", "kidding.dialog.parentsDamOnly"),
      }),
    );
    expect(note).not.toHaveTextContent(translate("te", "kidding.dialog.parentsDamSire"));
    expect(note.textContent).not.toMatch(/[{}]/);
    // No English fragment leaks into the crew's Telugu note.
    expect(note).not.toHaveTextContent("dam linked");
  });

  it("names the herd buck as sire in Telugu inside the quarantine note", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    serve({
      upcoming: [bought({ buck_id: 5, buck_tag: "HERD-BUCK", service_origin: "HERD" })],
    });
    renderWithProviders(
      <LanguageProvider>
        <KiddingPage />
      </LanguageProvider>,
    );
    const parturition = translate("te", "kidding.noun.parturition");
    const note = await openFromCard(
      translate("te", "kidding.upcoming.title"),
      translate("te", "kidding.record", { parturition }),
    );
    expect(note).toHaveTextContent(
      translate("te", "kidding.dialog.outcomeNoteQuarantine", {
        youngPlural: translate("te", "kidding.noun.youngPlural"),
        parturition,
        days: 60,
        parents: translate("te", "kidding.dialog.parentsDamSire"),
      }),
    );
    expect(note).not.toHaveTextContent(translate("te", "kidding.dialog.parentsDamOnly"));
    expect(note).not.toHaveTextContent(RECOVERY_PEN_TE);
    expect(note.textContent).not.toMatch(/[{}]/);
  });
});
