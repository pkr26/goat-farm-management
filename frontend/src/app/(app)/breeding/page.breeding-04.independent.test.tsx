/**
 * breeding-04 phase A, independent tests (verification round 1): the scan
 * dialog's explicit Pregnant / Not pregnant / Not sure answer.
 *
 * Aims at what the implementer's file leaves out: an answer changed more
 * than once posts only the final answer's fields, a stale error from an
 * earlier answer does not block the next one, the check-again day must come
 * after the scan, a refused "not sure" keeps the dialog and the choice, the
 * radios form one labelled group, and the Telugu screen asks for the answer
 * in Telugu.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { RECHECK_DEFAULT_DAYS } from "@/lib/pregnancy-recheck";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BreedingPage from "./page";

const { toastSuccess } = vi.hoisted(() => ({ toastSuccess: vi.fn() }));
vi.mock("@/lib/toast", () => ({ toast: { success: toastSuccess, error: vi.fn() } }));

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

const TODAY = farmToday();

function pending(daysAgo: number): BreedingRecordOut {
  const bred = addDays(TODAY, -daysAgo);
  return {
    id: 41,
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
    doe_tag: "G-041",
    buck_tag: "G-020",
  };
}

describe("breeding-04 (independent): the scan dialog's three answers", () => {
  let record: BreedingRecordOut;
  let bodies: Record<string, unknown>[];
  let refuse: { status: number; detail: string } | null;

  beforeEach(() => {
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    document.documentElement.lang = "en";
    toastSuccess.mockClear();
    record = pending(40);
    bodies = [];
    refuse = null;
    server.use(
      http.get("/api/breeding", () =>
        HttpResponse.json({
          records: [record],
          candidate_availability: { eligible_doe_count: 0, eligible_buck_count: 0 },
          total: 1,
          limit: 50,
          offset: 0,
        }),
      ),
      http.post("/api/breeding/:recordId/ultrasound", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        bodies.push(body);
        if (refuse) {
          return HttpResponse.json({ detail: refuse.detail }, { status: refuse.status });
        }
        return HttpResponse.json({ ...record, outcome: "PENDING" });
      }),
    );
  });

  async function openScan() {
    const user = userEvent.setup();
    renderWithProviders(<BreedingPage />);
    await screen.findByText("Breeding records");
    const row = within(screen.getByRole("table")).getByText("G-041").closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Ultrasound result" }));
    const dialog = await screen.findByRole("dialog", { name: "Ultrasound result" });
    return { user, dialog };
  }

  it("groups the three answers under one labelled question with one name", async () => {
    const { dialog } = await openScan();
    const group = within(dialog).getByRole("group", { name: "Scan result *" });
    const radios = within(group).getAllByRole("radio");
    expect(radios.map((radio) => (radio as HTMLInputElement).value)).toEqual([
      "PREGNANT",
      "NOT_PREGNANT",
      "INCONCLUSIVE",
    ]);
    expect(new Set(radios.map((radio) => radio.getAttribute("name"))).size).toBe(1);
    expect(radios.every((radio) => !(radio as HTMLInputElement).checked)).toBe(true);
    // Nothing judged yet: no alert and no recheck or kid-count field.
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    expect(within(dialog).queryByLabelText("Check again on")).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId(/^scan-kid-count-/)).not.toBeInTheDocument();
  });

  it("posts only the final answer's fields after the answer changes twice", async () => {
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    expect(within(dialog).getByLabelText("Check again on")).toHaveValue(
      addDays(TODAY, RECHECK_DEFAULT_DAYS),
    );
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    expect(within(dialog).queryByLabelText("Check again on")).not.toBeInTheDocument();
    await user.click(within(dialog).getByTestId("scan-kid-count-2"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ result: "PREGNANT", date: TODAY, kid_count: 2 });
  });

  it("drops a chosen kid count when the final answer is Not sure", async () => {
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-3"));
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({
      result: "INCONCLUSIVE",
      date: TODAY,
      recheck_on: addDays(TODAY, RECHECK_DEFAULT_DAYS),
    });
  });

  it("does not let a Pregnant date error block a Not pregnant answer", async () => {
    // Day 25: before the planned day-32 check, after the earliest return to heat.
    record = pending(25);
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-1"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(
      await within(dialog).findByText(
        `Result date cannot be before ${formatDate(record.ultrasound_date)}`,
      ),
    ).toBeInTheDocument();
    expect(bodies).toEqual([]);

    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ result: "NOT_PREGNANT", date: TODAY });
  });

  it("asks for a check-again day after the scan", async () => {
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    const recheck = within(dialog).getByLabelText("Check again on");
    fireEvent.change(recheck, { target: { value: TODAY } });
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(
      await within(dialog).findByText("Check again on a day after the scan."),
    ).toBeInTheDocument();
    expect(recheck).toHaveAttribute("aria-invalid", "true");

    fireEvent.change(recheck, { target: { value: "" } });
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(await within(dialog).findByText("Choose the day to check again.")).toBeInTheDocument();
    expect(bodies).toEqual([]);
  });

  it("keeps the dialog and the answer when the server refuses a not-sure", async () => {
    refuse = {
      status: 409,
      detail:
        "A recheck was already planned after a scan on 2026-01-01 — record the next check's result, dated after it",
    };
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "Ultrasound result" })).toBeInTheDocument();
    expect(within(dialog).getByTestId("scan-result-INCONCLUSIVE")).toBeChecked();
    expect(toastSuccess).not.toHaveBeenCalled();
  });

  it("asks for the answer in Telugu on a Telugu screen", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <BreedingPage />
      </LanguageProvider>,
    );
    const table = await screen.findByRole("table");
    await user.click(
      await within(table).findByRole("button", { name: translate("te", "breeding.ultrasound.title") }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    await user.click(
      within(dialog).getByRole("button", { name: translate("te", "breeding.ultrasound.submit") }),
    );
    expect(await within(dialog).findByText("స్కాన్ ఫలితాన్ని ఎంచుకోండి.")).toBeInTheDocument();
    expect(bodies).toEqual([]);

    await user.click(within(dialog).getByRole("radio", { name: "ఖచ్చితంగా తెలియదు — మళ్లీ చూడాలి" }));
    expect(within(dialog).getByLabelText("మళ్లీ చూడాల్సిన తేదీ")).toHaveValue(
      addDays(TODAY, RECHECK_DEFAULT_DAYS),
    );
  });
});

/**
 * Verification round 2: the first planned check (day 32) is the floor for
 * Pregnant and Not sure on screen, as on the server
 * (first_planned_check_date), however a recheck moved the planned check.
 */
describe("breeding-04 (independent, round 2): the first planned check on screen", () => {
  let record: BreedingRecordOut;
  let bodies: Record<string, unknown>[];

  beforeEach(() => {
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    document.documentElement.lang = "en";
    toastSuccess.mockClear();
    record = pending(40);
    bodies = [];
    server.use(
      http.get("/api/breeding", () =>
        HttpResponse.json({
          records: [record],
          candidate_availability: { eligible_doe_count: 0, eligible_buck_count: 0 },
          total: 1,
          limit: 50,
          offset: 0,
        }),
      ),
      http.post("/api/breeding/:recordId/ultrasound", async ({ request }) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ ...record });
      }),
    );
  });

  /** A PENDING service ``daysAgo`` days old whose planned check is
   *  ``plannedDay`` days after it (null: a legacy row with none). */
  function served(daysAgo: number, plannedDay: number | null): BreedingRecordOut {
    const base = pending(daysAgo);
    return {
      ...base,
      ultrasound_date: plannedDay === null ? null : addDays(base.breeding_date, plannedDay),
    };
  }

  async function openScan() {
    const user = userEvent.setup();
    renderWithProviders(<BreedingPage />);
    await screen.findByText("Breeding records");
    const row = within(screen.getByRole("table")).getByText("G-041").closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Ultrasound result" }));
    const dialog = await screen.findByRole("dialog", { name: "Ultrasound result" });
    return { user, dialog };
  }

  function tooEarly(bred: string): string {
    return translate("en", "breeding.scan.validation.notSureTooEarly", {
      date: formatDate(addDays(bred, 32)),
      days: 32,
    });
  }

  it("a legacy record with no planned check: Not sure waits for day 32, Pregnant has no floor", async () => {
    record = served(20, null);
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(await within(dialog).findByText(tooEarly(record.breeding_date))).toBeInTheDocument();
    expect(bodies).toEqual([]);

    // The server keeps the pre-fix rule for such a row: no Pregnant floor.
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-1"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ result: "PREGNANT", date: TODAY, kid_count: 1 });
  });

  it("the scan date's earliest day follows the answer", async () => {
    record = served(40, 32);
    const { user, dialog } = await openScan();
    const date = within(dialog).getByLabelText("Result date *");
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    expect(date).toHaveAttribute("min", addDays(record.breeding_date, 32));
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    expect(date).toHaveAttribute("min", addDays(record.breeding_date, 32));
    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    expect(date).toHaveAttribute("min", record.breeding_date);
  });

  it("after a recheck, Not sure again before the recheck day is judged on day 32", async () => {
    // Not sure on day 33 planned the next check on day 47; today is day 40.
    record = served(40, 47);
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    expect(within(dialog).getByLabelText("Result date *")).toHaveAttribute(
      "min",
      addDays(record.breeding_date, 32),
    );
    const again = within(dialog).getByLabelText("Check again on");
    expect(again).toHaveValue(addDays(TODAY, RECHECK_DEFAULT_DAYS));
    expect(again).toHaveAttribute("min", addDays(TODAY, 1));
    expect(again).toHaveAttribute("max", addDays(record.breeding_date, 60));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({
      result: "INCONCLUSIVE",
      date: TODAY,
      recheck_on: addDays(TODAY, RECHECK_DEFAULT_DAYS),
    });
  });

  it("a too-early Not sure gives way to Not pregnant, which saves", async () => {
    // Day 20: before the planned check, after the earliest return to heat.
    record = served(20, 32);
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(await within(dialog).findByText(tooEarly(record.breeding_date))).toBeInTheDocument();
    expect(bodies).toEqual([]);

    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    await waitFor(() =>
      expect(within(dialog).queryByText(tooEarly(record.breeding_date))).not.toBeInTheDocument(),
    );
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ result: "NOT_PREGNANT", date: TODAY });
  });

  it("Not sure on day 59 checks again on day 60, the only day offered", async () => {
    record = served(59, 32);
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    const again = within(dialog).getByLabelText("Check again on");
    const day60 = addDays(record.breeding_date, 60);
    expect(again).toHaveValue(day60);
    expect(again).toHaveAttribute("min", day60);
    expect(again).toHaveAttribute("max", day60);
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ result: "INCONCLUSIVE", date: TODAY, recheck_on: day60 });
    expect(toastSuccess).toHaveBeenCalledWith(
      `Saved as not sure — check again on ${formatDate(day60)}.`,
      expect.anything(),
    );
  });

  it("says Not sure is too early in Telugu on a Telugu screen", async () => {
    record = served(20, 32);
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <BreedingPage />
      </LanguageProvider>,
    );
    const table = await screen.findByRole("table");
    await user.click(
      await within(table).findByRole("button", { name: translate("te", "breeding.ultrasound.title") }),
    );
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("radio", { name: "ఖచ్చితంగా తెలియదు — మళ్లీ చూడాలి" }));
    await user.click(
      within(dialog).getByRole("button", { name: translate("te", "breeding.ultrasound.submit") }),
    );
    const planned = formatDate(addDays(record.breeding_date, 32));
    expect(
      await within(dialog).findByText(
        `ఇది చాలా ముందే: ${planned}న (జత తర్వాత 32వ రోజు) జరిగే గర్భ పరీక్షకు ముందు ఏ స్కాన్‌లోనూ గర్భం తెలియదు.`,
      ),
    ).toBeInTheDocument();
    expect(bodies).toEqual([]);
  });
});
