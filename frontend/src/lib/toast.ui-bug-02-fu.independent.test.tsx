/**
 * ui-bug-02-fu (D1, R2), independent checks of lib/toast.ts with the real
 * Toaster.
 *
 * A failure toast closes when the same action later succeeds. These cases aim
 * at the edges the scope must get right: a scope that is only a prefix of
 * another, a success raised before the Toaster has drawn the failure, a new
 * failure right after a success (it must not fold into the closing copy), a
 * failure the person or the farm fence already closed, a caller's own toast
 * id, a hook whose scope changes, and the toaster's landmark name when the
 * language switches while it is on screen.
 */

import { act, render, renderHook, screen, fireEvent } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { dismissErrorToasts } from "@/components/toast-scope-fence";
import { Toaster } from "@/components/ui/sonner";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, useLanguage } from "@/lib/i18n";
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

/** sonner adds on a timer, closes through animation frames and unmounts a
 *  closed toast 200 ms later: step in small slices. */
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

describe("toast scopes, edge cases (ui-bug-02-fu independent)", () => {
  beforeEach(() => {
    vi.useFakeTimers({
      now: new Date("2026-12-06T06:30:00+05:30"),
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

  it("matches a scope exactly: Done on duty 7 never closes duty 70's refusal", () => {
    render(<Toaster />);
    act(() => {
      toast.error("This duty is already closed.", { scope: "task:70" });
    });
    settle(200);

    act(() => {
      toast.success("Marked done.", { scope: "task:7" });
    });
    settle(6_000, 250);
    expect(errorToasts()).toHaveLength(1);
    expect(shown("This duty is already closed.")).toHaveLength(1);
  });

  it("closes a failure the Toaster had not drawn yet when its success follows in the same moment", () => {
    const onDismiss = vi.fn();
    render(<Toaster />);
    act(() => {
      toast.error("Something went wrong", { scope: "feeding:entry:12", onDismiss });
      toast.success("Entry cancelled.", { scope: "feeding:entry:12" });
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(0);
    expect(screen.getByText("Entry cancelled.")).toBeInTheDocument();
    settle(6_000, 250);
    expect(errorToasts()).toHaveLength(0);
  });

  it("shows a new failure raised right after a success of the same scope, and keeps it", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Something went wrong", { scope: "task:7" });
    });
    settle(200);
    expect(errorToasts()).toHaveLength(1);

    // The success closes the old copy; a new refusal in the same moment must
    // not fold into that closing copy and vanish with it.
    act(() => {
      toast.success("Marked done.", { scope: "task:7" });
      toast.error("Something went wrong", { scope: "task:7" });
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(1);
    // Errors never time out: it is still there long after the success went.
    settle(8_000, 250);
    expect(errorToasts()).toHaveLength(1);
    expect(shown("Something went wrong")).toHaveLength(1);
  });

  it("closes the newest copy of a repeated failure, raised after a newer toast, and runs each onDismiss once", () => {
    const first = vi.fn();
    const second = vi.fn();
    render(<Toaster />);
    act(() => {
      toast.error("Something went wrong", { scope: "inventory:add:4", onDismiss: first });
    });
    settle(200);
    act(() => {
      toast.success("Marked done.", { scope: "task:8" });
    });
    settle(200);
    // The repeat replaces the copy behind the newer toast.
    act(() => {
      toast.error("Something went wrong", { scope: "inventory:add:4", onDismiss: second });
    });
    settle(1_000);
    expect(shown("Something went wrong")).toHaveLength(1);
    expect(first).toHaveBeenCalledTimes(1);

    act(() => {
      toast.success("Stock added.", { scope: "inventory:add:4" });
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(0);
    expect(first).toHaveBeenCalledTimes(1);
    expect(second).toHaveBeenCalledTimes(1);
  });

  it("forgets a failure the person closed with its close button", () => {
    const onDismiss = vi.fn();
    render(<Toaster />);
    act(() => {
      toast.error("Something went wrong", { scope: "finance:new", onDismiss });
    });
    settle(200);
    const close = errorToasts()[0]?.querySelector<HTMLButtonElement>("button[data-close-button]");
    expect(close).not.toBeNull();
    act(() => {
      if (close) fireEvent.click(close);
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(0);
    expect(onDismiss).toHaveBeenCalledTimes(1);

    act(() => {
      toast.success("Transaction saved.", { scope: "finance:new" });
    });
    settle(1_000);
    expect(onDismiss).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Transaction saved.")).toBeInTheDocument();
  });

  it("forgets failures the farm fence closed, so a later success of that scope closes nothing twice", () => {
    const onDismiss = vi.fn();
    render(<Toaster />);
    act(() => {
      toast.error("Something went wrong", { scope: "task:7", onDismiss });
      toast.error("Feed stock could not load.");
    });
    settle(200);
    expect(errorToasts()).toHaveLength(2);

    act(() => {
      dismissErrorToasts();
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(0);
    expect(onDismiss).toHaveBeenCalledTimes(1);

    act(() => {
      toast.success("Marked done.", { scope: "task:7" });
    });
    settle(1_000);
    expect(onDismiss).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Marked done.")).toBeInTheDocument();
  });

  it("closes a scoped failure raised with the caller's own id", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Upload failed.", { id: "photo-upload", scope: "screening:upload:3" });
    });
    settle(200);
    expect(errorToasts()).toHaveLength(1);

    act(() => {
      toast.success("Photo saved.", { scope: "screening:upload:3" });
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(0);
  });

  it("keeps a failure whose own id was reused by an unscoped error", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Upload failed.", { id: "photo-upload", scope: "screening:upload:3" });
    });
    settle(200);
    // The same id now reports a failure of no particular action.
    act(() => {
      toast.error("Upload failed again.", { id: "photo-upload" });
    });
    settle(200);
    act(() => {
      toast.success("Photo saved.", { scope: "screening:upload:3" });
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(1);
    expect(shown("Upload failed again.")).toHaveLength(1);
  });

  it("passes every other option of a plain toast to sonner, without the scope", () => {
    render(<Toaster />);
    act(() => {
      toast("Plain note.", { scope: "task:7", description: "Shown under the note." });
      toast.error("The scale did not answer.", {
        scope: "task:8",
        description: "Tap Retry.",
      });
    });
    settle(200);
    // sonner's history outlives each test: read the newest entries.
    const history = toast.getHistory();
    const plain = history.findLast((item) => "title" in item && item.title === "Plain note.");
    const failure = history.findLast(
      (item) => "title" in item && item.title === "The scale did not answer.",
    );
    expect(plain).toMatchObject({ description: "Shown under the note." });
    expect(failure).toMatchObject({ description: "Tap Retry.", type: "error" });
    expect(plain).not.toHaveProperty("scope");
    expect(failure).not.toHaveProperty("scope");
    expect(screen.getByText("Shown under the note.")).toBeInTheDocument();
  });

  it("rebinds useActionToast to a new scope: the old action's failure stays", () => {
    render(<Toaster />);
    const { result, rerender } = renderHook(({ scope }) => useActionToast(scope), {
      initialProps: { scope: "task:7" },
    });
    act(() => {
      result.current.error("Something went wrong");
    });
    settle(200);
    rerender({ scope: "task:8" });
    act(() => {
      result.current.success("Marked done.");
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(1);

    rerender({ scope: "task:7" });
    act(() => {
      result.current.success("Marked done.");
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(0);
  });
});

/** R2: the toaster's landmark name follows a language switch while mounted. */
describe("toaster region name follows a live language switch (ui-bug-02-fu R2 independent)", () => {
  afterEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  function region(): HTMLElement {
    const section = document.querySelector<HTMLElement>('section[aria-live="polite"]');
    if (!section) throw new Error("the toaster has no live region");
    return section;
  }

  function Switch() {
    const { setLanguage } = useLanguage();
    return (
      <>
        <button type="button" onClick={() => setLanguage("te")}>
          te
        </button>
        <button type="button" onClick={() => setLanguage("en")}>
          en
        </button>
      </>
    );
  }

  it("reads 'Notifications' in English and 'నోటిఫికేషన్లు' once the tablet is switched to Telugu", () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    render(
      <LanguageProvider>
        <Switch />
        <Toaster />
      </LanguageProvider>,
    );
    expect(region().getAttribute("aria-label")).toMatch(/^Notifications /);

    fireEvent.click(screen.getByRole("button", { name: "te" }));
    expect(region().getAttribute("aria-label")).toMatch(/^నోటిఫికేషన్లు /);
    expect(region().getAttribute("aria-label")).not.toContain("Notifications");

    fireEvent.click(screen.getByRole("button", { name: "en" }));
    expect(region().getAttribute("aria-label")).toMatch(/^Notifications /);
  });
});

describe("toast scopes, more edges (ui-bug-02-fu independent, round 3)", () => {
  beforeEach(() => {
    vi.useFakeTimers({
      now: new Date("2026-12-06T06:30:00+05:30"),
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

  it("treats an empty scope as no scope: an empty-scope success closes nothing", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Something went wrong", { scope: "" });
    });
    settle(200);
    act(() => {
      toast.success("Saved.", { scope: "" });
    });
    settle(6_000, 250);
    expect(errorToasts()).toHaveLength(1);
  });

  it("forgets a scoped failure that closed on its caller's own timer", () => {
    const onDismiss = vi.fn();
    const onAutoClose = vi.fn();
    render(<Toaster />);
    act(() => {
      toast.error("Upload paused.", {
        scope: "screening:upload:4",
        duration: 1_000,
        onDismiss,
        onAutoClose,
      });
    });
    settle(3_000);
    expect(errorToasts()).toHaveLength(0);
    expect(onAutoClose).toHaveBeenCalledTimes(1);

    act(() => {
      toast.success("Photo saved.", { scope: "screening:upload:4" });
    });
    settle(1_000);
    expect(onDismiss).not.toHaveBeenCalled();
    expect(screen.getByText("Photo saved.")).toBeInTheDocument();
  });

  it("settles a scope with toast.message as well", () => {
    const onDismiss = vi.fn();
    render(<Toaster />);
    act(() => {
      toast.error("Something went wrong", { scope: "kidding:12", onDismiss });
    });
    settle(200);
    act(() => {
      toast.message("Kidding recorded.", { scope: "kidding:12" });
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(0);
    expect(onDismiss).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Kidding recorded.")).toBeInTheDocument();
  });

  it("tracks scopes again after everything was closed at once", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Something went wrong", { scope: "task:7" });
      toast.error("Something went wrong", { scope: "task:8" });
    });
    settle(200);
    act(() => {
      toast.dismiss();
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(0);

    act(() => {
      toast.error("Something went wrong", { scope: "task:7" });
      toast.error("Something went wrong", { scope: "task:8" });
    });
    settle(200);
    expect(errorToasts()).toHaveLength(2);
    act(() => {
      toast.success("Marked done.", { scope: "task:7" });
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(1);
  });

  it("closes a scope's failure even when it is no longer the newest toast", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Something went wrong", { scope: "purchases:create:draft:1" });
    });
    settle(200);
    act(() => {
      toast.info("Feed stock refreshed.");
      toast.error("Feed stock could not load.");
      toast.success("Kidding recorded.", { scope: "kidding:12" });
    });
    settle(200);
    expect(errorToasts()).toHaveLength(2);

    act(() => {
      toast.success("Purchase batch created.", { scope: "purchases:create:draft:1" });
    });
    settle(1_000);
    expect(errorToasts()).toHaveLength(1);
    expect(shown("Feed stock could not load.")).toHaveLength(1);
  });
});
