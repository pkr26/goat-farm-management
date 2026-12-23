/**
 * The farm's Medicines page (medicine-register).
 *
 * - The list shows each product's sale hold and its basis, the "ask the vet"
 *   nudge when the label holds another animal longer, archives a product
 *   (never edits it) and shows archived products on request.
 * - Adding one: the label's goat value, a nil value only with its tick, the
 *   banned ingredients that cannot be ticked, a vaccine's programmes from
 *   the seeded templates, and the server's duplicate refusal in words.
 * - A viewer without health.manage sees the list and the procedure only.
 * - The reference card lists the refused drugs and the procedures (P1, P4,
 *   P5, P6); the page renders in Telugu from the catalog.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { MedicineProductOut, MedicineRegisterOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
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

const PANACUR: MedicineProductOut = {
  id: 1,
  name: "Panacur 2.5%",
  kind: "MEDICINE",
  route: "ORAL",
  composition: "Fenbendazole 25 mg/ml",
  ingredients: [{ substance: "fenbendazole", mg_per_ml: 25 }],
  label_goat_meat_days: null,
  label_longest_meat_days: 14,
  programmes: [],
  archived: false,
  substances: ["fenbendazole"],
  classes: ["BENZIMIDAZOLE"],
  hold: { days: 16, rule: "TABLE", source_substance: "fenbendazole" },
  label_longest_exceeds_hold: false,
};
const LONG_LABEL: MedicineProductOut = {
  ...PANACUR,
  id: 2,
  name: "Closicare",
  ingredients: [{ substance: "closantel", mg_per_ml: 50 }],
  substances: ["closantel"],
  hold: { days: 56, rule: "TABLE", source_substance: "closantel" },
  label_longest_meat_days: 107,
  label_longest_exceeds_hold: true,
};
const ARCHIVED: MedicineProductOut = { ...PANACUR, id: 3, name: "Old Panacur", archived: true };

function register(products: MedicineProductOut[]): MedicineRegisterOut {
  return {
    products,
    substances: [
      {
        code: "fenbendazole",
        classes: ["BENZIMIDAZOLE"],
        prohibited: false,
        withdrawal_days: { ORAL: 16 },
        dose_mg_per_kg: 10,
      },
      { code: "chloramphenicol", classes: ["PROHIBITED"], prohibited: true, withdrawal_days: {} },
      { code: "colistin", classes: ["PROHIBITED"], prohibited: true, withdrawal_days: {} },
    ],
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

describe("MedicinesPage", () => {
  let created: Record<string, unknown>[];
  let archived: number[];
  let listed: string[];

  beforeEach(() => {
    created = [];
    archived = [];
    listed = [];
    server.use(
      http.get("/api/health/medicines", ({ request }) => {
        const archivedToo = new URL(request.url).searchParams.get("include_archived") === "true";
        listed.push(archivedToo ? "all" : "active");
        const products = [PANACUR, LONG_LABEL, ...(archivedToo ? [ARCHIVED] : [])].filter(
          (product) => !archived.includes(product.id),
        );
        return HttpResponse.json(register(products));
      }),
      http.post("/api/health/medicines", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        created.push(body);
        if (body.name === "Panacur 2.5%") {
          return HttpResponse.json(
            {
              detail: "An active medicine with this name is already on the farm's list",
              code: "CONFLICT",
            },
            { status: 409 },
          );
        }
        return HttpResponse.json({ ...PANACUR, id: 9, name: body.name }, { status: 201 });
      }),
      http.post("/api/health/medicines/:productId/archive", ({ params }) => {
        archived.push(Number(params.productId));
        return HttpResponse.json({ ...PANACUR, id: Number(params.productId), archived: true });
      }),
      http.get("/api/health/schedule-templates", () =>
        HttpResponse.json({
          templates: [
            { id: 1, name: "FMD", timing_note: "", event_type: "VACCINE", next_due_short_gap_days: 18, booster_round: true },
            { id: 2, name: "PPR", timing_note: "", event_type: "VACCINE", next_due_short_gap_days: 30, booster_round: false },
            { id: 3, name: "Deworming", timing_note: "", event_type: "DEWORMING", next_due_short_gap_days: 14, booster_round: false },
          ],
        }),
      ),
    );
  });

  afterEach(() => {
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    toastSuccess.mockClear();
    toastError.mockClear();
  });

  it("lists each product's hold and its basis, nudges a long label and archives a product", async () => {
    const user = userEvent.setup();
    renderWithProviders(<MedicinesPage />);
    expect(await screen.findByTestId("medicine-row-1")).toHaveTextContent("Panacur 2.5%");
    expect(screen.getByTestId("medicine-hold-1")).toHaveTextContent(
      EN("medicines.holdDays", { days: 16, basis: EN("medicine.rule.TABLE") }),
    );
    expect(screen.getByTestId("medicine-row-1")).toHaveTextContent(
      `${EN("medicine.substance.fenbendazole")} 25 mg/ml`,
    );
    expect(within(screen.getByTestId("medicine-row-1")).queryByText(EN("medicines.longNudge"))).toBeNull();
    expect(screen.getByTestId("medicine-row-2")).toHaveTextContent(EN("medicines.longNudge"));
    // The procedure (P1) is on the page, six steps in the register's order.
    const procedure = screen.getByTestId("medicines-procedure");
    expect(within(procedure).getAllByRole("listitem").map((item) => item.textContent)).toEqual(
      [1, 2, 3, 4, 5, 6].map((n) => EN(`medicines.procedure.step${n}` as never)),
    );

    await user.click(screen.getByTestId("medicine-archive-1"));
    await waitFor(() => expect(archived).toEqual([1]));
    await waitFor(() => expect(screen.queryByTestId("medicine-row-1")).not.toBeInTheDocument());
    expect(toastSuccess).toHaveBeenCalledWith(EN("medicines.archived"));

    await user.click(screen.getByTestId("medicines-show-archived"));
    const old = await screen.findByTestId("medicine-row-3");
    expect(old).toHaveTextContent(EN("medicines.archivedBadge"));
    expect(within(old).queryByTestId("medicine-archive-3")).not.toBeInTheDocument();
    expect(listed).toContain("all");
  });

  it("adds a medicine from its label: strengths, a nil value only with its tick, no banned ingredient", async () => {
    const user = userEvent.setup();
    renderWithProviders(<MedicinesPage />);
    await user.click(await screen.findByTestId("medicine-add"));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(EN("medicines.dialog.name")), "Fenzol");
    await user.type(within(dialog).getByLabelText(EN("medicines.dialog.composition")), "Fenbendazole 25 mg/ml");
    expect(within(dialog).getByTestId("medicine-ingredient-chloramphenicol")).toHaveAttribute(
      "aria-disabled",
      "true",
    );
    expect(within(dialog).getAllByText(EN("medicines.dialog.banned")).length).toBeGreaterThan(0);
    await user.click(within(dialog).getByTestId("medicine-ingredient-fenbendazole"));
    await user.type(within(dialog).getByTestId("medicine-strength-fenbendazole"), "25");

    const save = within(dialog).getByRole("button", { name: EN("medicines.dialog.save") });
    await user.type(within(dialog).getByLabelText(EN("medicines.dialog.goatDays")), "0");
    expect(within(dialog).getByTestId("medicine-nil-required")).toHaveTextContent(
      EN("medicines.dialog.nilRequired"),
    );
    expect(save).toBeDisabled();
    await user.click(within(dialog).getByTestId("medicine-nil"));
    expect(within(dialog).queryByTestId("medicine-nil-required")).not.toBeInTheDocument();
    await user.click(save);
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toEqual({
      name: "Fenzol",
      kind: "MEDICINE",
      route: "ORAL",
      composition: "Fenbendazole 25 mg/ml",
      ingredients: [{ substance: "fenbendazole", mg_per_ml: 25 }],
      label_goat_meat_days: 0,
      label_goat_nil_confirmed: true,
    });
    await waitFor(() => expect(toastSuccess).toHaveBeenCalledWith(EN("medicines.saved")));
  });

  it("adds a vaccine with its programmes from the seeded templates", async () => {
    const user = userEvent.setup();
    renderWithProviders(<MedicinesPage />);
    await user.click(await screen.findByTestId("medicine-add"));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(EN("medicines.dialog.name")), "Raksha Ovac");
    await user.click(within(dialog).getByTestId("medicine-kind-VACCINE"));
    const programmes = await within(dialog).findByTestId("medicine-programmes");
    expect(within(programmes).queryByText("Deworming")).not.toBeInTheDocument();
    await user.click(within(programmes).getByText("FMD"));
    await user.click(within(dialog).getByRole("button", { name: EN("medicines.dialog.save") }));
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toMatchObject({ name: "Raksha Ovac", kind: "VACCINE", programmes: ["FMD"] });
    expect(created[0]).not.toHaveProperty("ingredients");
  });

  it("says in words that a product of that name is already on the list", async () => {
    const user = userEvent.setup();
    renderWithProviders(<MedicinesPage />);
    await user.click(await screen.findByTestId("medicine-add"));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(EN("medicines.dialog.name")), "Panacur 2.5%");
    await user.click(within(dialog).getByRole("button", { name: EN("medicines.dialog.save") }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(EN("serverErrors.medicineDuplicate"));
  });

  it("shows a viewer without health.manage the list and the procedure only", async () => {
    server.use(permissionsHandler(["health.view"]));
    renderWithProviders(<MedicinesPage />);
    expect(await screen.findByTestId("medicine-row-1")).toBeInTheDocument();
    expect(screen.getByTestId("medicines-read-only")).toHaveTextContent(EN("medicines.readOnly"));
    expect(screen.queryByTestId("medicine-add")).not.toBeInTheDocument();
    expect(screen.queryByTestId("medicine-archive-1")).not.toBeInTheDocument();
  });

  it("lists the refused drugs and renders in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <MedicinesPage />
      </LanguageProvider>,
    );
    const reference = await screen.findByTestId("medicines-reference");
    expect(within(screen.getByTestId("medicines-reference-refused")).getAllByRole("listitem").map(
      (item) => item.textContent,
    )).toEqual([TE("medicine.substance.chloramphenicol"), TE("medicine.substance.colistin")]);
    expect(reference).toHaveTextContent(TE("health.medicine.prohibited.step1"));
    expect(reference).toHaveTextContent(TE("health.medicine.testDip"));
  });
});
