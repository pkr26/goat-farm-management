/**
 * ui-bug-06 independent tester (round 1): the Animals list is the herd on the
 * farm by default, and its browser-side sort stands down whenever the result
 * runs past one page.
 *
 * Written without the implementer's reasoning. It aims at the edges their
 * own file leaves alone: every explicit status, odd status values in the URL,
 * the dashboard's explicit status=ACTIVE link, history navigation in and out
 * of status=ALL, paging and searching while status=ALL is chosen, the
 * 51-row boundary, keyboard activation of a stood-down header, page 2 of a
 * long list, the phone cards, a farm whose goats have all left, and the
 * Telugu rendering of the default and of the empty-state escape.
 *
 * The MSW handler mirrors GET /api/animals (backend/app/api/animals.py): a
 * status filters; with no status, include_all_statuses=true lifts the ACTIVE
 * default; `q` matches tag or name; `total` is the whole filtered count.
 */

import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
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

const PAGE_SIZE = 50;
const HINT = en["animals.list.sortNeedsOnePage"];
const HINT_TE = te["animals.list.sortNeedsOnePage"] as string;

type Row = ReturnType<typeof goat>;

function goat(id: number, overrides: Partial<Record<string, unknown>> = {}) {
  return {
    id,
    tag_number: `T-${String(id).padStart(3, "0")}`,
    name: null as string | null,
    breed: "Osmanabadi",
    sex: id % 2 ? "F" : "M",
    date_of_birth: "2025-03-01",
    estimated_dob: null,
    birth_type: "SINGLE",
    source: "BORN",
    dam_id: null,
    sire_id: null,
    birth_weight: 2.2,
    current_bucket: id % 2 ? "FOUNDATION" : "MALE_KIDS",
    status: "ACTIVE",
    status_date: null,
    sale_price: null,
    purchase_date: null,
    purchase_price: null,
    seller_name: null,
    cull_candidate: false,
    notes: null,
    created_at: "2026-01-01T05:30:00Z",
    // Age and weight deliberately out of tag order, so a sort must move rows.
    age_months: 3 + ((id * 11) % 17),
    latest_weight_kg: 8 + ((id * 13) % 29),
    ...overrides,
  };
}

let seenParams: URLSearchParams[];

/** The server's order: pen, then tag (`order_by(current_bucket, tag_number)`). */
function filterRows(rows: Row[], params: URLSearchParams): Row[] {
  const status = params.get("status");
  const q = (params.get("q") ?? "").toLowerCase();
  const byPenThenTag = [...rows].sort(
    (a, b) =>
      a.current_bucket.localeCompare(b.current_bucket, "en") ||
      a.tag_number.localeCompare(b.tag_number, "en"),
  );
  return byPenThenTag.filter((row) => {
    if (status) {
      if (row.status !== status) return false;
    } else if (params.get("include_all_statuses") !== "true" && row.status !== "ACTIVE") {
      return false;
    }
    if (params.get("bucket") && row.current_bucket !== params.get("bucket")) return false;
    if (params.get("sex") && row.sex !== params.get("sex")) return false;
    if (
      q &&
      !row.tag_number.toLowerCase().includes(q) &&
      !(row.name ?? "").toLowerCase().includes(q)
    ) {
      return false;
    }
    return true;
  });
}

function serve(rows: Row[]) {
  server.use(
    http.get("/api/animals", ({ request }) => {
      const params = new URL(request.url).searchParams;
      seenParams.push(params);
      const matching = filterRows(rows, params);
      const offset = Number(params.get("offset") ?? 0);
      const limit = Number(params.get("limit") ?? 100);
      return HttpResponse.json({
        animals: matching.slice(offset, offset + limit),
        total: matching.length,
        limit,
        offset,
      });
    }),
  );
}

/** 40 active goats, plus 12 sold, 6 dead and 4 culled still in their pens:
 * 62 rows in all, so every-status spans two pages while the active herd
 * fits on one. */
const MIXED: Row[] = [
  ...Array.from({ length: 40 }, (_, i) => goat(i + 1)),
  ...Array.from({ length: 12 }, (_, i) => goat(101 + i, { status: "SOLD" })),
  ...Array.from({ length: 6 }, (_, i) => goat(201 + i, { status: "DEAD" })),
  ...Array.from({ length: 4 }, (_, i) => goat(301 + i, { status: "CULLED" })),
];

beforeEach(() => {
  nav.state.search = "";
  nav.push.mockClear();
  nav.replace.mockClear();
  seenParams = [];
  serve(MIXED);
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

type User = ReturnType<typeof userEvent.setup>;

const statusSelect = () => screen.getByRole("combobox", { name: "Filter animals by status" });

async function choose(user: User, label: string, option: string) {
  await user.click(screen.getByRole("combobox", { name: label }));
  await user.click(await screen.findByRole("option", { name: option }));
}

function tableTags(): string[] {
  return Array.from(screen.getByRole("table").querySelectorAll("tbody tr")).map(
    (row) => row.querySelectorAll("td")[0]?.textContent ?? "",
  );
}

function cardTags(): string[] {
  // The phone list: one link card per goat, above the md table.
  const cards = document.querySelector("div.md\\:hidden");
  return Array.from(cards?.querySelectorAll("a > div:first-child > span:first-child") ?? []).map(
    (el) => el.textContent ?? "",
  );
}

function sortHead(name: string): HTMLElement {
  return within(screen.getByRole("table")).getByRole("button", { name });
}

function weights(): number[] {
  return Array.from(screen.getByRole("table").querySelectorAll("tbody tr")).map((row) =>
    Number.parseFloat(row.querySelectorAll("td")[7]?.textContent ?? "NaN"),
  );
}

function serverOrder(rows: Row[], params: string, page = 1): string[] {
  const matching = filterRows(rows, new URLSearchParams(params));
  return matching
    .slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE)
    .map((row) => row.tag_number);
}

function everyRequest(check: (params: URLSearchParams) => void) {
  expect(seenParams.length).toBeGreaterThan(0);
  for (const params of seenParams) check(params);
}

describe("ui-bug-06 independent: the default is the active herd", () => {
  it.each([
    ["SOLD", "Sold", 12],
    ["DEAD", "Dead", 6],
    ["CULLED", "Culled", 4],
    ["ACTIVE", "Active", 40],
  ])("an explicit status=%s asks for that status only and counts it", async (code, label, n) => {
    nav.state.search = `status=${code}`;
    renderWithProviders(<AnimalsPage />);

    expect(await screen.findByText(`${n} animals`)).toBeInTheDocument();
    everyRequest((params) => {
      expect(params.get("status")).toBe(code);
      expect(params.get("include_all_statuses")).toBeNull();
    });
    expect(statusSelect()).toHaveTextContent(label);
    // Every row on screen carries the chosen status.
    const statuses = Array.from(screen.getByRole("table").querySelectorAll("tbody tr")).map(
      (row) => row.querySelectorAll("td")[5]?.textContent,
    );
    expect(new Set(statuses)).toEqual(new Set([label]));
    // A deep link is not rewritten on arrival.
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it.each(["status=all", "status=", "status=Active", "status=ALL%20", "status=*"])(
    "treats the odd value %s as the default, never as every status",
    async (search) => {
      nav.state.search = search;
      renderWithProviders(<AnimalsPage />);

      expect(await screen.findByText("40 animals")).toBeInTheDocument();
      everyRequest((params) => {
        expect(params.get("status")).toBe("ACTIVE");
        expect(params.get("include_all_statuses")).toBeNull();
      });
      expect(statusSelect()).toHaveTextContent("Active");
    },
  );

  it("takes a deep link to every status with other filters and page 2", async () => {
    // 62 rows: all 31 even ids are male → 20 active + 6 sold + 3 dead + 2 culled.
    nav.state.search = "status=ALL&sex=M&page=1";
    renderWithProviders(<AnimalsPage />);
    const males = filterRows(MIXED, new URLSearchParams("include_all_statuses=true&sex=M"));
    expect(await screen.findByText(`${males.length} animals`)).toBeInTheDocument();
    everyRequest((params) => {
      expect(params.get("include_all_statuses")).toBe("true");
      expect(params.get("status")).toBeNull();
      expect(params.get("sex")).toBe("M");
    });
    expect(statusSelect()).toHaveTextContent("All statuses");
  });

  it("pages through every status with status=ALL kept in the URL and the request", async () => {
    nav.state.search = "status=ALL";
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("62 animals")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /next/i }));
    await waitFor(() => {
      const url = new URLSearchParams(nav.state.search);
      expect(url.get("status")).toBe("ALL");
      expect(url.get("page")).toBe("2");
    });
    await waitFor(() => expect(seenParams.at(-1)?.get("offset")).toBe("50"));
    expect(seenParams.at(-1)?.get("include_all_statuses")).toBe("true");
    expect(seenParams.at(-1)?.get("status")).toBeNull();
    expect(await screen.findByText("62 animals")).toBeInTheDocument();
    expect(tableTags()).toEqual(serverOrder(MIXED, "include_all_statuses=true", 2));
  });

  it("keeps status=ALL when the user changes another filter or searches", async () => {
    nav.state.search = "status=ALL";
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("62 animals")).toBeInTheDocument();

    await choose(user, "Filter animals by sex", "Female");
    await waitFor(() => {
      const url = new URLSearchParams(nav.state.search);
      expect(url.get("status")).toBe("ALL");
      expect(url.get("sex")).toBe("F");
    });
    expect(seenParams.at(-1)?.get("include_all_statuses")).toBe("true");

    await user.type(screen.getByPlaceholderText("Search tag or name…"), "T-1");
    await waitFor(() => expect(new URLSearchParams(nav.state.search).get("q")).toBe("T-1"));
    expect(new URLSearchParams(nav.state.search).get("status")).toBe("ALL");
    await waitFor(() => expect(seenParams.at(-1)?.get("q")).toBe("T-1"));
    expect(seenParams.at(-1)?.get("include_all_statuses")).toBe("true");
    expect(seenParams.at(-1)?.get("status")).toBeNull();
  });

  it("keeps the default out of the URL while searching and paging the active herd", async () => {
    const big = Array.from({ length: 70 }, (_, i) => goat(i + 1, { name: `Goat ${i + 1}` }));
    serve([...big, goat(900, { status: "SOLD", name: "Goat sold" })]);
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("70 animals")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /next/i }));
    await waitFor(() => expect(nav.state.search).toBe("page=2"));
    await waitFor(() => expect(seenParams.at(-1)?.get("offset")).toBe("50"));
    expect(seenParams.at(-1)?.get("status")).toBe("ACTIVE");

    // Name search (the placeholder's promise) on the default list.
    await user.type(screen.getByPlaceholderText("Search tag or name…"), "goat");
    await waitFor(() => expect(nav.state.search).toBe("q=goat"));
    await waitFor(() => expect(seenParams.at(-1)?.get("q")).toBe("goat"));
    expect(seenParams.at(-1)?.get("status")).toBe("ACTIVE");
    expect(seenParams.at(-1)?.get("offset")).toBe("0");
    // The sold "Goat sold" matches the text but is not on the farm.
    expect(await screen.findByText("70 animals")).toBeInTheDocument();
    everyRequest((params) => expect(params.get("include_all_statuses")).toBeNull());
  });

  it("does not rewrite the dashboard's explicit status=ACTIVE pen link on arrival", async () => {
    nav.state.search = "bucket=FOUNDATION&status=ACTIVE";
    renderWithProviders(<AnimalsPage />);
    const does = filterRows(MIXED, new URLSearchParams("bucket=FOUNDATION"));
    expect(await screen.findByText(`${does.length} animals`)).toBeInTheDocument();
    everyRequest((params) => {
      expect(params.get("status")).toBe("ACTIVE");
      expect(params.get("bucket")).toBe("FOUNDATION");
      expect(params.get("include_all_statuses")).toBeNull();
    });
    expect(nav.replace).not.toHaveBeenCalled();
    expect(nav.push).not.toHaveBeenCalled();
  });

  it("follows browser history in and out of status=ALL", async () => {
    nav.state.search = "status=ALL";
    const view = renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("62 animals")).toBeInTheDocument();

    // Back to the bare URL (e.g. the browser's Back button).
    nav.state.search = "";
    view.rerender(<AnimalsPage />);
    expect(await screen.findByText("40 animals")).toBeInTheDocument();
    expect(seenParams.at(-1)?.get("status")).toBe("ACTIVE");
    expect(seenParams.at(-1)?.get("include_all_statuses")).toBeNull();
    expect(statusSelect()).toHaveTextContent("Active");

    // Forward again.
    nav.state.search = "status=ALL";
    view.rerender(<AnimalsPage />);
    expect(await screen.findByText("62 animals")).toBeInTheDocument();
    expect(statusSelect()).toHaveTextContent("All statuses");
  });

  it("clears an empty every-status search back to the bare active list", async () => {
    nav.state.search = "status=ALL&q=ZZZ";
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("No animals match these filters.")).toBeInTheDocument();
    // status=ALL is the user's own choice: no second "All statuses" escape.
    expect(screen.queryByTestId("animals-empty-all-statuses")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    await waitFor(() => expect(nav.state.search).toBe(""));
    expect(await screen.findByText("40 animals")).toBeInTheDocument();
    expect(seenParams.at(-1)?.get("status")).toBe("ACTIVE");
    expect(seenParams.at(-1)?.get("include_all_statuses")).toBeNull();
  });

  it("finds a sold goat by name through the empty state's every-status escape", async () => {
    serve([goat(1, { name: "Lakshmi" }), goat(2, { name: "Rani", status: "SOLD" })]);
    nav.state.search = "q=rani";
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);

    expect(await screen.findByText("No animals match these filters.")).toBeInTheDocument();
    await user.click(screen.getByTestId("animals-empty-all-statuses"));
    expect(await screen.findByText("1 animal")).toBeInTheDocument();
    const url = new URLSearchParams(nav.state.search);
    expect(url.get("status")).toBe("ALL");
    expect(url.get("q")).toBe("rani");
    expect(screen.getAllByText("Rani")[0]).toBeInTheDocument();
    expect(statusSelect()).toHaveTextContent("All statuses");
  });

  it("leaves the status filter reachable when every goat on the farm has left", async () => {
    // A farm that sold its last goats: the bare list is empty, but the
    // history must stay one choice away.
    serve([goat(1, { status: "SOLD" }), goat(2, { status: "DEAD" })]);
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);

    await waitFor(() => expect(seenParams.length).toBeGreaterThan(0));
    await waitFor(() =>
      expect(screen.queryByText("Loading animals…")).not.toBeInTheDocument(),
    );
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(statusSelect()).toHaveTextContent("Active");

    await choose(user, "Filter animals by status", "All statuses");
    expect(await screen.findByText("2 animals")).toBeInTheDocument();
    expect(seenParams.at(-1)?.get("include_all_statuses")).toBe("true");
  });
});

describe("ui-bug-06 independent: sorting only a whole list", () => {
  it("stands down at 51 rows — one past a page — and sorts again at 50", async () => {
    const rows = Array.from({ length: 51 }, (_, i) => goat(i + 1));
    serve(rows);
    const user = userEvent.setup();
    const view = renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("51 animals")).toBeInTheDocument();

    expect(screen.getByTestId("animals-sort-hint")).toHaveTextContent(HINT);
    for (const name of ["Tag", "Age (mo)", "Weight"]) {
      expect(sortHead(name)).toHaveAttribute("aria-disabled", "true");
      expect(sortHead(name)).toHaveAccessibleDescription(HINT);
    }
    const before = tableTags();
    await user.click(sortHead("Weight"));
    await user.click(sortHead("Age (mo)"));
    expect(tableTags()).toEqual(before);
    expect(tableTags()).toEqual(serverOrder(rows, ""));

    // One goat leaves (sold): 50 left, a single page, the sort comes back.
    view.unmount();
    serve([...rows.slice(0, 50), { ...rows[50], status: "SOLD" }]);
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("50 animals")).toBeInTheDocument();
    expect(screen.queryByTestId("animals-sort-hint")).not.toBeInTheDocument();
    for (const name of ["Tag", "Age (mo)", "Weight"]) {
      expect(sortHead(name)).not.toHaveAttribute("aria-disabled");
      expect(sortHead(name)).not.toHaveAttribute("aria-describedby");
    }
    await user.click(sortHead("Weight"));
    await user.click(sortHead("Weight"));
    const heaviestFirst = weights();
    expect(heaviestFirst).toEqual([...heaviestFirst].sort((a, b) => b - a));
    expect(heaviestFirst[0]).toBe(Math.max(...rows.slice(0, 50).map((r) => r.latest_weight_kg)));
  });

  it("ignores Enter and Space on a stood-down header", async () => {
    nav.state.search = "status=ALL";
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("62 animals")).toBeInTheDocument();
    const before = tableTags();

    for (const name of ["Tag", "Age (mo)", "Weight"]) {
      const head = sortHead(name);
      head.focus();
      expect(head).toHaveFocus();
      await user.keyboard("{Enter}");
      await user.keyboard(" ");
      expect(head.closest("th")).toHaveAttribute("aria-sort", "none");
    }
    expect(tableTags()).toEqual(before);
  });

  it("keeps page 2 of a long list in the server's order, sort stood down", async () => {
    nav.state.search = "status=ALL&page=2";
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("62 animals")).toBeInTheDocument();
    expect(seenParams.at(-1)?.get("offset")).toBe("50");

    expect(screen.getByTestId("animals-sort-hint")).toBeInTheDocument();
    await user.click(sortHead("Weight"));
    const expected = serverOrder(MIXED, "include_all_statuses=true", 2);
    expect(expected).toHaveLength(12);
    expect(tableTags()).toEqual(expected);
    expect(cardTags()).toEqual(expected);
  });

  it("sorts the whole active herd by tag and age when it fits on one page", async () => {
    // The server orders by pen then tag, so tags arrive out of tag order.
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("40 animals")).toBeInTheDocument();
    const served = tableTags();
    expect(served).not.toEqual([...served].sort());

    await user.click(sortHead("Tag"));
    expect(tableTags()).toEqual([...served].sort((a, b) => a.localeCompare(b, "en")));
    expect(sortHead("Tag").closest("th")).toHaveAttribute("aria-sort", "ascending");

    await user.click(sortHead("Age (mo)"));
    const ages = Array.from(screen.getByRole("table").querySelectorAll("tbody tr")).map((row) =>
      Number(row.querySelectorAll("td")[6]?.textContent),
    );
    expect(ages).toEqual([...ages].sort((a, b) => a - b));
    expect(sortHead("Tag").closest("th")).toHaveAttribute("aria-sort", "none");
    expect(sortHead("Age (mo)").closest("th")).toHaveAttribute("aria-sort", "ascending");
    // The header is the count alone.
    expect(screen.getByText("40 animals")).toBeInTheDocument();
  });

  it("orders the phone cards the same way the table is ordered", async () => {
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("40 animals")).toBeInTheDocument();
    expect(cardTags()).toEqual(tableTags());

    await user.click(sortHead("Weight"));
    expect(cardTags()).toEqual(tableTags());
    const heaviestLast = weights();
    expect(heaviestLast).toEqual([...heaviestLast].sort((a, b) => a - b));
  });

  it("never shows a sorted arrow over rows that are not sorted, through a suspend and back", async () => {
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("40 animals")).toBeInTheDocument();
    await user.click(sortHead("Weight"));
    await user.click(sortHead("Weight"));
    expect(sortHead("Weight").closest("th")).toHaveAttribute("aria-sort", "descending");

    // Every status: 62 rows, the sort stands down and page 1 is server order.
    await choose(user, "Filter animals by status", "All statuses");
    expect(await screen.findByText("62 animals")).toBeInTheDocument();
    expect(sortHead("Weight").closest("th")).toHaveAttribute("aria-sort", "none");
    expect(tableTags()).toEqual(serverOrder(MIXED, "include_all_statuses=true"));

    // Back to the active herd: whatever the page does with the old choice,
    // the arrow and the rows must agree.
    await choose(user, "Filter animals by status", "Active");
    expect(await screen.findByText("40 animals")).toBeInTheDocument();
    const ariaSort = sortHead("Weight").closest("th")?.getAttribute("aria-sort");
    const shown = weights();
    if (ariaSort === "descending") {
      expect(shown).toEqual([...shown].sort((a, b) => b - a));
    } else {
      expect(ariaSort).toBe("none");
      expect(tableTags()).toEqual(serverOrder(MIXED, ""));
    }
  });

  it("shows no sort hint on the empty state or the error state", async () => {
    nav.state.search = "q=NOTHING";
    const view = renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("No animals match these filters.")).toBeInTheDocument();
    expect(screen.queryByTestId("animals-sort-hint")).not.toBeInTheDocument();
    view.unmount();

    server.use(
      http.get("/api/animals", () =>
        HttpResponse.json({ detail: "boom" }, { status: 500 }),
      ),
    );
    nav.state.search = "";
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByRole("button", { name: "Retry animals" })).toBeInTheDocument();
    expect(screen.queryByTestId("animals-sort-hint")).not.toBeInTheDocument();
    expect(screen.queryByText(HINT)).not.toBeInTheDocument();
  });

  it("keeps the hint and header with the filter as a search narrows a long list", async () => {
    const rows = Array.from({ length: 80 }, (_, i) =>
      goat(i + 1, { name: i < 12 ? `Bakrid ${i + 1}` : null }),
    );
    serve(rows);
    const user = userEvent.setup();
    renderWithProviders(<AnimalsPage />);
    expect(await screen.findByText("80 animals")).toBeInTheDocument();
    expect(screen.getByTestId("animals-sort-hint")).toBeInTheDocument();

    // A trader wants this year's Bakrid males: narrow by name first.
    fireEvent.change(screen.getByPlaceholderText("Search tag or name…"), {
      target: { value: "bakrid" },
    });
    expect(await screen.findByText("12 animals")).toBeInTheDocument();
    expect(screen.queryByTestId("animals-sort-hint")).not.toBeInTheDocument();
    await user.click(sortHead("Weight"));
    await user.click(sortHead("Weight"));
    const shown = weights();
    expect(shown).toHaveLength(12);
    expect(shown[0]).toBe(Math.max(...rows.slice(0, 12).map((r) => r.latest_weight_kg)));
  });
});

describe("ui-bug-06 independent: Telugu", () => {
  function renderTe(search = "") {
    nav.state.search = search;
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    return renderWithProviders(
      <LanguageProvider>
        <AnimalsPage />
      </LanguageProvider>,
    );
  }

  it("shows the active default and the sort hint in Telugu on a long list", async () => {
    serve(Array.from({ length: 60 }, (_, i) => goat(i + 1)));
    renderTe();
    expect(await screen.findByText("60 మేకలు")).toBeInTheDocument();
    // The default status filter reads the Telugu label, not the raw code.
    expect(
      screen.getByRole("combobox", { name: te["animals.filter.byStatus"] as string }),
    ).toHaveTextContent("సక్రియం");
    expect(screen.getByTestId("animals-sort-hint")).toHaveTextContent(HINT_TE);
    expect(screen.getByPlaceholderText("ట్యాగ్ లేదా పేరు వెతకండి…")).toBeInTheDocument();
    const weight = within(screen.getByRole("table")).getByRole("button", { name: "బరువు" });
    expect(weight).toHaveAccessibleDescription(HINT_TE);
  });

  it("offers every status from the Telugu empty state, in Telugu", async () => {
    renderTe("q=ZZZ");
    const escape = await screen.findByTestId("animals-empty-all-statuses");
    expect(escape).toHaveTextContent("అన్ని స్థితులు");
    await act(async () => {
      escape.click();
    });
    await waitFor(() => expect(new URLSearchParams(nav.state.search).get("status")).toBe("ALL"));
  });

  it("keeps the count alone, with no sorted-within-page tail, after a Telugu sort", async () => {
    const user = userEvent.setup();
    renderTe();
    expect(await screen.findByText("40 మేకలు")).toBeInTheDocument();
    await user.click(within(screen.getByRole("table")).getByRole("button", { name: "బరువు" }));
    expect(screen.getByText("40 మేకలు")).toBeInTheDocument();
    expect(screen.queryByText(/క్రమబద్ధీకరించబడింది/)).not.toBeInTheDocument();
  });

  it("uses the sex filter's own Telugu words in the hint", () => {
    // The hint tells the crew to pick మగ/ఆడ: those must be the words the sex
    // filter shows, or the instruction points at nothing.
    expect(HINT_TE).toContain("మగ/ఆడ");
    expect(HINT_TE).toContain("దొడ్డి");
    expect(te["animals.filter.searchPlaceholder"]).toBe(te["picker.animal.searchPlaceholder"]);
    expect(en["animals.filter.searchPlaceholder"]).toBe(en["picker.animal.searchPlaceholder"]);
  });
});
