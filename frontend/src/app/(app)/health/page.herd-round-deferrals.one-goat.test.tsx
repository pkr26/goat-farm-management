/**
 * herd-round-deferrals-and-spacing (F4) on the health page: a one-goat
 * vaccine record asks the server, before it is saved, whether the one
 * deferral rule leaves her out on its dose day (POST
 * /api/health/events/vaccine-deferral-check). The form shows why, with a
 * 'Vaccinated anyway' tick: the record names her in
 * vaccine_deferral_given_ids only while it is ticked. Her 'Not fit today'
 * panel posts with no duty. A server refusal (409 VACCINE_DEFERRED) reads in
 * the crew's words.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut, TaskOut } from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { chooseEventType } from "@/test/explicit-choices";

import HealthPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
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

const TODAY = farmToday();

function duty(
  id: number,
  key: string,
  day: number,
  english: string,
  category: TaskOut["category"] = "VACCINE",
): TaskOut {
  return {
    id, title: `[Batch #9] ${english}`, title_key: key, title_args: { batch_id: 9, day, due_date: TODAY },
    due_date: TODAY, status: "PENDING", category, auto_generated: true, animal_id: null,
    purchase_batch_id: 9, breeding_record_id: null, assigned_role_id: null, assigned_user_id: null,
    recur_days: null, recurring_series_id: null, completed_by_id: null, completed_at: null,
    verified_by_id: null, verified_at: null, verification_note: null, skipped_by_id: null,
    skipped_at: null, skip_reason: null, rejected_by_id: null, rejected_at: null,
    created_at: "2026-01-01T00:00:00Z", created_by_id: null,
    action_url: `/health/new?task_id=${id}&purchase_batch_id=9`,
  };
}

const deworm = duty(
  490, "quarantine_deworm", 4, "Day 4: deworm — Albendazole/Closantel oral + Ivermectin SC", "DEWORMING",
);
const ppr = duty(495, "quarantine_ppr_vaccine", 10, "Day 10: vaccinate PPR (live viral, SC)");
const etTetanus = duty(499, "quarantine_et_tetanus_vaccine", 20, "Day 20: vaccinate ET + Tetanus (toxoid, SC)");
const goatPox = duty(501, "quarantine_goat_pox_vaccine", 30, "Day 30: vaccinate Goat Pox (live viral, SC)");





const review: HealthBulkTargetPreviewOut | null = null;
let previewBodies: Record<string, unknown>[];
let posted: Record<string, unknown>[];
let respond: (body: Record<string, unknown>) => Response | undefined;

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  previewBodies = [];
  posted = [];
  respond = () => undefined;
  vi.mocked(toast.success).mockClear();
  server.use(
    http.get("/api/health/events", () => HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/animals", () => HttpResponse.json({
      animals: [{ id: 3, tag_number: "G-003", name: "Kaveri", current_bucket: "FOUNDATION" }],
      total: 1, limit: 50, offset: 0,
    })),
    http.get("/api/health/purchase-batches", () =>
      HttpResponse.json({ batches: [{ id: 9, active_quarantine_animal_count: 2 }], total: 1, limit: 50, offset: 0 })),
    http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
    http.get("/api/tasks", () => HttpResponse.json({
      today: [deworm, ppr, etTetanus, goatPox], overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", ({ params }) =>
      HttpResponse.json([deworm, ppr, etTetanus, goatPox].find((task) => String(task.id) === params.taskId))),
    http.post("/api/health/events/preview", async ({ request }) => {
      previewBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(review);
    }),
    http.post("/api/health/events", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      posted.push(body);
      const custom = respond(body);
      if (custom !== undefined) return custom;
      return HttpResponse.json([], { status: 201 });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function openDialog(language: "en" | "te") {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <HealthPage />
    </LanguageProvider>,
  );
  await screen.findByText(translate(language, "health.log.title"));
  await user.click(await screen.findByRole("button", { name: translate(language, "health.addEvent") }));
  const dialog = await screen.findByRole("dialog");
  return { user, dialog };
}




const quiet = {
  animal_id: 3, animal_tag: "G-003", programme: null, reason: "QUIET_PERIOD",
  give_from: addDays(TODAY, 20), give_from_estimated: true, stored: false, deferred_on: null,
  detail: { variant: "near_term", ekd: addDays(TODAY, 6) },
};

describe("a one-goat vaccine record the rule leaves out (herd-round-deferrals-and-spacing)", () => {
  async function openAnimalDialog(language: "en" | "te" = "en") {
    const { user, dialog } = await openDialog(language);
    await chooseEventType(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: language === "en" ? "Animal *" : /\*/ }));
    await user.click(await screen.findByRole("option", { name: /G-003/ }));
    return { user, dialog };
  }

  // herd-round-deferrals-and-spacing matrix: HRDS-F4
  it("says why, and names her as given only while 'Vaccinated anyway' is ticked", async () => {
    const checks: Record<string, unknown>[] = [];
    server.use(http.post("/api/health/events/vaccine-deferral-check", async ({ request }) => {
      checks.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ applies: true, deferrals: [quiet] });
    }));
    const { user, dialog } = await openAnimalDialog();
    const warning = await within(dialog).findByTestId("health-animal-deferral");
    expect(warning).toHaveAttribute("data-tone", "warning");
    expect(warning).toHaveTextContent(
      `The app leaves this goat out of this vaccine today: G-003 (any vaccine): Due to kid about ${formatDate(addDays(TODAY, 6))}`,
    );
    expect(checks.at(-1)).toMatchObject({ animal_id: 3, type: "VACCINE" });
    expect(within(dialog).getByTestId("vaccination-guide")).toBeInTheDocument();
    // Unticked (ticked and unticked again), the record names nobody and the
    // server refuses it; ticked, she is named and the record is saved.
    respond = (body) =>
      body.vaccine_deferral_given_ids
        ? undefined
        : HttpResponse.json(
            {
              detail: "Some of these goats are left out of this vaccine today (G-003 (QUIET_PERIOD)); …",
              code: "LIFECYCLE_CONFLICT",
              reason: "VACCINE_DEFERRED",
              params: { animal_ids: ["3"], tags: ["G-003"], reasons: ["QUIET_PERIOD"], give_from: [""], count: 1 },
            },
            { status: 409 },
          );
    const tick = within(dialog).getByTestId("health-animal-given-anyway");
    await user.click(tick);
    await user.click(tick);
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).not.toHaveProperty("vaccine_deferral_given_ids");
    await user.click(await within(dialog).findByTestId("health-animal-given-anyway"));
    await user.click(within(dialog).getByRole("button", { name: /Save event|Retry save/ }));
    await waitFor(() => expect(posted).toHaveLength(2));
    expect(posted[1]).toMatchObject({ animal_id: 3, vaccine_deferral_given_ids: [3] });
  });

  it("marks her not fit with no duty", async () => {
    const marks: Record<string, unknown>[] = [];
    server.use(http.post("/api/health/fitness-marks", async ({ request }) => {
      marks.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ marks: [], deferred: [], round: null, vet_review_task_ids: [], killed_vaccines_wait: true });
    }));
    const { user, dialog } = await openAnimalDialog();
    await user.click(await within(dialog).findByTestId("animal-fitness-open"));
    await user.click(within(dialog).getByTestId("animal-fitness-sign-ILL"));
    await user.click(within(dialog).getByTestId("animal-fitness-submit"));
    await waitFor(() => expect(marks).toHaveLength(1));
    expect(marks[0]).toEqual({ animal_ids: [3], signs: ["ILL"], temperature_c: null });
  });

  it("shows the server's refusal in the crew's words, in Telugu too", async () => {
    respond = () =>
      HttpResponse.json(
        {
          detail: "Some of these goats are left out of this vaccine today (G-003 (QUIET_PERIOD)); …",
          code: "LIFECYCLE_CONFLICT",
          reason: "VACCINE_DEFERRED",
          params: { animal_ids: ["3"], tags: ["G-003"], reasons: ["QUIET_PERIOD"], give_from: [""], count: 1 },
        },
        { status: 409 },
      );
    const { user, dialog } = await openAnimalDialog();
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "G-003 is left out of this vaccine today (any doe from 2 weeks before kidding to 2 weeks after "
        + "(no vaccine at all)). Leave her out, or tick 'Vaccinated anyway' if she was already given it.",
    );
    expect(te["serverErrors.vaccineDeferred"]).toBeTruthy();
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F4-DOSE-DAY
  it("judges a backdated dose given today on its dose day, and a same-day check sends no dose day", async () => {
    const checks: Record<string, unknown>[] = [];
    server.use(
      http.post("/api/health/events/vaccine-deferral-check", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        checks.push(body);
        return HttpResponse.json({ applies: true, deferrals: body.dosed_on ? [quiet] : [] });
      }),
      http.post("/api/health/events/medicine-check", () => HttpResponse.json({
        applies: true, dose_day_matters: true, alternatives: [], cautions: [], doses: [], notes: [],
        pairs: [], rows: [], prescription: null, tick_check: null, tick_drug: null,
      })),
    );
    respond = (body) =>
      body.vaccine_deferral_given_ids
        ? undefined
        : HttpResponse.json(
            {
              detail: "Some of these goats are left out of this vaccine today (G-003 (QUIET_PERIOD)); …",
              code: "LIFECYCLE_CONFLICT",
              reason: "VACCINE_DEFERRED",
              params: { animal_ids: ["3"], tags: ["G-003"], reasons: ["QUIET_PERIOD"], give_from: [""], count: 1 },
            },
            { status: 409 },
          );
    const { user, dialog } = await openAnimalDialog();
    // A same-day record's check carries no dose day (byte-identical to
    // before repair 1).
    await waitFor(() => expect(checks.length).toBeGreaterThan(0));
    expect(checks.at(-1)).not.toHaveProperty("dosed_on");
    const earlier = addDays(TODAY, -3);
    const dateBox = () => dialog.querySelector('input[type="date"]#date') as HTMLInputElement;
    fireEvent.change(dateBox(), { target: { value: earlier } });
    await user.click(await within(dialog).findByTestId("medicine-dose-day-today"));
    await waitFor(() => expect(checks.at(-1)).toMatchObject({ date: earlier, dosed_on: TODAY }));
    expect(await within(dialog).findByTestId("health-animal-deferral")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).not.toHaveProperty("vaccine_deferral_given_ids");
    await user.click(await within(dialog).findByTestId("health-animal-given-anyway"));
    await user.click(within(dialog).getByRole("button", { name: /Save event|Retry save/ }));
    await waitFor(() => expect(posted).toHaveLength(2));
    expect(posted[1]).toMatchObject({ animal_id: 3, dosed_on: TODAY, vaccine_deferral_given_ids: [3] });
  });
});
