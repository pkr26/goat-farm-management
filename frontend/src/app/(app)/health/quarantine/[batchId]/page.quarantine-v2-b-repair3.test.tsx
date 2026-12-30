/**
 * quarantine-v2 round B, repair 3: the arrival check's FAMACHA score (R61,
 * pa-02 (6): 'a blood smear for any pale or feverish arrival').
 *
 * FAMACHA 4 (pale pink) and 5 (white) are the card's anaemic scores: the
 * server books the goat's blood smear for tick fever from the score itself,
 * whether or not the pale-eyelids box is ticked. The hint under the field
 * says so, in English and Telugu, and the form sends the score as typed
 * (it never adds a finding the recorder did not tick).
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { QuarantineBatchOut, QuarantineGoatOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import ArrivalPage from "./arrival/page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/quarantine/7/arrival",
  useSearchParams: () => new URLSearchParams("task_id=31"),
  useParams: () => ({ batchId: "7" }),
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

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

describe("repair 3: FAMACHA 4 or 5 books the blood smear", () => {
  it("says so under the FAMACHA field and sends the score as typed", async () => {
    const user = userEvent.setup();
    renderWithProviders(<ArrivalPage />);
    await screen.findByTestId("arrival-goat-11");
    const hint = screen.getByTestId("arrival-11-famacha-hint");
    expect(hint).toHaveTextContent(translate("en", "quarantine.arrival.famachaHint"));
    expect(screen.getByTestId("arrival-11-famacha")).toHaveAttribute(
      "aria-describedby",
      expect.stringContaining("arrival-11-famacha-hint"),
    );
    for (const [name, value] of Object.entries({ temperature: "39.2", weight: "24", famacha: "5", bcs: "3" })) {
      await user.type(screen.getByTestId(`arrival-11-${name}`), value);
    }
    await user.click(screen.getByTestId("arrival-footbath-yes"));
    await user.click(screen.getByTestId("arrival-sexes-apart-yes"));
    await user.click(screen.getByTestId("arrival-save"));
    await waitFor(() => expect(bodies).toHaveLength(1));
    const sent = (bodies[0]!.goats as Record<string, unknown>[])[0]!;
    expect(sent.famacha).toBe(5);
    expect(sent.findings).toEqual([]);
  });

  it("reads in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <ArrivalPage />
      </LanguageProvider>,
    );
    await screen.findByTestId("arrival-goat-11");
    expect(screen.getByTestId("arrival-11-famacha-hint")).toHaveTextContent(
      translate("te", "quarantine.arrival.famachaHint"),
    );
  });
});
