/**
 * decision-7-extras (UI decision 7): a batch of males says what it is for.
 *
 * - Male: a radio group 'What are they for?' with 'Fattening for sale'
 *   preselected (the server's own default) and 'Breeding bucks to keep'.
 *   Breeding bucks are created kept for breeding: never suggested for sale.
 * - Female: no such choice, and nothing is sent.
 * - The batch detail says 'Bought as breeding bucks' for such a batch.
 * - A server refusal of a female batch bought as bucks reads in the worker's
 *   language.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate, type TFn } from "@/lib/i18n";
import { mapServerError } from "@/lib/server-error-phrases";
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

const BATCH_ID = 44;
const SIRE_BATCH = {
  id: BATCH_ID,
  date: "2026-11-20",
  supplier: "Osmanabad breeder",
  origin_market: null,
  transport_hours: null,
  seller_health_history: null,
  count: 2,
  sex: "M",
  avg_age_months: 7,
  avg_weight_kg: 22,
  total_price: 40000,
  purpose: "BREEDING_SIRE",
  notes: null,
  created_at: "2026-11-20T04:00:00",
  created_by_id: 1,
  animals_created: 2,
  open_tasks: 0,
};

let postBodies: Record<string, unknown>[];

beforeEach(() => {
  postBodies = [];
  server.use(
    http.get("/api/purchases", () =>
      HttpResponse.json({ batches: [SIRE_BATCH], total: 1, limit: 50, offset: 0 }),
    ),
    http.get(`/api/purchases/${BATCH_ID}`, () =>
      HttpResponse.json({
        batch: SIRE_BATCH,
        animals: [],
        tasks: [],
        animals_total: 0,
        animals_limit: 100,
        animals_offset: 0,
      }),
    ),
    http.post("/api/purchases/new", async ({ request }) => {
      postBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(SIRE_BATCH, { status: 201 });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function openForm() {
  const user = userEvent.setup();
  renderWithProviders(<PurchasesPage />);
  await user.click(await screen.findByRole("button", { name: "New batch" }));
  const dialog = await screen.findByRole("dialog");
  return { user, dialog };
}

async function chooseMale(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement) {
  await user.click(within(dialog).getByRole("combobox"));
  await user.click(await screen.findByRole("option", { name: "Male" }));
}

async function create(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement) {
  await user.click(within(dialog).getByRole("button", { name: "Review batch" }));
  await within(dialog).findByText("Review purchase consequences");
  await user.click(within(dialog).getByRole("button", { name: "Confirm and create" }));
  await waitFor(() => expect(postBodies).toHaveLength(1));
}

describe("decision-7-extras: what a batch of males is for", () => {
  it("shows the purpose only for a batch of males, Fattening preselected", async () => {
    const { user, dialog } = await openForm();
    expect(within(dialog).queryByRole("radiogroup", { name: "What are they for?" })).toBeNull();
    expect(within(dialog).queryByTestId("purchase-purpose-BREEDING_SIRE")).toBeNull();

    await chooseMale(user, dialog);
    const group = within(dialog).getByRole("radiogroup", { name: "What are they for?" });
    const fattening = within(group).getByRole("radio", { name: "Fattening for sale" });
    const sires = within(group).getByRole("radio", { name: "Breeding bucks to keep" });
    expect(fattening).toBeChecked();
    expect(sires).not.toBeChecked();
  });

  it("sends BREEDING_SIRE when breeding bucks are chosen, and the review says so", async () => {
    const { user, dialog } = await openForm();
    await chooseMale(user, dialog);
    await user.click(within(dialog).getByRole("radio", { name: "Breeding bucks to keep" }));
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));
    expect(await within(dialog).findByTestId("purchase-review-purpose")).toHaveTextContent(
      "Bought as breeding bucks",
    );
    await user.click(within(dialog).getByRole("button", { name: "Confirm and create" }));
    await waitFor(() => expect(postBodies).toHaveLength(1));
    expect(postBodies[0]).toMatchObject({ sex: "M", purpose: "BREEDING_SIRE" });
  });

  it("sends FATTENING for a batch of males left on the default", async () => {
    const { user, dialog } = await openForm();
    await chooseMale(user, dialog);
    await create(user, dialog);
    expect(postBodies[0]).toMatchObject({ sex: "M", purpose: "FATTENING" });
  });

  it("sends no purpose for a batch of females", async () => {
    const { user, dialog } = await openForm();
    await create(user, dialog);
    expect(postBodies[0].sex).toBe("F");
    expect("purpose" in postBodies[0]).toBe(false);
  });

  it("says 'Bought as breeding bucks' on such a batch's detail, in English and Telugu", async () => {
    const user = userEvent.setup();
    const { unmount } = renderWithProviders(
      <LanguageProvider>
        <PurchasesPage />
      </LanguageProvider>,
    );
    let row = (await screen.findByText(`#${BATCH_ID}`)).closest("tr") as HTMLElement;
    await user.click(within(row).getAllByRole("button")[0]);
    let dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByTestId("batch-purpose-sire")).toHaveTextContent(
      "Bought as breeding bucks",
    );
    unmount();

    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <PurchasesPage />
      </LanguageProvider>,
    );
    row = (await screen.findByText(`#${BATCH_ID}`)).closest("tr") as HTMLElement;
    await user.click(within(row).getAllByRole("button")[0]);
    dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByTestId("batch-purpose-sire")).toHaveTextContent(
      translate("te", "purchases.detail.purposeSire"),
    );
  });
});

describe("decision-7-extras: the kept-for-breeding refusals read in the worker's language", () => {
  const t =
    (language: "en" | "te"): TFn =>
    (key, vars) =>
      translate(language, key, vars);

  it("maps the female-batch refusal, bare or folded into the validation sentence", () => {
    const folded =
      "The server rejected these values (Value error, Only a batch of males can be bought as breeding bucks.). Check the entered data and try again.";
    for (const detail of [folded, "Only a batch of males can be bought as breeding bucks."]) {
      expect(mapServerError(t("te"), detail, 422, "VALIDATION_ERROR")).toBe(
        translate("te", "serverErrors.sirePurposeMale"),
      );
      expect(mapServerError(t("en"), detail, 422, "VALIDATION_ERROR")).toBe(
        "Only a batch of males can be bought as breeding bucks.",
      );
    }
  });

  it("maps the kept-female refusal", () => {
    expect(
      mapServerError(t("te"), "Only a male can be kept for breeding.", 422, "VALIDATION_ERROR"),
    ).toBe(translate("te", "serverErrors.retainAsSireMale"));
  });
});
