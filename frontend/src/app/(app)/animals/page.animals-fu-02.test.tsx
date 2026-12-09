/**
 * animals-fu-02: the Animals list's search box says it finds a goat by tag
 * or name (GET /api/animals matches both), and a farm with no goats on it
 * now (every goat sold, dead or culled) keeps its history one tap away from
 * the empty list, rather than saying "No animals yet" with no way back.
 */

import { act, screen, waitFor } from "@testing-library/react";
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

/** Mirrors GET /api/animals: a status filters; with none, include_all_statuses
 * lifts the ACTIVE default; `q` matches tag or name. */
function serve(rows: Row[]) {
  server.use(
    http.get("/api/animals", ({ request }) => {
      const params = new URL(request.url).searchParams;
      seenParams.push(params);
      const status = params.get("status");
      const q = (params.get("q") ?? "").toLowerCase();
      const matching = rows.filter((row) => {
        if (status) {
          if (row.status !== status) return false;
        } else if (params.get("include_all_statuses") !== "true" && row.status !== "ACTIVE") {
          return false;
        }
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

const LEFT_THE_FARM: Row[] = [goat(1, "SOLD-1", "SOLD", "Rani"), goat(2, "DEAD-2", "DEAD")];

beforeEach(() => {
  nav.state.search = "";
  nav.push.mockClear();
  nav.replace.mockClear();
  seenParams = [];
  serve([goat(3, "OSM-3", "ACTIVE", "Lakshmi")]);
});

afterEach(() => {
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

describe("animals-fu-02: the search box finds a goat by tag or name", () => {
  it("names the search box for tag or name, and the page description says so", async () => {
    renderWithProviders(<AnimalsPage />);
    const search = await screen.findByRole("searchbox", { name: /tag or name/ });
    expect(search).toHaveAccessibleName("Search animals by tag or name");
    expect(
      screen.getByText(
        "Your herd at a glance — filter by bucket, sex or status, or search by tag or name.",
      ),
    ).toBeInTheDocument();
  });

  it("finds a goat by its name through that box", async () => {
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    await user.type(await screen.findByRole("searchbox", { name: /tag or name/ }), "laksh");
    await waitFor(() => expect(seenParams.at(-1)?.get("q")).toBe("laksh"));
    expect((await screen.findAllByText("Lakshmi"))[0]).toBeInTheDocument();
  });

  it("says the same in Telugu", async () => {
    renderTe();
    expect(
      await screen.findByRole("searchbox", { name: "ట్యాగ్ లేదా పేరుతో మేకలను వెతకండి" }),
    ).toBeInTheDocument();
    expect(te["animals.pageDescription"]).toBe(
      "మీ మంద ఒక్క చూపులో — దొడ్డి, లింగం లేదా స్థితి ప్రకారం వడపోండి, లేదా ట్యాగ్ లేదా పేరుతో వెతకండి.",
    );
    expect(screen.getByText(te["animals.pageDescription"] as string)).toBeInTheDocument();
  });
});

describe("animals-fu-02: a farm with no goats on it now", () => {
  it("offers every status from the empty list, and lists the goats that left", async () => {
    serve(LEFT_THE_FARM);
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);

    expect(await screen.findByText("No goats on the farm now")).toBeInTheDocument();
    expect(screen.queryByText("No animals yet")).not.toBeInTheDocument();
    expect(seenParams.at(-1)?.get("status")).toBe("ACTIVE");
    // Adding a goat is still offered beside it.
    expect(screen.getByRole("link", { name: en["animals.empty.addAnimal"] })).toBeInTheDocument();

    const escape = screen.getByTestId("animals-empty-all-statuses");
    expect(escape).toHaveTextContent("All statuses");
    await user.click(escape);

    await waitFor(() => expect(new URLSearchParams(nav.state.search).get("status")).toBe("ALL"));
    expect(await screen.findByText("2 animals")).toBeInTheDocument();
    expect(seenParams.at(-1)?.get("include_all_statuses")).toBe("true");
    expect(screen.getAllByText("SOLD-1")[0]).toBeInTheDocument();
    expect(screen.getAllByText("DEAD-2")[0]).toBeInTheDocument();
  });

  it("does not offer it again once every status is chosen", async () => {
    serve([]);
    nav.state.search = "status=ALL";
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("No animals match these filters.")).toBeInTheDocument();
    expect(screen.queryByTestId("animals-empty-all-statuses")).not.toBeInTheDocument();
    expect(screen.queryByText("No goats on the farm now")).not.toBeInTheDocument();
  });

  it("says it in Telugu, with the every-status button", async () => {
    serve(LEFT_THE_FARM);
    renderTe();
    expect(await screen.findByText("ఇప్పుడు ఫారంలో మేకలు లేవు")).toBeInTheDocument();
    const escape = screen.getByTestId("animals-empty-all-statuses");
    expect(escape).toHaveTextContent("అన్ని స్థితులు");
    await act(async () => {
      escape.click();
    });
    await waitFor(() => expect(new URLSearchParams(nav.state.search).get("status")).toBe("ALL"));
    expect(await screen.findByText("2 మేకలు")).toBeInTheDocument();
  });
});
