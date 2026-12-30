/**
 * quarantine-v2 round B: a goat kept for slaughter only (a brucellosis or
 * Johne's positive) leaves as CULLED to a licensed slaughterhouse with the
 * DVO's or slaughterhouse's reference, or DEAD (put down by the vet), whose
 * order reference the dialog collects. The fields are sent only when given,
 * so an ordinary exit's request is unchanged, and the server's refusal names
 * the box to tick.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import AnimalProfilePage from "./page";

const nav = vi.hoisted(() => ({ id: "1" }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/animals/1",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ id: nav.id }),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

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

describe("AnimalProfilePage: the slaughter-only exits (quarantine-v2 round B)", () => {
  let statusBodies: Record<string, unknown>[];
  let refusal: Record<string, unknown> | null;

  beforeEach(() => {
    nav.id = "1";
    statusBodies = [];
    refusal = null;
    server.use(
      http.get("/api/animals/1", () => HttpResponse.json(PROFILE)),
      http.get("/api/health/restrictions/1", () => HttpResponse.json({ restricted: false, reason: null })),
      http.get("/api/animals/1/sale-check", () =>
        HttpResponse.json({ withdrawal_until: null, fmd_dose_date: null, fmd_caution_until: null }),
      ),
      http.post("/api/animals/1/status", async ({ request }) => {
        statusBodies.push((await request.json()) as Record<string, unknown>);
        if (refusal) return HttpResponse.json(refusal, { status: 409 });
        return HttpResponse.json({ ...ANIMAL, status: "CULLED" });
      }),
    );
  });

  async function openStatus() {
    const user = userEvent.setup();
    renderWithProviders(<AnimalProfilePage />);
    await screen.findByRole("heading", { level: 1, name: /G-001/ });
    await user.click(screen.getByRole("button", { name: "Change status" }));
    const dialog = await screen.findByRole("dialog");
    return { user, dialog };
  }

  it("sends a cull's licensed slaughterhouse and its trimmed reference", async () => {
    const { user, dialog } = await openStatus();
    await pickOption(user, within(dialog).getByLabelText(/new status/i), "Culled");
    expect(within(dialog).queryByLabelText(/^Reference/)).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("checkbox", { name: "Sent to a licensed slaughterhouse" }));
    fireEvent.change(within(dialog).getByLabelText(/^Reference/), {
      target: { value: "  DVO letter 12/2027 " },
    });
    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));

    await waitFor(() => expect(statusBodies).toHaveLength(1));
    expect(statusBodies[0]).toMatchObject({
      new_status: "CULLED",
      cull_destination: "LICENSED_SLAUGHTERHOUSE",
      removal_reference: "DVO letter 12/2027",
    });
  });

  it("sends an ordinary cull without the new fields, and drops them when the status changes", async () => {
    const { user, dialog } = await openStatus();
    const combo = () => within(dialog).getByLabelText(/new status/i);
    await pickOption(user, combo(), "Culled");
    await user.click(within(dialog).getByRole("checkbox", { name: "Sent to a licensed slaughterhouse" }));
    fireEvent.change(within(dialog).getByLabelText(/^Reference/), { target: { value: "R-1" } });
    await pickOption(user, combo(), "Sold");
    await pickOption(user, combo(), "Culled");
    expect(within(dialog).getByRole("checkbox", { name: "Sent to a licensed slaughterhouse" })).not.toBeChecked();
    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));

    await waitFor(() => expect(statusBodies).toHaveLength(1));
    expect(statusBodies[0]).toMatchObject({ new_status: "CULLED" });
    expect(statusBodies[0]).not.toHaveProperty("cull_destination");
    expect(statusBodies[0]).not.toHaveProperty("removal_reference");
  });

  it("asks a put-down for the vet's order reference and sends it", async () => {
    const { user, dialog } = await openStatus();
    await pickOption(user, within(dialog).getByLabelText(/new status/i), "Dead");
    expect(within(dialog).queryByLabelText(/^Order reference/)).not.toBeInTheDocument();
    await pickOption(user, within(dialog).getByLabelText("Cause (coded)"), "Put down by the vet");
    const order = within(dialog).getByLabelText(/^Order reference/);
    expect(order).toHaveAccessibleDescription(/pregnant or has a kid under 3 months/);
    fireEvent.change(order, { target: { value: "VO order 7" } });
    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));

    await waitFor(() => expect(statusBodies).toHaveLength(1));
    expect(statusBodies[0]).toMatchObject({
      new_status: "DEAD",
      mortality_cause_code: "PUT_DOWN",
      removal_reference: "VO order 7",
    });
    expect(statusBodies[0]).not.toHaveProperty("cull_destination");
  });

  it("refuses a reference over 200 characters before it is sent", async () => {
    const { user, dialog } = await openStatus();
    await pickOption(user, within(dialog).getByLabelText(/new status/i), "Culled");
    await user.click(within(dialog).getByRole("checkbox", { name: "Sent to a licensed slaughterhouse" }));
    const reference = within(dialog).getByLabelText(/^Reference/);
    fireEvent.change(reference, { target: { value: "r".repeat(201) } });
    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));

    expect(await within(dialog).findByText("The reference cannot exceed 200 characters")).toBeInTheDocument();
    expect(reference).toHaveAttribute("aria-invalid", "true");
    expect(statusBodies).toHaveLength(0);
  });

  it("explains the server's refusal of a slaughter-only goat's cull with the box to tick", async () => {
    refusal = {
      detail: "G-001 leaves only to a licensed slaughterhouse (BRUCELLOSIS_POSITIVE)",
      reason: "SLAUGHTER_ONLY",
      params: { tag: "G-001", bar: "BRUCELLOSIS_POSITIVE", problem: "DESTINATION_REQUIRED" },
    };
    const { user, dialog } = await openStatus();
    await pickOption(user, within(dialog).getByLabelText(/new status/i), "Culled");
    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));

    const message = await within(dialog).findByTestId("status-server-error");
    expect(message).toHaveTextContent(
      "G-001 leaves only to a licensed slaughterhouse: tick 'Sent to a licensed slaughterhouse' and give the DVO's or slaughterhouse's reference",
    );
  });

  it("explains a refused put-down of a pregnant slaughter-only goat", async () => {
    refusal = {
      detail: "G-001 is put down while pregnant only on the vet's order",
      reason: "SLAUGHTER_ONLY",
      params: { tag: "G-001", bar: "BRUCELLOSIS_POSITIVE", problem: "PUT_DOWN_PREGNANT" },
    };
    const { user, dialog } = await openStatus();
    await pickOption(user, within(dialog).getByLabelText(/new status/i), "Dead");
    await pickOption(user, within(dialog).getByLabelText("Cause (coded)"), "Put down by the vet");
    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));

    const message = await within(dialog).findByTestId("status-server-error");
    expect(message).toHaveTextContent(
      "G-001 is pregnant: she is put down only on the vet's or veterinary officer's order. Give the order's reference",
    );
  });
});
