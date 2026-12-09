/**
 * breeding-05 (fe-livestock-5), independent tests.
 *
 * The Ultrasound result and Record loss dialogs default to, and cap their
 * date at, the earlier of the farm's today and the recorded service + 200
 * days (record_ultrasound_result(), mark_aborted() and the DB CHECKs refuse a
 * later date). These cases aim at what the implementer's suite leaves open:
 *
 * - the order of the loss date's checks past the ceiling (required, too
 *   early, after the ceiling);
 * - a pregnancy recorded from an estimated service date (breeding-01): since
 *   breeding-fu-01 its loss, like its kidding, counts from its confirmation
 *   (confirmation + 200), so these cases were re-baselined: a record
 *   confirmed on its estimate + 200 opens on today, the day its window ends
 *   is still inclusive, the day after gives the estimated-window hint, the
 *   switch across midnight, a record still inside its estimate's window, and
 *   the Telugu hint;
 * - the scan dialog past the ceiling: "Not sure" on the default, the error and
 *   the hint both describing the date, and a Pregnant answer on the
 *   pre-filled day-200 date;
 * - a ceiling across a leap day, checked against Python's date arithmetic.
 *
 * Every case pins the farm clock (Asia/Kolkata), so the dates never depend on
 * the day the suite runs.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { farmVocabulary } from "@/lib/farm-vocabulary";
import { addDays, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BreedingPage from "./page";

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/breeding",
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

const MAX = farmVocabulary.facts.gestationWindowDays.max;
/** Noon on 6 December 2026 at the farm (IST). */
const NOON = new Date("2026-12-06T06:30:00.000Z");
const TODAY = "2026-12-06";
/** 23:59:59 and 00:00:01 IST around the night of 6-7 December 2026. */
const BEFORE_MIDNIGHT = new Date("2026-12-06T18:29:59.000Z");
const AFTER_MIDNIGHT = new Date("2026-12-06T18:30:01.000Z");

function fill(template: string, vars: Record<string, string | number>): string {
  return template.replace(/\{(\w+)\}/g, (_, name: string) => String(vars[name]));
}

function record(bred: string, overrides: Partial<BreedingRecordOut> = {}): BreedingRecordOut {
  return {
    id: 5,
    doe_id: 50,
    buck_id: 60,
    semen_sire_name: null,
    breeding_date: bred,
    method: "NATURAL",
    heat_cycle_number: 1,
    ultrasound_date: addDays(bred, 32),
    ultrasound_result_date: null,
    ultrasound_done: false,
    pregnant: null,
    kid_count_detected: null,
    expected_kidding_date: null,
    outcome: "PENDING",
    loss_date: null,
    loss_cause: null,
    loss_notes: null,
    loss_recorded_by_id: null,
    loss_recorded_at: null,
    created_at: "2026-01-01T00:00:00Z",
    has_kidding: false,
    doe_tag: "G-050",
    buck_tag: "G-060",
    ...overrides,
  };
}

/** A herd service confirmed pregnant at its day-32 check. */
function confirmed(bred: string, overrides: Partial<BreedingRecordOut> = {}): BreedingRecordOut {
  return record(bred, {
    ultrasound_result_date: addDays(bred, 32),
    ultrasound_done: true,
    pregnant: true,
    kid_count_detected: 2,
    expected_kidding_date: addDays(bred, 150),
    outcome: "CONFIRMED_PREGNANT",
    ...overrides,
  });
}

/** A doe bought in kid (breeding-01): estimated service, confirmed on a day. */
function estimated(estimate: string, confirmedOn: string): BreedingRecordOut {
  return confirmed(estimate, {
    buck_id: null,
    buck_tag: null,
    ultrasound_date: confirmedOn,
    ultrasound_result_date: confirmedOn,
    service_origin: "EXTERNAL",
    service_date_estimated: true,
  });
}

let current: BreedingRecordOut;
let scanBodies: Record<string, unknown>[];
let lossBodies: Record<string, unknown>[];

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOON);
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
  scanBodies = [];
  lossBodies = [];
  server.use(
    http.get("/api/breeding", () =>
      HttpResponse.json({
        records: [current],
        candidate_availability: { eligible_doe_count: 0, eligible_buck_count: 0 },
        total: 1,
        limit: 50,
        offset: 0,
      }),
    ),
    http.post("/api/breeding/:recordId/ultrasound", async ({ request }) => {
      scanBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ ...current, outcome: "FAILED", ultrasound_done: true });
    }),
    http.post("/api/breeding/:recordId/abort", async ({ request }) => {
      lossBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ ...current, outcome: "ABORTED" });
    }),
  );
});

afterEach(() => {
  vi.useRealTimers();
});

async function openDialog(button: string, title: string) {
  renderWithProviders(<BreedingPage />);
  const table = await screen.findByRole("table");
  fireEvent.click(within(table).getByRole("button", { name: button }));
  return screen.findByRole("dialog", { name: title });
}

const openScan = () => openDialog("Ultrasound result", "Ultrasound result");
const openLoss = () => openDialog("Record loss", "Record pregnancy loss");

describe("breeding-05 independent: Record pregnancy loss past day 200", () => {
  it("keeps the required and too-early checks ahead of the ceiling's", async () => {
    const bred = addDays(TODAY, -240);
    const ceiling = addDays(bred, MAX);
    const confirmedOn = addDays(bred, 32);
    current = confirmed(bred);
    const dialog = await openLoss();
    const input = within(dialog).getByLabelText("Loss date *");
    const save = within(dialog).getByRole("button", { name: "Record pregnancy loss" });

    fireEvent.change(input, { target: { value: "" } });
    expect(within(dialog).getByRole("alert")).toHaveTextContent("Loss date is required");
    expect(save).toBeDisabled();

    fireEvent.change(input, { target: { value: addDays(confirmedOn, -1) } });
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      `Loss date cannot be before ${formatDate(confirmedOn)}`,
    );
    expect(save).toBeDisabled();

    // A date in the future is also past the ceiling: the worker is told
    // the limit that actually applies, not "future".
    fireEvent.change(input, { target: { value: addDays(TODAY, 3) } });
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      `Loss date cannot be after ${formatDate(ceiling)} (gestation over ${MAX} days)`,
    );
    expect(within(dialog).getByRole("alert")).not.toHaveTextContent("future");
    expect(save).toBeDisabled();

    // Inside [confirmation, ceiling] any day saves.
    const midWindow = addDays(bred, 120);
    fireEvent.change(input, { target: { value: midWindow } });
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.click(save);
    await waitFor(() => expect(lossBodies).toHaveLength(1));
    expect(lossBodies[0]).toEqual({ loss_date: midWindow, cause: "UNKNOWN", notes: null });
  });

  it("gives the hint and both ids to the date's description while it is in error", async () => {
    current = confirmed(addDays(TODAY, -230));
    const dialog = await openLoss();
    const input = within(dialog).getByLabelText("Loss date *");
    fireEvent.change(input, { target: { value: TODAY } });
    const alert = within(dialog).getByRole("alert");
    const hint = within(dialog).getByTestId("loss-ceiling-hint");
    const describedBy = (input.getAttribute("aria-describedby") ?? "").split(" ");
    expect(describedBy).toContain(alert.id);
    expect(describedBy).toContain(hint.id);
  });

  // breeding-fu-01 re-baseline: the loss of an estimated record counts from
  // its confirmation (mark_aborted, ck_breeding_loss_within_max_gestation),
  // the day her kidding window counts from, so it no longer stops at the
  // estimate + 200 and the "she may yet kid" hint is gone.
  it("an estimated record confirmed on its estimate + 200 opens on today and goes back to its confirmation", async () => {
    const estimate = addDays(TODAY, -230);
    const confirmedOn = addDays(estimate, MAX);
    current = estimated(estimate, confirmedOn);
    const dialog = await openLoss();
    const input = within(dialog).getByLabelText("Loss date *");

    expect(input).toHaveValue(TODAY);
    expect(input).toHaveAttribute("min", confirmedOn);
    expect(input).toHaveAttribute("max", TODAY);
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId("loss-ceiling-hint")).not.toBeInTheDocument();

    fireEvent.change(input, { target: { value: addDays(confirmedOn, -1) } });
    expect(within(dialog).getByRole("alert")).toBeInTheDocument();
    // A day past the estimate + 200 is inside her window now.
    fireEvent.change(input, { target: { value: addDays(confirmedOn, 1) } });
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    const save = within(dialog).getByRole("button", { name: "Record pregnancy loss" });
    expect(save).toBeEnabled();
    fireEvent.click(save);
    await waitFor(() => expect(lossBodies).toHaveLength(1));
    expect(lossBodies[0]).toEqual({
      loss_date: addDays(confirmedOn, 1),
      cause: "UNKNOWN",
      notes: null,
    });
  });

  it("keeps today and no hint while her window ends today, inclusive", async () => {
    // record_kidding and mark_aborted both accept the confirmation + 200.
    const confirmedOn = addDays(TODAY, -MAX);
    const estimate = addDays(confirmedOn, -30);
    current = estimated(estimate, confirmedOn);
    const dialog = await openLoss();
    const input = within(dialog).getByLabelText("Loss date *");
    expect(input).toHaveValue(TODAY);
    expect(input).toHaveAttribute("max", TODAY);
    expect(within(dialog).queryByTestId("loss-ceiling-hint")).not.toBeInTheDocument();
  });

  it("gives the estimated-window limit from the day after her window ends", async () => {
    const confirmedOn = addDays(TODAY, -MAX - 1);
    const estimate = addDays(confirmedOn, -30);
    current = estimated(estimate, confirmedOn);
    const dialog = await openLoss();
    const ceiling = addDays(confirmedOn, MAX);
    expect(within(dialog).getByLabelText("Loss date *")).toHaveValue(ceiling);
    const hint = within(dialog).getByTestId("loss-ceiling-hint");
    expect(hint).toHaveTextContent(
      fill(en["breeding.loss.estimatedWindow"], { date: formatDate(ceiling), days: MAX }),
    );
    expect(hint).not.toHaveTextContent("No goat pregnancy lasts longer");
  });

  it("an estimated record still inside its estimate's 200 days keeps today and no hint", async () => {
    const estimate = addDays(TODAY, -MAX);
    current = estimated(estimate, addDays(TODAY, -100));
    const dialog = await openLoss();
    const input = within(dialog).getByLabelText("Loss date *");
    expect(input).toHaveValue(TODAY);
    expect(input).toHaveAttribute("max", TODAY);
    expect(within(dialog).queryByTestId("loss-ceiling-hint")).not.toBeInTheDocument();
    fireEvent.change(input, { target: { value: addDays(TODAY, 1) } });
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      "Loss date can't be in the future",
    );
  });

  it("shows the estimated-window hint when her window closes at midnight", async () => {
    vi.setSystemTime(BEFORE_MIDNIGHT);
    // Her loss and kidding window (confirmation + 200) ends on 6 December.
    const confirmedOn = addDays("2026-12-06", -MAX);
    const estimate = addDays(confirmedOn, -30);
    const ceiling = addDays(confirmedOn, MAX);
    current = estimated(estimate, confirmedOn);
    const dialog = await openLoss();
    const input = within(dialog).getByLabelText("Loss date *");
    expect(input).toHaveValue(ceiling);
    expect(within(dialog).queryByTestId("loss-ceiling-hint")).not.toBeInTheDocument();

    vi.setSystemTime(AFTER_MIDNIGHT);
    // Any re-render reads the farm's new day.
    fireEvent.change(within(dialog).getByLabelText("Notes"), { target: { value: "No kid" } });
    const hint = within(dialog).getByTestId("loss-ceiling-hint");
    expect(hint).toHaveTextContent(
      fill(en["breeding.loss.estimatedWindow"], { date: formatDate(ceiling), days: MAX }),
    );
    expect(input).toHaveValue(ceiling);
    expect(input).toHaveAttribute("max", ceiling);
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Record pregnancy loss" }));
    await waitFor(() => expect(lossBodies).toHaveLength(1));
    expect(lossBodies[0]).toEqual({ loss_date: ceiling, cause: "UNKNOWN", notes: "No kid" });
  });

  it("explains an estimated record's limit in Telugu only", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const confirmedOn = addDays(TODAY, -215);
    const estimate = addDays(confirmedOn, -183);
    current = estimated(estimate, confirmedOn);
    renderWithProviders(
      <LanguageProvider>
        <BreedingPage />
      </LanguageProvider>,
    );
    const table = await screen.findByRole("table");
    fireEvent.click(
      await within(table).findByRole("button", { name: te["breeding.actions.recordLoss"] }),
    );
    const dialog = await screen.findByRole("dialog");
    const hint = within(dialog).getByTestId("loss-ceiling-hint");
    const template = te["breeding.loss.estimatedWindow"];
    expect(template).toBeDefined();
    expect(hint).toHaveTextContent(
      fill(template as string, {
        date: formatDate(addDays(confirmedOn, MAX), "te"),
        days: MAX,
      }),
    );
    expect(hint.textContent).not.toMatch(/[A-Za-z]{3,}/);
  });
});

describe("breeding-05 independent: Ultrasound result past day 200", () => {
  it("refuses Not sure on the day-200 default as the closed recheck window and posts nothing", async () => {
    const bred = addDays(TODAY, -230);
    current = record(bred);
    const dialog = await openScan();
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    expect(within(dialog).getByLabelText("Result date *")).toHaveValue(addDays(bred, MAX));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      fill(en["breeding.scan.validation.recheckClosed"], { days: 60 }),
    );
    expect(scanBodies).toEqual([]);
  });

  it("describes the date with both its error and the ceiling hint", async () => {
    const bred = addDays(TODAY, -230);
    current = record(bred);
    const dialog = await openScan();
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    const input = within(dialog).getByLabelText("Result date *");
    fireEvent.change(input, { target: { value: TODAY } });
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    const error = await within(dialog).findByText(
      `Result date cannot be after ${formatDate(addDays(bred, MAX))} (gestation over ${MAX} days)`,
    );
    const hint = within(dialog).getByTestId("scan-ceiling-hint");
    const describedBy = (input.getAttribute("aria-describedby") ?? "").split(" ");
    expect(describedBy).toContain(error.id);
    expect(describedBy).toContain(hint.id);
    expect(hint).toHaveTextContent(
      fill(en["breeding.ultrasound.ceilingHint"], {
        days: MAX,
        date: formatDate(addDays(bred, MAX)),
      }),
    );
    expect(scanBodies).toEqual([]);
  });

  it("does not save a Pregnant answer on the pre-filled day-200 date unasked", async () => {
    // A service still waiting for its scan at day 230 was scanned months ago
    // and never recorded: a doe cannot still be carrying at day 230. Saved
    // untouched, the pre-filled day-200 date becomes her confirmation:
    // record_ultrasound_result() accepts it, moves her to PREGNANCY_EARLY
    // with every pre-kidding duty already overdue, and record_kidding()
    // then refuses any kidding before day 200 ("Kidding date cannot predate
    // the pregnancy confirmation"), so a doe who kidded on day 150 can only
    // have her kids born on day 200. Before breeding-05 the same clicks were
    // refused (the default was today). The dialog must not send this
    // positive without the worker entering the day she was really scanned.
    const bred = addDays(TODAY, -230);
    current = record(bred);
    const dialog = await openScan();
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-2"));
    expect(within(dialog).getByLabelText("Result date *")).toHaveValue(addDays(bred, MAX));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(scanBodies).toEqual([]);
    expect(within(document.body).getByRole("dialog")).toBeInTheDocument();
  });

  it("caps a service across a leap day exactly where the server does", async () => {
    // Python: date(2027, 8, 15) + timedelta(days=200) == date(2028, 3, 2).
    vi.setSystemTime(new Date("2028-04-01T06:30:00.000Z"));
    current = record("2027-08-15");
    const dialog = await openScan();
    const input = within(dialog).getByLabelText("Result date *");
    expect(input).toHaveValue("2028-03-02");
    expect(input).toHaveAttribute("max", "2028-03-02");
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(scanBodies).toHaveLength(1));
    expect(scanBodies[0]).toEqual({ result: "NOT_PREGNANT", date: "2028-03-02" });
  });
});

/**
 * Round 2: the r1 rule that, past day 200, a Pregnant answer stops at her
 * expected kidding day (service + 150) while Not pregnant keeps day 200.
 */
describe("breeding-05 independent r2: a Pregnant answer past day 200", () => {
  const DUE_DAY = 150;

  function pregnantAfterDue(due: string): string {
    return fill(en["breeding.ultrasound.validation.pregnantAfterDue"], {
      date: formatDate(due),
      dueDay: DUE_DAY,
    });
  }

  it("calls a Pregnant date before her first check too early, not past her due day", async () => {
    const bred = addDays(TODAY, -230);
    const firstCheck = addDays(bred, 32);
    current = record(bred);
    const dialog = await openScan();
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-2"));
    const input = within(dialog).getByLabelText("Result date *");
    expect(input).toHaveAttribute("min", firstCheck);
    fireEvent.change(input, { target: { value: addDays(bred, 20) } });
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(
      await within(dialog).findByText(
        fill(en["breeding.ultrasound.validation.tooEarly"], { date: formatDate(firstCheck) }),
      ),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(pregnantAfterDue(addDays(bred, DUE_DAY)))).toBeNull();
    expect(scanBodies).toEqual([]);
  });

  it("keeps day 32 as the floor and her due day as the limit after a recheck moved the planned check", async () => {
    // Not sure at day 32, check again planned for day 46, never recorded.
    const bred = addDays(TODAY, -230);
    const recheckDay = addDays(bred, 46);
    current = record(bred, { ultrasound_date: recheckDay });
    const dialog = await openScan();
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-3"));
    const input = within(dialog).getByLabelText("Result date *");
    expect(input).toHaveAttribute("min", addDays(bred, 32));
    expect(input).toHaveAttribute("max", addDays(bred, DUE_DAY));
    fireEvent.change(input, { target: { value: recheckDay } });
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(scanBodies).toHaveLength(1));
    expect(scanBodies[0]).toEqual({ result: "PREGNANT", date: recheckDay, kid_count: 3 });
  });

  it("stops a Pregnant answer at the service + 150 across a leap day, as the server counts", async () => {
    // Python: date(2027, 12, 1) + timedelta(days=150) == date(2028, 4, 29);
    // 1 July 2028 is day 213 of that service.
    vi.setSystemTime(new Date("2028-07-01T06:30:00.000Z"));
    current = record("2027-12-01");
    const dialog = await openScan();
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-1"));
    const input = within(dialog).getByLabelText("Result date *");
    expect(input).toHaveAttribute("max", "2028-04-29");

    fireEvent.change(input, { target: { value: "2028-04-30" } });
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(await within(dialog).findByText(pregnantAfterDue("2028-04-29"))).toBeInTheDocument();
    expect(scanBodies).toEqual([]);

    fireEvent.change(input, { target: { value: "2028-04-29" } });
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(scanBodies).toHaveLength(1));
    expect(scanBodies[0]).toEqual({ result: "PREGNANT", date: "2028-04-29", kid_count: 1 });
  });

  it("refuses a date typed for Not pregnant once the answer is changed to Pregnant", async () => {
    // Day 170 is a valid Not pregnant date past the ceiling, but not a
    // Pregnant one: changing the answer must not carry it through.
    const bred = addDays(TODAY, -230);
    current = record(bred);
    const dialog = await openScan();
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    const input = within(dialog).getByLabelText("Result date *");
    fireEvent.change(input, { target: { value: addDays(bred, 170) } });
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-2"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(
      await within(dialog).findByText(pregnantAfterDue(addDays(bred, DUE_DAY))),
    ).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(scanBodies).toEqual([]);
  });

  it("saves Not pregnant on day 200 after a refused Pregnant answer on it", async () => {
    // The worker first answers Pregnant on the pre-filled day-200 date, is
    // refused, then realises the scan was negative.
    const bred = addDays(TODAY, -230);
    const ceiling = addDays(bred, MAX);
    current = record(bred);
    const dialog = await openScan();
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-2"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(
      await within(dialog).findByText(pregnantAfterDue(addDays(bred, DUE_DAY))),
    ).toBeInTheDocument();

    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    const input = within(dialog).getByLabelText("Result date *");
    expect(input).toHaveValue(ceiling);
    expect(input).toHaveAttribute("max", ceiling);
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(scanBodies).toHaveLength(1));
    expect(scanBodies[0]).toEqual({ result: "NOT_PREGNANT", date: ceiling });
  });
});

/**
 * Round 3: rows and timings the earlier rounds leave open. A legacy service
 * with no planned check (no day-32 floor on the server), and a dialog opened
 * inside the window that is still open two farm days later, past day 200.
 */
describe("breeding-05 independent r3: legacy rows and a dialog held open past day 200", () => {
  const DUE_DAY = 150;

  function pregnantAfterDue(due: string): string {
    return fill(en["breeding.ultrasound.validation.pregnantAfterDue"], {
      date: formatDate(due),
      dueDay: DUE_DAY,
    });
  }

  it("gives a legacy service with no planned check the service day as floor and her due day as limit", async () => {
    const bred = addDays(TODAY, -230);
    const due = addDays(bred, DUE_DAY);
    current = record(bred, { ultrasound_date: null });
    const dialog = await openScan();
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-2"));
    const input = within(dialog).getByLabelText("Result date *");
    expect(input).toHaveAttribute("min", bred);
    expect(input).toHaveAttribute("max", due);
    expect(within(dialog).getByTestId("scan-ceiling-hint")).toHaveTextContent(
      fill(en["breeding.ultrasound.ceilingHintPregnant"], {
        date: formatDate(due),
        dueDay: DUE_DAY,
        max: MAX,
      }),
    );

    fireEvent.change(input, { target: { value: addDays(due, 1) } });
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(await within(dialog).findByText(pregnantAfterDue(due))).toBeInTheDocument();
    expect(scanBodies).toEqual([]);

    fireEvent.change(input, { target: { value: due } });
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(scanBodies).toHaveLength(1));
    expect(scanBodies[0]).toEqual({ result: "PREGNANT", date: due, kid_count: 2 });
  });

  it("re-judges a scan date picked on day 199 once two farm midnights take the service past day 200", async () => {
    // Opened at noon on day 199: the date is today and no hint shows.
    const bred = addDays(TODAY, -199);
    const ceiling = addDays(bred, MAX);
    const due = addDays(bred, DUE_DAY);
    current = record(bred);
    const dialog = await openScan();
    const input = within(dialog).getByLabelText("Result date *");
    expect(input).toHaveValue(TODAY);
    expect(input).toHaveAttribute("max", TODAY);
    expect(within(dialog).queryByTestId("scan-ceiling-hint")).not.toBeInTheDocument();

    // 00:00:01 IST on 8 December: day 201 of the service.
    vi.setSystemTime(new Date("2026-12-07T18:30:01.000Z"));
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-2"));
    expect(input).toHaveValue(TODAY);
    expect(input).toHaveAttribute("max", due);
    expect(within(dialog).getByTestId("scan-ceiling-hint")).toHaveTextContent(
      "she is no longer carrying",
    );
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(await within(dialog).findByText(pregnantAfterDue(due))).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(scanBodies).toEqual([]);

    // Not pregnant on the same day 199 is inside the 200 days: it saves.
    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    expect(input).toHaveAttribute("max", ceiling);
    expect(within(dialog).getByTestId("scan-ceiling-hint")).toHaveTextContent(
      fill(en["breeding.ultrasound.ceilingHint"], { days: MAX, date: formatDate(ceiling) }),
    );
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(scanBodies).toHaveLength(1));
    expect(scanBodies[0]).toEqual({ result: "NOT_PREGNANT", date: TODAY });
  });

  it("re-judges a loss date picked on day 199 once two farm midnights pass, and still saves it", async () => {
    const bred = addDays(TODAY, -199);
    const ceiling = addDays(bred, MAX);
    current = confirmed(bred);
    const dialog = await openLoss();
    const input = within(dialog).getByLabelText("Loss date *");
    expect(input).toHaveValue(TODAY);
    expect(within(dialog).queryByTestId("loss-ceiling-hint")).not.toBeInTheDocument();

    vi.setSystemTime(new Date("2026-12-07T18:30:01.000Z"));
    fireEvent.change(within(dialog).getByLabelText("Notes"), { target: { value: "Empty" } });
    expect(input).toHaveValue(TODAY);
    expect(input).toHaveAttribute("max", ceiling);
    expect(within(dialog).getByTestId("loss-ceiling-hint")).toHaveTextContent(
      fill(en["breeding.loss.ceilingHint"], { days: MAX, date: formatDate(ceiling) }),
    );
    // A later date typed now names the ceiling, not "future".
    fireEvent.change(input, { target: { value: addDays(ceiling, 1) } });
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      fill(en["breeding.loss.validation.afterCeiling"], {
        date: formatDate(ceiling),
        days: MAX,
      }),
    );
    expect(within(dialog).getByRole("button", { name: "Record pregnancy loss" })).toBeDisabled();
    fireEvent.change(input, { target: { value: TODAY } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Record pregnancy loss" }));
    await waitFor(() => expect(lossBodies).toHaveLength(1));
    expect(lossBodies[0]).toEqual({ loss_date: TODAY, cause: "UNKNOWN", notes: "Empty" });
  });
});
