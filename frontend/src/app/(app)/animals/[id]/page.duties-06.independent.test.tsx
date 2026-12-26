/**
 * duties-06, independent tester (round 1): herd tag links keep their context
 * (UI-030).
 *
 * The implementer's tests seed the profile cache with a hand-made key and
 * read back-link words from hand-built URLs. These follow the real links end
 * to end, inside one signed-in session (one AuthProvider, as in the app):
 * - the pens board's tag link, then the profile's 'Back to pens';
 * - a purchase batch dialog on a later list page, then 'Back to batch #5',
 *   and that link really reopens batch 5 on the same list page;
 * - an animal's dam and offspring links, then 'Back to <its tag>' from the
 *   profile the page itself loaded (not a seeded cache entry);
 * - permissions: a back link to a page the operator may not open falls back
 *   to the Animals list; and the labels that existed before still say what
 *   they said (dashboard, tasks, health);
 * - Telugu.
 */

import { screen, waitFor, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { type ReactElement } from "react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { ALL_PERMISSIONS, permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import BucketsPage from "../../buckets/page";
import PurchasesPage from "../../purchases/page";
import AnimalProfilePage from "./page";

const nav = vi.hoisted(() => ({ pathname: "/animals/1", id: "1", search: "" }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => nav.pathname,
  useSearchParams: () => new URLSearchParams(nav.search),
  useParams: () => ({ id: nav.id }),
}));

vi.mock("@/lib/toast", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
}));

beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
  class RO {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  (window as unknown as { ResizeObserver: typeof RO }).ResizeObserver = RO;
});

function animal(id: number, tag: string, overrides: Record<string, unknown> = {}) {
  return {
    id,
    tag_number: tag,
    name: null,
    breed: "Osmanabadi",
    sex: "F",
    date_of_birth: "2024-05-10",
    estimated_dob: null,
    birth_type: "TWIN",
    source: "BORN",
    dam_id: null,
    sire_id: null,
    birth_weight: 2.4,
    current_bucket: "FOUNDATION",
    status: "ACTIVE",
    status_notes: null,
    status_date: null,
    sale_price: null,
    sale_weight_kg: null,
    purchase_date: null,
    purchase_price: null,
    seller_name: null,
    cull_candidate: false,
    movement_restricted: false,
    restriction_reason: null,
    suspected_scheduled_disease: false,
    suspected_disease: null,
    authority_notified_at: null,
    restriction_cleared_at: null,
    restriction_cleared_by_id: null,
    restriction_clearance_reference: null,
    restriction_version: 0,
    mortality_cause: null,
    mortality_cause_code: null,
    disposal_method: null,
    necropsy_done: false,
    necropsy_findings: null,
    mortality_reported_at: null,
    notes: null,
    created_at: "2026-01-01T05:30:00Z",
    ...overrides,
  };
}

function profile(
  row: ReturnType<typeof animal>,
  kids: { id: number; tag_number: string; sex: string; date_of_birth: string; status: string }[] = [],
) {
  return {
    animal: row,
    kids,
    kids_total: kids.length,
    kids_offset: 0,
    weights: [],
    weights_total: 0,
    weights_offset: 0,
    moves: [],
    moves_total: 0,
    moves_offset: 0,
    health_events: [],
    health_events_total: 0,
    health_events_offset: 0,
    breedings: [],
    breedings_total: 0,
    breedings_offset: 0,
    history_limit: 25,
  };
}

/** G-001: a doe with a recorded dam (D-007), sire (B-008) and one kid (K-021). */
const PROFILES: Record<string, ReturnType<typeof profile>> = {
  "1": profile(animal(1, "G-001", { dam_id: 7, sire_id: 8 }), [
    { id: 21, tag_number: "K-021", sex: "F", date_of_birth: "2026-03-01", status: "ACTIVE" },
  ]),
  "7": profile(animal(7, "D-007", { date_of_birth: "2021-02-01" })),
  "8": profile(animal(8, "B-008", { sex: "M", date_of_birth: "2020-02-01" })),
  "11": profile(
    animal(11, "B5-001", {
      source: "PURCHASED",
      current_bucket: "QUARANTINE",
      date_of_birth: null,
      birth_type: null,
      birth_weight: null,
      purchase_date: "2026-01-05",
    }),
  ),
  "21": profile(animal(21, "K-021", { date_of_birth: "2026-03-01", dam_id: 1 })),
};

function boardAnimal(id: number, tag: string) {
  return {
    ...animal(id, tag, { current_bucket: "BREEDING" }),
    age_months: 30,
    latest_weight_kg: 31.5,
    days_in_current_bucket: 21,
  };
}

const BATCH_5 = {
  id: 5,
  date: "2026-01-05",
  supplier: "Sharma Goat Farm",
  count: 1,
  avg_age_months: 8,
  avg_weight_kg: 18.5,
  total_price: 3000,
  notes: null,
  animals_created: 1,
  open_tasks: 0,
};

let purchaseListOffsets: number[];

beforeEach(() => {
  nav.pathname = "/animals/1";
  nav.id = "1";
  nav.search = "";
  purchaseListOffsets = [];
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
  server.use(
    permissionsHandler(ALL_PERMISSIONS),
    http.get("/api/animals/:id", ({ params }) => {
      const body = PROFILES[String(params.id)];
      return body
        ? HttpResponse.json(body)
        : HttpResponse.json({ detail: "Animal not found" }, { status: 404 });
    }),
    http.get("/api/health/restrictions/:id", ({ params }) =>
      HttpResponse.json({
        animal_id: Number(params.id),
        restriction_version: 0,
        active: false,
        actions: [],
        total: 0,
        limit: 25,
        offset: 0,
      }),
    ),
    http.get("/api/buckets", () =>
      HttpResponse.json([
        {
          bucket: "BREEDING",
          name: "Breeding Bucket",
          who: "Does ready to conceive",
          exit_rule: "",
          daily_kg_per_head: 1.5,
          animals_total: 1,
          animals_limit: 100,
          animals_page_path: "/animals?bucket=BREEDING",
          animals: [boardAnimal(1, "G-001")],
        },
      ]),
    ),
    http.get("/api/purchases", ({ request }) => {
      const offset = Number(new URL(request.url).searchParams.get("offset") ?? 0);
      purchaseListOffsets.push(offset);
      return HttpResponse.json({ batches: [BATCH_5], total: 51, limit: 50, offset });
    }),
    http.get("/api/purchases/5", () =>
      HttpResponse.json({
        batch: BATCH_5,
        animals: [PROFILES["11"]?.animal],
        tasks: [],
        animals_total: 1,
        animals_limit: 100,
        animals_offset: 0,
      }),
    ),
  );
});

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

/** One signed-in session (one AuthProvider and query cache, as in the app)
 * whose page changes as the operator follows links. */
async function session(language: "en" | "te" = "en") {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const wrap = (page: ReactElement) =>
    language === "te" ? <LanguageProvider>{page}</LanguageProvider> : page;
  const view = renderWithProviders(wrap(<div />), createTestQueryClient());
  await view.waitForAuthIdle();
  return {
    /** Show the page at `href` (a fresh page instance, as Next mounts one). */
    async open(href: string, page: (key: string) => ReactElement) {
      const url = new URL(href, "https://farm.invalid");
      nav.pathname = url.pathname;
      nav.search = url.search;
      const match = /^\/animals\/(\d+)$/.exec(url.pathname);
      nav.id = match?.[1] ?? "";
      view.rerender(wrap(page(href)));
    },
  };
}

const profilePage = (key: string) => <AnimalProfilePage key={key} />;

async function profileHeading(tag: string) {
  return screen.findByRole("heading", { level: 1, name: new RegExp(tag) });
}

/** The profile's back link, found by what it says (so the guards below
 * read the same before and after the fix). */
function backLink(label: string): HTMLElement {
  return screen.getByRole("link", { name: label });
}

describe("duties-06 (independent): following real herd tag links", () => {
  it("pens board tag → profile says 'Back to pens' and goes to the board", async () => {
    const app = await session();
    await app.open("/buckets", (key) => <BucketsPage key={key} />);
    const tag = await screen.findByRole("link", { name: "G-001" });
    const href = tag.getAttribute("href") ?? "";

    await app.open(href, profilePage);
    await profileHeading("G-001");
    expect(backLink("Back to pens")).toHaveAttribute("href", "/buckets");
  });

  it("batch dialog tag on a later list page → 'Back to batch #5', which reopens that batch there", async () => {
    const app = await session();
    await app.open("/purchases?offset=50&batch=5", (key) => <PurchasesPage key={key} />);
    const dialog = await screen.findByRole("dialog");
    const tag = await within(dialog).findByRole("link", { name: "B5-001" });
    const href = tag.getAttribute("href") ?? "";

    await app.open(href, profilePage);
    await profileHeading("B5-001");
    expect(backLink("Back to batch #5")).toBeInTheDocument();
    const back = backLink("Back to batch #5").getAttribute("href") ?? "";
    const backUrl = new URL(back, "https://farm.invalid");
    expect(backUrl.pathname).toBe("/purchases");
    expect(backUrl.searchParams.get("batch")).toBe("5");
    expect(backUrl.searchParams.get("offset")).toBe("50");

    // Following it lands on the same list page with batch 5 open again.
    purchaseListOffsets = [];
    await app.open(back, (key) => <PurchasesPage key={key} />);
    const reopened = await screen.findByRole("dialog");
    expect(await within(reopened).findByText("Batch #5")).toBeInTheDocument();
    await waitFor(() => expect(purchaseListOffsets).toContain(50));
  });

  it("dam link → the dam's profile says 'Back to G-001' from the profile the page loaded", async () => {
    const app = await session();
    await app.open("/animals/1", profilePage);
    await profileHeading("G-001");
    const dam = screen.getByRole("link", { name: "#7" });

    await app.open(dam.getAttribute("href") ?? "", profilePage);
    await profileHeading("D-007");
    expect(backLink("Back to G-001")).toHaveAttribute("href", "/animals/1");
  });

  it("sire link → the sire's profile says 'Back to G-001'", async () => {
    const app = await session();
    await app.open("/animals/1", profilePage);
    await profileHeading("G-001");
    const sire = screen.getByRole("link", { name: "#8" });

    await app.open(sire.getAttribute("href") ?? "", profilePage);
    await profileHeading("B-008");
    expect(backLink("Back to G-001")).toHaveAttribute("href", "/animals/1");
  });

  it("offspring link → the kid's profile says 'Back to G-001', in Telugu too", async () => {
    const app = await session("te");
    await app.open("/animals/1", profilePage);
    await profileHeading("G-001");
    const kid = screen.getByRole("link", { name: "K-021" });

    await app.open(kid.getAttribute("href") ?? "", profilePage);
    await profileHeading("K-021");
    expect(backLink("G-001కు తిరిగి")).toHaveAttribute("href", "/animals/1");
  });

  it("names the pens and the batch in Telugu on the real links", async () => {
    const app = await session("te");
    await app.open("/buckets", (key) => <BucketsPage key={key} />);
    const tag = await screen.findByRole("link", { name: "G-001" });
    await app.open(tag.getAttribute("href") ?? "", profilePage);
    await profileHeading("G-001");
    expect(backLink("దొడ్లకు తిరిగి")).toBeInTheDocument();

    await app.open("/purchases?batch=5", (key) => <PurchasesPage key={key} />);
    const dialog = await screen.findByRole("dialog");
    const stub = await within(dialog).findByRole("link", { name: "B5-001" });
    await app.open(stub.getAttribute("href") ?? "", profilePage);
    await profileHeading("B5-001");
    expect(backLink("బ్యాచ్ #5కు తిరిగి")).toHaveAttribute("href", "/purchases?batch=5");
  });
});

describe("duties-06 (independent): what the back link may name", () => {
  it("falls back to the Animals list for a pens link the operator may not open", async () => {
    server.use(permissionsHandler(["animals.view"]));
    const app = await session();
    await app.open("/animals/1?returnTo=%2Fbuckets", profilePage);
    await profileHeading("G-001");
    expect(backLink("Back to animals")).toHaveAttribute("href", "/animals");
  });

  it("falls back to the Animals list for a batch link the operator may not open", async () => {
    server.use(permissionsHandler(["animals.view", "buckets.view"]));
    const app = await session();
    await app.open(
      `/animals/11?returnTo=${encodeURIComponent("/purchases?batch=5")}`,
      profilePage,
    );
    await profileHeading("B5-001");
    expect(backLink("Back to animals")).toHaveAttribute("href", "/animals");
  });

  it("ignores a foreign site that names the pens", async () => {
    const app = await session();
    await app.open(
      `/animals/1?returnTo=${encodeURIComponent("https://evil.example/buckets")}`,
      profilePage,
    );
    await profileHeading("G-001");
    expect(backLink("Back to animals")).toHaveAttribute("href", "/animals");
  });

  it.each([
    ["/dashboard", "Back to dashboard"],
    ["/tasks?tab=overdue", "Back to tasks"],
    ["/health", "Back to health"],
    ["/animals?bucket=BREEDING", "Back to animals"],
  ])("keeps the words it had before for %s", async (returnTo, label) => {
    const app = await session();
    await app.open(`/animals/1?returnTo=${encodeURIComponent(returnTo)}`, profilePage);
    await profileHeading("G-001");
    expect(backLink(label)).toHaveAttribute("href", returnTo);
  });
});
