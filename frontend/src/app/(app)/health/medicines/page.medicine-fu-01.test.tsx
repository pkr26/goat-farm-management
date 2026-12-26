/**
 * medicine-fu-01 (F17, F05): the Medicines page names each prescription
 * medicine with an antibiotic's AMEG category, the goat withdrawal floors,
 * the farm's tick drug with the failures that set it (each linking to its
 * check) and the latest tick checks; its acaricide procedure (P5) has the
 * eleven steps; India's animal-use bans cannot be ticked as ingredients.
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { MedicineRegisterOut, TickCheckListOut } from "@/api/generated/models";
import { formatDate } from "@/lib/format";
import { translate } from "@/lib/i18n";
import { ACARICIDE_PROCEDURE_STEPS } from "@/lib/medicines";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import MedicinesPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/medicines",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);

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

const REGISTER = {
  products: [],
  substances: [
    { code: "oxytetracycline", classes: ["ANTIBIOTIC"], prohibited: false, withdrawal_days: { ANY: 28 }, importance: "D", prescription: true, floor_days: {} },
    { code: "enrofloxacin", classes: ["ANTIBIOTIC"], prohibited: false, withdrawal_days: { ANY: 28 }, importance: "B", prescription: true, floor_days: {} },
    { code: "meloxicam", classes: ["NSAID"], prohibited: false, withdrawal_days: { ANY: 28 }, importance: null, prescription: true, floor_days: {} },
    { code: "imidocarb", classes: ["TICK_FEVER"], prohibited: false, withdrawal_days: {}, importance: null, prescription: true, floor_days: { INJECTION: 320 } },
    { code: "deltamethrin", classes: ["PYRETHROID"], prohibited: false, withdrawal_days: {}, importance: null, prescription: false, floor_days: { TOPICAL: 20 } },
    { code: "diclofenac", classes: ["PROHIBITED"], prohibited: true, withdrawal_days: {}, importance: null, prescription: false, floor_days: {} },
  ],
  rules: {
    default_withdrawal_days: 28, off_label_factor: 1.5, unregistered_min_withdrawal_days: 28,
    anti_coccidial_unknown_hold_days: 116, prohibited_given_hold_days: 730, fmd_blemish_caution_days: 60,
    salicylanilide_repeat_min_days: 21, closantel_max_doses_per_year: 3, no_albendazole_females_from_months: 6,
    no_levamisole_from_gestation_day: 100, toltrazuril_manure_separate_days: 42, toltrazuril_manure_same_plot_years: 3,
    drench_weight_band_kg: 5, test_dip_min_goats: 5, test_dip_max_goats: 10, young_kid_own_weight_max_age_months: 2,
    max_course_days: 30, max_products_per_record: 4,
  },
  pairs: [],
  scours_pair_alternatives: ["levamisole", "ivermectin"],
  tick_drug: {
    drug: "AMITRAZ",
    failures: [{ cls: "PYRETHROID", substance: "deltamethrin", on: "2027-03-08", check_id: 4 }],
  },
} as unknown as MedicineRegisterOut;

const CHECKS: TickCheckListOut = {
  checks: [
    {
      id: 5, bucket: null, purchase_batch_id: 12, treated_on: "2027-04-01", substances: ["amitraz"],
      classes: ["FORMAMIDINE"], answer: "COUNTED", recheck_from: "2027-04-06", recheck_to: "2027-04-08",
      result: null, unclear_reason: null, efficacy_percent: null, counted_on: null, voided: false, task_status: "PENDING",
    },
    {
      id: 4, bucket: "FOUNDATION", purchase_batch_id: null, treated_on: "2027-03-01", substances: ["deltamethrin"],
      classes: ["PYRETHROID"], answer: "COUNTED", recheck_from: "2027-03-06", recheck_to: "2027-03-08",
      result: "FAILED", unclear_reason: null, efficacy_percent: 40, counted_on: "2027-03-08", voided: false, task_status: "DONE",
    },
  ],
  total: 2,
  limit: 20,
  offset: 0,
};

beforeEach(() => {
  server.use(
    http.get("/api/health/medicines", () => HttpResponse.json(REGISTER)),
    http.get("/api/health/tick-checks", () => HttpResponse.json(CHECKS)),
  );
});

describe("F17: the Medicines page's prescriptions, floors and tick checks", () => {
  it("lists the prescription medicines with each antibiotic's category, and the floors", async () => {
    const user = userEvent.setup();
    renderWithProviders(<MedicinesPage />);
    const reference = await screen.findByTestId("medicines-reference");
    await user.click(within(reference).getByText(EN("medicines.reference.title")));
    expect(screen.getByTestId("medicines-prescription-enrofloxacin")).toHaveTextContent(
      `${EN("medicine.substance.enrofloxacin")}: ${EN("medicines.reference.category.B")}`,
    );
    expect(screen.getByTestId("medicines-prescription-oxytetracycline")).toHaveTextContent(
      EN("medicines.reference.category.D"),
    );
    expect(screen.getByTestId("medicines-prescription-meloxicam")).toHaveTextContent(EN("medicine.substance.meloxicam"));
    expect(screen.queryByTestId("medicines-prescription-deltamethrin")).toBeNull();
    expect(screen.getByTestId("medicines-floor-imidocarb-INJECTION")).toHaveTextContent(
      EN("medicines.reference.floor", { substance: `${EN("medicine.substance.imidocarb")} (INJECTION)`, days: 320 }),
    );
    expect(screen.getByTestId("medicines-floor-deltamethrin-TOPICAL")).toHaveTextContent("20");
    // F05: the acaricide procedure from its constant.
    expect(within(screen.getByTestId("medicines-reference-acaricide")).getAllByRole("listitem")).toHaveLength(
      ACARICIDE_PROCEDURE_STEPS,
    );
  });

  it("names the farm's tick drug with the failure that set it, and lists the tick checks with links", async () => {
    renderWithProviders(<MedicinesPage />);
    expect(await screen.findByTestId("medicines-tick-drug")).toHaveTextContent(EN("health.medicine.tickDrug.AMITRAZ"));
    const failure = screen.getByTestId("medicines-tick-failure-4");
    expect(failure).toHaveTextContent(
      EN("medicines.tickFailure", { drug: EN("medicine.substance.deltamethrin"), date: formatDate("2027-03-08") }),
    );
    expect(failure).toHaveAttribute("href", "/health/tick-checks/4");
    const table = await screen.findByTestId("medicines-tick-checks");
    const pending = within(table).getByTestId("medicines-tick-check-5");
    expect(pending).toHaveTextContent(EN("tickCheck.batch", { id: 12 }));
    expect(pending).toHaveTextContent(EN("tickCheck.pending", { from: formatDate("2027-04-06"), to: formatDate("2027-04-08") }));
    const failed = within(table).getByTestId("medicines-tick-check-4");
    expect(failed).toHaveTextContent(EN("tickCheck.resultShort.FAILED"));
    expect(within(failed).getByText(EN("tickCheck.resultShort.FAILED"))).toHaveAttribute("data-tone", "destructive");
    expect(within(table).getByTestId("medicines-tick-check-open-4")).toHaveAttribute("href", "/health/tick-checks/4");
  });

  it("refuses India's animal-use bans as ingredients", async () => {
    const user = userEvent.setup();
    renderWithProviders(<MedicinesPage />);
    await user.click(await screen.findByTestId("medicine-add"));
    expect(await screen.findByTestId("medicine-ingredient-diclofenac")).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByTestId("medicine-ingredient-nimesulide")).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByTestId("medicine-ingredient-amoxicillin")).not.toHaveAttribute("aria-disabled", "true");
  });
});
