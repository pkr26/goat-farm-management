/**
 * ErrorState (ui-bug-02, UI-069): the load-failure state. It must never pass
 * for an EmptyState: it is announced (role=alert), carries the error tone as
 * a semantic hook, shows a warning icon (no-signal when the browser is
 * offline) instead of a domain icon, and offers its own touch-size Retry.
 */

import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ClipboardList } from "lucide-react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EmptyState } from "@/components/empty-state";
import { ErrorState } from "@/components/error-state";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";

const TOUCH = /(^|\s)(h-11|h-14)(\s|$)/;

afterEach(() => {
  vi.restoreAllMocks();
  window.localStorage.clear();
});

describe("ErrorState", () => {
  it("is an alert with the error tone, a warning icon and a 44px Retry", async () => {
    const onRetry = vi.fn();
    const user = userEvent.setup();
    render(<ErrorState title="Something went wrong" description="Could not load tasks." onRetry={onRetry} />);

    const alert = screen.getByRole("alert");
    expect(alert).toHaveAttribute("data-tone", "error");
    expect(alert).toHaveAttribute("data-variant", "panel");
    expect(alert).toHaveTextContent("Something went wrong");
    expect(alert).toHaveTextContent("Could not load tasks.");
    expect(alert.querySelector("svg.lucide-triangle-alert")).not.toBeNull();

    const retry = screen.getByRole("button", { name: "Retry" });
    expect(retry.className).toMatch(TOUCH);
    await user.click(retry);
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("is never confused with an empty state", () => {
    render(
      <>
        <EmptyState icon={ClipboardList} title="No duties right now" />
        <ErrorState title="Duties could not load" onRetry={() => {}} />
      </>,
    );
    // Only the failure is announced and toned; the empty state stays quiet.
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(screen.getByText("No duties right now").closest("[data-tone]")).toBeNull();
  });

  it("shows the no-signal icon while the browser is offline, and follows it back online", () => {
    const onLine = vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    render(<ErrorState title="Something went wrong" />);
    const alert = screen.getByRole("alert");
    expect(alert.querySelector("svg.lucide-wifi-off")).not.toBeNull();

    onLine.mockReturnValue(true);
    act(() => {
      window.dispatchEvent(new Event("online"));
    });
    expect(alert.querySelector("svg.lucide-wifi-off")).toBeNull();
    expect(alert.querySelector("svg.lucide-triangle-alert")).not.toBeNull();
  });

  it("takes an icon override, a custom Retry label, extra actions and the large tablet size", () => {
    render(
      <ErrorState
        icon={ClipboardList}
        title="Something went wrong"
        onRetry={() => {}}
        retryLabel="Retry feeding plan"
        retrySize="large"
      >
        <button type="button">Clear filters</button>
      </ErrorState>,
    );
    const alert = screen.getByRole("alert");
    expect(alert.querySelector("svg.lucide-clipboard-list")).not.toBeNull();
    expect(screen.getByRole("button", { name: "Retry feeding plan" })).toHaveClass("h-14");
    expect(screen.getByRole("button", { name: "Clear filters" })).toBeInTheDocument();
  });

  it("renders no Retry without a handler, and disables it on request", () => {
    const { rerender } = render(<ErrorState variant="inline" title="Something went wrong" />);
    expect(screen.getByRole("alert")).toHaveAttribute("data-variant", "inline");
    expect(screen.queryByRole("button")).toBeNull();

    rerender(<ErrorState variant="inline" title="Something went wrong" onRetry={() => {}} retryDisabled />);
    expect(screen.getByRole("button", { name: "Retry" })).toBeDisabled();
  });

  it("labels the built-in Retry in Telugu", () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    render(
      <LanguageProvider>
        <ErrorState title="ఏదో తప్పు జరిగింది." onRetry={() => {}} />
      </LanguageProvider>,
    );
    expect(screen.getByRole("button", { name: "మళ్ళీ ప్రయత్నించు" })).toBeInTheDocument();
  });
});
