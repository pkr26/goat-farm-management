/**
 * duties-06, independent tester (round 1): the words of a back link
 * (lib/back-link.ts, UI-030), on destinations the implementer's table leaves
 * out: the tablet's other pages, trailing slashes and anchors, lookalike
 * module names, and the hook's promise that the words do not change under
 * the operator once shown.
 */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook } from "@testing-library/react";
import { type ReactNode } from "react";
import { describe, expect, it } from "vitest";

import { getAnimalProfileApiAnimalsAnimalIdGetQueryKey } from "@/api/generated/endpoints";
import { translate, type MessageKey } from "@/lib/i18n";

import { backLinkLabel, useBackLinkLabel } from "./back-link";

const t = (key: MessageKey, vars?: Record<string, string | number>) => translate("en", key, vars);

describe("backLinkLabel on the destinations the table leaves out", () => {
  it.each([
    ["/worker/offline", "Back to duties"],
    ["/worker?tab=today", "Back to duties"],
    ["/buckets?bucket=BREEDING", "Back to pens"],
    ["/buckets/", "Back to pens"],
    ["/purchases/?batch=7", "Back to batch #7"],
    ["/purchases?batch=7#animals", "Back to batch #7"],
    ["/purchases?offset=50&batch=7&batch=9", "Back to batch #7"],
    ["/animals/7#weights", "Back to #7"],
    ["/animals/07", "Back to #7"],
    ["/health/schedule/7?returnTo=%2Fanimals%2F7", "Back to health"],
    ["/screening", "Back"],
    ["/breeding?ultrasound_id=5", "Back"],
    ["/tasksx", "Back"],
    ["/healthy", "Back"],
    ["/animalsx/7", "Back"],
  ])("names %s '%s'", (href, label) => {
    expect(backLinkLabel(href, t)).toBe(label);
  });

  it("names the batch, never the animal, for a batch link that also carries an animal", () => {
    expect(backLinkLabel("/purchases?batch=5&animal=7", t, "D-101")).toBe("Back to batch #5");
  });

  it("never names another page after the tablet board's words", () => {
    for (const href of ["/workers", "/worker-tools", "/dashboard/worker"]) {
      expect(backLinkLabel(href, t)).not.toBe("Back to duties");
    }
  });
});

function profile(id: number, tag: string) {
  return { status: 200, data: { animal: { id, tag_number: tag } }, headers: new Headers() };
}

describe("useBackLinkLabel", () => {
  function wrapperFor(client: QueryClient) {
    return function Wrapper({ children }: { children: ReactNode }) {
      return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    };
  }

  it("is null without a destination", () => {
    const client = new QueryClient();
    const { result } = renderHook(() => useBackLinkLabel(null), { wrapper: wrapperFor(client) });
    expect(result.current).toBeNull();
  });

  it("keeps the tag it showed after the profile leaves the cache", () => {
    const client = new QueryClient();
    client.setQueryData(getAnimalProfileApiAnimalsAnimalIdGetQueryKey(7), profile(7, "D-101"));
    const { result, rerender } = renderHook(
      ({ href }: { href: string | null }) => useBackLinkLabel(href),
      { wrapper: wrapperFor(client), initialProps: { href: "/animals/7" } },
    );
    expect(result.current).toBe("Back to D-101");
    client.removeQueries();
    rerender({ href: "/animals/7" });
    expect(result.current).toBe("Back to D-101");
  });

  it("reads the tag again for a new destination", () => {
    const client = new QueryClient();
    client.setQueryData(getAnimalProfileApiAnimalsAnimalIdGetQueryKey(7), profile(7, "D-101"));
    client.setQueryData(getAnimalProfileApiAnimalsAnimalIdGetQueryKey(8), profile(8, "B-008"));
    const { result, rerender } = renderHook(
      ({ href }: { href: string | null }) => useBackLinkLabel(href),
      { wrapper: wrapperFor(client), initialProps: { href: "/animals/7" } },
    );
    expect(result.current).toBe("Back to D-101");
    rerender({ href: "/animals/8" });
    expect(result.current).toBe("Back to B-008");
    rerender({ href: "/buckets" });
    expect(result.current).toBe("Back to pens");
  });
});
