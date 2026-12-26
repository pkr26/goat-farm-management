/**
 * The record form's medicine panel, round-4 repair: every ml the panel shows
 * is worked out from the product's strength on the farm's list, so the panel
 * names that strength once for each product and drug (PanelProduct.strengths,
 * from MedicineProductOut.ingredients), with its % w/v, for the crew to check
 * against the bottle's label before dosing. A line without an ml (weigh
 * first, mg only, a combination) names no strength, and the dose lines
 * themselves read as before.
 */

import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { MedicineCheckOut } from "@/api/generated/models";
import { MedicinePanel, type PanelProduct } from "@/components/medicine-panel";
import { LanguageProvider, LANGUAGE_STORAGE_KEY, translate } from "@/lib/i18n";
import { NO_MEDICINE_CHOICES } from "@/lib/medicines";

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const TE = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

const LEV: PanelProduct = {
  id: 1,
  name: "Levamisole 3% drench",
  substances: ["levamisole"],
  strengths: { levamisole: 30 },
};
const CLO: PanelProduct = {
  id: 2,
  name: "Closantel 5% suspension",
  substances: ["closantel"],
  strengths: { closantel: 50 },
};
const ANIMALS = [
  { id: 11, tag: "F-011" },
  { id: 12, tag: "F-012" },
];

const CHECK: MedicineCheckOut = {
  applies: true,
  dose_day_matters: false,
  alternatives: [],
  cautions: [],
  notes: [],
  pairs: [],
  rows: [],
  doses: [
    {
      animal_id: 11,
      product_id: 1,
      substance: "levamisole",
      weight_kg: 22.4,
      weight_date: "2027-01-20",
      mg: 268.8,
      ml: 8.9,
      own_weight: false,
    },
    {
      animal_id: 12,
      product_id: 1,
      substance: "levamisole",
      weight_kg: 30,
      weight_date: "2027-01-20",
      mg: 360,
      ml: 12,
      own_weight: false,
    },
    { animal_id: 11, product_id: 2, substance: "closantel", note: "WEIGH_FIRST" },
    { animal_id: 12, product_id: 2, substance: "closantel", mg: 300, note: "NO_STRENGTH" },
  ],
};

function panel(check: MedicineCheckOut, products: PanelProduct[] = [LEV, CLO]) {
  return (
    <MedicinePanel
      check={check}
      status="ready"
      scope="bucket"
      eventType="DEWORMING"
      recordDate=""
      today="2027-01-20"
      animals={ANIMALS}
      products={products}
      linkedBatchDuty={false}
      offerNoMedicine={false}
      choices={NO_MEDICINE_CHOICES}
      onChange={() => {}}
    />
  );
}

describe("the strength each ml is worked out from", () => {
  it("is named once for each product with an ml, with its % w/v, before the doses", () => {
    render(panel(CHECK));
    const strengths = screen.getByTestId("medicine-dose-strengths");
    expect(within(strengths).getAllByText(/./)).toHaveLength(1);
    expect(screen.getByTestId("medicine-dose-strength-1")).toHaveTextContent(
      EN("health.medicine.dose.strength", {
        product: "Levamisole 3% drench",
        mg: "30",
        substance: EN("medicine.substance.levamisole"),
        percent: "3",
      }),
    );
    // Closantel's lines show no ml (weigh first, mg only): no strength named.
    expect(screen.queryByTestId("medicine-dose-strength-2")).toBeNull();
    // The dose lines read as before.
    expect(screen.getByTestId("medicine-doses")).toHaveTextContent(
      EN("health.medicine.dose.weighFirst", { substance: EN("medicine.substance.closantel") }),
    );
    expect(EN("health.medicine.dose.strength", { product: "P", mg: "30", substance: "S", percent: "3" })).toContain(
      "check the bottle's label says the same strength",
    );
  });

  it("names nothing for a product with no strength on the list, or a line with no ml", () => {
    render(
      panel(CHECK, [
        { ...LEV, strengths: { levamisole: null } },
        { ...CLO, strengths: undefined },
      ]),
    );
    expect(screen.queryByTestId("medicine-dose-strengths")).toBeNull();
    expect(screen.getByTestId("medicine-doses")).toBeInTheDocument();
  });

  it("names closantel's strength once its lines show ml", () => {
    render(
      panel({
        ...CHECK,
        doses: [
          ...(CHECK.doses ?? []).slice(0, 2),
          { animal_id: 11, product_id: 2, substance: "closantel", mg: 224, ml: 4.4, weight_kg: 22.4 },
        ],
      }),
    );
    expect(screen.getByTestId("medicine-dose-strength-2")).toHaveTextContent(
      EN("health.medicine.dose.strength", {
        product: "Closantel 5% suspension",
        mg: "50",
        substance: EN("medicine.substance.closantel"),
        percent: "5",
      }),
    );
    expect(within(screen.getByTestId("medicine-dose-strengths")).getAllByText(/./)).toHaveLength(2);
  });

  it("renders in Telugu from the catalog", () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    try {
      render(<LanguageProvider>{panel(CHECK)}</LanguageProvider>);
      expect(screen.getByTestId("medicine-dose-strength-1")).toHaveTextContent(
        TE("health.medicine.dose.strength", {
          product: "Levamisole 3% drench",
          mg: "30",
          substance: TE("medicine.substance.levamisole"),
          percent: "3",
        }),
      );
    } finally {
      window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    }
  });
});
