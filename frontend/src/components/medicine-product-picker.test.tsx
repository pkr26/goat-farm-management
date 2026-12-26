/**
 * The record form's product picker (medicine-register): the farm's active
 * products of the record's kind, at most four per handling, a close typed
 * name offered as "Choose <name>", and an empty list pointing to the
 * Medicines page.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { MedicineProductOut } from "@/api/generated/models";
import { MedicineProductPicker, nearMatches } from "@/components/medicine-product-picker";
import { MAX_PRODUCTS_PER_RECORD } from "@/lib/backend-caps";
import { LanguageProvider, translate } from "@/lib/i18n";

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const TE = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

function product(id: number, name: string, patch: Partial<MedicineProductOut> = {}): MedicineProductOut {
  return { id, name, kind: "MEDICINE", archived: false, substances: [], ...patch };
}

const PRODUCTS: MedicineProductOut[] = [
  product(1, "Closicare"),
  product(2, "Panacur 2.5%"),
  product(3, "Levasol"),
  product(4, "Ivomec"),
  product(5, "Toltrazuril 5%"),
  product(6, "Old Albendazole", { archived: true }),
  product(7, "Raksha PPR", { kind: "VACCINE" }),
];

describe("nearMatches", () => {
  it("offers an active product whose name the typed text contains or starts", () => {
    expect(nearMatches(PRODUCTS, "Closicare 10%").map((item) => item.id)).toEqual([1]);
    expect(nearMatches(PRODUCTS, "  panacur ").map((item) => item.id)).toEqual([2]);
    // The exact name is the product itself, not a near miss; two letters are too few.
    expect(nearMatches(PRODUCTS, "closicare")).toEqual([]);
    expect(nearMatches(PRODUCTS, "pa")).toEqual([]);
  });
});

describe("MedicineProductPicker", () => {
  it("lists only the active products of the record's kind and picks up to four", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    const { rerender } = render(
      <MedicineProductPicker
        products={PRODUCTS}
        kind="MEDICINE"
        selected={[]}
        onChange={onChange}
        typedName=""
        onChooseTyped={vi.fn()}
      />,
    );
    expect(screen.getByText(EN("health.medicine.pickerHint", { count: MAX_PRODUCTS_PER_RECORD }))).toBeVisible();
    expect(screen.queryByTestId("medicine-product-6")).not.toBeInTheDocument();
    expect(screen.queryByTestId("medicine-product-7")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("medicine-product-2"));
    expect(onChange).toHaveBeenLastCalledWith([2]);

    rerender(
      <MedicineProductPicker
        products={PRODUCTS}
        kind="MEDICINE"
        selected={[1, 2, 3, 4]}
        onChange={onChange}
        typedName=""
        onChooseTyped={vi.fn()}
      />,
    );
    expect(screen.getByTestId("medicine-product-5")).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByTestId("medicine-product-4")).not.toHaveAttribute("aria-disabled", "true");
    await user.click(screen.getByTestId("medicine-product-4"));
    expect(onChange).toHaveBeenLastCalledWith([1, 2, 3]);
  });

  it("offers 'Choose <name>' for a close typed name while nothing is picked", async () => {
    const user = userEvent.setup();
    const onChooseTyped = vi.fn();
    const { rerender } = render(
      <MedicineProductPicker
        products={PRODUCTS}
        kind="MEDICINE"
        selected={[]}
        onChange={vi.fn()}
        typedName="Closicare 10%"
        onChooseTyped={onChooseTyped}
      />,
    );
    const suggestion = screen.getByTestId("medicine-suggest-1");
    expect(suggestion).toHaveTextContent(EN("health.medicine.suggest", { name: "Closicare" }));
    await user.click(suggestion);
    expect(onChooseTyped).toHaveBeenCalledWith(1);
    rerender(
      <MedicineProductPicker
        products={PRODUCTS}
        kind="MEDICINE"
        selected={[2]}
        onChange={vi.fn()}
        typedName="Closicare 10%"
        onChooseTyped={onChooseTyped}
      />,
    );
    expect(screen.queryByTestId("medicine-suggest-1")).not.toBeInTheDocument();
  });

  it("points an empty list to the Medicines page, in Telugu too", () => {
    render(
      <LanguageProvider initialLanguage="te">
        <MedicineProductPicker
          products={[product(6, "Old Albendazole", { archived: true })]}
          kind="MEDICINE"
          selected={[]}
          onChange={vi.fn()}
          typedName=""
          onChooseTyped={vi.fn()}
        />
      </LanguageProvider>,
    );
    const empty = screen.getByTestId("medicine-picker-empty");
    expect(empty).toHaveTextContent(TE("health.medicine.pickerEmpty"));
    expect(screen.getByRole("link", { name: TE("health.medicine.pickerAdd") })).toHaveAttribute(
      "href",
      "/health/medicines",
    );
  });
});
