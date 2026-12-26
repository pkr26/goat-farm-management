/**
 * The record form's product picker, medicine register round-6 repair: while
 * the farm's list loads, or after it failed, the picker says so and never
 * that the list is empty (an empty list sends the crew to type a name, and a
 * typed name shows no dose); once loaded, an empty list points to the
 * Medicines page as before.
 */

import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { MedicineProductOut } from "@/api/generated/models";
import { MedicineProductPicker } from "@/components/medicine-product-picker";
import { LanguageProvider, translate } from "@/lib/i18n";

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const TE = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

const PANACUR: MedicineProductOut = { id: 2, name: "Panacur 2.5%", kind: "MEDICINE", archived: false, substances: [] };

function picker(products: MedicineProductOut[], status?: "loading" | "error" | "ready") {
  return (
    <MedicineProductPicker
      products={products}
      kind="MEDICINE"
      selected={[]}
      onChange={vi.fn()}
      typedName=""
      onChooseTyped={vi.fn()}
      status={status}
    />
  );
}

describe("MedicineProductPicker while the farm's list loads or fails (round 6)", () => {
  it("says the list is loading, never that it is empty", () => {
    render(picker([], "loading"));
    expect(screen.getByTestId("medicine-picker-loading")).toHaveTextContent(EN("common.loading"));
    expect(screen.queryByTestId("medicine-picker-empty")).not.toBeInTheDocument();
  });

  it("says the list did not load, never that it is empty", () => {
    render(picker([], "error"));
    expect(screen.getByTestId("medicine-picker-failed")).toHaveTextContent(EN("medicines.loadFailed"));
    expect(screen.queryByTestId("medicine-picker-empty")).not.toBeInTheDocument();
  });

  it("points a loaded empty list to the Medicines page, and lists a loaded one", () => {
    const { unmount } = render(picker([], "ready"));
    expect(screen.getByTestId("medicine-picker-empty")).toHaveTextContent(EN("health.medicine.pickerEmpty"));
    unmount();
    render(picker([PANACUR], "ready"));
    expect(screen.getByTestId("medicine-product-2")).toBeInTheDocument();
    expect(screen.queryByTestId("medicine-picker-loading")).not.toBeInTheDocument();
  });

  it("says so in Telugu", () => {
    render(<LanguageProvider initialLanguage="te">{picker([], "error")}</LanguageProvider>);
    expect(screen.getByTestId("medicine-picker-failed")).toHaveTextContent(TE("medicines.loadFailed"));
  });
});
