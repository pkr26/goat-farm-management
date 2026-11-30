/**
 * UI-068 (ui-bug-02): an error toast must look like an error and stay until
 * the person closes it.
 *
 * sonner injects its own unlayered stylesheet, which beat the Tailwind token
 * classes the Toaster used to pass, so success and error rendered alike; and
 * errors vanished after sonner's 4 s default. jsdom cannot evaluate that
 * cascade (the Playwright spec e2e/toasts-and-error-states.spec.ts measures
 * the computed colours and font size), so this pins what the cascade reads:
 * each toast's tone hook, sonner's rich-colour switch, and the per-type
 * variables the Toaster maps to the app's tokens.
 */

import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { Toaster } from "@/components/ui/sonner";
import { ERROR_TOAST_DEFAULTS, toast } from "@/lib/toast";

beforeAll(() => {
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

/** sonner publishes through setTimeout and dismisses through rAF. */
function flush(ms = 50) {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
}

function toastItem(text: string): HTMLElement {
  const item = screen.getByText(text).closest<HTMLElement>("[data-sonner-toast]");
  if (!item) throw new Error(`no toast holds "${text}"`);
  return item;
}

function toneOf(item: HTMLElement): string | null {
  return item.querySelector("[data-tone]")?.getAttribute("data-tone") ?? null;
}

function toaster(): HTMLElement {
  const region = document.querySelector<HTMLElement>("[data-sonner-toaster]");
  if (!region) throw new Error("no toaster region is rendered");
  return region;
}

describe("toast tones and lifetimes", () => {
  beforeEach(() => {
    vi.useFakeTimers({
      toFake: [
        "setTimeout",
        "clearTimeout",
        "setInterval",
        "clearInterval",
        "requestAnimationFrame",
        "cancelAnimationFrame",
        "Date",
      ],
    });
  });

  afterEach(() => {
    act(() => {
      toast.dismiss();
      vi.advanceTimersByTime(1_000);
    });
    vi.useRealTimers();
  });

  it("gives success and error different tones and different colour variables", () => {
    render(<Toaster />);
    act(() => {
      toast.success("Weight saved");
      toast.error("Weight not saved");
    });
    flush();

    const success = toastItem("Weight saved");
    const error = toastItem("Weight not saved");
    expect(toneOf(success)).toBe("success");
    expect(toneOf(error)).toBe("error");

    // sonner colours a typed toast only with rich colours on; each type then
    // reads its own --<type>-bg/-border/-text, which the Toaster maps to the
    // app's semantic tokens on the region.
    expect(success).toHaveAttribute("data-rich-colors", "true");
    expect(error).toHaveAttribute("data-rich-colors", "true");
    const region = toaster().style;
    for (const part of ["bg", "border", "text"]) {
      const ok = region.getPropertyValue(`--success-${part}`);
      const bad = region.getPropertyValue(`--error-${part}`);
      expect(ok, `--success-${part}`).toMatch(/var\(--success/);
      expect(bad, `--error-${part}`).toMatch(/var\(--destructive/);
      expect(bad).not.toBe(ok);
    }
  });

  it("keeps an error on screen past 10 s until its close button is pressed", () => {
    render(<Toaster />);
    act(() => {
      toast.success("Dispensing recorded.");
      toast.error("Dispensing not recorded.");
    });
    flush();
    expect(screen.getByText("Dispensing recorded.")).toBeInTheDocument();

    flush(10_000);
    flush(1_000);
    // Success keeps sonner's short lifetime; the error does not time out.
    expect(screen.queryByText("Dispensing recorded.")).not.toBeInTheDocument();
    const error = toastItem("Dispensing not recorded.");

    fireEvent.click(within(error).getByRole("button", { name: "Close" }));
    flush(1_000);
    expect(screen.queryByText("Dispensing not recorded.")).not.toBeInTheDocument();
  });

  it("names the close button in the reader's language", () => {
    document.documentElement.lang = "en";
    render(<Toaster />);
    act(() => {
      toast.error("Upload failed");
    });
    flush();
    expect(within(toastItem("Upload failed")).getByRole("button", { name: "Close" })).toBeInTheDocument();
  });

  it("raises a repeated error once instead of stacking copies to close", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Could not save.");
      toast.error("Could not save.");
    });
    flush();
    expect(screen.getAllByText("Could not save.")).toHaveLength(1);

    // Once closed, the same failure raises a fresh toast again.
    fireEvent.click(within(toastItem("Could not save.")).getByRole("button", { name: "Close" }));
    flush(1_000);
    expect(screen.queryByText("Could not save.")).not.toBeInTheDocument();
    act(() => {
      toast.error("Could not save.");
    });
    flush();
    expect(screen.getAllByText("Could not save.")).toHaveLength(1);
  });

  // sonner keeps every id it has seen and plays a 200 ms exit after a close
  // (two animation frames more after toast.dismiss). An update under the
  // closing toast's id lands on the leaving toast and vanishes with it, so a
  // repeat raised in that moment must open a toast of its own.
  describe("a repeat raised while the previous one is closing", () => {
    /** Step in small slices so each commit can schedule the next. */
    function settle(total = 1_000, step = 25) {
      for (let elapsed = 0; elapsed < total; elapsed += step) flush(step);
    }

    it("shows after the close button, and the caller's own onDismiss still runs", () => {
      const onDismiss = vi.fn();
      render(<Toaster />);
      act(() => {
        toast.error("Dose not recorded.", { onDismiss });
      });
      settle(200);
      fireEvent.click(within(toastItem("Dose not recorded.")).getByRole("button", { name: "Close" }));
      expect(onDismiss).toHaveBeenCalledTimes(1);
      flush(25);
      act(() => {
        toast.error("Dose not recorded.");
      });
      settle(2_000);
      expect(screen.getAllByText("Dose not recorded.")).toHaveLength(1);
    });

    it("shows after toast.dismiss(id) before its frames run, and a late callback keeps the new one tracked", () => {
      render(<Toaster />);
      let first: string | number = "";
      let second: string | number = "";
      let third: string | number = "";
      act(() => {
        first = toast.error("Weight not saved.");
      });
      settle(200);
      act(() => {
        toast.dismiss(first);
        second = toast.error("Weight not saved.");
      });
      expect(second).not.toBe(first);
      // The first toast's onDismiss fires frames later; the new one must
      // still be the open copy that a further repeat replaces, not one left
      // beside the repeat for the person to close as well.
      settle(1_000);
      act(() => {
        third = toast.error("Weight not saved.");
      });
      settle(1_000);
      expect(third).not.toBe(second);
      expect(screen.getAllByText("Weight not saved.")).toHaveLength(1);
    });

    it("shows after toast.dismiss() of everything", () => {
      render(<Toaster />);
      act(() => {
        toast.error("Sale not saved.");
      });
      settle(200);
      act(() => {
        toast.dismiss();
      });
      flush(25);
      act(() => {
        toast.error("Sale not saved.");
      });
      settle(2_000);
      expect(screen.getAllByText("Sale not saved.")).toHaveLength(1);
    });

    it("shows after an auto-close the caller asked for, and the caller's onAutoClose still runs", () => {
      const onAutoClose = vi.fn();
      render(<Toaster />);
      act(() => {
        toast.error("Sync paused.", { duration: 1_000, onAutoClose });
      });
      settle(1_100);
      expect(onAutoClose).toHaveBeenCalledTimes(1);
      act(() => {
        toast.error("Sync paused.");
      });
      settle(2_000);
      expect(screen.getAllByText("Sync paused.")).toHaveLength(1);
    });

    it("shows after the toast's own action button closed it", () => {
      const retry = { label: "Retry", onClick: vi.fn() };
      render(<Toaster />);
      act(() => {
        toast.error("Upload failed.", { action: retry });
      });
      settle(200);
      fireEvent.click(within(toastItem("Upload failed.")).getByRole("button", { name: "Retry" }));
      flush(25);
      act(() => {
        toast.error("Upload failed.", { action: retry });
      });
      settle(2_000);
      expect(screen.getAllByText("Upload failed.")).toHaveLength(1);
    });
  });

  // sonner keeps an updated toast where it sits, shows only the front toast's
  // content (and none past the third), and its live region announces only an
  // added toast. A repeat must therefore enter at the front as a new toast,
  // as every failure did before errors persisted, and still leave one copy.
  describe("a repeat raised while its copy is still open", () => {
    function settle(total = 1_000, step = 25) {
      for (let elapsed = 0; elapsed < total; elapsed += step) flush(step);
    }

    function front(): HTMLElement | null {
      return document.querySelector<HTMLElement>('[data-sonner-toast][data-front="true"]');
    }

    /** Watches sonner's live region for toasts added to it. */
    function watchAnnouncements(): () => string[] {
      // The region is there before any toast; the list inside it is not.
      const region = document.querySelector('section[aria-live="polite"][aria-relevant~="additions"]');
      if (!region) throw new Error("the toaster has no polite live region for additions");
      const observer = new MutationObserver(() => undefined);
      observer.observe(region, { childList: true, subtree: true });
      return () => {
        const added = observer
          .takeRecords()
          .flatMap((record) => Array.from(record.addedNodes))
          .filter((node): node is HTMLElement => node instanceof HTMLElement)
          // The first toast arrives inside the list sonner adds with it.
          .flatMap((node) => [
            ...(node.matches("[data-sonner-toast]") ? [node] : []),
            ...Array.from(node.querySelectorAll<HTMLElement>("[data-sonner-toast]")),
          ])
          .map((node) => node.textContent ?? "");
        observer.disconnect();
        return added;
      };
    }

    it("comes to the front over a newer, different failure, as a toast the live region adds", () => {
      render(<Toaster />);
      act(() => {
        toast.error("Weight not saved.");
      });
      settle(200);
      act(() => {
        toast.error("Dose not recorded.");
      });
      settle(200);
      expect(front()).toHaveTextContent("Dose not recorded.");
      const earlier = toastItem("Weight not saved.");

      const announced = watchAnnouncements();
      act(() => {
        toast.error("Weight not saved.");
      });
      settle(1_000);

      expect(front()).toHaveTextContent("Weight not saved.");
      expect(front()).toHaveAttribute("data-type", "error");
      expect(earlier).not.toBeInTheDocument();
      expect(screen.getAllByText("Weight not saved.")).toHaveLength(1);
      expect(screen.getByText("Dose not recorded.")).toBeInTheDocument();
      expect(announced().filter((text) => text.includes("Weight not saved."))).toHaveLength(1);
    });

    it("is announced again even when its copy was already in front", () => {
      render(<Toaster />);
      act(() => {
        toast.error("Feed not dispensed.");
      });
      settle(200);
      const earlier = toastItem("Feed not dispensed.");

      const announced = watchAnnouncements();
      act(() => {
        toast.error("Feed not dispensed.");
      });
      settle(1_000);

      expect(earlier).not.toBeInTheDocument();
      expect(front()).toHaveTextContent("Feed not dispensed.");
      expect(screen.getAllByText("Feed not dispensed.")).toHaveLength(1);
      expect(announced().filter((text) => text.includes("Feed not dispensed."))).toHaveLength(1);
    });

    it("appears once, with no copy flashing in and out, when raised twice in the same moment", () => {
      render(<Toaster />);
      const announced = watchAnnouncements();
      act(() => {
        toast.error("Animals could not load.");
        toast.error("Animals could not load.");
      });
      flush(25);
      // Nothing was drawn between the two, so the repeat folds into the
      // first: one toast, never a second one leaving.
      expect(document.querySelectorAll("[data-sonner-toast]")).toHaveLength(1);
      settle(1_000);
      expect(screen.getAllByText("Animals could not load.")).toHaveLength(1);
      expect(announced().filter((text) => text.includes("Animals could not load."))).toHaveLength(1);
    });

    it("still comes to the front when a different toast was raised between the two in the same moment", () => {
      render(<Toaster />);
      act(() => {
        toast.error("Sale not saved.");
        toast.success("Weight saved.");
        toast.error("Sale not saved.");
      });
      settle(1_000);
      expect(front()).toHaveTextContent("Sale not saved.");
      expect(front()).toHaveAttribute("data-type", "error");
      expect(screen.getAllByText("Sale not saved.")).toHaveLength(1);
    });
  });

  it("folds only the same failure: a different description is its own toast", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Could not save.", { description: "Pen A is full." });
      toast.error("Could not save.", { description: "Pen B is full." });
      toast.error("Could not save.", { description: "Pen B is full." });
    });
    flush();
    expect(screen.getAllByText("Could not save.")).toHaveLength(2);
    expect(screen.getByText("Pen A is full.")).toBeInTheDocument();
    expect(screen.getAllByText("Pen B is full.")).toHaveLength(1);
  });

  it("lets a caller override the error defaults", () => {
    expect(ERROR_TOAST_DEFAULTS).toEqual({ duration: Number.POSITIVE_INFINITY, closeButton: true });
    render(<Toaster />);
    act(() => {
      toast.error("Short-lived", { duration: 2_000, closeButton: false });
    });
    flush();
    expect(within(toastItem("Short-lived")).queryByRole("button", { name: "Close" })).toBeNull();
    flush(3_000);
    expect(screen.queryByText("Short-lived")).not.toBeInTheDocument();
  });
});
