/**
 * animals-fu-02, independent tester (round 1): the new-batch form's ear tags.
 *
 * Aimed at what the implementer's file leaves out:
 * - the control-character class at its exact edges (NUL, U+001F, DEL,
 *   U+009F refused; '~', U+00A0, a space and Telugu letters taken), a
 *   two-column spreadsheet paste, and a hidden character on a later line;
 * - a refusal under the inert boxes never blocks a stub-less save, even with
 *   a pasted tab, and ticking the stubs back checks the paste again;
 * - one goat: exactly one tag saves, three tags read the singular, two goats
 *   given three read the plural with the number given;
 * - the server's own count sentence for one goat ("1 ear tags") and both
 *   lost-race 409s, as the toast shows them in English and Telugu.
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
  id: 41,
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

const EAR_TAG_RACE = "One of these ear tags was just used on this farm — please retry.";
const GENERATED_TAG_RACE = "A generated animal tag already exists on this farm — please retry.";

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
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-09T06:00:00Z"));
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
  vi.useRealTimers();
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

type User = ReturnType<typeof userEvent.setup>;

const EAR_TAGS = "Ear tags (optional, one per line)";
const WEIGHTS = /Individual arrival weights/;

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

async function reviewAndConfirmTe(user: User, dialog: HTMLElement) {
  await review(user, dialog, translate("te", "purchases.form.review"));
  await within(dialog).findByText(translate("te", "purchases.review.title"));
  await user.click(
    within(dialog).getByRole("button", { name: translate("te", "purchases.review.confirm") }),
  );
}

/** The line message, and that nothing reached the review or the server. */
async function expectLineRefused(dialog: HTMLElement, line: number) {
  const message = `Line ${line}: remove the tab or other hidden character.`;
  expect(await within(dialog).findByText(message)).toBeInTheDocument();
  expect(within(dialog).getByTestId("purchase-ear-tags")).toHaveAttribute("aria-invalid", "true");
  expect(within(dialog).queryByText("Review purchase consequences")).not.toBeInTheDocument();
  expect(bodies).toHaveLength(0);
}

describe("the hidden-character class at its edges (animals-fu-02 independent)", () => {
  it.each([
    ["NUL", "OSM\u00001"],
    ["U+001F, the last C0", "OSM\u001f1"],
    ["DEL", "OSM\u007f1"],
    ["U+0080, the first C1", "OSM\u00801"],
    ["U+009F, the last C1", "OSM\u009f1"],
    ["a vertical tab inside a tag", "OSM\u000b1"],
  ])("refuses %s on its line", async (_label, bad) => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "2");
    fill(dialog, EAR_TAGS, `OK-1\n${bad}`);
    await review(user, dialog);
    await expectLineRefused(dialog, 2);
  });

  it("takes the characters just outside the class, and spaces and Telugu letters inside a tag", async () => {
    const { user, dialog } = await renderAndOpen();
    const tags = ["OSM~1", "OSM 2", "OSM 3", "మేక-4"];
    fill(dialog, /Count/, String(tags.length));
    fill(dialog, EAR_TAGS, tags.join("\n"));
    await reviewAndConfirm(user, dialog);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ ear_tags: tags, create_animals: true });
  });

  it("splits on a lone carriage return (the textarea makes it a line end) rather than refusing it", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "3");
    fill(dialog, EAR_TAGS, "OK-1\nOSM-1\rOSM-2\r\n");
    await reviewAndConfirm(user, dialog);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ ear_tags: ["OK-1", "OSM-1", "OSM-2"] });
  });

  it("refuses a two-column spreadsheet paste on its first line, the weights box untouched", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "3");
    fill(dialog, EAR_TAGS, "OSM-1\t21.5\nOSM-2\t22\nOSM-3\t19.75");
    await review(user, dialog);
    await expectLineRefused(dialog, 1);
    // Only the tags box carries the refusal.
    expect(within(dialog).getByLabelText(WEIGHTS)).not.toHaveAttribute("aria-invalid");
  });

  it("names only the first bad line when several carry a tab", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "4");
    fill(dialog, EAR_TAGS, "OSM-1\nOSM-2\nOSM-3\t20\nOSM-4\t21");
    await review(user, dialog);
    await expectLineRefused(dialog, 3);
    expect(within(dialog).queryByText(/^Line 4:/)).not.toBeInTheDocument();
  });

  it("lets the buyer fix the paste and then saves the tags as typed", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "2");
    fill(dialog, EAR_TAGS, "OSM-1\t21.5\nOSM-2\t22");
    await review(user, dialog);
    await expectLineRefused(dialog, 1);

    fill(dialog, EAR_TAGS, "OSM-1\nOSM-2");
    fill(dialog, WEIGHTS, "21.5\n22");
    await reviewAndConfirm(user, dialog);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({
      ear_tags: ["OSM-1", "OSM-2"],
      individual_weights_kg: [21.5, 22],
    });
  });

  it("says the second line in Telugu", async () => {
    const { user, dialog } = await renderAndOpenTe();
    fill(dialog, translate("te", "purchases.form.count"), "2");
    fill(dialog, translate("te", "purchases.earTags.label"), "OSM-1\nOSM-2\u0085");
    await review(user, dialog, translate("te", "purchases.form.review"));
    expect(
      await within(dialog).findByText("2వ లైన్: ట్యాబ్ లేదా కనిపించని అక్షరాన్ని తీసేయండి."),
    ).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
  });
});

describe("unticked stubs never check or send the inert boxes (animals-fu-02 independent)", () => {
  it("saves with a pasted tab and impossible weights still in the disabled boxes", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "2");
    fill(dialog, EAR_TAGS, "OSM-1\t21.5\nB7-01\nosm-1");
    fill(dialog, WEIGHTS, "0\n9999");
    await user.click(within(dialog).getByRole("checkbox"));
    await review(user, dialog);
    expect(await within(dialog).findByText("Review purchase consequences")).toBeInTheDocument();
    expect(within(dialog).queryByText(/remove the tab/)).not.toBeInTheDocument();
    // The review says no goats are written.
    expect(within(dialog).getByText("None")).toBeInTheDocument();
    expect(within(dialog).queryByTestId("purchase-review-release-pen")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Confirm and create" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({
      count: 2,
      create_animals: false,
      ear_tags: null,
      individual_weights_kg: null,
    });
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
  });

  it("drops a line refusal on untick, and raises it again once the stubs are ticked back", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, EAR_TAGS, "OSM-1\t21.5");
    await review(user, dialog);
    await expectLineRefused(dialog, 1);

    const stubs = within(dialog).getByRole("checkbox");
    await user.click(stubs);
    expect(within(dialog).queryByText(/remove the tab/)).not.toBeInTheDocument();
    await user.click(stubs);
    expect(within(dialog).getByTestId("purchase-ear-tags")).not.toBeDisabled();
    await review(user, dialog);
    await expectLineRefused(dialog, 1);
  });

  it("sends a stub-less batch from the Telugu form with no tags or weights", async () => {
    const { user, dialog } = await renderAndOpenTe();
    fill(dialog, translate("te", "purchases.form.count"), "3");
    fill(dialog, translate("te", "purchases.earTags.label"), "OSM-1");
    fill(dialog, translate("te", "purchases.form.weights"), "20");
    await user.click(within(dialog).getByRole("checkbox"));
    await reviewAndConfirmTe(user, dialog);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({
      count: 3,
      create_animals: false,
      ear_tags: null,
      individual_weights_kg: null,
    });
  });
});

describe("one goat's tag count (animals-fu-02 independent)", () => {
  it("saves one goat with exactly one tag", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, EAR_TAGS, "  OSM-77  ");
    await reviewAndConfirm(user, dialog);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ count: 1, ear_tags: ["OSM-77"] });
  });

  it("reads the singular for one goat given three tags", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, EAR_TAGS, "OSM-1\nOSM-2\nOSM-3");
    await review(user, dialog);
    expect(
      await within(dialog).findByText("Enter exactly 1 ear tag, one per goat."),
    ).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
  });

  it("keeps the plural, with the number given, for two goats given three tags", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "2");
    fill(dialog, EAR_TAGS, "OSM-1\nOSM-2\nOSM-3");
    await review(user, dialog);
    expect(
      await within(dialog).findByText("Enter exactly 2 ear tags, one per goat — 3 given"),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText("Enter exactly 1 ear tag, one per goat.")).toBeNull();
  });

  it("reads the server's own one-goat sentence ('1 ear tags') in the singular, in English", async () => {
    server.use(
      http.post("/api/purchases/new", () =>
        HttpResponse.json(
          {
            detail: "Enter exactly 1 ear tags, one per goat — 2 given",
            code: "VALIDATION_ERROR",
          },
          { status: 422 },
        ),
      ),
    );
    const { user, dialog } = await renderAndOpen();
    fill(dialog, EAR_TAGS, "OSM-1");
    await reviewAndConfirm(user, dialog);
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "Enter exactly 1 ear tag, one per goat.",
        scoped("purchases:create"),
      ),
    );
  });

  it("and in Telugu", async () => {
    server.use(
      http.post("/api/purchases/new", () =>
        HttpResponse.json(
          {
            detail: "Enter exactly 1 ear tags, one per goat — 2 given",
            code: "VALIDATION_ERROR",
          },
          { status: 422 },
        ),
      ),
    );
    const { user, dialog } = await renderAndOpenTe();
    fill(dialog, translate("te", "purchases.earTags.label"), "OSM-1");
    await reviewAndConfirmTe(user, dialog);
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "సరిగ్గా 1 చెవి ట్యాగ్ రాయండి, ఒక్కో మేకకు ఒకటి.",
        scoped("purchases:create"),
      ),
    );
  });
});

describe("a lost tag race, in Telugu (animals-fu-02 independent)", () => {
  it.each([
    [
      EAR_TAG_RACE,
      "అదే సమయంలో మరో నమోదు ఈ చెవి ట్యాగ్ తీసుకుంది; ట్యాగ్‌లు సరిచూసి మళ్లీ సేవ్ చేయండి.",
      "OSM-1",
    ],
    [
      GENERATED_TAG_RACE,
      "అదే సమయంలో మరో నమోదు ఈ బ్యాచ్ ట్యాగ్‌లు తీసుకుంది; మళ్లీ సేవ్ చేయండి.",
      "",
    ],
  ])("reads %j in Telugu, never the server's English", async (detail, shown, tags) => {
    server.use(
      http.post("/api/purchases/new", () =>
        HttpResponse.json({ detail, code: "LIFECYCLE_CONFLICT" }, { status: 409 }),
      ),
    );
    const { user, dialog } = await renderAndOpenTe();
    fill(dialog, translate("te", "purchases.earTags.label"), tags);
    await reviewAndConfirmTe(user, dialog);
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(shown, scoped("purchases:create")),
    );
    expect(vi.mocked(toast.error).mock.calls.flat()).not.toContain(detail);
  });

  it("lets a second Confirm after the English race toast save the batch", async () => {
    let attempts = 0;
    server.use(
      http.post("/api/purchases/new", async ({ request }) => {
        attempts += 1;
        bodies.push((await request.json()) as Record<string, unknown>);
        if (attempts === 1) {
          return HttpResponse.json(
            { detail: EAR_TAG_RACE, code: "LIFECYCLE_CONFLICT" },
            { status: 409 },
          );
        }
        return HttpResponse.json(BATCH, { status: 201 });
      }),
    );
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "2");
    fill(dialog, EAR_TAGS, "OSM-9\nOSM-10");
    await reviewAndConfirm(user, dialog);
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "Another save took this ear tag at the same moment; check the tags and save again.",
        scoped("purchases:create"),
      ),
    );
    await user.click(within(dialog).getByRole("button", { name: "Confirm and create" }));
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
    expect(bodies).toHaveLength(2);
    expect(bodies[1]).toMatchObject({ ear_tags: ["OSM-9", "OSM-10"] });
  });
});
