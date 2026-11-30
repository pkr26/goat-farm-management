/**
 * ui-bug-02 independent verification (round 1): the app's toast wrapper.
 *
 * Error toasts now stay until closed and the same message is folded into one
 * open toast. These cases aim at what that can break: two different failures
 * must both stay readable, a caller's own id must keep working, a failure
 * closed by the session fence or by the person must come back when it
 * happens again, and the other tones must keep their short lifetime. The
 * close button must speak the reader's language.
 */

import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { Toaster } from "@/components/ui/sonner";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { toast } from "@/lib/toast";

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

/** sonner publishes through setTimeout, dismisses through rAF and unmounts a
 *  closed toast 200 ms later; step in small slices so each commit schedules
 *  the next. */
function settle(total = 1_000, step = 50) {
  for (let elapsed = 0; elapsed < total; elapsed += step) advance(step);
}

function toastItem(text: string): HTMLElement {
  const item = screen.getByText(text).closest<HTMLElement>("[data-sonner-toast]");
  if (!item) throw new Error(`no toast holds "${text}"`);
  return item;
}

function closeButtonOf(text: string, name = "Close"): HTMLElement {
  return within(toastItem(text)).getByRole("button", { name });
}

describe("toast wrapper (ui-bug-02 independent)", () => {
  beforeEach(() => {
    window.localStorage.clear();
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
    vi.setSystemTime(new Date("2026-11-27T06:30:00+05:30"));
  });

  afterEach(() => {
    act(() => {
      toast.dismiss();
    });
    settle(1_000);
    vi.useRealTimers();
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  it("keeps two different failures on screen for a minute, each closing on its own", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Dose not recorded.");
      toast.error("Weight not saved.");
    });
    settle(200);
    settle(60_000, 1_000);

    // Both stay: the fold is per message, never across different failures.
    expect(screen.getByText("Dose not recorded.")).toBeInTheDocument();
    expect(screen.getByText("Weight not saved.")).toBeInTheDocument();

    fireEvent.click(closeButtonOf("Dose not recorded."));
    settle();
    expect(screen.queryByText("Dose not recorded.")).not.toBeInTheDocument();
    expect(screen.getByText("Weight not saved.")).toBeInTheDocument();
  });

  it("keeps a caller's own id: a second error under it updates the one open toast", () => {
    render(<Toaster />);
    let first: string | number = "";
    let second: string | number = "";
    act(() => {
      first = toast.error("Upload 1 of 3 failed.", { id: "upload" });
    });
    settle(200);
    act(() => {
      second = toast.error("Upload 2 of 3 failed.", { id: "upload" });
    });
    settle(200);

    expect(first).toBe("upload");
    expect(second).toBe("upload");
    expect(screen.queryByText("Upload 1 of 3 failed.")).not.toBeInTheDocument();
    // The caller passed only an id, so the error defaults still apply.
    settle(15_000, 1_000);
    expect(closeButtonOf("Upload 2 of 3 failed.")).toBeInTheDocument();
  });

  it("returns an id that closes the error it raised", () => {
    render(<Toaster />);
    let id: string | number = "";
    act(() => {
      id = toast.error("Could not move the animal.");
    });
    settle(200);
    expect(screen.getByText("Could not move the animal.")).toBeInTheDocument();

    act(() => {
      toast.dismiss(id);
    });
    settle();
    expect(screen.queryByText("Could not move the animal.")).not.toBeInTheDocument();
  });

  it("shows the same failure again after a programmatic close (the session fence's path)", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Duty is not pending.");
    });
    settle(200);
    act(() => {
      for (const item of toast.getToasts()) {
        if ("type" in item && item.type === "error") toast.dismiss(item.id);
      }
    });
    settle();
    expect(screen.queryByText("Duty is not pending.")).not.toBeInTheDocument();

    act(() => {
      toast.error("Duty is not pending.");
    });
    settle(200);
    settle(10_000, 1_000);
    expect(screen.getAllByText("Duty is not pending.")).toHaveLength(1);
    expect(closeButtonOf("Duty is not pending.")).toBeInTheDocument();
  });

  it("shows the same failure again when it recurs right after the person closed it", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Could not save the feed record.");
    });
    settle(200);

    fireEvent.click(closeButtonOf("Could not save the feed record."));
    // The next attempt fails a moment later, before the closing toast has
    // finished its exit.
    advance(100);
    act(() => {
      toast.error("Could not save the feed record.");
    });
    settle(2_000);

    expect(screen.getAllByText("Could not save the feed record.")).toHaveLength(1);
  });

  it("keeps the short lifetime and no close button for success, info, warning and plain toasts", () => {
    render(<Toaster />);
    act(() => {
      toast.success("Weight saved.");
      toast.info("Saved on this tablet.");
      toast.warning("Stock is low.");
      toast("Plain note.");
    });
    settle(200);

    for (const text of ["Weight saved.", "Saved on this tablet.", "Stock is low.", "Plain note."]) {
      expect(within(toastItem(text)).queryByRole("button", { name: "Close" })).toBeNull();
    }
    settle(5_000);
    for (const text of ["Weight saved.", "Saved on this tablet.", "Stock is low.", "Plain note."]) {
      expect(screen.queryByText(text)).not.toBeInTheDocument();
    }
  });

  it("marks only the error toast with the error tone; the other tones keep their own", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Refused.");
      toast.warning("Careful.");
      toast.info("FYI.");
      toast.success("Done.");
    });
    settle(200);

    const tones = ["Refused.", "Careful.", "FYI.", "Done."].map((text) => {
      const item = toastItem(text);
      return [item.getAttribute("data-type"), item.querySelector("[data-tone]")?.getAttribute("data-tone")];
    });
    expect(tones).toEqual([
      ["error", "error"],
      ["warning", "warning"],
      ["info", "info"],
      ["success", "success"],
    ]);
    expect(document.querySelectorAll('[data-sonner-toast] [data-tone="error"]')).toHaveLength(1);
  });

  it("keeps a non-text error (a rich message) on screen with a close button", () => {
    render(<Toaster />);
    act(() => {
      toast.error(<span>Rich failure</span>);
    });
    settle(200);
    settle(12_000, 1_000);
    expect(closeButtonOf("Rich failure")).toBeInTheDocument();
  });

  it("names the close button in Telugu inside the Telugu app", () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    render(
      <LanguageProvider>
        <Toaster />
      </LanguageProvider>,
    );
    settle(200);
    act(() => {
      toast.error("పని నమోదు కాలేదు.");
    });
    settle(200);

    const item = toastItem("పని నమోదు కాలేదు.");
    expect(within(item).getByRole("button", { name: "మూసివేయి" })).toBeInTheDocument();
    expect(within(item).queryByRole("button", { name: "Close" })).toBeNull();
  });
});

/**
 * Round 2. The fold now reaches only an OPEN error, so a repeat never lands
 * on a closing toast. These cases aim at the open-but-out-of-sight toast:
 * sonner stacks the newest toast in front and hides the content of every
 * toast behind it (its CSS sets opacity 0 on the children of
 * [data-expanded=false][data-front=false], and on the whole toast past the
 * third), and an update keeps a toast where it is. Before this change every
 * toast.error opened a new toast at the front.
 */
describe("toast wrapper (ui-bug-02 independent, round 2)", () => {
  beforeEach(() => {
    window.localStorage.clear();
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
    vi.setSystemTime(new Date("2026-11-27T06:30:00+05:30"));
  });

  afterEach(() => {
    act(() => {
      toast.dismiss();
    });
    settle(1_000);
    vi.useRealTimers();
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  function frontToast(): HTMLElement | null {
    return document.querySelector<HTMLElement>('[data-sonner-toast][data-front="true"]');
  }

  /** Toasts holding this text that sonner actually shows (in the stack, not leaving). */
  function shownToasts(text: string): HTMLElement[] {
    return screen
      .queryAllByText(text)
      .map((node) => node.closest<HTMLElement>("[data-sonner-toast]"))
      .filter(
        (item): item is HTMLElement =>
          item !== null &&
          item.getAttribute("data-visible") === "true" &&
          item.getAttribute("data-removed") === "false",
      );
  }

  it("brings a repeated failure to the front when a newer confirmation sits on top of the open one", () => {
    render(<Toaster />);
    // Duty 1 is refused; the worker leaves the error open and carries on.
    act(() => {
      toast.error("This duty is already closed.");
    });
    settle(200);
    // Duty 2 saves: its confirmation goes on top.
    act(() => {
      toast.success("Marked done.");
    });
    settle(200);
    expect(frontToast()).toHaveTextContent("Marked done.");

    // Duty 3 is refused for the same reason while the confirmation is still
    // on top. The failure must be what the worker sees, not "Marked done.".
    act(() => {
      toast.error("This duty is already closed.");
    });
    settle(200);

    const front = frontToast();
    expect(front).toHaveTextContent("This duty is already closed.");
    expect(front).toHaveAttribute("data-type", "error");
  });

  it("shows a repeated failure whose open toast had been pushed out of the visible stack", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Dose not recorded.");
    });
    settle(100);
    for (const text of ["Weight not saved.", "Sale not saved.", "Move not saved."]) {
      act(() => {
        toast.error(text);
      });
      settle(100);
    }
    // Three newer errors are open, so sonner hides the oldest one entirely.
    expect(toastItem("Dose not recorded.")).toHaveAttribute("data-visible", "false");

    act(() => {
      toast.error("Dose not recorded.");
    });
    settle(1_000);

    expect(shownToasts("Dose not recorded.")).toHaveLength(1);
    expect(frontToast()).toHaveTextContent("Dose not recorded.");
  });

  it("still leaves one toast to close when the same failure repeats while it is in front", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Feed record not saved.");
    });
    settle(200);
    act(() => {
      toast.error("Feed record not saved.");
    });
    settle(1_000);

    expect(screen.getAllByText("Feed record not saved.")).toHaveLength(1);
    expect(frontToast()).toHaveTextContent("Feed record not saved.");
    fireEvent.click(closeButtonOf("Feed record not saved."));
    settle();
    expect(screen.queryByText("Feed record not saved.")).not.toBeInTheDocument();
  });

  it("runs the caller's onDismiss exactly once, whether the person or the code closes the error", () => {
    const byPerson = vi.fn();
    const byCode = vi.fn();
    render(<Toaster />);
    let codeId: string | number = "";
    act(() => {
      toast.error("Kid weight not saved.", { onDismiss: byPerson });
      codeId = toast.error("Doe weight not saved.", { onDismiss: byCode });
    });
    settle(200);

    fireEvent.click(closeButtonOf("Kid weight not saved."));
    act(() => {
      toast.dismiss(codeId);
    });
    settle();

    expect(byPerson).toHaveBeenCalledTimes(1);
    expect(byCode).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Kid weight not saved.")).not.toBeInTheDocument();
    expect(screen.queryByText("Doe weight not saved.")).not.toBeInTheDocument();
  });

  it("never folds an error whose description is not plain text", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Could not save.", { description: <span>Pen A is full.</span> });
      toast.error("Could not save.", { description: <span>Pen B is full.</span> });
    });
    settle(200);

    expect(screen.getAllByText("Could not save.")).toHaveLength(2);
    expect(screen.getByText("Pen A is full.")).toBeInTheDocument();
    expect(screen.getByText("Pen B is full.")).toBeInTheDocument();
  });

  it("keeps one failure folding while a different failure is closed, and after an unknown id is dismissed", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Stock not updated.");
      toast.error("Recipe not saved.");
    });
    settle(200);
    fireEvent.click(closeButtonOf("Recipe not saved."));
    act(() => {
      toast.dismiss("no-such-toast");
    });
    settle();

    act(() => {
      toast.error("Stock not updated.");
    });
    settle(1_000);
    expect(screen.getAllByText("Stock not updated.")).toHaveLength(1);
    expect(screen.queryByText("Recipe not saved.")).not.toBeInTheDocument();
  });

  it("closes every open error with toast.dismiss(0), as sonner treats 0 as no id, and shows the next one", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Batch not opened.");
    });
    settle(200);
    act(() => {
      toast.dismiss(0);
    });
    flushFrames();
    act(() => {
      toast.error("Batch not opened.");
    });
    settle(2_000);
    expect(shownToasts("Batch not opened.")).toHaveLength(1);
  });

  it("leaves plain, info and warning toasts unwrapped: a repeat of each still opens its own toast", () => {
    render(<Toaster />);
    act(() => {
      toast.info("Saved on this tablet.");
      toast.info("Saved on this tablet.");
      toast.warning("Stock is low.");
      toast.warning("Stock is low.");
    });
    settle(200);
    expect(screen.getAllByText("Saved on this tablet.")).toHaveLength(2);
    expect(screen.getAllByText("Stock is low.")).toHaveLength(2);
  });
});

/** One animation frame and a tick, as sonner's dismiss path schedules them. */
function flushFrames() {
  advance(20);
}

/**
 * Round 3. A repeat now closes the open copy and enters at the front under a
 * fresh id; only a repeat raised before the Toaster drew the first one folds
 * into it. These cases aim at what a close-and-replace can leave behind: a
 * replaced copy that never leaves (so the person closes the visible one and
 * an older identical one surfaces), a repeat that lands just after the first
 * draw or between animation frames, retries interleaved with confirmations, a
 * stack the person holds open, a failure raised before the Toaster mounted,
 * and the Telugu close label on the replacing copy.
 */
describe("toast wrapper (ui-bug-02 independent, round 3)", () => {
  beforeEach(() => {
    window.localStorage.clear();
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
    vi.setSystemTime(new Date("2026-11-27T06:30:00+05:30"));
  });

  afterEach(() => {
    act(() => {
      toast.dismiss();
    });
    settle(1_000);
    vi.useRealTimers();
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  function allToasts(): HTMLElement[] {
    return Array.from(document.querySelectorAll<HTMLElement>("[data-sonner-toast]"));
  }

  function frontToast(): HTMLElement | null {
    return document.querySelector<HTMLElement>('[data-sonner-toast][data-front="true"]');
  }

  /** Every toast in the page holding this title, leaving or not. */
  function copiesOf(text: string): HTMLElement[] {
    return allToasts().filter((item) => item.querySelector("[data-title]")?.textContent === text);
  }

  it.each([1, 16, 120, 450])(
    "leaves one copy, in front, when the failure repeats %i ms after it was drawn",
    (gap) => {
      render(<Toaster />);
      act(() => {
        toast.error("Weight not saved.");
      });
      advance(1); // the Toaster draws it
      expect(copiesOf("Weight not saved.")).toHaveLength(1);
      advance(gap);
      act(() => {
        toast.error("Weight not saved.");
      });
      settle(1_000);

      // The replaced copy has left the page; nothing older is waiting behind.
      const copies = copiesOf("Weight not saved.");
      expect(copies).toHaveLength(1);
      expect(copies[0]).toHaveAttribute("data-front", "true");
      expect(copies[0]).toHaveAttribute("data-removed", "false");
      expect(allToasts()).toHaveLength(1);
    },
  );

  it("ends a burst of eight failed retries as one copy, and closing it leaves nothing behind", () => {
    render(<Toaster />);
    for (let attempt = 0; attempt < 8; attempt += 1) {
      act(() => {
        toast.error("Dose not recorded.");
      });
      advance(30);
    }
    settle(1_000);
    expect(copiesOf("Dose not recorded.")).toHaveLength(1);

    // The person closes the one copy they can see: no older identical copy
    // may surface in its place.
    fireEvent.click(closeButtonOf("Dose not recorded."));
    settle(1_000);
    expect(copiesOf("Dose not recorded.")).toHaveLength(0);
    expect(allToasts()).toHaveLength(0);
  });

  it("puts the refusal in front after every retry while confirmations land between them", () => {
    render(<Toaster />);
    for (let duty = 1; duty <= 3; duty += 1) {
      act(() => {
        toast.error("This duty is already closed.");
      });
      settle(150);
      expect(frontToast()).toHaveTextContent("This duty is already closed.");
      expect(frontToast()).toHaveAttribute("data-type", "error");
      act(() => {
        toast.success(`Marked done (${duty}).`);
      });
      settle(150);
      expect(frontToast()).toHaveTextContent(`Marked done (${duty}).`);
    }
    act(() => {
      toast.error("This duty is already closed.");
    });
    settle(150);
    expect(frontToast()).toHaveTextContent("This duty is already closed.");

    // Once the confirmations time out, one refusal is left to close.
    settle(6_000);
    expect(copiesOf("This duty is already closed.")).toHaveLength(1);
    expect(allToasts()).toHaveLength(1);
  });

  it("brings a repeat to the front while the person holds the stack open", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Feed record not saved.");
    });
    settle(200);
    act(() => {
      toast.success("Dispensing recorded.");
    });
    settle(200);
    const region = document.querySelector<HTMLElement>("[data-sonner-toaster]");
    expect(region).not.toBeNull();
    fireEvent.mouseEnter(region as HTMLElement);
    settle(100);
    expect(frontToast()).toHaveAttribute("data-expanded", "true");

    act(() => {
      toast.error("Feed record not saved.");
    });
    settle(600);
    expect(frontToast()).toHaveTextContent("Feed record not saved.");
    const live = copiesOf("Feed record not saved.").filter(
      (item) => item.getAttribute("data-removed") === "false",
    );
    expect(live).toHaveLength(1);
    fireEvent.mouseLeave(region as HTMLElement);
    settle(6_000);
    expect(copiesOf("Feed record not saved.")).toHaveLength(1);
  });

  it("shows a failure raised before the Toaster mounted once it happens again", () => {
    // Nobody was listening: the first raise reached no Toaster.
    act(() => {
      toast.error("Could not load the roster.");
    });
    settle(200);
    render(<Toaster />);
    settle(200);
    expect(copiesOf("Could not load the roster.")).toHaveLength(0);

    act(() => {
      toast.error("Could not load the roster.");
    });
    settle(1_000);
    const copies = copiesOf("Could not load the roster.");
    expect(copies).toHaveLength(1);
    expect(copies[0]).toHaveAttribute("data-type", "error");
    expect(within(copies[0]).getByRole("button", { name: "Close" })).toBeInTheDocument();
  });

  it("keeps the Telugu close label and a single copy when a Telugu failure repeats", () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    render(
      <LanguageProvider>
        <Toaster />
      </LanguageProvider>,
    );
    settle(200);
    act(() => {
      toast.error("మోతాదు నమోదు కాలేదు.");
    });
    settle(200);
    act(() => {
      toast.success("పని పూర్తయింది.");
    });
    settle(200);
    act(() => {
      toast.error("మోతాదు నమోదు కాలేదు.");
    });
    settle(1_000);

    const copies = copiesOf("మోతాదు నమోదు కాలేదు.");
    expect(copies).toHaveLength(1);
    expect(copies[0]).toHaveAttribute("data-front", "true");
    expect(within(copies[0]).getByRole("button", { name: "మూసివేయి" })).toBeInTheDocument();
  });

  it("brings a repeated failure with its description to the front, keeping the description", () => {
    render(<Toaster />);
    act(() => {
      toast.error("Sale not recorded.", { description: "The buyer's weight slip is missing." });
    });
    settle(200);
    act(() => {
      toast.success("Weight saved.");
    });
    settle(200);
    act(() => {
      toast.error("Sale not recorded.", { description: "The buyer's weight slip is missing." });
    });
    settle(1_000);

    const front = frontToast();
    expect(front).toHaveTextContent("Sale not recorded.");
    expect(front).toHaveTextContent("The buyer's weight slip is missing.");
    expect(copiesOf("Sale not recorded.")).toHaveLength(1);
  });
});
