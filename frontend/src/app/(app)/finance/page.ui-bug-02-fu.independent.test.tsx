/**
 * ui-bug-02-fu (D1) on the finance ledger's New transaction dialog,
 * independent checks with the real toaster.
 *
 * A failed save's toast closes once the SAME save goes through ("A failure
 * toast closes when the same action later succeeds"). A retry of the
 * transaction that failed, in the dialog that still holds it, is the same
 * save. A different transaction typed into a fresh dialog is not: the
 * dialog resets on open, so the failed entry is gone from the screen and
 * its toast is the only sign left that it was never recorded. Closing that
 * toast when some other money entry saves would leave the ledger silently
 * short of the failed one.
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

let addBodies: Record<string, unknown>[];
/** While true, the signal is down and every save attempt fails. */
let signalDown: boolean;

beforeEach(() => {
  addBodies = [];
  signalDown = false;
  server.use(
    http.get("/api/finance", () => HttpResponse.json(LEDGER)),
    http.post("/api/finance/new", async ({ request }) => {
      if (signalDown) return HttpResponse.error();
      const body = (await request.json()) as Record<string, unknown>;
      addBodies.push(body);
      return HttpResponse.json(txn(10 + addBodies.length, Number(body.amount)), { status: 201 });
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

describe("only the same money entry settles its failure (ui-bug-02-fu D1 independent)", () => {
  it("closes the failure when the retry in the same dialog saves the transaction", async () => {
    signalDown = true;
    const user = userEvent.setup();
    await renderLedger();

    const dialog = await openNewTransaction(user);
    await user.type(within(dialog).getByLabelText("Amount (₹) *"), "12000");
    await user.click(within(dialog).getByRole("button", { name: "Add transaction" }));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    signalDown = false;

    // The retry: the dialog still holds the ₹12,000 entry.
    await user.click(within(dialog).getByRole("button", { name: /add transaction/i }));
    await waitFor(() => expect(addBodies).toHaveLength(1));
    expect(addBodies[0]).toMatchObject({ amount: 12000 });
    expect(await screen.findByText("Transaction saved.")).toBeInTheDocument();
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
  });

  it("keeps a failed transaction's error when a different transaction is saved from a fresh dialog", async () => {
    signalDown = true;
    const user = userEvent.setup();
    await renderLedger();

    // ₹12,000 of feed never reaches the server; the operator closes the
    // dialog (which forgets the entry) and records a ₹500 vet visit.
    let dialog = await openNewTransaction(user);
    await user.type(within(dialog).getByLabelText("Amount (₹) *"), "12000");
    await user.click(within(dialog).getByRole("button", { name: "Add transaction" }));
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    signalDown = false;
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    dialog = await openNewTransaction(user);
    expect(within(dialog).getByLabelText("Amount (₹) *")).toHaveValue(null);
    await user.type(within(dialog).getByLabelText("Amount (₹) *"), "500");
    await user.click(within(dialog).getByRole("button", { name: "Add transaction" }));
    await waitFor(() => expect(addBodies).toHaveLength(1));
    expect(addBodies[0]).toMatchObject({ amount: 500 });
    expect(await screen.findByText("Transaction saved.")).toBeInTheDocument();

    // The ₹12,000 entry was never recorded: its failure must still show.
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(errorToasts()).toHaveLength(1);
  });
});

describe("a correction's failure names its transaction (ui-bug-02-fu independent, round 3)", () => {
  /** Transaction ids whose correction cannot reach the server. */
  let unreachable: Set<string>;
  let corrections: Array<{ id: string; body: Record<string, unknown> }>;

  beforeEach(() => {
    unreachable = new Set();
    corrections = [];
    server.use(
      http.get("/api/finance", () =>
        HttpResponse.json({
          ...LEDGER,
          transactions: [
            { ...txn(1, 12000), notes: "maize bill" },
            { ...txn(2, 500), category: "VET", notes: "vet visit" },
          ],
          transactions_total: 2,
          total_expense: 12500,
        }),
      ),
      http.post("/api/finance/transactions/:transactionId/correct", async ({ params, request }) => {
        const id = String(params.transactionId);
        if (unreachable.has(id)) return HttpResponse.error();
        const body = (await request.json()) as Record<string, unknown>;
        corrections.push({ id, body });
        return HttpResponse.json(
          { ...txn(90 + corrections.length, Number(body.amount)), correction_of_id: Number(id) },
          { status: 201 },
        );
      }),
    );
  });

  function rowFor(text: string): HTMLElement {
    // Ledger rows also render in the below-md card list: use the desktop table.
    const section = screen.getByText("Transactions").closest("[data-slot='card']") as HTMLElement;
    const table = section.querySelector('[class~="md:block"] table') as HTMLElement;
    return within(table).getByText(text).closest("tr") as HTMLElement;
  }

  async function correct(user: ReturnType<typeof userEvent.setup>, notes: string, id: number) {
    await user.click(within(rowFor(notes)).getByRole("button", { name: "Correct" }));
    const dialog = await screen.findByRole("dialog", { name: `Correct transaction #${id}` });
    await user.click(
      within(dialog).getByRole("checkbox", {
        name: /I understand the original transaction will be voided and replaced/i,
      }),
    );
    await user.type(within(dialog).getByLabelText("Correction reason *"), "Wrong amount entered");
    await user.click(within(dialog).getByRole("button", { name: "Record correction" }));
    return dialog;
  }

  it("keeps #1's failed correction when #2's correction saves, and closes it once #1's saves", async () => {
    unreachable.add("1");
    const user = userEvent.setup();
    await renderLedger();
    await screen.findAllByText("maize bill");

    await correct(user, "maize bill", 1);
    await waitFor(() => expect(errorToasts()).toHaveLength(1));
    expect(corrections).toEqual([]);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // Another transaction's correction saves: #1 is still uncorrected.
    await correct(user, "vet visit", 2);
    await waitFor(() => expect(corrections.map((item) => item.id)).toEqual(["2"]));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(errorToasts()).toHaveLength(1);

    // #1's correction saves: its failure closes.
    unreachable.delete("1");
    await correct(user, "maize bill", 1);
    await waitFor(() => expect(corrections.map((item) => item.id)).toEqual(["2", "1"]));
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
  });
});
