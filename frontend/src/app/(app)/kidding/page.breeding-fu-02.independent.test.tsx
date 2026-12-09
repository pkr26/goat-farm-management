/**
 * breeding-fu-02, independent checks (tester round 1): the kidding dialog's
 * window for an estimated-date pregnancy at its boundaries, and the ordinary
 * (observed-service) record left as it was.
 *
 * - Confirmed exactly 200 days ago: the window ends today, and today saves.
 * - A date before the confirmation keeps its own "cannot be before" refusal.
 * - A herd-recorded service (no estimate) keeps the gestation refusal
 *   ("gestation over 200 days") and the plain future-date refusal, and has
 *   no estimated-window hint.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut, KiddingListOut } from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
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

const BASE: BreedingRecordOut = {
  id: 31,
  doe_id: 40,
  buck_id: null,
  semen_sire_name: null,
  breeding_date: addDays(TODAY, -130),
  method: "NATURAL",
  heat_cycle_number: 1,
  ultrasound_date: addDays(TODAY, -90),
  ultrasound_result_date: addDays(TODAY, -90),
  ultrasound_done: true,
  pregnant: true,
  kid_count_detected: 1,
  expected_kidding_date: addDays(TODAY, 20),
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
};

function estimatedRecord(confirmedOn: string): BreedingRecordOut {
  return {
    ...BASE,
    breeding_date: addDays(confirmedOn, -100),
    ultrasound_date: confirmedOn,
    ultrasound_result_date: confirmedOn,
    expected_kidding_date: addDays(confirmedOn, 50),
    service_origin: "EXTERNAL",
    service_date_estimated: true,
    external_sire_note: null,
    external_sire_breed: null,
  };
}

function herdRecord(bredOn: string): BreedingRecordOut {
  return {
    ...BASE,
    id: 32,
    buck_id: 50,
    buck_tag: "B-9",
    breeding_date: bredOn,
    ultrasound_date: addDays(bredOn, 35),
    ultrasound_result_date: addDays(bredOn, 35),
    expected_kidding_date: addDays(bredOn, 150),
    service_origin: "HERD",
    service_date_estimated: false,
  };
}

describe("KiddingPage — breeding-fu-02 independent checks", () => {
  let posted: Record<string, unknown>[];
  let record: BreedingRecordOut;

  beforeEach(() => {
    posted = [];
    record = estimatedRecord(addDays(TODAY, -200));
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
        // The test only needs to see the request leave; the reply is a
        // refusal so the dialog stays put.
        return HttpResponse.json({ detail: "stop here" }, { status: 500 });
      }),
    );
  });

  afterEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  async function openDialog() {
    const user = userEvent.setup();
    const upcomingTitle = "Upcoming (next 30 days)";
    await screen.findByText(upcomingTitle);
    const upcomingCard = screen.getByText(upcomingTitle).closest("[data-slot='card']");
    const table = (upcomingCard as HTMLElement).querySelector('[class~="md:block"] table');
    await user.click(within(table as HTMLElement).getByRole("button", { name: "Record kidding" }));
    const dialog = await screen.findByRole("dialog");
    await chooseKiddingAnswers(user, dialog);
    return { user, dialog };
  }

  async function saveWithDate(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement, value: string) {
    fireEvent.change(within(dialog).getByLabelText(/kidding date/i), { target: { value } });
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
  }

  it("ends the window today for a pregnancy confirmed exactly 200 days ago, and today saves", async () => {
    renderWithProviders(<KiddingPage />);
    const { user, dialog } = await openDialog();
    const confirmedOn = addDays(TODAY, -200);
    expect(within(dialog).getByTestId("kidding-estimated-window")).toHaveTextContent(
      `from her pregnancy confirmation (${formatDate(confirmedOn)}) up to ${formatDate(TODAY)}.`,
    );
    const date = within(dialog).getByLabelText(/kidding date/i);
    expect(date).toHaveAttribute("min", confirmedOn);
    expect(date).toHaveAttribute("max", TODAY);

    await saveWithDate(user, dialog, TODAY);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ breeding_record_id: 31, date: TODAY });
    expect(within(dialog).queryByText(/cannot be after/)).not.toBeInTheDocument();
  });

  it("keeps the 'cannot be before' refusal for a date before the confirmation", async () => {
    const confirmedOn = addDays(TODAY, -30);
    record = estimatedRecord(confirmedOn);
    renderWithProviders(<KiddingPage />);
    const { user, dialog } = await openDialog();
    await saveWithDate(user, dialog, addDays(confirmedOn, -1));
    expect(
      await within(dialog).findByText(`Kidding date cannot be before ${formatDate(confirmedOn)}`),
    ).toBeInTheDocument();
    expect(posted).toEqual([]);
  });

  it("leaves a herd-recorded service's gestation refusal and hint as they were", async () => {
    const bredOn = addDays(TODAY, -215);
    record = herdRecord(bredOn);
    const ceiling = addDays(bredOn, 200);
    renderWithProviders(<KiddingPage />);
    const { user, dialog } = await openDialog();
    expect(within(dialog).queryByTestId("kidding-estimated-window")).not.toBeInTheDocument();
    expect(within(dialog).getByLabelText(/kidding date/i)).toHaveAttribute("max", ceiling);
    await saveWithDate(user, dialog, addDays(ceiling, 1));
    expect(
      await within(dialog).findByText(
        `Kidding date cannot be after ${formatDate(ceiling)} (gestation over 200 days)`,
      ),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(/after the pregnancy was confirmed/)).not.toBeInTheDocument();
    expect(posted).toEqual([]);
  });

  it("leaves a herd-recorded service's future-date refusal as it was", async () => {
    record = herdRecord(addDays(TODAY, -140));
    renderWithProviders(<KiddingPage />);
    const { user, dialog } = await openDialog();
    await saveWithDate(user, dialog, addDays(TODAY, 1));
    expect(await within(dialog).findByText("Date can't be in the future")).toBeInTheDocument();
    expect(within(dialog).queryByText(/after the pregnancy was confirmed/)).not.toBeInTheDocument();
    expect(posted).toEqual([]);
  });
});
