/**
 * frontend-02, independent tester: the dispense dialog's ready-mix shortage.
 *
 * The implementer's suite shows FEED_SHORTAGE inline on a dispense and a
 * correction. These cases aim at the paths beside it:
 * - a 400 that is no ready-mix shortage (the dry-roughage stover line, which
 *   sends no reason) keeps its pre-fix toast and shows no shortage box;
 * - a FEED_SHORTAGE whose parameters cannot fill the sentence never renders
 *   an empty or half-filled box: it falls back to the toast;
 * - after the shortage, sending a smaller amount records it and closes the
 *   dialog with the box gone;
 * - a shortage answering a dialog the feeder already closed still reaches
 *   them (a toast), never vanishing.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { formatPersistedKg } from "@/lib/persisted-numbers";
import { toast } from "@/lib/toast";
import { server, TEST_USER } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import FeedingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/feeding",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Object.assign(window.HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
});

const RECIPE = "MAINTENANCE_75_25";

const LINE = {
  line_id: `BREEDING:${RECIPE}:FEMALE`,
  allocation_id: `BREEDING:${RECIPE}`,
  segment: "FEMALE",
  bucket: "BREEDING",
  recipe_code: RECIPE,
  recipe_name: "Maintenance 75:25",
  heads: 20,
  kg_per_head: 1.5,
  daily_kg: 30,
  shifts: [
    { shift: "MORNING", pct: 40, kg: 12, time: "6:30 AM" },
    { shift: "AFTERNOON", pct: 20, kg: 6, time: "1:30 PM" },
    { shift: "NIGHT", pct: 40, kg: 12, time: "7:30 PM" },
  ],
};

function record(id: number, qty: number) {
  return {
    id,
    date: farmToday(),
    shift: "MORNING",
    bucket: "BREEDING",
    recipe_code: RECIPE,
    qty_kg: qty,
    created_at: "2026-11-27T01:00:00",
    created_by_id: TEST_USER.id,
    voided_at: null,
    void_reason: null,
    replaced_by_id: null,
  };
}

function shortageBody(params: Record<string, unknown>) {
  return HttpResponse.json(
    {
      detail: `${RECIPE}: need 14.000 kg ready feed, have 3.000 kg`,
      reason: "FEED_SHORTAGE",
      params,
    },
    { status: 400 },
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  server.use(
    http.get("/api/feeding/recipes", () =>
      HttpResponse.json({
        recipes: [{ id: 1, code: RECIPE, name: "Maintenance 75:25", description: null, lines: [] }],
        allocation: [],
        acidifier_caution_buckets: [],
      }),
    ),
    http.get("/api/feeding/records", () =>
      HttpResponse.json({ records: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.get("/api/feeding/plan", () =>
      HttpResponse.json({
        lines: [LINE],
        records: [record(1, 10)],
        records_total: 1,
        records_limit: 200,
        dispensed_totals: [],
        ration_settings: [],
      }),
    ),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function renderIn(language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <FeedingPage />
    </LanguageProvider>,
  );
  await screen.findAllByText("Maintenance 75:25");
  await screen.findByTestId("entry-1");
  return user;
}

async function dispense(user: ReturnType<typeof userEvent.setup>, language: "en" | "te", qty: string) {
  await user.click(screen.getByRole("button", { name: translate(language, "feeding.recordDispensing") }));
  const dialog = await screen.findByRole("dialog");
  const field = within(dialog).getByLabelText(translate(language, "feeding.dispense.qtyLabel"));
  await user.clear(field);
  await user.type(field, qty);
  await user.click(within(dialog).getByRole("button", { name: translate(language, "feeding.record") }));
  return dialog;
}

describe("a 400 that is no ready-mix shortage keeps its toast", () => {
  it("the stover line without a reason toasts as before and shows no shortage box", async () => {
    const detail = "Dry jowar stover: need 14.000 kg, have 3.000 kg";
    server.use(
      http.post("/api/feeding/dispense", () => HttpResponse.json({ detail }, { status: 400 })),
    );
    const user = await renderIn("en");
    const dialog = await dispense(user, "en", "14");

    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(vi.mocked(toast.error).mock.calls[0]?.[0]).toBe(detail);
    expect(within(dialog).queryByTestId("dispense-shortage")).not.toBeInTheDocument();
  });

  it("a FEED_SHORTAGE the sentence cannot be filled from falls back to the toast", async () => {
    server.use(
      http.post("/api/feeding/dispense", () =>
        shortageBody({ recipe_code: RECIPE, needed_kg: "14", available_kg: 3 }),
      ),
    );
    const user = await renderIn("en");
    const dialog = await dispense(user, "en", "14");

    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(within(dialog).queryByTestId("dispense-shortage")).not.toBeInTheDocument();
    const shown = String(vi.mocked(toast.error).mock.calls[0]?.[0]);
    expect(shown).not.toMatch(/[{}]/);
    expect(shown).not.toBe("");
  });
});

describe.each(["en", "te"] as const)("after the shortage (%s)", (language) => {
  it("a smaller amount records, closes the dialog and leaves no shortage box", async () => {
    const bodies: unknown[] = [];
    server.use(
      http.post("/api/feeding/dispense", async ({ request }) => {
        bodies.push(await request.json());
        if (bodies.length === 1) {
          return shortageBody({ recipe_code: RECIPE, needed_kg: 14, available_kg: 3 });
        }
        return HttpResponse.json(record(2, 3), { status: 201 });
      }),
    );
    const user = await renderIn(language);
    const dialog = await dispense(user, language, "14");
    const alert = await within(dialog).findByTestId("dispense-shortage");
    expect(alert).toHaveTextContent(
      translate(language, "serverErrors.feedShortage", {
        mix: "Maintenance 75:25",
        available: formatPersistedKg(3),
        needed: formatPersistedKg(14),
      }),
    );

    const field = within(dialog).getByLabelText(translate(language, "feeding.dispense.qtyLabel"));
    await user.clear(field);
    await user.type(field, "3");
    await user.click(within(dialog).getByRole("button", { name: translate(language, "feeding.record") }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(bodies).toHaveLength(2);
    expect(bodies[1]).toMatchObject({ recipe_code: RECIPE, qty_kg: 3 });
    expect(toast.success).toHaveBeenCalled();
    expect(toast.error).not.toHaveBeenCalled();
    expect(screen.queryByTestId("dispense-shortage")).not.toBeInTheDocument();
  });
});

describe("a shortage answering a closed dialog", () => {
  it("still tells the feeder, in a toast with the translated sentence", async () => {
    let release: (() => void) | undefined;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.post("/api/feeding/dispense", async () => {
        await gate;
        return shortageBody({ recipe_code: RECIPE, needed_kg: 14, available_kg: 3 });
      }),
    );
    const user = await renderIn("en");
    await dispense(user, "en", "14");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    release?.();

    const expected = translate("en", "serverErrors.feedShortage", {
      mix: "Maintenance 75:25",
      available: formatPersistedKg(3),
      needed: formatPersistedKg(14),
    });
    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(vi.mocked(toast.error).mock.calls[0]?.[0]).toBe(expected);
  });
});
