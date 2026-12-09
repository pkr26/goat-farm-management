/**
 * animals-fu-02, independent tester (round 1): the Animals list's search
 * label and its list with no goat on the farm now.
 *
 * Aimed at what the implementer's file leaves out: a viewer who cannot add
 * goats still gets the every-status button; a farm that never had a goat
 * goes there and back through "Clear filters"; a filter that empties the
 * list keeps the filtered state, not the farm-empty title; the old
 * "by tag" name no longer labels the box; and a name search from the
 * every-status view finds a goat that left.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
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

function goat(id: number, tag: string, status: string, name: string | null = null) {
  return {
    id,
    tag_number: tag,
    name,
    breed: "Osmanabadi",
    sex: "F",
    date_of_birth: "2025-03-01",
    estimated_dob: null,
    birth_type: "SINGLE",
    source: "BORN",
    dam_id: null,
    sire_id: null,
    birth_weight: 2.2,
    current_bucket: "FOUNDATION",
    status,
    status_date: status === "ACTIVE" ? null : "2026-11-20",
    sale_price: null,
    purchase_date: null,
    purchase_price: null,
    seller_name: null,
    cull_candidate: false,
    notes: null,
    created_at: "2026-01-01T05:30:00Z",
    age_months: 20,
    latest_weight_kg: 31,
  };
}

type Row = ReturnType<typeof goat>;

let seenParams: URLSearchParams[];

/** Mirrors GET /api/animals: status and bucket filter; with no status,
 * include_all_statuses lifts the ACTIVE default; `q` matches tag or name. */
function serve(rows: Row[]) {
  server.use(
    http.get("/api/animals", ({ request }) => {
      const params = new URL(request.url).searchParams;
      seenParams.push(params);
      const status = params.get("status");
      const bucket = params.get("bucket");
      const q = (params.get("q") ?? "").toLowerCase();
      const matching = rows.filter((row) => {
        if (status) {
          if (row.status !== status) return false;
        } else if (params.get("include_all_statuses") !== "true" && row.status !== "ACTIVE") {
          return false;
        }
        if (bucket && row.current_bucket !== bucket) return false;
        return (
          !q ||
          row.tag_number.toLowerCase().includes(q) ||
          (row.name ?? "").toLowerCase().includes(q)
        );
      });
      return HttpResponse.json({
        animals: matching,
        total: matching.length,
        limit: Number(params.get("limit") ?? 50),
        offset: Number(params.get("offset") ?? 0),
      });
    }),
  );
}

const LEFT_THE_FARM: Row[] = [
  goat(1, "SOLD-1", "SOLD", "Rani"),
  goat(2, "DEAD-2", "DEAD"),
  goat(4, "CULL-4", "CULLED", "Gauri"),
];

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-09T06:00:00Z"));
  nav.state.search = "";
  nav.push.mockClear();
  nav.replace.mockClear();
  seenParams = [];
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

function renderTe() {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  return renderWithProviders(
    <LanguageProvider>
      <AnimalsPage />
    </LanguageProvider>,
  );
}

describe("animals-fu-02 independent: no goat on the farm now", () => {
  it("gives a viewer who cannot add goats the every-status button, without the add link", async () => {
    server.use(permissionsHandler(["animals.view"]));
    serve(LEFT_THE_FARM);
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);

    expect(await screen.findByText("No goats on the farm now")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Add animal" })).not.toBeInTheDocument();
    const escape = screen.getByTestId("animals-empty-all-statuses");
    await user.click(escape);
    await waitFor(() => expect(new URLSearchParams(nav.state.search).get("status")).toBe("ALL"));
    expect(await screen.findByText("3 animals")).toBeInTheDocument();
    expect(screen.getAllByText("CULL-4")[0]).toBeInTheDocument();
    expect(screen.getAllByText("SOLD-1")[0]).toBeInTheDocument();
    expect(screen.getAllByText("DEAD-2")[0]).toBeInTheDocument();
  });

  it("asks the server for ACTIVE goats first and for every status after the tap", async () => {
    serve(LEFT_THE_FARM);
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    await screen.findByText("No goats on the farm now");
    expect(seenParams.every((p) => p.get("status") === "ACTIVE")).toBe(true);

    await user.click(screen.getByTestId("animals-empty-all-statuses"));
    await screen.findByText("3 animals");
    const last = seenParams.at(-1);
    expect(last?.get("status")).toBeNull();
    expect(last?.get("include_all_statuses")).toBe("true");
    expect(screen.queryByText("No goats on the farm now")).not.toBeInTheDocument();
  });

  it("takes a farm that never had a goat there and back through Clear filters", async () => {
    serve([]);
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("No goats on the farm now")).toBeInTheDocument();

    await user.click(screen.getByTestId("animals-empty-all-statuses"));
    expect(await screen.findByText("No animals match these filters.")).toBeInTheDocument();
    expect(screen.queryByTestId("animals-empty-all-statuses")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(await screen.findByText("No goats on the farm now")).toBeInTheDocument();
    expect(new URLSearchParams(nav.state.search).get("status")).toBeNull();
    expect(screen.getByTestId("animals-empty-all-statuses")).toBeInTheDocument();
  });

  it("keeps the filtered state (not the farm-empty title) when a pen filter empties the list", async () => {
    serve([goat(5, "OSM-5", "ACTIVE")]);
    nav.state.search = "bucket=MALE_KIDS";
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("No animals match these filters.")).toBeInTheDocument();
    expect(screen.queryByText("No goats on the farm now")).not.toBeInTheDocument();
    // ui-bug-06's every-status button stays on the filtered state.
    expect(screen.getByTestId("animals-empty-all-statuses")).toBeInTheDocument();
  });

  it("finds a goat that left by its name once every status is listed", async () => {
    serve(LEFT_THE_FARM);
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    await user.click(await screen.findByTestId("animals-empty-all-statuses"));
    await screen.findByText("3 animals");
    await user.type(
      screen.getByRole("searchbox", { name: "Search animals by tag or name" }),
      "gauri",
    );
    await waitFor(() => expect(seenParams.at(-1)?.get("q")).toBe("gauri"));
    expect(await screen.findByText("1 animal")).toBeInTheDocument();
    expect(screen.getAllByText("CULL-4")[0]).toBeInTheDocument();
    expect(seenParams.at(-1)?.get("include_all_statuses")).toBe("true");
  });

  it("says it in Telugu to a viewer who cannot add goats", async () => {
    server.use(permissionsHandler(["animals.view"]));
    serve([]);
    renderTe();
    expect(await screen.findByText("ఇప్పుడు ఫారంలో మేకలు లేవు")).toBeInTheDocument();
    expect(screen.getByTestId("animals-empty-all-statuses")).toHaveTextContent("అన్ని స్థితులు");
    expect(screen.queryByText("ఇంకా మేకలు లేవు")).not.toBeInTheDocument();
  });
});

describe("animals-fu-02 independent: the search box's name", () => {
  it("is no longer 'by tag' alone, in English", async () => {
    serve([goat(3, "OSM-3", "ACTIVE", "Lakshmi")]);
    renderWithProviders(<AnimalsPage />);
    const search = await screen.findByRole("searchbox", { name: /tag or name/ });
    expect(search).toHaveAccessibleName("Search animals by tag or name");
    expect(screen.queryByRole("searchbox", { name: "Search animals by tag" })).toBeNull();
    expect(
      screen.queryByText("Your herd at a glance — filter by bucket, sex or status, or search by tag."),
    ).toBeNull();
  });

  it("is no longer 'by tag' alone, in Telugu", async () => {
    serve([goat(3, "OSM-3", "ACTIVE", "Lakshmi")]);
    renderTe();
    const search = await screen.findByRole("searchbox", {
      name: "ట్యాగ్ లేదా పేరుతో మేకలను వెతకండి",
    });
    expect(search).toBeInTheDocument();
    expect(screen.queryByRole("searchbox", { name: "ట్యాగ్ ద్వారా మేకలను వెతకండి" })).toBeNull();
    expect(
      screen.getByText(
        "మీ మంద ఒక్క చూపులో — దొడ్డి, లింగం లేదా స్థితి ప్రకారం వడపోండి, లేదా ట్యాగ్ లేదా పేరుతో వెతకండి.",
      ),
    ).toBeInTheDocument();
  });
});
