/**
 * ui-bug-02 independent verification (round 1): the session fence that
 * closes persistent error toasts when the tablet or console leaves a person
 * or a farm.
 *
 * Aimed at the neighbours of the implementer's cases: a direct hand-over
 * from one worker to another, a farm being cleared, toasts of the other
 * tones, a re-render that changes nothing, and the next person's own
 * failure, which must still be shown after the fence closed the previous
 * one.
 */

import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { ToastScopeFence } from "@/components/toast-scope-fence";
import { Toaster } from "@/components/ui/sonner";
import { toast } from "@/lib/toast";

const session = vi.hoisted(() => ({
  user: null as { id: number } | null,
  farmId: null as number | null,
}));

vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({ user: session.user, farmId: session.farmId }),
}));

beforeAll(() => {
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
  }));
});

function advance(ms: number) {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
}

/** Small slices: a dismissal crosses an animation frame, a commit, an
 *  effect and sonner's 200 ms exit timer. */
function settle(total = 1_000, step = 50) {
  for (let elapsed = 0; elapsed < total; elapsed += step) advance(step);
}

function Shell() {
  return (
    <>
      <Toaster />
      <ToastScopeFence />
    </>
  );
}

describe("ToastScopeFence (ui-bug-02 independent)", () => {
  beforeEach(() => {
    vi.useFakeTimers({
      toFake: ["setTimeout", "clearTimeout", "requestAnimationFrame", "cancelAnimationFrame", "Date"],
    });
    vi.setSystemTime(new Date("2026-11-27T06:30:00+05:30"));
    session.user = { id: 7 };
    session.farmId = 3;
  });

  afterEach(() => {
    act(() => {
      toast.dismiss();
    });
    settle(1_000);
    vi.useRealTimers();
  });

  it("closes the first worker's error when a second worker takes the tablet directly", () => {
    const view = render(<Shell />);
    act(() => {
      toast.error("Ravi: duty is not pending.");
    });
    settle(200);
    session.user = { id: 8 };
    view.rerender(<Shell />);
    settle();
    expect(screen.queryByText("Ravi: duty is not pending.")).not.toBeInTheDocument();
  });

  it("closes errors when the farm is cleared, and keeps info and warning toasts", () => {
    const view = render(<Shell />);
    act(() => {
      toast.error("Could not record the dose.");
      toast.info("Saved on this tablet.");
      toast.warning("Stock is low.");
    });
    settle(200);
    session.farmId = null;
    view.rerender(<Shell />);
    settle(500);
    expect(screen.queryByText("Could not record the dose.")).not.toBeInTheDocument();
    expect(screen.getByText("Saved on this tablet.")).toBeInTheDocument();
    expect(screen.getByText("Stock is low.")).toBeInTheDocument();
  });

  it("leaves errors alone across a re-render of the same person and farm", () => {
    const view = render(<Shell />);
    act(() => {
      toast.error("Could not save the weight.");
    });
    settle(200);
    // A token refresh hands back a fresh user object for the same person.
    session.user = { id: 7 };
    view.rerender(<Shell />);
    settle(20_000, 1_000);
    expect(screen.getByText("Could not save the weight.")).toBeInTheDocument();
  });

  it("still shows the next worker's own failure when it has the same words", () => {
    const view = render(<Shell />);
    act(() => {
      toast.error("Duty is not pending.");
    });
    settle(200);

    // End shift, then the next worker signs in on the same tablet.
    session.user = null;
    view.rerender(<Shell />);
    settle();
    expect(screen.queryByText("Duty is not pending.")).not.toBeInTheDocument();
    session.user = { id: 9 };
    view.rerender(<Shell />);
    settle(200);

    act(() => {
      toast.error("Duty is not pending.");
    });
    settle(200);
    settle(10_000, 1_000);
    expect(screen.getAllByText("Duty is not pending.")).toHaveLength(1);
  });
});
