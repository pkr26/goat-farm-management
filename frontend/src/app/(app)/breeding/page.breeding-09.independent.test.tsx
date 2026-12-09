/**
 * breeding-09 (fe-livestock-7), independent tester: the breeding register,
 * its mobile cards and the ultrasound dialog for services with no herd buck.
 *
 * A legacy AI service (buck_id null) used to read "Buck #null", link
 * /animals/null and never show the semen buck. These cases aim at what the
 * implementer's own tests leave open: a viewer without animal access, a mixed
 * register where herd bucks must keep their own links, a whitespace-only
 * semen name, a deep link to a service off the current page, saving that
 * dialog, markup in a semen name, and the Telugu dialog sentences.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BreedingPage from "./page";

const { navState } = vi.hoisted(() => ({ navState: { search: "" } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/breeding",
  useSearchParams: () => new URLSearchParams(navState.search),
  useParams: () => ({}),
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

// Pinned relative to the farm's today, so the result date the dialog defaults
// to (today) is always a valid negative result 40 days after the service.
const TODAY = farmToday();
const BRED = addDays(TODAY, -40);
const SCAN = addDays(TODAY, -8);

function makeRecord(overrides: Partial<BreedingRecordOut>): BreedingRecordOut {
  return {
    id: 1,
    doe_id: 10,
    buck_id: 20,
    semen_sire_name: null,
    breeding_date: BRED,
    method: "NATURAL",
    heat_cycle_number: 1,
    ultrasound_date: SCAN,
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
    doe_tag: "G-010",
    buck_tag: "G-020",
    ...overrides,
  };
}

const NATURAL_HERD = makeRecord({ id: 1, doe_id: 10, doe_tag: "G-010" });
const AI_HERD_UNTAGGED = makeRecord({
  id: 2,
  doe_id: 11,
  doe_tag: "G-011",
  method: "AI",
  buck_id: 21,
  buck_tag: null,
});
const AI_NAMED = makeRecord({
  id: 61,
  doe_id: 12,
  doe_tag: "G-012",
  method: "AI",
  buck_id: null,
  buck_tag: null,
  semen_sire_name: "Boer straw 114",
});
const AI_SEXED_BLANK = makeRecord({
  id: 62,
  doe_id: 13,
  doe_tag: "G-013",
  method: "AI_SEXED",
  buck_id: null,
  buck_tag: null,
  semen_sire_name: "   ",
});
const OFF_FARM = makeRecord({
  id: 63,
  doe_id: 14,
  doe_tag: null,
  method: "NATURAL",
  buck_id: null,
  buck_tag: null,
});

let listRecords: BreedingRecordOut[];
let detailRecords: Map<number, BreedingRecordOut>;
let ultrasoundPosts: { recordId: string; body: Record<string, unknown> }[];

beforeEach(() => {
  navState.search = "";
  listRecords = [];
  detailRecords = new Map();
  ultrasoundPosts = [];
  server.use(
    http.get("/api/breeding", () =>
      HttpResponse.json({
        records: listRecords,
        candidate_availability: { eligible_doe_count: 1, eligible_buck_count: 1 },
        total: listRecords.length,
        limit: 50,
        offset: 0,
      }),
    ),
    http.get("/api/breeding/:recordId", ({ params }) => {
      const record = detailRecords.get(Number(params.recordId));
      return record
        ? HttpResponse.json(record)
        : HttpResponse.json({ detail: "Not found" }, { status: 404 });
    }),
    http.post("/api/breeding/:recordId/ultrasound", async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      ultrasoundPosts.push({ recordId: String(params.recordId), body });
      const source = detailRecords.get(Number(params.recordId)) ?? AI_NAMED;
      return HttpResponse.json({
        ...source,
        ultrasound_done: true,
        pregnant: false,
        outcome: "FAILED",
        ultrasound_result_date: TODAY,
      });
    }),
  );
});

afterEach(() => {
  navState.search = "";
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

function expectNoNullSire(scope: HTMLElement) {
  expect(scope.textContent).not.toMatch(/#null|#undefined|\bnull\b|\bundefined\b/);
  for (const link of within(scope).queryAllByRole("link")) {
    expect(link.getAttribute("href")).not.toMatch(/\/animals\/(null|undefined|NaN)?$/);
  }
}

async function tableRowOf(doeLabel: string): Promise<HTMLElement> {
  const table = await screen.findByRole("table");
  const row = within(table).getByText(doeLabel).closest("tr");
  expect(row).not.toBeNull();
  return row as HTMLElement;
}

function sireOf(row: HTMLElement): HTMLElement {
  return within(row).getByTestId("breeding-sire");
}

async function openUltrasoundFor(doeLabel: string) {
  const user = userEvent.setup();
  renderWithProviders(<BreedingPage />);
  const row = await tableRowOf(doeLabel);
  await user.click(within(row).getByRole("button", { name: "Ultrasound result" }));
  const dialog = await screen.findByRole("dialog", { name: "Ultrasound result" });
  return { user, dialog };
}

describe("breeding register with services that have no herd buck", () => {
  it("keeps each herd buck linked to his own profile in a mixed register", async () => {
    listRecords = [NATURAL_HERD, AI_HERD_UNTAGGED, AI_NAMED, AI_SEXED_BLANK, OFF_FARM];
    renderWithProviders(<BreedingPage />);
    await within(await screen.findByRole("table")).findByText("Boer straw 114");

    // Both the cards and the table: no record ever reads or links null.
    const sires = screen.getAllByTestId("breeding-sire");
    expect(sires).toHaveLength(listRecords.length * 2);
    for (const sire of sires) expectNoNullSire(sire);
    for (const link of screen.getAllByRole("link")) {
      expect(link.getAttribute("href")).not.toMatch(/\/animals\/(null|undefined|NaN)?$/);
    }

    const natural = sireOf(await tableRowOf("G-010"));
    expect(natural).toHaveAttribute("data-sire-kind", "herd");
    expect(within(natural).getByRole("link", { name: "G-020" })).toHaveAttribute(
      "href",
      "/animals/20",
    );
    expect(within(natural).queryByTestId("breeding-method-chip")).not.toBeInTheDocument();

    // An AI service by a herd buck whose tag is missing keeps "Buck #21",
    // his own link, and the AI chip.
    const aiHerd = sireOf(await tableRowOf("G-011"));
    expect(aiHerd).toHaveAttribute("data-sire-kind", "herd");
    expect(within(aiHerd).getByRole("link", { name: "Buck #21" })).toHaveAttribute(
      "href",
      "/animals/21",
    );
    expect(within(aiHerd).getByTestId("breeding-method-chip")).toHaveAttribute(
      "data-method",
      "AI",
    );

    const named = sireOf(await tableRowOf("G-012"));
    expect(named).toHaveAttribute("data-sire-kind", "semen");
    expect(within(named).queryByRole("link")).not.toBeInTheDocument();
    expect(named).toHaveTextContent("Boer straw 114");
    expect(within(named).getByTestId("breeding-method-chip")).toHaveTextContent(/^AI$/);

    // A name of spaces is no name: it must not print an empty sire.
    const blank = sireOf(await tableRowOf("G-013"));
    expect(blank).toHaveAttribute("data-sire-kind", "semen");
    expect(within(blank).queryByRole("link")).not.toBeInTheDocument();
    expect(within(blank).getByText("Semen buck not recorded")).toBeInTheDocument();
    expect(within(blank).getByTestId("breeding-method-chip")).toHaveTextContent("AI (sexed)");

    // An off-farm service with no doe tag either: the doe still links by id.
    const offFarmRow = await tableRowOf("Doe #14");
    expect(within(offFarmRow).getByRole("link", { name: "Doe #14" })).toHaveAttribute(
      "href",
      "/animals/14",
    );
    const offFarm = sireOf(offFarmRow);
    expect(offFarm).toHaveAttribute("data-sire-kind", "offFarm");
    expect(offFarm).toHaveTextContent(/^Off-farm buck$/);
    expect(within(offFarm).queryByRole("link")).not.toBeInTheDocument();
    expect(within(offFarm).queryByTestId("breeding-method-chip")).not.toBeInTheDocument();

    // The only sire links on the page are the two herd bucks', once per
    // surface (card and table).
    const sireHrefs = sires.flatMap((sire) =>
      within(sire)
        .queryAllByRole("link")
        .map((link) => link.getAttribute("href")),
    );
    expect(sireHrefs.sort()).toEqual(["/animals/20", "/animals/20", "/animals/21", "/animals/21"]);
  });

  it("shows every sire as plain text, chips intact, to a viewer without animal access", async () => {
    server.use(permissionsHandler(["breeding.view"]));
    listRecords = [NATURAL_HERD, AI_HERD_UNTAGGED, AI_NAMED, AI_SEXED_BLANK, OFF_FARM];
    renderWithProviders(<BreedingPage />);
    const table = await screen.findByRole("table");
    await within(table).findByText("Boer straw 114");

    expect(screen.queryAllByRole("link")).toHaveLength(0);
    expectNoNullSire(table);
    expect(sireOf(await tableRowOf("G-010"))).toHaveTextContent(/^G-020$/);
    expect(sireOf(await tableRowOf("G-011"))).toHaveTextContent(/^Buck #21AI$/);
    expect(sireOf(await tableRowOf("G-012"))).toHaveTextContent(/^Boer straw 114AI$/);
    expect(sireOf(await tableRowOf("G-013"))).toHaveTextContent(
      /^Semen buck not recordedAI \(sexed\)$/,
    );
    expect(sireOf(await tableRowOf("Doe #14"))).toHaveTextContent(/^Off-farm buck$/);
    expect(within(table).getAllByTestId("breeding-method-chip")).toHaveLength(3);
  });

  it("prints a semen name with markup as text, never as markup", async () => {
    const hostile = '<img src=x onerror="alert(1)">Boer';
    listRecords = [makeRecord({ ...AI_NAMED, semen_sire_name: hostile })];
    const { container } = renderWithProviders(<BreedingPage />);
    const table = await screen.findByRole("table");
    expect(await within(table).findByText(hostile)).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });
});

describe("ultrasound dialog for services that have no herd buck", () => {
  it("says the semen buck was not recorded when the name is only spaces", async () => {
    listRecords = [makeRecord({ ...AI_SEXED_BLANK })];
    const { dialog } = await openUltrasoundFor("G-013");
    expect(
      within(dialog).getByText(
        `Doe G-013 · AI (sexed) on ${formatDate(BRED)} · semen buck: not recorded · planned scan ${formatDate(SCAN)}`,
      ),
    ).toBeInTheDocument();
    expectNoNullSire(dialog);
  });

  it("names a herd buck with no tag by number on an AI service", async () => {
    listRecords = [AI_HERD_UNTAGGED];
    const { dialog } = await openUltrasoundFor("G-011");
    expect(
      within(dialog).getByText(
        `Doe G-011 · AI on ${formatDate(BRED)} · semen buck: #21 · planned scan ${formatDate(SCAN)}`,
      ),
    ).toBeInTheDocument();
  });

  it("opens a deep-linked legacy AI service off the current page with its semen buck", async () => {
    listRecords = [NATURAL_HERD];
    detailRecords.set(61, makeRecord({ ...AI_NAMED, method: "AI_SEXED" }));
    navState.search = "?ultrasound_id=61";
    renderWithProviders(<BreedingPage />);

    const dialog = await screen.findByRole("dialog", { name: "Ultrasound result" });
    expect(
      within(dialog).getByText(
        `Doe G-012 · AI (sexed) on ${formatDate(BRED)} · semen buck: Boer straw 114 · planned scan ${formatDate(SCAN)}`,
      ),
    ).toBeInTheDocument();
    expectNoNullSire(dialog);
  });

  it("saves a legacy AI service's result unchanged, posting only the result", async () => {
    listRecords = [AI_NAMED];
    detailRecords.set(61, AI_NAMED);
    const { user, dialog } = await openUltrasoundFor("G-012");
    // breeding-04: the answer is chosen explicitly.
    await user.click(within(dialog).getByRole("radio", { name: "Not pregnant" }));
    await user.click(within(dialog).getByRole("button", { name: "Save result" }));

    await waitFor(() => expect(ultrasoundPosts).toHaveLength(1));
    expect(ultrasoundPosts[0]).toEqual({
      recordId: "61",
      body: { result: "NOT_PREGNANT", date: TODAY },
    });
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Ultrasound result" })).not.toBeInTheDocument(),
    );
  });
});

describe("services with no herd buck — Telugu", () => {
  function renderTelugu() {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <BreedingPage />
      </LanguageProvider>,
    );
  }

  it("names the semen buck and an off-farm buck on the Telugu cards and table", async () => {
    listRecords = [AI_HERD_UNTAGGED, makeRecord({ ...AI_NAMED, method: "AI_SEXED" }), OFF_FARM];
    renderTelugu();
    const table = await screen.findByRole("table");
    await within(table).findByText("Boer straw 114");

    const sires = screen.getAllByTestId("breeding-sire");
    expect(sires).toHaveLength(6);
    for (const sire of sires) {
      expectNoNullSire(sire);
      expect(sire.textContent).not.toMatch(/Buck|Semen|Off-farm|sexed/);
    }
    const kinds = sires.map((sire) => [sire.dataset.sireKind, sire.textContent]);
    // Cards first, then the table, in register order.
    expect(kinds).toEqual([
      ["herd", "మగ మేక #21AI"],
      ["semen", "Boer straw 114AI (సెక్స్డ్)"],
      ["offFarm", "బయటి మగ మేక"],
      ["herd", "మగ మేక #21AI"],
      ["semen", "Boer straw 114AI (సెక్స్డ్)"],
      ["offFarm", "బయటి మగ మేక"],
    ]);
  });

  it("describes a sexed-semen service by its semen buck in the Telugu dialog", async () => {
    listRecords = [makeRecord({ ...AI_NAMED, method: "AI_SEXED" })];
    renderTelugu();
    const user = userEvent.setup();
    const table = await screen.findByRole("table");
    const row = (await within(table).findByText("Boer straw 114")).closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "అల్ట్రాసౌండ్ ఫలితం" }));
    const dialog = await screen.findByRole("dialog", { name: "అల్ట్రాసౌండ్ ఫలితం" });
    const description = within(dialog).getByText(/^ఆడ మేక G-012 · /);
    expect(description.textContent).toMatch(
      /^ఆడ మేక G-012 · .+ న AI \(సెక్స్డ్\) · వీర్యం ఇచ్చిన మగ మేక: Boer straw 114 · /,
    );
    expect(description.textContent).not.toMatch(/semen|Buck|#null/);
  });

  it("says the service was by an outside buck in the Telugu dialog", async () => {
    listRecords = [makeRecord({ ...OFF_FARM, doe_tag: "G-014" })];
    renderTelugu();
    const user = userEvent.setup();
    const table = await screen.findByRole("table");
    const row = (await within(table).findByText("G-014")).closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "అల్ట్రాసౌండ్ ఫలితం" }));
    const dialog = await screen.findByRole("dialog", { name: "అల్ట్రాసౌండ్ ఫలితం" });
    const description = within(dialog).getByText(/^ఆడ మేక G-014 · /);
    expect(description.textContent).toMatch(/^ఆడ మేక G-014 · .+ న బయటి మగ మేకతో సంభోగం · /);
    expect(description.textContent).not.toMatch(/off-farm|Buck|#null/);
  });
});
