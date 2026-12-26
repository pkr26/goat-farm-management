/**
 * The Medicines page, round-4 repair: a strength is the label's own figure.
 *
 * - The Add-medicine dialog says what the strength box takes (mg in 1 ml, a
 *   label's % w/v times 10) and shows each typed strength's % w/v beside it,
 *   so a 3 typed for a label's "3% w/v" reads 0.3% w/v against the label.
 * - The server's STRENGTH_MISMATCH refusal shows in the dialog in words, in
 *   English and Telugu, and the dialog stays open with the entry.
 * - The list shows each stored strength's % w/v beside its mg per ml.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { MedicineProductOut, MedicineRegisterOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import MedicinesPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/medicines",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

const { toastSuccess, toastError } = vi.hoisted(() => ({ toastSuccess: vi.fn(), toastError: vi.fn() }));
vi.mock("@/lib/toast", () => ({ toast: { success: toastSuccess, error: toastError } }));

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const TE = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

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

const LEVAMISOLE: MedicineProductOut = {
  id: 1,
  name: "Levamisole 3% drench",
  kind: "MEDICINE",
  route: "ORAL",
  composition: "Levamisole HCl 3% w/v",
  ingredients: [{ substance: "levamisole", mg_per_ml: 30 }],
  label_goat_meat_days: null,
  label_longest_meat_days: null,
  programmes: [],
  archived: false,
  substances: ["levamisole"],
  classes: ["IMIDAZOTHIAZOLE"],
  hold: { days: 4, rule: "TABLE", source_substance: "levamisole" },
  label_longest_exceeds_hold: false,
};
const IVERMECTIN: MedicineProductOut = {
  ...LEVAMISOLE,
  id: 2,
  name: "Ivermectin drench",
  composition: "Ivermectin 0.08% w/v",
  ingredients: [{ substance: "ivermectin", mg_per_ml: 0.8 }],
  substances: ["ivermectin"],
  classes: ["MACROCYCLIC_LACTONE"],
};
const NO_STRENGTH: MedicineProductOut = {
  ...LEVAMISOLE,
  id: 3,
  name: "Liver tonic",
  composition: "Herbal",
  ingredients: [],
  substances: [],
  classes: [],
  hold: null,
};

const REFUSAL = {
  detail:
    "The strength entered for levamisole (3 mg per ml) is not the label's " +
    "(3% w/v = 30 mg per ml): enter the strength in mg per ml (1% w/v is 10 mg per ml)",
  code: "VALIDATION_ERROR",
  reason: "STRENGTH_MISMATCH",
  params: { substance: "levamisole", typed: "3", stated: ["3% w/v"], mg_per_ml: ["30"] },
};

function register(products: MedicineProductOut[]): MedicineRegisterOut {
  return {
    products,
    substances: [],
    rules: {
      default_withdrawal_days: 28,
      off_label_factor: 1.5,
      unregistered_min_withdrawal_days: 28,
      anti_coccidial_unknown_hold_days: 116,
      prohibited_given_hold_days: 730,
      fmd_blemish_caution_days: 60,
      salicylanilide_repeat_min_days: 21,
      closantel_max_doses_per_year: 3,
      no_albendazole_females_from_months: 6,
      no_levamisole_from_gestation_day: 100,
      toltrazuril_manure_separate_days: 42,
      toltrazuril_manure_same_plot_years: 3,
      drench_weight_band_kg: 5,
      test_dip_min_goats: 5,
      test_dip_max_goats: 10,
      young_kid_own_weight_max_age_months: 2,
      max_course_days: 30,
      max_products_per_record: 4,
    },
    pairs: [],
    scours_pair_alternatives: ["levamisole", "ivermectin"],
  } as MedicineRegisterOut;
}

describe("MedicinesPage strengths (round-4 repair)", () => {
  let created: Record<string, unknown>[];

  beforeEach(() => {
    created = [];
    server.use(
      http.get("/api/health/medicines", () =>
        HttpResponse.json(register([LEVAMISOLE, IVERMECTIN, NO_STRENGTH])),
      ),
      http.post("/api/health/medicines", async ({ request }) => {
        const body = (await request.json()) as {
          name: string;
          ingredients?: { substance: string; mg_per_ml?: number }[];
        };
        created.push(body as Record<string, unknown>);
        if (body.ingredients?.some((item) => item.substance === "levamisole" && item.mg_per_ml === 3)) {
          return HttpResponse.json(REFUSAL, { status: 422 });
        }
        return HttpResponse.json({ ...LEVAMISOLE, id: 9, name: body.name }, { status: 201 });
      }),
      http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
    );
  });

  afterEach(() => {
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    toastSuccess.mockClear();
    toastError.mockClear();
  });

  it("shows each stored strength's % w/v beside its mg per ml", async () => {
    renderWithProviders(<MedicinesPage />);
    const levamisole = await screen.findByTestId("medicine-row-1");
    expect(levamisole).toHaveTextContent(
      `${EN("medicine.substance.levamisole")} 30 mg/ml (${EN("medicines.strengthPercent", { percent: "3" })})`,
    );
    expect(screen.getByTestId("medicine-row-2")).toHaveTextContent(
      `${EN("medicine.substance.ivermectin")} 0.8 mg/ml (${EN("medicines.strengthPercent", { percent: "0.08" })})`,
    );
    expect(screen.getByTestId("medicine-row-3")).not.toHaveTextContent("w/v");
  });

  it("says what the strength box takes and shows the typed strength's % w/v beside it", async () => {
    const user = userEvent.setup();
    renderWithProviders(<MedicinesPage />);
    await user.click(await screen.findByTestId("medicine-add"));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByTestId("medicine-strength-hint")).toHaveTextContent(
      EN("medicines.dialog.strengthHint"),
    );
    expect(EN("medicines.dialog.strengthHint")).toContain("3% w/v is 30 mg per ml");
    await user.click(within(dialog).getByTestId("medicine-ingredient-levamisole"));
    // Ticked, not typed: nothing to convert yet.
    expect(within(dialog).queryByTestId("medicine-strength-percent-levamisole")).toBeNull();
    const strength = within(dialog).getByTestId("medicine-strength-levamisole");
    await user.type(strength, "3");
    expect(within(dialog).getByTestId("medicine-strength-percent-levamisole")).toHaveTextContent(
      EN("medicines.strengthPercent", { percent: "0.3" }),
    );
    await user.type(strength, "0");
    expect(within(dialog).getByTestId("medicine-strength-percent-levamisole")).toHaveTextContent(
      EN("medicines.strengthPercent", { percent: "3" }),
    );
    await user.clear(strength);
    expect(within(dialog).queryByTestId("medicine-strength-percent-levamisole")).toBeNull();
  });

  it("shows the server's strength refusal in words and keeps the entry open", async () => {
    const user = userEvent.setup();
    renderWithProviders(<MedicinesPage />);
    await user.click(await screen.findByTestId("medicine-add"));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(EN("medicines.dialog.name")), "Levamisole 3% drench");
    await user.type(within(dialog).getByLabelText(EN("medicines.dialog.composition")), "Levamisole HCl 3% w/v");
    await user.click(within(dialog).getByTestId("medicine-ingredient-levamisole"));
    const strength = within(dialog).getByTestId("medicine-strength-levamisole");
    await user.type(strength, "3");
    await user.click(within(dialog).getByRole("button", { name: EN("medicines.dialog.save") }));
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toMatchObject({ ingredients: [{ substance: "levamisole", mg_per_ml: 3 }] });
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      EN("serverErrors.strengthMismatch", {
        substance: EN("medicine.substance.levamisole"),
        typed: "3",
        stated: "3% w/v (30 mg/ml)",
      }),
    );
    expect(toastSuccess).not.toHaveBeenCalled();
    // The owner corrects it to the label's mg per ml, and it saves.
    await user.clear(strength);
    await user.type(strength, "30");
    await user.click(within(dialog).getByRole("button", { name: EN("medicines.dialog.save") }));
    await waitFor(() => expect(created).toHaveLength(2));
    expect(created[1]).toMatchObject({ ingredients: [{ substance: "levamisole", mg_per_ml: 30 }] });
    await waitFor(() => expect(toastSuccess).toHaveBeenCalledWith(EN("medicines.saved")));
  });

  it("renders the hint, the % w/v and the refusal in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <MedicinesPage />
      </LanguageProvider>,
    );
    expect(await screen.findByTestId("medicine-row-1")).toHaveTextContent(
      TE("medicines.strengthPercent", { percent: "3" }),
    );
    await user.click(await screen.findByTestId("medicine-add"));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByTestId("medicine-strength-hint")).toHaveTextContent(
      TE("medicines.dialog.strengthHint"),
    );
    await user.type(within(dialog).getByLabelText(TE("medicines.dialog.name")), "Levamisole 3% drench");
    await user.type(within(dialog).getByLabelText(TE("medicines.dialog.composition")), "Levamisole HCl 3% w/v");
    await user.click(within(dialog).getByTestId("medicine-ingredient-levamisole"));
    await user.type(within(dialog).getByTestId("medicine-strength-levamisole"), "3");
    expect(within(dialog).getByTestId("medicine-strength-percent-levamisole")).toHaveTextContent(
      TE("medicines.strengthPercent", { percent: "0.3" }),
    );
    await user.click(within(dialog).getByRole("button", { name: TE("medicines.dialog.save") }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      TE("serverErrors.strengthMismatch", {
        substance: TE("medicine.substance.levamisole"),
        typed: "3",
        stated: "3% w/v (30 mg/ml)",
      }),
    );
  });
});
