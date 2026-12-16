/**
 * duties-06 (fe-livestock-3, product-ux-gaps-2, UI-030): the Breeding page
 * honours the duty link's returnTo.
 *
 * A pregnancy-scan duty's Record button on the tablet opens
 * /breeding/{id}/ultrasound?returnTo=/worker; the shim forwards it to
 * /breeding?returnTo=/worker&ultrasound_id={id}, and the page opens that
 * record's Ultrasound result dialog. The page never read returnTo, so the vet
 * stayed in the manager app after saving (or closing) the scan.
 *
 * - returnTo is resolved with permittedAppPath, as on the health page, and
 *   the page goes back to it after saving or dismissing the record the link
 *   opened; a scan opened by hand from a row never navigates.
 * - A back link shows while returnTo is present, named for where it goes:
 *   'Back to duties' for the tablet board, the animal's tag for a profile.
 */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { useSyncExternalStore } from "react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { getAnimalProfileApiAnimalsAnimalIdGetQueryKey } from "@/api/generated/endpoints";
import type { AnimalProfileOut, BreedingRecordOut } from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { ALL_PERMISSIONS, permissionsHandler, server } from "@/test/msw-server";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

import BreedingUltrasoundRedirect from "./[id]/ultrasound/page";
import BreedingPage from "./page";

const nav = vi.hoisted(() => {
  let search = "";
  const listeners = new Set<() => void>();
  return {
    id: "5",
    pushed: [] as string[],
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
    push: (href: string) => {
      nav.pushed.push(href);
    },
    replace: (href: string) => {
      nav.replaced.push(href);
      nav.set(href.includes("?") ? href.slice(href.indexOf("?") + 1) : "");
    },
    prefetch: vi.fn(),
  }),
  usePathname: () => "/breeding",
  useSearchParams: () =>
    new URLSearchParams(
      useSyncExternalStore(
        nav.subscribe,
        () => nav.search,
        () => nav.search,
      ),
    ),
  useParams: () => ({ id: nav.id }),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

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

function record(id: number, bred: string, overrides: Partial<BreedingRecordOut> = {}): BreedingRecordOut {
  return {
    id,
    doe_id: id + 100,
    buck_id: 900,
    semen_sire_name: null,
    breeding_date: bred,
    method: "NATURAL",
    heat_cycle_number: 1,
    ultrasound_date: addDays(bred, 32),
    ultrasound_result_date: null,
    ultrasound_done: false,
    pregnant: null,
    kid_count_detected: null,
    expected_kidding_date: null,
    outcome: "PENDING",
    loss_date: null,
    loss_cause: null,
    loss_notes: null,
    loss_recorded_by_id: null,
    loss_recorded_at: null,
    created_at: "2026-01-01T00:00:00Z",
    has_kidding: false,
    doe_tag: `G-${id}`,
    buck_tag: "G-900",
    ...overrides,
  };
}

/** The duty's service, 40 days ago: its scan is due. */
const DUTY = record(5, addDays(TODAY, -40));
/** Another service waiting for its scan on the same page. */
const OTHER = record(6, addDays(TODAY, -41));
/** A service already confirmed: a stale duty link names it. */
const DONE = record(7, addDays(TODAY, -60), {
  ultrasound_done: true,
  ultrasound_result_date: addDays(TODAY, -20),
  pregnant: true,
  kid_count_detected: 1,
  outcome: "CONFIRMED_PREGNANT",
  expected_kidding_date: addDays(TODAY, 90),
});

let scanPosts: { recordId: string; body: Record<string, unknown> }[];

beforeEach(() => {
  nav.set("");
  nav.id = "5";
  nav.pushed.length = 0;
  nav.replaced.length = 0;
  scanPosts = [];
  server.use(
    permissionsHandler(ALL_PERMISSIONS),
    http.get("/api/breeding", () =>
      HttpResponse.json({
        records: [DUTY, OTHER, DONE],
        candidate_availability: { eligible_doe_count: 0, eligible_buck_count: 0 },
        total: 3,
        limit: 50,
        offset: 0,
      }),
    ),
    http.post("/api/breeding/:recordId/ultrasound", async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      scanPosts.push({ recordId: String(params.recordId), body });
      const source = [DUTY, OTHER].find((r) => String(r.id) === params.recordId) ?? DUTY;
      return HttpResponse.json({ ...source, ultrasound_done: true, outcome: "FAILED" });
    }),
  );
});

/** The tablet's duty link, through the /breeding/{id}/ultrasound shim. */
async function arriveFromDuty(returnTo = "/worker", recordId = DUTY.id) {
  nav.id = String(recordId);
  nav.set(new URLSearchParams({ returnTo }).toString());
  const shim = render(<BreedingUltrasoundRedirect />);
  await waitFor(() => expect(nav.replaced).toHaveLength(1));
  shim.unmount();
  renderWithProviders(<BreedingPage />);
}

function desktopRow(tag: string): HTMLElement {
  const table = document.querySelector('[class~="md:block"] table') as HTMLElement;
  return within(table).getByText(tag).closest("tr") as HTMLElement;
}

async function saveNotPregnant(dialog: HTMLElement) {
  const user = userEvent.setup();
  await user.click(within(dialog).getByTestId("scan-result-NOT_PREGNANT"));
  await user.click(within(dialog).getByRole("button", { name: "Save result" }));
}

describe("duties-06: the Breeding page goes back where the duty link came from", () => {
  it("lands a scan saved from the ultrasound shim on /worker", async () => {
    await arriveFromDuty();
    expect(nav.replaced).toEqual(["/breeding?returnTo=%2Fworker&ultrasound_id=5"]);
    const dialog = await screen.findByRole("dialog", { name: "Ultrasound result" });
    await saveNotPregnant(dialog);

    await waitFor(() => expect(scanPosts).toHaveLength(1));
    expect(scanPosts[0]).toEqual({
      recordId: "5",
      body: { result: "NOT_PREGNANT", date: TODAY },
    });
    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
  });

  it("goes back to the duty board when the duty's scan is dismissed", async () => {
    await arriveFromDuty();
    const dialog = await screen.findByRole("dialog", { name: "Ultrasound result" });
    await userEvent.setup().click(within(dialog).getByRole("button", { name: "Cancel" }));

    await waitFor(() => expect(nav.pushed).toEqual(["/worker"]));
    expect(scanPosts).toEqual([]);
  });

  it("goes back to the duty board's own tab from the manager board", async () => {
    await arriveFromDuty("/tasks?tab=overdue");
    const dialog = await screen.findByRole("dialog", { name: "Ultrasound result" });
    await userEvent.setup().click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(nav.pushed).toEqual(["/tasks?tab=overdue"]));
    expect(screen.getByRole("link", { name: "Back to tasks" })).toHaveAttribute(
      "href",
      "/tasks?tab=overdue",
    );
  });

  it("shows a back link to the duty board while returnTo is present", async () => {
    await arriveFromDuty();
    const back = await screen.findByRole("link", { name: "Back to duties" });
    expect(back).toHaveAttribute("href", "/worker");
  });

  it("shows no back link without returnTo", async () => {
    nav.set("");
    renderWithProviders(<BreedingPage />);
    // The register shows each doe twice: the phone card and the table row.
    await screen.findAllByText("G-5");
    expect(screen.queryByTestId("back-link")).not.toBeInTheDocument();
  });

  it.each([
    ["a foreign site", "https://evil.example/worker"],
    ["a protocol-relative URL", "//evil.example/worker"],
    ["a backslash path", "/\\evil.example"],
  ])("ignores %s as returnTo", async (_label, returnTo) => {
    await arriveFromDuty(returnTo);
    const dialog = await screen.findByRole("dialog", { name: "Ultrasound result" });
    expect(screen.queryByTestId("back-link")).not.toBeInTheDocument();
    await saveNotPregnant(dialog);

    await waitFor(() => expect(scanPosts).toHaveLength(1));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(nav.pushed).toEqual([]);
  });

  it("ignores a returnTo the operator may not open", async () => {
    server.use(permissionsHandler(["breeding.view", "breeding.manage"]));
    await arriveFromDuty("/worker");
    const dialog = await screen.findByRole("dialog", { name: "Ultrasound result" });
    expect(screen.queryByTestId("back-link")).not.toBeInTheDocument();
    await userEvent.setup().click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(nav.pushed).toEqual([]);
  });

  it("does not leave for a scan opened by hand from a row", async () => {
    // The duty's service was already scanned: no dialog opens.
    await arriveFromDuty("/worker", DONE.id);
    await screen.findByText(/is not awaiting a result/);
    const user = userEvent.setup();
    await user.click(within(desktopRow("G-6")).getByRole("button", { name: "Ultrasound result" }));
    const dialog = await screen.findByRole("dialog", { name: "Ultrasound result" });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await user.click(within(desktopRow("G-6")).getByRole("button", { name: "Ultrasound result" }));
    await saveNotPregnant(await screen.findByRole("dialog", { name: "Ultrasound result" }));
    await waitFor(() => expect(scanPosts).toHaveLength(1));
    expect(scanPosts[0]?.recordId).toBe("6");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(nav.pushed).toEqual([]);
    // The way back stays on the page.
    expect(screen.getByRole("link", { name: "Back to duties" })).toHaveAttribute("href", "/worker");
  });
});

describe("duties-06: the back link names the animal profile it returns to", () => {
  function profileOf(id: number, tag: string): AnimalProfileOut {
    return {
      animal: { id, tag_number: tag } as AnimalProfileOut["animal"],
      kids: [],
      kids_total: 0,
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
      history_limit: 20,
    };
  }

  it("says the tag of the profile the operator came from", async () => {
    const queryClient = createTestQueryClient();
    nav.set("returnTo=%2Fanimals%2F107");
    // Signing in selects the farm, which empties the cache: the profile is
    // loaded afterwards, as the operator's visit to it was.
    const view = renderWithProviders(<div />, queryClient);
    await view.waitForAuthIdle();
    queryClient.setQueryData(
      getAnimalProfileApiAnimalsAnimalIdGetQueryKey(107, { history_limit: 20, kids_offset: 20 }),
      { status: 200, data: profileOf(107, "D-101"), headers: new Headers() },
    );
    view.rerender(<BreedingPage />);
    const back = await screen.findByRole("link", { name: "Back to D-101" });
    expect(back).toHaveAttribute("href", "/animals/107");
  });

  it("falls back to the animal's number when its profile is not loaded", async () => {
    nav.set("returnTo=%2Fanimals%2F107");
    renderWithProviders(<BreedingPage />);
    const back = await screen.findByRole("link", { name: "Back to #107" });
    expect(back).toHaveAttribute("href", "/animals/107");
  });
});
