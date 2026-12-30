/**
 * quarantine-v2 round B: the samples and results page (QV-F03's round-B half,
 * QV-F04's generic test-result dialog).
 *
 * - The duty's open asks: a goat's dung sample with its pot, 'No sample
 *   today' with its reason, and a scan whose result is entered with it; the
 *   save posts every included row with an Idempotency-Key.
 * - The day-30 visit cannot save until the sexes-apart question is answered.
 * - A worm count's result is POSITIVE exactly when strongyle-type eggs are
 *   typed, and needs its method; a voided result posts its reason.
 * - A health.view holder reads the samples but records nothing.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { LabResultsPageOut, LabSampleOut } from "@/api/generated/models";
import { translate } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import TestResultsPage from "./page";

const { pushMock, search } = vi.hoisted(() => ({ pushMock: vi.fn(), search: { value: "task_id=41" } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/samples",
  useSearchParams: () => new URLSearchParams(search.value),
  useParams: () => ({}),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);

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
    id: 501,
    animal_id: 11,
    animal_tag: "B7-01",
    purchase_batch_id: 7,
    task_id: 41,
    kind: "FEC",
    sampled_on: "2027-03-18",
    pot_number: "P1",
    pool_animal_ids: [],
    tests_requested: ["FEC"],
    stored_frozen: false,
    no_sample_reason: null,
    outcome_note: null,
    recorded_at: "2027-03-18T05:00:00",
    voided_at: null,
    results: [],
    can_void: false,
    ...overrides,
  };
}

function countsPage(overrides: Partial<LabResultsPageOut> = {}): LabResultsPageOut {
  const asks = [
    { animal_id: 11, tag: "B7-01", kind: "FEC", tests: ["FEC"], choices: [], optional: [], pool_candidates: [], pool_tags: [], pool_size: 0 },
    { animal_id: 12, tag: "B7-02", kind: "FEC", tests: ["FEC"], choices: [], optional: [], pool_candidates: [], pool_tags: [], pool_size: 0 },
  ];
  return {
    task_id: 41,
    task_status: "PENDING",
    title_key: "quarantine_dung_counts",
    purchase_batch_id: 7,
    asks,
    open_asks: asks,
    needs_sexes_apart: false,
    samples: [],
    ...overrides,
  };
}

let current: LabResultsPageOut;
let sampleBodies: { body: Record<string, unknown>; key: string | null }[];
let resultBodies: Record<string, unknown>[];
let voidBodies: Record<string, unknown>[];

beforeEach(() => {
  pushMock.mockClear();
  search.value = "task_id=41";
  current = countsPage();
  sampleBodies = [];
  resultBodies = [];
  voidBodies = [];
  server.use(
    permissionsHandler(["health.view", "health.manage", "tasks.view"]),
    http.get("/api/health/test-results", () => HttpResponse.json(current)),
    http.post("/api/health/test-results/samples", async ({ request }) => {
      sampleBodies.push({
        body: (await request.json()) as Record<string, unknown>,
        key: request.headers.get("Idempotency-Key"),
      });
      return HttpResponse.json({ task_id: 41, task_status: "DONE", samples: [], notes: {}, created_task_ids: [] });
    }),
    http.post("/api/health/test-results/samples/:sampleId/results", async ({ request }) => {
      resultBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ sample: sample(), created_task_ids: [] });
    }),
    http.post("/api/health/test-results/results/:resultId/void", async ({ request }) => {
      voidBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ result: { id: 9, sample_id: 501, test: "FEC", result: "POSITIVE", resulted_on: "2027-03-20", recorded_at: "2027-03-20T05:00:00" }, skipped_task_ids: [3] });
    }),
  );
});

describe("quarantine-v2 round B: the samples and results page", () => {
  it("posts each goat's sample, and 'no sample today' with its reason", async () => {
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    expect(await screen.findByTestId("ask-0")).toHaveTextContent("B7-01");
    await user.type(screen.getByTestId("ask-pot-0"), "P1");
    await user.click(screen.getByTestId("ask-nosample-1"));
    const save = screen.getByTestId("lab-results-save");
    expect(save).toBeDisabled();
    await user.type(screen.getByTestId("ask-reason-1"), "Gave no dung");
    await user.click(save);
    await waitFor(() => expect(sampleBodies).toHaveLength(1));
    expect(sampleBodies[0]!.key).toBeTruthy();
    expect(sampleBodies[0]!.body).toEqual({
      task_id: 41,
      rows: [
        { animal_id: 11, kind: "FEC", tests: ["FEC"], pot_number: "P1" },
        { animal_id: 12, kind: "FEC", no_sample_reason: "Gave no dung" },
      ],
    });
  });

  it("asks the day-30 visit's sexes-apart answer, and a scan's result with its row", async () => {
    current = countsPage({
      title_key: "quarantine_vet_visit",
      needs_sexes_apart: true,
      open_asks: [
        { animal_id: 11, tag: "B7-01", kind: "PREGNANCY_SCAN", tests: ["PREGNANCY_SCAN"], choices: [], optional: [], pool_candidates: [], pool_tags: [], pool_size: 0 },
      ],
    });
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    await screen.findByTestId("ask-0");
    const save = screen.getByTestId("lab-results-save");
    expect(save).toBeDisabled();
    await user.click(screen.getByTestId("ask-scan-result-0"));
    await user.click(await screen.findByRole("option", { name: EN("labTest.result.OPEN") }));
    await user.click(screen.getByTestId("ask-scan-route-0"));
    await user.click(await screen.findByRole("option", { name: EN("labTest.route.TRANSRECTAL") }));
    expect(save).toBeDisabled();
    await user.click(screen.getByTestId("lab-sexes-apart-yes"));
    await user.click(save);
    await waitFor(() => expect(sampleBodies).toHaveLength(1));
    expect(sampleBodies[0]!.body).toMatchObject({
      sexes_apart: true,
      rows: [
        {
          animal_id: 11,
          kind: "PREGNANCY_SCAN",
          results: [{ test: "PREGNANCY_SCAN", result: "OPEN", scan_route: "TRANSRECTAL" }],
        },
      ],
    });
    await waitFor(() => expect(pushMock).not.toHaveBeenCalled());
  });

  it("enters a worm count whose result follows its strongyle eggs, and voids a wrong one", async () => {
    current = countsPage({
      open_asks: [],
      samples: [
        sample(),
        sample({
          id: 502,
          animal_id: 12,
          animal_tag: "B7-02",
          results: [
            { id: 9, sample_id: 502, test: "FEC", result: "POSITIVE", resulted_on: "2027-03-20", strongyle_epg: 150, recorded_at: "2027-03-20T05:00:00", can_void: true },
          ],
        }),
      ],
    });
    const user = userEvent.setup();
    renderWithProviders(<TestResultsPage />);
    const form = await screen.findByTestId("result-form-501");
    const saveResult = within(form).getByTestId("result-501-save");
    await user.type(within(form).getByTestId("result-501-factor"), "50");
    await user.type(within(form).getByTestId("result-501-eggs"), "2");
    await user.type(within(form).getByTestId("result-501-strongyle"), "100");
    expect(saveResult).toBeDisabled();
    await user.click(within(form).getByTestId("result-501-method"));
    await user.click(await screen.findByRole("option", { name: EN("labTest.method.MCMASTER") }));
    await user.click(saveResult);
    await waitFor(() => expect(resultBodies).toHaveLength(1));
    expect(resultBodies[0]).toMatchObject({
      results: [
        {
          test: "FEC",
          result: "POSITIVE",
          fec_method: "MCMASTER",
          multiplication_factor: 50,
          eggs_counted: 2,
          strongyle_epg: 100,
        },
      ],
    });
    await user.click(screen.getByTestId("result-void-9"));
    const dialog = await screen.findByTestId("result-void-dialog");
    await user.type(within(dialog).getByTestId("result-void-reason"), "Wrong pot read");
    await user.click(within(dialog).getByTestId("result-void-confirm"));
    await waitFor(() => expect(voidBodies).toEqual([{ reason: "Wrong pot read" }]));
  });

  it("shows a health.view holder the samples, with nothing to record", async () => {
    server.use(permissionsHandler(["health.view", "tasks.view"]));
    current = countsPage({ samples: [sample()] });
    renderWithProviders(<TestResultsPage />);
    expect(await screen.findByTestId("sample-501")).toBeInTheDocument();
    expect(screen.queryByTestId("lab-results-save")).not.toBeInTheDocument();
    expect(screen.queryByTestId("result-form-501")).not.toBeInTheDocument();
    expect(screen.getByTestId("sample-501")).toHaveTextContent(EN("labTest.page.waiting"));
  });
});
