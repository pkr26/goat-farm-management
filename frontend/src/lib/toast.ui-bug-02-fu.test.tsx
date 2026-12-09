/**
 * ui-bug-02-fu (D1): a failure the person has since put right closes by
 * itself.
 *
 * Error toasts stay until closed, and one Toaster serves every route. A save
 * that failed on a signal drop and then worked on the next try still read
 * "Something went wrong" once the 4 s confirmation had gone, and on the
 * feeding page people entered the feed again. A save surface now names the
 * action with a `scope`: a success (or info, warning, plain toast) of that
 * scope closes the action's open errors first. Errors without a scope, or of
 * another action, stay.
 */

import { act, renderHook, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { Toaster } from "@/components/ui/sonner";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { toast, useActionToast } from "@/lib/toast";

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

function advance(ms: number) {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
}

/** sonner publishes on a timer, closes through animation frames and unmounts
 *  a closed toast 200 ms later: step in small slices so each commit can
 *  schedule the next. */
function settle(total = 1_000, step = 25) {
  for (let elapsed = 0; elapsed < total; elapsed += step) advance(step);
}

function errorToasts(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[data-sonner-toast][data-type="error"]'));
}

function shown(text: string): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>("[data-sonner-toast]")).filter(
    (item) => item.textContent?.includes(text) ?? false,
  );
}

describe("toast scopes (ui-bug-02-fu)", () => {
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
    });
    settle(1_000);
    vi.useRealTimers();
  });

  it("closes a scope's error when the same action then succeeds, running its onDismiss once", () => {
    const onDismiss = vi.fn();
    render(<Toaster />);
    act(() => {
      toast.error("Something went wrong", { scope: "feeding:dispense", onDismiss });
    });
    settle(200);
    expect(errorToasts()).toHaveLength(1);

    act(() => {
      toast.success("12.0 kg recorded.", { scope: "feeding:dispense" });
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(0);
    expect(screen.getByText("12.0 kg recorded.")).toBeInTheDocument();
    expect(onDismiss).toHaveBeenCalledTimes(1);

    // Nothing is left behind: the success times out, and no error comes back.
    settle(6_000, 250);
    expect(document.querySelectorAll("[data-sonner-toast]")).toHaveLength(0);
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it("leaves the error open for a success of another scope, or of none", () => {
    render(<Toaster />);
    act(() => {
      toast.error("This duty is already closed.", { scope: "task:7" });
    });
    settle(200);

    act(() => {
      toast.success("Marked done.", { scope: "task:8" });
      toast.success("Weight saved.");
    });
    settle(6_000, 250);
    expect(errorToasts()).toHaveLength(1);
    expect(shown("This duty is already closed.")).toHaveLength(1);
  });

  it("keeps the same sentence from two scopes as two toasts, and a success closes only its own", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Something went wrong", { scope: "task:7" });
    });
    settle(200);
    act(() => {
      toast.error("Something went wrong", { scope: "task:8" });
    });
    settle(500);
    expect(shown("Something went wrong")).toHaveLength(2);

    act(() => {
      toast.success("Marked done.", { scope: "task:8" });
    });
    settle(1_000);
    expect(shown("Something went wrong")).toHaveLength(1);
    expect(errorToasts()).toHaveLength(1);
  });

  it("leaves an unscoped error open when a scoped success arrives", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Feed stock could not load.");
      toast.error("Something went wrong", { scope: "inventory:add:4" });
    });
    settle(200);
    act(() => {
      toast.success("Stock added.", { scope: "inventory:add:4" });
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(1);
    expect(shown("Feed stock could not load.")).toHaveLength(1);
  });

  it("still folds a repeat of the same scoped failure into one toast", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Something went wrong", { scope: "task:7" });
    });
    settle(200);
    act(() => {
      toast.error("Something went wrong", { scope: "task:7" });
    });
    settle(1_000);
    expect(shown("Something went wrong")).toHaveLength(1);

    act(() => {
      toast.success("Marked done.", { scope: "task:7" });
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(0);
  });

  it("closes every open error of the scope, rich and plain, with info, warning and plain toasts too", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Could not save.", { scope: "a" });
      toast.error("Upload failed.", { scope: "a", action: { label: "Retry", onClick: vi.fn() } });
      toast.error("Could not save.", { scope: "b" });
      toast.error("Could not save.", { scope: "c" });
      toast.error("Could not save.", { scope: "d" });
    });
    settle(200);
    expect(errorToasts()).toHaveLength(5);

    act(() => {
      toast.info("Saved on this tablet.", { scope: "a" });
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(3);
    expect(shown("Upload failed.")).toHaveLength(0);

    act(() => {
      toast.warning("Stock is low.", { scope: "b" });
      toast.message("Noted.", { scope: "c" });
      toast("Plain note.", { scope: "d" });
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(0);
  });

  it("forgets an error the person closed, so a later success has nothing to close", () => {
    const onDismiss = vi.fn();
    render(<Toaster />);
    act(() => {
      toast.error("Something went wrong", { scope: "task:7", onDismiss });
    });
    settle(200);
    act(() => {
      toast.dismiss();
    });
    settle(1_000);
    expect(onDismiss).toHaveBeenCalledTimes(1);

    act(() => {
      toast.success("Marked done.", { scope: "task:7" });
    });
    settle(1_000);
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it("never hands the scope to sonner", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Something went wrong", { scope: "task:7" });
      toast.success("Marked done.", { scope: "task:8" });
    });
    settle(200);
    for (const item of toast.getHistory()) expect(item).not.toHaveProperty("scope");
  });

  it("useActionToast binds both tones to one scope", () => {
    render(<Toaster />);
    const { result } = renderHook(({ scope }) => useActionToast(scope), {
      initialProps: { scope: "feeding:ration:BREEDING" },
    });
    act(() => {
      result.current.error("Something went wrong");
      toast.error("Something went wrong", { scope: "feeding:ration:RESTING" });
    });
    settle(500);
    expect(errorToasts()).toHaveLength(2);

    act(() => {
      result.current.success("Ration saved.");
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(1);
  });
});

/** R2: the toaster's landmark name follows the reader's language. */
describe("toaster region name (ui-bug-02-fu R2)", () => {
  afterEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  function region(): HTMLElement {
    const section = document.querySelector<HTMLElement>('section[aria-live="polite"]');
    if (!section) throw new Error("the toaster has no live region");
    return section;
  }

  it("reads 'నోటిఫికేషన్లు' in the Telugu app", () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    render(
      <LanguageProvider>
        <Toaster />
      </LanguageProvider>,
    );
    expect(region().getAttribute("aria-label")).toMatch(/^నోటిఫికేషన్లు /);
  });

  it("reads 'Notifications' in English", () => {
    render(<Toaster />);
    expect(region().getAttribute("aria-label")).toMatch(/^Notifications /);
  });
});
