/**
 * duties-06 (UI-030): the words of a back link (lib/back-link.ts).
 *
 * The destination has already passed permittedAppPath; this only names it.
 * Each page a duty link or a herd tag link comes from has its own words, an
 * animal is named by the tag this tab has loaded for it (else its number),
 * and a page with no words of its own says 'Back', never another page's name.
 */

import { QueryClient } from "@tanstack/react-query";
import { beforeAll, describe, expect, it } from "vitest";

import { getAnimalProfileApiAnimalsAnimalIdGetQueryKey } from "@/api/generated/endpoints";
import { loadLanguageCatalog, translate, type MessageKey } from "@/lib/i18n";

import { backLinkLabel, cachedAnimalTag, returnAnimalId, returnBatchId } from "./back-link";

const t = (key: MessageKey, vars?: Record<string, string | number>) => translate("en", key, vars);
const tTe = (key: MessageKey, vars?: Record<string, string | number>) =>
  translate("te", key, vars);

beforeAll(async () => {
  await loadLanguageCatalog("te");
});

function profileResponse(id: number, tag: string) {
  return {
    status: 200,
    data: { animal: { id, tag_number: tag } },
    headers: new Headers(),
  };
}

describe("backLinkLabel", () => {
  it.each([
    ["/worker", "Back to duties"],
    ["/worker/login", "Back to duties"],
    ["/dashboard", "Back to dashboard"],
    ["/dashboard?range=90d", "Back to dashboard"],
    ["/tasks?tab=overdue", "Back to tasks"],
    ["/health", "Back to health"],
    ["/health/schedule/3?returnTo=%2Fhealth", "Back to health"],
    ["/buckets", "Back to pens"],
    ["/purchases?batch=12", "Back to batch #12"],
    ["/purchases?offset=50&batch=12", "Back to batch #12"],
    ["/animals", "Back to animals"],
    ["/animals?bucket=RESTING", "Back to animals"],
    ["/animals/new", "Back to animals"],
    ["/animals/7", "Back to #7"],
    ["/reports", "Back"],
    ["/purchases", "Back"],
    ["/purchases?batch=0", "Back"],
    ["/kidding", "Back"],
  ])("names %s '%s'", (href, label) => {
    expect(backLinkLabel(href, t)).toBe(label);
  });

  it("names an animal by the tag it is given", () => {
    expect(backLinkLabel("/animals/7", t, "D-101")).toBe("Back to D-101");
    expect(backLinkLabel("/animals/7?tab=health", t, "D-101")).toBe("Back to D-101");
  });

  it("never names a lookalike path as the module it imitates", () => {
    expect(backLinkLabel("/workers", t)).toBe("Back");
    expect(backLinkLabel("/dashboardx", t)).toBe("Back");
    expect(backLinkLabel("/bucketsx", t)).toBe("Back");
  });

  it("says each one in Telugu", () => {
    expect(backLinkLabel("/worker", tTe)).toBe("పనులకు తిరిగి");
    expect(backLinkLabel("/buckets", tTe)).toBe("దొడ్లకు తిరిగి");
    expect(backLinkLabel("/purchases?batch=12", tTe)).toBe("బ్యాచ్ #12కు తిరిగి");
    expect(backLinkLabel("/animals/7", tTe, "D-101")).toBe("D-101కు తిరిగి");
    expect(backLinkLabel("/reports", tTe)).toBe("వెనక్కి");
  });
});

describe("returnAnimalId and returnBatchId", () => {
  it("reads only a canonical positive id", () => {
    expect(returnAnimalId("/animals/7")).toBe(7);
    expect(returnAnimalId("/animals/7/")).toBe(7);
    expect(returnAnimalId("/animals/7?returnTo=%2Fbuckets")).toBe(7);
    expect(returnAnimalId("/animals/0")).toBeNull();
    expect(returnAnimalId("/animals/new")).toBeNull();
    expect(returnAnimalId("/animals/7/edit")).toBeNull();
    expect(returnAnimalId("/animals/9007199254740993")).toBeNull();
    expect(returnAnimalId("/breeding/7")).toBeNull();
    expect(returnBatchId("/purchases?batch=12")).toBe(12);
    expect(returnBatchId("/purchases?batch=1e2")).toBeNull();
    expect(returnBatchId("/animals?batch=12")).toBeNull();
  });
});

describe("cachedAnimalTag", () => {
  it("finds the tag in any cached profile of that animal, whatever its history page", () => {
    const client = new QueryClient();
    client.setQueryData(
      getAnimalProfileApiAnimalsAnimalIdGetQueryKey(7, { history_limit: 25, kids_offset: 50 }),
      profileResponse(7, "D-101"),
    );
    expect(cachedAnimalTag(client, 7)).toBe("D-101");
  });

  it("ignores other animals, failed reads and an empty cache", () => {
    const client = new QueryClient();
    expect(cachedAnimalTag(client, 7)).toBeNull();
    client.setQueryData(getAnimalProfileApiAnimalsAnimalIdGetQueryKey(70), profileResponse(70, "X-070"));
    client.setQueryData(getAnimalProfileApiAnimalsAnimalIdGetQueryKey(7, { history_limit: 1 }), {
      status: 404,
      data: { detail: "Animal not found" },
      headers: new Headers(),
    });
    expect(cachedAnimalTag(client, 7)).toBeNull();
  });
});
