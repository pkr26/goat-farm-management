/**
 * ui-bug-02: error toasts stay until closed, so a failure raised for one
 * worker or farm must not linger for the next person on a shared tablet or
 * under the next farm. Confirmations that ride a session change stay.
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

function flush(ms = 50) {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
}

/** A dismissal crosses two animation frames, a React commit and sonner's
 *  200 ms exit timer; each act() flush lets the next step schedule. */
function settleDismissal() {
  for (let step = 0; step < 4; step += 1) flush(250);
}

function Shell() {
  return (
    <>
      <Toaster />
      <ToastScopeFence />
    </>
  );
}

describe("ToastScopeFence", () => {
  beforeEach(() => {
    vi.useFakeTimers({
      toFake: ["setTimeout", "clearTimeout", "requestAnimationFrame", "cancelAnimationFrame", "Date"],
    });
    session.user = { id: 7 };
    session.farmId = 3;
  });

  afterEach(() => {
    act(() => {
      toast.dismiss();
      vi.advanceTimersByTime(1_000);
    });
    vi.useRealTimers();
  });

  it("closes the previous worker's error toast on End shift, and keeps the confirmation", () => {
    const view = render(<Shell />);
    act(() => {
      toast.error("Duty is not pending.");
    });
    flush();
    expect(screen.getByText("Duty is not pending.")).toBeInTheDocument();

    // End shift: the worker leaves; a confirmation rides the change.
    session.user = null;
    act(() => {
      toast.success("Tablet pinned.");
    });
    view.rerender(<Shell />);
    settleDismissal();
    expect(screen.queryByText("Duty is not pending.")).not.toBeInTheDocument();
    expect(screen.getByText("Tablet pinned.")).toBeInTheDocument();
  });

  it("closes error toasts on a farm switch", () => {
    const view = render(<Shell />);
    act(() => {
      toast.error("Could not record dispensing.");
    });
    flush();
    session.farmId = 4;
    view.rerender(<Shell />);
    settleDismissal();
    expect(screen.queryByText("Could not record dispensing.")).not.toBeInTheDocument();
  });

  it("shows the new farm's own failure raised while the old farm's identical error is still closing", () => {
    const view = render(<Shell />);
    act(() => {
      toast.error("Could not record dispensing.");
    });
    flush();
    session.farmId = 4;
    view.rerender(<Shell />);
    // The fence's dismissal has not played out yet when the next farm's
    // request fails with the same words.
    act(() => {
      toast.error("Could not record dispensing.");
    });
    settleDismissal();
    settleDismissal();
    expect(screen.getAllByText("Could not record dispensing.")).toHaveLength(1);
  });

  it("closes nothing when a session arrives", () => {
    session.user = null;
    session.farmId = null;
    const view = render(<Shell />);
    act(() => {
      toast.error("Wrong PIN.");
    });
    flush();
    session.user = { id: 7 };
    session.farmId = 3;
    view.rerender(<Shell />);
    settleDismissal();
    expect(screen.getByText("Wrong PIN.")).toBeInTheDocument();
  });
});
