/**
 * dated-repeats-and-young-stock-guards, verification round 2 (the
 * independent tester): the repair's soft spacing warnings on a Telugu screen.
 *
 * - a pen review of an FMD record that lists several goats with a
 *   clostridial dose less than a week after it, and one goat with another
 *   live dose less than 4 weeks from it, reads both blocks in Telugu with the
 *   count and the tags filled in, and the confirm button stays enabled
 *   (warnings only, R38 and R40);
 * - a one-animal FMD record with a Black Quarter dose 3 days after it names
 *   the vaccine in Telugu (జబ్బవాపు), never in English;
 * - beside the one-animal check's own FMD_CLOSTRIDIAL_SPACING refusal the
 *   soft FMD lines are hidden, but the live-dose line (another pair) still
 *   shows.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut } from "@/api/generated/models";
import { enumLabel } from "@/lib/enum-labels";
import { formatDate } from "@/lib/format";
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

const ET = "Enterotoxaemia (ET)";
const BLACK_QUARTER = "Black Quarter";
const ANIMALS = [
  { id: 701, tag_number: "LOT-1", name: null, current_bucket: "MALE_KIDS" },
  { id: 702, tag_number: "LOT-2", name: null, current_bucket: "MALE_KIDS" },
  { id: 703, tag_number: "LOT-3", name: null, current_bucket: "MALE_KIDS" },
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

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  fmdNear = [];
  clostridialAfter = [];
  liveNear = [];
  spacingRefused = false;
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
      const animalId = Number(new URL(request.url).searchParams.get("animal_id"));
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
                animal_tag: "LOT-1",
                programme: "FMD",
                reason: "FMD_CLOSTRIDIAL_SPACING",
                give_from: "2028-03-09",
                give_from_estimated: false,
                stored: false,
                deferred_on: null,
                detail: { variant: "dose", on: "2028-03-02" },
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

async function openForm(language: "en" | "te") {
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

/** No English sentence of the warning and no unfilled placeholder. */
function wholeTelugu(text: string | null, english: string): void {
  expect(text).toBeTruthy();
  expect(text).not.toMatch(/\{\w+\}/);
  expect(text).not.toContain(english);
  expect(text).toMatch(/[\u0C00-\u0C7F]/);
}

describe("the repair's spacing warnings on a Telugu pen review", () => {
  it("reads both blocks in Telugu, with the count and tags, and keeps confirm enabled", async () => {
    clostridialAfter = ANIMALS.map((animal) => ({
      animal_id: animal.id,
      animal_tag: animal.tag_number,
      date: "2028-03-05",
    }));
    liveNear = [{ animal_id: 702, animal_tag: "LOT-2", date: "2028-02-20", programme: "Goat Pox" }];
    const { user, dialog } = await openForm("te");
    await chooseEventTypeTelugu(user, dialog);
    await user.type(
      within(dialog).getByLabelText(translate("te", "health.form.diseaseTargetLabel")),
      "FMD",
    );
    await user.click(
      within(dialog).getByRole("radio", { name: translate("te", "health.form.scopeBucket") }),
    );
    await pickOption(
      user,
      within(dialog).getByRole("combobox", { name: translate("te", "health.form.bucketLabel") }),
      enumLabel("bucket", "MALE_KIDS", "te"),
    );
    await user.click(
      within(dialog).getByRole("button", { name: translate("te", "health.form.reviewTargets") }),
    );
    const after = await within(dialog).findByTestId("health-clostridial-after-fmd");
    expect(after).toHaveTextContent(
      translate("te", "health.form.clostridialAfterFmdPen", {
        count: 3,
        tags: "LOT-1, LOT-2, LOT-3",
      }),
    );
    wholeTelugu(after.textContent, "less than a week after this FMD date");
    const live = within(dialog).getByTestId("health-live-dose-near");
    expect(live).toHaveTextContent(
      translate("te", "health.form.liveDoseNearPenOne", { tags: "LOT-2" }),
    );
    wholeTelugu(live.textContent, "less than 4 weeks from this date");
    expect(
      within(dialog).getByRole("button", {
        name: translate("te", "health.form.confirmForMany", { count: ANIMALS.length }),
      }),
    ).toBeEnabled();
  });
});

describe("a one-animal FMD record with a Black Quarter dose just after it", () => {
  it("names the vaccine in Telugu, never in English", async () => {
    clostridialAfter = [
      { animal_id: 701, animal_tag: "LOT-1", date: "2028-03-05", programme: BLACK_QUARTER },
    ];
    const { user, dialog } = await openForm("te");
    await chooseEventTypeTelugu(user, dialog);
    await pickOption(
      user,
      within(dialog).getByRole("button", { name: translate("te", "health.form.animalLabel") }),
      /LOT-1/,
    );
    await user.type(
      within(dialog).getByLabelText(translate("te", "health.form.diseaseTargetLabel")),
      "FMD",
    );
    const one = await within(dialog).findByTestId("health-clostridial-after-fmd-animal");
    expect(one).toHaveTextContent(
      translate("te", "health.form.clostridialAfterFmdOne", {
        programme: te["taskGen.programme.black_quarter"] as string,
        date: formatDate("2028-03-05", "te"),
      }),
    );
    expect(one.textContent).not.toContain(BLACK_QUARTER);
    wholeTelugu(one.textContent, "less than a week after this FMD dose");
  });
});

describe("the soft lines beside the one-animal check's own spacing refusal", () => {
  it("hides the FMD lines but still shows the live-dose line", async () => {
    fmdNear = [{ animal_id: 701, animal_tag: "LOT-1", date: "2028-03-02" }];
    clostridialAfter = [{ animal_id: 701, animal_tag: "LOT-1", date: "2028-03-04", programme: ET }];
    liveNear = [{ animal_id: 701, animal_tag: "LOT-1", date: "2028-02-20", programme: "PPR" }];
    spacingRefused = true;
    const { user, dialog } = await openForm("en");
    await chooseEventType(user, dialog);
    await pickOption(
      user,
      within(dialog).getByRole("button", { name: translate("en", "health.form.animalLabel") }),
      /LOT-1/,
    );
    await user.type(within(dialog).getByLabelText("Disease target"), "FMD");
    expect(await within(dialog).findByTestId("health-animal-deferral")).toBeInTheDocument();
    expect(await within(dialog).findByTestId("health-live-dose-near-animal")).toHaveTextContent(
      translate("en", "health.form.liveDoseNearOne", {
        programme: "PPR",
        date: formatDate("2028-02-20"),
      }),
    );
    await waitFor(() => {
      expect(within(dialog).queryByTestId("health-fmd-near-clostridial-animal")).toBeNull();
      expect(within(dialog).queryByTestId("health-clostridial-after-fmd-animal")).toBeNull();
    });
  });
});
