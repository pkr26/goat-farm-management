/**
 * breeding-05 (fe-livestock-5): the pregnancy check and pregnancy loss
 * dialogs stop at the longest goat gestation.
 *
 * record_ultrasound_result() and mark_aborted() refuse a date after the
 * service + 200 days (services/breeding.py; DB CHECKs
 * ck_breeding_records_result_within_max_gestation and
 * ck_breeding_loss_within_max_gestation). Before this fix both dialogs opened
 * on today and capped the date input at today, so for a pregnancy that ran
 * past day 200 (a false pregnancy that never kids, a forgotten scan) the
 * untouched form was always refused, with only "check the entered data" or
 * "refresh and try again". The pregnancy stayed open and the doe could not be
 * bred again. RecordKiddingDialog already stops at min(service + 200, today).
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { farmVocabulary } from "@/lib/farm-vocabulary";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BreedingPage, { buildScanSchema } from "./page";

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

function fill(template: string, vars: Record<string, string | number>): string {
  return template.replace(/\{(\w+)\}/g, (_, name: string) => String(vars[name]));
}

function record(bred: string, overrides: Partial<BreedingRecordOut> = {}): BreedingRecordOut {
  return {
    id: 1,
    doe_id: 10,
    buck_id: 20,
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
    doe_tag: "G-010",
    buck_tag: "G-020",
    ...overrides,
  };
}

/** A service on `bred`, still waiting for its pregnancy check. */
function pending(bred: string): BreedingRecordOut {
  return record(bred);
}

/** A service on `bred`, confirmed pregnant at its day-32 check. */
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

let current: BreedingRecordOut;
let scanBodies: Record<string, unknown>[];
let lossBodies: Record<string, unknown>[];

beforeEach(() => {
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

async function openDialog(button: string, title: string) {
  renderWithProviders(<BreedingPage />);
  const table = await screen.findByRole("table");
  fireEvent.click(within(table).getByRole("button", { name: button }));
  return screen.findByRole("dialog", { name: title });
}

const openScan = () => openDialog("Ultrasound result", "Ultrasound result");
const openLoss = () => openDialog("Record loss", "Record pregnancy loss");

describe("breeding-05: a pregnancy past day 200 (real clock)", () => {
  const TODAY = farmToday();

  describe("Record pregnancy loss", () => {
    it("opens on day 200, capped there, and saves that date untouched", async () => {
      const bred = addDays(TODAY, -230);
      const ceiling = addDays(bred, MAX);
      current = confirmed(bred);
      const dialog = await openLoss();
      const input = within(dialog).getByLabelText("Loss date *");

      expect(input).toHaveValue(ceiling);
      expect(input).toHaveAttribute("max", ceiling);
      expect(input).toHaveAttribute("min", addDays(bred, 32));
      expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
      // The worker is told why the date is not today, and what to do about a
      // pregnancy that never was.
      const hint = within(dialog).getByTestId("loss-ceiling-hint");
      expect(hint).toHaveTextContent(formatDate(ceiling));
      expect(hint).toHaveTextContent("false pregnancy");
      expect(input.getAttribute("aria-describedby")).toContain(hint.id);

      const save = within(dialog).getByRole("button", { name: "Record pregnancy loss" });
      expect(save).toBeEnabled();
      fireEvent.click(save);
      await waitFor(() => expect(lossBodies).toHaveLength(1));
      expect(lossBodies[0]).toEqual({ loss_date: ceiling, cause: "UNKNOWN", notes: null });
    });

    it("names the limit for a date after day 200 and does not save it", async () => {
      const bred = addDays(TODAY, -230);
      const ceiling = addDays(bred, MAX);
      current = confirmed(bred);
      const dialog = await openLoss();
      const input = within(dialog).getByLabelText("Loss date *");

      for (const late of [addDays(ceiling, 1), TODAY]) {
        fireEvent.change(input, { target: { value: late } });
        expect(within(dialog).getByRole("alert")).toHaveTextContent(
          `Loss date cannot be after ${formatDate(ceiling)} (gestation over ${MAX} days)`,
        );
        expect(input).toHaveAttribute("aria-invalid", "true");
        expect(
          within(dialog).getByRole("button", { name: "Record pregnancy loss" }),
        ).toBeDisabled();
      }
      fireEvent.submit(input.closest("form") as HTMLFormElement);
      expect(lossBodies).toEqual([]);

      fireEvent.change(input, { target: { value: ceiling } });
      expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    });

    it("keeps today, the future check and no hint inside the window", async () => {
      const bred = addDays(TODAY, -120);
      current = confirmed(bred);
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

    it("stops on day 200 itself without the hint", async () => {
      const bred = addDays(TODAY, -MAX);
      current = confirmed(bred);
      const dialog = await openLoss();
      const input = within(dialog).getByLabelText("Loss date *");
      expect(input).toHaveValue(TODAY);
      expect(input).toHaveAttribute("max", TODAY);
      expect(within(dialog).queryByTestId("loss-ceiling-hint")).not.toBeInTheDocument();
    });

    it("dates an estimated service's loss from its recorded service date, as the server does", async () => {
      // breeding-01: a doe bought in kid. Her kidding window runs from the
      // confirmation (record_kidding), but mark_aborted and
      // ck_breeding_loss_within_max_gestation still stop a loss at the
      // recorded (estimated) service date + 200.
      const bred = addDays(TODAY, -215);
      const confirmedOn = addDays(TODAY, -150);
      const ceiling = addDays(bred, MAX);
      current = confirmed(bred, {
        buck_id: null,
        buck_tag: null,
        ultrasound_date: confirmedOn,
        ultrasound_result_date: confirmedOn,
        service_origin: "EXTERNAL",
        service_date_estimated: true,
      });
      const dialog = await openLoss();
      const input = within(dialog).getByLabelText("Loss date *");
      expect(input).toHaveValue(ceiling);
      expect(input).toHaveAttribute("max", ceiling);
      expect(input).toHaveAttribute("min", confirmedOn);
      // A seller's estimate can be weeks off: she may still kid until 200
      // days after the confirmation, so the hint never says "no pregnancy
      // lasts longer" to a worker about to close a live pregnancy.
      const hint = within(dialog).getByTestId("loss-ceiling-hint");
      expect(hint).toHaveTextContent(
        `Her service date is only an estimate. A loss can still be dated no later than ${formatDate(ceiling)}, day ${MAX} after it, but she may yet kid: a kidding can be recorded up to ${formatDate(addDays(confirmedOn, MAX))}.`,
      );
      expect(hint).not.toHaveTextContent("No goat pregnancy lasts longer");
      fireEvent.click(within(dialog).getByRole("button", { name: "Record pregnancy loss" }));
      await waitFor(() => expect(lossBodies).toHaveLength(1));
      expect(lossBodies[0]).toMatchObject({ loss_date: ceiling });
    });

    it("gives an estimated service the plain limit once her kidding window has closed too", async () => {
      const bred = addDays(TODAY, -240);
      const confirmedOn = addDays(TODAY, -205);
      current = confirmed(bred, {
        buck_id: null,
        buck_tag: null,
        ultrasound_date: confirmedOn,
        ultrasound_result_date: confirmedOn,
        service_origin: "EXTERNAL",
        service_date_estimated: true,
      });
      const dialog = await openLoss();
      expect(within(dialog).getByLabelText("Loss date *")).toHaveValue(addDays(bred, MAX));
      const hint = within(dialog).getByTestId("loss-ceiling-hint");
      expect(hint).toHaveTextContent("No goat pregnancy lasts longer");
      expect(hint).not.toHaveTextContent("only an estimate");
    });

    it("keeps the plain limit for a farm service with a confirmation on record", async () => {
      // Only an estimated service date moves the kidding window.
      current = confirmed(addDays(TODAY, -230), { ultrasound_result_date: addDays(TODAY, -150) });
      const dialog = await openLoss();
      expect(within(dialog).getByTestId("loss-ceiling-hint")).toHaveTextContent(
        "No goat pregnancy lasts longer",
      );
    });

    it("explains the limit in Telugu", async () => {
      window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
      const bred = addDays(TODAY, -230);
      const ceiling = addDays(bred, MAX);
      current = confirmed(bred);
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
      expect(hint).toHaveTextContent("దొంగ చూడి");
      expect(hint).toHaveTextContent(String(MAX));
      const input = dialog.querySelector<HTMLInputElement>('input[type="date"]');
      expect(input).not.toBeNull();
      fireEvent.change(input as HTMLInputElement, { target: { value: TODAY } });
      const alert = within(dialog).getByRole("alert");
      expect(alert).toHaveTextContent("నష్ట తేదీ");
      expect(alert).toHaveTextContent(`గర్భకాలం ${MAX} రోజులు మించింది`);
      expect(alert.textContent).not.toContain("Loss date");
      expect(ceiling).toBe(input?.max);
    });
  });

  describe("Ultrasound result", () => {
    it("opens on day 200, capped there, and saves that date", async () => {
      const bred = addDays(TODAY, -230);
      const ceiling = addDays(bred, MAX);
      current = pending(bred);
      const dialog = await openScan();
      const input = within(dialog).getByLabelText("Result date *");

      expect(input).toHaveValue(ceiling);
      expect(input).toHaveAttribute("max", ceiling);
      expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
      const hint = within(dialog).getByTestId("scan-ceiling-hint");
      expect(hint).toHaveTextContent(formatDate(ceiling));
      expect(input.getAttribute("aria-describedby")).toContain(hint.id);

      const user = userEvent.setup();
      await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
      // The not-pregnant explainer and the limit both describe the field.
      expect(input.getAttribute("aria-describedby")).toContain(hint.id);
      const save = within(dialog).getByRole("button", { name: "Save result" });
      expect(save).toBeEnabled();
      await user.click(save);
      await waitFor(() => expect(scanBodies).toHaveLength(1));
      expect(scanBodies[0]).toEqual({ result: "NOT_PREGNANT", date: ceiling });
    });

    it("names the limit for a result dated after day 200 and does not save it", async () => {
      const bred = addDays(TODAY, -230);
      const ceiling = addDays(bred, MAX);
      current = pending(bred);
      const dialog = await openScan();
      const user = userEvent.setup();
      await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
      await user.click(within(dialog).getByTestId("scan-kid-count-1"));
      const input = within(dialog).getByLabelText("Result date *");
      fireEvent.change(input, { target: { value: TODAY } });
      await user.click(within(dialog).getByRole("button", { name: "Save result" }));

      expect(
        await within(dialog).findByText(
          `Result date cannot be after ${formatDate(ceiling)} (gestation over ${MAX} days)`,
        ),
      ).toBeInTheDocument();
      expect(input).toHaveAttribute("aria-invalid", "true");
      expect(scanBodies).toEqual([]);

      // breeding-05 r1: a Pregnant answer past day 200 is an old scan and
      // stops at her expected kidding day, not on day 200 (a confirmation
      // there would let her kidding be recorded only on day 200).
      const due = addDays(bred, 150);
      fireEvent.change(input, { target: { value: ceiling } });
      await user.click(within(dialog).getByRole("button", { name: "Save result" }));
      expect(
        await within(dialog).findByText(
          fill(en["breeding.ultrasound.validation.pregnantAfterDue"], {
            date: formatDate(due),
            dueDay: 150,
          }),
        ),
      ).toBeInTheDocument();
      expect(scanBodies).toEqual([]);

      const scanned = addDays(bred, 40);
      fireEvent.change(input, { target: { value: scanned } });
      await user.click(within(dialog).getByRole("button", { name: "Save result" }));
      await waitFor(() => expect(scanBodies).toHaveLength(1));
      expect(scanBodies[0]).toEqual({ result: "PREGNANT", date: scanned, kid_count: 1 });
    });

    it("keeps today and no hint inside the window", async () => {
      current = pending(addDays(TODAY, -40));
      const dialog = await openScan();
      const input = within(dialog).getByLabelText("Result date *");
      expect(input).toHaveValue(TODAY);
      expect(input).toHaveAttribute("max", TODAY);
      expect(within(dialog).queryByTestId("scan-ceiling-hint")).not.toBeInTheDocument();
    });

    it("explains the limit in Telugu", async () => {
      window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
      current = pending(addDays(TODAY, -230));
      renderWithProviders(
        <LanguageProvider>
          <BreedingPage />
        </LanguageProvider>,
      );
      const table = await screen.findByRole("table");
      fireEvent.click(
        await within(table).findByRole("button", { name: te["breeding.ultrasound.title"] }),
      );
      const dialog = await screen.findByRole("dialog");
      const hint = within(dialog).getByTestId("scan-ceiling-hint");
      expect(hint).toHaveTextContent("గర్భ పరీక్ష");
      expect(hint.textContent).not.toMatch(/[A-Za-z]{3,}/);
    });
  });

  describe("buildScanSchema", () => {
    const t = (key: string, params?: Record<string, unknown>) =>
      params ? `${key} ${JSON.stringify(params)}` : key;

    it("refuses a date after the ceiling with the ceiling's message", () => {
      const bred = addDays(TODAY, -230);
      const ceiling = addDays(bred, MAX);
      const schema = buildScanSchema(t as never, pending(bred), 4);
      const late = schema.safeParse({ result: "NOT_PREGNANT", date: addDays(ceiling, 1), kidCount: "", recheckOn: "" });
      expect(late.success).toBe(false);
      const messages = late.success ? [] : late.error.issues.map((issue) => issue.message);
      expect(messages).toContain(
        `breeding.ultrasound.validation.afterCeiling ${JSON.stringify({ date: formatDate(ceiling), days: MAX })}`,
      );
      expect(messages).not.toContain("breeding.ultrasound.validation.future");

      const onTheDay = schema.safeParse({ result: "NOT_PREGNANT", date: ceiling, kidCount: "", recheckOn: "" });
      expect(onTheDay.success).toBe(true);
    });

    it("still calls a date after today 'future' inside the window", () => {
      const schema = buildScanSchema(t as never, pending(addDays(TODAY, -40)), 4);
      const ahead = schema.safeParse({ result: "NOT_PREGNANT", date: addDays(TODAY, 1), kidCount: "", recheckOn: "" });
      const messages = ahead.success ? [] : ahead.error.issues.map((issue) => issue.message);
      expect(messages).toEqual(["breeding.ultrasound.validation.future"]);
    });
  });
});

describe("breeding-05: the ceiling across midnight (farm clock, Asia/Kolkata)", () => {
  // 23:59:59 and 00:00:01 IST around the night of 8-9 October 2026.
  const BEFORE = new Date("2026-10-08T18:29:59.000Z");
  const AFTER = new Date("2026-10-08T18:30:01.000Z");

  afterEach(() => {
    vi.useRealTimers();
  });

  it("the loss date stays on day 200 when the farm's day rolls past it", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(BEFORE);
    const ceiling = "2026-10-08";
    current = confirmed(addDays(ceiling, -MAX));
    const dialog = await openLoss();
    const input = within(dialog).getByLabelText("Loss date *");
    expect(input).toHaveValue(ceiling);
    expect(input).toHaveAttribute("max", ceiling);
    expect(within(dialog).queryByTestId("loss-ceiling-hint")).not.toBeInTheDocument();

    vi.setSystemTime(AFTER);
    // Any re-render recomputes the limit (it is not memoised on the open day).
    fireEvent.change(within(dialog).getByLabelText("Notes"), { target: { value: "x" } });
    expect(input).toHaveValue(ceiling);
    expect(input).toHaveAttribute("max", ceiling);
    expect(within(dialog).getByTestId("loss-ceiling-hint")).toHaveTextContent(
      formatDate(ceiling),
    );
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.change(input, { target: { value: "2026-10-09" } });
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      `Loss date cannot be after ${formatDate(ceiling)} (gestation over ${MAX} days)`,
    );
    fireEvent.change(input, { target: { value: ceiling } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Record pregnancy loss" }));
    await waitFor(() => expect(lossBodies).toHaveLength(1));
    expect(lossBodies[0]).toMatchObject({ loss_date: ceiling });
  });

  it("the loss date's limit moves to the new day inside the window", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(BEFORE);
    current = confirmed(addDays("2026-10-08", -120));
    const dialog = await openLoss();
    const input = within(dialog).getByLabelText("Loss date *");
    expect(input).toHaveAttribute("max", "2026-10-08");

    vi.setSystemTime(AFTER);
    fireEvent.change(input, { target: { value: "2026-10-09" } });
    expect(input).toHaveAttribute("max", "2026-10-09");
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("the scan date stays on day 200 when the farm's day rolls past it", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(BEFORE);
    const ceiling = "2026-10-08";
    current = pending(addDays(ceiling, -MAX));
    const dialog = await openScan();
    const input = within(dialog).getByLabelText("Result date *");
    expect(input).toHaveValue(ceiling);
    expect(input).toHaveAttribute("max", ceiling);

    vi.setSystemTime(AFTER);
    fireEvent.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    expect(input).toHaveAttribute("max", ceiling);
    expect(within(dialog).getByTestId("scan-ceiling-hint")).toBeInTheDocument();
    fireEvent.change(input, { target: { value: "2026-10-09" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(
      await within(dialog).findByText(
        `Result date cannot be after ${formatDate(ceiling)} (gestation over ${MAX} days)`,
      ),
    ).toBeInTheDocument();
    expect(scanBodies).toEqual([]);

    fireEvent.change(input, { target: { value: ceiling } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(scanBodies).toHaveLength(1));
    expect(scanBodies[0]).toEqual({ result: "NOT_PREGNANT", date: ceiling });
  });
});

describe("breeding-05 r1: a Pregnant answer past day 200 is an old scan", () => {
  // Noon on 6 December 2026 at the farm (IST), and the night of 6-7 December.
  const NOON = new Date("2026-12-06T06:30:00.000Z");
  const TODAY = "2026-12-06";
  const BEFORE = new Date("2026-12-06T18:29:59.000Z");
  const AFTER = new Date("2026-12-06T18:30:01.000Z");
  const DUE_DAY = 150;

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOON);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("names her expected kidding day as the limit once Pregnant is picked, and Not pregnant gives day 200 back", async () => {
    const bred = addDays(TODAY, -230);
    const ceiling = addDays(bred, MAX);
    const due = addDays(bred, DUE_DAY);
    current = pending(bred);
    const dialog = await openScan();
    const input = within(dialog).getByLabelText("Result date *");
    const user = userEvent.setup();

    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    // The date box still holds day 200 (nothing is cleared under the
    // worker), but the picker stops at her expected kidding day and the hint
    // says the date is the real scan day, not the one in the box.
    expect(input).toHaveValue(ceiling);
    expect(input).toHaveAttribute("max", due);
    const hint = within(dialog).getByTestId("scan-ceiling-hint");
    expect(hint).toHaveTextContent(
      fill(en["breeding.ultrasound.ceilingHintPregnant"], {
        max: MAX,
        date: formatDate(due),
        dueDay: DUE_DAY,
      }),
    );
    expect(input.getAttribute("aria-describedby")).toContain(hint.id);

    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    expect(input).toHaveAttribute("max", ceiling);
    expect(within(dialog).getByTestId("scan-ceiling-hint")).toHaveTextContent(
      fill(en["breeding.ultrasound.ceilingHint"], { days: MAX, date: formatDate(ceiling) }),
    );
  });

  it("saves a Pregnant answer on her expected kidding day and refuses the day after", async () => {
    const bred = addDays(TODAY, -230);
    const due = addDays(bred, DUE_DAY);
    current = pending(bred);
    const dialog = await openScan();
    const input = within(dialog).getByLabelText("Result date *");
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-2"));

    fireEvent.change(input, { target: { value: addDays(due, 1) } });
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    const error = await within(dialog).findByText(
      fill(en["breeding.ultrasound.validation.pregnantAfterDue"], {
        date: formatDate(due),
        dueDay: DUE_DAY,
      }),
    );
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input.getAttribute("aria-describedby")).toContain(error.id);
    expect(scanBodies).toEqual([]);

    fireEvent.change(input, { target: { value: due } });
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(scanBodies).toHaveLength(1));
    expect(scanBodies[0]).toEqual({ result: "PREGNANT", date: due, kid_count: 2 });
  });

  it("keeps a Pregnant answer dated today inside the window, even after her expected kidding day", async () => {
    // Day 170: she may still be carrying (the server lets her kid up to day
    // 200), so a scan today is an observation, unchanged by breeding-05.
    current = pending(addDays(TODAY, -170));
    const dialog = await openScan();
    const input = within(dialog).getByLabelText("Result date *");
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-1"));
    expect(input).toHaveValue(TODAY);
    expect(input).toHaveAttribute("max", TODAY);
    expect(within(dialog).queryByTestId("scan-ceiling-hint")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(scanBodies).toHaveLength(1));
    expect(scanBodies[0]).toEqual({ result: "PREGNANT", date: TODAY, kid_count: 1 });
  });

  it("refuses a day-200 Pregnant answer once the farm's day rolls past day 200", async () => {
    vi.setSystemTime(BEFORE);
    // Day 200 is 6 December: before midnight a scan today is still possible.
    const bred = addDays(TODAY, -MAX);
    const due = addDays(bred, DUE_DAY);
    current = pending(bred);
    const dialog = await openScan();
    const input = within(dialog).getByLabelText("Result date *");
    fireEvent.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    fireEvent.click(within(dialog).getByTestId("scan-kid-count-1"));
    expect(input).toHaveValue(TODAY);
    expect(input).toHaveAttribute("max", TODAY);
    expect(within(dialog).queryByTestId("scan-ceiling-hint")).not.toBeInTheDocument();

    vi.setSystemTime(AFTER);
    fireEvent.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(
      await within(dialog).findByText(
        fill(en["breeding.ultrasound.validation.pregnantAfterDue"], {
          date: formatDate(due),
          dueDay: DUE_DAY,
        }),
      ),
    ).toBeInTheDocument();
    expect(input).toHaveAttribute("max", due);
    expect(within(dialog).getByTestId("scan-ceiling-hint")).toHaveTextContent(
      formatDate(due),
    );
    expect(scanBodies).toEqual([]);
  });

  it("explains the Pregnant limit in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const bred = addDays(TODAY, -230);
    const due = addDays(bred, DUE_DAY);
    current = pending(bred);
    renderWithProviders(
      <LanguageProvider>
        <BreedingPage />
      </LanguageProvider>,
    );
    const table = await screen.findByRole("table");
    fireEvent.click(
      await within(table).findByRole("button", { name: te["breeding.ultrasound.title"] }),
    );
    const dialog = await screen.findByRole("dialog");
    const user = userEvent.setup();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-1"));
    const hint = within(dialog).getByTestId("scan-ceiling-hint");
    const template = te["breeding.ultrasound.ceilingHintPregnant"];
    expect(template).toBeDefined();
    expect(hint).toHaveTextContent(
      fill(template as string, { max: MAX, date: formatDate(due, "te"), dueDay: DUE_DAY }),
    );
    expect(hint.textContent).not.toMatch(/[A-Za-z]{3,}/);

    await user.click(within(dialog).getByRole("button", { name: te["breeding.ultrasound.submit"] }));
    const alert = await within(dialog).findByText(
      fill(te["breeding.ultrasound.validation.pregnantAfterDue"] as string, {
        date: formatDate(due, "te"),
        dueDay: DUE_DAY,
      }),
    );
    expect(alert.textContent).not.toMatch(/[A-Za-z]{3,}/);
    expect(scanBodies).toEqual([]);
  });

  describe("buildScanSchema", () => {
    const t = (key: string, params?: Record<string, unknown>) =>
      params ? `${key} ${JSON.stringify(params)}` : key;
    const scan = (date: string) => ({ result: "PREGNANT", date, kidCount: "2", recheckOn: "" });

    it("past day 200, takes a Pregnant answer up to her expected kidding day only", () => {
      const bred = addDays(TODAY, -230);
      const due = addDays(bred, DUE_DAY);
      const schema = buildScanSchema(t as never, pending(bred), 4);
      expect(schema.safeParse(scan(due)).success).toBe(true);
      expect(schema.safeParse(scan(addDays(bred, 40))).success).toBe(true);
      for (const late of [addDays(due, 1), addDays(bred, MAX)]) {
        const parsed = schema.safeParse(scan(late));
        expect(parsed.success).toBe(false);
        const messages = parsed.success ? [] : parsed.error.issues.map((issue) => issue.message);
        expect(messages).toEqual([
          `breeding.ultrasound.validation.pregnantAfterDue ${JSON.stringify({
            date: formatDate(due),
            dueDay: DUE_DAY,
          })}`,
        ]);
      }
      // A Not pregnant answer still takes day 200.
      expect(
        schema.safeParse({ result: "NOT_PREGNANT", date: addDays(bred, MAX), kidCount: "", recheckOn: "" })
          .success,
      ).toBe(true);
    });

    it("inside the window, takes a Pregnant answer up to today", () => {
      const schema = buildScanSchema(t as never, pending(addDays(TODAY, -170)), 4);
      expect(schema.safeParse(scan(TODAY)).success).toBe(true);
    });
  });
});
