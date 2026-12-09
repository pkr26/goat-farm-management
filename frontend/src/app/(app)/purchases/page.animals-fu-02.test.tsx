/**
 * animals-fu-02: the new-batch form's ear tags.
 *
 * - One goat: the count refusal says "1 ear tag", not "1 ear tags".
 * - Unticking the animal stubs leaves the tags and weights boxes inert: no
 *   error sits under a box the user cannot edit, and neither is sent.
 * - A line pasted from a spreadsheet with a tab (tag<TAB>weight) or another
 *   hidden control character is refused on its line, before any request.
 * - The server's lost-race 409s read in the worker's language.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { toast } from "@/lib/toast";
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
  id: 31,
  date: "2026-12-01",
  supplier: null,
  origin_market: null,
  transport_hours: null,
  seller_health_history: null,
  count: 2,
  sex: "F",
  avg_age_months: null,
  avg_weight_kg: null,
  total_price: null,
  notes: null,
  created_at: "2026-12-01T05:30:00Z",
  created_by_id: 1,
  animals_created: 0,
  open_tasks: 0,
};

let bodies: Record<string, unknown>[];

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
  vi.mocked(toast.success).mockClear();
  bodies = [];
  server.use(
    http.get("/api/purchases", () =>
      HttpResponse.json({ batches: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.post("/api/purchases/new", async ({ request }) => {
      bodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(BATCH, { status: 201 });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

type User = ReturnType<typeof userEvent.setup>;

const EAR_TAGS = "Ear tags (optional, one per line)";

async function renderAndOpen() {
  const user = userEvent.setup();
  renderWithProviders(<PurchasesPage />);
  await user.click(await screen.findByRole("button", { name: "New batch" }));
  const dialog = await screen.findByRole("dialog");
  return { user, dialog };
}

async function renderAndOpenTe() {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <PurchasesPage />
    </LanguageProvider>,
  );
  await user.click(await screen.findByRole("button", { name: "కొత్త బ్యాచ్" }));
  const dialog = await screen.findByRole("dialog", { name: "కొత్త కొనుగోలు బ్యాచ్" });
  return { user, dialog };
}

function fill(dialog: HTMLElement, label: RegExp | string, value: string) {
  fireEvent.change(within(dialog).getByLabelText(label), { target: { value } });
}

async function review(user: User, dialog: HTMLElement, label = "Review batch") {
  await user.click(within(dialog).getByRole("button", { name: label }));
}

async function reviewAndConfirm(user: User, dialog: HTMLElement) {
  await review(user, dialog);
  await within(dialog).findByText("Review purchase consequences");
  await user.click(within(dialog).getByRole("button", { name: "Confirm and create" }));
}

describe("one goat's count refusal (animals-fu-02)", () => {
  it("says '1 ear tag' for a batch of one goat given two tags", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, EAR_TAGS, "OSM-1\nOSM-2");
    await review(user, dialog);
    const message = "Enter exactly 1 ear tag, one per goat.";
    expect(await within(dialog).findByText(message)).toBeInTheDocument();
    expect(within(dialog).getByTestId("purchase-ear-tags")).toHaveAccessibleDescription(message);
    expect(dialog.textContent).not.toContain("1 ear tags");
    expect(bodies).toHaveLength(0);
  });

  it("says it in Telugu", async () => {
    const { user, dialog } = await renderAndOpenTe();
    fill(dialog, translate("te", "purchases.earTags.label"), "OSM-1\nOSM-2");
    await review(user, dialog, translate("te", "purchases.form.review"));
    expect(
      await within(dialog).findByText("సరిగ్గా 1 చెవి ట్యాగ్ రాయండి, ఒక్కో మేకకు ఒకటి."),
    ).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
  });

  it("keeps the plural sentence for more goats", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "2");
    fill(dialog, EAR_TAGS, "OSM-1");
    await review(user, dialog);
    expect(
      await within(dialog).findByText("Enter exactly 2 ear tags, one per goat — 1 given"),
    ).toBeInTheDocument();
  });
});

describe("unticked animal stubs (animals-fu-02)", () => {
  it("saves a stub-less batch with no tags or weights sent, and no error under the inert boxes", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "2");
    fill(dialog, EAR_TAGS, "OSM-1\nOSM-2\nOSM-3");
    fill(dialog, /Individual arrival weights/, "20\n21\nnot a weight");
    await user.click(within(dialog).getByRole("checkbox"));
    expect(within(dialog).getByTestId("purchase-ear-tags")).toBeDisabled();
    expect(within(dialog).getByLabelText(/Individual arrival weights/)).toBeDisabled();

    await reviewAndConfirm(user, dialog);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({
      count: 2,
      create_animals: false,
      ear_tags: null,
      individual_weights_kg: null,
    });
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
  });

  it("drops a refusal already under the boxes as soon as the stubs are unticked", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "2");
    fill(dialog, EAR_TAGS, "OSM-1");
    fill(dialog, /Individual arrival weights/, "20");
    await review(user, dialog);
    const tagsRefusal = "Enter exactly 2 ear tags, one per goat — 1 given";
    expect(await within(dialog).findByText(tagsRefusal)).toBeInTheDocument();

    await user.click(within(dialog).getByRole("checkbox"));
    expect(within(dialog).queryByText(tagsRefusal)).not.toBeInTheDocument();
    expect(within(dialog).getByTestId("purchase-ear-tags")).not.toHaveAttribute("aria-invalid");
    expect(within(dialog).queryAllByRole("alert").map((el) => el.textContent)).not.toContainEqual(
      expect.stringMatching(/weight/i),
    );
    await reviewAndConfirm(user, dialog);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ ear_tags: null, individual_weights_kg: null });
  });

  it("checks the boxes again once the stubs are ticked back", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, EAR_TAGS, "OSM-1\nOSM-2");
    const stubs = within(dialog).getByRole("checkbox");
    await user.click(stubs);
    await user.click(stubs);
    await review(user, dialog);
    expect(
      await within(dialog).findByText("Enter exactly 1 ear tag, one per goat."),
    ).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
  });
});

describe("hidden characters in a pasted ear tag (animals-fu-02)", () => {
  it("refuses a tag pasted with its weight after a tab, on its line, before any request", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, EAR_TAGS, "OSM-1\t21.5");
    await review(user, dialog);
    const message = "Line 1: remove the tab or other hidden character.";
    expect(await within(dialog).findByText(message)).toBeInTheDocument();
    expect(within(dialog).getByTestId("purchase-ear-tags")).toHaveAccessibleDescription(message);
    expect(within(dialog).queryByText("Review purchase consequences")).not.toBeInTheDocument();
    expect(bodies).toHaveLength(0);
  });

  it.each([
    ["a C0 control", "OSM-2\u0001"],
    ["DEL", "OSM-\u007f2"],
    ["a C1 control", "OSM\u00852"],
  ])("names the line of %s, ahead of a count that does not match", async (_label, bad) => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "3");
    fill(dialog, EAR_TAGS, `OSM-1\n${bad}`);
    await review(user, dialog);
    expect(
      await within(dialog).findByText("Line 2: remove the tab or other hidden character."),
    ).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
  });

  it("still takes a tag whose tab or line end only trails it (trimmed away)", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "2");
    fill(dialog, EAR_TAGS, "OSM-1\t\r\n\tOSM-2 \r\n");
    await reviewAndConfirm(user, dialog);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ ear_tags: ["OSM-1", "OSM-2"] });
  });

  it("says it in Telugu", async () => {
    const { user, dialog } = await renderAndOpenTe();
    fill(dialog, translate("te", "purchases.earTags.label"), "OSM-1\t21.5");
    await review(user, dialog, translate("te", "purchases.form.review"));
    expect(
      await within(dialog).findByText("1వ లైన్: ట్యాబ్ లేదా కనిపించని అక్షరాన్ని తీసేయండి."),
    ).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
  });
});

describe("a lost ear-tag race (animals-fu-02)", () => {
  it.each([
    [
      "One of these ear tags was just used on this farm — please retry.",
      "Another save took this ear tag at the same moment; check the tags and save again.",
      "OSM-1",
    ],
    [
      "A generated animal tag already exists on this farm — please retry.",
      "Another save took these batch tags at the same moment; save again.",
      "",
    ],
  ])("reads the server's %j as a sentence the buyer can act on", async (detail, shown, tags) => {
    server.use(
      http.post("/api/purchases/new", () =>
        HttpResponse.json({ detail, code: "LIFECYCLE_CONFLICT" }, { status: 409 }),
      ),
    );
    const { user, dialog } = await renderAndOpen();
    fill(dialog, EAR_TAGS, tags);
    await reviewAndConfirm(user, dialog);
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(shown, scoped("purchases:create")),
    );
    // The review stays open, so Confirm can be pressed again.
    expect(within(dialog).getByText("Review purchase consequences")).toBeInTheDocument();
  });
});
