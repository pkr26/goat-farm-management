/**
 * ui-bug-02-fu (D1) on the breeding page's Add breeding dialog, independent
 * checks with the real toaster.
 *
 * A failed breeding record names its doe. It closes once THAT doe's
 * breeding is saved, and stays when the breeder goes on to record another
 * doe: the first doe's service has no record (no pregnancy-check duty, no
 * expected kidding date), and its toast is the only sign of it once the
 * dialog is closed.
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { Toaster } from "@/components/ui/sonner";
import { addDays, farmToday } from "@/lib/format";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BreedingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/breeding",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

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
  // sonner's system-theme detection needs matchMedia, which jsdom lacks.
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
  }));
});

const TODAY = farmToday();

function record(id: number, doeId: number, doeTag: string) {
  return {
    id,
    doe_id: doeId,
    buck_id: 20,
    semen_sire_name: null,
    breeding_date: addDays(TODAY, -30),
    method: "NATURAL",
    heat_cycle_number: 1,
    ultrasound_date: addDays(TODAY, 15),
    ultrasound_result_date: null,
    ultrasound_done: false,
    pregnant: null,
    kid_count_detected: null,
    expected_kidding_date: null,
    outcome: "PENDING",
    loss_date: null,
    loss_cause: null,
    loss_notes: null,
    loss_recorded_by_id: null,
    loss_recorded_at: null,
    has_kidding: false,
    doe_tag: doeTag,
    buck_tag: "B-1",
  };
}

const DOES = [
  { id: 10, tag_number: "D-1", name: null, age_months: 24, latest_weight_kg: null },
  { id: 11, tag_number: "D-2", name: null, age_months: 26, latest_weight_kg: null },
];
const BUCKS = [{ id: 20, tag_number: "B-1", name: null, age_months: 30, latest_weight_kg: null }];

/** Does whose breeding save cannot reach the server (the signal dropped). */
let unreachable: Set<number>;
let saved: Array<Record<string, unknown>>;

beforeEach(() => {
  unreachable = new Set();
  saved = [];
  server.use(
    http.get("/api/breeding", () =>
      HttpResponse.json({
        records: [record(1, 12, "D-9")],
        candidate_availability: { eligible_doe_count: 2, eligible_buck_count: 1 },
        total: 1,
        limit: 50,
        offset: 0,
      }),
    ),
    http.get("/api/breeding/candidates", ({ request }) => {
      const kind = new URL(request.url).searchParams.get("kind");
      const candidates = kind === "buck" ? BUCKS : kind === "doe" ? DOES : [];
      return HttpResponse.json({ candidates, total: candidates.length });
    }),
    http.post("/api/breeding", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      if (unreachable.has(Number(body.doe_id))) return HttpResponse.error();
      saved.push(body);
      const doe = DOES.find((item) => item.id === Number(body.doe_id));
      return HttpResponse.json(record(100 + saved.length, Number(body.doe_id), doe?.tag_number ?? "?"), {
        status: 201,
      });
    }),
  );
});

afterEach(async () => {
  act(() => {
    toast.dismiss();
  });
  await new Promise((resolve) => setTimeout(resolve, 400));
});

function errorToasts(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[data-sonner-toast][data-type="error"]'));
}

async function renderBreeding() {
  renderWithProviders(
    <>
      <BreedingPage />
      <Toaster />
    </>,
  );
  await screen.findAllByText("D-9");
}

async function addBreeding(user: ReturnType<typeof userEvent.setup>, doeTag: string) {
  await user.click(screen.getAllByRole("button", { name: "Add breeding" })[0]!);
  const dialog = await screen.findByRole("dialog", { name: "Add breeding" });
  await user.click(within(dialog).getByRole("button", { name: "Doe *" }));
  let picker = await screen.findByRole("dialog");
  const does = await within(picker).findAllByRole("option");
  const doe = does.find((option) => option.textContent?.includes(doeTag));
  if (!doe) throw new Error(`no option for ${doeTag}: ${does.map((o) => o.textContent).join(" | ")}`);
  await user.click(doe);
  await user.click(within(dialog).getByRole("button", { name: "Buck *" }));
  picker = await screen.findByRole("dialog");
  await user.click(await within(picker).findByText(/B-1/));
  await user.click(within(dialog).getByRole("button", { name: "Save breeding" }));
  return dialog;
}

describe("breeding: only the same doe's save settles its failure (ui-bug-02-fu independent)", () => {
  it("keeps D-1's failed breeding when D-2's breeding saves, and closes it once D-1's saves", async () => {
    unreachable.add(10);
    const user = userEvent.setup();
    await renderBreeding();

    await addBreeding(user, "D-1");
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    expect(saved).toEqual([]);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // Another doe's service saves: D-1's is still unrecorded.
    await addBreeding(user, "D-2");
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toMatchObject({ doe_id: 11, buck_id: 20 });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(errorToasts()).toHaveLength(1);

    // D-1's service saves: her failure closes.
    unreachable.delete(10);
    await addBreeding(user, "D-1");
    await waitFor(() => expect(saved).toHaveLength(2));
    expect(saved[1]).toMatchObject({ doe_id: 10, buck_id: 20 });
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
  });
});
