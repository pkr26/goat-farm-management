/**
 * herd-vaccines-01-cadence (HV-F02, HV-F04, HV-F06): a vaccine round's record.
 *
 * On a farm's first PPR round, the 15 December rounds and the 1 May ET round
 * the health form shows 'Before you vaccinate' with its reminder ("A new needle
 * for every goat; watch the goats for 1 hour after the last injection."), the
 * round panel offers only the round's one component (the May round: ET, never
 * HS), and once it is picked the vaccine's timing note shows under the panel
 * in the worker's language: the May round's ET note gives the dose and the
 * vial ("2 ml under the skin of the neck, from the ET + TT vial"). The
 * template picker's option labels carry the same notes.
 */

import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import { enumLabel } from "@/lib/enum-labels";
import { farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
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

function roundTask(id: number, title_key: string, title: string, args: Record<string, unknown>): TaskOut {
  return {
    id, title, title_key, title_args: args, due_date: farmToday(),
    status: "PENDING", category: "VACCINE", auto_generated: true, animal_id: null,
    purchase_batch_id: null, breeding_record_id: null, assigned_role_id: null,
    assigned_user_id: null, recur_days: null, recurring_series_id: null, completed_by_id: null,
    completed_at: null, verified_by_id: null, verified_at: null, verification_note: null,
    skipped_by_id: null, skipped_at: null, skip_reason: null, rejected_by_id: null,
    rejected_at: null, created_at: "2027-01-01T00:00:00Z", created_by_id: null, action_url: null,
  };
}

const FIRST = roundTask(
  51,
  "ppr_first_round",
  "First PPR round (2027-03-15) — listed animals only (young kids get it in the kids' rounds); next: 15 December",
  { session: "2027-03-15", due_date: "2027-03-15", components: ["PPR"] },
);
const MAY = roundTask(
  52,
  "et_hs_premonsoon_round",
  "ET pre-monsoon round (2027) — listed animals only (young kids get it in the kids' rounds); finish by 31 May",
  { month: "May", year: 2027, due_date: "2027-05-01", components: [ET] },
);
const COMPONENTS: Record<number, string[]> = { 51: ["PPR"], 52: [ET] };

beforeEach(() => {
  window.history.replaceState({}, "", "/health");
  server.use(
    http.get("/api/health/events", () =>
      HttpResponse.json({ events: [], total: 0, limit: 50, offset: 0 })),
    http.get("/api/health/schedule-templates", () => HttpResponse.json({
      templates: [
        { id: 1, name: "FMD", timing_note: en["health.programmeNote.fmd"], event_type: "VACCINE",
          next_due_short_gap_days: 18, booster_round: true },
        { id: 2, name: "PPR", timing_note: en["health.programmeNote.ppr"], event_type: "VACCINE",
          next_due_short_gap_days: 14, booster_round: false },
        { id: 4, name: ET, timing_note: en["health.programmeNote.enterotoxaemia_et"],
          event_type: "VACCINE", next_due_short_gap_days: 18, booster_round: true },
        { id: 3, name: "Deworming", timing_note: en["health.programmeNote.deworming"],
          event_type: "DEWORMING", next_due_short_gap_days: 14, booster_round: false },
      ],
    })),
    http.get("/api/health/rounds/:taskId", ({ params }) => {
      const taskId = Number(params.taskId);
      return HttpResponse.json({
        task_id: taskId, task_status: "PENDING", initialized: true,
        snapshot_at: "2027-03-15T00:30:00Z", required_components: COMPONENTS[taskId] ?? [],
        total_targets: 2, excluded_targets: 0, covered_targets: 0,
        remaining_units: 2, available_additions: 0, limit: 50, offset: 0, targets: [],
      });
    }),
    http.get("/api/tasks", () => HttpResponse.json({
      today: [FIRST, MAY], overdue: [], upcoming: [], awaiting: [], completed: [],
      completed_total: 0, completed_limit: 50, completed_offset: 0,
    })),
    http.get("/api/tasks/:taskId", ({ params }) =>
      HttpResponse.json(Number(params.taskId) === 52 ? MAY : FIRST)),
  );
});

afterEach(() => {
  window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

async function openRound(user: User, language: "en" | "te", duty: RegExp) {
  await screen.findByText(translate(language, "health.log.title"));
  await user.click(await screen.findByRole("button", { name: translate(language, "health.addEvent") }));
  const dialog = await screen.findByRole("dialog");
  await user.click(within(dialog).getByRole("radio", { name: translate(language, "health.form.scopeBucket") }));
  await pickOption(user, within(dialog).getByRole("combobox", { name: translate(language, "health.form.bucketLabel") }),
    enumLabel("bucket", "FOUNDATION", language));
  await pickOption(user, within(dialog).getByLabelText(new RegExp(translate(language, "health.form.linkedDutyLabel"))),
    duty);
  return dialog;
}

describe("a vaccine round's record (herd-vaccines-01-cadence)", () => {
  it("shows the guide's reminder and, once PPR is picked, the PPR note under the round panel", async () => {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    const dialog = await openRound(user, "en", /First PPR round/);
    const component = await within(dialog).findByRole("combobox", { name: "Component being recorded" });
    expect(within(component).getAllByRole("option").map((option) => option.textContent)).toEqual([
      translate("en", "health.round.pickComponent"),
      "PPR",
    ]);
    expect(within(dialog).getByTestId("vaccination-guide-reminder")).toBeVisible();
    expect(within(dialog).getByTestId("vaccination-guide-reminder")).toHaveTextContent(
      "A new needle for every goat; watch the goats for 1 hour after the last injection.",
    );
    expect(within(dialog).queryByTestId("health-round-programme-note")).not.toBeInTheDocument();
    fireEvent.change(component, { target: { value: "PPR" } });
    const note = await within(dialog).findByTestId("health-round-programme-note");
    expect(note).toHaveTextContent(`How to give PPR: ${en["health.programmeNote.ppr"]}`);
  });

  it("offers only ET on the May round, never HS, and its note gives the dose and the vial", async () => {
    const user = userEvent.setup();
    renderWithProviders(<HealthPage />);
    const dialog = await openRound(user, "en", /ET pre-monsoon round/);
    const component = await within(dialog).findByRole("combobox", { name: "Component being recorded" });
    const options = within(component).getAllByRole("option").map((option) => option.textContent ?? "");
    expect(options.slice(1)).toEqual([translate("en", "taskGen.programme.et")]);
    expect(options.join(" ")).not.toMatch(/HS|Haemorrhagic/);
    fireEvent.change(component, { target: { value: ET } });
    const note = await within(dialog).findByTestId("health-round-programme-note");
    expect(note).toHaveTextContent("2 ml under the skin of the neck, from the ET + TT vial");
  });

  it("shows the note and the reminder in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <HealthPage />
      </LanguageProvider>,
    );
    const dialog = await openRound(user, "te", /First PPR round|మొదటి PPR/);
    expect(within(dialog).getByTestId("vaccination-guide-reminder")).toHaveTextContent(
      te["health.vaxGuide.reminder"]!,
    );
    fireEvent.change(await within(dialog).findByRole("combobox", { name: translate("te", "health.round.component") }),
      { target: { value: "PPR" } });
    const note = await within(dialog).findByTestId("health-round-programme-note");
    expect(note).toHaveTextContent(te["health.programmeNote.ppr"]!);
    expect(note.textContent).not.toContain("a new needle");
  });
});
