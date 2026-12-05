/**
 * animals-01 (fe-livestock-4, product-ux-gaps-4): adding the goats a farm
 * already owns.
 *
 * - The owner's dashboard step opens /animals/new?mode=existing, which lands
 *   in "Already on the farm – bought earlier"; anyone else ignores the mode.
 * - A goat bought earlier is a PURCHASED historical import into the bucket
 *   the owner chooses: no batch, no quarantine. Its price needs its purchase
 *   date (the expense is booked on it), as the server requires.
 * - "Save and add another" keeps the mode, bucket, reason, seller and date
 *   for the next goat of a paper register.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import AnimalsPage from "./page";

const nav = vi.hoisted(() => {
  const state = { search: "" };
  const applyUrl = (url: string) => {
    state.search = url.includes("?") ? url.slice(url.indexOf("?") + 1) : "";
  };
  const push = vi.fn(applyUrl);
  const replace = vi.fn((url: string) => applyUrl(url));
  return { state, push, replace, router: { push, replace, prefetch: vi.fn() } };
});

vi.mock("next/navigation", () => ({
  useRouter: () => nav.router,
  usePathname: () => "/animals",
  useSearchParams: () => new URLSearchParams(nav.state.search),
  useParams: () => ({}),
}));

const toastMocks = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("@/lib/toast", () => ({ toast: toastMocks }));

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

const EXISTING = "Already on the farm – bought earlier";
const NEW_PURCHASE = "New purchase (arrives into quarantine)";
const BORN = "Historical born-on-farm import";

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

type User = ReturnType<typeof userEvent.setup>;

async function pickOption(user: User, trigger: HTMLElement, name: string) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

let bodies: Record<string, unknown>[];

beforeEach(() => {
  nav.state.search = "";
  nav.replace.mockClear();
  toastMocks.success.mockClear();
  bodies = [];
  server.use(
    http.get("/api/animals", () =>
      HttpResponse.json({ animals: [animal], total: 1, limit: 50, offset: 0 }),
    ),
    http.post("/api/animals", async ({ request }) => {
      bodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ ...animal, id: 100 + bodies.length }, { status: 201 });
    }),
  );
});

async function openDialog(user: User) {
  renderWithProviders(<AnimalsPage />);
  await screen.findAllByText("G-001");
  await user.click(screen.getByRole("button", { name: "Add animal" }));
  return await screen.findByRole("dialog", { name: "Add animal" });
}

describe("?mode=existing, the owner's first welcome step", () => {
  it("opens the dialog in 'Already on the farm – bought earlier' for the owner", async () => {
    nav.state.search = "new=1&mode=existing";
    renderWithProviders(<AnimalsPage />);
    const dialog = await screen.findByRole("dialog", { name: "Add animal" });

    expect(within(dialog).getByLabelText("Source *")).toHaveTextContent(EXISTING);
    expect(within(dialog).getByLabelText("Bucket *")).toHaveTextContent("Choose a bucket");
    expect(within(dialog).getByLabelText("Historical import reason *")).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Purchase date")).toBeInTheDocument();
    expect(within(dialog).getByTestId("create-recent-purchase-hint")).toHaveTextContent(
      "Bought in the last 45 days? Use 'New purchase' with the real purchase date",
    );
    expect(within(dialog).getByTestId("create-historical-expense-hint")).toHaveTextContent(
      "A price books the purchase as an expense on the purchase date",
    );
    // The deep link's params are stripped, so a reload does not reopen it.
    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/animals"));
  });

  it("is ignored for anyone but the owner, who never sees the existing modes", async () => {
    server.use(permissionsHandler(["animals.view", "animals.create", "purchases.manage"]));
    nav.state.search = "new=1&mode=existing";
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    const dialog = await screen.findByRole("dialog", { name: "Add animal" });

    expect(within(dialog).getByLabelText("Source *")).toHaveTextContent(NEW_PURCHASE);
    expect(within(dialog).queryByLabelText("Historical import reason *")).not.toBeInTheDocument();
    await user.click(within(dialog).getByLabelText("Source *"));
    expect(await screen.findByRole("option", { name: NEW_PURCHASE })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: EXISTING })).not.toBeInTheDocument();
    expect(screen.queryByRole("option", { name: BORN })).not.toBeInTheDocument();
  });
});

describe("a goat bought earlier", () => {
  it("is a PURCHASED historical import into the chosen bucket, with its provenance", async () => {
    const user = userEvent.setup();
    const dialog = await openDialog(user);
    await pickOption(user, within(dialog).getByLabelText("Source *"), EXISTING);
    await user.type(within(dialog).getByLabelText("Tag number"), "OLD-1");
    await pickOption(user, within(dialog).getByLabelText("Bucket *"), "Foundation");
    await user.type(
      within(dialog).getByLabelText("Historical import reason *"),
      "Bought at Bodhan shandy, 2025",
    );
    fireEvent.change(within(dialog).getByLabelText("Purchase date"), {
      target: { value: "2025-03-14" },
    });
    fireEvent.change(within(dialog).getByLabelText("Purchase price (₹)"), {
      target: { value: "6500" },
    });
    await user.type(within(dialog).getByLabelText("Seller name"), "Bodhan trader");
    await user.click(within(dialog).getByRole("button", { name: "Save animal" }));

    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({
      tag_number: "OLD-1",
      source: "PURCHASED",
      current_bucket: "FOUNDATION",
      historical_import_reason: "Bought at Bodhan shandy, 2025",
      purchase_date: "2025-03-14",
      purchase_price: 6500,
      seller_name: "Bodhan trader",
    });
  });

  it("needs a bucket, and a purchase date for its price, before anything is sent", async () => {
    const user = userEvent.setup();
    const dialog = await openDialog(user);
    await pickOption(user, within(dialog).getByLabelText("Source *"), EXISTING);
    await user.type(within(dialog).getByLabelText("Historical import reason *"), "Paper register");
    fireEvent.change(within(dialog).getByLabelText("Purchase price (₹)"), {
      target: { value: "5000" },
    });
    await user.click(within(dialog).getByRole("button", { name: "Save animal" }));

    expect(
      await within(dialog).findByText("Choose the bucket this animal is in"),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByText(
        "Enter the purchase date for this price: the expense is booked on that date",
      ),
    ).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Bucket *")).toHaveAttribute("aria-invalid", "true");
    expect(bodies).toHaveLength(0);
  });
});

describe("Save and add another", () => {
  it("keeps the mode, bucket, reason, seller and date for the next goat", async () => {
    const user = userEvent.setup();
    const dialog = await openDialog(user);
    await pickOption(user, within(dialog).getByLabelText("Sex *"), "Male");
    await pickOption(user, within(dialog).getByLabelText("Source *"), EXISTING);
    await pickOption(user, within(dialog).getByLabelText("Bucket *"), "Male kids");
    await user.type(within(dialog).getByLabelText("Tag number"), "OLD-M-1");
    await user.type(within(dialog).getByLabelText("Historical import reason *"), "Bakrid lot 2025");
    fireEvent.change(within(dialog).getByLabelText("Purchase date"), {
      target: { value: "2025-05-20" },
    });
    await user.type(within(dialog).getByLabelText("Seller name"), "Armoor market");
    fireEvent.change(within(dialog).getByLabelText("Purchase price (₹)"), {
      target: { value: "7000" },
    });
    await user.click(within(dialog).getByRole("button", { name: "Save and add another" }));

    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(toastMocks.success).toHaveBeenCalledWith("Animal added.");
    // The dialog stays open for the next goat.
    const next = screen.getByRole("dialog", { name: "Add animal" });
    await waitFor(() => expect(within(next).getByLabelText("Tag number")).toHaveValue(""));
    expect(within(next).getByLabelText("Sex *")).toHaveTextContent("Male");
    expect(within(next).getByLabelText("Source *")).toHaveTextContent(EXISTING);
    expect(within(next).getByLabelText("Bucket *")).toHaveTextContent("Male kids");
    expect(within(next).getByLabelText("Historical import reason *")).toHaveValue(
      "Bakrid lot 2025",
    );
    expect(within(next).getByLabelText("Purchase date")).toHaveValue("2025-05-20");
    expect(within(next).getByLabelText("Seller name")).toHaveValue("Armoor market");
    // What belongs to the goat itself starts blank.
    expect(within(next).getByLabelText("Purchase price (₹)")).toHaveValue(null);

    await user.type(within(next).getByLabelText("Tag number"), "OLD-M-2");
    await user.click(within(next).getByRole("button", { name: "Save animal" }));
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]).toMatchObject({
      tag_number: "OLD-M-2",
      sex: "M",
      source: "PURCHASED",
      current_bucket: "MALE_KIDS",
      historical_import_reason: "Bakrid lot 2025",
      purchase_date: "2025-05-20",
      seller_name: "Armoor market",
      purchase_price: null,
    });
    // A plain save closes the dialog, and the next open starts afresh.
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Add animal" })).not.toBeInTheDocument(),
    );
    await user.click(screen.getByRole("button", { name: "Add animal" }));
    const fresh = await screen.findByRole("dialog", { name: "Add animal" });
    expect(within(fresh).getByLabelText("Source *")).toHaveTextContent(NEW_PURCHASE);
  });
});
