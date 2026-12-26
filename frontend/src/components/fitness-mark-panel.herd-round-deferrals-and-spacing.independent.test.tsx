/**
 * herd-round-deferrals-and-spacing, independent tester (verification round 1).
 *
 * The shared 'Not fit today' panel (R8, Q17 decision 6), as the one-goat form
 * and an unlinked review use it (no duty) and as a round or batch duty uses it
 * (its task):
 * - it posts exactly {task_id?, animal_ids, signs, temperature_c} for the
 *   goats and signs ticked, with no task_id when it has no duty;
 * - its hint is 'Before you vaccinate' step 3, word for word, in en and te;
 * - an eyelid-only mark tells the crew the killed vaccines may still be
 *   given, a fever mark warns to keep her apart and tell the owner, a second
 *   failure says the vet is asked;
 * - the server's byte-pinned fever refusal reads in the worker's language.
 *
 * Verification round 2 adds the repair's neighbours (RI6, RI13): the panel's
 * temperature rule at its edges (a whole number, whitespace, an exponent,
 * the 30.0 and 45.0 limits) as the mark route reads it, and a void the server
 * refuses (another worker's mark, a day later), shown in Telugu with the mark
 * still listed and nothing else posted.
 *
 * Verification round 5: the void route requires an Idempotency-Key (the
 * server answers a keyless void 422), so the panel's Void must send one.
 *
 * Verification round 6 (convergence): the round-5 repair's panel on a review
 * that left every goat out (leftOutForMarks, no goat to mark), as the
 * tablet's vet crew reads it in Telugu: the left-out goat's open mark is
 * listed with Void and no 'Not fit today' button, the read asks for the
 * left-out goats first, and both the mark and its void carry a key.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { FitnessMarkOut, FitnessMarkSummaryOut } from "@/api/generated/models";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { FitnessMarkPanel, fitnessMarkHint } from "./fitness-mark-panel";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const FEVER_REFUSAL =
  "A fever is a rectal temperature of 40.0 °C or more: record the temperature you took, or leave the fever sign off";

function answer(overrides: Partial<FitnessMarkOut> = {}): FitnessMarkOut {
  return {
    marks: [],
    deferred: [],
    round: null,
    vet_review_task_ids: [],
    killed_vaccines_wait: false,
    ...overrides,
  };
}

function captureMarks(reply: FitnessMarkOut | { status: number; detail: string }) {
  const bodies: unknown[] = [];
  server.use(
    http.post("/api/health/fitness-marks", async ({ request }) => {
      bodies.push(await request.json());
      if ("status" in reply) {
        return HttpResponse.json({ detail: reply.detail }, { status: reply.status });
      }
      return HttpResponse.json(reply);
    }),
  );
  return bodies;
}

function renderPanel(
  props: { taskId: number | null; goats: { id: number; tag: string }[] },
  language: "en" | "te" = "en",
) {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const onMarked = vi.fn();
  renderWithProviders(
    <LanguageProvider>
      <FitnessMarkPanel taskId={props.taskId} goats={props.goats} onMarked={onMarked} />
    </LanguageProvider>,
  );
  return onMarked;
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  vi.restoreAllMocks();
});

describe("the 'Not fit today' panel", () => {
  it("one goat, no duty: posts her fever with its temperature and no task_id, then warns", async () => {
    const user = userEvent.setup();
    const bodies = captureMarks(answer({ killed_vaccines_wait: true }));
    const success = vi.spyOn(toast, "success");
    const warning = vi.spyOn(toast, "warning");
    const onMarked = renderPanel({ taskId: null, goats: [{ id: 41, tag: "ONE-41" }] });
    await user.click(await screen.findByTestId("fitness-mark-panel-open"));
    expect(screen.getByTestId("fitness-mark-panel-hint")).toHaveTextContent(en["health.vaxGuide.step3"]);
    await user.click(screen.getByTestId("fitness-mark-panel-sign-FEVER"));
    await user.type(screen.getByTestId("fitness-mark-panel-temperature"), "40.3");
    await user.click(screen.getByTestId("fitness-mark-panel-submit"));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ animal_ids: [41], signs: ["FEVER"], temperature_c: 40.3 });
    await waitFor(() => expect(onMarked).toHaveBeenCalledTimes(1));
    expect(success).toHaveBeenCalledWith(en["health.fitness.done"]);
    expect(warning).toHaveBeenCalledWith(en["health.fitness.feverWithSigns"]);
    // The panel closes after a mark: one 'Not fit today' button again.
    expect(await screen.findByTestId("fitness-mark-panel-open")).toBeInTheDocument();
  });

  it("a duty's goats: posts only the ticked goat and sign, and says killed vaccines may still be given", async () => {
    const user = userEvent.setup();
    const bodies = captureMarks(answer({ killed_vaccines_wait: false, vet_review_task_ids: [77] }));
    const success = vi.spyOn(toast, "success");
    const info = vi.spyOn(toast, "info");
    const warning = vi.spyOn(toast, "warning");
    renderPanel({
      taskId: 9,
      goats: [
        { id: 1, tag: "G-1" },
        { id: 2, tag: "G-2" },
      ],
    });
    await user.click(await screen.findByTestId("fitness-mark-panel-open"));
    // Nothing to mark until a goat and a sign are ticked.
    expect(screen.getByTestId("fitness-mark-panel-submit")).toBeDisabled();
    await user.click(screen.getByTestId("fitness-mark-panel-goat-2"));
    expect(screen.getByTestId("fitness-mark-panel-submit")).toBeDisabled();
    await user.click(screen.getByTestId("fitness-mark-panel-sign-BOTTLE_JAW"));
    await user.click(screen.getByTestId("fitness-mark-panel-submit"));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ task_id: 9, animal_ids: [2], signs: ["BOTTLE_JAW"], temperature_c: null });
    await waitFor(() => expect(success).toHaveBeenCalledWith(en["health.fitness.doneKilledOnly"]));
    expect(info).toHaveBeenCalledWith(en["health.fitness.vetReview"]);
    expect(warning).not.toHaveBeenCalled();
  });

  it("shows the server's fever refusal in Telugu, with the hint in Telugu", async () => {
    const user = userEvent.setup();
    const bodies = captureMarks({ status: 422, detail: FEVER_REFUSAL });
    renderPanel({ taskId: null, goats: [{ id: 5, tag: "TE-5" }] }, "te");
    await user.click(await screen.findByTestId("fitness-mark-panel-open"));
    const teluguHint = te["health.vaxGuide.step3"];
    const teluguRefusal = te["serverErrors.fitnessFeverTemperature"];
    if (teluguHint === undefined || teluguRefusal === undefined) throw new Error("te strings missing");
    expect(screen.getByTestId("fitness-mark-panel-hint")).toHaveTextContent(teluguHint);
    await user.click(screen.getByTestId("fitness-mark-panel-sign-FEVER"));
    await user.type(screen.getByTestId("fitness-mark-panel-temperature"), "39.5");
    // Repair 1 re-baseline (RI13): 39.5 °C is no fever, so the panel says
    // so in Telugu itself and posts nothing (the server's 422 mapping stays
    // covered by F2-REFUSAL-MAPPING).
    const hint = screen.getByTestId("fitness-mark-panel-temperature-hint");
    expect(hint).toHaveTextContent(teluguRefusal);
    expect(hint.textContent).not.toContain(FEVER_REFUSAL);
    expect(screen.getByTestId("fitness-mark-panel-submit")).toBeDisabled();
    expect(bodies).toHaveLength(0);
  });
});

describe("verification round 2: the panel's limits and a refused void", () => {
  it("reads a temperature as the mark route does: 30.0 to 45.0, one decimal at most", () => {
    // [signs, typed, expected hint]: null means the panel may post it.
    const cases: [("FEVER" | "ILL" | "FAMACHA_4_5")[], string, string | null][] = [
      [["FEVER"], "40", null],
      [["FEVER"], "40.0", null],
      [["FEVER"], " 40.5 ", null],
      [["FEVER"], "45", null],
      [["FEVER"], "45.0", null],
      [["FEVER"], "39.9", "serverErrors.fitnessFeverTemperature"],
      [["FEVER"], "", "serverErrors.fitnessFeverTemperature"],
      [["FEVER"], "4e1", "health.fitness.temperatureRange"],
      [["FEVER"], "45.01", "health.fitness.temperatureRange"],
      [["FEVER"], "46", "health.fitness.temperatureRange"],
      [["ILL"], "30", null],
      [["ILL"], "39.9", null],
      [["ILL"], "", null],
      [["ILL"], "40", "serverErrors.fitnessTemperatureIsFever"],
      [["ILL"], "29.9", "health.fitness.temperatureRange"],
      [["ILL"], "-38.5", "health.fitness.temperatureRange"],
      [["FAMACHA_4_5"], "40.0", "serverErrors.fitnessTemperatureIsFever"],
      [["FAMACHA_4_5", "FEVER"], "40.1", null],
    ];
    for (const [signs, typed, expected] of cases) {
      expect([signs, typed, fitnessMarkHint(signs, typed)]).toEqual([signs, typed, expected]);
    }
  });

  it("shows a refused void in Telugu, keeps the mark listed and posts nothing else", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    const listed: FitnessMarkSummaryOut[] = [
      {
        id: 61,
        animal_id: 8,
        animal_tag: "TE-8",
        task_id: null,
        marked_on: "2026-12-24",
        signs: ["FEVER"],
        temperature_c: 40.4,
        note: null,
        recorded_by_id: 3,
        recorded_at: "2026-12-24T05:00:00",
        voided_at: null,
        voided_by_id: null,
        void_reason: null,
        can_void: true,
      },
      {
        id: 62,
        animal_id: 9,
        animal_tag: "TE-9",
        task_id: null,
        marked_on: "2026-12-24",
        signs: ["BOTTLE_JAW"],
        temperature_c: null,
        note: null,
        recorded_by_id: 4,
        recorded_at: "2026-12-24T05:00:00",
        voided_at: null,
        voided_by_id: null,
        void_reason: null,
        can_void: false,
      },
    ];
    const voids: unknown[] = [];
    const marks: unknown[] = [];
    let reads = 0;
    server.use(
      http.get("/api/health/fitness-marks", () => {
        reads += 1;
        return HttpResponse.json({ marks: listed });
      }),
      http.post("/api/health/fitness-marks/:markId/void", async ({ request, params }) => {
        voids.push({ markId: params.markId, body: await request.json() });
        return HttpResponse.json(
          {
            detail:
              "Only the farm owner, or whoever recorded this mark on the same farm day, can void it",
          },
          { status: 403 },
        );
      }),
      http.post("/api/health/fitness-marks", async ({ request }) => {
        marks.push(await request.json());
        return HttpResponse.json(answer());
      }),
    );
    renderWithProviders(
      <LanguageProvider>
        <FitnessMarkPanel
          taskId={null}
          goats={[
            { id: 8, tag: "TE-8" },
            { id: 9, tag: "TE-9" },
          ]}
        />
      </LanguageProvider>,
    );
    const first = await screen.findByTestId("fitness-mark-panel-open-mark-61");
    const second = screen.getByTestId("fitness-mark-panel-open-mark-62");
    expect(second).toHaveAttribute("data-can-void", "false");
    expect(screen.queryByTestId("fitness-mark-panel-void-62")).toBeNull();
    const openLabel = te["health.fitness.openMarks"];
    const refusal = te["serverErrors.fitnessMarkVoidForbidden"];
    if (openLabel === undefined || refusal === undefined) throw new Error("te strings missing");
    expect(screen.getByTestId("fitness-mark-panel-open-marks")).toHaveTextContent(openLabel);
    await user.click(screen.getByTestId("fitness-mark-panel-void-61"));
    await user.type(screen.getByTestId("fitness-mark-panel-void-reason-61"), "తప్పు మేక");
    await user.click(screen.getByTestId("fitness-mark-panel-void-confirm-61"));
    await waitFor(() => expect(voids).toHaveLength(1));
    expect(voids[0]).toEqual({ markId: "61", body: { reason: "తప్పు మేక" } });
    expect(await screen.findByRole("alert")).toHaveTextContent(refusal);
    // The refused mark stays listed, its reason box open for another try,
    // and no mark was posted.
    expect(first).toBeInTheDocument();
    expect(screen.getByTestId("fitness-mark-panel-void-reason-61")).toHaveValue("తప్పు మేక");
    expect(marks).toHaveLength(0);
    expect(reads).toBeGreaterThan(0);
  });
});

describe("verification round 5: the void reaches a server that requires an Idempotency-Key", () => {
  // The mark void route (POST /api/health/fitness-marks/{id}/void) depends on
  // RequiredIdempotencyKey: a keyless request is a 422 before any work
  // (backend app/services/idempotency.required_idempotency_key). The generated
  // client carries no header parameter (the Orval 8 gap, src/api/custom-
  // instance.ts), so only the transport's registry (isIdempotencyProtectedMutation)
  // can add the key. This handler answers exactly as the server does.
  const KEY_REQUIRED =
    "Idempotency-Key header is required for this mutation — resend the same key to retry safely";

  it("voids a wrong goat's mark from the panel: the request carries a key and the mark goes", async () => {
    const user = userEvent.setup();
    let listed: FitnessMarkSummaryOut[] = [
      {
        id: 71,
        animal_id: 12,
        animal_tag: "WRONG-12",
        task_id: null,
        marked_on: "2026-12-24",
        signs: ["FEVER"],
        temperature_c: 40.6,
        note: null,
        recorded_by_id: 3,
        recorded_at: "2026-12-24T05:00:00",
        voided_at: null,
        voided_by_id: null,
        void_reason: null,
        can_void: true,
      },
    ];
    const keys: (string | null)[] = [];
    server.use(
      http.get("/api/health/fitness-marks", () => HttpResponse.json({ marks: listed })),
      http.post("/api/health/fitness-marks/:markId/void", async ({ request, params }) => {
        const key = request.headers.get("Idempotency-Key");
        keys.push(key);
        if (!key) return HttpResponse.json({ detail: KEY_REQUIRED }, { status: 422 });
        const body = (await request.json()) as { reason: string };
        const voided = { ...listed[0]!, voided_at: "2026-12-24T06:00:00", voided_by_id: 1, void_reason: body.reason, can_void: false };
        listed = listed.filter((item) => item.id !== Number(params.markId));
        return HttpResponse.json(voided);
      }),
    );
    const success = vi.spyOn(toast, "success");
    const onVoided = vi.fn();
    renderWithProviders(
      <LanguageProvider>
        <FitnessMarkPanel taskId={null} goats={[{ id: 12, tag: "WRONG-12" }]} onVoided={onVoided} />
      </LanguageProvider>,
    );
    await screen.findByTestId("fitness-mark-panel-open-mark-71");
    await user.click(screen.getByTestId("fitness-mark-panel-void-71"));
    await user.type(screen.getByTestId("fitness-mark-panel-void-reason-71"), "Marked the wrong goat");
    await user.click(screen.getByTestId("fitness-mark-panel-void-confirm-71"));
    await waitFor(() => expect(keys.length).toBeGreaterThan(0));
    // Expected: the transport adds a key, so the server voids the mark.
    expect(keys[0], "the mark void was sent with no Idempotency-Key: the server answers 422").toBeTruthy();
    await waitFor(() => expect(onVoided).toHaveBeenCalledTimes(1));
    expect(success).toHaveBeenCalledWith(en["health.fitness.voided"]);
    await waitFor(() => expect(screen.queryByTestId("fitness-mark-panel-open-mark-71")).toBeNull());
  });
});

describe("verification round 6: a review whose goats were all left out keeps their marks voidable", () => {
  function openMark(overrides: Partial<FitnessMarkSummaryOut> = {}): FitnessMarkSummaryOut {
    return {
      id: 81,
      animal_id: 21,
      animal_tag: "LEFT-21",
      task_id: 501,
      marked_on: "2026-12-24",
      signs: ["FEVER"],
      temperature_c: 40.5,
      note: null,
      recorded_by_id: 3,
      recorded_at: "2026-12-24T05:00:00",
      voided_at: null,
      voided_by_id: null,
      void_reason: null,
      can_void: true,
      ...overrides,
    };
  }

  it("in Telugu: no mark button, the left-out goat's open mark with Void, and a keyed void", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    let listed: FitnessMarkSummaryOut[] = [openMark()];
    const reads: string[][] = [];
    const keys: (string | null)[] = [];
    server.use(
      http.get("/api/health/fitness-marks", ({ request }) => {
        reads.push(new URL(request.url).searchParams.getAll("animal_id"));
        return HttpResponse.json({ marks: listed });
      }),
      http.post("/api/health/fitness-marks/:markId/void", async ({ request, params }) => {
        const key = request.headers.get("Idempotency-Key");
        keys.push(key);
        if (!key) {
          return HttpResponse.json(
            { detail: "Idempotency-Key header is required for this mutation — resend the same key to retry safely" },
            { status: 422 },
          );
        }
        const body = (await request.json()) as { reason: string };
        const voided = { ...listed[0]!, voided_at: "2026-12-24T06:00:00", voided_by_id: 1, void_reason: body.reason, can_void: false };
        listed = listed.filter((item) => item.id !== Number(params.markId));
        return HttpResponse.json(voided);
      }),
    );
    const onVoided = vi.fn();
    renderWithProviders(
      <LanguageProvider>
        <FitnessMarkPanel taskId={501} goats={[]} leftOutForMarks={[21, 22]} onVoided={onVoided} />
      </LanguageProvider>,
    );
    const line = await screen.findByTestId("fitness-mark-panel-open-mark-81");
    expect(line).toHaveTextContent("LEFT-21");
    const openLabel = te["health.fitness.openMarks"];
    if (openLabel === undefined) throw new Error("te string missing");
    expect(screen.getByTestId("fitness-mark-panel-open-marks")).toHaveTextContent(openLabel);
    // Nobody is left to mark on this list: only the marks, for their Void.
    expect(screen.queryByTestId("fitness-mark-panel-open")).toBeNull();
    expect(reads[0]).toEqual(["21", "22"]);
    await user.click(screen.getByTestId("fitness-mark-panel-void-81"));
    await user.type(screen.getByTestId("fitness-mark-panel-void-reason-81"), "తప్పు మేక");
    await user.click(screen.getByTestId("fitness-mark-panel-void-confirm-81"));
    await waitFor(() => expect(keys).toHaveLength(1));
    expect(keys[0]).toBeTruthy();
    await waitFor(() => expect(onVoided).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByTestId("fitness-mark-panel-open-mark-81")).toBeNull());
  });

  it("a mark is posted with an Idempotency-Key, so a lost answer is replayed, never judged twice", async () => {
    const user = userEvent.setup();
    const keys: (string | null)[] = [];
    server.use(
      http.post("/api/health/fitness-marks", ({ request }) => {
        keys.push(request.headers.get("Idempotency-Key"));
        return HttpResponse.json(answer({ killed_vaccines_wait: true }));
      }),
    );
    renderPanel({ taskId: null, goats: [{ id: 31, tag: "KEYED-31" }] });
    await user.click(await screen.findByTestId("fitness-mark-panel-open"));
    await user.click(screen.getByTestId("fitness-mark-panel-sign-FEVER"));
    await user.type(screen.getByTestId("fitness-mark-panel-temperature"), "40.1");
    await user.click(screen.getByTestId("fitness-mark-panel-submit"));
    await waitFor(() => expect(keys).toHaveLength(1));
    expect(keys[0]).toBeTruthy();
  });
});
