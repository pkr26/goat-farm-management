/**
 * dated-repeats-and-young-stock-guards (register KNOWN-GAP, CAL-ET-HS): the
 * health form tells the crew, before saving, the farm protocol's date the
 * server will store on an ET dose when the next due date is left empty:
 *
 * - one animal: the ET check's protocol_next_due (a meat male: the 1st of the
 *   month 3 or 4 months on; a young female: 4; a kid after an early course:
 *   the month it turns 2 months), with "unless the vet wrote a date";
 * - a pen: the review's protocol_next_dues, as one pen hint;
 * - both hide once a date is typed (a typed date is the vet's);
 * - a date typed on a kids' first-vaccinations round warns that it becomes
 *   every recorded kid's next due date (never blocking the save);
 * - the log shows the server's next-due authorities in the reader's language.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  HealthBulkTargetPreviewOut,
  HealthEventOut,
  ProtocolNextDueOut,
  TaskOut,
} from "@/api/generated/models";
import { farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { SERVER_NEXT_DUE_AUTHORITIES, nextDueAuthorityLabel } from "@/lib/next-due-authority";
import { chooseEventType, chooseEventTypeTelugu } from "@/test/explicit-choices";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import HealthPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

type User = ReturnType<typeof userEvent.setup>;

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
const HINT = "health-et-protocol-next-due-hint";
const PEN_HINT = "health-et-protocol-next-due-pen-hint";
const FIRST_DOSE_WARNING = "health-first-dose-round-next-due-warning";
const ET = "Enterotoxaemia (ET)";

const ANIMALS = [
  { id: 401, tag_number: "FIN-1", name: null, current_bucket: "MALE_KIDS" },
  { id: 402, tag_number: "KID-E", name: null, current_bucket: "RECOVERY" },
  { id: 403, tag_number: "GRO-1", name: null, current_bucket: "FEMALE_KIDS" },
  { id: 404, tag_number: "NEW-1", name: null, current_bucket: "FEMALE_KIDS" },
];

const PROTOCOL: Record<number, ProtocolNextDueOut | null> = {
  401: {
    animal_id: 401,
    animal_tag: "FIN-1",
    next_due_date: "2027-01-01",
    group: "finisher",
    authority: "Farm protocol: finisher ET",
    basis: "course",
    months: 3,
    age_months: null,
  },
  402: {
    animal_id: 402,
    animal_tag: "KID-E",
    next_due_date: "2027-05-01",
    group: "finisher",
    authority: "Farm protocol: finisher ET",
    basis: "early_course",
    months: null,
    age_months: 2,
  },
  403: {
    animal_id: 403,
    animal_tag: "GRO-1",
    next_due_date: "2027-02-01",
    group: "grower",
    authority: "Farm protocol: grower ET",
    basis: "course",
    months: 4,
    age_months: null,
  },
  404: null,
};

function makeTask(overrides: Partial<TaskOut>): TaskOut {
  return {
    id: 1,
    title: "Task",
    title_key: null,
    title_args: {},
    due_date: TODAY,
    status: "PENDING",
    category: "VACCINE",
    auto_generated: true,
    animal_id: null,
    purchase_batch_id: null,
    breeding_record_id: null,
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
    action_url: null,
    ...overrides,
  };
}

function makeEvent(overrides: Partial<HealthEventOut>): HealthEventOut {
  return {
    id: 1,
    animal_id: 401,
    purchase_batch_id: null,
    date: "2026-10-01",
    type: "VACCINE",
    product_name: "Raksha ET",
    disease_target: ET,
    dose: "2 ml",
    route: "SC",
    vet_name: null,
    cost: null,
    next_due_date: "2027-01-01",
    schedule_template_name: ET,
    next_due_authority: "Farm protocol: finisher ET",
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
    created_at: "2026-01-01T00:00:00Z",
    animal_tag: "FIN-1",
    ...overrides,
  };
}

const firstDoseRound = makeTask({
  id: 950,
  title: "Kids' first vaccinations at 2 months (December 2026): Enterotoxaemia (ET)",
  title_key: "young_stock_first_dose_round",
  title_args: {
    components: [ET],
    month: "December",
    year: 2026,
    age_months: 2,
    due_date: TODAY,
  },
});

let events: HealthEventOut[];
let tasks: TaskOut[];
let pen: ProtocolNextDueOut[];
let fmdNear: { animal_id: number; animal_tag: string; date: string }[];

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  events = [];
  tasks = [];
  pen = [];
  fmdNear = [];
  server.use(
    http.get("/api/health/events", () =>
      HttpResponse.json({ events, total: events.length, limit: 50, offset: 0 }),
    ),
    http.get("/api/health/animals", () =>
      HttpResponse.json({ animals: ANIMALS, total: ANIMALS.length, limit: 50, offset: 0 }),
    ),
    http.get("/api/health/purchase-batches", () =>
      HttpResponse.json({ batches: [], total: 0, limit: 50, offset: 0 }),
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
    http.get("/api/health/events/et-repeat-check", ({ request }) => {
      const animalId = Number(new URL(request.url).searchParams.get("animal_id"));
      return HttpResponse.json({
        gives_et: true,
        recent_et_doses: [],
        protocol_next_due: PROTOCOL[animalId] ?? null,
        fmd_doses_near: fmdNear.filter((dose) => dose.animal_id === animalId),
      });
    }),
    http.post("/api/health/events/preview", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      const ids = ANIMALS.filter((animal) => animal.current_bucket === body.bucket).map(
        (animal) => animal.id,
      );
      const preview: HealthBulkTargetPreviewOut = {
        scope: "bucket",
        bucket: body.bucket as HealthBulkTargetPreviewOut["bucket"],
        purchase_batch_id: null,
        task_id: null,
        round_component: null,
        target_animal_ids: ids,
        target_animals: ids.map((id) => ({
          id,
          tag_number: ANIMALS.find((animal) => animal.id === id)?.tag_number ?? String(id),
          name: null,
        })),
        target_animal_ages_months: ids.map(() => null),
        target_count: ids.length,
        max_targets: 250,
        has_more: false,
        matching_count: null,
        already_recorded_count: 0,
        recent_doses: [],
        same_day_other_products: [],
        protocol_next_dues: pen.filter((row) => ids.includes(row.animal_id)),
        fmd_doses_near: fmdNear.filter((dose) => ids.includes(dose.animal_id)),
      };
      return HttpResponse.json(preview);
    }),
    http.post("/api/health/events", () => HttpResponse.json([], { status: 201 })),
  );
});

afterEach(() => {
  window.localStorage.clear();
  window.history.replaceState({}, "", "/health");
  document.documentElement.lang = "en";
});

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

async function openForm(language: "en" | "te" = "en") {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <HealthPage />
    </LanguageProvider>,
  );
  await user.click(
    await screen.findByRole("button", { name: translate(language, "health.addEvent") }),
  );
  return { user, dialog: await screen.findByRole("dialog") };
}

async function oneEtAnimal(user: User, dialog: HTMLElement, tag: RegExp) {
  await chooseEventType(user, dialog);
  await pickOption(
    user,
    within(dialog).getByRole("button", { name: translate("en", "health.form.animalLabel") }),
    tag,
  );
  const target = within(dialog).getByLabelText("Disease target");
  await user.clear(target);
  await user.type(target, ET);
}

function describedBy(dialog: HTMLElement): string[] {
  return (within(dialog).getByLabelText("Next due date").getAttribute("aria-describedby") ?? "").split(
    " ",
  );
}

describe("the farm protocol's ET date on the health form", () => {
  it("shows a meat male's date until a date is typed", async () => {
    const { user, dialog } = await openForm();
    await oneEtAnimal(user, dialog, /FIN-1/);
    const hint = await within(dialog).findByTestId(HINT);
    expect(hint).toHaveTextContent(
      translate("en", "health.form.etProtocolNextDueHintFinisher", {
        date: formatDate("2027-01-01"),
        months: 3,
      }),
    );
    expect(hint).toHaveTextContent("unless the vet wrote a date");
    expect(describedBy(dialog)).toContain(hint.id);
    await user.type(within(dialog).getByLabelText("Next due date"), "2027-02-01");
    await waitFor(() => expect(within(dialog).queryByTestId(HINT)).toBeNull());
    await user.clear(within(dialog).getByLabelText("Next due date"));
    expect(await within(dialog).findByTestId(HINT)).toBeInTheDocument();
  });

  it("words a young female's date and an early course's month", async () => {
    const { user, dialog } = await openForm();
    await oneEtAnimal(user, dialog, /GRO-1/);
    expect(await within(dialog).findByTestId(HINT)).toHaveTextContent(
      translate("en", "health.form.etProtocolNextDueHintGrower", {
        date: formatDate("2027-02-01"),
        months: 4,
      }),
    );
    await pickOption(
      user,
      within(dialog).getByRole("button", { name: translate("en", "health.form.animalLabel") }),
      /KID-E/,
    );
    await waitFor(() =>
      expect(within(dialog).getByTestId(HINT)).toHaveTextContent(
        translate("en", "health.form.etProtocolNextDueHintEarlyCourse", {
          date: formatDate("2027-05-01"),
          age_months: 2,
        }),
      ),
    );
    // A lone first dose gets no protocol date: no hint.
    await pickOption(
      user,
      within(dialog).getByRole("button", { name: translate("en", "health.form.animalLabel") }),
      /NEW-1/,
    );
    await waitFor(() => expect(within(dialog).queryByTestId(HINT)).toBeNull());
  });

  it("shows the pen hint for a reviewed pen the record would date", async () => {
    pen = [PROTOCOL[403]!];
    const { user, dialog } = await openForm();
    await chooseEventType(user, dialog);
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Female kids");
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    const hint = await within(dialog).findByTestId(PEN_HINT);
    expect(hint).toHaveTextContent(translate("en", "health.form.etProtocolNextDuePenHint"));
    expect(describedBy(dialog)).toContain(hint.id);
    await user.type(within(dialog).getByLabelText("Next due date"), "2027-03-01");
    await waitFor(() => expect(within(dialog).queryByTestId(PEN_HINT)).toBeNull());
  });

  it("warns when a date is typed on a kids' first-vaccinations round, never blocking", async () => {
    tasks = [firstDoseRound];
    const { user, dialog } = await openForm();
    await chooseEventType(user, dialog);
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByLabelText("Linked duty"), /first vaccinations/i);
    expect(within(dialog).queryByTestId(FIRST_DOSE_WARNING)).toBeNull();
    await user.type(within(dialog).getByLabelText("Next due date"), "2027-02-01");
    const warning = await within(dialog).findByTestId(FIRST_DOSE_WARNING);
    expect(warning).toHaveAttribute("data-tone", "warning");
    expect(warning).toHaveTextContent(translate("en", "health.form.firstDoseRoundNextDueWarning"));
    await user.clear(within(dialog).getByLabelText("Next due date"));
    await waitFor(() => expect(within(dialog).queryByTestId(FIRST_DOSE_WARNING)).toBeNull());
  });

  it("reads the hint in Telugu", async () => {
    const { user, dialog } = await openForm("te");
    await chooseEventTypeTelugu(user, dialog);
    await pickOption(
      user,
      within(dialog).getByRole("button", { name: translate("te", "health.form.animalLabel") }),
      /FIN-1/,
    );
    const target = within(dialog).getByLabelText(translate("te", "health.form.diseaseTargetLabel"));
    await user.type(target, ET);
    expect(await within(dialog).findByTestId(HINT)).toHaveTextContent(
      (te["health.form.etProtocolNextDueHintFinisher"] as string)
        .replace("{date}", formatDate("2027-01-01"))
        .replace("{months}", "3"),
    );
  });
});

describe("an ET record near an FMD dose (R33)", () => {
  it("warns for one goat and for a pen, never blocking the save", async () => {
    fmdNear = [{ animal_id: 403, animal_tag: "GRO-1", date: "2026-12-17" }];
    const { user, dialog } = await openForm();
    await oneEtAnimal(user, dialog, /GRO-1/);
    const one = await within(dialog).findByTestId("health-fmd-near-clostridial-animal");
    expect(one).toHaveAttribute("data-tone", "warning");
    expect(one).toHaveTextContent(
      translate("en", "health.form.fmdNearClostridialOne", { date: formatDate("2026-12-17") }),
    );
    expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled();

    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Female kids");
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    const pen = await within(dialog).findByTestId("health-fmd-near-clostridial");
    expect(pen).toHaveTextContent(
      translate("en", "health.form.fmdNearClostridialPenOne", { tags: "GRO-1" }),
    );
  });
});

describe("the log's next-due authorities", () => {
  it("shows the server's authorities in the reader's language, a typed one as typed", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    events = [
      makeEvent({ id: 1 }),
      makeEvent({
        id: 2,
        animal_id: 403,
        animal_tag: "GRO-1",
        next_due_date: "2027-02-01",
        next_due_authority: "Farm protocol: grower ET",
      }),
      makeEvent({
        id: 3,
        animal_id: 402,
        animal_tag: "KID-E",
        next_due_date: "2027-04-05",
        next_due_authority: "Farm protocol: dam not protected",
      }),
      makeEvent({
        id: 4,
        animal_id: 404,
        animal_tag: "NEW-1",
        next_due_date: "2027-03-01",
        next_due_authority: "Vet visit note",
      }),
    ];
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    const table = await screen.findByRole("table");
    await waitFor(() => expect(table.textContent).toContain("Vet visit note"));
    for (const key of [
      "health.log.nextDueAuthority.finisherEt",
      "health.log.nextDueAuthority.growerEt",
      "health.log.nextDueAuthority.kidEarlyEt",
    ] as const) {
      expect(table.textContent).toContain(` · ${te[key] as string}`);
    }
    expect(table.textContent).not.toContain("Farm protocol:");
  });

  it("labels exactly the server's strings, the English equal to them", () => {
    const t = (key: keyof typeof en) => en[key];
    for (const [authority, key] of Object.entries(SERVER_NEXT_DUE_AUTHORITIES)) {
      expect(en[key]).toBe(authority);
      expect(nextDueAuthorityLabel(` ${authority} `, t as never)).toBe(authority);
      expect(te[key]).toBeTruthy();
      expect(te[key]).not.toBe(en[key]);
    }
    expect(nextDueAuthorityLabel("Farm vet", t as never)).toBe("Farm vet");
  });
});
