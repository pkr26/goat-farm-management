/**
 * quarantine-v2 round B, independent tester: the samples and results page.
 *
 * - A worm count's optional egg counts (Fasciola, amphistome, OPG...) are
 *   clinical facts: Fasciola eggs on the day-1 pool book the batch's
 *   triclabendazole (R16 (2)) and amphistome eggs the oxyclozanide re-drench
 *   (R18 (2)). A count the field cannot read ("1,200", as Indian lab slips
 *   write it) must never vanish from the request while Save stays enabled.
 * - The OPG line shows the register's coccidiosis rule (R4; register,
 *   kids 3 weeks-6 months: a scouring kid gets a coccidiostat at once,
 *   toltrazuril or amprolium), never 'the treatment the vet names'.
 * - The page renders in Telugu with the Telugu words for the asks.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { LabResultsPageOut, LabSampleOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import TestResultsPage from "./page";

const { pushMock } = vi.hoisted(() => ({ pushMock: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/samples",
  useSearchParams: () => new URLSearchParams("task_id=41"),
  useParams: () => ({}),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));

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

function pooled(overrides: Partial<LabSampleOut> = {}): LabSampleOut {
  return {
    id: 601,
    animal_id: null,
    animal_tag: null,
    purchase_batch_id: 7,
    task_id: 41,
    kind: "FEC_POOLED",
    sampled_on: "2027-03-01",
    pot_number: null,
    pool_animal_ids: [11, 12, 13],
    tests_requested: ["FEC"],
    stored_frozen: false,
    no_sample_reason: null,
    outcome_note: null,
    recorded_at: "2027-03-01T05:00:00",
    voided_at: null,
    results: [],
    can_void: false,
    ...overrides,
  };
}

function dungPage(overrides: Partial<LabResultsPageOut> = {}): LabResultsPageOut {
  return {
    task_id: 41,
    task_status: "DONE",
    title_key: "quarantine_dung_sample",
    purchase_batch_id: 7,
    asks: [],
    open_asks: [],
    needs_sexes_apart: false,
    samples: [pooled()],
    ...overrides,
  };
}

let current: LabResultsPageOut;
let resultBodies: { results: Record<string, unknown>[] }[];

beforeEach(() => {
  current = dungPage();
  resultBodies = [];
  server.use(
    permissionsHandler(["health.view", "health.manage", "tasks.view"]),
    http.get("/api/health/test-results", () => HttpResponse.json(current)),
    http.post("/api/health/test-results/samples/:sampleId/results", async ({ request }) => {
      resultBodies.push((await request.json()) as { results: Record<string, unknown>[] });
      return HttpResponse.json({ sample: pooled(), created_task_ids: [] });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function fillCount(user: ReturnType<typeof userEvent.setup>, form: HTMLElement) {
  await user.click(within(form).getByTestId("result-601-method"));
  await user.click(await screen.findByRole("option", { name: translate("en", "labTest.method.MCMASTER") }));
  await user.type(within(form).getByTestId("result-601-factor"), "50");
  await user.type(within(form).getByTestId("result-601-eggs"), "0");
  await user.type(within(form).getByTestId("result-601-strongyle"), "0");
  await user.click(within(form).getByTestId("result-601-sedimentation"));
}

describe("quarantine-v2 round B (independent): the samples and results page", () => {
  it("never drops a typed Fasciola count from the pooled result while Save stays enabled", async () => {
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    const form = await screen.findByTestId("result-form-601");
    await fillCount(user, form);
    await user.type(within(form).getByTestId("result-601-fasciola"), "1,200");
    const save = within(form).getByTestId("result-601-save");
    if (!(save as HTMLButtonElement).disabled) {
      await user.click(save);
      await waitFor(() => expect(resultBodies).toHaveLength(1));
      // The typed liver-fluke count reaches the server (it books the batch's
      // triclabendazole); a request without it records 'no fluke eggs'.
      expect(resultBodies[0]!.results[0]).toHaveProperty("fasciola_epg", 1200);
    } else {
      expect(resultBodies).toHaveLength(0);
    }
  });

  it("sends a plain Fasciola count with sedimentation", async () => {
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    const form = await screen.findByTestId("result-form-601");
    await fillCount(user, form);
    await user.type(within(form).getByTestId("result-601-fasciola"), "40");
    await user.type(within(form).getByTestId("result-601-amphistome"), "20");
    await user.click(within(form).getByTestId("result-601-save"));
    await waitFor(() => expect(resultBodies).toHaveLength(1));
    expect(resultBodies[0]!.results[0]).toMatchObject({
      test: "FEC",
      result: "NEGATIVE",
      fec_method: "MCMASTER",
      strongyle_epg: 0,
      sedimentation_done: true,
      fasciola_epg: 40,
      amphistome_epg: 20,
    });
  });

  it("shows the register's coccidiosis rule with a positive OPG, not a wait for the vet", async () => {
    current = dungPage({
      samples: [
        pooled({
          results: [
            {
              id: 71,
              sample_id: 601,
              test: "FEC",
              result: "NEGATIVE",
              resulted_on: "2027-03-03",
              fec_method: "MCMASTER",
              multiplication_factor: 50,
              eggs_counted: 0,
              strongyle_epg: 0,
              opg: 6000,
              recorded_at: "2027-03-03T05:00:00",
              can_void: false,
            },
          ],
        }),
      ],
    });
    renderWithProviders(<TestResultsPage />);
    const card = await screen.findByTestId("sample-601");
    const rule = translate("en", "labTest.page.opgRule");
    expect(card).toHaveTextContent(rule);
    // Register (kids 3 weeks-6 months): watery or bloody scours get a
    // coccidiostat at once (toltrazuril, else amprolium) with fluids.
    expect(rule.toLowerCase()).not.toContain("the vet names");
    expect(rule.toLowerCase()).toMatch(/toltrazuril|amprolium/);
  });

  it("renders the asks in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    current = dungPage({
      task_status: "PENDING",
      title_key: "quarantine_dung_counts",
      samples: [],
      asks: [
        { animal_id: 11, tag: "B7-01", kind: "FEC", tests: ["FEC"], choices: [], optional: [], pool_candidates: [], pool_tags: [], pool_size: 0 },
      ],
      open_asks: [
        { animal_id: 11, tag: "B7-01", kind: "FEC", tests: ["FEC"], choices: [], optional: [], pool_candidates: [], pool_tags: [], pool_size: 0 },
      ],
    });
    renderWithProviders(
      <LanguageProvider>
        <TestResultsPage />
      </LanguageProvider>,
    );
    const row = await screen.findByTestId("ask-0");
    expect(row).toHaveTextContent(translate("te", "labTest.kind.FEC"));
    expect(row).toHaveTextContent(translate("te", "labTest.page.noSample"));
    expect(row.textContent ?? "").not.toMatch(/labTest\./);
    expect(translate("te", "labTest.kind.FEC")).not.toEqual(translate("en", "labTest.kind.FEC"));
  });

  // Verification round 2: the server's floor refusal (IR5) reaches the worker
  // in Telugu, naming the goat and the first day her count counts, never the
  // English detail (a Telugu-speaking crew must know when to come back).
  it("shows a count refused as too early in Telugu, with the goat and the day", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const fecAsk = {
      animal_id: 11,
      tag: "B7-01",
      kind: "FEC",
      tests: ["FEC"],
      choices: [],
      optional: [],
      pool_candidates: [],
      pool_tags: [],
      pool_size: 0,
    };
    current = dungPage({
      task_status: "PENDING",
      title_key: "quarantine_dung_counts",
      samples: [],
      asks: [fecAsk],
      open_asks: [fecAsk],
    });
    const refusals: Record<string, unknown>[] = [];
    server.use(
      http.post("/api/health/test-results/samples", async ({ request }) => {
        refusals.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json(
          {
            detail: "Too early for B7-01's sample: take it on or after 2027-03-19",
            reason: "SAMPLE_NOT_DUE",
            params: { tag: "B7-01", from: "2027-03-19" },
          },
          { status: 422 },
        );
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <TestResultsPage />
      </LanguageProvider>,
    );
    await screen.findByTestId("ask-0");
    const save = await screen.findByTestId("lab-results-save");
    await waitFor(() => expect(save).not.toBeDisabled());
    await user.click(save);
    await waitFor(() => expect(refusals).toHaveLength(1));
    const alert = await screen.findByTestId("lab-results-error");
    const text = alert.textContent ?? "";
    expect(text).toContain("B7-01");
    expect(text).not.toContain("Too early for");
    expect(text).not.toContain("2027-03-19");
    expect(text).toContain(translate("te", "serverErrors.sampleNotDue", { tag: "B7-01", date: "" }).split(":")[0]!.trim());
  });
});

// Verification round 4: repair 3's Fasciola requirement on the pooled count
// (R4, R16 (2)) must never trap a spoiled pool, and its note reads in Telugu.
describe("quarantine-v2 round B (independent, round 4): the pooled sample's fluke count", () => {
  it("saves a spoiled pool as SAMPLE_FAILED even after sedimentation was ticked with no Fasciola count", async () => {
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    const form = await screen.findByTestId("result-form-601");
    await user.click(within(form).getByTestId("result-601-method"));
    await user.click(await screen.findByRole("option", { name: translate("en", "labTest.method.MCMASTER") }));
    await user.type(within(form).getByTestId("result-601-factor"), "50");
    await user.type(within(form).getByTestId("result-601-eggs"), "6");
    await user.type(within(form).getByTestId("result-601-strongyle"), "300");
    await user.click(within(form).getByTestId("result-601-sedimentation"));
    const save = within(form).getByTestId("result-601-save");
    expect(save).toBeDisabled();
    expect(within(form).getByTestId("result-601-fasciola-required")).toBeInTheDocument();
    // The lab says the pot leaked: the whole count is a spoiled sample.
    await user.click(within(form).getByTestId("result-601-spoiled"));
    expect(within(form).queryByTestId("result-601-fasciola-required")).not.toBeInTheDocument();
    expect(save).toBeEnabled();
    await user.click(save);
    await waitFor(() => expect(resultBodies).toHaveLength(1));
    expect(resultBodies[0]!.results[0]).toMatchObject({ test: "FEC", result: "SAMPLE_FAILED" });
    expect(resultBodies[0]!.results[0]).not.toHaveProperty("fasciola_epg");
    expect(resultBodies[0]!.results[0]).not.toHaveProperty("strongyle_epg");
  });

  it("shows the no-fluke-count note and the Fasciola request in Telugu, never an English key", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <TestResultsPage />
      </LanguageProvider>,
    );
    const form = await screen.findByTestId("result-form-601");
    await user.click(within(form).getByTestId("result-601-method"));
    await user.click(await screen.findByRole("option", { name: translate("te", "labTest.method.MCMASTER") }));
    await user.type(within(form).getByTestId("result-601-factor"), "50");
    await user.type(within(form).getByTestId("result-601-eggs"), "0");
    await user.type(within(form).getByTestId("result-601-strongyle"), "0");
    const note = within(form).getByTestId("result-601-no-fluke-count");
    expect(note).toHaveTextContent(translate("te", "labTest.page.poolNoFlukeCount"));
    expect(note.textContent ?? "").not.toMatch(/labTest\.|liver fluke/);
    await user.click(within(form).getByTestId("result-601-sedimentation"));
    const ask = within(form).getByTestId("result-601-fasciola-required");
    expect(ask).toHaveTextContent(translate("te", "labTest.page.fasciolaRequired"));
    expect(translate("te", "labTest.page.fasciolaRequired")).not.toEqual(
      translate("en", "labTest.page.fasciolaRequired"),
    );
    await user.type(within(form).getByTestId("result-601-fasciola"), "0");
    expect(within(form).getByTestId("result-601-save")).toBeEnabled();
  });
});
