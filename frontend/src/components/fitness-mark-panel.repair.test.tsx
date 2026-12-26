/**
 * herd-round-deferrals-and-spacing repair 1: the 'Not fit today' panel posts
 * only what the mark route accepts (RI13), sends its duty only once the duty
 * is due, lists its goats' open marks with Void only where the server says
 * the viewer may (RI6, R29), and still maps an older or stricter server's
 * refusal in the crew's words, in English and Telugu.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { FitnessMarkSummaryOut } from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { refuseKeyless, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { FitnessMarkPanel } from "./fitness-mark-panel";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const TODAY = farmToday();
const FEVER_REFUSAL =
  "A fever is a rectal temperature of 40.0 °C or more: record the temperature you took, or leave the fever sign off";

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

function capture(status = 200, detail = "") {
  const bodies: Record<string, unknown>[] = [];
  server.use(http.post("/api/health/fitness-marks", async ({ request }) => {
    bodies.push((await request.json()) as Record<string, unknown>);
    if (status !== 200) return HttpResponse.json({ detail, code: "VALIDATION_ERROR" }, { status });
    return HttpResponse.json({ marks: [], deferred: [], round: null, vet_review_task_ids: [], killed_vaccines_wait: true });
  }));
  return bodies;
}

function render(
  props: Partial<Parameters<typeof FitnessMarkPanel>[0]> = {},
  language: "en" | "te" = "en",
) {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  return renderWithProviders(
    <LanguageProvider>
      <FitnessMarkPanel taskId={7} goats={[{ id: 5, tag: "DOE-5" }]} {...props} />
    </LanguageProvider>,
  );
}

async function openWith(signs: string[], temperature: string) {
  const user = userEvent.setup();
  await user.click(await screen.findByTestId("fitness-mark-panel-open"));
  for (const sign of signs) await user.click(screen.getByTestId(`fitness-mark-panel-sign-${sign}`));
  if (temperature) await user.type(screen.getByTestId("fitness-mark-panel-temperature"), temperature);
  return user;
}

describe("the panel posts only what the mark route accepts (RI13)", () => {
  // herd-round-deferrals-and-spacing matrix: HRDS-F2-FEVER-TEMP
  it.each(["en", "te"] as const)("holds every refused fever and temperature, and posts a real fever (%s)", async (language) => {
    const words = language === "en" ? en : te;
    const cases: [string[], string, string][] = [
      [["FEVER"], "", "serverErrors.fitnessFeverTemperature"],
      [["FEVER"], "39.5", "serverErrors.fitnessFeverTemperature"],
      [["ILL"], "40.2", "serverErrors.fitnessTemperatureIsFever"],
      [["ILL"], "40.25", "health.fitness.temperatureRange"],
      [["ILL"], "29.9", "health.fitness.temperatureRange"],
      [["ILL"], "45.1", "health.fitness.temperatureRange"],
    ];
    for (const [signs, temperature, key] of cases) {
      const bodies = capture();
      const { unmount } = render({}, language);
      await openWith(signs, temperature);
      const hint = screen.getByTestId("fitness-mark-panel-temperature-hint");
      expect(hint).toHaveAttribute("data-hint", key);
      expect(hint).toHaveTextContent(words[key as keyof typeof words] as string);
      expect(screen.getByTestId("fitness-mark-panel-submit")).toBeDisabled();
      expect(bodies).toEqual([]);
      unmount();
    }
    const bodies = capture();
    render({}, language);
    const user = await openWith(["FEVER"], "40.0");
    expect(screen.queryByTestId("fitness-mark-panel-temperature-hint")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("fitness-mark-panel-submit"));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ task_id: 7, animal_ids: [5], signs: ["FEVER"], temperature_c: 40 });
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F2-DUE
  it("sends the duty only once it is due: a duty due later is a task-less mark", async () => {
    const later = capture();
    const { unmount } = render({ taskDueDate: addDays(TODAY, 1) });
    let user = await openWith(["ILL"], "");
    await user.click(screen.getByTestId("fitness-mark-panel-submit"));
    await waitFor(() => expect(later).toHaveLength(1));
    expect(later[0]).not.toHaveProperty("task_id");
    unmount();
    const due = capture();
    render({ taskDueDate: TODAY });
    user = await openWith(["ILL"], "");
    await user.click(screen.getByTestId("fitness-mark-panel-submit"));
    await waitFor(() => expect(due).toHaveLength(1));
    expect(due[0]).toMatchObject({ task_id: 7 });
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F2-REFUSAL-MAPPING
  it.each(["en", "te"] as const)("maps a stricter server's fever refusal in the crew's words (%s)", async (language) => {
    capture(422, FEVER_REFUSAL);
    render({}, language);
    const user = await openWith(["FEVER"], "40.3");
    await user.click(screen.getByTestId("fitness-mark-panel-submit"));
    const words = language === "en" ? en : te;
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(words["serverErrors.fitnessFeverTemperature"] ?? "missing");
    expect(screen.getByTestId("fitness-mark-panel")).toBeInTheDocument();
    expect(screen.getByTestId("fitness-mark-panel-submit")).toBeEnabled();
  });
});

describe("the panel lists its goats' open marks (RI6, R29)", () => {
  function mark(id: number, overrides: Partial<FitnessMarkSummaryOut>): FitnessMarkSummaryOut {
    return {
      id, animal_id: 5, animal_tag: "DOE-5", task_id: null, marked_on: TODAY, signs: ["ILL"],
      temperature_c: null, note: null, recorded_by_id: 1, recorded_at: `${TODAY}T05:00:00Z`,
      voided_at: null, voided_by_id: null, void_reason: null, can_void: false, ...overrides,
    };
  }

  // herd-round-deferrals-and-spacing matrix: HRDS-F2-OPEN-MARKS
  it("shows every open mark, offers Void only where can_void, and reads the list again after a void", async () => {
    let listed = [
      mark(41, { can_void: true }),
      mark(42, { can_void: false, signs: ["FEVER"], temperature_c: 40.4 }),
      mark(43, { can_void: true, task_id: 12, signs: ["FAMACHA_4_5"] }),
    ];
    const voided: unknown[] = [];
    const voidedIds: number[] = [];
    let reads = 0;
    server.use(
      http.get("/api/health/fitness-marks", () => {
        reads += 1;
        return HttpResponse.json({ marks: listed });
      }),
      http.post("/api/health/fitness-marks/:markId/void", async ({ params, request }) => {
        // Verification round 5: the route requires an Idempotency-Key, as
        // the server does (a keyless void is a 422 before any work).
        const keyless = refuseKeyless(request);
        if (keyless) return keyless;
        voided.push(await request.json());
        voidedIds.push(Number(params.markId));
        listed = listed.filter((item) => item.id !== Number(params.markId));
        return HttpResponse.json(mark(Number(params.markId), { voided_at: `${TODAY}T06:00:00Z` }));
      }),
    );
    const onVoided = vi.fn();
    render({ onVoided });
    const marks = await screen.findByTestId("fitness-mark-panel-open-marks");
    expect(marks).toHaveTextContent(en["health.fitness.openMarks"]);
    expect(within(marks).getAllByRole("listitem")).toHaveLength(3);
    expect(screen.getByTestId("fitness-mark-panel-void-41")).toBeInTheDocument();
    expect(screen.queryByTestId("fitness-mark-panel-void-42")).not.toBeInTheDocument();
    expect(screen.getByTestId("fitness-mark-panel-void-43")).toBeInTheDocument();
    const user = userEvent.setup();
    const before = reads;
    await user.click(screen.getByTestId("fitness-mark-panel-void-41"));
    await user.type(screen.getByTestId("fitness-mark-panel-void-reason-41"), "Wrong goat");
    await user.click(screen.getByTestId("fitness-mark-panel-void-confirm-41"));
    await waitFor(() => expect(voided).toEqual([{ reason: "Wrong goat" }]));
    expect(voidedIds).toEqual([41]);
    await waitFor(() => expect(reads).toBeGreaterThan(before));
    await waitFor(() => expect(screen.queryByTestId("fitness-mark-panel-open-mark-41")).not.toBeInTheDocument());
    expect(onVoided).toHaveBeenCalledTimes(1);
  });
});
