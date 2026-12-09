/**
 * Breeding page — a pregnancy from an off-farm or unrecorded service
 * (breeding-01). A doe bought already pregnant at the market, or covered by
 * the seller's or a neighbour's buck, is recorded pregnant from an estimated
 * service date: the dialog turns what the crew knows into that date, shows
 * the expected kidding, her gestation day and where she goes, sends the
 * record, and keeps a manager to the case the server allows (a doe bought in
 * kid, no herd buck named). The register marks the estimated date.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { enumLabel } from "@/lib/enum-labels";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BreedingPage from "./page";

let searchParams = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/breeding",
  useSearchParams: () => searchParams,
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

type User = ReturnType<typeof userEvent.setup>;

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
/** Q-7 came from the Nizamabad market ten days ago and is still in quarantine. */
const BOUGHT = addDays(TODAY, -10);
const QUARANTINED = {
  id: 11,
  tag_number: "Q-7",
  name: null,
  age_months: 24,
  latest_weight_kg: 28,
  purchase_date: BOUGHT,
  current_bucket: "QUARANTINE",
};
/** F-3 has been on the farm for years: no purchase date on record. */
const HOME_DOE = {
  id: 12,
  tag_number: "F-3",
  name: null,
  age_months: 40,
  latest_weight_kg: 32,
  purchase_date: null,
  current_bucket: "FOUNDATION",
};
const HERD_BUCK = { id: 30, tag_number: "B-9", name: null, age_months: 36, latest_weight_kg: 40 };

const ESTIMATED: BreedingRecordOut = {
  id: 7,
  doe_id: 11,
  buck_id: null,
  semen_sire_name: null,
  breeding_date: addDays(BOUGHT, -61),
  method: "NATURAL",
  heat_cycle_number: 1,
  ultrasound_date: BOUGHT,
  ultrasound_result_date: BOUGHT,
  ultrasound_done: true,
  pregnant: true,
  kid_count_detected: 2,
  expected_kidding_date: addDays(BOUGHT, 89),
  outcome: "CONFIRMED_PREGNANT",
  loss_date: null,
  loss_cause: null,
  loss_notes: null,
  loss_recorded_by_id: null,
  loss_recorded_at: null,
  created_at: "2026-01-01T00:00:00Z",
  has_kidding: false,
  doe_tag: "Q-7",
  buck_tag: null,
  service_origin: "EXTERNAL",
  service_date_estimated: true,
  external_sire_note: "Seller's black buck",
  external_sire_breed: "Osmanabadi",
};

describe("BreedingPage — pregnancy from an off-farm or unrecorded service", () => {
  let postBody: Record<string, unknown> | null;
  let candidateKinds: string[];

  beforeEach(() => {
    searchParams = new URLSearchParams();
    postBody = null;
    candidateKinds = [];
    server.use(
      http.get("/api/breeding", () =>
        HttpResponse.json({
          records: [ESTIMATED],
          candidate_availability: { eligible_doe_count: 1, eligible_buck_count: 1 },
          total: 1,
          limit: 50,
          offset: 0,
        }),
      ),
      http.get("/api/breeding/candidates", ({ request }) => {
        const params = new URL(request.url).searchParams;
        const kind = params.get("kind") ?? "";
        candidateKinds.push(kind);
        const rows =
          kind === "pregnancy_record"
            ? [QUARANTINED, HOME_DOE].filter(
                (row) => !params.get("q") || row.tag_number.includes(params.get("q") ?? ""),
              )
            : // breeding-fu-01: the owner's herd-sire picker asks for every male
              // in the herd on the estimate, not the mating candidates.
              kind === "herd_sire_of_record"
              ? [HERD_BUCK]
              : [];
        return HttpResponse.json({ candidates: rows, total: rows.length, limit: 50, offset: 0 });
      }),
      http.post("/api/breeding/unrecorded-service", async ({ request }) => {
        postBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ ...ESTIMATED, id: 99 }, { status: 201 });
      }),
    );
  });

  afterEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  async function openDialog() {
    const user = userEvent.setup();
    renderWithProviders(<BreedingPage />);
    await user.click(await screen.findByTestId("record-pregnancy-open"));
    const dialog = await screen.findByRole("dialog", {
      name: translate("en", "breeding.pregnancy.title"),
    });
    return { user, dialog };
  }

  async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
    await user.click(trigger);
    await user.click(await screen.findByRole("option", { name }));
  }

  function setInput(dialog: HTMLElement, testId: string, value: string) {
    fireEvent.change(within(dialog).getByTestId(testId), { target: { value } });
  }

  it("turns the seller's months into a service date and records a doe bought in kid", async () => {
    const { user, dialog } = await openDialog();
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /Q-7/);
    expect(candidateKinds).toContain("pregnancy_record");
    setInput(dialog, "pregnancy-confirmed-on", BOUGHT);
    // Months pregnant is the default mode: 2 months = 61 days before the check.
    setInput(dialog, "pregnancy-months", "2");
    const estimate = addDays(BOUGHT, -61);
    const preview = await within(dialog).findByTestId("pregnancy-preview");
    expect(within(preview).getByTestId("pregnancy-estimate")).toHaveTextContent(
      translate("en", "breeding.pregnancy.preview.estimate", { date: formatDate(estimate) }),
    );
    expect(within(preview).getByTestId("pregnancy-ekd")).toHaveTextContent(
      translate("en", "breeding.pregnancy.preview.expectedKidding", {
        date: formatDate(addDays(estimate, 150)),
      }),
    );
    expect(within(preview).getByTestId("pregnancy-gestation-day")).toHaveTextContent(
      translate("en", "breeding.pregnancy.preview.gestationDay", { day: 71 }),
    );
    // In quarantine she stays put: the release places her.
    expect(preview).toHaveAttribute("data-bucket", "QUARANTINE");
    expect(within(preview).getByTestId("pregnancy-placement")).toHaveTextContent(
      translate("en", "breeding.pregnancy.preview.staysInQuarantine"),
    );

    fireEvent.change(within(dialog).getByTestId("pregnancy-kid-count"), {
      target: { value: "2" },
    });
    setInput(dialog, "pregnancy-sire-note", "Seller's black buck");
    setInput(dialog, "pregnancy-sire-breed", "Osmanabadi");
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() =>
      expect(postBody).toEqual({
        doe_id: 11,
        estimated_service_date: estimate,
        confirmed_on: BOUGHT,
        kid_count: 2,
        external_sire_note: "Seller's black buck",
        external_sire_breed: "Osmanabadi",
      }),
    );
  });

  it("works out the same date from a service date, an expected kidding or a scan's foetal age", async () => {
    const { user, dialog } = await openDialog();
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /F-3/);
    setInput(dialog, "pregnancy-confirmed-on", TODAY);
    const estimate = addDays(TODAY, -110);
    const shows = async () =>
      expect(await within(dialog).findByTestId("pregnancy-estimate")).toHaveTextContent(
        formatDate(estimate),
      );

    await user.click(within(dialog).getByTestId("pregnancy-mode-serviceDate"));
    setInput(dialog, "pregnancy-service-date", estimate);
    await shows();
    // Out of quarantine she moves now, to the pen of her gestation day (110).
    expect(within(dialog).getByTestId("pregnancy-preview")).toHaveAttribute(
      "data-bucket",
      "PREGNANCY_LATE",
    );
    expect(within(dialog).getByTestId("pregnancy-placement")).toHaveTextContent(
      translate("en", "breeding.pregnancy.preview.movesTo", {
        bucket: enumLabel("bucket", "PREGNANCY_LATE", "en"),
      }),
    );

    await user.click(within(dialog).getByTestId("pregnancy-mode-expectedKidding"));
    setInput(dialog, "pregnancy-expected-kidding", addDays(estimate, 150));
    await shows();

    await user.click(within(dialog).getByTestId("pregnancy-mode-foetalAge"));
    setInput(dialog, "pregnancy-foetal-age", "110");
    await shows();

    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() =>
      expect(postBody).toEqual({
        doe_id: 12,
        estimated_service_date: estimate,
        confirmed_on: TODAY,
      }),
    );
  });

  it("refuses a confirmation too soon after the service without posting", async () => {
    const { user, dialog } = await openDialog();
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /F-3/);
    await user.click(within(dialog).getByTestId("pregnancy-mode-foetalAge"));
    setInput(dialog, "pregnancy-foetal-age", "10");
    expect(await within(dialog).findByTestId("pregnancy-estimate-error")).toHaveTextContent(
      translate("en", "breeding.pregnancy.validation.tooSoonToConfirm", { days: 25 }),
    );
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    expect(postBody).toBeNull();
  });

  it("lets the owner name a herd buck, listed as of the estimated date", async () => {
    const { user, dialog } = await openDialog();
    candidateKinds = [];
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /F-3/);
    setInput(dialog, "pregnancy-months", "3");
    await user.click(within(dialog).getByTestId("pregnancy-sire-herd"));
    await pickOption(user, within(dialog).getByRole("button", { name: "Herd buck *" }), /B-9/);
    expect(candidateKinds).toContain("herd_sire_of_record");
    expect(candidateKinds).not.toContain("buck");
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    const estimate = addDays(TODAY, -91);
    await waitFor(() =>
      expect(postBody).toEqual({
        doe_id: 12,
        estimated_service_date: estimate,
        confirmed_on: TODAY,
        buck_id: 30,
      }),
    );
  });

  it("keeps a manager to a doe bought already pregnant, with no herd buck", async () => {
    server.use(
      permissionsHandler(["breeding.view", "breeding.manage", "animals.view", "kidding.view"]),
    );
    const { user, dialog } = await openDialog();
    expect(within(dialog).queryByTestId("pregnancy-sire-herd")).not.toBeInTheDocument();

    // A doe with no purchase date: the owner's decision.
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /F-3/);
    setInput(dialog, "pregnancy-months", "2");
    expect(await within(dialog).findByTestId("pregnancy-owner-only")).toHaveTextContent(
      translate("en", "breeding.pregnancy.ownerOnly"),
    );
    expect(within(dialog).getByTestId("pregnancy-submit")).toBeDisabled();

    // The doe bought ten days ago, served before she came: allowed.
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /Q-7/);
    setInput(dialog, "pregnancy-confirmed-on", BOUGHT);
    await waitFor(() =>
      expect(within(dialog).queryByTestId("pregnancy-owner-only")).not.toBeInTheDocument(),
    );
    // A service after her purchase is not.
    await user.click(within(dialog).getByTestId("pregnancy-mode-serviceDate"));
    setInput(dialog, "pregnancy-service-date", addDays(BOUGHT, 1));
    setInput(dialog, "pregnancy-confirmed-on", TODAY);
    expect(await within(dialog).findByTestId("pregnancy-owner-only")).toBeInTheDocument();
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    expect(postBody).toBeNull();
  });

  it("marks an estimated date in the register and names the off-farm buck", async () => {
    renderWithProviders(<BreedingPage />);
    const badges = await screen.findAllByTestId("breeding-estimated-badge");
    expect(badges.length).toBeGreaterThan(0);
    expect(badges[0]).toHaveTextContent(translate("en", "breeding.pregnancy.estimatedBadge"));
    const sires = screen.getAllByTestId("breeding-sire");
    expect(sires[0]).toHaveAttribute("data-sire-kind", "offFarm");
    // breeding-fu-02: a named sire the app has no record of (an off-farm
    // buck, or a farm buck sold before go-live) is "not in records".
    expect(sires[0]).toHaveTextContent(
      `${translate("en", "breeding.sire.notInRecords", { noun: "Buck", note: "Seller's black buck" })} · Osmanabadi`,
    );
    expect(sires[0]).toHaveTextContent("Buck not in records: Seller's black buck · Osmanabadi");
  });

  it("opens from the animal profile's link with the doe chosen", async () => {
    searchParams = new URLSearchParams({ record_pregnancy: "11", tag: "Q-7" });
    renderWithProviders(<BreedingPage />);
    const dialog = await screen.findByRole("dialog", {
      name: translate("en", "breeding.pregnancy.title"),
    });
    await waitFor(() =>
      expect(within(dialog).getByRole("button", { name: "Doe *" })).toHaveTextContent("Q-7"),
    );
    fireEvent.change(within(dialog).getByTestId("pregnancy-confirmed-on"), {
      target: { value: BOUGHT },
    });
    fireEvent.change(within(dialog).getByTestId("pregnancy-months"), { target: { value: "1" } });
    expect(await within(dialog).findByTestId("pregnancy-placement")).toHaveTextContent(
      translate("en", "breeding.pregnancy.preview.staysInQuarantine"),
    );
  });

  it("speaks Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <BreedingPage />
      </LanguageProvider>,
    );
    await user.click(await screen.findByTestId("record-pregnancy-open"));
    expect(
      await screen.findByRole("dialog", { name: translate("te", "breeding.pregnancy.title") }),
    ).toBeInTheDocument();
    expect(translate("te", "breeding.pregnancy.title")).not.toBe(
      translate("en", "breeding.pregnancy.title"),
    );
  });
});
