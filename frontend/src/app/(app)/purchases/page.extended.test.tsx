/**
 * Purchases page: batch list (dates, Indian ₹ prices, fallback dashes, open
 * task badges), new-batch dialog (count/age/weight/price/date validation, sex
 * default/override + payload mapping), per-batch detail dialog (created
 * animals, open quarantine tasks) and RBAC gating.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { toast } from "@/lib/toast";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { scoped } from "@/test/toast-scope";
import { farmToday } from "@/lib/format";

import PurchasesPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/purchases",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

function localToday(): string {
  return farmToday();
}

const BATCH_1 = {
  id: 5,
  date: "2026-01-05",
  supplier: "Sharma Goat Farm",
  count: 50,
  avg_age_months: 8,
  avg_weight_kg: 18.5,
  total_price: 150000,
  notes: "foundation stock",
  animals_created: 50,
  open_tasks: 3,
};

const BATCH_2 = {
  id: 6,
  date: "2026-02-10",
  supplier: null,
  count: 20,
  avg_age_months: null,
  avg_weight_kg: null,
  total_price: null,
  notes: null,
  animals_created: 0,
  open_tasks: 0,
};

const TASK_PENDING = {
  id: 91,
  title: "Deworm batch",
  due_date: "2026-01-08",
  status: "PENDING",
  category: "DEWORMING",
  auto_generated: true,
  animal_id: null,
  purchase_batch_id: 5,
  breeding_record_id: null,
  assigned_role_id: null,
  assigned_user_id: null,
  recur_days: null,
  completed_by_id: null,
  completed_at: null,
  verified_by_id: null,
  verified_at: null,
  verification_note: null,
  skipped_by_id: null,
  action_url: null,
};

const TASK_DONE = { ...TASK_PENDING, id: 92, title: "PPR vaccine", status: "DONE" };

const ANIMAL_STUB = {
  id: 11,
  tag_number: "B5-001",
  name: null,
  breed: "Osmanabadi",
  sex: "F",
  date_of_birth: null,
  estimated_dob: null,
  birth_type: null,
  source: "PURCHASED",
  dam_id: null,
  sire_id: null,
  birth_weight: null,
  current_bucket: "QUARANTINE",
  status: "ACTIVE",
  status_date: null,
  sale_price: null,
  purchase_date: "2026-01-05",
  purchase_price: null,
  seller_name: null,
  cull_candidate: false,
  notes: null,
  created_at: "2026-01-05T05:30:00Z",
};

function listHandler(batches: unknown[]) {
  return http.get("/api/purchases", () =>
    HttpResponse.json({ batches, total: batches.length, limit: 50, offset: 0 }),
  );
}

async function renderLoaded() {
  renderWithProviders(<PurchasesPage />);
  expect(await screen.findByText("Sharma Goat Farm")).toBeInTheDocument();
}

describe("PurchasesPage batch list", () => {
  beforeEach(() => {
    server.use(listHandler([BATCH_1, BATCH_2]));
  });

  it("renders each batch with formatted date, age, weight and Indian ₹ price", async () => {
    await renderLoaded();

    const row = screen.getByText("Sharma Goat Farm").closest("tr") as HTMLElement;
    const cells = within(row).getAllByRole("cell");
    expect(cells[0]).toHaveTextContent("#5");
    expect(cells[1]).toHaveTextContent("5 Jan 2026");
    expect(cells[3]).toHaveTextContent(/^50$/); // count
    expect(cells[4]).toHaveTextContent("8 mo");
    expect(cells[5]).toHaveTextContent("18.5 kg");
    expect(cells[6]).toHaveTextContent("₹1,50,000");
  });

  it("shows — fallbacks for missing supplier, age, weight and price", async () => {
    await renderLoaded();

    const row = screen.getByText("#6").closest("tr") as HTMLElement;
    const cells = within(row).getAllByRole("cell");
    expect(cells[2]).toHaveTextContent("—"); // supplier
    expect(cells[4]).toHaveTextContent("—"); // avg age
    expect(cells[5]).toHaveTextContent("—"); // avg weight
    expect(cells[6]).toHaveTextContent("—"); // total price
  });

  it("badges open quarantine task counts, plain 0 when none", async () => {
    await renderLoaded();

    const row1 = screen.getByText("#5").closest("tr") as HTMLElement;
    expect(within(row1).getAllByRole("cell")[8]).toHaveTextContent(/^3$/);
    const row2 = screen.getByText("#6").closest("tr") as HTMLElement;
    expect(within(row2).getAllByRole("cell")[8]).toHaveTextContent(/^0$/);
  });

  it("shows the empty message when no batches exist", async () => {
    server.use(listHandler([]));
    renderWithProviders(<PurchasesPage />);
    expect(await screen.findByText("No purchase batches yet.")).toBeInTheDocument();
  });

  it("shows the error detail when the list GET fails", async () => {
    server.use(
      http.get("/api/purchases", () =>
        HttpResponse.json({ detail: "purchases down" }, { status: 500 }),
      ),
    );
    renderWithProviders(<PurchasesPage />);
    expect(await screen.findByText("purchases down")).toBeInTheDocument();
  });
});

describe("PurchasesPage RBAC", () => {
  it("denies access without purchases.view and never calls the endpoint", async () => {
    let calls = 0;
    server.use(
      permissionsHandler(["animals.view"]),
      http.get("/api/purchases", () => {
        calls += 1;
        return HttpResponse.json({ batches: [], total: 0, limit: 50, offset: 0 });
      }),
    );
    const { waitForAuthIdle } = renderWithProviders(<PurchasesPage />);
    await waitForAuthIdle();

    expect(await screen.findByText("You don't have access to this page.")).toBeInTheDocument();
    expect(calls).toBe(0);
  });

  it("shows a permission error instead of misreporting no access", async () => {
    server.use(
      http.get("/api/auth/permissions", () =>
        HttpResponse.json({ detail: "permissions unavailable" }, { status: 503 }),
      ),
    );
    renderWithProviders(<PurchasesPage />);

    expect(
      await screen.findByText("Could not load your permissions — refresh the page to try again."),
    ).toBeInTheDocument();
  });

  it("hides New batch for a purchases.view-only user", async () => {
    server.use(permissionsHandler(["purchases.view"]), listHandler([BATCH_1]));
    renderWithProviders(<PurchasesPage />);
    expect(await screen.findByText("Sharma Goat Farm")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New batch" })).not.toBeInTheDocument();
  });
});

describe("PurchasesPage new-batch dialog", () => {
  let postCalls: number;
  let postBody: Record<string, unknown> | null;
  let listCalls: number;

  beforeEach(() => {
    vi.mocked(toast.error).mockClear();
    postCalls = 0;
    postBody = null;
    listCalls = 0;
    server.use(
      http.get("/api/purchases", () => {
        listCalls += 1;
        return HttpResponse.json({ batches: [BATCH_1], total: 1, limit: 50, offset: 0 });
      }),
      http.post("/api/purchases/new", async ({ request }) => {
        postCalls += 1;
        postBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ ...BATCH_1, id: 7 }, { status: 201 });
      }),
    );
  });

  async function openDialog() {
    const user = userEvent.setup();
    await renderLoaded();
    await user.click(screen.getByRole("button", { name: "New batch" }));
    const dialog = await screen.findByRole("dialog");
    return { user, dialog };
  }

  function setDate(dialog: HTMLElement, value: string) {
    fireEvent.change(within(dialog).getByLabelText(/^Date/), { target: { value } });
  }

  async function reviewAndConfirm(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement) {
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));
    expect(await within(dialog).findByText("Review purchase consequences")).toBeInTheDocument();
    expect(postCalls).toBe(0);
    await user.click(within(dialog).getByRole("button", { name: "Confirm and create" }));
  }

  it("opens with today, count 1 and create_animals pre-checked", async () => {
    const { dialog } = await openDialog();

    expect(within(dialog).getByLabelText(/^Date/)).toHaveValue(localToday());
    expect(within(dialog).getByLabelText(/Count/)).toHaveValue(1);
    expect(within(dialog).getByRole("checkbox")).toBeChecked();
  });

  it("rejects a non-integer count", async () => {
    const { user, dialog } = await openDialog();

    const count = within(dialog).getByLabelText(/Count/);
    await user.clear(count);
    await user.type(count, "2.5");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(await within(dialog).findByText("Count must be a whole number")).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("rejects a count above 1000", async () => {
    const { user, dialog } = await openDialog();

    const count = within(dialog).getByLabelText(/Count/);
    await user.clear(count);
    await user.type(count, "1001");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(await within(dialog).findByText("At most 1000 animals")).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("rejects a zero count", async () => {
    const { user, dialog } = await openDialog();

    const count = within(dialog).getByLabelText(/Count/);
    await user.clear(count);
    await user.type(count, "0");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(await within(dialog).findByText("At least 1 animal")).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("requires a date", async () => {
    const { user, dialog } = await openDialog();

    setDate(dialog, "");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(await within(dialog).findByText("Date is required")).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("rejects a date before year 2000", async () => {
    const { user, dialog } = await openDialog();

    setDate(dialog, "1999-12-31");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(await within(dialog).findByText("Date must be year 2000 or later")).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("rejects a future date", async () => {
    const { user, dialog } = await openDialog();

    setDate(dialog, "2099-01-01");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(await within(dialog).findByText("Date cannot be in the future")).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("rejects a negative average age", async () => {
    const { user, dialog } = await openDialog();

    await user.type(within(dialog).getByLabelText(/Avg age/), "-1");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(await within(dialog).findByText("Cannot be negative")).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("rejects an average age above 240 months", async () => {
    const { user, dialog } = await openDialog();

    await user.type(within(dialog).getByLabelText(/Avg age/), "241");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(await within(dialog).findByText("At most 240 months")).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  // REGRESSION — the helper text still described the old fixed 30.44-day
  // month average after _estimated_dob_from_age switched to interpolating
  // over the actual calendar-month day span.
  it("describes the calendar-anchored interpolation, not a 30.44-day average", async () => {
    const { dialog } = await openDialog();

    expect(
      within(dialog).getByText(/actual day span of the surrounding calendar month/),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(/30\.44-day/)).not.toBeInTheDocument();
  });

  it("rejects a negative average weight", async () => {
    const { user, dialog } = await openDialog();

    await user.type(within(dialog).getByLabelText(/Avg weight/), "-0.5");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(await within(dialog).findByText("Cannot be negative")).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  // REGRESSION — avg_weight_kg had only a lower bound client-side, so a
  // grams-vs-kg typo passed the review step and only failed on the final POST
  // with a raw pydantic message and no field-level error.
  it("rejects an average weight above the species ceiling", async () => {
    const { user, dialog } = await openDialog();

    await user.type(within(dialog).getByLabelText(/Avg weight/), "2500");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(
      await within(dialog).findByText("At most 150 kg for this farm's species"),
    ).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("rejects a negative total price", async () => {
    const { user, dialog } = await openDialog();

    await user.type(within(dialog).getByLabelText(/Total price/), "-100");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(await within(dialog).findByText("Cannot be negative")).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("rejects a non-zero total price below half a paisa", async () => {
    const { user, dialog } = await openDialog();

    await user.type(within(dialog).getByLabelText(/Total price/), "0.004");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(await within(dialog).findByText("Amount must be ₹0 or at least ₹0.005"))
      .toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  // REGRESSION — total_price had no upper bound client-side, so a value past
  // the backend's NonNegativeMoneyFloat cap only failed on the final POST.
  it("rejects a total price above the server's ₹1,000,000,000 ceiling", async () => {
    const { user, dialog } = await openDialog();

    await user.type(within(dialog).getByLabelText(/Total price/), "1000000001");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(
      await within(dialog).findByText("Total price cannot exceed ₹1,000,000,000"),
    ).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("rejects notes above the API's 4000-character cap and accepts the exact boundary", async () => {
    const { user, dialog } = await openDialog();
    const notes = within(dialog).getByLabelText(/Notes/);

    fireEvent.change(notes, { target: { value: "n".repeat(4_001) } });
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(
      await within(dialog).findByText("Notes cannot exceed 4000 characters"),
    ).toBeInTheDocument();
    expect(notes).toHaveAccessibleDescription("Notes cannot exceed 4000 characters");
    expect(postCalls).toBe(0);

    fireEvent.change(notes, { target: { value: "n".repeat(4_000) } });
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(await within(dialog).findByText("Review purchase consequences")).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("POSTs nulls for every blank optional on a minimal submit", async () => {
    const { user, dialog } = await openDialog();
    const callsBefore = listCalls;

    await reviewAndConfirm(user, dialog);

    await waitFor(() => expect(postCalls).toBe(1));
    expect(postBody).toEqual({
      date: localToday(),
      supplier: null,
      origin_market: null,
      transport_hours: null,
      seller_health_history: null,
      count: 1,
      sex: "F",
      avg_age_months: null,
      avg_weight_kg: null,
      individual_weights_kg: null,
      // ui-bug-05: blank ear tags → null, and the batch numbers them B<id>-01 ….
      ear_tags: null,
      total_price: null,
      notes: null,
      create_animals: true,
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(listCalls).toBeGreaterThan(callsBefore));
  });

  it("shows side effects and allows editing before any POST", async () => {
    const { user, dialog } = await openDialog();
    const count = within(dialog).getByLabelText(/Count/);
    await user.clear(count);
    await user.type(count, "12");
    await user.type(within(dialog).getByLabelText(/Total price/), "150000");

    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));
    expect(await within(dialog).findByText("12 in QUARANTINE")).toBeInTheDocument();
    expect(within(dialog).getByText(/₹1,50,000 ANIMAL_PURCHASE/)).toBeInTheDocument();
    expect(within(dialog).getByText(/does not currently provide a batch reversal/)).toBeInTheDocument();
    expect(postCalls).toBe(0);

    await user.click(within(dialog).getByRole("button", { name: "Back and edit" }));
    expect(within(dialog).getByLabelText(/Count/)).toHaveValue(12);
    expect(postCalls).toBe(0);
  });

  it("POSTs trimmed values and honors an unchecked create_animals", async () => {
    const { user, dialog } = await openDialog();

    setDate(dialog, "2026-01-05");
    await user.type(within(dialog).getByLabelText(/Supplier/), "  Sharma Goat Farm  ");
    const count = within(dialog).getByLabelText(/Count/);
    await user.clear(count);
    await user.type(count, "12");
    await user.type(within(dialog).getByLabelText(/Avg age/), "8");
    await user.type(within(dialog).getByLabelText(/Avg weight/), "18.5");
    await user.type(within(dialog).getByLabelText(/Total price/), "150000");
    await user.type(within(dialog).getByLabelText(/Notes/), "  foundation stock  ");
    await user.click(within(dialog).getByRole("checkbox"));
    expect(
      within(dialog).getByText(/records only the batch and any purchase expense/),
    ).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));
    expect(await within(dialog).findByText("Review purchase consequences")).toBeInTheDocument();
    expect(within(dialog).getByText("None (no animal stubs)")).toBeInTheDocument();
    expect(within(dialog).queryByText("45-day quarantine schedule")).not.toBeInTheDocument();
    expect(postCalls).toBe(0);
    await user.click(within(dialog).getByRole("button", { name: "Confirm and create" }));

    await waitFor(() => expect(postCalls).toBe(1));
    expect(postBody).toEqual({
      date: "2026-01-05",
      supplier: "Sharma Goat Farm",
      origin_market: null,
      transport_hours: null,
      seller_health_history: null,
      count: 12,
      sex: "F",
      avg_age_months: 8,
      avg_weight_kg: 18.5,
      individual_weights_kg: null,
      ear_tags: null, // ui-bug-05: no ear tags typed
      total_price: 150000,
      notes: "foundation stock",
      create_animals: false,
    });
  });

  it("POSTs the provenance fields and parsed per-head arrival weights", async () => {
    const { user, dialog } = await openDialog();

    await user.type(within(dialog).getByLabelText(/Origin market/), "  Warangal weekly market  ");
    await user.type(within(dialog).getByLabelText(/Transport hours/), "4");
    await user.type(
      within(dialog).getByLabelText(/Seller health history/),
      "  PPR vaccinated in March  ",
    );
    const count = within(dialog).getByLabelText(/Count/);
    await user.clear(count);
    await user.type(count, "2");
    await user.type(
      within(dialog).getByLabelText(/Individual arrival weights/),
      "24.5\n\n23.8\n",
    );

    await reviewAndConfirm(user, dialog);

    await waitFor(() => expect(postCalls).toBe(1));
    expect(postBody).toMatchObject({
      origin_market: "Warangal weekly market",
      transport_hours: 4,
      seller_health_history: "PPR vaccinated in March",
      count: 2,
      // Blank lines are dropped; one weight per head survives as numbers.
      individual_weights_kg: [24.5, 23.8],
    });
  });

  it("rejects arrival weights that do not match the animal count", async () => {
    const { user, dialog } = await openDialog();
    const weights = within(dialog).getByLabelText(/Individual arrival weights/);

    await user.type(weights, "24.5\n23.8");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(
      await within(dialog).findByText("Enter exactly 1 weights (one per animal) — got 2"),
    ).toBeInTheDocument();
    // The help text tracks the count the weights must match.
    expect(within(dialog).getByText(/exactly 1 line/)).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("rejects an arrival weight outside the credible band", async () => {
    const { user, dialog } = await openDialog();
    const weights = within(dialog).getByLabelText(/Individual arrival weights/);

    await user.type(weights, "0.05");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(
      await within(dialog).findByText("Line 1: each weight must be between 0.1 and 150 kg"),
    ).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("rejects arrival weights when animal-stub creation is off", async () => {
    const { user, dialog } = await openDialog();
    const weights = within(dialog).getByLabelText(/Individual arrival weights/);

    await user.click(within(dialog).getByRole("checkbox"));
    // Without stubs there is nowhere to write the weights: inert, not editable.
    expect(weights).toBeDisabled();

    await user.click(within(dialog).getByRole("checkbox"));
    await user.type(weights, "24.5\n23.8");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(
      await within(dialog).findByText("Enter exactly 1 weights (one per animal) — got 2"),
    ).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("rejects transport hours above the journey ceiling", async () => {
    const { user, dialog } = await openDialog();

    await user.type(within(dialog).getByLabelText(/Transport hours/), "300");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    expect(await within(dialog).findByText("At most 240 hours")).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("opens with Female preselected and POSTs sex M when Male is picked", async () => {
    const { user, dialog } = await openDialog();
    const sexTrigger = within(dialog).getByRole("combobox");
    expect(sexTrigger).toHaveTextContent("Female");
    await user.click(sexTrigger);
    await user.click(await screen.findByRole("option", { name: "Male" }));
    expect(sexTrigger).toHaveTextContent("Male");
    await reviewAndConfirm(user, dialog);

    await waitFor(() => expect(postCalls).toBe(1));
    expect(postBody).toMatchObject({ sex: "M" });
  });

  it("keeps the dialog open on a server error", async () => {
    server.use(
      http.post("/api/purchases/new", () => {
        postCalls += 1;
        return HttpResponse.json({ detail: "duplicate batch" }, { status: 400 });
      }),
    );
    const { user, dialog } = await openDialog();

    await reviewAndConfirm(user, dialog);

    await waitFor(() => expect(postCalls).toBe(1));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(toast.error).toHaveBeenCalledWith("duplicate batch", scoped("purchases:create"));
  });

  it("does not reopen a new batch form while a dismissed create is still in flight", async () => {
    let releaseCreate: (() => void) | undefined;
    const parked = new Promise<void>((resolve) => {
      releaseCreate = resolve;
    });
    server.use(
      http.post("/api/purchases/new", async () => {
        postCalls += 1;
        await parked;
        return HttpResponse.json({ ...BATCH_1, id: 7 }, { status: 201 });
      }),
    );
    const { user, dialog } = await openDialog();
    await reviewAndConfirm(user, dialog);
    await waitFor(() => expect(postCalls).toBe(1));

    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // createBatch() resets and closes on success. Reopening before that late
    // continuation ran used to let it erase an unrelated new draft.
    const trigger = screen.getByRole("button", { name: "New batch" });
    expect(trigger).toBeDisabled();
    await user.click(trigger);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    releaseCreate?.();
    await waitFor(() => expect(trigger).toBeEnabled());
    expect(postCalls).toBe(1);
  });
});

describe("PurchasesPage batch detail dialog", () => {
  beforeEach(() => {
    server.use(
      listHandler([BATCH_1]),
      http.get("/api/purchases/5", () =>
        HttpResponse.json({
          batch: BATCH_1,
          animals: [ANIMAL_STUB],
          tasks: [TASK_PENDING, TASK_DONE],
          animals_total: 1,
          animals_limit: 100,
          animals_offset: 0,
        }),
      ),
    );
  });

  async function openDetail() {
    const user = userEvent.setup();
    await renderLoaded();
    const row = screen.getByText("#5").closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "View" }));
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText(/^Animals created \(/);
    return { user, dialog };
  }

  it("shows the batch header with date, supplier, headcount and ₹ price", async () => {
    const { dialog } = await openDetail();

    expect(within(dialog).getByText("Batch #5")).toBeInTheDocument();
    const header = within(dialog).getByText(/5 Jan 2026/);
    expect(header).toHaveTextContent("Sharma Goat Farm");
    expect(header).toHaveTextContent("50 head");
    expect(header).toHaveTextContent("₹1,50,000");
  });

  it("dismisses the batch detail dialog without changing the list", async () => {
    const { user } = await openDetail();

    await user.keyboard("{Escape}");

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.getByText("#5")).toBeInTheDocument();
  });

  // INTEGRATION — pins the StaleDataNotice contract end-to-end: a batch that
  // loaded and then fails its background refetch must keep showing the cached
  // content WITH a visible stale-data banner, never silently.
  it("warns with a banner when a reopened batch's refresh fails over cached data", async () => {
    const { user } = await openDetail();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    server.use(
      http.get("/api/purchases/5", () =>
        HttpResponse.json({ detail: "refresh failed" }, { status: 500 }),
      ),
    );
    const row = screen.getByText("#5").closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "View" }));
    const dialog = await screen.findByRole("dialog");

    expect(await within(dialog).findByRole("status")).toHaveTextContent(
      "Could not refresh — showing the last loaded data.",
    );
    // The retained batch content stays visible beneath the notice.
    expect(within(dialog).getByText("Batch #5")).toBeInTheDocument();
    // A working retry clears the notice.
    server.use(
      http.get("/api/purchases/5", () =>
        HttpResponse.json({
          batch: BATCH_1,
          animals: [ANIMAL_STUB],
          tasks: [TASK_PENDING, TASK_DONE],
          animals_total: 1,
          animals_limit: 100,
          animals_offset: 0,
        }),
      ),
    );
    await user.click(within(dialog).getByRole("button", { name: "Retry" }));
    await waitFor(() =>
      expect(within(dialog).queryByRole("status")).not.toBeInTheDocument(),
    );
  });

  it("lists created animals with links to their pages", async () => {
    const { dialog } = await openDetail();

    const link = within(dialog).getByRole("link", { name: "B5-001" });
    // duties-06 (UI-030): the profile's back link reopens this batch.
    expect(link).toHaveAttribute("href", "/animals/11?returnTo=%2Fpurchases%3Fbatch%3D5");
    const row = link.closest("tr") as HTMLElement;
    expect(within(row).getByText("Quarantine")).toBeInTheDocument();
    // The status cell resolves through the shared enum labels, not the raw code.
    expect(within(row).getByText("Active")).toBeInTheDocument();
  });

  it("shows only PENDING tasks as open quarantine tasks", async () => {
    const { dialog } = await openDetail();

    expect(within(dialog).getByText("Open quarantine tasks (1)")).toBeInTheDocument();
    expect(within(dialog).getByText("Deworm batch")).toBeInTheDocument();
    expect(within(dialog).getByText("8 Jan 2026")).toBeInTheDocument();
    // The status chip resolves through the taskStatus label family — the raw
    // wire code used to render verbatim (2026-10-01 audit, 06-1).
    expect(within(dialog).queryByText("PENDING")).not.toBeInTheDocument();
    expect(within(dialog).getByText("Pending")).toBeInTheDocument();
    // The DONE task is filtered out.
    expect(within(dialog).queryByText("PPR vaccine")).not.toBeInTheDocument();
  });

  it("shows empty-state copy when the batch has no animals or open tasks", async () => {
    server.use(
      http.get("/api/purchases/5", () =>
        HttpResponse.json({
          batch: BATCH_1,
          animals: [],
          tasks: [TASK_DONE],
          animals_total: 0,
          animals_limit: 100,
          animals_offset: 0,
        }),
      ),
    );
    const { dialog } = await openDetail();

    expect(within(dialog).getByText("Animals created (0)")).toBeInTheDocument();
    expect(within(dialog).getByText("No animal stubs for this batch.")).toBeInTheDocument();
    expect(within(dialog).getByText("Open quarantine tasks (0)")).toBeInTheDocument();
    expect(within(dialog).getByText("No open quarantine tasks.")).toBeInTheDocument();
  });

  it("shows the error detail when the detail GET fails", async () => {
    server.use(
      http.get("/api/purchases/5", () =>
        HttpResponse.json({ detail: "batch missing" }, { status: 404 }),
      ),
    );
    const user = userEvent.setup();
    await renderLoaded();
    const row = screen.getByText("#5").closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "View" }));

    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("batch missing")).toBeInTheDocument();
  });
});
