/**
 * quarantine-v2 round B: the batch page and the arrival check (QV-S09's
 * screen half, QV-F03's round-B half).
 *
 * - The arrival form lists every goat of the batch in quarantine, needs each
 *   one's temperature, weight, FAMACHA and body score, carries OD-3's
 *   one-batch line, and posts the findings, the signs, the footbath and the
 *   sexes-apart answer with the duty's id and an Idempotency-Key.
 * - The batch page names a goat of unknown age, her findings and bars; the
 *   vet clears a finding with its reference type, reference and name.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { QuarantineBatchOut } from "@/api/generated/models";
import { translate } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import ArrivalPage from "./arrival/page";
import BatchPage from "./page";

const { pushMock, search } = vi.hoisted(() => ({ pushMock: vi.fn(), search: { value: "task_id=31" } }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/quarantine/7",
  useSearchParams: () => new URLSearchParams(search.value),
  useParams: () => ({ batchId: "7" }),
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

function batch(overrides: Partial<QuarantineBatchOut> = {}): QuarantineBatchOut {
  return {
    batch_id: 7,
    purchase_date: "2027-03-01",
    sex: "F",
    purpose: "FATTENING",
    goats: [
      {
        animal_id: 11, tag: "B7-01", sex: "F", status: "ACTIVE", current_bucket: "QUARANTINE",
        age_known: false, estimated_dob: "2026-05-01", in_brucellosis_cohort: true,
        findings: [], samples: [], bars: [], investigation: null,
      },
      {
        animal_id: 12, tag: "B7-02", sex: "F", status: "ACTIVE", current_bucket: "QUARANTINE",
        age_known: true, estimated_dob: "2026-05-01", in_brucellosis_cohort: true,
        findings: [
          {
            id: 81, animal_id: 12, animal_tag: "B7-02", purchase_batch_id: 7, inspection_id: 5,
            kind: "ORF", found_on: "2027-03-01", needs_clearance: true, cleared_on: null,
          },
        ],
        samples: [],
        bars: [{ reason: "BRUCELLOSIS_POSITIVE", slaughter_only: true, placed_on: "2027-04-02" }],
        investigation: null,
      },
      {
        animal_id: 13, tag: "B7-03", sex: "F", status: "SOLD", current_bucket: "QUARANTINE",
        age_known: true, estimated_dob: "2026-05-01", in_brucellosis_cohort: false,
        findings: [], samples: [], bars: [], investigation: null,
      },
    ],
    inspections: [],
    pooled_samples: [],
    steps: [],
    ...overrides,
  };
}

let current: QuarantineBatchOut;
let arrivalBodies: { body: Record<string, unknown>; key: string | null }[];
let clearBodies: Record<string, unknown>[];

beforeEach(() => {
  pushMock.mockClear();
  search.value = "task_id=31";
  current = batch();
  arrivalBodies = [];
  clearBodies = [];
  server.use(
    permissionsHandler(["health.view", "health.manage", "tasks.view"]),
    http.get("/api/quarantine/batches/:batchId", () => HttpResponse.json(current)),
    http.post("/api/quarantine/batches/:batchId/arrival-inspection", async ({ request }) => {
      arrivalBodies.push({
        body: (await request.json()) as Record<string, unknown>,
        key: request.headers.get("Idempotency-Key"),
      });
      return HttpResponse.json({
        inspection: { id: 5, purchase_batch_id: 7, kind: "ARRIVAL", inspected_on: "2027-03-01", sexes_apart: true, recorded_at: "2027-03-01T05:00:00" },
        findings: [],
        created_task_ids: [],
      });
    }),
    http.post("/api/quarantine/findings/:findingId/clear", async ({ request }) => {
      clearBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({
        finding: { id: 81, animal_id: 12, kind: "ORF", found_on: "2027-03-01", cleared_on: "2027-03-10", vet_name: "Dr Rao" },
        closed_task_ids: [],
      });
    }),
  );
});

async function fill(user: ReturnType<typeof userEvent.setup>, animalId: number, values: Record<string, string>) {
  for (const [name, value] of Object.entries(values)) {
    await user.type(screen.getByTestId(`arrival-${animalId}-${name}`), value);
  }
}

describe("quarantine-v2 round B: the arrival check", () => {
  it("lists the goats in quarantine, needs each one's checks, and posts the findings", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ArrivalPage />);
    expect(await screen.findByTestId("arrival-goat-11")).toHaveTextContent("B7-01");
    expect(screen.getByTestId("arrival-goat-12")).toBeInTheDocument();
    expect(screen.queryByTestId("arrival-goat-13")).not.toBeInTheDocument();
    expect(screen.getByTestId("quarantine-arrival-one-batch")).toHaveTextContent(EN("quarantine.arrival.oneBatch"));
    const save = screen.getByTestId("arrival-save");
    await fill(user, 11, { temperature: "39.2", weight: "24", famacha: "2", bcs: "3", age: "9" });
    expect(save).toBeDisabled();
    await fill(user, 12, { temperature: "40.4", weight: "21.5", famacha: "3", bcs: "2.5" });
    // Repair 2 (R2 (1)): the re-take once cool is offered only once she reads
    // 40.0 °C or more and fast breathing is her only sign, so it is typed
    // after the sign is ticked (the body sent is unchanged).
    await user.click(screen.getByTestId("arrival-12-sign-FAST_BREATHING"));
    await fill(user, 12, { recheck: "40.1" });
    await user.click(screen.getByTestId("arrival-11-finding-TICKS"));
    // Repair 1 (amendment c): the footbath and sexes-apart questions are
    // Yes/No answers the recorder gives (never a default No), so the test
    // answers Yes to each where it ticked the boxes before.
    await user.click(screen.getByTestId("arrival-footbath-yes"));
    await user.click(screen.getByTestId("arrival-sexes-apart-yes"));
    expect(save).toBeEnabled();
    await user.click(save);
    await waitFor(() => expect(arrivalBodies).toHaveLength(1));
    expect(arrivalBodies[0]!.key).toBeTruthy();
    expect(arrivalBodies[0]!.body).toEqual({
      task_id: 31,
      footbath_done: true,
      sexes_apart: true,
      goats: [
        {
          animal_id: 11, temperature_c: "39.2", weight_kg: "24", famacha: 2, bcs: "3",
          visibly_late_pregnant: false, hold_signs: [], findings: ["TICKS"], age_months: "9",
        },
        {
          animal_id: 12, temperature_c: "40.4", weight_kg: "21.5", famacha: 3, bcs: "2.5",
          visibly_late_pregnant: false, hold_signs: ["FAST_BREATHING"], findings: [],
          recheck_temperature_c: "40.1",
        },
      ],
    });
    await waitFor(() => expect(pushMock).toHaveBeenCalledWith("/health/quarantine/7"));
  });

  it("says the check is recorded once a live one exists", async () => {
    current = batch({
      inspections: [
        { id: 5, purchase_batch_id: 7, kind: "ARRIVAL", inspected_on: "2027-03-01", sexes_apart: true, recorded_at: "2027-03-01T05:00:00", checks: [], can_void: true },
      ],
    });
    renderWithProviders(<ArrivalPage />);
    expect(await screen.findByTestId("quarantine-arrival-done")).toHaveTextContent(EN("quarantine.arrival.recorded"));
    expect(screen.queryByTestId("arrival-save")).not.toBeInTheDocument();
  });
});

describe("quarantine-v2 round B: the batch page", () => {
  it("names an unknown age, a bar and a finding the vet clears with a reference", async () => {
    search.value = "";
    const user = userEvent.setup();
    renderWithProviders(<BatchPage />);
    expect(await screen.findByTestId("goat-age-unknown-11")).toHaveTextContent(EN("quarantine.batch.ageUnknown"));
    expect(screen.getByTestId("goat-bars-12")).toHaveTextContent(EN("quarantine.bar.BRUCELLOSIS_POSITIVE"));
    expect(screen.getByTestId("finding-81")).toHaveTextContent(EN("quarantine.finding.ORF"));
    expect(screen.getByTestId("quarantine-arrival-record")).toHaveAttribute("href", "/health/quarantine/7/arrival");
    await user.click(screen.getByTestId("finding-clear-81"));
    const dialog = await screen.findByTestId("finding-clear-dialog");
    const confirm = within(dialog).getByTestId("finding-clear-confirm");
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByTestId("finding-clear-reference"), "Scabs dropped, seen today");
    await user.type(within(dialog).getByTestId("finding-clear-vet"), "Dr Rao");
    await user.click(confirm);
    await waitFor(() =>
      expect(clearBodies).toEqual([
        { clearance_kind: "VET_NOTE", reference: "Scabs dropped, seen today", vet_name: "Dr Rao" },
      ]),
    );
  });
});
