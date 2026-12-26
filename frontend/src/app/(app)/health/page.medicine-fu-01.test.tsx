/**
 * medicine-fu-01 on the health page (F06, F07).
 *
 * - F06: an antibiotic record sends the prescription's reference only while
 *   the check asks for it; every goat the saved record keeps from sale gets
 *   the spray-mark toast, which stays until closed (one date, or the latest
 *   of several; none for a hold already over); a pen's counted tick
 *   treatment sends its answer and counts, and gets the recheck-dates toast;
 *   a refused paperwork or tick question reads the check again.
 * - F07: the log shows a record's prescription, a reserve antibiotic's
 *   justification, a dose given without a recorded prescription or by the
 *   seller, and each product's dose as shown when saved.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  HealthAnimalOptionOut,
  HealthBulkTargetPreviewOut,
  HealthEventOut,
  MedicineCheckOut,
} from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { translate } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { chooseEventType } from "@/test/explicit-choices";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import HealthPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({
  toast: { success: vi.fn(), error: vi.fn(), message: vi.fn(), warning: vi.fn(), info: vi.fn() },
}));

type User = ReturnType<typeof userEvent.setup>;
type Body = Record<string, unknown>;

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

const ANIMALS: HealthAnimalOptionOut[] = [
  {
    id: 3, tag_number: "G-003", name: "Kaveri", current_bucket: "FOUNDATION",
    movement_restricted: false, restriction_version: 1, purchase_date: null,
  },
];
const PEN = [21, 22, 23, 24, 25, 26];
const QUIET: MedicineCheckOut = {
  applies: true, dose_day_matters: false, alternatives: [], cautions: [], doses: [], notes: [], pairs: [], rows: [],
};
const RX_CHECK: MedicineCheckOut = {
  ...QUIET,
  substances: ["oxytetracycline"],
  prescription: { substances: ["oxytetracycline"], reserve: [], category: "D", culture_only: false },
};

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

function event(overrides: Partial<HealthEventOut>): HealthEventOut {
  return {
    id: 501, animal_id: 3, purchase_batch_id: null, date: farmToday(), type: "TREATMENT",
    product_name: "Oxytetracycline LA", disease_target: "Pneumonia", dose: "5 ml", route: "IM",
    vet_name: "Dr Rao", cost: null, next_due_date: null, schedule_template_name: null,
    next_due_authority: null, product_lot: null, product_manufactured_on: null,
    product_expires_on: null, vaccine_valid_until: null, certificate_number: null,
    official_tag_number: null, administered_by: null, withdrawal_until: null,
    suspected_scheduled_disease: false, authority_notified_at: null, isolation_started_at: null,
    notes: null, created_at: new Date().toISOString().replace("Z", ""), animal_tag: "G-003",
    created_by_id: 1, voided_at: null, void_reason: null, voided_by_id: null, entry_id: 501,
    ...overrides,
  };
}

describe("HealthPage: medicine-fu-01", () => {
  let recordBodies: Body[];
  let checkBodies: Body[];
  let check: (body: Body) => MedicineCheckOut;
  let respond: (body: Body) => Response;
  let events: HealthEventOut[];

  beforeEach(() => {
    vi.mocked(toast.warning).mockClear();
    vi.mocked(toast.message).mockClear();
    vi.mocked(toast.error).mockClear();
    window.history.replaceState({}, "", "/health");
    recordBodies = [];
    checkBodies = [];
    events = [];
    check = () => RX_CHECK;
    respond = (body) => {
      const ids = (body.expected_animal_ids ?? [body.animal_id]) as number[];
      return HttpResponse.json(ids.map((id) => ({ id: 900 + id, animal_id: id, withdrawal_until: null })), {
        status: 201,
      });
    };
    server.use(
      http.get("/api/health/events", () => HttpResponse.json({ events, total: events.length, limit: 50, offset: 0 })),
      http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
      http.get("/api/tasks", () =>
        HttpResponse.json({
          today: [], overdue: [], upcoming: [], awaiting: [], completed: [],
          completed_total: 0, completed_limit: 50, completed_offset: 0,
        })),
      http.get("/api/health/animals", () =>
        HttpResponse.json({ animals: ANIMALS, total: ANIMALS.length, limit: 50, offset: 0 })),
      http.post("/api/health/events/medicine-check", async ({ request }) => {
        const body = (await request.json()) as Body;
        checkBodies.push(body);
        return HttpResponse.json(check(body));
      }),
      http.post("/api/health/events/preview", () => {
        const preview: HealthBulkTargetPreviewOut = {
          scope: "bucket", bucket: "FOUNDATION", purchase_batch_id: null, task_id: null, round_component: null,
          target_animal_ids: PEN,
          target_animals: PEN.map((id) => ({ id, tag_number: `P-${id}`, name: null })),
          target_animal_ages_months: PEN.map(() => 24),
          target_count: PEN.length, max_targets: 250, has_more: false, matching_count: null, already_recorded_count: 0,
        };
        return HttpResponse.json(preview);
      }),
      http.post("/api/health/events", async ({ request }) => {
        const body = (await request.json()) as Body;
        recordBodies.push(body);
        return respond(body);
      }),
    );
  });

  afterEach(() => {
    window.history.replaceState({}, "", "/health");
  });

  async function openTreatment() {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog");
    await chooseEventType(user, dialog, "Treatment");
    await pickOption(user, within(dialog).getByRole("button", { name: "Animal *" }), /G-003/);
    await user.type(within(dialog).getByLabelText("Product name"), "Oxytetracycline LA");
    return { user, dialog };
  }

  const saveButton = (dialog: HTMLElement) => within(dialog).getByRole("button", { name: "Save event" });

  it("sends the vet and the prescription's reference, then shows the persistent spray-mark toast", async () => {
    const until = addDays(farmToday(), 28);
    respond = () => HttpResponse.json([{ id: 903, animal_id: 3, withdrawal_until: until }], { status: 201 });
    const { user, dialog } = await openTreatment();
    const block = await within(dialog).findByTestId("medicine-prescription");
    await user.type(within(dialog).getByLabelText("Vet"), "Dr Rao");
    await user.type(within(block).getByTestId("medicine-prescription-ref"), "Rx 7");
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ vet_name: "Dr Rao", prescription_ref: "Rx 7" });
    expect(recordBodies[0]).not.toHaveProperty("prescription_missing");
    expect(checkBodies.every((body) => !("prescription_ref" in body))).toBe(true);
    await waitFor(() =>
      expect(toast.warning).toHaveBeenCalledWith(EN("health.medicine.toast.sprayMark", { date: formatDate(until) }), {
        duration: Number.POSITIVE_INFINITY,
        closeButton: true,
      }),
    );
  });

  it("names the latest of mixed dates, and shows no toast for a hold already over or none", async () => {
    const soon = addDays(farmToday(), 3);
    const later = addDays(farmToday(), 28);
    respond = () =>
      HttpResponse.json(
        [
          { id: 903, animal_id: 3, withdrawal_until: soon },
          { id: 904, animal_id: 3, withdrawal_until: later },
          { id: 905, animal_id: 3, withdrawal_until: addDays(farmToday(), -2) },
        ],
        { status: 201 },
      );
    const { user, dialog } = await openTreatment();
    await within(dialog).findByTestId("medicine-prescription");
    await user.click(within(dialog).getByTestId("medicine-prescription-missing"));
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({ prescription_missing: true });
    await waitFor(() =>
      expect(toast.warning).toHaveBeenCalledWith(
        EN("health.medicine.toast.sprayMarkMixed", { date: formatDate(later) }),
        expect.objectContaining({ closeButton: true }),
      ),
    );
  });

  it("shows no spray-mark toast when the record keeps no goat from sale now", async () => {
    check = () => QUIET;
    respond = () => HttpResponse.json([{ id: 903, animal_id: 3, withdrawal_until: addDays(farmToday(), -1) }], { status: 201 });
    const { user, dialog } = await openTreatment();
    await waitFor(() => expect(checkBodies.length).toBeGreaterThan(0));
    await user.click(saveButton(dialog));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).not.toHaveProperty("prescription_ref");
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
    expect(toast.warning).not.toHaveBeenCalled();
  });

  it("reads the check again after a refused paperwork or tick question", async () => {
    let refusals = [
      { status: 409, reason: "PRESCRIPTION_REQUIRED", params: { prescription_for: ["oxytetracycline"], justification_for: [], culture_for: [] } },
      { status: 422, reason: "TICK_CHECK_REQUIRED", params: { substances: ["deltamethrin"] } },
    ];
    check = () => QUIET;
    respond = () => {
      const [next, ...rest] = refusals;
      refusals = rest;
      return HttpResponse.json({ detail: "refused", code: "LIFECYCLE_CONFLICT", ...next }, { status: next!.status });
    };
    const { user, dialog } = await openTreatment();
    await waitFor(() => expect(checkBodies.length).toBeGreaterThan(0));
    for (const expected of [1, 2]) {
      const before = checkBodies.length;
      // After a refusal the button offers to save again.
      await user.click(
        within(dialog).getByRole("button", { name: new RegExp(`^(${EN("health.form.save")}|${EN("health.form.retrySave")})$`) }),
      );
      await waitFor(() => expect(recordBodies).toHaveLength(expected));
      await waitFor(() => expect(checkBodies.length).toBeGreaterThan(before));
    }
  });

  it("sends a pen's counted tick answer and shows the recheck dates", async () => {
    const tickAsk = {
      asked: true, reason: "ASK" as const, treated_on: farmToday(),
      recheck_from: addDays(farmToday(), 5), recheck_to: addDays(farmToday(), 7),
      substances: ["deltamethrin"], classes: ["PYRETHROID"], count_goats: 5, max_ticks: 999, min_ticks_before: 20,
      eligible_animal_ids: PEN, ineligible: [],
    };
    check = () => ({ ...QUIET, substances: ["deltamethrin"], acaricide: true, tick_check: tickAsk, tick_drug: { drug: "PYRETHROID", failures: [] } });
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    await screen.findByText("Event log");
    await user.click(screen.getByRole("button", { name: "Add event" }));
    const dialog = await screen.findByRole("dialog", { name: "Add health event" });
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Foundation");
    await pickOption(user, within(dialog).getByLabelText("Type"), "Treatment");
    await user.type(within(dialog).getByLabelText("Product name"), "Deltamethrin");
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    const tick = await within(dialog).findByTestId("medicine-tick-check");
    await waitFor(() => expect(checkBodies.at(-1)).toMatchObject({ scope: "bucket", bucket: "FOUNDATION" }));
    await user.click(within(tick).getByTestId("medicine-tick-answer-COUNTED"));
    for (const [index, id] of PEN.slice(0, 5).entries()) {
      await pickOption(user, within(dialog).getByTestId(`medicine-tick-goat-${index + 1}`), `P-${id}`);
      await user.type(within(dialog).getByTestId(`medicine-tick-count-${index + 1}`), String(25 + index));
    }
    await user.click(within(dialog).getByRole("button", { name: `Confirm for ${PEN.length} animals` }));
    await waitFor(() => expect(recordBodies).toHaveLength(1));
    expect(recordBodies[0]).toMatchObject({
      scope: "bucket",
      bucket: "FOUNDATION",
      tick_check: {
        answer: "COUNTED",
        marked: PEN.slice(0, 5).map((animalId, index) => ({ animal_id: animalId, ticks: 25 + index })),
      },
    });
    await waitFor(() =>
      expect(toast.message).toHaveBeenCalledWith(
        EN("health.medicine.toast.tickRecheckDue", {
          from: formatDate(tickAsk.recheck_from),
          to: formatDate(tickAsk.recheck_to),
        }),
        expect.objectContaining({ closeButton: true }),
      ),
    );
  });

  it("logs the prescription, the justification, a missing or seller's prescription and the dose shown", async () => {
    events = [
      event({
        id: 601, prescription_state: "PRESCRIBED", prescription_ref: "Rx 12",
        reserve_justification_kind: "CULTURE", reserve_justification: "E. coli sensitive",
        products: [
          { product_id: 1, name: "Enrocin", position: 1, given: true, dose_weight_kg: 32, dose_weight_on: "2027-04-01", dose_band_kg: 35, dose_mg_per_kg: 5, dose_mg: 175, dose_ml: 1.8, dose_dilute: false },
          { product_id: 2, name: "Levacide", position: 2, given: true, dose_weight_kg: 12, dose_weight_on: "2027-04-02", dose_band_kg: null, dose_mg_per_kg: 7.5, dose_mg: 90, dose_ml: 6, dose_dilute: true },
        ],
      }),
      event({ id: 602, prescription_state: "MISSING", vet_name: null }),
      event({ id: 603, prescription_state: "SELLER", vet_name: null, voided_at: "2027-04-03T05:00:00", void_reason: "Wrong goat" }),
    ];
    renderWithProviders(<HealthPage />);
    // The log renders the table and the phone cards: read the first.
    const prescribed = (await screen.findAllByTestId("health-event-medicine-601"))[0]!;
    expect(prescribed).toHaveTextContent(EN("health.log.prescription", { vet: "Dr Rao", ref: "Rx 12" }));
    expect(prescribed).toHaveTextContent(EN("health.log.justification.CULTURE", { text: "E. coli sensitive" }));
    expect(prescribed).toHaveTextContent(
      EN("health.log.dose", {
        product: "Enrocin",
        dose: EN("health.log.doseBand", {
          amount: EN("health.log.doseAmount", { ml: "1.8", mg: "175" }),
          band: "35",
          weight: "32",
          date: formatDate("2027-04-01"),
        }),
      }),
    );
    expect(prescribed).toHaveTextContent(
      EN("health.log.dose", {
        product: "Levacide",
        dose: EN("health.log.doseDiluted", {
          dose: EN("health.log.doseOwn", {
            amount: EN("health.log.doseAmount", { ml: "6", mg: "90" }),
            weight: "12",
            date: formatDate("2027-04-02"),
          }),
        }),
      }),
    );
    expect((await screen.findAllByTestId("health-event-medicine-602"))[0]).toHaveTextContent(
      EN("health.log.prescriptionMissing"),
    );
    expect((await screen.findAllByTestId("health-event-medicine-603"))[0]).toHaveTextContent(
      EN("health.log.prescriptionSeller"),
    );
  });
});
