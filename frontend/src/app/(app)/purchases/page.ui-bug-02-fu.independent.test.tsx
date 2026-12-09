/**
 * ui-bug-02-fu (D1) on the purchases page's New batch dialog, independent
 * checks with the real toaster.
 *
 * A failed save's toast closes once the SAME save goes through. The review
 * step shows no failure of its own, so the toast is the only sign that a
 * batch was never created. Confirming the same batch again is the same save.
 * A different batch, typed into a fresh dialog after the failed one was
 * closed (the dialog resets on open), is not: the failed batch's animals
 * would be on the farm with no records, no quarantine duties and no
 * vaccination round, and nothing left on screen would say so.
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { Toaster } from "@/components/ui/sonner";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import PurchasesPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/purchases",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

beforeAll(() => {
  Object.assign(window.HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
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

let createBodies: Record<string, unknown>[];
/** While true, the signal is down and every create attempt fails. */
let signalDown: boolean;

beforeEach(() => {
  createBodies = [];
  signalDown = false;
  server.use(
    http.get("/api/purchases", () => HttpResponse.json({ batches: [], total: 0, limit: 50, offset: 0 })),
    http.post("/api/purchases/new", async ({ request }) => {
      if (signalDown) return HttpResponse.error();
      createBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ id: 40 + createBodies.length }, { status: 201 });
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

async function renderPurchases() {
  renderWithProviders(
    <>
      <PurchasesPage />
      <Toaster />
    </>,
  );
  await screen.findByText("No purchase batches yet.");
}

/** Types a batch into a freshly opened New batch dialog and confirms its review. */
async function confirmNewBatch(
  user: ReturnType<typeof userEvent.setup>,
  supplier: string,
  count: number,
) {
  await user.click(screen.getByRole("button", { name: "New batch" }));
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByLabelText("Supplier")).toHaveValue("");
  await user.type(within(dialog).getByLabelText("Supplier"), supplier);
  await user.clear(within(dialog).getByLabelText("Count *"));
  await user.type(within(dialog).getByLabelText("Count *"), String(count));
  await user.click(within(dialog).getByRole("button", { name: "Review batch" }));
  const review = await screen.findByRole("dialog", { name: "Review purchase consequences" });
  await user.click(within(review).getByRole("button", { name: "Confirm and create" }));
  return review;
}

describe("only the same purchase batch settles its failure (ui-bug-02-fu D1 independent)", () => {
  it("closes the failure when the same batch is confirmed again and created", async () => {
    signalDown = true;
    const user = userEvent.setup();
    await renderPurchases();

    const review = await confirmNewBatch(user, "Sharma Goat Farm", 12);
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    signalDown = false;
    await waitFor(() =>
      expect(within(review).getByRole("button", { name: "Confirm and create" })).toBeEnabled(),
    );
    await user.click(within(review).getByRole("button", { name: "Confirm and create" }));
    await waitFor(() => expect(createBodies).toHaveLength(1));
    expect(createBodies[0]).toMatchObject({ supplier: "Sharma Goat Farm", count: 12 });
    expect(await screen.findByText("Purchase batch created.")).toBeInTheDocument();
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
  });

  it("keeps a failed batch's error when a different batch is created from a fresh dialog", async () => {
    signalDown = true;
    const user = userEvent.setup();
    await renderPurchases();

    // Twelve does from one seller never reach the server. The buyer closes
    // the dialog and records five bucks bought from another seller.
    await confirmNewBatch(user, "Sharma Goat Farm", 12);
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    signalDown = false;
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await confirmNewBatch(user, "Reddy Livestock", 5);
    await waitFor(() => expect(createBodies).toHaveLength(1));
    expect(createBodies[0]).toMatchObject({ supplier: "Reddy Livestock", count: 5 });
    expect(await screen.findByText("Purchase batch created.")).toBeInTheDocument();

    // The twelve does were never recorded: their failure must still show.
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(errorToasts()).toHaveLength(1);
  });
});
