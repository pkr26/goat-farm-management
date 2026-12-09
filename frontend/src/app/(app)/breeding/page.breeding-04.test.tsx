/**
 * breeding-04 phase A (UI-024): the pregnancy check asks for an explicit
 * answer — Pregnant, Not pregnant, or Not sure, check again — with nothing
 * pre-selected (GOV.UK Design System, Radios: do not pre-select).
 *
 * Before: one "Pregnant — confirmed" checkbox that started unticked, so a
 * save made without touching it posted pregnant=false, closed the service
 * FAILED, ran the cull check and reopened the doe for breeding; and the
 * dialog opened already showing a red date error for a recent service.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { RECHECK_DEFAULT_DAYS, RECHECK_LATEST_GESTATION_DAY } from "@/lib/pregnancy-recheck";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";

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

function pending(daysAgo: number, overrides: Partial<BreedingRecordOut> = {}): BreedingRecordOut {
  const bred = addDays(TODAY, -daysAgo);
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

describe("breeding-04: the scan result is an explicit choice", () => {
  let record: BreedingRecordOut;
  let bodies: Record<string, unknown>[];

  beforeEach(() => {
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    document.documentElement.lang = "en";
    toastSuccess.mockClear();
    record = pending(35);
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
        const body = (await request.json()) as Record<string, unknown>;
        bodies.push(body);
        return HttpResponse.json({ ...record, ultrasound_date: body.recheck_on ?? record.ultrasound_date });
      }),
    );
  });

  async function openScan() {
    const user = userEvent.setup();
    renderWithProviders(<BreedingPage />);
    await screen.findByText("Breeding records");
    const row = within(screen.getByRole("table")).getByText("G-010").closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Ultrasound result" }));
    const dialog = await screen.findByRole("dialog", { name: "Ultrasound result" });
    return { user, dialog };
  }

  it("saving the untouched dialog posts nothing and asks for the result", async () => {
    const { user, dialog } = await openScan();
    const radios = within(dialog).getAllByRole("radio");
    expect(radios.map((radio) => radio.getAttribute("value"))).toEqual(
      expect.arrayContaining(["PREGNANT", "NOT_PREGNANT", "INCONCLUSIVE"]),
    );
    for (const value of ["PREGNANT", "NOT_PREGNANT", "INCONCLUSIVE"]) {
      expect(within(dialog).getByTestId(`scan-result-${value}`)).not.toBeChecked();
    }

    await user.click(within(dialog).getByRole("button", { name: "Save result" }));

    expect(await within(dialog).findByText("Choose the scan result.")).toBeInTheDocument();
    expect(bodies).toEqual([]);
    expect(screen.getByRole("dialog", { name: "Ultrasound result" })).toBeInTheDocument();
  });

  it("opens with no error, even for a service only days old", async () => {
    record = pending(5);
    const { dialog } = await openScan();
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Save result" })).toBeEnabled();
  });

  it("Pregnant needs a kid count, with nothing pre-filled", async () => {
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    const counts = within(dialog).getAllByTestId(/^scan-kid-count-/);
    expect(counts).toHaveLength(4);
    for (const count of counts) expect(count).not.toBeChecked();
    // The not-pregnant explainer belongs to Not pregnant only.
    expect(within(dialog).queryByTestId("scan-negative-explainer")).not.toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(await within(dialog).findByText("Select the detected kid count")).toBeInTheDocument();
    expect(bodies).toEqual([]);

    await user.click(within(dialog).getByTestId("scan-kid-count-1"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ result: "PREGNANT", date: TODAY, kid_count: 1 });
  });

  it("Not pregnant posts the explicit result and shows the observability explainer", async () => {
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    expect(within(dialog).getByTestId("scan-negative-explainer")).toBeInTheDocument();
    expect(within(dialog).queryByTestId(/^scan-kid-count-/)).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ result: "NOT_PREGNANT", date: TODAY });
  });

  it("Not sure plans a check 14 days on and posts INCONCLUSIVE", async () => {
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    const recheck = within(dialog).getByLabelText("Check again on");
    expect(recheck).toHaveValue(addDays(TODAY, RECHECK_DEFAULT_DAYS));
    expect(within(dialog).queryByTestId("scan-negative-explainer")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({
      result: "INCONCLUSIVE",
      date: TODAY,
      recheck_on: addDays(TODAY, RECHECK_DEFAULT_DAYS),
    });
    await waitFor(() =>
      expect(toastSuccess).toHaveBeenCalledWith(
        `Saved as not sure — check again on ${formatDate(addDays(TODAY, RECHECK_DEFAULT_DAYS))}.`,
        expect.anything(),
      ),
    );
  });

  it("moves the recheck with the scan date until the worker picks a day", async () => {
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    const scanDate = within(dialog).getByLabelText("Result date *");
    const recheck = within(dialog).getByLabelText("Check again on");
    fireEvent.change(scanDate, { target: { value: addDays(TODAY, -2) } });
    expect(recheck).toHaveValue(addDays(TODAY, RECHECK_DEFAULT_DAYS - 2));

    // A day the worker chose is never moved for them.
    fireEvent.change(recheck, { target: { value: addDays(TODAY, 10) } });
    fireEvent.change(scanDate, { target: { value: TODAY } });
    expect(recheck).toHaveValue(addDays(TODAY, 10));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({
      result: "INCONCLUSIVE",
      date: TODAY,
      recheck_on: addDays(TODAY, 10),
    });
  });

  it("forgets a kid count when the answer moves away from Pregnant", async () => {
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-3"));
    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    for (const count of within(dialog).getAllByTestId(/^scan-kid-count-/)) {
      expect(count).not.toBeChecked();
    }
  });

  it("caps the recheck at day 60 after the service", async () => {
    record = pending(52);
    const cap = addDays(record.breeding_date, RECHECK_LATEST_GESTATION_DAY);
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    const recheck = within(dialog).getByLabelText("Check again on");
    expect(recheck).toHaveValue(cap);

    await user.clear(recheck);
    await user.type(recheck, addDays(cap, 1));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(
      await within(dialog).findByText(
        `Check again no later than ${formatDate(cap)} (day ${RECHECK_LATEST_GESTATION_DAY} after the service).`,
      ),
    ).toBeInTheDocument();
    expect(bodies).toEqual([]);
  });

  it("refuses Not sure from day 60, when a scan can tell", async () => {
    record = pending(RECHECK_LATEST_GESTATION_DAY);
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(
      await within(dialog).findByText(
        `By day ${RECHECK_LATEST_GESTATION_DAY} a scan can tell — choose Pregnant or Not pregnant.`,
      ),
    ).toBeInTheDocument();
    expect(bodies).toEqual([]);
  });

  it("refuses Not sure before the planned check, which is itself the next look", async () => {
    // Verification round 1: a "not sure" before day 32 used to close the
    // day-32 check unperformed, and from an earlier scan or a chosen earlier
    // check-again day it planned a check before day 32, from which a pregnant
    // result was then accepted.
    record = pending(20);
    const firstCheck = addDays(record.breeding_date, 32);
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    expect(within(dialog).getByLabelText("Result date *")).toHaveAttribute("min", firstCheck);
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(
      await within(dialog).findByText(
        `Too early: no scan can tell before the pregnancy check on ${formatDate(firstCheck)} (day 32 after the service).`,
      ),
    ).toBeInTheDocument();
    expect(bodies).toEqual([]);

    // A doe seen back in heat is still recorded as not pregnant on the day seen.
    await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ result: "NOT_PREGNANT", date: TODAY });
  });

  it("accepts Not sure on the planned check day, with the next check after the scan", async () => {
    record = pending(32);
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-INCONCLUSIVE"));
    expect(within(dialog).getByLabelText("Check again on")).toHaveAttribute(
      "min",
      addDays(TODAY, 1),
    );
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({
      result: "INCONCLUSIVE",
      date: TODAY,
      recheck_on: addDays(TODAY, RECHECK_DEFAULT_DAYS),
    });
  });

  it("after a recheck, takes Pregnant from the first planned check, not the recheck day", async () => {
    // Not sure on day 33 planned a recheck on day 47; the vet sees the
    // pregnancy on day 38. Before day 32 a pregnant result is still refused.
    record = pending(40, { ultrasound_date: addDays(TODAY, 7) });
    const firstCheck = addDays(record.breeding_date, 32);
    const { user, dialog } = await openScan();
    await user.click(within(dialog).getByTestId("scan-result-PREGNANT"));
    await user.click(within(dialog).getByTestId("scan-kid-count-2"));
    const scanDate = within(dialog).getByLabelText("Result date *");
    expect(scanDate).toHaveAttribute("min", firstCheck);

    fireEvent.change(scanDate, { target: { value: addDays(firstCheck, -1) } });
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    expect(
      await within(dialog).findByText(`Result date cannot be before ${formatDate(firstCheck)}`),
    ).toBeInTheDocument();
    expect(bodies).toEqual([]);

    fireEvent.change(scanDate, { target: { value: addDays(TODAY, -2) } });
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ result: "PREGNANT", date: addDays(TODAY, -2), kid_count: 2 });
  });

  it("names the three answers in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <BreedingPage />
      </LanguageProvider>,
    );
    const table = await screen.findByRole("table");
    await user.click(
      await within(table).findByRole("button", { name: te["breeding.ultrasound.title"] }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("గర్భం ఉంది")).toBeInTheDocument();
    expect(within(dialog).getByText("గర్భం లేదు")).toBeInTheDocument();
    expect(within(dialog).getByText("ఖచ్చితంగా తెలియదు — మళ్లీ చూడాలి")).toBeInTheDocument();
    expect(en["breeding.scan.result.notSure"]).toBe("Not sure — check again");
  });
});
