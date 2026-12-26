/**
 * What a "Back to …" link says (duties-06, UI-030).
 *
 * Duty links (the tablet board, the duty board, the dashboard) and herd tag
 * links (the pens board, a purchase batch, an animal's offspring, dam and
 * sire) carry ?returnTo= with the page they came from. A page shows a back
 * link to it, named for that page. The destination has already passed
 * permittedAppPath, so it is an app path the viewer may open; this module only
 * names it. A destination with no words of its own says 'Back', never the name
 * of another page.
 */

import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useMemo } from "react";

import {
  getAnimalProfileApiAnimalsAnimalIdGetQueryKey,
  type animalProfileApiAnimalsAnimalIdGetResponse,
} from "@/api/generated/endpoints";
import { useT, type TFn } from "@/lib/i18n";

const ORIGIN = "https://goatfarm.invalid";

/** A positive safe integer spelled in decimal digits, or null. */
function positiveId(raw: string | null | undefined): number | null {
  if (!raw || !/^\d+$/.test(raw)) return null;
  const value = Number(raw);
  return Number.isSafeInteger(value) && value > 0 ? value : null;
}

/** The animal a return destination such as `/animals/7` names, or null for
 * any other page (`/animals`, `/animals/new`). */
export function returnAnimalId(href: string): number | null {
  const path = href.split(/[?#]/, 1)[0] ?? "";
  const match = /^\/animals\/([^/]+)\/?$/.exec(path);
  return match ? positiveId(match[1]) : null;
}

/** The purchase batch a `/purchases?batch=12` destination reopens, or null. */
export function returnBatchId(href: string): number | null {
  const url = new URL(href, ORIGIN);
  if (url.pathname !== "/purchases" && url.pathname !== "/purchases/") return null;
  return positiveId(url.searchParams.get("batch"));
}

/** The tag of animal `id` from any profile of it this tab has already loaded
 * (on any page of its history), or null. The cache holds only the current
 * farm's records: a farm switch clears it. */
export function cachedAnimalTag(queryClient: QueryClient, id: number): string | null {
  const [root] = getAnimalProfileApiAnimalsAnimalIdGetQueryKey(id);
  const cached = queryClient.getQueriesData<animalProfileApiAnimalsAnimalIdGetResponse>({
    queryKey: [root],
  });
  for (const [, response] of cached) {
    if (response?.status === 200 && response.data.animal.id === id) {
      return response.data.animal.tag_number;
    }
  }
  return null;
}

/** The words of the back link to `href`. `animalTag` names an animal
 * destination; without it the animal goes by its number ('#7'), as the
 * profile's dam and sire links show it. */
export function backLinkLabel(href: string, t: TFn, animalTag: string | null = null): string {
  const path = href.split(/[?#]/, 1)[0] ?? "";
  const under = (root: string) => path === root || path.startsWith(`${root}/`);
  if (under("/worker")) return t("nav.back.duties");
  if (under("/dashboard")) return t("animalDetail.back.dashboard");
  if (under("/tasks")) return t("animalDetail.back.tasks");
  if (under("/health")) return t("animalDetail.back.health");
  if (under("/buckets")) return t("nav.back.pens");
  const batchId = returnBatchId(href);
  if (batchId !== null) return t("nav.back.batch", { id: batchId });
  const animalId = returnAnimalId(href);
  if (animalId !== null) return t("nav.back.animal", { tag: animalTag ?? `#${animalId}` });
  if (under("/animals")) return t("animalDetail.back.animals");
  return t("nav.back.previous");
}

/** The back link's words for `href` (null when there is no back link). An
 * animal destination is named by its tag when this tab has loaded its
 * profile. The tag is read once per destination, so the label does not
 * change under the operator when that profile later leaves the cache. */
export function useBackLinkLabel(href: string | null): string | null {
  const t = useT();
  const queryClient = useQueryClient();
  const animalId = href === null ? null : returnAnimalId(href);
  const animalTag = useMemo(
    () => (animalId === null ? null : cachedAnimalTag(queryClient, animalId)),
    [queryClient, animalId],
  );
  return href === null ? null : backLinkLabel(href, t, animalTag);
}
