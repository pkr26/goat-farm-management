/**
 * decision-7-extras, independent verification (round 1): the profile's
 * "Keep for breeding" action when the server says no, and the badge's guards.
 *
 * - A 422 "Only a male can be kept for breeding." reads in the worker's
 *   language inside the dialog; the dialog stays open and no badge appears.
 * - A 409 (the male left the herd meanwhile) shows an error, not a badge.
 * - A female never shows the badge or the action, even if a stale payload
 *   carries the flag.
 * - Editing the phenotype never sends the flag, so it cannot flip it.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import AnimalProfilePage from "./page";

const toastMocks = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("@/lib/toast", () => ({ toast: toastMocks }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/animals/7",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ id: "7" }),
}));

const BUCK = {
  id: 7,
  tag_number: "MK-707",
  name: null,
  breed: "Osmanabadi",
  sex: "M",
  date_of_birth: "2026-01-10",
  estimated_dob: null,
  birth_type: "SINGLE",
  source: "BORN",
  dam_id: null,
  sire_id: null,
  birth_weight: 2.6,
  coat_color: null,
  horned: null,
  current_bucket: "MALE_KIDS",
  status: "ACTIVE",
  status_date: null,
  sale_price: null,
  sale_weight_kg: null,
  purchase_date: null,
  purchase_price: null,
  seller_name: null,
  cull_candidate: false,
  retain_as_sire: false,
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
  created_at: "2026-01-10T05:30:00Z",
  age_months: 10,
  latest_weight_kg: 22,
  days_in_current_bucket: 200,
};

function profile(animal: Record<string, unknown>) {
  return {
    animal,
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
}

let patchBodies: Record<string, unknown>[];

function serve(animal: Record<string, unknown>, patch: () => Response) {
  const stored = { ...BUCK, ...animal };
  server.use(
    http.get("/api/animals/7", () => HttpResponse.json(profile(stored))),
    http.patch("/api/animals/7", async ({ request }) => {
      patchBodies.push((await request.json()) as Record<string, unknown>);
      return patch();
    }),
  );
}

beforeEach(() => {
  patchBodies = [];
  server.use(
    http.get("/api/health/restrictions/7", () =>
      HttpResponse.json({
        animal_id: 7,
        restriction_version: 0,
        active: false,
        actions: [],
        total: 0,
        limit: 25,
        offset: 0,
      }),
    ),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

describe("decision-7-extras (independent): Keep for breeding when the server refuses", () => {
  it("shows the female refusal in Telugu inside the dialog and no badge", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    serve({}, () =>
      HttpResponse.json({ detail: "Only a male can be kept for breeding." }, { status: 422 }),
    );
    renderWithProviders(
      <LanguageProvider>
        <AnimalProfilePage />
      </LanguageProvider>,
    );
    const keep = translate("te", "animals.retainAsSire.keep");
    await user.click(await screen.findByRole("button", { name: keep }));
    const dialog = await screen.findByRole("dialog", { name: keep });
    await user.click(within(dialog).getByRole("button", { name: keep }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      translate("te", "serverErrors.retainAsSireMale"),
    );
    expect(patchBodies).toEqual([{ retain_as_sire: true }]);
    expect(screen.getByRole("dialog", { name: keep })).toBeInTheDocument();
    expect(screen.queryByTestId("retain-as-sire-badge")).toBeNull();
    expect(screen.queryByText(/Only a male can be kept/)).toBeNull();
  });

  it("shows an error, not a badge, when the male left the herd meanwhile", async () => {
    const user = userEvent.setup();
    serve({}, () =>
      HttpResponse.json(
        { detail: "MK-707 is sold", code: "LIFECYCLE_CONFLICT" },
        { status: 409 },
      ),
    );
    renderWithProviders(<AnimalProfilePage />);
    await user.click(await screen.findByRole("button", { name: "Keep for breeding" }));
    const dialog = await screen.findByRole("dialog", { name: "Keep for breeding" });
    await user.click(within(dialog).getByRole("button", { name: "Keep for breeding" }));

    expect(await within(dialog).findByRole("alert")).not.toBeEmptyDOMElement();
    expect(screen.queryByTestId("retain-as-sire-badge")).toBeNull();
    expect(screen.getByRole("dialog", { name: "Keep for breeding" })).toBeInTheDocument();
  });
});

describe("decision-7-extras (independent): the badge and the action's guards", () => {
  it("never marks a female, even when a stale payload carries the flag", async () => {
    serve({ sex: "F", tag_number: "D-12", current_bucket: "FOUNDATION", retain_as_sire: true }, () =>
      HttpResponse.json({}),
    );
    renderWithProviders(<AnimalProfilePage />);
    await screen.findByText("Details");
    expect(screen.queryByTestId("retain-as-sire-badge")).toBeNull();
    expect(screen.queryByTestId("retain-as-sire-action")).toBeNull();
    expect(screen.queryByText("Kept for breeding")).toBeNull();
  });

  it("marks a kept male in the Breeding pen and lets the owner stop keeping him", async () => {
    serve({ current_bucket: "BREEDING", retain_as_sire: true, age_months: 14 }, () =>
      HttpResponse.json({ ...BUCK, current_bucket: "BREEDING", retain_as_sire: false }),
    );
    renderWithProviders(<AnimalProfilePage />);
    expect(await screen.findByTestId("retain-as-sire-badge")).toHaveTextContent(
      "Kept for breeding",
    );
    expect(screen.getByTestId("retain-as-sire-action")).toHaveTextContent(
      "Stop keeping for breeding",
    );
  });

  it("does not send the flag when only the phenotype is edited", async () => {
    const user = userEvent.setup();
    serve({ retain_as_sire: true }, () =>
      HttpResponse.json({ ...BUCK, retain_as_sire: true, horned: null }),
    );
    renderWithProviders(<AnimalProfilePage />);
    await user.click(await screen.findByRole("button", { name: "Edit phenotype" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit phenotype" });
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patchBodies).toHaveLength(1));
    expect(patchBodies[0]).not.toHaveProperty("retain_as_sire");
    expect(Object.keys(patchBodies[0]).sort()).toEqual(["coat_color", "horned"]);
  });
});
