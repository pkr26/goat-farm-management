/**
 * herd-vaccines-01-cadence, independent verification (round 1), HV-F04 and
 * HV-F02 on a farm's first goat pox round, in a Telugu session.
 *
 * The crew records the first goat pox round from the health form. The form
 * shows 'Before you vaccinate' with its reminder in Telugu; the template
 * picker's options carry each seeded programme's timing note in Telugu (its
 * dose, site and vial), while a note the owner edited shows as the server
 * sent it; and once goat pox is picked in the round panel, the goat pox note
 * shows under the panel, in Telugu, named by the programme's Telugu label.
 */

import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { enumLabel } from "@/lib/enum-labels";
import { farmToday } from "@/lib/format";
import { installLanguageCatalog, LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import HealthPage from "./page";

installLanguageCatalog("te", te);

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
const GOAT_POX = "Goat Pox";
const EDITED_FMD_NOTE = "Our vet's own FMD note: 1 ml deep in the neck";

const FIRST_POX: TaskOut = {
  id: 71,
  title:
    "First Goat Pox round (2027-03-15) — listed animals only (young kids get it in the kids' rounds); next: 15 December",
  title_key: "goat_pox_first_round",
  title_args: { session: "2027-03-15", due_date: "2027-03-15", components: [GOAT_POX] },
  due_date: farmToday(),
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
  created_at: "2027-03-15T00:00:00Z",
  created_by_id: null,
  action_url: null,
};

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  server.use(
    http.get("/api/health/events", () =>
      HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/schedule-templates", () => HttpResponse.json({
      templates: [
        { id: 1, name: "FMD", timing_note: EDITED_FMD_NOTE, event_type: "VACCINE",
          next_due_short_gap_days: 18, booster_round: true },
        { id: 2, name: "PPR", timing_note: en["health.programmeNote.ppr"], event_type: "VACCINE",
          next_due_short_gap_days: 14, booster_round: false },
        { id: 4, name: ET, timing_note: en["health.programmeNote.enterotoxaemia_et"],
          event_type: "VACCINE", next_due_short_gap_days: 18, booster_round: true },
        { id: 5, name: GOAT_POX, timing_note: en["health.programmeNote.goat_pox"],
          event_type: "VACCINE", next_due_short_gap_days: 14, booster_round: false },
        { id: 3, name: "Deworming", timing_note: en["health.programmeNote.deworming"],
          event_type: "DEWORMING", next_due_short_gap_days: 14, booster_round: false },
      ],
    })),
    http.get("/api/health/rounds/:taskId", ({ params }) => HttpResponse.json({
      task_id: Number(params.taskId), task_status: "PENDING", initialized: true,
      snapshot_at: "2027-03-15T00:30:00Z", required_components: [GOAT_POX],
      total_targets: 2, excluded_targets: 0, covered_targets: 0,
      remaining_units: 2, available_additions: 0, limit: 50, offset: 0, targets: [],
    })),
    http.get("/api/tasks", () => HttpResponse.json({
      today: [FIRST_POX], overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", () => HttpResponse.json(FIRST_POX)),
  );
});

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

async function openFirstPoxRound(user: User) {
  await screen.findByText(translate("te", "health.log.title"));
  await user.click(await screen.findByRole("button", { name: translate("te", "health.addEvent") }));
  const dialog = await screen.findByRole("dialog");
  await user.click(within(dialog).getByRole("radio", { name: translate("te", "health.form.scopeBucket") }));
  await pickOption(user, within(dialog).getByRole("combobox", { name: translate("te", "health.form.bucketLabel") }),
    enumLabel("bucket", "FOUNDATION", "te"));
  await pickOption(user, within(dialog).getByLabelText(new RegExp(translate("te", "health.form.linkedDutyLabel"))),
    /First Goat Pox round|మొదటి మేకల మశూచి/);
  return dialog;
}

describe("a farm's first goat pox round recorded in Telugu (herd-vaccines-01-cadence, independent)", () => {
  it("shows the Telugu reminder, Telugu notes in the template picker, and the goat pox note under the panel", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    const dialog = await openFirstPoxRound(user);

    // 'Before you vaccinate', closed, still shows its reminder in Telugu.
    const reminder = within(dialog).getByTestId("vaccination-guide-reminder");
    expect(reminder).toBeVisible();
    expect(reminder).toHaveTextContent(te["health.vaxGuide.reminder"]!);
    expect(within(dialog).getByTestId("vaccination-guide")).not.toHaveAttribute("open");

    // The round panel offers goat pox alone; picking it shows its note.
    const component = await within(dialog).findByRole("combobox", {
      name: translate("te", "health.round.component"),
    });
    const offered = within(component).getAllByRole("option").map((option) => option.getAttribute("value"));
    expect(offered.filter((value) => value)).toEqual([GOAT_POX]);
    expect(within(dialog).queryByTestId("health-round-programme-note")).not.toBeInTheDocument();
    fireEvent.change(component, { target: { value: GOAT_POX } });
    const note = await within(dialog).findByTestId("health-round-programme-note");
    expect(note).toHaveTextContent(
      translate("te", "health.round.programmeNote", {
        programme: translate("te", "taskGen.programme.goat_pox"),
        note: te["health.programmeNote.goat_pox"]!,
      }),
    );
    expect(note.textContent ?? "").not.toMatch(/new needle|Live vaccine/);

    // The template picker's options: the seeded notes in Telugu, the edited
    // FMD note as the server sent it, no drench.
    await user.click(within(dialog).getByText(translate("te", "health.form.advancedTitle")));
    await user.click(within(dialog).getByLabelText(translate("te", "health.form.templateLabel")));
    // The template picker's own list (the round panel's component select has
    // options of its own).
    const listbox = await screen.findByRole("listbox");
    const options = within(listbox).getAllByRole("option").map((option) => option.textContent ?? "");
    expect(options).toContain(`${GOAT_POX} — ${te["health.programmeNote.goat_pox"]}`);
    expect(options).toContain(`PPR — ${te["health.programmeNote.ppr"]}`);
    expect(options).toContain(`${ET} — ${te["health.programmeNote.enterotoxaemia_et"]}`);
    expect(options).toContain(`FMD — ${EDITED_FMD_NOTE}`);
    expect(options.some((text) => text.startsWith("Deworming"))).toBe(false);
    for (const text of options.filter((option) => !option.startsWith("FMD"))) {
      expect(text).not.toContain("a new needle for every goat");
    }
  });
});
