/**
 * quarantine-v2 round B, repair 1: the arrival check and the batch page.
 *
 * - RF-07: a weight over the species' 150 kg shows animals.validation.weightMax;
 *   the footbath and sexes-apart questions are Yes/No answers, with
 *   quarantine.arrival.answerYesNo and Save held until both are given; an
 *   unreadable temperature, body score or age is named under its field; a
 *   WEIGHT_CONFIRM_REQUIRED answer shows her reference and the 're-weighed'
 *   tick, and the form is sent again with weight_confirmed for her.
 * - RF-13: a test reactor's case is labelled from the server's `reactor`,
 *   never from its kind; a swollen testicle awaits the vet's clearance.
 * - RF-16: the day-30 visit's record has a void control (for whoever the
 *   server allows: can_void), posting its reason with an Idempotency-Key.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { InspectionOut, QuarantineBatchOut, QuarantineGoatOut } from "@/api/generated/models";
import { formatNumber } from "@/lib/format";
import { translate } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import ArrivalPage from "./arrival/page";
import BatchPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/quarantine/7",
  useSearchParams: () => new URLSearchParams("task_id=31"),
  useParams: () => ({ batchId: "7" }),
}));
const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), message: vi.fn() }));
vi.mock("@/lib/toast", () => ({ toast: toastMock }));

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

function goat(overrides: Partial<QuarantineGoatOut> = {}): QuarantineGoatOut {
  return {
    animal_id: 11,
    tag: "B7-01",
    sex: "F",
    status: "ACTIVE",
    current_bucket: "QUARANTINE",
    age_known: false,
    estimated_dob: "2026-05-01",
    in_brucellosis_cohort: true,
    findings: [],
    samples: [],
    bars: [],
    investigation: null,
    ...overrides,
  };
}

function batch(overrides: Partial<QuarantineBatchOut> = {}): QuarantineBatchOut {
  return {
    batch_id: 7,
    purchase_date: "2027-03-01",
    sex: "F",
    purpose: "FATTENING",
    goats: [goat()],
    inspections: [],
    pooled_samples: [],
    steps: [],
    ...overrides,
  };
}

function visit(overrides: Partial<InspectionOut> = {}): InspectionOut {
  return {
    id: 9,
    purchase_batch_id: 7,
    kind: "VET_VISIT",
    inspected_on: "2027-03-31",
    sexes_apart: true,
    recorded_at: "2027-03-31T05:00:00",
    checks: [],
    can_void: true,
    ...overrides,
  };
}

let current: QuarantineBatchOut;
let reads: number;
let arrivalBodies: Record<string, unknown>[];
let arrivalAnswers: (() => Response)[];
let visitVoids: { id: string; body: Record<string, unknown>; key: string | null }[];

beforeEach(() => {
  current = batch();
  reads = 0;
  arrivalBodies = [];
  arrivalAnswers = [];
  visitVoids = [];
  toastMock.success.mockClear();
  server.use(
    permissionsHandler(["health.view", "health.manage", "tasks.view"]),
    http.get("/api/quarantine/batches/:batchId", () => {
      reads += 1;
      return HttpResponse.json(current);
    }),
    http.post("/api/quarantine/batches/:batchId/arrival-inspection", async ({ request }) => {
      arrivalBodies.push((await request.json()) as Record<string, unknown>);
      const answer = arrivalAnswers.shift();
      if (answer) return answer();
      return HttpResponse.json({
        inspection: { id: 5, purchase_batch_id: 7, kind: "ARRIVAL", inspected_on: "2027-03-01", sexes_apart: true, recorded_at: "2027-03-01T05:00:00" },
        findings: [],
        created_task_ids: [],
      });
    }),
    http.post("/api/quarantine/inspections/:inspectionId/void", async ({ request, params }) => {
      visitVoids.push({
        id: String(params.inspectionId),
        body: (await request.json()) as Record<string, unknown>,
        key: request.headers.get("Idempotency-Key"),
      });
      return HttpResponse.json({ inspection: visit({ voided_at: "2027-03-31T06:00:00", can_void: false }), skipped_task_ids: [] });
    }),
  );
});

type User = ReturnType<typeof userEvent.setup>;

async function fill(user: User, values: Record<string, string>) {
  for (const [name, value] of Object.entries(values)) {
    const input = screen.getByTestId(`arrival-11-${name}`);
    await user.clear(input);
    await user.type(input, value);
  }
}

describe("RF-07: the arrival check's answers", () => {
  it("holds Save until both Yes/No answers are given", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ArrivalPage />);
    await screen.findByTestId("arrival-goat-11");
    await fill(user, { temperature: "39.2", weight: "24", famacha: "2", bcs: "3" });
    const save = screen.getByTestId("arrival-save");
    expect(screen.getByTestId("arrival-answer-yes-no")).toHaveTextContent(EN("quarantine.arrival.answerYesNo"));
    expect(save).toBeDisabled();
    await user.click(screen.getByTestId("arrival-footbath-no"));
    expect(screen.getByTestId("arrival-footbath-no")).toHaveAttribute("aria-pressed", "true");
    expect(save).toBeDisabled();
    await user.click(screen.getByTestId("arrival-sexes-apart-yes"));
    expect(screen.queryByTestId("arrival-answer-yes-no")).not.toBeInTheDocument();
    expect(save).toBeEnabled();
    await user.click(save);
    await waitFor(() => expect(arrivalBodies).toHaveLength(1));
    expect(arrivalBodies[0]).toMatchObject({ footbath_done: false, sexes_apart: true });
  });

  it("names a weight over 150 kg and the unreadable numbers", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ArrivalPage />);
    await screen.findByTestId("arrival-goat-11");
    await user.click(screen.getByTestId("arrival-footbath-yes"));
    await user.click(screen.getByTestId("arrival-sexes-apart-yes"));
    await fill(user, { temperature: "39,6", weight: "245", famacha: "2", bcs: "x", age: "2 mo" });
    expect(screen.getByTestId("arrival-11-weight-invalid")).toHaveTextContent(
      EN("animals.validation.weightMax", { max: 150 }),
    );
    for (const field of ["temperature", "bcs", "age"]) {
      expect(screen.getByTestId(`arrival-11-${field}-invalid`), field).toHaveTextContent(
        EN("quarantine.arrival.fieldInvalid"),
      );
      expect(screen.getByTestId(`arrival-11-${field}`)).toHaveAttribute("aria-invalid", "true");
    }
    const save = screen.getByTestId("arrival-save");
    expect(save).toBeDisabled();
    await fill(user, { temperature: "39.6", weight: "24", bcs: "3", age: "20" });
    for (const field of ["temperature", "weight", "bcs", "age"]) {
      expect(screen.queryByTestId(`arrival-11-${field}-invalid`), field).not.toBeInTheDocument();
    }
    expect(save).toBeEnabled();
    expect(arrivalBodies).toHaveLength(0);
  });

  it("shows the server's weight question with the tick, and resends with weight_confirmed", async () => {
    const user = userEvent.setup();
    arrivalAnswers.push(() =>
      HttpResponse.json(
        {
          detail: "B7-01: 72 kg is far from her reference of 24 kg: weigh her again and confirm",
          code: "VALIDATION_ERROR",
          reason: "WEIGHT_CONFIRM_REQUIRED",
          params: { tag: "B7-01", weight: 72, reference: 24, reference_kind: "BATCH_AVERAGE" },
        },
        { status: 422 },
      ),
    );
    renderWithProviders(<ArrivalPage />);
    await screen.findByTestId("arrival-goat-11");
    await user.click(screen.getByTestId("arrival-footbath-yes"));
    await user.click(screen.getByTestId("arrival-sexes-apart-yes"));
    await fill(user, { temperature: "39.2", weight: "72", famacha: "2", bcs: "3" });
    await user.click(screen.getByTestId("arrival-save"));
    await waitFor(() => expect(arrivalBodies).toHaveLength(1));
    expect((arrivalBodies[0]!.goats as Record<string, unknown>[])[0]).not.toHaveProperty("weight_confirmed");
    const question = await screen.findByTestId("arrival-11-weight-question");
    expect(question).toHaveTextContent(
      EN("quarantine.arrival.weightReference", {
        tag: "B7-01",
        weight: formatNumber(72, { maximumFractionDigits: 2 }),
        reference: formatNumber(24, { maximumFractionDigits: 2 }),
        kind: EN("quarantine.arrival.referenceKind.BATCH_AVERAGE"),
      }),
    );
    expect(within(question).getByText(EN("quarantine.arrival.weightConfirm"))).toBeInTheDocument();
    expect(screen.getByTestId("arrival-error")).toHaveTextContent(
      EN("serverErrors.weightConfirmRequired", { tag: "B7-01", weight: "72.0", reference: "24.0" }),
    );
    await user.click(screen.getByTestId("arrival-11-weight-confirm"));
    await user.click(screen.getByTestId("arrival-save"));
    await waitFor(() => expect(arrivalBodies).toHaveLength(2));
    expect((arrivalBodies[1]!.goats as Record<string, unknown>[])[0]).toMatchObject({
      animal_id: 11,
      weight_kg: "72",
      weight_confirmed: true,
    });
  });

  it("drops the tick when the weight is changed", async () => {
    const user = userEvent.setup();
    arrivalAnswers.push(() =>
      HttpResponse.json(
        {
          detail: "B7-01: 72 kg is far from her reference",
          code: "VALIDATION_ERROR",
          reason: "WEIGHT_CONFIRM_REQUIRED",
          params: { tag: "B7-01", weight: 72, reference: 24, reference_kind: "EARLIER_WEIGHT" },
        },
        { status: 422 },
      ),
    );
    renderWithProviders(<ArrivalPage />);
    await screen.findByTestId("arrival-goat-11");
    await user.click(screen.getByTestId("arrival-footbath-yes"));
    await user.click(screen.getByTestId("arrival-sexes-apart-yes"));
    await fill(user, { temperature: "39.2", weight: "72", famacha: "2", bcs: "3" });
    await user.click(screen.getByTestId("arrival-save"));
    await screen.findByTestId("arrival-11-weight-question");
    await user.click(screen.getByTestId("arrival-11-weight-confirm"));
    await fill(user, { weight: "27" });
    expect(screen.queryByTestId("arrival-11-weight-question")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("arrival-save"));
    await waitFor(() => expect(arrivalBodies).toHaveLength(2));
    expect((arrivalBodies[1]!.goats as Record<string, unknown>[])[0]).not.toHaveProperty("weight_confirmed");
  });
});

describe("RF-13: the reactor label and the clearance a swollen testicle awaits", () => {
  it("reads the reactor from the server, never from the kind", async () => {
    current = batch({
      goats: [
        goat({
          animal_id: 11,
          sex: "M",
          investigation: { id: 3, kind: "ORCHITIS", status: "OPEN", started_on: "2027-03-01", reactor: true },
          findings: [
            {
              id: 81, animal_id: 11, animal_tag: "B7-01", purchase_batch_id: 7, inspection_id: 5,
              kind: "ORCHITIS", found_on: "2027-03-01", needs_clearance: true, cleared_on: null,
            },
          ],
        }),
        goat({
          animal_id: 12,
          tag: "B7-02",
          investigation: { id: 4, kind: "RBPT", status: "OPEN", started_on: "2027-03-02", reactor: false },
        }),
      ],
    });
    renderWithProviders(<BatchPage />);
    expect(await screen.findByTestId("goat-investigation-reactor-11")).toHaveTextContent(
      EN("quarantine.investigation.reactor"),
    );
    expect(screen.getByTestId("goat-investigation-12")).toBeInTheDocument();
    expect(screen.queryByTestId("goat-investigation-reactor-12")).not.toBeInTheDocument();
    const finding = screen.getByTestId("finding-81");
    expect(finding).toHaveAttribute("data-awaiting-clearance", "true");
    expect(finding).toHaveTextContent(EN("quarantine.finding.ORCHITIS"));
    expect(within(finding).getByTestId("finding-awaiting-81")).toHaveTextContent(EN("quarantine.batch.awaitingClearance"));
    expect(within(finding).getByTestId("finding-clear-81")).toBeInTheDocument();
  });
});

describe("RF-16: the day-30 visit's void", () => {
  it("posts the reason with an Idempotency-Key and reloads", async () => {
    const user = userEvent.setup();
    current = batch({ inspections: [visit()] });
    renderWithProviders(<BatchPage />);
    const line = await screen.findByTestId("quarantine-visit-9");
    expect(line).toHaveTextContent(EN("quarantine.inspection.visitRecorded"));
    const before = reads;
    await user.click(within(line).getByTestId("quarantine-visit-void-9"));
    const dialog = await screen.findByTestId("visit-void-dialog");
    const confirm = within(dialog).getByTestId("visit-void-confirm");
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByTestId("visit-void-reason"), "Recorded on the wrong batch");
    await user.click(confirm);
    await waitFor(() => expect(visitVoids).toHaveLength(1));
    expect(visitVoids[0]).toMatchObject({ id: "9", body: { reason: "Recorded on the wrong batch" } });
    expect(visitVoids[0]!.key).toBeTruthy();
    await waitFor(() => expect(toastMock.success).toHaveBeenCalledWith(EN("quarantine.inspection.voidedToast")));
    await waitFor(() => expect(reads).toBeGreaterThan(before));
  });

  it("offers no void when the server does not allow it", async () => {
    current = batch({ inspections: [visit({ can_void: false })] });
    renderWithProviders(<BatchPage />);
    await screen.findByTestId("quarantine-visit-9");
    expect(screen.queryByTestId("quarantine-visit-void-9")).not.toBeInTheDocument();
  });
});
