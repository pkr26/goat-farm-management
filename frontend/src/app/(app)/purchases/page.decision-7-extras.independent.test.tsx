/**
 * decision-7-extras, independent verification (round 1): the batch form's
 * "What are they for?" choice.
 *
 * - Choosing "Breeding bucks to keep" for males and then switching the batch
 *   to females hides the choice and sends no purpose: a female batch is never
 *   posted as breeding bucks (the server would refuse it), and the review does
 *   not claim it.
 * - The choice reads in Telugu.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import PurchasesPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/purchases",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const CREATED = {
  id: 61,
  date: "2026-11-20",
  supplier: null,
  origin_market: null,
  transport_hours: null,
  seller_health_history: null,
  count: 1,
  sex: "F",
  avg_age_months: null,
  avg_weight_kg: null,
  total_price: null,
  purpose: "FATTENING",
  notes: null,
  created_at: "2026-11-20T04:00:00",
  created_by_id: 1,
  animals_created: 1,
  open_tasks: 11,
};

let postBodies: Record<string, unknown>[];

beforeEach(() => {
  postBodies = [];
  server.use(
    http.get("/api/purchases", () =>
      HttpResponse.json({ batches: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.post("/api/purchases/new", async ({ request }) => {
      postBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(CREATED, { status: 201 });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function chooseSex(
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
  name: string,
) {
  await user.click(within(dialog).getByRole("combobox"));
  await user.click(await screen.findByRole("option", { name }));
}

describe("decision-7-extras (independent): the purpose of a batch", () => {
  it("drops a breeding-buck choice when the batch is switched to females", async () => {
    const user = userEvent.setup();
    renderWithProviders(<PurchasesPage />);
    await user.click(await screen.findByRole("button", { name: "New batch" }));
    const dialog = await screen.findByRole("dialog");

    await chooseSex(user, dialog, "Male");
    await user.click(within(dialog).getByRole("radio", { name: "Breeding bucks to keep" }));
    expect(within(dialog).getByRole("radio", { name: "Breeding bucks to keep" })).toBeChecked();

    await chooseSex(user, dialog, "Female");
    expect(within(dialog).queryByRole("radiogroup")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));
    await within(dialog).findByText("Review purchase consequences");
    expect(within(dialog).queryByTestId("purchase-review-purpose")).toBeNull();
    expect(within(dialog).queryByText("Bought as breeding bucks")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Confirm and create" }));

    await waitFor(() => expect(postBodies).toHaveLength(1));
    expect(postBodies[0].sex).toBe("F");
    expect(postBodies[0]).not.toHaveProperty("purpose");
  });

  it("asks the question in Telugu, fattening preselected", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <PurchasesPage />
      </LanguageProvider>,
    );
    await user.click(
      await screen.findByRole("button", { name: translate("te", "purchases.page.newBatch") }),
    );
    const dialog = await screen.findByRole("dialog");
    await chooseSex(user, dialog, enumLabel("sex", "M", "te"));
    const group = within(dialog).getByRole("radiogroup", {
      name: translate("te", "purchases.dialog.purpose"),
    });
    expect(
      within(group).getByRole("radio", { name: translate("te", "purchases.dialog.purposeFattening") }),
    ).toBeChecked();
    expect(
      within(group).getByRole("radio", { name: translate("te", "purchases.dialog.purposeSire") }),
    ).not.toBeChecked();
    expect(within(dialog).queryByText("What are they for?")).toBeNull();
  });
});
