/**
 * quarantine-v2 round B, repair 2: the arrival check's re-take once cool
 * (R2 (1), the crew procedure P2 (3)).
 *
 * The re-take is the heat-stress exception for a goat panting after the
 * journey: it is offered only for a goat at 40.0 °C or more whose only sign
 * is fast breathing, with that rule under the field, and sent only for her.
 * Any other feverish goat's reading stands (the vet within 24 hours and a
 * blood smear), whatever a cooler reading would say.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { QuarantineBatchOut, QuarantineGoatOut } from "@/api/generated/models";
import { translate } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import ArrivalPage from "./arrival/page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/quarantine/7/arrival",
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

const BATCH: QuarantineBatchOut = {
  batch_id: 7,
  purchase_date: "2027-03-01",
  sex: "F",
  purpose: "FATTENING",
  goats: [goat()],
  inspections: [],
  pooled_samples: [],
  steps: [],
};

let bodies: Record<string, unknown>[];

beforeEach(() => {
  bodies = [];
  toastMock.success.mockClear();
  server.use(
    permissionsHandler(["health.view", "health.manage", "tasks.view"]),
    http.get("/api/quarantine/batches/:batchId", () => HttpResponse.json(BATCH)),
    http.post("/api/quarantine/batches/:batchId/arrival-inspection", async ({ request }) => {
      bodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({
        inspection: {
          id: 5,
          purchase_batch_id: 7,
          kind: "ARRIVAL",
          inspected_on: "2027-03-01",
          sexes_apart: true,
          recorded_at: "2027-03-01T05:00:00",
        },
        findings: [],
        created_task_ids: [],
      });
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

function sentGoat(index: number): Record<string, unknown> {
  return (bodies[index]!.goats as Record<string, unknown>[])[0]!;
}

describe("repair 2: the re-take once cool", () => {
  it("is offered only for a hot goat whose only sign is fast breathing, with the rule under it", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ArrivalPage />);
    await screen.findByTestId("arrival-goat-11");
    expect(screen.queryByTestId("arrival-11-recheck")).not.toBeInTheDocument();
    await fill(user, { temperature: "40.6", weight: "24", famacha: "2", bcs: "3" });
    // Hot with no sign at all: her reading stands.
    expect(screen.queryByTestId("arrival-11-recheck")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("arrival-11-sign-FAST_BREATHING"));
    expect(screen.getByTestId("arrival-11-recheck")).toBeInTheDocument();
    expect(screen.getByTestId("arrival-11-recheck-hint")).toHaveTextContent(EN("quarantine.arrival.recheckHint"));
    // Fast breathing and a cough: no re-take.
    await user.click(screen.getByTestId("arrival-11-sign-COUGH"));
    expect(screen.queryByTestId("arrival-11-recheck")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("arrival-11-sign-COUGH"));
    // Breathing fast but under 40.0 °C: nothing to re-take.
    await fill(user, { temperature: "39.8" });
    expect(screen.queryByTestId("arrival-11-recheck")).not.toBeInTheDocument();
    await fill(user, { temperature: "40.0" });
    expect(screen.getByTestId("arrival-11-recheck")).toBeInTheDocument();
  });

  it("sends the re-take only while she may have one, and never holds Save on a hidden one", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ArrivalPage />);
    await screen.findByTestId("arrival-goat-11");
    await user.click(screen.getByTestId("arrival-footbath-yes"));
    await user.click(screen.getByTestId("arrival-sexes-apart-yes"));
    await fill(user, { temperature: "40.3", weight: "24", famacha: "2", bcs: "3" });
    await user.click(screen.getByTestId("arrival-11-sign-FAST_BREATHING"));
    await fill(user, { recheck: "39.6" });
    // A cough ticked after the re-take was typed: the re-take is not sent.
    await user.click(screen.getByTestId("arrival-11-sign-COUGH"));
    const save = screen.getByTestId("arrival-save");
    expect(save).toBeEnabled();
    await user.click(save);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(sentGoat(0)).not.toHaveProperty("recheck_temperature_c");
    expect(sentGoat(0)).toMatchObject({ temperature_c: "40.3", hold_signs: ["FAST_BREATHING", "COUGH"] });
  });

  it("sends the panting goat's re-take", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ArrivalPage />);
    await screen.findByTestId("arrival-goat-11");
    await user.click(screen.getByTestId("arrival-footbath-yes"));
    await user.click(screen.getByTestId("arrival-sexes-apart-yes"));
    await fill(user, { temperature: "40.3", weight: "24", famacha: "2", bcs: "3" });
    await user.click(screen.getByTestId("arrival-11-sign-FAST_BREATHING"));
    await fill(user, { recheck: "39.6" });
    await user.click(screen.getByTestId("arrival-save"));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(sentGoat(0)).toMatchObject({
      temperature_c: "40.3",
      recheck_temperature_c: "39.6",
      hold_signs: ["FAST_BREATHING"],
    });
  });

  it("does not hold Save on an unreadable re-take she may not have", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ArrivalPage />);
    await screen.findByTestId("arrival-goat-11");
    await user.click(screen.getByTestId("arrival-footbath-yes"));
    await user.click(screen.getByTestId("arrival-sexes-apart-yes"));
    await fill(user, { temperature: "40.3", weight: "24", famacha: "2", bcs: "3" });
    await user.click(screen.getByTestId("arrival-11-sign-FAST_BREATHING"));
    await fill(user, { recheck: "39,6" });
    expect(screen.getByTestId("arrival-11-recheck-invalid")).toHaveTextContent(EN("quarantine.arrival.fieldInvalid"));
    const save = screen.getByTestId("arrival-save");
    expect(save).toBeDisabled();
    await user.click(screen.getByTestId("arrival-11-sign-FAST_BREATHING"));
    expect(screen.queryByTestId("arrival-11-recheck")).not.toBeInTheDocument();
    expect(save).toBeEnabled();
    await user.click(save);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(sentGoat(0)).not.toHaveProperty("recheck_temperature_c");
  });
});
