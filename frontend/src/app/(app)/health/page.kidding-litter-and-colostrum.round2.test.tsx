/**
 * kidding-litter-and-colostrum, the repair after verification round 1
 * (R2-FE-04): the server dates a kid's early ET booster on every path, not
 * only through its duty (register Q6). So the health form's hint, "leave the
 * next due date empty", shows wherever the server dates it:
 *
 * - a vaccine record of one animal that has a pending early-ET duty, with no
 *   duty linked (the vet's own entry from the health page);
 * - a pen review that lists such a kid;
 * - the kid's duty linked (as before).
 *
 * It hides for the dam, for a deworming record, for a pen not yet reviewed
 * and for a pen review without such a kid. The unlinked save sends no
 * next-due date and no duty.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { HealthBulkTargetPreviewOut, TaskOut } from "@/api/generated/models";
import { farmToday } from "@/lib/format";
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
const HINT = "health-kid-early-et-next-due-hint";

const kidEarlyEt: TaskOut = {
  id: 901,
  title:
    "Early ET for a kid without colostral protection: TT-2 (G-1's litter), 7 days old — 2 ml under the skin; booster dated 28 days later",
  title_key: "kid_early_et",
  title_args: { tag: "TT-2", dam_tag: "G-1", due_date: TODAY },
  due_date: TODAY,
  status: "PENDING",
  category: "VACCINE",
  auto_generated: true,
  animal_id: 301,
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
  created_at: "2027-01-01T00:00:00Z",
  created_by_id: null,
  action_url: "/health/new?task_id=901&animal_id=301",
};

const ANIMALS = [
  { id: 300, tag_number: "G-1", name: null, current_bucket: "RECOVERY" },
  { id: 301, tag_number: "TT-2", name: null, current_bucket: "RECOVERY" },
  { id: 302, tag_number: "F-3", name: null, current_bucket: "FEMALE_KIDS" },
];
const PENS: Record<string, number[]> = { RECOVERY: [300, 301], FEMALE_KIDS: [302] };

let posted: Record<string, unknown>[];

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  posted = [];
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
        today: [kidEarlyEt],
        overdue: [],
        upcoming: [],
        awaiting: [],
        completed: [],
        completed_total: 0,
        completed_limit: 50,
        completed_offset: 0,
      }),
    ),
    http.get("/api/health/events/et-repeat-check", () =>
      HttpResponse.json({ gives_et: true, recent_et_doses: [] }),
    ),
    http.post("/api/health/events/preview", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      const bucket = String(body.bucket);
      const ids = PENS[bucket] ?? [];
      const preview: HealthBulkTargetPreviewOut = {
        scope: "bucket",
        bucket: bucket as HealthBulkTargetPreviewOut["bucket"],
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
      };
      return HttpResponse.json(preview);
    }),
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

function animalPicker(dialog: HTMLElement, language: "en" | "te" = "en") {
  return within(dialog).getByRole("button", {
    name: translate(language, "health.form.animalLabel"),
  });
}

function expectHint(dialog: HTMLElement) {
  const hint = within(dialog).getByTestId(HINT);
  const nextDue = within(dialog).getByLabelText("Next due date");
  expect((nextDue.getAttribute("aria-describedby") ?? "").split(" ")).toContain(hint.id);
  return hint;
}

describe("the early-ET hint without a linked duty", () => {
  it("follows the chosen animal, the type, the scope and the pen review", async () => {
    const { user, dialog } = await openForm();
    await chooseEventType(user, dialog);
    expect(within(dialog).queryByTestId(HINT)).toBeNull();

    // 1. The kid with a pending early-ET duty.
    await pickOption(user, animalPicker(dialog), /TT-2/);
    await waitFor(() => expect(within(dialog).getByTestId(HINT)).toBeInTheDocument());
    expect(expectHint(dialog)).toHaveTextContent(
      translate("en", "health.form.kidEarlyEtNextDueHint"),
    );

    // 2. Its dam: no early-ET duty.
    await pickOption(user, animalPicker(dialog), /G-1/);
    await waitFor(() => expect(within(dialog).queryByTestId(HINT)).toBeNull());

    // 3. The kid again, but a deworming record.
    await pickOption(user, animalPicker(dialog), /TT-2/);
    await waitFor(() => expect(within(dialog).getByTestId(HINT)).toBeInTheDocument());
    await chooseEventType(user, dialog, "Deworming");
    await waitFor(() => expect(within(dialog).queryByTestId(HINT)).toBeNull());
    await chooseEventType(user, dialog);

    // 4. A whole pen, before any review.
    await user.click(within(dialog).getByRole("radio", { name: "Whole bucket" }));
    await pickOption(user, within(dialog).getByRole("combobox", { name: "Bucket *" }), "Recovery");
    expect(within(dialog).queryByTestId(HINT)).toBeNull();

    // 5. The pen review lists the kid.
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await waitFor(() => expect(within(dialog).getByTestId(HINT)).toBeInTheDocument());
    expectHint(dialog);

    // 6. A pen review without it.
    await pickOption(
      user,
      within(dialog).getByRole("combobox", { name: "Bucket *" }),
      "Female kids",
    );
    await user.click(within(dialog).getByRole("button", { name: "Review target animals" }));
    await waitFor(() =>
      expect(within(dialog).getByRole("list", { name: "Reviewed target animals" })).toHaveTextContent(
        "F-3",
      ),
    );
    expect(within(dialog).queryByTestId(HINT)).toBeNull();

    // 7. The kid's own duty linked (as before).
    await user.click(within(dialog).getByRole("radio", { name: "Single animal" }));
    await pickOption(user, within(dialog).getByLabelText("Linked duty"), /TT-2/);
    await waitFor(() => expect(within(dialog).getByTestId(HINT)).toBeInTheDocument());
    expectHint(dialog);
  });

  it("saves the unlinked kid's dose with no next-due date and no duty", async () => {
    const { user, dialog } = await openForm();
    await chooseEventType(user, dialog);
    await pickOption(user, animalPicker(dialog), /TT-2/);
    await waitFor(() => expect(within(dialog).getByTestId(HINT)).toBeInTheDocument());
    await user.type(
      within(dialog).getByLabelText("Disease target"),
      "Enterotoxaemia (ET) + Tetanus (TT)",
    );
    await user.click(within(dialog).getByRole("button", { name: "Save event" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      scope: "animal",
      animal_id: 301,
      type: "VACCINE",
      next_due_date: null,
    });
    expect(posted[0].task_id ?? null).toBeNull();
  });

  it("reads the hint in Telugu", async () => {
    const { user, dialog } = await openForm("te");
    await chooseEventTypeTelugu(user, dialog);
    await pickOption(user, animalPicker(dialog, "te"), /TT-2/);
    const hint = await within(dialog).findByTestId(HINT);
    expect(hint).toHaveTextContent(te["health.form.kidEarlyEtNextDueHint"] as string);
  });
});
