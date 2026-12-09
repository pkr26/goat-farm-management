/**
 * decision-7-extras (UI decision 7): a male the owner keeps as a future sire.
 *
 * - An ACTIVE male's profile offers "Keep for breeding" (animals.create). One
 *   confirmation says what it does, then the page PATCHes {retain_as_sire}
 *   alone; the profile header shows the "Kept for breeding" badge.
 * - A kept male offers "Stop keeping for breeding", which PATCHes false.
 * - A female, a male who left the herd, or a caller without animals.create
 *   gets no such action.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import AnimalProfilePage from "./page";

const toastMocks = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("@/lib/toast", () => ({ toast: toastMocks }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/animals/1",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ id: "1" }),
}));

const BUCK = {
  id: 1,
  tag_number: "MK-101",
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

let stored: Record<string, unknown>;
let patchBodies: Record<string, unknown>[];

function serve(animal: Record<string, unknown>) {
  stored = { ...BUCK, ...animal };
  server.use(http.get("/api/animals/1", () => HttpResponse.json(profile(stored))));
}

beforeEach(() => {
  patchBodies = [];
  server.use(
    http.get("/api/health/restrictions/1", () =>
      HttpResponse.json({
        animal_id: 1,
        restriction_version: 0,
        active: false,
        actions: [],
        total: 0,
        limit: 25,
        offset: 0,
      }),
    ),
    http.patch("/api/animals/1", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      patchBodies.push(body);
      stored = { ...stored, ...body };
      return HttpResponse.json(stored);
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

describe("decision-7-extras: Keep for breeding on a male's profile", () => {
  it("keeps a male for breeding after one confirmation, and shows the badge", async () => {
    const user = userEvent.setup();
    serve({});
    renderWithProviders(<AnimalProfilePage />);

    const action = await screen.findByRole("button", { name: "Keep for breeding" });
    expect(screen.queryByTestId("retain-as-sire-badge")).toBeNull();
    await user.click(action);
    const dialog = await screen.findByRole("dialog", { name: "Keep for breeding" });
    expect(dialog).toHaveTextContent(
      "The app stops suggesting MK-101 for sale. Move him to the Breeding pen when he is 12 months old and 25 kg; the dashboard reminds you.",
    );
    expect(patchBodies).toHaveLength(0);
    await user.click(within(dialog).getByRole("button", { name: "Keep for breeding" }));

    await waitFor(() => expect(patchBodies).toEqual([{ retain_as_sire: true }]));
    expect(await screen.findByTestId("retain-as-sire-badge")).toHaveTextContent(
      "Kept for breeding",
    );
    expect(
      await screen.findByRole("button", { name: "Stop keeping for breeding" }),
    ).toBeInTheDocument();
  });

  it("does nothing on Cancel", async () => {
    const user = userEvent.setup();
    serve({});
    renderWithProviders(<AnimalProfilePage />);
    await user.click(await screen.findByRole("button", { name: "Keep for breeding" }));
    const dialog = await screen.findByRole("dialog", { name: "Keep for breeding" });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(patchBodies).toHaveLength(0);
  });

  it("stops keeping a kept male for breeding", async () => {
    const user = userEvent.setup();
    serve({ retain_as_sire: true });
    renderWithProviders(<AnimalProfilePage />);

    expect(await screen.findByTestId("retain-as-sire-badge")).toHaveTextContent(
      "Kept for breeding",
    );
    await user.click(screen.getByRole("button", { name: "Stop keeping for breeding" }));
    const dialog = await screen.findByRole("dialog", { name: "Stop keeping for breeding" });
    expect(dialog).toHaveTextContent("MK-101 can be suggested for sale again.");
    await user.click(within(dialog).getByRole("button", { name: "Stop keeping for breeding" }));
    await waitFor(() => expect(patchBodies).toEqual([{ retain_as_sire: false }]));
    await waitFor(() => expect(screen.queryByTestId("retain-as-sire-badge")).toBeNull());
  });

  it("offers no such action on a female's profile", async () => {
    serve({ sex: "F", tag_number: "D-12", current_bucket: "FOUNDATION" });
    renderWithProviders(<AnimalProfilePage />);
    await screen.findByText("Details");
    expect(screen.queryByTestId("retain-as-sire-action")).toBeNull();
    expect(screen.queryByRole("button", { name: "Keep for breeding" })).toBeNull();
  });

  it("offers no action on a male who left the herd, nor without animals.create", async () => {
    serve({ status: "SOLD", status_date: "2026-11-01", retain_as_sire: true });
    const { unmount } = renderWithProviders(<AnimalProfilePage />);
    await screen.findByText("Details");
    expect(screen.queryByTestId("retain-as-sire-action")).toBeNull();
    unmount();

    serve({});
    server.use(permissionsHandler(["dashboard.view", "animals.view", "animals.move"]));
    renderWithProviders(<AnimalProfilePage />);
    await screen.findByText("Details");
    expect(screen.queryByTestId("retain-as-sire-action")).toBeNull();
  });

  it("says it in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    serve({});
    renderWithProviders(
      <LanguageProvider>
        <AnimalProfilePage />
      </LanguageProvider>,
    );
    await user.click(
      await screen.findByRole("button", { name: translate("te", "animals.retainAsSire.keep") }),
    );
    const dialog = await screen.findByRole("dialog", { name: translate("te", "animals.retainAsSire.keep") });
    expect(dialog).toHaveTextContent(
      translate("te", "animals.retainAsSire.keepBody", { tag: "MK-101" }),
    );
  });
});
