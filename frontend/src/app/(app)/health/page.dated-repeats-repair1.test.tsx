/**
 * dated-repeats-and-young-stock-guards repair 1 (RT-24) on the health form:
 *
 * - an FMD record shows, before it is saved, a clostridial dose recorded less
 *   than a week after it (clostridial_doses_after, R40), for one goat and for
 *   a pen, naming the dose's programme;
 * - a PPR or goat pox record shows another live dose less than 4 weeks from
 *   it (live_doses_near, R38): one handling or 4 weeks apart;
 * - every one is a warning only: Save stays enabled;
 * - beside the one-animal deferral check's own spacing refusal for the goat
 *   (FMD_CLOSTRIDIAL_SPACING) the soft FMD lines are hidden: the refusal says
 *   it;
 * - the one-animal check is asked on the dose day: it sends dosed_on when the
 *   form has one.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut } from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import te from "@/lib/i18n/te";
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
const ET = "Enterotoxaemia (ET)";
const ANIMALS = [
  { id: 501, tag_number: "SALE-1", name: null, current_bucket: "MALE_KIDS" },
  { id: 502, tag_number: "SALE-2", name: null, current_bucket: "MALE_KIDS" },
  { id: 503, tag_number: "SALE-3", name: null, current_bucket: "MALE_KIDS" },
];

interface SpacingDose {
  animal_id: number;
  animal_tag: string;
  date: string;
  programme?: string;
}

let fmdNear: SpacingDose[];
let clostridialAfter: SpacingDose[];
let liveNear: SpacingDose[];
let spacingRefused: boolean;
let etChecks: URLSearchParams[];

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  fmdNear = [];
  clostridialAfter = [];
  liveNear = [];
  spacingRefused = false;
  etChecks = [];
  server.use(
    http.get("/api/health/events", () =>
      HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 }),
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
        today: [],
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
      const params = new URL(request.url).searchParams;
      etChecks.push(params);
      const animalId = Number(params.get("animal_id"));
      return HttpResponse.json({
        gives_et: false,
        recent_et_doses: [],
        protocol_next_due: null,
        fmd_doses_near: fmdNear.filter((dose) => dose.animal_id === animalId),
        clostridial_doses_after: clostridialAfter.filter((dose) => dose.animal_id === animalId),
        live_doses_near: liveNear.filter((dose) => dose.animal_id === animalId),
      });
    }),
    http.post("/api/health/events/vaccine-deferral-check", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      return HttpResponse.json({
        applies: true,
        deferrals: spacingRefused
          ? [
              {
                animal_id: body.animal_id,
                animal_tag: "SALE-1",
                programme: ET,
                reason: "FMD_CLOSTRIDIAL_SPACING",
                give_from: "2028-03-08",
                give_from_estimated: true,
                stored: false,
                deferred_on: null,
                detail: {
                  variant: "fmd_first_due",
                  fmd_due: "2028-03-01",
                  fmd_by: "2028-03-05",
                  festival: "2028-05-05",
                },
              },
            ]
          : [],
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
        fmd_doses_near: fmdNear.filter((dose) => ids.includes(dose.animal_id)),
        clostridial_doses_after: clostridialAfter
          .filter((dose) => ids.includes(dose.animal_id))
          .map((dose) => ({ ...dose, programme: dose.programme ?? ET })),
        live_doses_near: liveNear
          .filter((dose) => ids.includes(dose.animal_id))
          .map((dose) => ({ ...dose, programme: dose.programme ?? "PPR" })),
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

async function oneAnimal(user: User, dialog: HTMLElement, tag: RegExp, target: string) {
  await chooseEventType(user, dialog);
  await pickOption(
    user,
    within(dialog).getByRole("button", { name: translate("en", "health.form.animalLabel") }),
    tag,
  );
  const box = within(dialog).getByLabelText("Disease target");
  await user.clear(box);
  await user.type(box, target);
}

async function reviewPen(user: User, dialog: HTMLElement, target: string) {
  await chooseEventType(user, dialog);
  const box = within(dialog).getByLabelText("Disease target");
  await user.clear(box);
  await user.type(box, target);
  await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
  await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
  await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
}

describe("an FMD record with a clostridial dose just after it (R40)", () => {
  it("warns for one goat, naming the dose's programme, and Save stays enabled", async () => {
    clostridialAfter = [{ animal_id: 501, animal_tag: "SALE-1", date: "2026-12-20", programme: ET }];
    const { user, dialog } = await openForm();
    await oneAnimal(user, dialog, /SALE-1/, "FMD");
    const one = await within(dialog).findByTestId("health-clostridial-after-fmd-animal");
    expect(one).toHaveAttribute("data-tone", "warning");
    expect(one).toHaveTextContent(
      translate("en", "health.form.clostridialAfterFmdOne", {
        programme: ET,
        date: formatDate("2026-12-20"),
      }),
    );
    expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled();
  });

  it("warns on a pen review naming one goat", async () => {
    clostridialAfter = [{ animal_id: 502, animal_tag: "SALE-2", date: "2026-12-20" }];
    const { user, dialog } = await openForm();
    await reviewPen(user, dialog, "FMD");
    expect(await within(dialog).findByTestId("health-clostridial-after-fmd")).toHaveTextContent(
      translate("en", "health.form.clostridialAfterFmdPenOne", { tags: "SALE-2" }),
    );
    expect(confirm(dialog)).toBeEnabled();
  });

  it("warns on a pen review naming several goats", async () => {
    clostridialAfter = ANIMALS.map((animal) => ({
      animal_id: animal.id,
      animal_tag: animal.tag_number,
      date: "2026-12-20",
    }));
    const { user, dialog } = await openForm();
    await reviewPen(user, dialog, "FMD");
    expect(await within(dialog).findByTestId("health-clostridial-after-fmd")).toHaveTextContent(
      translate("en", "health.form.clostridialAfterFmdPen", {
        count: 3,
        tags: "SALE-1, SALE-2, SALE-3",
      }),
    );
    expect(confirm(dialog)).toBeEnabled();
  });
});

function confirm(dialog: HTMLElement): HTMLElement {
  return within(dialog).getByRole("button", {
    name: translate("en", "health.form.confirmForMany", { count: ANIMALS.length }),
  });
}

describe("a live dose less than 4 weeks from another (R38)", () => {
  it("warns for one goat and a pen: one handling or 4 weeks apart", async () => {
    liveNear = [{ animal_id: 503, animal_tag: "SALE-3", date: "2026-12-10", programme: "Goat Pox" }];
    const { user, dialog } = await openForm();
    await oneAnimal(user, dialog, /SALE-3/, "PPR");
    const one = await within(dialog).findByTestId("health-live-dose-near-animal");
    expect(one).toHaveTextContent(
      translate("en", "health.form.liveDoseNearOne", {
        programme: "Goat Pox",
        date: formatDate("2026-12-10"),
      }),
    );
    expect(within(dialog).getByRole("button", { name: "Save event" })).toBeEnabled();
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Male kids");
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    expect(await within(dialog).findByTestId("health-live-dose-near")).toHaveTextContent(
      translate("en", "health.form.liveDoseNearPenOne", { tags: "SALE-3" }),
    );
    expect(confirm(dialog)).toBeEnabled();
  });

  it("reads in Telugu with the Telugu programme name", async () => {
    liveNear = [{ animal_id: 503, animal_tag: "SALE-3", date: "2026-12-10", programme: "Goat Pox" }];
    const { user, dialog } = await openForm("te");
    await chooseEventTypeTelugu(user, dialog);
    await pickOption(
      user,
      within(dialog).getByRole("button", { name: translate("te", "health.form.animalLabel") }),
      /SALE-3/,
    );
    await user.type(
      within(dialog).getByLabelText(translate("te", "health.form.diseaseTargetLabel")),
      "PPR",
    );
    const one = await within(dialog).findByTestId("health-live-dose-near-animal");
    expect(one.textContent).toContain(te["taskGen.programme.goat_pox"] as string);
    expect(one.textContent).toContain("ఒకేసారి పట్టుకుని");
  });
});

describe("the soft FMD lines beside the deferral check's own refusal", () => {
  it("hides the FMD-near line when the rule already holds the pair for her", async () => {
    fmdNear = [{ animal_id: 501, animal_tag: "SALE-1", date: "2026-12-17" }];
    spacingRefused = true;
    const { user, dialog } = await openForm();
    await oneAnimal(user, dialog, /SALE-1/, ET);
    const refusal = await within(dialog).findByTestId("health-animal-deferral");
    expect(refusal).toHaveTextContent(
      translate("en", "health.deferral.spacingFmdFirstDue", {
        fmd_due: formatDate("2028-03-01"),
        fmd_by: formatDate("2028-03-05"),
      }),
    );
    await waitFor(() => expect(etChecks.length).toBeGreaterThan(0));
    await waitFor(() =>
      expect(within(dialog).queryByTestId("health-fmd-near-clostridial-animal")).toBeNull(),
    );
  });

  it("shows it with no refusal for the pair", async () => {
    fmdNear = [{ animal_id: 501, animal_tag: "SALE-1", date: "2026-12-17" }];
    const { user, dialog } = await openForm();
    await oneAnimal(user, dialog, /SALE-1/, ET);
    expect(await within(dialog).findByTestId("health-fmd-near-clostridial-animal")).toBeInTheDocument();
    expect(within(dialog).queryByTestId("health-animal-deferral")).toBeNull();
  });
});

describe("the one-animal check on the dose day", () => {
  it("sends dosed_on when the form has one, and none for a same-day record", async () => {
    server.use(
      http.post("/api/health/events/medicine-check", () =>
        HttpResponse.json({
          applies: true,
          dose_day_matters: true,
          alternatives: [],
          cautions: [],
          doses: [],
          notes: [],
          pairs: [],
          rows: [],
          prescription: null,
          tick_check: null,
          tick_drug: null,
        }),
      ),
    );
    const { user, dialog } = await openForm();
    await oneAnimal(user, dialog, /SALE-1/, ET);
    await waitFor(() => expect(etChecks.length).toBeGreaterThan(0));
    expect(etChecks.at(-1)!.has("dosed_on")).toBe(false);
    const earlier = addDays(TODAY, -3);
    const dateBox = () => dialog.querySelector('input[type="date"]#date') as HTMLInputElement;
    fireEvent.change(dateBox(), { target: { value: earlier } });
    await user.click(await within(dialog).findByTestId("medicine-dose-day-today"));
    await waitFor(() => expect(etChecks.at(-1)!.get("dosed_on")).toBe(TODAY));
    expect(etChecks.at(-1)!.get("on")).toBe(earlier);
  });
});
