/**
 * quarantine-v2 round B, repair 3: the day-1 pooled dung sample is the
 * batch's liver fluke baseline only with its sedimentation's Fasciola count
 * (R4, R16 (2), IR20).
 *
 * - A pooled count saved without sedimentation says, under the form, that it
 *   tells nothing about liver fluke (the server then gives the drenched batch
 *   the fluke drench, to be safe); Save stays enabled and the strongyle count
 *   is sent as typed, with sedimentation_done false.
 * - With sedimentation ticked on a pooled count, the Fasciola eggs per gram
 *   are asked for (0 when none were seen) and Save waits for them; 0 is sent
 *   as 0.
 * - A goat's own count (kind FEC) asks for neither: only the pool decides the
 *   fluke drench.
 * - In Telugu, the note and the request read in Telugu.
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

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/samples",
  useSearchParams: () => new URLSearchParams("task_id=41"),
  useParams: () => ({}),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));

const EN = (key: Parameters<typeof translate>[1]) => translate("en", key);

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

function sample(overrides: Partial<LabSampleOut> = {}): LabSampleOut {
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

function page(samples: LabSampleOut[]): LabResultsPageOut {
  return {
    task_id: 41,
    task_status: "DONE",
    title_key: "quarantine_dung_sample",
    purchase_batch_id: 7,
    asks: [],
    open_asks: [],
    needs_sexes_apart: false,
    samples,
  };
}

let current: LabResultsPageOut;
let resultBodies: { results: Record<string, unknown>[] }[];

beforeEach(() => {
  current = page([sample()]);
  resultBodies = [];
  server.use(
    permissionsHandler(["health.view", "health.manage", "tasks.view"]),
    http.get("/api/health/test-results", () => HttpResponse.json(current)),
    http.post("/api/health/test-results/samples/:sampleId/results", async ({ request }) => {
      resultBodies.push((await request.json()) as { results: Record<string, unknown>[] });
      return HttpResponse.json({ sample: sample(), created_task_ids: [] });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

type User = ReturnType<typeof userEvent.setup>;

async function strongyleCount(user: User, form: HTMLElement, method: string) {
  await user.click(within(form).getByTestId("result-601-method"));
  await user.click(await screen.findByRole("option", { name: method }));
  await user.type(within(form).getByTestId("result-601-factor"), "50");
  await user.type(within(form).getByTestId("result-601-eggs"), "6");
  await user.type(within(form).getByTestId("result-601-strongyle"), "300");
}

describe("repair 3: the pooled sample's liver fluke count", () => {
  it("says a pooled count without sedimentation tells nothing about liver fluke, and still saves it", async () => {
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    const form = await screen.findByTestId("result-form-601");
    await strongyleCount(user, form, EN("labTest.method.MCMASTER"));
    expect(within(form).getByTestId("result-601-no-fluke-count")).toHaveTextContent(
      EN("labTest.page.poolNoFlukeCount"),
    );
    const save = within(form).getByTestId("result-601-save");
    expect(save).toBeEnabled();
    await user.click(save);
    await waitFor(() => expect(resultBodies).toHaveLength(1));
    expect(resultBodies[0]!.results[0]).toMatchObject({
      test: "FEC",
      result: "POSITIVE",
      strongyle_epg: 300,
      sedimentation_done: false,
    });
    expect(resultBodies[0]!.results[0]).not.toHaveProperty("fasciola_epg");
  });

  it("asks for the Fasciola count once sedimentation is ticked, and sends 0 as 0", async () => {
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    const form = await screen.findByTestId("result-form-601");
    await strongyleCount(user, form, EN("labTest.method.MCMASTER"));
    await user.click(within(form).getByTestId("result-601-sedimentation"));
    expect(within(form).queryByTestId("result-601-no-fluke-count")).not.toBeInTheDocument();
    expect(within(form).getByTestId("result-601-fasciola-required")).toHaveTextContent(
      EN("labTest.page.fasciolaRequired"),
    );
    const save = within(form).getByTestId("result-601-save");
    expect(save).toBeDisabled();
    // An amphistome count alone is no Fasciola count.
    await user.type(within(form).getByTestId("result-601-amphistome"), "20");
    expect(save).toBeDisabled();
    await user.type(within(form).getByTestId("result-601-fasciola"), "0");
    expect(within(form).queryByTestId("result-601-fasciola-required")).not.toBeInTheDocument();
    expect(save).toBeEnabled();
    await user.click(save);
    await waitFor(() => expect(resultBodies).toHaveLength(1));
    expect(resultBodies[0]!.results[0]).toMatchObject({
      sedimentation_done: true,
      fasciola_epg: 0,
      amphistome_epg: 20,
    });
  });

  it("asks a goat's own count for neither", async () => {
    current = page([
      sample({ kind: "FEC", animal_id: 11, animal_tag: "B7-01", pool_animal_ids: [], sampled_on: "2027-03-18" }),
    ]);
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    const form = await screen.findByTestId("result-form-601");
    await strongyleCount(user, form, EN("labTest.method.MCMASTER"));
    expect(within(form).queryByTestId("result-601-no-fluke-count")).not.toBeInTheDocument();
    await user.click(within(form).getByTestId("result-601-sedimentation"));
    expect(within(form).queryByTestId("result-601-fasciola-required")).not.toBeInTheDocument();
    expect(within(form).getByTestId("result-601-save")).toBeEnabled();
  });

  it("reads in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <TestResultsPage />
      </LanguageProvider>,
    );
    const form = await screen.findByTestId("result-form-601");
    await strongyleCount(user, form, translate("te", "labTest.method.MCMASTER"));
    expect(within(form).getByTestId("result-601-no-fluke-count")).toHaveTextContent(
      translate("te", "labTest.page.poolNoFlukeCount"),
    );
    await user.click(within(form).getByTestId("result-601-sedimentation"));
    expect(within(form).getByTestId("result-601-fasciola-required")).toHaveTextContent(
      translate("te", "labTest.page.fasciolaRequired"),
    );
  });
});
