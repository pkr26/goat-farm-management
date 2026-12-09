/**
 * breeding-fu-02: the kidding dialog of a pregnancy recorded from an
 * estimated service date (breeding-01) gives its real window.
 *
 * Its kidding can be dated from the confirmation up to 200 days after it, and
 * never after today. The window hint used to give the confirmation + 200 days
 * even when that is months ahead (a date the form refuses), and a refused date
 * read "gestation over 200 days", which counts from the estimated service the
 * window is not anchored on.
 */

import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut, KiddingListOut } from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { chooseKiddingAnswers } from "@/test/explicit-choices";

import KiddingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/kidding",
  useSearchParams: () => new URLSearchParams(),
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

function estimatedRecord(confirmedOn: string): BreedingRecordOut {
  return {
    id: 31,
    doe_id: 40,
    buck_id: null,
    semen_sire_name: null,
    breeding_date: addDays(confirmedOn, -100),
    method: "NATURAL",
    heat_cycle_number: 1,
    ultrasound_date: confirmedOn,
    ultrasound_result_date: confirmedOn,
    ultrasound_done: true,
    pregnant: true,
    kid_count_detected: 1,
    expected_kidding_date: addDays(confirmedOn, 50),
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
    external_sire_note: null,
    external_sire_breed: null,
  };
}

describe("KiddingPage — an estimated-date pregnancy's window (breeding-fu-02)", () => {
  let posted: Record<string, unknown>[];
  let record: BreedingRecordOut;

  beforeEach(() => {
    posted = [];
    record = estimatedRecord(addDays(TODAY, -30));
    server.use(
      http.get("/api/kidding", () => {
        const payload: KiddingListOut = {
          records: [],
          upcoming: [record],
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
        return HttpResponse.json(payload);
      }),
      http.get("/api/kidding/pregnancies/:recordId", () => HttpResponse.json(record)),
      http.post("/api/kidding", async ({ request }) => {
        posted.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({}, { status: 500 });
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
    const table = (upcomingCard as HTMLElement).querySelector('[class~="md:block"] table');
    await user.click(within(table as HTMLElement).getByRole("button", { name: recordLabel }));
    return { user, dialog: await screen.findByRole("dialog") };
  }

  it("ends the window today for a pregnancy confirmed 30 days ago", async () => {
    renderWithProviders(<KiddingPage />);
    const { user, dialog } = await openDialog("Record kidding", "Upcoming (next 30 days)");
    await chooseKiddingAnswers(user, dialog);
    const confirmedOn = addDays(TODAY, -30);

    expect(within(dialog).getByTestId("kidding-estimated-window")).toHaveTextContent(
      `from her pregnancy confirmation (${formatDate(confirmedOn)}) up to ${formatDate(TODAY)}.`,
    );
    expect(within(dialog).getByTestId("kidding-estimated-window")).not.toHaveTextContent(
      formatDate(addDays(confirmedOn, 200)),
    );

    const date = within(dialog).getByLabelText(/kidding date/i);
    fireEvent.change(date, { target: { value: addDays(TODAY, 1) } });
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    expect(
      await within(dialog).findByText(
        `Kidding date cannot be after ${formatDate(TODAY)}: 200 days after the pregnancy was confirmed, or today.`,
      ),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(/gestation over/)).not.toBeInTheDocument();
    expect(posted).toEqual([]);
  });

  it("gives the estimated refusal at the confirmation + 200 days once that has passed", async () => {
    const confirmedOn = addDays(TODAY, -210);
    record = estimatedRecord(confirmedOn);
    const ceiling = addDays(confirmedOn, 200);
    renderWithProviders(<KiddingPage />);
    const { user, dialog } = await openDialog("Record kidding", "Upcoming (next 30 days)");
    await chooseKiddingAnswers(user, dialog);
    expect(within(dialog).getByTestId("kidding-estimated-window")).toHaveTextContent(
      `up to ${formatDate(ceiling)}.`,
    );
    fireEvent.change(within(dialog).getByLabelText(/kidding date/i), {
      target: { value: addDays(ceiling, 1) },
    });
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    expect(
      await within(dialog).findByText(
        `Kidding date cannot be after ${formatDate(ceiling)}: 200 days after the pregnancy was confirmed, or today.`,
      ),
    ).toBeInTheDocument();
    expect(posted).toEqual([]);
  });

  it("reads the window's end and the refusal in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <KiddingPage />
      </LanguageProvider>,
    );
    const parturition = translate("te", "kidding.noun.parturition");
    const { user, dialog } = await openDialog(
      translate("te", "kidding.record", { parturition }),
      translate("te", "kidding.upcoming.title"),
    );
    expect(within(dialog).getByTestId("kidding-estimated-window")).toHaveTextContent(
      translate("te", "kidding.dialog.estimatedWindow", {
        from: formatDate(addDays(TODAY, -30), "te"),
        to: formatDate(TODAY, "te"),
      }),
    );
    fireEvent.change(
      within(dialog).getByLabelText(
        translate("te", "kidding.dialog.dateLabel", {
          parturition: translate("te", "kidding.noun.parturitionCap"),
        }),
      ),
      { target: { value: addDays(TODAY, 1) } },
    );
    await user.click(
      within(dialog).getByRole("button", {
        name: translate("te", "kidding.dialog.submit", { parturition }),
      }),
    );
    expect(
      await within(dialog).findByText(
        `ఈత తేదీ ${formatDate(TODAY)} తర్వాత ఉండకూడదు: గర్భం నిర్ధారించిన 200 రోజులు, లేదా ఈ రోజు.`,
      ),
    ).toBeInTheDocument();
  });
});
