/**
 * ui-bug-02-fu: the per-entry toast scope of a new-entry dialog
 * (lib/draft-scope.ts), and how it meets the toast wrapper's scopes.
 */

import { act, render, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { Toaster } from "@/components/ui/sonner";
import { useDraftScope } from "@/lib/draft-scope";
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

afterEach(async () => {
  act(() => {
    toast.dismiss();
  });
  await new Promise((resolve) => setTimeout(resolve, 400));
});

function errorToasts(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[data-sonner-toast][data-type="error"]'));
}

describe("useDraftScope", () => {
  it("keeps one scope for the entry until the dialog starts a new one", () => {
    const { result, rerender } = renderHook(() => useDraftScope("finance:new"));
    const first = result.current.current();
    expect(first).toMatch(/^finance:new:draft:\d+$/);
    rerender();
    expect(result.current.current()).toBe(first);

    act(() => result.current.renew());
    const second = result.current.current();
    expect(second).toMatch(/^finance:new:draft:\d+$/);
    expect(second).not.toBe(first);
    expect(result.current.current()).toBe(second);
  });

  it("never hands a scope to two dialogs, or to a page opened again", () => {
    const one = renderHook(() => useDraftScope("purchases:create"));
    const two = renderHook(() => useDraftScope("purchases:create"));
    const firstVisit = one.result.current.current();
    expect(two.result.current.current()).not.toBe(firstVisit);

    one.unmount();
    const again = renderHook(() => useDraftScope("purchases:create"));
    expect(again.result.current.current()).not.toBe(firstVisit);
  });

  it("starts a new entry when the dialog records for another action", () => {
    const { result, rerender } = renderHook(({ action }) => useDraftScope(action), {
      initialProps: { action: "inventory:add:3" },
    });
    const maize = result.current.current();
    rerender({ action: "inventory:add:4" });
    const bran = result.current.current();
    expect(bran).toMatch(/^inventory:add:4:draft:\d+$/);
    expect(bran).not.toBe(maize);
  });

  it("lets only the entry that failed settle its error", async () => {
    render(<Toaster />);
    const { result } = renderHook(() => useDraftScope("finance:new"));
    const failed = result.current.current();
    const onDismiss = vi.fn();
    act(() => {
      toast.error("Something went wrong", { scope: failed, onDismiss });
    });
    await waitFor(() => expect(errorToasts()).toHaveLength(1));

    // A new entry saved from a fresh dialog leaves the failure open.
    act(() => result.current.renew());
    act(() => {
      toast.success("Transaction saved.", { scope: result.current.current() });
    });
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(errorToasts()).toHaveLength(1);
    expect(onDismiss).not.toHaveBeenCalled();

    // The failed entry saved on a later try closes it.
    act(() => {
      toast.success("Transaction saved.", { scope: failed });
    });
    await waitFor(() => expect(errorToasts()).toHaveLength(0));
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });
});
