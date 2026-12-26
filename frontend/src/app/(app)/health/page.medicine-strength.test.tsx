/**
 * Health form, round-4 repair: the record form names the strength each dose's
 * ml is worked out from. A product picked from the farm's list carries its
 * ingredients' strengths (MedicineProductOut.ingredients) into the medicine
 * panel, which names the strength once above the dose lines, with its % w/v,
 * for the crew to check against the bottle's label before dosing. A line with
 * no ml (mg only) names none.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  HealthAnimalOptionOut,
  MedicineCheckOut,
  MedicineProductOut,
  ScheduleTemplateOut,
} from "@/api/generated/models";
import { farmToday } from "@/lib/format";
import { translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { chooseEventType } from "@/test/explicit-choices";

import HealthPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));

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

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);

const TEMPLATES: ScheduleTemplateOut[] = [
  {
    id: 3, name: "Deworming", timing_note: "When the worm check says so", event_type: "DEWORMING",
    next_due_short_gap_days: 14, booster_round: false,
  },
];

const ANIMALS: HealthAnimalOptionOut[] = [
  {
    id: 3, tag_number: "G-003", name: "Kaveri", current_bucket: "FOUNDATION",
    movement_restricted: false, restriction_version: 1, purchase_date: null,
  },
];

const LEVAMISOLE: MedicineProductOut = {
  id: 1,
  name: "Levamisole 3% drench",
  kind: "MEDICINE",
  route: "ORAL",
  composition: "Levamisole HCl 3% w/v",
  ingredients: [{ substance: "levamisole", mg_per_ml: 30 }],
  programmes: [],
  archived: false,
  substances: ["levamisole"],
  classes: ["IMIDAZOTHIAZOLE"],
  hold: { days: 4, rule: "TABLE", source_substance: "levamisole" },
  label_longest_exceeds_hold: false,
};

const QUIET: MedicineCheckOut = {
  applies: true,
  dose_day_matters: false,
  alternatives: [],
  cautions: [],
  doses: [],
  notes: [],
  pairs: [],
  rows: [],
};

describe("HealthPage: the strength above the doses (round-4 repair)", () => {
  let check: MedicineCheckOut;

  beforeEach(() => {
    window.history.replaceState({}, "", "/health");
    check = QUIET;
    server.use(
      http.get("/api/health/events", () => HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
      http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: TEMPLATES })),
      http.get("/api/tasks", () =>
        HttpResponse.json({
          today: [], overdue: [], upcoming: [], awaiting: [], completed: [],
          completed_total: 0, completed_limit: 50, completed_offset: 0,
        })),
      http.get("/api/health/animals", () =>
        HttpResponse.json({ animals: ANIMALS, total: ANIMALS.length, limit: 50, offset: 0 })),
      http.get("/api/health/medicines", () =>
        HttpResponse.json({
          products: [LEVAMISOLE],
          substances: [],
          rules: { default_withdrawal_days: 28 },
          pairs: [],
          scours_pair_alternatives: ["levamisole", "ivermectin"],
        })),
      http.get("/api/health/events/drench-gap-check", () =>
        HttpResponse.json({ applies: false, drench_vaccine_gaps: [] })),
      http.post("/api/health/events/medicine-check", () => HttpResponse.json(check)),
    );
  });

  async function pickLevamisole() {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog");
    await chooseEventType(user, dialog, "Deworming");
    await user.click(within(dialog).getByRole("button", { name: "Animal *" }));
    await user.click(await screen.findByRole("option", { name: /G-003/ }));
    await user.click(await within(dialog).findByTestId("medicine-product-1"));
    return dialog;
  }

  it("names the picked product's strength and its % w/v above a dose in ml", async () => {
    check = {
      ...QUIET,
      products: [{ id: 1, name: "Levamisole 3% drench", kind: "MEDICINE", route: "ORAL" }],
      doses: [
        {
          animal_id: 3,
          product_id: 1,
          substance: "levamisole",
          weight_kg: 22.4,
          weight_date: farmToday(),
          mg: 268.8,
          ml: 8.9,
        },
      ],
    };
    const dialog = await pickLevamisole();
    const strength = await within(dialog).findByTestId("medicine-dose-strength-1");
    expect(strength).toHaveTextContent(
      EN("health.medicine.dose.strength", {
        product: "Levamisole 3% drench",
        mg: "30",
        substance: EN("medicine.substance.levamisole"),
        percent: "3",
      }),
    );
    expect(within(dialog).getByTestId("medicine-doses")).toHaveTextContent(
      EN("medicine.substance.levamisole"),
    );
  });

  it("names no strength when the check shows the mg only", async () => {
    check = {
      ...QUIET,
      products: [{ id: 1, name: "Levamisole 3% drench", kind: "MEDICINE", route: "ORAL" }],
      doses: [{ animal_id: 3, product_id: 1, substance: "levamisole", mg: 268.8, note: "NO_STRENGTH" }],
    };
    const dialog = await pickLevamisole();
    await waitFor(() =>
      expect(within(dialog).getByTestId("medicine-doses")).toHaveTextContent(
        EN("health.medicine.dose.mgOnly", { substance: EN("medicine.substance.levamisole"), mg: "268.8" }),
      ),
    );
    expect(within(dialog).queryByTestId("medicine-dose-strengths")).toBeNull();
  });
});
