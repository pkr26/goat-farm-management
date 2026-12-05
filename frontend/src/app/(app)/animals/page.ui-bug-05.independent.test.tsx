/**
 * ui-bug-05 independent verification (round 1): Add animal refuses a typed
 * tag in a purchase batch's B12-01 shape (the server's 422). The dialog says
 * why in the worker's words and stays open with the tag, so the entry is
 * fixed rather than lost.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import AnimalsPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/animals",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  (window as unknown as { ResizeObserver: typeof ResizeObserverStub }).ResizeObserver =
    ResizeObserverStub;
});

const animal = {
  id: 1,
  tag_number: "G-001",
  name: null,
  breed: "Osmanabadi",
  sex: "F",
  date_of_birth: "2024-05-10",
  estimated_dob: null,
  birth_type: null,
  source: "PURCHASED",
  dam_id: null,
  sire_id: null,
  birth_weight: null,
  current_bucket: "FOUNDATION",
  status: "ACTIVE",
  status_date: null,
  sale_price: null,
  purchase_date: null,
  purchase_price: null,
  seller_name: null,
  cull_candidate: false,
  age_months: 30,
  latest_weight_kg: 30,
  movement_restricted: false,
};

let bodies: Record<string, unknown>[];

beforeEach(() => {
  vi.mocked(toast.error).mockClear();
  vi.mocked(toast.success).mockClear();
  bodies = [];
  server.use(
    http.get("/api/animals", () =>
      HttpResponse.json({ animals: [animal], total: 1, limit: 50, offset: 0 }),
    ),
    http.post("/api/animals", async ({ request }) => {
      bodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(
        { detail: "Tags like B12-01 are reserved for purchase batches", code: "VALIDATION_ERROR" },
        { status: 422 },
      );
    }),
  );
});

describe("Add animal: a tag in the batch shape (ui-bug-05 independent)", () => {
  it("says the B12-01 shape belongs to purchase batches and keeps the entry", async () => {
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    await screen.findAllByText("G-001");
    await user.click(screen.getByRole("button", { name: "Add animal" }));
    const dialog = await screen.findByRole("dialog", { name: "Add animal" });

    await user.click(within(dialog).getByLabelText("Source *"));
    await user.click(
      await screen.findByRole("option", { name: "New purchase (arrives into quarantine)" }),
    );
    await user.type(within(dialog).getByLabelText("Tag number"), "B4-01");
    await user.click(within(dialog).getByRole("button", { name: "Save animal" }));

    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ tag_number: "B4-01" });
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "Tags like B12-01 are reserved for purchase batches.",
      ),
    );
    expect(toast.success).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "Add animal" })).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Tag number")).toHaveValue("B4-01");
  });
});
