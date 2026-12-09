/**
 * ui-bug-02-fu (D1) on the finance ledger's New transaction dialog, with the
 * real toaster: each money entry settles only its own failure.
 *
 * The dialog resets on open, so each open holds a new entry with its own
 * toast scope (lib/draft-scope.ts). The scope is taken when a save starts,
 * so a retry that lands after the person closed the dialog and opened it
 * again still closes the failure of the entry it saved, and two failed
 * entries stay two toasts that close one at a time.
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { Toaster } from "@/components/ui/sonner";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import FinancePage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/finance",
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

function txn(id: number, amount: number) {
  return {
    id,
    date: "2026-12-06",
    type: "EXPENSE",
    category: "FEED",
    amount,
    notes: null,
    related_animal_id: null,
    animal_tag: null,
    created_at: "2026-12-06T05:30:00Z",
    source_type: null,
    source_id: null,
    correction_of_id: null,
    voided_at: null,
    voided_by_id: null,
    void_reason: null,
  };
}

const LEDGER = {
  transactions: [txn(1, 2000)],
  transactions_total: 1,
  limit: 50,
  offset: 0,
  total_income: 0,
  total_expense: 2000,
  feed_stock_value: 0,
  pnl: [{ month: "2026-12", income: 0, expense: 2000, net: -2000, categories: {} }],
};

/** What the next save attempt meets: no signal, a reply held back, or the server. */
let next: "drop" | "hold" | "save";
let releaseHeld: () => void;
let saved: Record<string, unknown>[];

beforeEach(() => {
  next = "save";
  saved = [];
  releaseHeld = () => {};
  server.use(
    http.get("/api/finance", () => HttpResponse.json(LEDGER)),
    http.post("/api/finance/new", async ({ request }) => {
      if (next === "drop") return HttpResponse.error();
      const body = (await request.json()) as Record<string, unknown>;
      if (next === "hold") {
        await new Promise<void>((resolve) => {
          releaseHeld = resolve;
        });
      }
      saved.push(body);
      return HttpResponse.json(txn(10 + saved.length, Number(body.amount)), { status: 201 });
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

async function renderLedger() {
  renderWithProviders(
    <>
      <FinancePage />
      <Toaster />
    </>,
  );
  await screen.findByText("Total income (all time)");
}

async function openNewTransaction(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "New transaction" }));
  return await screen.findByRole("dialog", { name: "New transaction" });
}

async function closeDialog(user: ReturnType<typeof userEvent.setup>) {
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
}

describe("each money entry settles only its own failure (ui-bug-02-fu D1)", () => {
  it("closes the failure when its retry lands after the dialog was opened again for a new entry", async () => {
    next = "drop";
    const user = userEvent.setup();
    await renderLedger();

    const dialog = await openNewTransaction(user);
    await user.type(within(dialog).getByLabelText("Amount (₹) *"), "12000");
    await user.click(within(dialog).getByRole("button", { name: "Add transaction" }));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));

    // The retry is held up on a weak signal; the operator gives up on the
    // dialog and opens a blank one for the next bill.
    next = "hold";
    await user.click(within(dialog).getByRole("button", { name: "Retry add transaction" }));
    await within(dialog).findByRole("button", { name: "Saving…" });
    await closeDialog(user);
    const fresh = await openNewTransaction(user);
    expect(within(fresh).getByLabelText("Amount (₹) *")).toHaveValue(null);

    // The ₹12,000 retry lands: that entry is recorded, so its failure closes,
    // and the blank dialog opened for the next bill stays open.
    await act(async () => {
      releaseHeld();
    });
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toMatchObject({ amount: 12000 });
    expect(await screen.findByText("Transaction saved.")).toBeInTheDocument();
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
    expect(screen.getByRole("dialog", { name: "New transaction" })).toBe(fresh);
  });

  it("keeps two failed entries as two errors and closes only the one saved on its retry", async () => {
    next = "drop";
    const user = userEvent.setup();
    await renderLedger();

    // A ₹12,000 feed bill fails and its dialog is closed.
    const first = await openNewTransaction(user);
    await user.type(within(first).getByLabelText("Amount (₹) *"), "12000");
    await user.click(within(first).getByRole("button", { name: "Add transaction" }));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    await closeDialog(user);

    // A ₹500 bill fails with the same words, from a fresh dialog: a second
    // unrecorded entry, so a second toast.
    const second = await openNewTransaction(user);
    await user.type(within(second).getByLabelText("Amount (₹) *"), "500");
    await user.click(within(second).getByRole("button", { name: "Add transaction" }));
    await waitFor(() => expect(errorToasts()).toHaveLength(2));

    // Its retry saves the ₹500 bill; the ₹12,000 one is still unrecorded.
    next = "save";
    await user.click(within(second).getByRole("button", { name: "Retry add transaction" }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toMatchObject({ amount: 500 });
    expect(await screen.findByText("Transaction saved.")).toBeInTheDocument();
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(errorToasts()).toHaveLength(1);
  });
});
