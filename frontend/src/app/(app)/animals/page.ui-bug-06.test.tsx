/**
 * ui-bug-06 (UI-026): the Animals list is the herd, not the herd's history.
 *
 * - A bare /animals shows ACTIVE animals: sold, dead and culled goats keep
 *   their last pen, so an "all statuses" default filled the pen rows with
 *   goats that left the farm, and the header counted them. ?status=ALL still
 *   shows everything for an audit, and the status filter keeps its
 *   "All statuses" option (written to the URL so a reload keeps it).
 * - Column sorting runs in the browser over the rows on screen. When the
 *   result spans more than one page, a sort would rank page 1 only (the
 *   "heaviest males" are page 1's heaviest), so the sort controls stand down
 *   with a hint to filter first. A result that fits on one page sorts.
 * - The search box says it also matches names.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import AnimalsPage from "./page";

const nav = vi.hoisted(() => {
  const state = { search: "" };
  const applyUrl = (url: string) => {
    state.search = url.includes("?") ? url.slice(url.indexOf("?") + 1) : "";
  };
  const push = vi.fn(applyUrl);
  const replace = vi.fn(applyUrl);
  return { state, push, replace, router: { push, replace, prefetch: vi.fn() } };
});

vi.mock("next/navigation", () => ({
  useRouter: () => nav.router,
  usePathname: () => "/animals",
  useSearchParams: () => new URLSearchParams(nav.state.search),
  useParams: () => ({}),
}));

beforeAll(() => {
  // jsdom lacks the pointer-capture / observer APIs Base UI Select relies on.
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  (window as unknown as { ResizeObserver: typeof ResizeObserverStub }).ResizeObserver =
    ResizeObserverStub;
});

const SORT_HINT =
  "Sorting works when the list fits on one page — filter by pen or male/female first.";
const SORT_HINT_TE =
  "జాబితా ఒకే పేజీలో సరిపోతేనే క్రమంలో అమర్చడం పనిచేస్తుంది — ముందుగా దొడ్డి లేదా మగ/ఆడ ద్వారా ఫిల్టర్ చేయండి.";

function animal(id: number, overrides: Record<string, unknown> = {}) {
  return {
    id,
    tag_number: `G-${String(id).padStart(3, "0")}`,
    name: null,
    breed: "Osmanabadi",
    sex: "M",
    date_of_birth: "2025-05-10",
    estimated_dob: null,
    birth_type: "SINGLE",
    source: "BORN",
    dam_id: null,
    sire_id: null,
    birth_weight: 2.4,
    current_bucket: "MALE_KIDS",
    status: "ACTIVE",
    status_date: null,
    sale_price: null,
    purchase_date: null,
    purchase_price: null,
    seller_name: null,
    cull_candidate: false,
    notes: null,
    created_at: "2026-01-01T05:30:00Z",
    age_months: 8,
    // The server's order (pen, then tag) is not weight order: page 1's rows
    // run light → heavy → light so any sort visibly reorders them.
    latest_weight_kg: 10 + ((id * 7) % 23),
    ...overrides,
  };
}

/** 85 active goats and 5 that left the farm (sold, dead, culled), all still
 * carrying their last pen. */
const HERD = [
  ...Array.from({ length: 85 }, (_, index) => animal(index + 1)),
  animal(86, { status: "SOLD" }),
  animal(87, { status: "SOLD" }),
  animal(88, { status: "DEAD" }),
  animal(89, { status: "CULLED" }),
  animal(90, { status: "SOLD" }),
];

let seenParams: URLSearchParams[];

/** Mirrors GET /api/animals: a status filters, include_all_statuses lifts the
 * ACTIVE default, and neither means ACTIVE. */
function serveHerd(rows = HERD) {
  server.use(
    http.get("/api/animals", ({ request }) => {
      const params = new URL(request.url).searchParams;
      seenParams.push(params);
      const status = params.get("status");
      const matching = status
        ? rows.filter((row) => row.status === status)
        : params.get("include_all_statuses") === "true"
          ? rows
          : rows.filter((row) => row.status === "ACTIVE");
      const offset = Number(params.get("offset") ?? 0);
      const limit = Number(params.get("limit") ?? 100);
      return HttpResponse.json({
        animals: matching.slice(offset, offset + limit),
        total: matching.length,
      });
    }),
  );
}

beforeEach(() => {
  nav.state.search = "";
  nav.push.mockClear();
  nav.replace.mockClear();
  seenParams = [];
  serveHerd();
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

type User = ReturnType<typeof userEvent.setup>;

async function pickStatus(user: User, name: string) {
  await user.click(screen.getByRole("combobox", { name: "Filter animals by status" }));
  await user.click(await screen.findByRole("option", { name }));
}

function weightHeader(): HTMLElement {
  return screen.getByRole("button", { name: "Weight" }).closest("th") as HTMLElement;
}

function desktopWeights(): string[] {
  return Array.from(screen.getByRole("table").querySelectorAll("tbody tr")).map(
    (row) => row.querySelectorAll("td")[7]?.textContent ?? "",
  );
}

describe("ui-bug-06: the list defaults to the active herd", () => {
  it("asks for ACTIVE animals on a bare visit, never every status", async () => {
    renderWithProviders(<AnimalsPage />);

    expect(await screen.findByText("85 animals")).toBeInTheDocument();
    expect(seenParams).not.toHaveLength(0);
    for (const params of seenParams) {
      expect(params.get("status")).toBe("ACTIVE");
      expect(params.get("include_all_statuses")).toBeNull();
    }
    expect(screen.getByRole("combobox", { name: "Filter animals by status" })).toHaveTextContent(
      "Active",
    );
    // No sold, dead or culled goat in the pen rows.
    expect(screen.queryByText("Sold")).not.toBeInTheDocument();
    // The bare URL is the default: nothing to rewrite.
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it("keeps ?status=ALL for audits: every status, counted in the header", async () => {
    nav.state.search = "status=ALL";
    renderWithProviders(<AnimalsPage />);

    expect(await screen.findByText("90 animals")).toBeInTheDocument();
    expect(seenParams.at(-1)?.get("status")).toBeNull();
    expect(seenParams.at(-1)?.get("include_all_statuses")).toBe("true");
    expect(screen.getByRole("combobox", { name: "Filter animals by status" })).toHaveTextContent(
      "All statuses",
    );
  });

  it("writes All statuses to the URL, and Active back to the bare URL", async () => {
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    await screen.findByText("85 animals");

    await pickStatus(user, "All statuses");
    await waitFor(() => expect(nav.state.search).toBe("status=ALL"));
    expect(await screen.findByText("90 animals")).toBeInTheDocument();
    expect(seenParams.at(-1)?.get("include_all_statuses")).toBe("true");

    await pickStatus(user, "Active");
    await waitFor(() => expect(nav.state.search).toBe(""));
    expect(await screen.findByText("85 animals")).toBeInTheDocument();
    expect(seenParams.at(-1)?.get("status")).toBe("ACTIVE");
    expect(seenParams.at(-1)?.get("include_all_statuses")).toBeNull();
  });

  it("clears filters back to the active herd", async () => {
    const user = userEvent.setup();
    server.use(
      http.get("/api/animals", ({ request }) => {
        const params = new URL(request.url).searchParams;
        seenParams.push(params);
        if (params.get("status") === "SOLD") {
          return HttpResponse.json({ animals: [], total: 0 });
        }
        return HttpResponse.json({ animals: [animal(1)], total: 1 });
      }),
    );
    nav.state.search = "status=SOLD&bucket=RESTING";
    renderWithProviders(<AnimalsPage />);

    await user.click(await screen.findByRole("button", { name: "Clear filters" }));
    await waitFor(() => expect(nav.state.search).toBe(""));
    expect(await screen.findByText("1 animal")).toBeInTheDocument();
    expect(seenParams.at(-1)?.get("status")).toBe("ACTIVE");
    expect(seenParams.at(-1)?.get("include_all_statuses")).toBeNull();
    // The default is not a filter: nothing left to clear.
    expect(screen.queryByRole("button", { name: "Clear filters" })).not.toBeInTheDocument();
  });

  it("offers every status when a search of the active herd finds nothing", async () => {
    // A sold goat keeps its tag: searching for it from the default list must
    // not dead-end at "No animals match".
    server.use(
      http.get("/api/animals", ({ request }) => {
        const params = new URL(request.url).searchParams;
        seenParams.push(params);
        const q = params.get("q") ?? "";
        const rows = HERD.filter(
          (row) =>
            row.tag_number.includes(q) &&
            (params.get("include_all_statuses") === "true" ||
              row.status === (params.get("status") ?? "ACTIVE")),
        );
        return HttpResponse.json({ animals: rows, total: rows.length });
      }),
    );
    nav.state.search = "q=G-086&bucket=MALE_KIDS";
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);

    expect(await screen.findByText("No animals match these filters.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "All statuses" }));
    await waitFor(() => {
      const params = new URLSearchParams(nav.state.search);
      expect(params.get("status")).toBe("ALL");
      expect(params.get("q")).toBe("G-086");
      expect(params.get("bucket")).toBe("MALE_KIDS");
    });
    expect(await screen.findByText("1 animal")).toBeInTheDocument();
    expect(seenParams.at(-1)?.get("include_all_statuses")).toBe("true");
    expect(seenParams.at(-1)?.get("q")).toBe("G-086");
    expect(screen.getAllByText("G-086")[0]).toBeInTheDocument();
  });

  it("does not offer every status again once the user chose a status", async () => {
    server.use(
      http.get("/api/animals", () => HttpResponse.json({ animals: [], total: 0 })),
    );
    for (const search of ["status=SOLD&q=ZZZ", "status=ALL&q=ZZZ"]) {
      nav.state.search = search;
      const view = renderWithProviders(<AnimalsPage />);
      expect(await screen.findByText("No animals match these filters.")).toBeInTheDocument();
      expect(screen.queryByTestId("animals-empty-all-statuses")).not.toBeInTheDocument();
      view.unmount();
    }
  });

  it("falls back to the active herd, not every status, for an invented status", async () => {
    nav.state.search = "status=NOPE";
    renderWithProviders(<AnimalsPage />);

    expect(await screen.findByText("85 animals")).toBeInTheDocument();
    expect(seenParams[0].get("status")).toBe("ACTIVE");
    expect(seenParams[0].get("include_all_statuses")).toBeNull();
  });
});

describe("ui-bug-06: sorting only when the whole list is on screen", () => {
  it("stands the sort controls down, with the hint, when the list spans pages", async () => {
    nav.state.search = "status=ALL";
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("90 animals")).toBeInTheDocument();
    expect(seenParams.at(-1)?.get("limit")).toBe("50");

    const hint = screen.getByText(SORT_HINT);
    expect(hint).toBeInTheDocument();
    const before = desktopWeights();
    for (const name of ["Tag", "Age (mo)", "Weight"]) {
      const button = screen.getByRole("button", { name });
      expect(button).toHaveAttribute("aria-disabled", "true");
      expect(button).toHaveAccessibleDescription(SORT_HINT);
    }

    await user.click(screen.getByRole("button", { name: "Weight" }));
    expect(desktopWeights()).toEqual(before);
    expect(weightHeader()).toHaveAttribute("aria-sort", "none");
    // The old warning is gone: the description is the count, nothing else.
    expect(screen.getByText("90 animals")).toBeInTheDocument();
    expect(screen.queryByText(/sorted within the current page/)).not.toBeInTheDocument();
  });

  it("sorts a list that fits on one page, with no hint", async () => {
    serveHerd(HERD.slice(0, 30));
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("30 animals")).toBeInTheDocument();

    expect(screen.queryByText(SORT_HINT)).not.toBeInTheDocument();
    const weight = screen.getByRole("button", { name: "Weight" });
    expect(weight).not.toHaveAttribute("aria-disabled");

    await user.click(weight);
    const ascending = desktopWeights().map((cell) => Number.parseFloat(cell));
    expect(ascending).toHaveLength(30);
    expect(ascending).toEqual([...ascending].sort((a, b) => a - b));
    expect(ascending[0]).toBeLessThan(ascending[29]);
    expect(weightHeader()).toHaveAttribute("aria-sort", "ascending");
    expect(screen.getByText("30 animals")).toBeInTheDocument();

    await user.click(weight);
    const descending = desktopWeights().map((cell) => Number.parseFloat(cell));
    expect(descending).toEqual([...ascending].reverse());
    expect(weightHeader()).toHaveAttribute("aria-sort", "descending");
  });

  it("sorts exactly one full page (total equal to the page size)", async () => {
    serveHerd(HERD.slice(0, 50));
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("50 animals")).toBeInTheDocument();

    expect(screen.queryByText(SORT_HINT)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Weight" }));
    expect(weightHeader()).toHaveAttribute("aria-sort", "ascending");
  });

  it("suspends a chosen sort when a filter change makes the list span pages", async () => {
    // Active goats fit on one page here; every status does not.
    const rows = [
      ...HERD.slice(0, 30),
      ...Array.from({ length: 30 }, (_, index) => animal(200 + index, { status: "SOLD" })),
    ];
    serveHerd(rows);
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("30 animals")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Weight" }));
    expect(weightHeader()).toHaveAttribute("aria-sort", "ascending");

    await pickStatus(user, "All statuses");
    expect(await screen.findByText("60 animals")).toBeInTheDocument();
    expect(screen.getByText(SORT_HINT)).toBeInTheDocument();
    expect(weightHeader()).toHaveAttribute("aria-sort", "none");
    // Page 1 is shown in the server's order, not a page-1-only ranking.
    const served = rows.slice(0, 50).map((row) => `${row.latest_weight_kg.toFixed(1)} kg`);
    expect(desktopWeights()).toEqual(served);
  });
});

describe("ui-bug-06: copy", () => {
  it("says the search matches tag or name, in English", async () => {
    renderWithProviders(<AnimalsPage />);
    await screen.findByText("85 animals");
    expect(screen.getByPlaceholderText("Search tag or name…")).toBeInTheDocument();
  });

  it("says it in Telugu with the animal picker's wording, and the sort hint too", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <AnimalsPage />
      </LanguageProvider>,
    );
    expect(await screen.findByText("85 మేకలు")).toBeInTheDocument();
    expect(screen.getByPlaceholderText("ట్యాగ్ లేదా పేరు వెతకండి…")).toBeInTheDocument();
    expect(te["animals.filter.searchPlaceholder"]).toBe(te["picker.animal.searchPlaceholder"]);
    expect(screen.getByText(SORT_HINT_TE)).toBeInTheDocument();
    const table = screen.getByRole("table");
    expect(within(table).getByRole("button", { name: "బరువు" })).toHaveAttribute(
      "aria-disabled",
      "true",
    );
  });

  it("drops the within-page sort warning from both catalogs", () => {
    expect(Object.keys(en)).not.toContain("animals.list.sortedSuffix");
    expect(Object.keys(te)).not.toContain("animals.list.sortedSuffix");
    expect(en["animals.list.sortNeedsOnePage" as keyof typeof en]).toBe(SORT_HINT);
    expect(te["animals.list.sortNeedsOnePage" as keyof typeof te]).toBe(SORT_HINT_TE);
  });
});
