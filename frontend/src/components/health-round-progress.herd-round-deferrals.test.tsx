/**
 * herd-round-deferrals-and-spacing (F2): the herd-round panel shows the one
 * deferral rule's work and takes the crew's 'Not fit today' marks.
 *
 * - each left-out unit's line (reason, owed day), stored or judged today,
 *   with data-tone, and the round's "left out for now" count;
 * - the open-holds banner on a vaccine round;
 * - 'Not fit today' posts {task_id, animal_ids, signs, temperature_c}, its hint
 *   is 'Before you vaccinate' step 3, and it is hidden on a worm check;
 * - the exclusion picker sends exclusion_kind, offers "No dose owed" only to
 *   the owner, and is not offered on a worm check;
 * - an owed round has no Add, and a mark's Void posts its reason.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut, HealthRoundTargetOut, VaccineDeferralOut } from "@/api/generated/models";
import { formatDate } from "@/lib/format";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { refuseKeyless, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const TASK = 91;

function deferral(overrides: Partial<VaccineDeferralOut>): VaccineDeferralOut {
  return {
    animal_id: 5,
    animal_tag: "DOE-5",
    programme: "FMD",
    reason: "QUIET_PERIOD",
    give_from: "2027-01-01",
    give_from_estimated: true,
    stored: true,
    deferred_on: "2026-12-01",
    detail: { variant: "near_term", ekd: "2026-12-18" },
    ...overrides,
  };
}

function target(overrides: Partial<HealthRoundTargetOut>): HealthRoundTargetOut {
  return {
    animal_id: 5,
    animal_tag: "DOE-5",
    animal_status: "ACTIVE",
    current_bucket: "FOUNDATION",
    covered_components: [],
    earlier_dose_components: [],
    exclusion_reason: null,
    excluded_by_id: null,
    excluded_at: null,
    inclusion_reason: null,
    added_at: "2026-12-01T00:30:00Z",
    also_asked_by: [],
    deferrals: [],
    ...overrides,
  };
}

function round(overrides: Partial<HealthRoundOut> = {}): HealthRoundOut {
  return {
    task_id: TASK,
    task_status: "PENDING",
    initialized: true,
    snapshot_at: "2026-12-01T00:30:00Z",
    required_components: ["FMD"],
    total_targets: 2,
    excluded_targets: 0,
    covered_targets: 0,
    remaining_units: 1,
    available_additions: 0,
    quarantine_animals: 0,
    young_stock_animals: 0,
    young_stock_gap_components: [],
    young_stock_min_age_months: 4,
    limit: 50,
    offset: 0,
    deferred_targets: 1,
    deferred_units: 1,
    open_disease_holds: [],
    open_disease_hold_count: 0,
    targets: [
      target({ deferrals: [deferral({})] }),
      target({ animal_id: 6, animal_tag: "BUCK-6" }),
    ],
    ...overrides,
  };
}

function renderPanel(body: HealthRoundOut, { language = "en", isOwner = false } = {}) {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(http.get(`/api/health/rounds/${TASK}`, () => HttpResponse.json(body)));
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={TASK} component="" onComponentChange={vi.fn()}
        onCohortChange={vi.fn()} isOwner={isOwner} />
    </LanguageProvider>,
  );
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

/** The round's own tick for a goat (the Not-fit panel has its own). */
async function roundTick(tag: string): Promise<HTMLElement> {
  const ticks = await screen.findAllByRole("checkbox", { name: new RegExp(tag) });
  const panel = screen.queryByTestId("round-fitness");
  const own = ticks.find((tick) => !panel?.contains(tick));
  if (!own) throw new Error(`no round tick for ${tag}`);
  return own;
}

describe("the round panel's left-out goats", () => {
  it("says why a goat is left out and from when her dose is owed, and counts her", async () => {
    renderPanel(round());
    const line = await screen.findByTestId("round-target-deferral-5-FMD");
    expect(line).toHaveAttribute("data-tone", "warning");
    expect(line).toHaveAttribute("data-reason", "QUIET_PERIOD");
    expect(line).toHaveAttribute("data-stored", "true");
    expect(line).toHaveTextContent(
      `DOE-5 (FMD): Due to kid about ${formatDate("2026-12-18", "en")}: no vaccine from 2 weeks before `
        + `kidding to 2 weeks after; owed from about ${formatDate("2027-01-01", "en")}`,
    );
    expect(screen.getByTestId("round-deferred-count"))
      .toHaveTextContent("1 goat is left out of a vaccine for now (owed later)");
    expect(screen.queryByTestId("round-target-deferral-6-FMD")).not.toBeInTheDocument();
  });

  it("renders a reason judged today and a spacing one, in Telugu", async () => {
    renderPanel(
      round({
        targets: [
          target({
            deferrals: [
              deferral({
                reason: "FMD_CLOSTRIDIAL_SPACING",
                stored: false,
                give_from: "2026-12-09",
                give_from_estimated: false,
                detail: { variant: "dose", on: "2026-12-01" },
              }),
            ],
          }),
        ],
      }),
      { language: "te" },
    );
    const line = await screen.findByTestId("round-target-deferral-5-FMD");
    expect(line).toHaveAttribute("data-stored", "false");
    await waitFor(() => expect(line.textContent).toContain("7 రోజులు గాలికుంటు టీకా ఆగాలి"));
    expect(line.textContent).toContain("నుంచి బాకీ");
  });

  it("shows the farm's open disease holds on a vaccine round", async () => {
    renderPanel(round({
      open_disease_hold_count: 1,
      open_disease_holds: [{
        animal_id: 9, animal_tag: "SICK-9", current_bucket: "FOUNDATION", status: "ACTIVE",
        since: "2026-12-20", disease: "PPR",
      }],
    }));
    const banner = await screen.findByTestId("round-open-holds");
    expect(banner).toHaveAttribute("data-tone", "warning");
    expect(banner).toHaveTextContent(
      "Disease hold open on 1 goat (SICK-9): never vaccinate her, or her pen while the hold is open; "
        + "vaccinate other pens only if the AHD vet agrees",
    );
  });
});

describe("Not fit today on a round", () => {
  it("posts the ticked goats, the signs and the temperature to the round's duty", async () => {
    const posted: unknown[] = [];
    server.use(http.post("/api/health/fitness-marks", async ({ request }) => {
      posted.push(await request.json());
      return HttpResponse.json({
        marks: [], deferred: [], round: null, vet_review_task_ids: [], killed_vaccines_wait: true,
      });
    }));
    const user = userEvent.setup();
    renderPanel(round());
    await user.click(await screen.findByTestId("round-fitness-open"));
    const panel = screen.getByTestId("round-fitness");
    expect(within(panel).getByTestId("round-fitness-hint")).toHaveTextContent(en["health.vaxGuide.step3"]);
    await user.click(within(panel).getByTestId("round-fitness-goat-6"));
    await user.click(within(panel).getByTestId("round-fitness-sign-FEVER"));
    await user.type(within(panel).getByTestId("round-fitness-temperature"), "40.3");
    await user.click(within(panel).getByTestId("round-fitness-submit"));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toEqual({ task_id: TASK, animal_ids: [6], signs: ["FEVER"], temperature_c: 40.3 });
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F2
  it("shows the server's refusal in the crew's words", async () => {
    // Repair 1 re-baseline (RI13): the panel now refuses a fever with no
    // temperature itself, in the crew's words, and posts nothing; the
    // server's 422 mapping stays covered by F2-REFUSAL-MAPPING.
    const posted: unknown[] = [];
    server.use(http.post("/api/health/fitness-marks", async ({ request }) => {
      posted.push(await request.json());
      return HttpResponse.json({}, { status: 500 });
    }));
    const user = userEvent.setup();
    renderPanel(round());
    await user.click(await screen.findByTestId("round-fitness-open"));
    const panel = screen.getByTestId("round-fitness");
    await user.click(within(panel).getByTestId("round-fitness-goat-6"));
    await user.click(within(panel).getByTestId("round-fitness-sign-FEVER"));
    expect(within(panel).getByTestId("round-fitness-temperature-hint"))
      .toHaveTextContent(en["serverErrors.fitnessFeverTemperature"]);
    expect(within(panel).getByTestId("round-fitness-submit")).toBeDisabled();
    expect(posted).toEqual([]);
  });

  it("is not offered on a worm check, nor is the exclusion kind", async () => {
    const user = userEvent.setup();
    renderPanel(round({ required_components: ["Deworming"], deferred_targets: 0,
      targets: [target({}), target({ animal_id: 6, animal_tag: "BUCK-6" })] }));
    await screen.findByText("DOE-5");
    expect(screen.queryByTestId("round-fitness")).not.toBeInTheDocument();
    await user.click(await roundTick("DOE-5"));
    expect(screen.queryByTestId("round-exclusion-kind-select")).not.toBeInTheDocument();
  });
});

describe("leaving a goat out, by kind", () => {
  it("sends the kind chosen and offers 'No dose owed' to the owner only", async () => {
    const sent: unknown[] = [];
    server.use(http.post(`/api/health/rounds/${TASK}/exclusions`, async ({ request }) => {
      sent.push(await request.json());
      return HttpResponse.json(round());
    }));
    const user = userEvent.setup();
    const { unmount } = renderPanel(round());
    await user.click(await roundTick("BUCK-6"));
    const select = screen.getByTestId("round-exclusion-kind-select");
    expect(within(select).queryByRole("option", { name: en["health.round.exclusionKind.NO_DOSE_OWED"] }))
      .not.toBeInTheDocument();
    expect(screen.getByTestId("round-exclusion-sick-hint")).toHaveTextContent(en["health.round.exclusionKindSickHint"]);
    await user.selectOptions(select, "NOT_ELIGIBLE");
    await user.type(screen.getByTestId("round-reason"), "Vet: too young");
    await user.click(screen.getByTestId("round-exclude"));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ animal_ids: [6], reason: "Vet: too young", exclusion_kind: "NOT_ELIGIBLE" });
    unmount();
    renderPanel(round(), { isOwner: true });
    await userEvent.setup().click(await roundTick("BUCK-6"));
    expect(within(screen.getByTestId("round-exclusion-kind-select"))
      .getByRole("option", { name: en["health.round.exclusionKind.NO_DOSE_OWED"] })).toBeInTheDocument();
  });
});

// herd-vaccines-01-cadence verification round 1 (HV-R1-F4): choosing 'Not
// eligible' says how long the decision holds and which record a possible
// pregnancy or a wrong age needs instead; no other kind shows it.
describe("the 'Not eligible' hint", () => {
  it.each(["en", "te"] as const)("shows only while 'Not eligible' is chosen (%s)", async (language) => {
    const user = userEvent.setup();
    renderPanel(round(), { language });
    await user.click(await roundTick("BUCK-6"));
    expect(screen.queryByTestId("round-exclusion-not-eligible-hint")).not.toBeInTheDocument();
    await user.selectOptions(screen.getByTestId("round-exclusion-kind-select"), "NOT_ELIGIBLE");
    const catalog: Readonly<Partial<Record<string, string>>> = language === "en" ? en : te;
    const hint = catalog["health.round.exclusionKindNotEligibleHint"] ?? "";
    expect(hint).not.toBe("");
    expect(screen.getByTestId("round-exclusion-not-eligible-hint")).toHaveTextContent(hint);
    await user.selectOptions(screen.getByTestId("round-exclusion-kind-select"), "OTHER");
    expect(screen.queryByTestId("round-exclusion-not-eligible-hint")).not.toBeInTheDocument();
  });

  it("names the 15 December round, the pregnancy record and the birth-date correction", () => {
    const hint = en["health.round.exclusionKindNotEligibleHint"];
    expect(hint).toContain("on a farm's first PPR or goat pox round, that is the 15 December round");
    expect(hint).toContain("have her pregnancy recorded instead (from an estimated service date)");
    expect(hint).toContain("correct her birth date");
  });
});

describe("a dose a decision on another list ended (verification round 3, RI12)", () => {
  // Verification round 3 replaced repair 1's refusal (an ending kind was
  // refused while an owed list asked her, and the redirect left the other
  // list asking): the decision is taken where it is made and ends that
  // vaccine's ask on every other open list, which says why, per vaccine.
  const ended = {
    component: "Enterotoxaemia (ET)",
    task_id: 77,
    title_key: null,
    title_args: {},
    title: "Owner's ET round",
    exclusion_kind: "NO_DOSE_OWED",
    reason: "AHD camp gave ET on 10 Sep; slip lost",
    recorded_at: "2026-12-02T05:00:00Z",
  };
  const combined = () => round({
    required_components: ["Enterotoxaemia (ET)", "Tetanus (TT)"],
    deferred_targets: 0,
    deferred_units: 0,
    targets: [target({ animal_id: 6, animal_tag: "DOE-6", ended_elsewhere: [ended] })],
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F9-ENDED-ELSEWHERE
  it.each(["en", "te"] as const)("names the vaccine, the list, the kind and the reason (%s)", async (language) => {
    renderPanel(combined(), { language });
    const line = await screen.findByTestId("round-target-ended-6-Enterotoxaemia-ET-");
    const catalog: Readonly<Partial<Record<string, string>>> = language === "en" ? en : te;
    const kind = catalog["health.round.exclusionKind.NO_DOSE_OWED"] ?? "";
    const lead = (catalog["health.round.endedElsewhere"] ?? "").split("{component}")[0] ?? "";
    expect(kind).not.toBe("");
    expect(lead.trim()).not.toBe("");
    expect(line).toHaveAttribute("data-kind", "NO_DOSE_OWED");
    expect(line).toHaveTextContent(kind);
    expect(line).toHaveTextContent("Owner's ET round");
    expect(line).toHaveTextContent("AHD camp gave ET on 10 Sep; slip lost");
    expect(line.textContent).toContain(lead.trim());
    // Tetanus is still asked: only the decided vaccine has a line.
    expect(screen.queryByTestId("round-target-ended-6-Tetanus-TT-")).not.toBeInTheDocument();
  });

  it("shows nothing for a target without ended asks (an older server sends none)", async () => {
    renderPanel(round());
    await screen.findByText("BUCK-6");
    expect(screen.queryByTestId(/^round-target-ended-/)).not.toBeInTheDocument();
  });
});

describe("an owed-doses round", () => {
  it("adds nobody and says so, and hints that a left-out goat stays owed", async () => {
    const user = userEvent.setup();
    renderPanel(round({
      owed_session: { session: "2026-12-15", part: 1, festival: null },
    }));
    expect(await screen.findByTestId("round-owed-no-add")).toHaveTextContent(en["health.round.owedNoAdd"]);
    expect(screen.queryByTestId("round-add")).not.toBeInTheDocument();
    await user.click(await roundTick("BUCK-6"));
    expect(screen.getByTestId("round-owed-exclude-hint")).toHaveTextContent(en["health.round.owedExcludeHint"]);
  });

  it("voids a wrong Not-fit mark with its reason", async () => {
    // Repair 1 re-baseline (RI6): the FITNESS line is read-only; the mark is
    // voided from the Not-fit panel's open marks, where the server says the
    // viewer may (MSW returns mark 41 with can_void true).
    const voided: unknown[] = [];
    server.use(
      http.get("/api/health/fitness-marks", () => HttpResponse.json({ marks: [{
        id: 41, animal_id: 5, animal_tag: "DOE-5", task_id: TASK, marked_on: "2026-12-20",
        signs: ["ILL"], temperature_c: null, recorded_by_id: 1, recorded_at: "2026-12-20T05:00:00Z",
        can_void: true,
      }] })),
      http.post("/api/health/fitness-marks/41/void", async ({ request }) => {
        // Verification round 5: the route requires an Idempotency-Key, as
        // the server does (a keyless void is a 422 before any work).
        const keyless = refuseKeyless(request);
        if (keyless) return keyless;
        voided.push(await request.json());
        return HttpResponse.json({ id: 41, animal_id: 5, animal_tag: "DOE-5", marked_on: "2026-12-20",
          signs: ["ILL"], temperature_c: null, task_id: TASK, recorded_by_id: 1,
          recorded_at: "2026-12-20T05:00:00Z", voided_at: "2026-12-20T10:00:00Z", can_void: false });
      }),
    );
    const user = userEvent.setup();
    renderPanel(round({
      targets: [target({ deferrals: [deferral({
        reason: "FITNESS", detail: { marked_on: "2026-12-20", signs: ["ILL"], mark_id: 41 },
      })] })],
    }));
    await user.click(await screen.findByTestId("round-fitness-void-41"));
    await user.type(screen.getByTestId("round-fitness-void-reason-41"), "Wrong goat");
    await user.click(screen.getByTestId("round-fitness-void-confirm-41"));
    await waitFor(() => expect(voided).toEqual([{ reason: "Wrong goat" }]));
    expect(screen.queryByTestId("round-mark-void-41")).not.toBeInTheDocument();
    expect(te["health.fitness.voided"]).toBeTruthy();
  });
});
