/**
 * health-06: a combined ET + Tetanus duty is one dose of both vaccines.
 *
 * Linking the day-20 ET + Tetanus batch duty or a doe's pre-kidding ET + TT
 * duty shows both vaccines ticked; the record sends them as
 * schedule_components, so a disease target typed in Telugu still records the
 * whole combined dose (the server refuses such a target on that duty without
 * them). Unticking one holds Save and says the duty closes only when both
 * were given. A single-vaccine duty shows no ticks and sends none. The log
 * shows the server's "Target as entered: …" note in the reader's language.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthEventOut, TaskOut } from "@/api/generated/models";
import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate, type TFn } from "@/lib/i18n";
import en, { type MessageKey } from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { COMBINED_TARGET_UNREADABLE_DETAIL, mapServerError } from "@/lib/server-error-phrases";
import { toast } from "@/lib/toast";
import { resolveTaskTitle } from "@/lib/task-title";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import HealthPage from "./page";
import { COMBINED_ET_TT_COMPONENTS, combinedDutyComponents, componentSlug } from "./task-prefill";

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
const TE = te as Readonly<Record<MessageKey, string>>;
const ET = "Enterotoxaemia (ET)";
const TT = "Tetanus (TT)";

function duty(overrides: Partial<TaskOut>): TaskOut {
  return {
    id: 610,
    title: "Pre-kidding ET+TT vaccine: G-003",
    title_key: "pre_kidding_vaccine",
    title_args: { tag: "G-003", due_date: TODAY },
    due_date: TODAY,
    status: "PENDING",
    category: "VACCINE",
    auto_generated: true,
    animal_id: 3,
    purchase_batch_id: null,
    breeding_record_id: 40,
    assigned_role_id: null,
    assigned_user_id: null,
    recur_days: null,
    recurring_series_id: null,
    completed_by_id: null,
    completed_at: null,
    verified_by_id: null,
    verified_at: null,
    verification_note: null,
    skipped_by_id: null,
    skipped_at: null,
    skip_reason: null,
    rejected_by_id: null,
    rejected_at: null,
    created_at: "2026-01-01T00:00:00Z",
    created_by_id: null,
    action_url: "/health/new?task_id=610&animal_id=3",
    ...overrides,
  };
}

const preKidding = duty({});
const ppr = duty({
  id: 611,
  title: "PPR booster for G-003",
  title_key: null,
  title_args: {},
  breeding_record_id: null,
  action_url: null,
});

let tasks: TaskOut[];
let events: HealthEventOut[];
let posted: Record<string, unknown>[];
let refusal: string | null;

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  tasks = [preKidding, ppr];
  events = [];
  posted = [];
  refusal = null;
  vi.mocked(toast.success).mockClear();
  server.use(
    http.get("/api/health/events", () =>
      HttpResponse.json({ events, total: events.length, limit: 50, offset: 0 }),
    ),
    http.get("/api/health/animals", () =>
      HttpResponse.json({
        animals: [{ id: 3, tag_number: "G-003", name: "Kaveri", current_bucket: "PREGNANCY_EARLY" }],
        total: 1,
        limit: 50,
        offset: 0,
      }),
    ),
    http.get("/api/health/schedule-templates", () => HttpResponse.json({ templates: [] })),
    http.get("/api/tasks", () =>
      HttpResponse.json({
        today: tasks,
        overdue: [],
        upcoming: [],
        awaiting: [],
        completed: [],
        completed_total: 0,
        completed_limit: 50,
        completed_offset: 0,
      }),
    ),
    http.get("/api/tasks/:taskId", ({ params }) => {
      const found = tasks.find((task) => String(task.id) === params.taskId);
      return found ? HttpResponse.json(found) : new HttpResponse(null, { status: 404 });
    }),
    http.get("/api/health/events/et-repeat-check", () =>
      HttpResponse.json({ gives_et: true, recent_et_doses: [] }),
    ),
    http.post("/api/health/events", async ({ request }) => {
      posted.push((await request.json()) as Record<string, unknown>);
      if (refusal !== null) {
        return HttpResponse.json({ detail: refusal, code: "VALIDATION_ERROR" }, { status: 422 });
      }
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

async function linkDuty(task: TaskOut, language: "en" | "te" = "en") {
  const { user, dialog } = await openDialog(language);
  await user.click(await within(dialog).findByLabelText(translate(language, "health.form.linkedDutyLabel")));
  const title = resolveTaskTitle(task, language);
  const option = (await screen.findAllByRole("option")).find((item) =>
    (item.textContent ?? "").startsWith(title),
  );
  expect(option, title).toBeDefined();
  await user.click(option as HTMLElement);
  return { user, dialog };
}

describe("combinedDutyComponents reads the duty as the server does", () => {
  it("finds both vaccines in the day-20 batch duty and the pre-kidding duties", () => {
    expect(combinedDutyComponents(preKidding)).toEqual([ET, TT]);
    expect(
      combinedDutyComponents(
        duty({ title: "Pre-kidding ET+TT vaccine booster: TT-01", title_key: "pre_kidding_vaccine_booster" }),
      ),
    ).toEqual([ET, TT]);
    expect(
      combinedDutyComponents(
        duty({
          title: "[Batch #4] Day 20: vaccinate ET + Tetanus (toxoid, SC)",
          title_key: "quarantine_et_tetanus_vaccine",
          animal_id: null,
          purchase_batch_id: 4,
        }),
      ),
    ).toEqual([ET, TT]);
  });

  it("reads only the protocol phrase, and never a herd round or a single vaccine", () => {
    expect(combinedDutyComponents(ppr)).toBeNull();
    // A supplier or tag naming tetanus is display text.
    expect(
      combinedDutyComponents(
        duty({
          title: "[TT Traders #4] Day 10: vaccinate PPR (live viral, SC)",
          animal_id: null,
          purchase_batch_id: 4,
        }),
      ),
    ).toBeNull();
    expect(
      combinedDutyComponents(
        duty({ title: "ET + TT catch-up round", animal_id: null, purchase_batch_id: null }),
      ),
    ).toBeNull();
    expect(combinedDutyComponents(duty({ category: "DEWORMING" }))).toBeNull();
    expect(componentSlug(TT)).toBe("tetanus-tt");
  });
});

describe("a combined ET + Tetanus duty's two vaccines (health-06)", () => {
  it("shows both ticked and sends them, whatever language the disease target is typed in", async () => {
    const { user, dialog } = await linkDuty(preKidding);
    const group = await within(dialog).findByTestId("health-schedule-components");
    expect(group).toHaveTextContent("Vaccines given in this dose");
    expect(within(group).getByTestId(`health-component-${componentSlug(ET)}`)).toBeChecked();
    expect(within(group).getByTestId(`health-component-${componentSlug(TT)}`)).toBeChecked();
    expect(within(group).getByRole("checkbox", { name: "Enterotoxaemia (ET)" })).toBeChecked();
    expect(within(group).getByRole("checkbox", { name: "Tetanus (TT)" })).toBeChecked();
    const target = within(dialog).getByLabelText("Disease target");
    await user.clear(target);
    await user.type(target, "చిటుకు రోగం + ధనుర్వాతం");
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      scope: "animal",
      animal_id: 3,
      task_id: preKidding.id,
      disease_target: "చిటుకు రోగం + ధనుర్వాతం",
      schedule_components: [ET, TT],
    });
  });

  it("holds Save while one vaccine is unticked, and says why", async () => {
    const { user, dialog } = await linkDuty(preKidding);
    const tetanus = await within(dialog).findByRole("checkbox", { name: "Tetanus (TT)" });
    await user.click(tetanus);
    expect(tetanus).not.toBeChecked();
    const save = within(dialog).getByRole("button", { name: "Save event" });
    expect(save).toBeDisabled();
    expect(save).toHaveAttribute("aria-describedby", expect.stringContaining("schedule-components-required"));
    expect(within(dialog).getByTestId("health-components-required")).toHaveTextContent(
      "This duty closes only when both were given. If only one was given, ask the vet first. Then record it without the linked duty, choosing the one given, ‘Enterotoxaemia (ET)’ or ‘Tetanus (TT)’, in ‘Schedule/template name’.",
    );
    await user.click(tetanus);
    expect(save).toBeEnabled();
    expect(within(dialog).queryByTestId("health-components-required")).toBeNull();
    await user.click(save);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ schedule_components: [ET, TT] });
  });

  it("sends the crew to the vet, then to the form's own box and the two vaccines, in both languages", () => {
    for (const catalog of [en, TE]) {
      const message = catalog["health.validation.componentsBoth"];
      expect(message).toContain(catalog["health.form.templateLabel"]);
      for (const name of COMBINED_ET_TT_COMPONENTS) expect(message).toContain(`‘${name}’`);
      // Never the pre-kidding course: that name records both vaccines.
      expect(message).not.toContain("pre-kidding");
    }
    expect(en["health.validation.componentsBoth"]).toContain("ask the vet first");
    expect(TE["health.validation.componentsBoth"]).toContain("ముందు పశువైద్యుడిని అడగండి");
  });

  it("shows no ticks for a single-vaccine duty and sends none", async () => {
    const { user, dialog } = await linkDuty(ppr);
    await waitFor(() =>
      expect(within(dialog).getByLabelText("Disease target")).toHaveValue("PPR booster for G-003"),
    );
    expect(within(dialog).queryByTestId("health-schedule-components")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).not.toHaveProperty("schedule_components");
  });

  it("drops the ticks when the duty is unlinked or another is linked", async () => {
    const { user, dialog } = await linkDuty(preKidding);
    await within(dialog).findByTestId("health-schedule-components");
    await user.click(within(dialog).getByLabelText("Linked duty"));
    const option = (await screen.findAllByRole("option")).find((item) =>
      (item.textContent ?? "").startsWith(resolveTaskTitle(ppr, "en")),
    );
    await user.click(option as HTMLElement);
    await waitFor(() =>
      expect(within(dialog).queryByTestId("health-schedule-components")).toBeNull(),
    );
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ task_id: ppr.id });
    expect(posted[0]).not.toHaveProperty("schedule_components");
  });

  it("names both vaccines in Telugu and says the refusal in Telugu", async () => {
    refusal = COMBINED_TARGET_UNREADABLE_DETAIL;
    const { user, dialog } = await linkDuty(preKidding, "te");
    const group = await within(dialog).findByTestId("health-schedule-components");
    expect(group).toHaveTextContent(TE["health.form.componentsLabel"]);
    expect(group).toHaveTextContent(TE["health.form.componentsHint"]);
    expect(within(group).getByRole("checkbox", { name: TE["taskGen.programme.et"] })).toBeChecked();
    expect(within(group).getByRole("checkbox", { name: TE["taskGen.programme.tt"] })).toBeChecked();
    await user.click(within(dialog).getByRole("button", { name: TE["health.form.save"] }));
    await waitFor(() => expect(posted).toHaveLength(1));
    await waitFor(() =>
      expect(
        within(dialog)
          .getAllByRole("alert")
          .some((alert) =>
            (alert.textContent ?? "").includes(TE["serverErrors.combinedTargetUnreadable"]),
          ),
      ).toBe(true),
    );
  });
});

describe("the day-20 ET + Tetanus batch duty (health-06)", () => {
  const etTetanus = duty({
    id: 499,
    title: "[Batch #9] Day 20: vaccinate ET + Tetanus (toxoid, SC)",
    title_key: "quarantine_et_tetanus_vaccine",
    title_args: { batch_id: 9, day: 20, due_date: TODAY },
    animal_id: null,
    purchase_batch_id: 9,
    breeding_record_id: null,
    action_url: "/health/new?task_id=499&purchase_batch_id=9",
  });

  it("reviews the batch and records it with both vaccines ticked", async () => {
    tasks = [etTetanus];
    server.use(
      http.get("/api/health/purchase-batches", () =>
        HttpResponse.json({
          batches: [{ id: 9, active_quarantine_animal_count: 2 }],
          total: 1,
          limit: 50,
          offset: 0,
        }),
      ),
      http.post("/api/health/events/preview", () =>
        HttpResponse.json({
          scope: "batch",
          bucket: null,
          purchase_batch_id: 9,
          task_id: etTetanus.id,
          round_component: null,
          target_animal_ids: [5, 6],
          target_animals: [
            { id: 5, tag_number: "B9-0001", name: null },
            { id: 6, tag_number: "B9-0002", name: null },
          ],
          target_animal_ages_months: [12, 12],
          target_count: 2,
          max_targets: 250,
          has_more: false,
          matching_count: null,
          target_animal_also_asked_by: [],
          already_dosed: [],
        }),
      ),
    );
    const { user, dialog } = await linkDuty(etTetanus);
    await waitFor(() =>
      expect(within(dialog).getByRole("radio", { name: "Purchase batch" })).toBeChecked(),
    );
    const group = await within(dialog).findByTestId("health-schedule-components");
    expect(within(group).getByRole("checkbox", { name: "Enterotoxaemia (ET)" })).toBeChecked();
    expect(within(group).getByRole("checkbox", { name: "Tetanus (TT)" })).toBeChecked();
    // The form's prefill names both; a Telugu target would do as well.
    expect(within(dialog).getByLabelText("Disease target")).toHaveValue("ET + Tetanus");
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await user.click(await within(dialog).findByRole("button", { name: "Confirm for 2 animals" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      scope: "batch",
      purchase_batch_id: 9,
      task_id: etTetanus.id,
      expected_animal_ids: [5, 6],
      schedule_components: [ET, TT],
    });
  });

  it("unlinking it empties its batch, type and target and drops the ticks (the field guide's steps)", async () => {
    tasks = [etTetanus];
    server.use(
      http.get("/api/health/purchase-batches", () =>
        HttpResponse.json({
          batches: [{ id: 9, active_quarantine_animal_count: 2 }],
          total: 1,
          limit: 50,
          offset: 0,
        }),
      ),
    );
    const { user, dialog } = await linkDuty(etTetanus);
    await waitFor(() =>
      expect(within(dialog).getByRole("radio", { name: "Purchase batch" })).toBeChecked(),
    );
    await within(dialog).findByTestId("health-schedule-components");
    expect(within(dialog).getByLabelText("Type")).toHaveTextContent("Vaccination");
    await user.click(within(dialog).getByLabelText("Linked duty"));
    await user.click(await screen.findByRole("option", { name: "— none —" }));
    await waitFor(() =>
      expect(within(dialog).getByRole("radio", { name: "Single animal" })).toBeChecked(),
    );
    expect(within(dialog).getByLabelText("Type")).toHaveTextContent("Choose the type");
    expect(within(dialog).getByLabelText("Disease target")).toHaveValue("");
    expect(within(dialog).queryByTestId("health-schedule-components")).toBeNull();
  });
});

describe("the server's refusal and note, in the reader's language", () => {
  it("maps the combined-target refusal to its sentence", () => {
    const en: TFn = (key, vars) => translate("en", key, vars);
    expect(mapServerError(en, COMBINED_TARGET_UNREADABLE_DETAIL, 422, "VALIDATION_ERROR")).toBe(
      translate("en", "serverErrors.combinedTargetUnreadable"),
    );
  });

  it("shows a kept disease target in the log's notes, in Telugu", async () => {
    events = [
      {
        id: 91,
        animal_id: 3,
        purchase_batch_id: null,
        date: TODAY,
        type: "VACCINE",
        product_name: null,
        disease_target: "Enterotoxaemia (ET) + Tetanus (TT)",
        dose: null,
        route: null,
        vet_name: null,
        cost: null,
        next_due_date: null,
        schedule_template_name: "ET + TT pre-kidding",
        next_due_authority: null,
        product_lot: null,
        product_manufactured_on: null,
        product_expires_on: null,
        vaccine_valid_until: null,
        certificate_number: null,
        official_tag_number: null,
        administered_by: null,
        withdrawal_until: null,
        suspected_scheduled_disease: false,
        authority_notified_at: null,
        isolation_started_at: null,
        notes: "Given at noon\nTarget as entered: చిటుకు రోగం",
        created_at: `${TODAY}T05:30:00Z`,
        animal_tag: "G-003",
        created_by_id: 1,
        voided_at: null,
        voided_by_id: null,
        void_reason: null,
        entry_id: 91,
      },
    ];
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    const expected = TE["health.log.targetAsEntered"].replace("{text}", "చిటుకు రోగం");
    // The title keeps the note's two lines; the default matcher collapses
    // the line break to a space.
    const note = await screen.findByTitle(`Given at noon ${expected}`);
    expect(note.getAttribute("title")).toBe(`Given at noon\n${expected}`);
    expect(note).toHaveTextContent(expected);
    expect(note.textContent ?? "").not.toContain("Target as entered");
  });
});
