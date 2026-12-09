/**
 * tests-fu-01 independent verification (round 1): the purchase create path
 * when the server is slow, made deterministic with explicit gates instead of
 * timing.
 *
 * The flake in finance/page.filters-and-retries.test.tsx came from the test
 * releasing the server's answer before the handler had read the request
 * body. Here the handler waits on a gate before it reads the body, so every
 * ordering the flake depended on is forced:
 *
 * - "Creating…" shows (disabled) while the body has not even been read, and
 *   clicking it again sends nothing more;
 * - the review dialog stays open, still "Creating…", after the server has
 *   read the body but before it answers;
 * - only the server's answer closes the dialog with the success toast, and
 *   exactly one batch is created, blanks riding as nulls.
 */

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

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

function gate() {
  let open!: () => void;
  const opened = new Promise<void>((resolve) => {
    open = resolve;
  });
  return { open, opened };
}

describe("PurchasesPage — a slow server (tests-fu-01)", () => {
  beforeEach(() => {
    vi.mocked(toast.success).mockClear();
    vi.mocked(toast.error).mockClear();
    server.use(
      http.get("/api/purchases", () =>
        HttpResponse.json({ batches: [], total: 0, limit: 50, offset: 0 }),
      ),
    );
  });

  it("waits for the server's answer, whenever it reads the body, and creates one batch", async () => {
    const bodyRead = gate();
    let requests = 0;
    let createdBody: Record<string, unknown> | null = null;
    let answer: (() => void) | undefined;
    server.use(
      http.post("/api/purchases/new", async ({ request }) => {
        requests += 1;
        await bodyRead.opened;
        createdBody = (await request.json()) as Record<string, unknown>;
        return new Promise<Response>((resolve) => {
          answer = () => resolve(HttpResponse.json({ id: 9 }, { status: 201 }));
        });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(<PurchasesPage />);
    await screen.findByText("No purchase batches yet.");

    await user.click(screen.getByRole("button", { name: "New batch" }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText("Supplier"), "Bodhan market trader");
    await user.clear(within(dialog).getByLabelText("Count *"));
    await user.type(within(dialog).getByLabelText("Count *"), "7");
    await user.click(within(dialog).getByRole("button", { name: "Review batch" }));

    const review = await screen.findByRole("dialog", { name: "Review purchase consequences" });
    await user.click(within(review).getByRole("button", { name: "Confirm and create" }));
    const creating = await within(review).findByRole("button", { name: "Creating…" });
    expect(creating).toBeDisabled();
    await waitFor(() => expect(requests).toBe(1));

    // The body is not read yet: a second press sends nothing more.
    await user.click(creating);
    expect(requests).toBe(1);
    expect(createdBody).toBeNull();
    expect(answer).toBeUndefined();

    // The server reads the body but has not answered: the dialog waits.
    bodyRead.open();
    await waitFor(() => expect(answer).toBeDefined());
    expect(createdBody).toMatchObject({ supplier: "Bodhan market trader", count: 7 });
    expect(screen.getByRole("dialog", { name: "Review purchase consequences" })).toBeInTheDocument();
    expect(within(review).getByRole("button", { name: "Creating…" })).toBeDisabled();
    expect(toast.success).not.toHaveBeenCalled();

    // Only the answer closes it.
    await act(async () => {
      answer?.();
    });
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Purchase batch created.", scoped("purchases:create")),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(requests).toBe(1);
    expect(toast.error).not.toHaveBeenCalled();
    expect(createdBody).toMatchObject({
      supplier: "Bodhan market trader",
      count: 7,
      avg_age_months: null,
      avg_weight_kg: null,
      total_price: null,
      create_animals: true,
    });
  });
});
