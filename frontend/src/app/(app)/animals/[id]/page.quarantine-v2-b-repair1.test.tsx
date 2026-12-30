/**
 * quarantine-v2 round B, repair 1 (RF-15, IR13): the animal page.
 *
 * - A goat in quarantine whose weight is 3 times or a third of her reference
 *   comes back WEIGHT_CONFIRM_REQUIRED: the weight form names it with the
 *   're-weighed' tick and sends the weight again with weight_confirmed.
 * - A meat sale the server answers SLAUGHTER_ONLY with AGE_UNKNOWN or
 *   POSSIBLY_PREGNANT shows the vet's certificate box, and the sale is sent
 *   again with its reference (removal_reference).
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import AnimalProfilePage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/animals/1",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ id: "1" }),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);

beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
  class RO {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  (window as unknown as { ResizeObserver: typeof RO }).ResizeObserver = RO;
});

type User = ReturnType<typeof userEvent.setup>;

const ANIMAL = {
  id: 1,
  tag_number: "G-001",
  name: "Lakshmi",
  breed: "Osmanabadi",
  sex: "F",
  date_of_birth: "2024-05-10",
  estimated_dob: null,
  birth_type: "SINGLE",
  source: "PURCHASED",
  dam_id: null,
  sire_id: null,
  birth_weight: null,
  current_bucket: "QUARANTINE",
  status: "ACTIVE",
  status_date: null,
  sale_price: null,
  sale_weight_kg: null,
  sale_price_per_kg: null,
  purchase_date: "2026-11-01",
  purchase_price: 9000,
  seller_name: null,
  cull_candidate: true,
  movement_restricted: false,
  restriction_reason: null,
  suspected_scheduled_disease: false,
  suspected_disease: null,
  authority_notified_at: null,
  restriction_cleared_at: null,
  restriction_cleared_by_id: null,
  restriction_clearance_reference: null,
  restriction_version: 0,
  mortality_cause: null,
  mortality_cause_code: null,
  disposal_method: null,
  necropsy_done: false,
  necropsy_findings: null,
  mortality_reported_at: null,
  notes: null,
  created_at: "2026-11-01T05:30:00Z",
  age_months: 31,
  latest_weight_kg: 34,
  days_in_current_bucket: 20,
};

const PROFILE = {
  animal: ANIMAL,
  kids: [],
  kids_total: 0,
  kids_offset: 0,
  weights: [],
  weights_total: 0,
  weights_offset: 0,
  moves: [],
  moves_total: 0,
  moves_offset: 0,
  health_events: [],
  health_events_total: 0,
  health_events_offset: 0,
  breedings: [],
  breedings_total: 0,
  breedings_offset: 0,
  history_limit: 25,
};

async function pickOption(user: User, trigger: HTMLElement, name: string) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

const WEIGHT_QUESTION = {
  detail: "G-001: 102 kg is far from her reference of 34 kg: weigh her again and confirm",
  code: "VALIDATION_ERROR",
  reason: "WEIGHT_CONFIRM_REQUIRED",
  params: { tag: "G-001", weight: 102, reference: 34, reference_kind: "EARLIER_WEIGHT" },
};

describe("AnimalProfilePage: quarantine-v2 round B, repair 1", () => {
  let weightBodies: Record<string, unknown>[];
  let statusBodies: Record<string, unknown>[];
  let weightAnswers: (() => Response)[];
  let statusAnswers: (() => Response)[];

  beforeEach(() => {
    weightBodies = [];
    statusBodies = [];
    weightAnswers = [];
    statusAnswers = [];
    server.use(
      http.get("/api/animals/1", () => HttpResponse.json(PROFILE)),
      http.get("/api/health/restrictions/1", () => HttpResponse.json({ restricted: false, reason: null })),
      http.get("/api/animals/1/sale-check", () =>
        HttpResponse.json({ withdrawal_until: null, fmd_dose_date: null, fmd_caution_until: null }),
      ),
      http.post("/api/animals/1/weight", async ({ request }) => {
        weightBodies.push((await request.json()) as Record<string, unknown>);
        const answer = weightAnswers.shift();
        if (answer) return answer();
        return HttpResponse.json({ id: 99, date: "2026-11-20", weight_kg: 102, bcs: null, notes: null }, { status: 201 });
      }),
      http.post("/api/animals/1/status", async ({ request }) => {
        statusBodies.push((await request.json()) as Record<string, unknown>);
        const answer = statusAnswers.shift();
        if (answer) return answer();
        return HttpResponse.json({ ...ANIMAL, status: "SOLD" });
      }),
    );
  });

  async function openDialog(button: string) {
    const user = userEvent.setup();
    renderWithProviders(<AnimalProfilePage />);
    await screen.findByRole("heading", { level: 1, name: /G-001/ });
    await user.click(screen.getByRole("button", { name: button }));
    const dialog = await screen.findByRole("dialog");
    return { user, dialog };
  }

  it("asks for the re-weighed tick and resends the weight with weight_confirmed", async () => {
    weightAnswers.push(() => HttpResponse.json(WEIGHT_QUESTION, { status: 422 }));
    const { user, dialog } = await openDialog("Record weight");
    fireEvent.change(within(dialog).getByLabelText(/weight \(kg\)/i), { target: { value: "102" } });
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(weightBodies).toHaveLength(1));
    expect(weightBodies[0]).not.toHaveProperty("weight_confirmed");
    const question = await within(dialog).findByTestId("weight-confirm-question");
    expect(question).toHaveTextContent(
      EN("serverErrors.weightConfirmRequired", { tag: "G-001", weight: "102.0", reference: "34.0" }),
    );
    expect(question).toHaveTextContent(EN("animalDetail.weight.confirmTick"));
    await user.click(within(dialog).getByTestId("weight-confirm-tick"));
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(weightBodies).toHaveLength(2));
    expect(weightBodies[1]).toMatchObject({ weight_kg: 102, weight_confirmed: true });
  });

  it("never confirms a weight the tick was not about", async () => {
    weightAnswers.push(() => HttpResponse.json(WEIGHT_QUESTION, { status: 422 }));
    const { user, dialog } = await openDialog("Record weight");
    const field = within(dialog).getByLabelText(/weight \(kg\)/i);
    fireEvent.change(field, { target: { value: "102" } });
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await within(dialog).findByTestId("weight-confirm-question");
    await user.click(within(dialog).getByTestId("weight-confirm-tick"));
    fireEvent.change(field, { target: { value: "36" } });
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(weightBodies).toHaveLength(2));
    expect(weightBodies[1]).toMatchObject({ weight_kg: 36 });
    expect(weightBodies[1]).not.toHaveProperty("weight_confirmed");
  });

  it("shows the vet's certificate box when the server asks a meat sale for it", async () => {
    statusAnswers.push(() =>
      HttpResponse.json(
        {
          detail: "G-001 is sold only for meat, and not now (age unknown)",
          code: "LIFECYCLE_CONFLICT",
          reason: "SLAUGHTER_ONLY",
          params: { tag: "G-001", bar: "EGGS_AFTER_REDRENCH", problem: "AGE_UNKNOWN" },
        },
        { status: 409 },
      ),
    );
    const { user, dialog } = await openDialog("Change status");
    await pickOption(user, within(dialog).getByLabelText(/new status/i), "Sold");
    expect(within(dialog).queryByTestId("status-vet-certificate")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(statusBodies).toHaveLength(1));
    expect(statusBodies[0]).not.toHaveProperty("removal_reference");
    expect(await within(dialog).findByTestId("status-server-error")).toHaveTextContent(
      EN("serverErrors.slaughterOnly.AGE_UNKNOWN", { tag: "G-001" }),
    );
    const certificate = await within(dialog).findByTestId("status-vet-certificate");
    expect(within(dialog).getByLabelText(EN("animalDetail.statusDialog.vetCertificate"))).toBe(certificate);
    fireEvent.change(certificate, { target: { value: "  Vet cert 4/2027 " } });
    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(statusBodies).toHaveLength(2));
    expect(statusBodies[1]).toMatchObject({ new_status: "SOLD", removal_reference: "Vet cert 4/2027" });
    expect(statusBodies[1]).not.toHaveProperty("cull_destination");
  });
});
