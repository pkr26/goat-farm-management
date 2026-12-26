"use client";

/**
 * Pick the farm's registered medicines (or vaccines) given in one handling
 * (medicine-register). The record then links them, stores their canonical
 * name and takes its sale hold from their labels. While a free name is typed,
 * a product on the list with a close name is offered ("Choose <name>"), so a
 * crew that types "Closicare 10%" links Closicare. The empty state points to
 * the Medicines page.
 */

import Link from "next/link";

import type { MedicineProductOut } from "@/api/generated/models";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { useT } from "@/lib/i18n";
import { MAX_PRODUCTS_PER_RECORD } from "@/lib/backend-caps";

function nameKey(value: string): string {
  return value.trim().replace(/\s+/g, " ").toLowerCase();
}

/** The active products whose name the typed text is close to: one starts
 * with the other, or one contains the other. */
export function nearMatches(products: readonly MedicineProductOut[], typed: string): MedicineProductOut[] {
  const key = nameKey(typed);
  if (key.length < 3) return [];
  return products.filter((product) => {
    const name = nameKey(product.name);
    return name !== key && (name.includes(key) || key.includes(name));
  });
}

export function MedicineProductPicker({
  products,
  kind,
  selected,
  onChange,
  typedName,
  onChooseTyped,
  disabled,
  status = "ready",
}: {
  /** The farm's products (GET /api/health/medicines), active and archived. */
  products: readonly MedicineProductOut[];
  /** Whether the farm's list has loaded: while it loads, or after it failed,
   *  the picker says so, never that the list is empty (round-6 repair: an
   *  empty list would send the crew to type a name, which shows no dose). */
  status?: "loading" | "error" | "ready";
  kind: "MEDICINE" | "VACCINE";
  selected: readonly number[];
  onChange: (next: number[]) => void;
  /** The free product name in the form's box, for the near-miss offer. */
  typedName: string;
  /** "Choose <name>": link that product and clear the typed name. */
  onChooseTyped: (productId: number) => void;
  disabled?: boolean;
}) {
  const t = useT();
  const active = products.filter((product) => !product.archived && product.kind === kind);
  const suggestions = selected.length === 0 ? nearMatches(active, typedName) : [];
  function toggle(id: number, checked: boolean) {
    if (checked) {
      if (selected.includes(id) || selected.length >= MAX_PRODUCTS_PER_RECORD) return;
      onChange([...selected, id]);
    } else {
      onChange(selected.filter((item) => item !== id));
    }
  }
  return (
    <div className="space-y-2" data-testid="medicine-product-picker">
      <p className="text-sm font-medium">{t("health.medicine.pickerLabel")}</p>
      {active.length === 0 && status === "loading" ? (
        <p className="text-xs text-muted-foreground" data-testid="medicine-picker-loading">
          {t("common.loading")}
        </p>
      ) : active.length === 0 && status === "error" ? (
        <p className="text-xs text-muted-foreground" data-tone="warning" data-testid="medicine-picker-failed">
          {t("medicines.loadFailed")}
        </p>
      ) : active.length === 0 ? (
        <p className="text-xs text-muted-foreground" data-testid="medicine-picker-empty">
          {t("health.medicine.pickerEmpty")}{" "}
          <Link className="underline underline-offset-2" href="/health/medicines">
            {t("health.medicine.pickerAdd")}
          </Link>
        </p>
      ) : (
        <>
          <p className="text-xs text-muted-foreground">
            {t("health.medicine.pickerHint", { count: MAX_PRODUCTS_PER_RECORD })}
          </p>
          <div className="flex flex-wrap gap-x-4 gap-y-2">
            {active.map((product) => {
              const id = `medicine-product-${product.id}`;
              return (
                <div key={product.id} className="flex items-center gap-2">
                  <Checkbox
                    id={id}
                    data-testid={id}
                    checked={selected.includes(product.id)}
                    disabled={
                      disabled ||
                      (!selected.includes(product.id) && selected.length >= MAX_PRODUCTS_PER_RECORD)
                    }
                    onCheckedChange={(checked) => toggle(product.id, checked === true)}
                  />
                  <Label htmlFor={id} className="font-normal">
                    {product.name}
                  </Label>
                </div>
              );
            })}
          </div>
        </>
      )}
      {suggestions.map((product) => (
        <Button
          key={product.id}
          type="button"
          size="sm"
          variant="outline"
          data-testid={`medicine-suggest-${product.id}`}
          disabled={disabled}
          onClick={() => onChooseTyped(product.id)}
        >
          {t("health.medicine.suggest", { name: product.name })}
        </Button>
      ))}
    </div>
  );
}
