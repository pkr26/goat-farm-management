/**
 * health-06 independent verification (tester, round 1).
 *
 * Written from the findings (be-animals-G1, be-health-cadence-2/-4) and the
 * plan, not from the implementer's tests. It aims at what those leave open:
 *
 * - the duty-reading rule against the server's (services/health.py
 *   combined_product_components) over legacy and edge titles, and the
 *   refusal sentence byte for byte;
 * - a duty opened from its deep link (/health/new?task_id=…) starts with
 *   both vaccines ticked, so the worker is never told to tick what was given;
 * - the Telugu form: both ticks off, then one back on, holds Save with the
 *   Telugu sentence; the pre-kidding booster duty shows the ticks too;
 * - choosing another target scope unlinks the duty and drops the ticks;
 * - the log's note line, and only a line that starts with the server's
 *   prefix, is shown in the reader's language.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthEventOut, ScheduleTemplateOut, TaskOut } from "@/api/generated/models";
import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import type { MessageKey } from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { COMBINED_TARGET_UNREADABLE_DETAIL } from "@/lib/server-error-phrases";
import { resolveTaskTitle } from "@/lib/task-title";
import { chooseEventType, chooseEventTypeTelugu } from "@/test/explicit-choices";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import HealthPage from "./page";
import { COMBINED_ET_TT_COMPONENTS, combinedDutyComponents, isCombinedProductDuty } from "./task-prefill";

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
    id: 710,
    title: "Pre-kidding ET+TT vaccine: G-007",
    title_key: "pre_kidding_vaccine",
    title_args: { tag: "G-007", due_date: TODAY },
    due_date: TODAY,
    status: "PENDING",
    category: "VACCINE",
    auto_generated: true,
    animal_id: 7,
    purchase_batch_id: null,
    breeding_record_id: 41,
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
    action_url: "/health/new?task_id=710&animal_id=7",
    ...overrides,
  };
}

const preKidding = duty({});
const booster = duty({
  id: 711,
  title: "Pre-kidding ET+TT vaccine booster: G-007",
  title_key: "pre_kidding_vaccine_booster",
  action_url: "/health/new?task_id=711&animal_id=7",
});
const dayTwenty = duty({
  id: 712,
  title: "[Batch #9] Day 20: vaccinate ET + Tetanus (toxoid, SC)",
  title_key: "quarantine_et_tetanus_vaccine",
  title_args: { batch_id: 9, day: 20, due_date: TODAY },
  animal_id: null,
  purchase_batch_id: 9,
  breeding_record_id: null,
  action_url: "/health/new?task_id=712&purchase_batch_id=9",
});

function event(overrides: Partial<HealthEventOut>): HealthEventOut {
  return {
    id: 92,
    animal_id: 7,
    purchase_batch_id: null,
    date: TODAY,
    type: "VACCINE",
    product_name: null,
    disease_target: "PPR",
    dose: null,
    route: null,
    vet_name: null,
    cost: null,
    next_due_date: null,
    schedule_template_name: "PPR",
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
    notes: null,
    created_at: `${TODAY}T05:30:00Z`,
    animal_tag: "G-007",
    created_by_id: 1,
    voided_at: null,
    voided_by_id: null,
    void_reason: null,
    entry_id: 92,
    ...overrides,
  };
}

let tasks: TaskOut[];
let events: HealthEventOut[];
let posted: Record<string, unknown>[];

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  tasks = [preKidding, booster, dayTwenty];
  events = [];
  posted = [];
  server.use(
    http.get("/api/health/events", () =>
      HttpResponse.json({ events, total: events.length, limit: 50, offset: 0 }),
    ),
    http.get("/api/health/animals", () =>
      HttpResponse.json({
        animals: [{ id: 7, tag_number: "G-007", name: "Godavari", current_bucket: "PREGNANCY_LATE" }],
        total: 1,
        limit: 50,
        offset: 0,
      }),
    ),
    http.get("/api/health/purchase-batches", () =>
      HttpResponse.json({
        batches: [{ id: 9, active_quarantine_animal_count: 2 }],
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
      return HttpResponse.json([], { status: 201 });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  window.history.replaceState({}, "", "/health");
  document.documentElement.lang = "en";
});

function renderPage(language: "en" | "te" = "en") {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  return renderWithProviders(
    <LanguageProvider>
      <HealthPage />
    </LanguageProvider>,
  );
}

async function linkDuty(task: TaskOut, language: "en" | "te" = "en") {
  const user = userEvent.setup();
  renderPage(language);
  await screen.findByText(translate(language, "health.log.title"));
  await user.click(await screen.findByRole("button", { name: translate(language, "health.addEvent") }));
  const dialog = await screen.findByRole("dialog");
  await user.click(await within(dialog).findByLabelText(translate(language, "health.form.linkedDutyLabel")));
  const title = resolveTaskTitle(task, language);
  const option = (await screen.findAllByRole("option")).find((item) =>
    (item.textContent ?? "").startsWith(title),
  );
  expect(option, title).toBeDefined();
  await user.click(option as HTMLElement);
  return { user, dialog };
}

describe("the duty-reading rule matches the server's (combined_product_components)", () => {
  // The same titles, read by backend/tests/test_health_06_independent.py.
  const cases: ReadonlyArray<[string, Partial<TaskOut>, boolean]> = [
    ["day-20, new prefix", { title: "[Batch #4] Day 20: vaccinate ET + Tetanus (toxoid, SC)", animal_id: null, purchase_batch_id: 4 }, true],
    ["day-20, legacy supplier prefix", { title: "[Kurnool Traders #3] Day 20: vaccinate ET + Tetanus (toxoid, SC)", animal_id: null, purchase_batch_id: 3 }, true],
    ["day-20, supplier with a bracket", { title: "[A]B Traders #3] Day 20: vaccinate ET + Tetanus (toxoid, SC)", animal_id: null, purchase_batch_id: 3 }, true],
    ["US spelling and toxoid", { title: "[Batch #5] Day 20: vaccinate Enterotoxemia + tetanus toxoid", animal_id: null, purchase_batch_id: 5 }, true],
    ["pre-kidding, tag naming TT", { title: "Pre-kidding ET+TT vaccine: TT-07" }, true],
    ["pre-kidding booster", { title: "Pre-kidding ET+TT vaccine booster: G-007" }, true],
    ["supplier naming tetanus on a PPR duty", { title: "[TT Traders #4] Day 10: vaccinate PPR (live viral, SC)", animal_id: null, purchase_batch_id: 4 }, false],
    ["supplier naming ET on a tetanus-free duty", { title: "[ET Agencies #4] Day 30: vaccinate Goat Pox", animal_id: null, purchase_batch_id: 4 }, false],
    ["ET alone", { title: "[Batch #5] Day 20: vaccinate ET", animal_id: null, purchase_batch_id: 5 }, false],
    ["a deworming duty", { title: "[Batch #5] Day 4: deworm ET TT", category: "DEWORMING", animal_id: null, purchase_batch_id: 5 }, false],
    ["a herd round naming both", { title: "Catch-up: ET + TT for voided records", title_key: "health_record_void_catch_up_round", animal_id: null, purchase_batch_id: null }, false],
    ["a words-inside match (settle, attest)", { title: "[Batch #5] Day 20: settle attest", animal_id: null, purchase_batch_id: 5 }, false],
  ];
  it.each(cases)("%s", (_label, overrides, combined) => {
    const task = duty(overrides);
    expect(isCombinedProductDuty(task)).toBe(combined);
    expect(combinedDutyComponents(task)).toEqual(combined ? [ET, TT] : null);
  });

  it("names the vaccines with the server's exact programme names", () => {
    expect(COMBINED_ET_TT_COMPONENTS).toEqual([ET, TT]);
  });

  it("maps the server's refusal byte for byte (services/health.py)", () => {
    expect(COMBINED_TARGET_UNREADABLE_DETAIL).toBe(
      "This duty's vaccine gives ET and Tetanus (TT) in one dose, and the disease target names " +
        "neither: write both (for example 'ET + TT'), leave it blank, or confirm both in " +
        "schedule_components",
    );
  });
});

describe("a combined duty opened from its deep link (health-06)", () => {
  it("starts with both vaccines ticked and sends them", async () => {
    // The "closes only when both were given" alert must never mount while
    // the link resolves (a screen reader would announce it).
    let alerted = 0;
    const observer = new MutationObserver((mutations) => {
      for (const mutation of mutations) {
        for (const node of Array.from(mutation.addedNodes)) {
          if (
            node instanceof HTMLElement &&
            (node.matches('[data-testid="health-components-required"]') ||
              node.querySelector('[data-testid="health-components-required"]') !== null)
          ) {
            alerted += 1;
          }
        }
      }
    });
    observer.observe(document.body, { childList: true, subtree: true });
    window.history.replaceState({}, "", "/health?task_id=710&animal_id=7");
    const user = userEvent.setup();
    renderPage();
    const dialog = await screen.findByRole("dialog");
    const group = await within(dialog).findByTestId("health-schedule-components");
    await waitFor(() =>
      expect(within(group).getByRole("checkbox", { name: ET })).toBeChecked(),
    );
    observer.disconnect();
    expect(alerted).toBe(0);
    expect(within(group).getByRole("checkbox", { name: TT })).toBeChecked();
    expect(within(dialog).queryByTestId("health-components-required")).toBeNull();
    const save = within(dialog).getByRole("button", { name: "Save event" });
    expect(save).toBeEnabled();
    const target = within(dialog).getByLabelText("Disease target");
    await user.clear(target);
    await user.type(target, "-");
    await user.click(save);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      scope: "animal",
      animal_id: 7,
      task_id: 710,
      disease_target: "-",
      schedule_components: [ET, TT],
    });
  });
});

describe("the ticks in Telugu (health-06)", () => {
  it("holds Save with the Telugu sentence until both vaccines are ticked again", async () => {
    const { user, dialog } = await linkDuty(booster, "te");
    const group = await within(dialog).findByTestId("health-schedule-components");
    expect(group).toHaveTextContent(TE["health.form.componentsLabel"]);
    const et = within(group).getByRole("checkbox", { name: TE["taskGen.programme.et"] });
    const tt = within(group).getByRole("checkbox", { name: TE["taskGen.programme.tt"] });
    expect(et).toBeChecked();
    expect(tt).toBeChecked();
    const save = within(dialog).getByRole("button", { name: TE["health.form.save"] });
    await user.click(et);
    await user.click(tt);
    expect(save).toBeDisabled();
    const blocked = within(dialog).getByTestId("health-components-required");
    expect(blocked).toHaveTextContent(TE["health.validation.componentsBoth"]);
    expect(blocked).toHaveAttribute("role", "alert");
    expect(et).toHaveAttribute("aria-invalid", "true");
    // One back on is not enough: the duty is one dose of both.
    await user.click(tt);
    expect(save).toBeDisabled();
    expect(within(dialog).getByTestId("health-components-required")).toBeInTheDocument();
    await user.click(save);
    expect(posted).toHaveLength(0);
    await user.click(et);
    expect(save).toBeEnabled();
    expect(within(dialog).queryByTestId("health-components-required")).toBeNull();
    await user.click(save);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ task_id: booster.id, schedule_components: [ET, TT] });
  });
});

describe("a duty's ticks belong to that duty (health-06)", () => {
  it("an untick on one combined duty never carries over to the next", async () => {
    const { user, dialog } = await linkDuty(preKidding);
    const group = await within(dialog).findByTestId("health-schedule-components");
    await user.click(within(group).getByRole("checkbox", { name: TT }));
    expect(within(dialog).getByTestId("health-components-required")).toBeInTheDocument();
    await user.click(within(dialog).getByLabelText("Linked duty"));
    const next = (await screen.findAllByRole("option")).find((item) =>
      (item.textContent ?? "").startsWith(resolveTaskTitle(booster, "en")),
    );
    await user.click(next as HTMLElement);
    await waitFor(() =>
      expect(
        within(within(dialog).getByTestId("health-schedule-components")).getByRole("checkbox", {
          name: TT,
        }),
      ).toBeChecked(),
    );
    expect(within(dialog).queryByTestId("health-components-required")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ task_id: booster.id, schedule_components: [ET, TT] });
  });
});

describe("leaving the duty drops its ticks (health-06)", () => {
  it("a new target scope unlinks the combined duty", async () => {
    const { user, dialog } = await linkDuty(preKidding);
    await within(dialog).findByTestId("health-schedule-components");
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await waitFor(() =>
      expect(within(dialog).queryByTestId("health-schedule-components")).toBeNull(),
    );
    expect(within(dialog).queryByTestId("health-components-required")).toBeNull();
    expect(within(dialog).getByLabelText("Linked duty")).toHaveTextContent(
      translate("en", "common.none"),
    );
  });
});

describe("the log's kept disease target (health-06)", () => {
  it("rewrites only a line that starts with the server's prefix", async () => {
    events = [
      event({
        id: 93,
        notes: "Target as entered: -\nVet said: Target as entered: is not a field\nLot checked",
      }),
    ];
    renderPage();
    const expected = translate("en", "health.log.targetAsEntered", { text: "-" });
    const note = await screen.findByTitle(
      `${expected} Vet said: Target as entered: is not a field Lot checked`,
    );
    expect(note.getAttribute("title")).toBe(
      `${expected}\nVet said: Target as entered: is not a field\nLot checked`,
    );
  });

  it("leaves a note without the prefix exactly as written", async () => {
    events = [event({ id: 94, notes: "Given at noon" })];
    renderPage("te");
    const note = await screen.findByTitle("Given at noon");
    expect(note).toHaveTextContent("Given at noon");
  });
});

// ---------------------------------------------------------------------------
// Round 2 (tester): the steps the field guide ("Only one of the two vaccines
// was given") and the form's own message give, followed on the form itself:
// unlink, choose the type again (and, for the day-20 duty, the batch again),
// then the vaccine given in the Advanced section's template list, by the
// English names both languages' messages quote. The record goes out
// unlinked, with that one programme and no ticks.
// ---------------------------------------------------------------------------
const PRE_KIDDING = "ET + TT pre-kidding";
// The seeded programmes the template list shows (backend app/seed.py), by name.
const VACCINE_TEMPLATES: ScheduleTemplateOut[] = [
  {
    id: 21,
    name: ET,
    timing_note: "Annual, May–June (pre-monsoon); first week if dam unvaccinated",
    event_type: "VACCINE",
    next_due_short_gap_days: 18,
    booster_round: true,
  },
  {
    id: 23,
    name: TT,
    timing_note: "Often given combined with ET; standalone yearly booster for injury-risk herds",
    event_type: "VACCINE",
    next_due_short_gap_days: 14,
    booster_round: false,
  },
  {
    id: 24,
    name: PRE_KIDDING,
    timing_note: "4–6 weeks before kidding; two doses 15 days apart; each pregnancy",
    event_type: "VACCINE",
    next_due_short_gap_days: 14,
    booster_round: false,
  },
  {
    id: 30,
    name: "Deworming",
    timing_note: "Every 3 months",
    event_type: "DEWORMING",
    next_due_short_gap_days: 14,
    booster_round: false,
  },
];

/** Open the Advanced section's template list and return its options. */
async function openTemplateList(
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
  language: "en" | "te",
): Promise<HTMLElement[]> {
  await user.click(within(dialog).getByText(translate(language, "health.form.advancedTitle")));
  await user.click(within(dialog).getByLabelText(translate(language, "health.form.templateLabel")));
  return screen.findAllByRole("option");
}

function optionNamed(options: HTMLElement[], name: string): HTMLElement {
  const found = options.find((option) => (option.textContent ?? "").startsWith(`${name} — `));
  expect(found, name).toBeDefined();
  return found as HTMLElement;
}

describe("only one vaccine of a combined duty given: the steps, on the form (health-06 round 2)", () => {
  beforeEach(() => {
    server.use(
      http.get("/api/health/schedule-templates", () =>
        HttpResponse.json({ templates: VACCINE_TEMPLATES }),
      ),
    );
  });

  it("records the ET given on its own for the same doe, after unlinking her pre-kidding duty", async () => {
    const { user, dialog } = await linkDuty(preKidding);
    await waitFor(() =>
      expect(within(dialog).getByLabelText("Disease target")).toHaveValue(PRE_KIDDING),
    );
    const group = await within(dialog).findByTestId("health-schedule-components");
    await user.click(within(group).getByRole("checkbox", { name: TT }));
    expect(within(dialog).getByTestId("health-components-required")).toHaveTextContent(
      translate("en", "health.validation.componentsBoth"),
    );
    expect(within(dialog).getByRole("button", { name: "Save event" })).toBeDisabled();

    // "Then unlink the duty (choose "— none —" in "Linked duty")".
    await user.click(within(dialog).getByLabelText(translate("en", "health.form.linkedDutyLabel")));
    await user.click(await screen.findByRole("option", { name: translate("en", "common.none") }));
    await waitFor(() =>
      expect(within(dialog).queryByTestId("health-schedule-components")).toBeNull(),
    );
    expect(within(dialog).queryByTestId("health-components-required")).toBeNull();
    // "Unlinking empties the type and the disease target the duty filled in".
    expect(within(dialog).getByLabelText("Type")).toHaveTextContent("Choose the type");
    expect(within(dialog).getByLabelText("Disease target")).toHaveValue("");
    expect(within(dialog).getByRole("radio", { name: "Single animal" })).toBeChecked();

    // "choose the type "Vaccination" again", then the vaccine in the template list.
    await chooseEventType(user, dialog);
    const options = await openTemplateList(user, dialog, "en");
    // The list offers both single vaccines and the course the guide warns about.
    for (const name of [ET, TT, PRE_KIDDING]) optionNamed(options, name);
    expect(options.some((option) => (option.textContent ?? "").startsWith("Deworming"))).toBe(false);
    await user.click(optionNamed(options, ET));

    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      scope: "animal",
      animal_id: 7,
      type: "VACCINE",
      schedule_template_name: ET,
      task_id: null,
    });
    expect(posted[0].disease_target ?? null).toBeNull();
    expect(posted[0]).not.toHaveProperty("schedule_components");
  });

  it("in Telugu, the message's boxes and its two English names are the form's own; the tetanus is recorded on its own", async () => {
    const message = TE["health.validation.componentsBoth"];
    // The message sends the crew to the form's own boxes, in Telugu.
    expect(message).toContain(TE["health.form.linkedDutyLabel"]);
    expect(message).toContain(`‘${TE["health.form.templateLabel"]}’`);

    const { user, dialog } = await linkDuty(preKidding, "te");
    const group = await within(dialog).findByTestId("health-schedule-components");
    await user.click(within(group).getByRole("checkbox", { name: TE["taskGen.programme.et"] }));
    expect(within(dialog).getByTestId("health-components-required")).toHaveTextContent(message);

    await user.click(within(dialog).getByLabelText(TE["health.form.linkedDutyLabel"]));
    await user.click(await screen.findByRole("option", { name: TE["common.none"] }));
    await waitFor(() =>
      expect(within(dialog).queryByTestId("health-schedule-components")).toBeNull(),
    );
    await chooseEventTypeTelugu(user, dialog);
    const options = await openTemplateList(user, dialog, "te");
    // The Telugu message quotes the programmes in English: so does the list.
    for (const name of COMBINED_ET_TT_COMPONENTS) {
      expect(message).toContain(`‘${name}’`);
      optionNamed(options, name);
    }
    await user.click(optionNamed(options, TT));

    await user.click(within(dialog).getByRole("button", { name: TE["health.form.save"] }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      scope: "animal",
      animal_id: 7,
      type: "VACCINE",
      schedule_template_name: TT,
      task_id: null,
    });
    expect(posted[0]).not.toHaveProperty("schedule_components");
  });

  it("records one vaccine for the whole batch after unlinking the day-20 duty, the batch chosen again", async () => {
    const reviews: Record<string, unknown>[] = [];
    server.use(
      http.post("/api/health/events/preview", async ({ request }) => {
        reviews.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({
          scope: "batch",
          bucket: null,
          purchase_batch_id: 9,
          task_id: null,
          round_component: null,
          target_animal_ids: [5, 6],
          target_animals: [
            { id: 5, tag_number: "B9-01", name: null },
            { id: 6, tag_number: "B9-02", name: null },
          ],
          target_animal_ages_months: [12, 12],
          target_count: 2,
          max_targets: 250,
          has_more: false,
          matching_count: null,
          target_animal_also_asked_by: [],
          already_dosed: [],
        });
      }),
    );
    const { user, dialog } = await linkDuty(dayTwenty);
    await waitFor(() =>
      expect(within(dialog).getByRole("radio", { name: "Purchase batch" })).toBeChecked(),
    );
    const group = await within(dialog).findByTestId("health-schedule-components");
    // Only tetanus was at hand.
    await user.click(within(group).getByRole("checkbox", { name: ET }));
    expect(within(dialog).getByTestId("health-components-required")).toBeInTheDocument();

    await user.click(within(dialog).getByLabelText("Linked duty"));
    await user.click(await screen.findByRole("option", { name: "— none —" }));
    await waitFor(() =>
      expect(within(dialog).getByRole("radio", { name: "Single animal" })).toBeChecked(),
    );
    // "and for the day-20 duty "Purchase batch" and the batch again".
    await chooseEventType(user, dialog);
    await user.click(within(dialog).getByRole("radio", { name: "Purchase batch" }));
    await user.click(within(dialog).getByRole("button", { name: "Purchase batch *" }));
    await user.click(
      await screen.findByRole("option", { name: "Batch #9 — 2 active in quarantine" }),
    );
    const options = await openTemplateList(user, dialog, "en");
    await user.click(optionNamed(options, TT));

    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await user.click(await within(dialog).findByRole("button", { name: "Confirm for 2 animals" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(reviews.at(-1)).toMatchObject({ scope: "batch", purchase_batch_id: 9 });
    expect(reviews.at(-1)?.task_id ?? null).toBeNull();
    expect(posted[0]).toMatchObject({
      scope: "batch",
      purchase_batch_id: 9,
      expected_animal_ids: [5, 6],
      type: "VACCINE",
      schedule_template_name: TT,
      task_id: null,
    });
    expect(posted[0]).not.toHaveProperty("schedule_components");
  });
});
