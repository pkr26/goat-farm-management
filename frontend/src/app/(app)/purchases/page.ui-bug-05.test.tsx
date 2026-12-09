/**
 * ui-bug-05: the new-batch form takes the goats' real ear tags, one per line
 * beside the arrival weights, or leaves them blank to have the batch number
 * them B<batch>-01, B<batch>-02 …. The checkbox no longer promises the old
 * 'auto tags B<batch>-001' (the server tagged B<batch>-<12 hex>-0001).
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { toast } from "@/lib/toast";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { scoped } from "@/test/toast-scope";

import PurchasesPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/purchases",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const BATCH = {
  id: 12,
  date: "2026-01-05",
  supplier: "Bodhan shandy",
  origin_market: null,
  transport_hours: null,
  seller_health_history: null,
  count: 3,
  sex: "F",
  avg_age_months: null,
  avg_weight_kg: null,
  total_price: null,
  notes: null,
  created_at: "2026-01-05T05:30:00Z",
  created_by_id: 1,
  animals_created: 3,
  open_tasks: 11,
};

let postCalls = 0;
let postBody: Record<string, unknown> | null = null;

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

beforeEach(() => {
  vi.mocked(toast.error).mockClear();
  postCalls = 0;
  postBody = null;
  server.use(
    http.get("/api/purchases", () =>
      HttpResponse.json({ batches: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.post("/api/purchases/new", async ({ request }) => {
      postCalls += 1;
      postBody = (await request.json()) as Record<string, unknown>;
      return HttpResponse.json(BATCH, { status: 201 });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function openDialog() {
  const user = userEvent.setup();
  renderWithProviders(<PurchasesPage />);
  await user.click(await screen.findByRole("button", { name: "New batch" }));
  const dialog = await screen.findByRole("dialog");
  return { user, dialog };
}

function setCount(dialog: HTMLElement, value: string) {
  fireEvent.change(within(dialog).getByLabelText(/Count/), { target: { value } });
}

function setEarTags(dialog: HTMLElement, value: string) {
  fireEvent.change(within(dialog).getByLabelText("Ear tags (optional, one per line)"), {
    target: { value },
  });
}

async function review(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement) {
  await user.click(within(dialog).getByRole("button", { name: "Review batch" }));
}

describe("new purchase batch: ear tags (ui-bug-05)", () => {
  it("offers an ear-tags box beside the weights, saying how blank tags are numbered", async () => {
    const { dialog } = await openDialog();
    const earTags = within(dialog).getByTestId("purchase-ear-tags");
    expect(earTags).toBe(within(dialog).getByLabelText("Ear tags (optional, one per line)"));
    expect(earTags).toHaveAccessibleDescription(
      "Leave blank to number them B<batch no.>-01, B<batch no.>-02 ... Write them in the same " +
        "order as the weights: the first weight is the goat with the first tag.",
    );
    // The weights and the tags sit side by side in one row.
    expect(earTags.closest(".grid")).toBe(
      within(dialog).getByLabelText(/Individual arrival weights/).closest(".grid"),
    );
    // The checkbox no longer promises the old B<batch>-001 tags.
    expect(within(dialog).getByText("Create animal stubs in QUARANTINE")).toBeInTheDocument();
    expect(dialog.textContent).not.toContain("auto tags");
    expect(dialog.textContent).not.toContain("-001");
  });

  it("POSTs the trimmed tags, one per goat, with the weights in the same order", async () => {
    const { user, dialog } = await openDialog();
    setCount(dialog, "3");
    setEarTags(dialog, "  OSM-101 \n\nOSM-102\nPashu 4412\n");
    fireEvent.change(within(dialog).getByLabelText(/Individual arrival weights/), {
      target: { value: "21\n22.5\n23" },
    });
    await review(user, dialog);
    expect(await within(dialog).findByText("Review purchase consequences")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Confirm and create" }));

    await waitFor(() => expect(postCalls).toBe(1));
    expect(postBody).toMatchObject({
      count: 3,
      ear_tags: ["OSM-101", "OSM-102", "Pashu 4412"],
      individual_weights_kg: [21, 22.5, 23],
    });
  });

  it("POSTs null tags when the box is left blank", async () => {
    const { user, dialog } = await openDialog();
    setEarTags(dialog, " \n \n");
    await review(user, dialog);
    expect(await within(dialog).findByText("Review purchase consequences")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Confirm and create" }));
    await waitFor(() => expect(postCalls).toBe(1));
    expect(postBody).toMatchObject({ ear_tags: null });
  });

  it("refuses a tag count that does not match the goats before the review", async () => {
    const { user, dialog } = await openDialog();
    setCount(dialog, "3");
    setEarTags(dialog, "OSM-101\nOSM-102");
    await review(user, dialog);

    const message = "Enter exactly 3 ear tags, one per goat — 2 given";
    expect(await within(dialog).findByText(message)).toBeInTheDocument();
    expect(within(dialog).getByTestId("purchase-ear-tags")).toHaveAccessibleDescription(message);
    expect(within(dialog).getByTestId("purchase-ear-tags")).toHaveAttribute("aria-invalid", "true");
    expect(postCalls).toBe(0);
  });

  it("refuses a tag entered twice, letter case aside, naming it", async () => {
    const { user, dialog } = await openDialog();
    setCount(dialog, "3");
    setEarTags(dialog, "OSM-7\nOSM-8\nosm-7");
    await review(user, dialog);
    expect(
      await within(dialog).findByText("Ear tag osm-7 is entered twice. Each goat needs its own tag."),
    ).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("refuses a typed tag in the batches' own B12-01 shape", async () => {
    const { user, dialog } = await openDialog();
    setCount(dialog, "2");
    setEarTags(dialog, "OSM-1\nb4-07");
    await review(user, dialog);
    expect(
      await within(dialog).findByText("Tags like B12-01 are reserved for purchase batches."),
    ).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("refuses a tag longer than the server's 50 characters, naming its line", async () => {
    const { user, dialog } = await openDialog();
    setCount(dialog, "2");
    setEarTags(dialog, `OSM-1\n${"T".repeat(51)}`);
    await review(user, dialog);
    expect(
      await within(dialog).findByText("Line 2: an ear tag can have at most 50 characters"),
    ).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });

  it("keeps the tags inert without animal stubs, and sends none", async () => {
    // animals-fu-02 re-baseline: the disabled box's tags were refused with
    // "Ear tags need animal stubs to be written to", an error under a box the
    // user could not edit. Without stubs the box is neither checked nor sent.
    const { user, dialog } = await openDialog();
    setEarTags(dialog, "OSM-1");
    await user.click(within(dialog).getByRole("checkbox"));
    expect(within(dialog).getByTestId("purchase-ear-tags")).toBeDisabled();
    await review(user, dialog);
    expect(await within(dialog).findByText("Review purchase consequences")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Confirm and create" }));
    await waitFor(() => expect(postCalls).toBe(1));
    expect(postBody).toMatchObject({ create_animals: false, ear_tags: null });
  });

  it("shows the server's refusal of a tag already on the farm, naming it", async () => {
    server.use(
      http.post("/api/purchases/new", () =>
        HttpResponse.json(
          { detail: "Ear tag 'TG-55' already exists on this farm", code: "VALIDATION_ERROR" },
          { status: 422 },
        ),
      ),
    );
    const { user, dialog } = await openDialog();
    setEarTags(dialog, "TG-55");
    await review(user, dialog);
    expect(await within(dialog).findByText("Review purchase consequences")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Confirm and create" }));
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "Ear tag TG-55 is already on a goat of this farm. Check the tag.",
        scoped("purchases:create"),
      ),
    );
  });

  it("speaks Telugu: the box, its numbering help and the count refusal", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <PurchasesPage />
      </LanguageProvider>,
    );
    await user.click(await screen.findByRole("button", { name: "కొత్త బ్యాచ్" }));
    const dialog = await screen.findByRole("dialog", { name: "కొత్త కొనుగోలు బ్యాచ్" });
    const earTags = within(dialog).getByLabelText(translate("te", "purchases.earTags.label"));
    expect(earTags).toBe(within(dialog).getByTestId("purchase-ear-tags"));
    expect(earTags).toHaveAccessibleDescription(
      "ఖాళీగా వదిలితే యాప్ B<బ్యాచ్ నం.>-01, B<బ్యాచ్ నం.>-02 ... అని సంఖ్యలు ఇస్తుంది " +
        translate("te", "purchases.earTags.pairing"),
    );
    expect(within(dialog).getByText("క్వారంటైన్‌లో మేక స్టబ్‌లను సృష్టించండి")).toBeInTheDocument();

    fireEvent.change(earTags, { target: { value: "OSM-1\nOSM-2" } });
    await user.click(within(dialog).getByRole("button", { name: translate("te", "purchases.form.review") }));
    // animals-fu-02 re-baseline: a batch of one goat reads the singular
    // (it said 'సరిగ్గా 1 చెవి ట్యాగ్‌లు ఇవ్వండి (ఒక్కో మేకకు ఒకటి) — 2 ఇచ్చారు').
    expect(
      await within(dialog).findByText("సరిగ్గా 1 చెవి ట్యాగ్ రాయండి, ఒక్కో మేకకు ఒకటి."),
    ).toBeInTheDocument();
    expect(postCalls).toBe(0);
  });
});
