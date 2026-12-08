/**
 * ui-bug-08 (independent tester): the Kidding page's header "Record kidding"
 * picker and the overdue rows' "Record loss".
 *
 * Aimed at what the implementer's own tests leave out:
 * - a header pick of a doe already on a loaded queue page, and chained
 *   intents (a duty link, then header picks of other does and back again);
 * - a pick whose pregnancy closed meanwhile (the stale-link notice, no
 *   dialog), and a stale picker list after a save;
 * - paging the picker past its first 50 pregnancies;
 * - the shared loss dialog on the Kidding page for a doe past day 200, a doe
 *   bought in kid whose loss window, like her kidding window, counts from her
 *   confirmation (breeding-fu-01), a refused save, a cancel, the right
 *   record among two overdue does, and a breeding.manage-only user;
 * - Upcoming rows keep only Record kidding;
 * - Telugu for the picker's rows, its empty state and the loss dialog.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { useSyncExternalStore } from "react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  BreedingRecordOut,
  KiddingListOut,
  KiddingPregnancyListOut,
} from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { chooseKiddingAnswers } from "@/test/explicit-choices";
import { ALL_PERMISSIONS, permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import KiddingPage from "./page";

/** A router whose replace() changes what useSearchParams() returns. */
const nav = vi.hoisted(() => {
  let search = "";
  const listeners = new Set<() => void>();
  return {
    replaced: [] as string[],
    get search() {
      return search;
    },
    set(next: string) {
      search = next;
      for (const listener of listeners) listener();
    },
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
  };
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    push: vi.fn(),
    replace: (href: string) => {
      nav.replaced.push(href);
      nav.set(href.includes("?") ? href.slice(href.indexOf("?") + 1) : "");
    },
    prefetch: vi.fn(),
  }),
  usePathname: () => "/kidding",
  useSearchParams: () =>
    new URLSearchParams(
      useSyncExternalStore(
        nav.subscribe,
        () => nav.search,
        () => nav.search,
      ),
    ),
  useParams: () => ({}),
}));

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

const TODAY = farmToday();

function pregnancy(
  id: number,
  doeTag: string | null,
  gestationDay: number,
  overrides: Partial<BreedingRecordOut> = {},
): BreedingRecordOut {
  const bred = addDays(TODAY, -gestationDay);
  return {
    id,
    doe_id: id + 100,
    buck_id: 20,
    semen_sire_name: null,
    breeding_date: bred,
    method: "NATURAL",
    heat_cycle_number: 1,
    ultrasound_date: addDays(bred, 32),
    ultrasound_result_date: addDays(bred, 32),
    ultrasound_done: true,
    pregnant: true,
    kid_count_detected: 1,
    expected_kidding_date: addDays(bred, 150),
    outcome: "CONFIRMED_PREGNANT",
    loss_date: null,
    loss_cause: null,
    loss_notes: null,
    loss_recorded_by_id: null,
    loss_recorded_at: null,
    created_at: "2026-01-01T00:00:00Z",
    has_kidding: false,
    doe_tag: doeTag,
    buck_tag: "G-020",
    ...overrides,
  };
}

function queues(overdue: BreedingRecordOut[], upcoming: BreedingRecordOut[]): KiddingListOut {
  return {
    records: [],
    upcoming,
    upcoming_total: upcoming.length,
    upcoming_limit: 25,
    upcoming_offset: 0,
    overdue,
    overdue_total: overdue.length,
    overdue_limit: 25,
    overdue_offset: 0,
    total: 0,
    limit: 50,
    offset: 0,
  };
}

/** Due in 47 days (gestation day 103): in no queue. */
const EARLY = pregnancy(45, "G-045", 103);
/** 22 days overdue. */
const OVERDUE = pregnancy(11, "G-011", 172);
/** A second overdue doe, 8 days late. */
const OVERDUE_2 = pregnancy(12, "G-012", 158);
/** Due in 10 days: on the Upcoming queue. */
const SOON = pregnancy(31, "G-031", 140);

let overdueRows: BreedingRecordOut[];
let upcomingRows: BreedingRecordOut[];
let pickerRows: BreedingRecordOut[];
let pickerRequests: URL[];
let prefillRequests: string[];
let kiddingPosts: Record<string, unknown>[];
let abortPosts: { id: string; body: Record<string, unknown> }[];
let abortResponse: () => Response;
let listCalls: number;
/** While set, picker list requests wait on it (a slow farm connection). */
let pickerGate: Promise<void> | null;

beforeEach(() => {
  nav.set("");
  nav.replaced.length = 0;
  overdueRows = [OVERDUE];
  upcomingRows = [];
  pickerRows = [OVERDUE, EARLY];
  pickerRequests = [];
  prefillRequests = [];
  kiddingPosts = [];
  abortPosts = [];
  listCalls = 0;
  pickerGate = null;
  abortResponse = () => HttpResponse.json({ ...OVERDUE, outcome: "ABORTED", loss_date: TODAY });
  server.use(
    permissionsHandler(ALL_PERMISSIONS),
    http.get("/api/kidding", () => {
      listCalls += 1;
      return HttpResponse.json(queues(overdueRows, upcomingRows));
    }),
    http.get("/api/kidding/pregnancies", async ({ request }) => {
      const url = new URL(request.url);
      pickerRequests.push(url);
      // Snapshot the rows when the request arrives, as a server would.
      const snapshot = [...pickerRows];
      if (pickerGate) await pickerGate;
      const q = (url.searchParams.get("q") ?? "").toLowerCase();
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const limit = Number(url.searchParams.get("limit") ?? 30);
      const rows = snapshot.filter((row) => (row.doe_tag ?? "").toLowerCase().includes(q));
      const body: KiddingPregnancyListOut = {
        pregnancies: rows.slice(offset, offset + limit),
        total: rows.length,
        limit,
        offset,
      };
      return HttpResponse.json(body);
    }),
    http.get("/api/kidding/pregnancies/:id", ({ params }) => {
      prefillRequests.push(String(params.id));
      const row = pickerRows.find((r) => String(r.id) === params.id);
      return row
        ? HttpResponse.json(row)
        : HttpResponse.json({ detail: "Breeding record not found" }, { status: 404 });
    }),
    http.post("/api/kidding", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      kiddingPosts.push(body);
      // The server's view moves on: the kidded pregnancy leaves every list.
      pickerRows = pickerRows.filter((row) => row.id !== body.breeding_record_id);
      overdueRows = overdueRows.filter((row) => row.id !== body.breeding_record_id);
      return HttpResponse.json(
        {
          id: 900 + kiddingPosts.length,
          doe_id: 145,
          date: body.date,
          breeding_record_id: body.breeding_record_id,
          ease: "NORMAL",
          parity: 1,
          placenta_passed: null,
          mastitis_suspected: false,
          notes: null,
          created_at: "2026-01-01T00:00:00Z",
          kids: [],
          doe_tag: "G-045",
        },
        { status: 201 },
      );
    }),
    http.post("/api/breeding/:id/abort", async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      abortPosts.push({ id: String(params.id), body });
      return abortResponse();
    }),
  );
});

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

function card(title: string | RegExp): HTMLElement {
  return screen.getByText(title).closest("[data-slot='card']") as HTMLElement;
}

function desktopTable(section: HTMLElement): HTMLElement {
  return section.querySelector('[class~="md:block"] table') as HTMLElement;
}

function phoneCards(section: HTMLElement): HTMLElement {
  return section.querySelector(".md\\:hidden") as HTMLElement;
}

function headerRecordButton(name = "Record kidding"): HTMLElement {
  const header = screen.getByRole("heading", { level: 1 }).parentElement!.parentElement!;
  return within(header).getByRole("button", { name });
}

async function renderLoaded() {
  renderWithProviders(<KiddingPage />);
  await screen.findByText("Upcoming (next 30 days)");
}

type User = ReturnType<typeof userEvent.setup>;

async function pickFromHeader(user: User, tag: RegExp) {
  await user.click(headerRecordButton());
  const picker = await screen.findByRole("dialog", { name: "Which doe kidded?" });
  await user.click(await within(picker).findByRole("option", { name: tag }));
}

async function cancelKiddingDialog(user: User) {
  const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
}

describe("ui-bug-08 (independent): the header picker", () => {
  it("records an overdue doe picked from the header straight from the loaded queue", async () => {
    const user = userEvent.setup();
    await renderLoaded();
    await pickFromHeader(user, /G-011/);

    expect(nav.replaced).toEqual(["/kidding?breeding_id=11"]);
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    expect(within(dialog).getByText(/Doe G-011 · due/)).toBeInTheDocument();
    // She is on the loaded Overdue page: no extra deep-link fetch.
    expect(prefillRequests).toEqual([]);

    await chooseKiddingAnswers(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    await waitFor(() => expect(kiddingPosts).toHaveLength(1));
    expect(kiddingPosts[0]).toMatchObject({ breeding_record_id: 11, date: TODAY });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  }, 20_000);

  it("follows each new intent: a duty link, then header picks of another doe and back", async () => {
    nav.set("breeding_id=11&from=duty");
    const user = userEvent.setup();
    renderWithProviders(<KiddingPage />);

    // The duty link opens G-011 at once.
    let dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    expect(within(dialog).getByText(/Doe G-011 · due/)).toBeInTheDocument();
    await cancelKiddingDialog(user);

    await pickFromHeader(user, /G-045/);
    dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    expect(within(dialog).getByText(/Doe G-045 · due/)).toBeInTheDocument();
    expect(new URLSearchParams(nav.search).get("breeding_id")).toBe("45");
    await cancelKiddingDialog(user);

    await pickFromHeader(user, /G-011/);
    dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    expect(within(dialog).getByText(/Doe G-011 · due/)).toBeInTheDocument();
    expect(within(dialog).queryByText(/G-045/)).not.toBeInTheDocument();
    await cancelKiddingDialog(user);
    expect(kiddingPosts).toEqual([]);
  }, 30_000);

  it("explains a pick whose pregnancy closed meanwhile instead of opening a dialog", async () => {
    // The picker list still shows G-077, but her pregnancy was resolved.
    const closed = pregnancy(77, "G-077", 120);
    pickerRows = [OVERDUE, EARLY, closed];
    server.use(
      http.get("/api/kidding/pregnancies/77", () => {
        prefillRequests.push("77");
        return HttpResponse.json({ detail: "Breeding record not found" }, { status: 404 });
      }),
    );
    const user = userEvent.setup();
    await renderLoaded();
    await pickFromHeader(user, /G-077/);

    expect(
      await screen.findByText(
        "Pregnancy #77 is no longer available — it was resolved, recorded, or removed. There is nothing to record here.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Record kidding" })).not.toBeInTheDocument();

    // Another doe still opens.
    await pickFromHeader(user, /G-045/);
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    expect(within(dialog).getByText(/Doe G-045 · due/)).toBeInTheDocument();
  }, 20_000);

  it("drops a just-recorded doe from the picker once it has refreshed", async () => {
    const user = userEvent.setup();
    await renderLoaded();
    await pickFromHeader(user, /G-045/);
    const dialog = await screen.findByRole("dialog", { name: "Record kidding" });
    // She is on no queue page, so the deep link fetched her.
    expect(prefillRequests).toEqual(["45"]);
    await chooseKiddingAnswers(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    await waitFor(() => expect(kiddingPosts).toHaveLength(1));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    // The refresh re-asks the deep link, which now answers 404; the dismissed
    // link stays quiet.
    await waitFor(() => expect(prefillRequests).toEqual(["45", "45"]));
    expect(screen.queryByText(/Pregnancy #45 is no longer available/)).not.toBeInTheDocument();

    // The save marked the picker's cached list stale: reopening refetches it
    // (held here, as on a slow connection), and once the answer lands she is
    // gone while G-011 stays.
    let release!: () => void;
    pickerGate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const requestsBefore = pickerRequests.length;
    try {
      await user.click(headerRecordButton());
      const picker = await screen.findByRole("dialog", { name: "Which doe kidded?" });
      await waitFor(() => expect(pickerRequests.length).toBeGreaterThan(requestsBefore));
      release();
      await waitFor(() =>
        expect(within(picker).queryByRole("option", { name: /G-045/ })).not.toBeInTheDocument(),
      );
      expect(within(picker).getByRole("option", { name: /G-011/ })).toBeInTheDocument();
    } finally {
      release();
    }
    expect(screen.queryByRole("dialog", { name: "Record kidding" })).not.toBeInTheDocument();
    expect(kiddingPosts).toHaveLength(1);
  }, 30_000);

  it("pages the picker past its first 50 pregnancies", async () => {
    pickerRows = Array.from({ length: 60 }, (_, n) =>
      pregnancy(200 + n, `P-${String(n + 1).padStart(3, "0")}`, 40 + n),
    );
    const user = userEvent.setup();
    await renderLoaded();
    await user.click(headerRecordButton());
    const picker = await screen.findByRole("dialog", { name: "Which doe kidded?" });
    await within(picker).findByRole("option", { name: /P-001/ });
    expect(within(picker).getAllByRole("option")).toHaveLength(50);
    expect(within(picker).queryByRole("option", { name: /P-060/ })).not.toBeInTheDocument();
    expect(Number(pickerRequests[0]?.searchParams.get("limit"))).toBeLessThanOrEqual(100);

    await user.click(within(picker).getByRole("button", { name: "Load more" }));
    expect(await within(picker).findByRole("option", { name: /P-060/ })).toBeInTheDocument();
    expect(pickerRequests.at(-1)?.searchParams.get("offset")).toBe("50");
    expect(within(picker).getAllByRole("option")).toHaveLength(60);
  }, 20_000);

  it("names an untagged doe by her id and counts each gestation day", async () => {
    pickerRows = [pregnancy(46, null, 33), pregnancy(47, "G-047", 149)];
    const user = userEvent.setup();
    await renderLoaded();
    await user.click(headerRecordButton());
    const picker = await screen.findByRole("dialog", { name: "Which doe kidded?" });
    const untagged = await within(picker).findByRole("option", { name: /Doe #146/ });
    expect(untagged).toHaveTextContent("Day 33");
    expect(within(picker).getByRole("option", { name: /G-047/ })).toHaveTextContent("Day 149");
  });
});

describe("ui-bug-08 (independent): Record loss on the Kidding page", () => {
  it("records the loss of the row it sits on, among two overdue does", async () => {
    overdueRows = [OVERDUE, OVERDUE_2];
    abortResponse = () =>
      HttpResponse.json({ ...OVERDUE_2, outcome: "ABORTED", loss_date: TODAY });
    const user = userEvent.setup();
    await renderLoaded();
    const row = within(phoneCards(card(/Overdue/)))
      .getByText("G-012")
      .closest(".rounded-xl") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Record loss" }));

    const dialog = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    expect(dialog).toHaveTextContent("G-012");
    expect(dialog).not.toHaveTextContent("G-011");
    await user.click(within(dialog).getByLabelText("Cause *"));
    await user.click(await screen.findByRole("option", { name: "Disease" }));
    await user.type(within(dialog).getByLabelText("Notes"), "Aborted foetus found in pen");
    await user.click(within(dialog).getByRole("button", { name: "Record pregnancy loss" }));

    await waitFor(() => expect(abortPosts).toHaveLength(1));
    expect(abortPosts[0]).toEqual({
      id: "12",
      body: { loss_date: TODAY, cause: "DISEASE", notes: "Aborted foetus found in pen" },
    });
    expect(kiddingPosts).toEqual([]);
  }, 20_000);

  it("dates a loss past day 200 on its ceiling and says why", async () => {
    const late = pregnancy(13, "G-013", 210);
    overdueRows = [late];
    const user = userEvent.setup();
    await renderLoaded();
    const row = within(desktopTable(card(/Overdue/))).getByText("G-013").closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Record loss" }));

    const dialog = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    const ceiling = addDays(late.breeding_date, 200);
    expect(within(dialog).getByLabelText("Loss date *")).toHaveValue(ceiling);
    expect(within(dialog).getByTestId("loss-ceiling-hint")).toHaveTextContent(
      "No goat pregnancy lasts longer than 200 days",
    );
    await user.click(within(dialog).getByRole("button", { name: "Record pregnancy loss" }));
    await waitFor(() => expect(abortPosts).toHaveLength(1));
    expect(abortPosts[0]?.body).toMatchObject({ loss_date: ceiling });
  });

  it("lets a doe bought in kid record her loss up to today, inside her kidding window", async () => {
    // breeding-fu-01 re-baseline: estimated service 205 days ago, confirmed
    // 30 days ago. Her kidding window runs to 170 days from now, and her
    // loss window with it (both count from the confirmation), so the dialog
    // opens on today with no limit hint.
    const bought = pregnancy(14, "G-014", 205, {
      service_date_estimated: true,
      service_origin: "EXTERNAL",
      ultrasound_date: addDays(TODAY, -30),
      ultrasound_result_date: addDays(TODAY, -30),
    });
    overdueRows = [bought];
    const user = userEvent.setup();
    await renderLoaded();
    const row = within(desktopTable(card(/Overdue/))).getByText("G-014").closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Record loss" }));

    const dialog = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    expect(within(dialog).getByLabelText("Loss date *")).toHaveValue(TODAY);
    expect(within(dialog).queryByTestId("loss-ceiling-hint")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Record pregnancy loss" }));
    await waitFor(() => expect(abortPosts).toHaveLength(1));
    expect(abortPosts[0]?.body).toMatchObject({ loss_date: TODAY });
  });

  it("keeps the dialog open with the server's refusal and leaves the queues alone", async () => {
    abortResponse = () =>
      HttpResponse.json(
        { detail: "Only a confirmed pregnancy without a kidding record can be aborted" },
        { status: 409 },
      );
    const user = userEvent.setup();
    await renderLoaded();
    const row = within(desktopTable(card(/Overdue/))).getByText("G-011").closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Record loss" }));
    const dialog = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    const callsBefore = listCalls;
    await user.click(within(dialog).getByRole("button", { name: "Record pregnancy loss" }));

    await waitFor(() => expect(abortPosts).toHaveLength(1));
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "Record pregnancy loss" })).toBeInTheDocument();
    expect(listCalls).toBe(callsBefore);
  });

  it("posts nothing when the loss is cancelled", async () => {
    const user = userEvent.setup();
    await renderLoaded();
    const row = within(desktopTable(card(/Overdue/))).getByText("G-011").closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Record loss" }));
    const dialog = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(abortPosts).toEqual([]);
    expect(kiddingPosts).toEqual([]);
  });

  it("lets a breeding manager without kidding.manage record the loss", async () => {
    server.use(permissionsHandler(["kidding.view", "breeding.view", "breeding.manage"]));
    const user = userEvent.setup();
    await renderLoaded();
    const overdue = card(/Overdue/);
    expect(within(overdue).queryByRole("button", { name: "Record kidding" })).not.toBeInTheDocument();
    const row = within(desktopTable(overdue)).getByText("G-011").closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Record loss" }));
    const dialog = await screen.findByRole("dialog", { name: "Record pregnancy loss" });
    await user.click(within(dialog).getByRole("button", { name: "Record pregnancy loss" }));
    await waitFor(() => expect(abortPosts).toHaveLength(1));
    expect(abortPosts[0]?.id).toBe("11");
  });

  it("keeps Upcoming rows to Record kidding only", async () => {
    upcomingRows = [SOON];
    await renderLoaded();
    const upcoming = card("Upcoming (next 30 days)");
    expect(within(upcoming).getAllByRole("button", { name: "Record kidding" }).length).toBeGreaterThan(0);
    expect(within(upcoming).queryByRole("button", { name: "Record loss" })).not.toBeInTheDocument();
    // The overdue doe still has both.
    const overdue = card(/Overdue/);
    expect(within(overdue).getAllByRole("button", { name: "Record loss" }).length).toBeGreaterThan(0);
  });
});

describe("ui-bug-08 (independent): Telugu", () => {
  function renderTelugu() {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <KiddingPage />
      </LanguageProvider>,
    );
  }

  it("shows the picker's rows with the Telugu expected date and day", async () => {
    const user = userEvent.setup();
    renderTelugu();
    await user.click(
      await screen.findByRole("button", { name: translate("te", "kidding.header.record") }),
    );
    const picker = await screen.findByRole("dialog", { name: "ఏ ఆడ మేక ఈనింది?" });
    const option = await within(picker).findByRole("option", { name: /G-045/ });
    expect(option).toHaveTextContent(
      `అంచనా ${formatDate(EARLY.expected_kidding_date, "te")} · 103వ రోజు`,
    );
    expect(option).not.toHaveTextContent("Expected");
    expect(option).not.toHaveTextContent("Day 103");
  });

  it("says in Telugu when no doe is pregnant", async () => {
    pickerRows = [];
    const user = userEvent.setup();
    renderTelugu();
    await user.click(
      await screen.findByRole("button", { name: translate("te", "kidding.header.record") }),
    );
    const picker = await screen.findByRole("dialog", { name: "ఏ ఆడ మేక ఈనింది?" });
    expect(await within(picker).findByText("నిర్ధారించిన గర్భాలు లేవు.")).toBeInTheDocument();
  });

  it("opens the loss dialog in Telugu from the overdue row", async () => {
    const user = userEvent.setup();
    renderTelugu();
    const [button] = await screen.findAllByRole("button", { name: "గర్భ నష్టం నమోదు చేయండి" });
    await user.click(button!);
    const dialog = await screen.findByRole("dialog", {
      name: translate("te", "breeding.loss.title"),
    });
    expect(dialog).toHaveTextContent("G-011");
    expect(
      within(dialog).getByRole("button", { name: translate("te", "common.cancel") }),
    ).toBeInTheDocument();
  });
});
