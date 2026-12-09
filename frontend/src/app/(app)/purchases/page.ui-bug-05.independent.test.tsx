/**
 * ui-bug-05 independent verification (round 1): the new-batch form's ear
 * tags, from the buyer's side.
 *
 * - Tags pasted from a phone or a spreadsheet (CRLF line ends, stray blank
 *   lines, spaces) reach the server one per goat, trimmed, in order.
 * - The reserved B12-01 shape is refused in any case and with spaces round
 *   it; tags merely near that shape still go through.
 * - "Back and edit" keeps the typed tags, and a second batch after a
 *   successful one starts with an empty box (it never re-sends the first
 *   batch's tags).
 * - Unticking the stubs with the box empty still creates a stub-less batch.
 * - The server's ear-tag refusals reach a Telugu worker in Telugu.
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
  id: 21,
  date: "2026-11-30",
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
  created_at: "2026-11-30T05:30:00Z",
  created_by_id: 1,
  animals_created: 2,
  open_tasks: 11,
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

async function openNewBatch(user: User) {
  await user.click(await screen.findByRole("button", { name: "New batch" }));
  return await screen.findByRole("dialog");
}

async function renderAndOpen() {
  const user = userEvent.setup();
  renderWithProviders(<PurchasesPage />);
  const dialog = await openNewBatch(user);
  return { user, dialog };
}

function fill(dialog: HTMLElement, label: RegExp | string, value: string) {
  fireEvent.change(within(dialog).getByLabelText(label), { target: { value } });
}

const EAR_TAGS = "Ear tags (optional, one per line)";

async function reviewAndConfirm(user: User, dialog: HTMLElement) {
  await user.click(within(dialog).getByRole("button", { name: "Review batch" }));
  await within(dialog).findByText("Review purchase consequences");
  await user.click(within(dialog).getByRole("button", { name: "Confirm and create" }));
}

describe("new purchase batch: ear tags (ui-bug-05 independent)", () => {
  it("sends tags pasted with CRLF line ends and stray spaces, one per goat, in order", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "3");
    fill(dialog, EAR_TAGS, "\r\n  NZB-31\t\r\nNZB-32 \r\n\r\n NZB 33\r\n");
    fill(dialog, /Individual arrival weights/, "20\r\n21\r\n22");
    await reviewAndConfirm(user, dialog);

    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({
      count: 3,
      create_animals: true,
      ear_tags: ["NZB-31", "NZB-32", "NZB 33"],
      individual_weights_kg: [20, 21, 22],
    });
  });

  it.each([" b12-01 ", "B7-3", "b0-0001"])(
    "refuses the reserved batch shape %j before the review",
    async (reserved) => {
      const { user, dialog } = await renderAndOpen();
      fill(dialog, /Count/, "2");
      fill(dialog, EAR_TAGS, `OSM-1\n${reserved}`);
      await user.click(within(dialog).getByRole("button", { name: "Review batch" }));
      expect(
        await within(dialog).findByText("Tags like B12-01 are reserved for purchase batches."),
      ).toBeInTheDocument();
      expect(within(dialog).queryByText("Review purchase consequences")).not.toBeInTheDocument();
      expect(bodies).toHaveLength(0);
    },
  );

  it("lets tags that only look near the batch shape through", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "4");
    fill(dialog, EAR_TAGS, "B12-01A\nB-12-01\nB12\nB12-01-K1");
    await reviewAndConfirm(user, dialog);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]?.ear_tags).toEqual(["B12-01A", "B-12-01", "B12", "B12-01-K1"]);
  });

  it("keeps the typed tags through 'Back and edit'", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "2");
    fill(dialog, EAR_TAGS, "KEEP-1\nKEEP-2");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));
    await within(dialog).findByText("Review purchase consequences");
    await user.click(within(dialog).getByRole("button", { name: "Back and edit" }));
    const box = await within(dialog).findByTestId("purchase-ear-tags");
    expect(box).toHaveValue("KEEP-1\nKEEP-2");
    await reviewAndConfirm(user, dialog);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]?.ear_tags).toEqual(["KEEP-1", "KEEP-2"]);
  });

  it("starts the next batch with an empty box, so it never re-sends the last tags", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "2");
    fill(dialog, EAR_TAGS, "FIRST-1\nFIRST-2");
    await reviewAndConfirm(user, dialog);
    await waitFor(() => expect(bodies).toHaveLength(1));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    const again = await openNewBatch(user);
    expect(within(again).getByTestId("purchase-ear-tags")).toHaveValue("");
    await reviewAndConfirm(user, again);
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]).toMatchObject({ count: 1, ear_tags: null });
  });

  it("still creates a stub-less batch when the box is empty and stubs are unticked", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "5");
    await user.click(within(dialog).getByRole("checkbox"));
    expect(within(dialog).getByTestId("purchase-ear-tags")).toBeDisabled();
    await reviewAndConfirm(user, dialog);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ count: 5, create_animals: false, ear_tags: null });
  });

  it("checks the weights on their own when the tags are right", async () => {
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "2");
    fill(dialog, EAR_TAGS, "W-1\nW-2");
    fill(dialog, /Individual arrival weights/, "20");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));
    expect(
      await within(dialog).findByText(
        translate("en", "purchases.validation.weightsCount", { count: 2, got: 1 }),
      ),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(/ear tags, one per goat/)).not.toBeInTheDocument();
    expect(bodies).toHaveLength(0);
  });

  it.each([
    [
      "Tags like B12-01 are reserved for purchase batches",
      "B12-01 లాంటి ట్యాగ్‌లు కొనుగోలు బ్యాచ్‌లకు మాత్రమే.",
    ],
    [
      "Enter exactly 3 ear tags, one per goat — 1 given",
      "సరిగ్గా 3 చెవి ట్యాగ్‌లు ఇవ్వండి (ఒక్కో మేకకు ఒకటి) — 1 ఇచ్చారు",
    ],
    [
      "Ear tag 'TG-9' already exists on this farm",
      "చెవి ట్యాగ్ TG-9 ఈ ఫారంలో ఇప్పటికే ఒక మేకకు ఉంది. ట్యాగ్ సరిచూడండి.",
    ],
    [
      "Ear tag 'tg-9' is entered twice",
      "చెవి ట్యాగ్ tg-9 రెండుసార్లు రాశారు. ఒక్కో మేకకు వేరే ట్యాగ్ ఉండాలి.",
    ],
  ])("tells a Telugu worker the server's refusal %j in Telugu", async (detail, telugu) => {
    server.use(
      http.post("/api/purchases/new", () =>
        HttpResponse.json({ detail, code: "VALIDATION_ERROR" }, { status: 422 }),
      ),
    );
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <PurchasesPage />
      </LanguageProvider>,
    );
    await user.click(await screen.findByRole("button", { name: "కొత్త బ్యాచ్" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByTestId("purchase-ear-tags"), {
      target: { value: "TG-9" },
    });
    await user.click(
      within(dialog).getByRole("button", { name: translate("te", "purchases.form.review") }),
    );
    await user.click(
      await within(dialog).findByRole("button", {
        name: translate("te", "purchases.review.confirm"),
      }),
    );
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(telugu, scoped("purchases:create")));
  });

  it("refuses the reserved shape in Telugu before the review", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <PurchasesPage />
      </LanguageProvider>,
    );
    await user.click(await screen.findByRole("button", { name: "కొత్త బ్యాచ్" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByTestId("purchase-ear-tags"), {
      target: { value: "b5-01" },
    });
    await user.click(
      within(dialog).getByRole("button", { name: translate("te", "purchases.form.review") }),
    );
    expect(
      await within(dialog).findByText("B12-01 లాంటి ట్యాగ్‌లు కొనుగోలు బ్యాచ్‌లకు మాత్రమే."),
    ).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
  });
});

describe("new purchase batch: fixing a refused ear tag (ui-bug-05 independent, round 2)", () => {
  it("names the tag already on the farm, then sends the corrected list after 'Back and edit'", async () => {
    let calls = 0;
    server.use(
      http.post("/api/purchases/new", async ({ request }) => {
        calls += 1;
        bodies.push((await request.json()) as Record<string, unknown>);
        if (calls === 1) {
          return HttpResponse.json(
            { detail: "Ear tag 'osm-12' already exists on this farm", code: "VALIDATION_ERROR" },
            { status: 422 },
          );
        }
        return HttpResponse.json(BATCH, { status: 201 });
      }),
    );
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "2");
    fill(dialog, EAR_TAGS, "OSM-11\nosm-12");
    fill(dialog, /Individual arrival weights/, "19.5\n20.5");
    await reviewAndConfirm(user, dialog);

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "Ear tag osm-12 is already on a goat of this farm. Check the tag.",
        scoped("purchases:create"),
      ),
    );
    expect(toast.success).not.toHaveBeenCalled();
    // The worker goes back, fixes the one tag, and keeps the rest as typed.
    await user.click(within(dialog).getByRole("button", { name: "Back and edit" }));
    const box = await within(dialog).findByTestId("purchase-ear-tags");
    expect(box).toHaveValue("OSM-11\nosm-12");
    fireEvent.change(box, { target: { value: "OSM-11\nOSM-13" } });
    await reviewAndConfirm(user, dialog);

    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[0]).toMatchObject({
      ear_tags: ["OSM-11", "osm-12"],
      individual_weights_kg: [19.5, 20.5],
    });
    expect(bodies[1]).toMatchObject({
      count: 2,
      ear_tags: ["OSM-11", "OSM-13"],
      individual_weights_kg: [19.5, 20.5],
    });
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
  });

  it("keeps the review open after a lost ear-tag race, so Confirm can simply be pressed again", async () => {
    let calls = 0;
    server.use(
      http.post("/api/purchases/new", async ({ request }) => {
        calls += 1;
        bodies.push((await request.json()) as Record<string, unknown>);
        if (calls === 1) {
          return HttpResponse.json(
            { detail: "One of these ear tags was just used on this farm — please retry." },
            { status: 409 },
          );
        }
        return HttpResponse.json(BATCH, { status: 201 });
      }),
    );
    const { user, dialog } = await renderAndOpen();
    fill(dialog, /Count/, "2");
    fill(dialog, EAR_TAGS, "RC-1\nRC-2");
    await reviewAndConfirm(user, dialog);
    // animals-fu-02 re-baseline: the server's English passed through; it now
    // reads serverErrors.earTagRace in the worker's language.
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "Another save took this ear tag at the same moment; check the tags and save again.",
        scoped("purchases:create"),
      ),
    );
    expect(within(dialog).getByText("Review purchase consequences")).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Confirm and create" }));
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]).toMatchObject({ count: 2, ear_tags: ["RC-1", "RC-2"] });
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
  });
});
