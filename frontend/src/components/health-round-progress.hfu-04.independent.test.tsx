/**
 * hfu-04 independent verification of the round panel.
 *
 * Aims at what the implementer's tests do not pin:
 * - the confirmation box is judged per pick: switching animals, clearing the
 *   pick, and a finished addition never carry a tick over to the next batch
 *   animal;
 * - the box never leaks into an exclusion, and a half-prepared addition
 *   awaiting the box does not let Enter commit the exclusion instead (before
 *   hfu-04 Enter did nothing while both an addition and an exclusion were
 *   being prepared);
 * - an older server (no in_batch_quarantine, no also_asked_by) still warns
 *   and still renders;
 * - a round title the catalog does not know falls back to the server's
 *   English title, several asks render one line each;
 * - the future-due start refusal reads as "not due yet" in en and te;
 * - the gap note never shows a raw placeholder or an English vaccine name in
 *   Telugu.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut, RoundAskOut } from "@/api/generated/models";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { QUARANTINE_ROUND_ADDITION_DETAIL } from "@/lib/server-error-phrases";
import { resolveTaskTitle } from "@/lib/task-title";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const ET = "Enterotoxaemia (ET)";
const HS = "Haemorrhagic Septicaemia (HS)";

const target = {
  animal_id: 5,
  animal_tag: "KID-MAY",
  animal_status: "ACTIVE",
  current_bucket: "MALE_KIDS",
  covered_components: [],
  earlier_dose_components: [],
  exclusion_reason: null,
  excluded_by_id: null,
  excluded_at: null,
  inclusion_reason: null,
  added_at: "2025-09-01T00:30:00Z",
  also_asked_by: [] as RoundAskOut[],
};

const round: HealthRoundOut = {
  task_id: 91,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2025-09-01T00:30:00Z",
  required_components: ["PPR"],
  total_targets: 2,
  excluded_targets: 0,
  covered_targets: 0,
  remaining_units: 2,
  available_additions: 0,
  quarantine_animals: 0,
  quarantine_joins_on_release: true,
  young_stock_animals: 0,
  young_stock_gap_components: [],
  young_stock_min_age_months: 3,
  limit: 50,
  offset: 0,
  targets: [
    { ...target },
    { ...target, animal_id: 6, animal_tag: "ADULT", current_bucket: "FOUNDATION" },
  ],
};

const animals = [
  { id: 31, tag_number: "NEW-31", name: null, current_bucket: "FOUNDATION", movement_restricted: false,
    restriction_version: 0, in_batch_quarantine: false },
  { id: 32, tag_number: "B7-0002", name: null, current_bucket: "QUARANTINE", movement_restricted: false,
    restriction_version: 0, in_batch_quarantine: true },
  { id: 34, tag_number: "B7-0003", name: null, current_bucket: "QUARANTINE", movement_restricted: false,
    restriction_version: 0, in_batch_quarantine: true },
];

type User = ReturnType<typeof userEvent.setup>;

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}

interface Calls {
  additions: Record<string, unknown>[];
  exclusions: Record<string, unknown>[];
}

function serve(
  body: HealthRoundOut,
  options: {
    pickerAnimals?: Record<string, unknown>[];
    onAdd?: (payload: Record<string, unknown>) => Response | undefined;
  } = {},
): Calls {
  const calls: Calls = { additions: [], exclusions: [] };
  const listed = options.pickerAnimals ?? animals;
  server.use(
    http.get("/api/health/rounds/91", () => HttpResponse.json(body)),
    http.get("/api/health/animals", () =>
      HttpResponse.json({ animals: listed, total: listed.length, limit: 50, offset: 0 })),
    http.post("/api/health/rounds/91/targets", async ({ request }) => {
      const payload = (await request.json()) as Record<string, unknown>;
      calls.additions.push(payload);
      return options.onAdd?.(payload) ?? HttpResponse.json(body);
    }),
    http.post("/api/health/rounds/91/exclusions", async ({ request }) => {
      calls.exclusions.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(body);
    }),
  );
  return calls;
}

function renderPanel(language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={91} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
}

async function pick(user: User, option: RegExp, label = "Animal to add") {
  await user.click(screen.getByRole("button", { name: label }));
  await user.click(await screen.findByRole("option", { name: option }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
}

const BOX = "The vet ordered this dose during quarantine";
const ADD = "Add an animal to this round";
const REASON = "Reason for cohort change";

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("the confirmation box is judged per pick (hfu-04 independent)", () => {
  it("never carries a tick from one batch animal over to the next pick", async () => {
    const calls = serve(round);
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText("KID-MAY");
    await user.type(screen.getByRole("textbox", { name: REASON }), "Vet ordered");
    await pick(user, /B7-0002/);
    await user.click(screen.getByRole("checkbox", { name: BOX }));
    expect(screen.getByRole("button", { name: ADD })).toBeEnabled();

    // A herd animal: no box, Add works without it.
    await pick(user, /NEW-31/);
    expect(screen.queryByTestId("round-quarantine-add")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: ADD })).toBeEnabled();

    // Back to a batch animal: the box is unticked again and Add waits for it.
    await pick(user, /B7-0003/);
    expect(screen.getByRole("checkbox", { name: BOX })).not.toBeChecked();
    expect(screen.getByRole("button", { name: ADD })).toBeDisabled();
    expect(screen.getByTestId("round-quarantine-add-warning")).toHaveTextContent(/^B7-0003 is in purchase-batch quarantine/);

    // Clearing the pick removes the warning; nothing was sent.
    await pick(user, /— none —/);
    expect(screen.queryByTestId("round-quarantine-add")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: ADD })).toBeDisabled();
    expect(calls.additions).toEqual([]);
  });

  it("asks again for the next batch animal after an acknowledged addition", async () => {
    const calls = serve(round);
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText("KID-MAY");
    await pick(user, /B7-0002/);
    await user.click(screen.getByRole("checkbox", { name: BOX }));
    await user.type(screen.getByRole("textbox", { name: REASON }), "Village outbreak");
    await user.click(screen.getByRole("button", { name: ADD }));
    await waitFor(() => expect(calls.additions).toHaveLength(1));
    await waitFor(() => expect(screen.queryByTestId("round-quarantine-add")).not.toBeInTheDocument());
    expect(screen.getByRole("textbox", { name: REASON })).toHaveValue("");

    await pick(user, /B7-0003/);
    expect(screen.getByRole("checkbox", { name: BOX })).not.toBeChecked();
    await user.type(screen.getByRole("textbox", { name: REASON }), "Second one");
    expect(screen.getByRole("button", { name: ADD })).toBeDisabled();
    await user.type(screen.getByRole("textbox", { name: REASON }), "{Enter}");
    expect(calls.additions).toHaveLength(1);
  });

  it("warns on an older server's QUARANTINE option that does not say whether it has a batch", async () => {
    const legacy = animals.map((animal) => {
      const { in_batch_quarantine: _flag, ...rest } = animal;
      void _flag;
      return rest;
    });
    serve(round, { pickerAnimals: legacy });
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText("KID-MAY");
    await pick(user, /B7-0002/);
    expect(screen.getByTestId("round-quarantine-add-warning")).toHaveTextContent("B7-0002 is in purchase-batch quarantine");
    await pick(user, /NEW-31/);
    expect(screen.queryByTestId("round-quarantine-add")).not.toBeInTheDocument();
  });
});

describe("the box and exclusions (hfu-04 independent)", () => {
  it("never sends quarantine_acknowledged with an exclusion", async () => {
    const calls = serve(round);
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText("KID-MAY");
    await pick(user, /B7-0002/);
    await user.click(screen.getByRole("checkbox", { name: BOX }));
    await user.click(screen.getByRole("checkbox", { name: "Select ADULT for exclusion" }));
    await user.type(screen.getByRole("textbox", { name: REASON }), "Lame, vaccinate later");
    await user.click(screen.getByRole("button", { name: "Exclude selected targets" }));
    await waitFor(() => expect(calls.exclusions).toEqual([
      { animal_ids: [6], reason: "Lame, vaccinate later" },
    ]));
    expect(calls.additions).toEqual([]);
  });

  it("Enter does not exclude while an addition waits for the vet's box (it did nothing before hfu-04)", async () => {
    const calls = serve(round);
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText("KID-MAY");
    await pick(user, /B7-0002/);
    await user.click(screen.getByRole("checkbox", { name: "Select ADULT for exclusion" }));
    await user.type(screen.getByRole("textbox", { name: REASON }), "Vet ordered Goat Pox now{Enter}");
    // Give a stray request time to arrive.
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(calls.exclusions).toEqual([]);
    expect(calls.additions).toEqual([]);
  });

  it("Enter does not exclude after the server's quarantine refusal either", async () => {
    const calls = serve(round, {
      onAdd: (payload) => payload.quarantine_acknowledged === true ? undefined : HttpResponse.json(
        { detail: QUARANTINE_ROUND_ADDITION_DETAIL, code: "LIFECYCLE_CONFLICT" }, { status: 409 }),
    });
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText("KID-MAY");
    await pick(user, /NEW-31/);
    await user.type(screen.getByRole("textbox", { name: REASON }), "Vet ordered");
    await user.click(screen.getByRole("button", { name: ADD }));
    await screen.findByTestId("round-quarantine-add");
    await user.click(screen.getByRole("checkbox", { name: "Select ADULT for exclusion" }));
    await user.type(screen.getByRole("textbox", { name: REASON }), "{Enter}");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(calls.exclusions).toEqual([]);
    expect(calls.additions).toHaveLength(1);
  });
});

describe("markers on target rows (hfu-04 independent)", () => {
  it("falls back to the server's title for a round the catalog does not know, one line per ask", async () => {
    const unknown: RoundAskOut = {
      task_id: 70, title_key: null, title_args: {}, title: "Vet camp PPR round (hand-made)", component: "PPR",
    };
    const herd: RoundAskOut = {
      task_id: 71, title_key: "ppr_vaccination_round", title_args: { year: 2025 },
      title: "PPR annual vaccination round (2025)", component: "PPR",
    };
    serve({ ...round, targets: [{ ...target, also_asked_by: [unknown, herd] }] });
    renderPanel();
    const marker = await screen.findByTestId("round-target-also-asked-5");
    const lines = within(marker).getAllByText(/^Also on/);
    expect(lines.map((line) => line.textContent)).toEqual([
      "Also on “Vet camp PPR round (hand-made)” for PPR: give it once, record it in either round.",
      `Also on “${resolveTaskTitle(herd, "en")}” for PPR: give it once, record it in either round.`,
    ]);
  });

  it("renders an older server's rows (no also_asked_by) without a marker", async () => {
    const legacyTarget: Record<string, unknown> = { ...target };
    delete legacyTarget.also_asked_by;
    serve({ ...round, targets: [legacyTarget as unknown as HealthRoundOut["targets"][number]] });
    renderPanel();
    await screen.findByText("KID-MAY");
    expect(screen.queryByTestId("round-target-also-asked-5")).not.toBeInTheDocument();
  });

  it("names the component in Telugu, never the template name", async () => {
    const etAsk: RoundAskOut = {
      task_id: 72, title_key: null, title_args: {}, title: "Kids' ET round", component: ET,
    };
    serve({ ...round, required_components: [ET, HS], targets: [{ ...target, also_asked_by: [etAsk] }] });
    renderPanel("te");
    const marker = await screen.findByTestId("round-target-also-asked-5");
    await waitFor(() => expect(marker).toHaveTextContent(te["taskGen.programme.et"] ?? "--"));
    expect(marker.textContent).not.toContain(ET);
    expect(marker.textContent).not.toContain("Also on");
  });
});

describe("the start refusal and the notes (hfu-04 independent)", () => {
  const unstarted: HealthRoundOut = {
    ...round, initialized: false, snapshot_at: null, total_targets: 0, targets: [], available_additions: 3,
  };

  it("reads a future-due start refusal as 'not due yet' in English and Telugu", async () => {
    server.use(http.post("/api/health/rounds/91/start", () => HttpResponse.json(
      { detail: "This linked health duty is not due yet", code: "LIFECYCLE_CONFLICT" }, { status: 409 })));
    serve(unstarted);
    const user = userEvent.setup();
    const { unmount } = renderPanel();
    await user.click(await screen.findByRole("button", { name: "Start herd round" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(en["serverErrors.notDueYet"]);
    unmount();
    server.use(http.post("/api/health/rounds/91/start", () => HttpResponse.json(
      { detail: "This linked health duty is not due yet", code: "LIFECYCLE_CONFLICT" }, { status: 409 })));
    renderPanel("te");
    await user.click(await screen.findByRole("button", { name: te["health.round.start"] ?? "--" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(te["serverErrors.notDueYet"] ?? "--");
  });

  it("never shows a raw placeholder when the gap arrives without an age", async () => {
    serve({ ...round, required_components: [ET, HS], young_stock_animals: 2,
      young_stock_gap_components: [HS], young_stock_min_age_months: null });
    renderPanel();
    const note = await screen.findByTestId("round-young-stock-note");
    expect(note.textContent).not.toMatch(/\{[a-z]+\}/);
  });

  it("the Telugu gap note carries only Telugu vaccine names and both numbers", async () => {
    serve({ ...round, required_components: [ET, HS], young_stock_animals: 7,
      young_stock_gap_components: [HS], young_stock_min_age_months: 4 });
    renderPanel("te");
    const note = await screen.findByTestId("round-young-stock-note");
    await waitFor(() => expect(note).toHaveAttribute("data-note", "gap"));
    await waitFor(() => expect(note.textContent).toContain(te["taskGen.programme.hs"] ?? "--"));
    expect(note.textContent).toContain(te["taskGen.programme.et"] ?? "--");
    expect(note.textContent).not.toContain(ET);
    expect(note.textContent).not.toContain(HS);
    expect(note.textContent).toContain("7");
    expect(note.textContent).toContain("4");
    expect(note.textContent).not.toMatch(/\{[a-z]+\}/);
  });

  it("the English gap note names the course and the gap", async () => {
    serve({ ...round, required_components: [ET, HS], young_stock_animals: 7,
      young_stock_gap_components: [HS], young_stock_min_age_months: 4 });
    renderPanel();
    const note = await screen.findByTestId("round-young-stock-note");
    expect(note).toHaveTextContent(fill(en["health.round.youngStockNoteGap"], {
      count: 7, age: 4, course: ET, gap: HS,
    }));
  });
});

// --- Verification round 2 ---------------------------------------------------
// The box belongs to the batch-quarantine refusal only: any other refusal, a
// withdrawn pick or a finished request must not leave it standing or carry it
// to the next animal, and it cannot be toggled while the addition is in flight.

describe("the vet's box after a refusal (hfu-04 independent, round 2)", () => {
  const refuseUnlessAcknowledged = (payload: Record<string, unknown>) =>
    payload.quarantine_acknowledged === true ? undefined : HttpResponse.json(
      { detail: QUARANTINE_ROUND_ADDITION_DETAIL, code: "LIFECYCLE_CONFLICT" }, { status: 409 });

  it("adds with the vet's order on Enter once the box is ticked after the server's refusal", async () => {
    const calls = serve(round, { onAdd: refuseUnlessAcknowledged });
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText("KID-MAY");
    await pick(user, /NEW-31/);
    await user.type(screen.getByRole("textbox", { name: REASON }), "Vet ordered CCPP{Enter}");
    await screen.findByTestId("round-quarantine-add");
    expect(calls.additions).toEqual([{ animal_ids: [31], reason: "Vet ordered CCPP" }]);
    // Enter again without the box: nothing more is sent.
    await user.type(screen.getByRole("textbox", { name: REASON }), "{Enter}");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(calls.additions).toHaveLength(1);
    await user.click(screen.getByRole("checkbox", { name: BOX }));
    await user.type(screen.getByRole("textbox", { name: REASON }), "{Enter}");
    await waitFor(() => expect(calls.additions).toHaveLength(2));
    expect(calls.additions[1]).toEqual({
      animal_ids: [31], reason: "Vet ordered CCPP", quarantine_acknowledged: true,
    });
    expect(calls.exclusions).toEqual([]);
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    expect(screen.queryByTestId("round-quarantine-add")).not.toBeInTheDocument();
  });

  it("never offers the box for any other refusal of the addition", async () => {
    const calls = serve(round, {
      onAdd: () => HttpResponse.json(
        { detail: "Animal is already a round target", code: "STALE_STATE" }, { status: 409 }),
    });
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText("KID-MAY");
    await pick(user, /NEW-31/);
    await user.type(screen.getByRole("textbox", { name: REASON }), "Bought at Armoor shandy");
    await user.click(screen.getByRole("button", { name: ADD }));
    await screen.findByRole("alert");
    expect(calls.additions).toHaveLength(1);
    expect(screen.queryByTestId("round-quarantine-add")).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: BOX })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: ADD })).toBeEnabled();
  });

  it("drops the refusal with the pick: the next herd animal is added without the box or the flag", async () => {
    const calls = serve(round, {
      onAdd: (payload) => (payload.animal_ids as number[])[0] === 31
        ? refuseUnlessAcknowledged(payload) : undefined,
    });
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText("KID-MAY");
    await pick(user, /NEW-31/);
    await user.type(screen.getByRole("textbox", { name: REASON }), "Vet ordered");
    await user.click(screen.getByRole("button", { name: ADD }));
    await screen.findByTestId("round-quarantine-add");
    await user.click(screen.getByRole("checkbox", { name: BOX }));

    await pick(user, /— none —/);
    expect(screen.queryByTestId("round-quarantine-add")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: ADD })).toBeDisabled();

    server.use(http.get("/api/health/animals", () => HttpResponse.json({
      animals: [{ id: 33, tag_number: "HERD-33", name: null, current_bucket: "FOUNDATION",
        movement_restricted: false, restriction_version: 0, in_batch_quarantine: false }],
      total: 1, limit: 50, offset: 0,
    })));
    await pick(user, /HERD-33/);
    expect(screen.queryByTestId("round-quarantine-add")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: ADD }));
    await waitFor(() => expect(calls.additions).toHaveLength(2));
    expect(calls.additions[1]).toEqual({ animal_ids: [33], reason: "Vet ordered" });
  });

  it("freezes the box while the acknowledged addition is in flight and sends it once", async () => {
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => { release = resolve; });
    const calls = serve(round);
    server.use(http.post("/api/health/rounds/91/targets", async ({ request }) => {
      calls.additions.push((await request.json()) as Record<string, unknown>);
      await gate;
      return HttpResponse.json(round);
    }));
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText("KID-MAY");
    await pick(user, /B7-0002/);
    await user.click(screen.getByRole("checkbox", { name: BOX }));
    await user.type(screen.getByRole("textbox", { name: REASON }), "Vet ordered CCPP");
    await user.click(screen.getByRole("button", { name: ADD }));
    await waitFor(() => expect(calls.additions).toHaveLength(1));
    expect(screen.getByRole("checkbox", { name: BOX })).toBeDisabled();
    expect(screen.getByRole("checkbox", { name: BOX })).toBeChecked();
    expect(screen.getByRole("button", { name: ADD })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: ADD }));
    release();
    await waitFor(() => expect(screen.queryByTestId("round-quarantine-add")).not.toBeInTheDocument());
    expect(calls.additions).toEqual([
      { animal_ids: [32], reason: "Vet ordered CCPP", quarantine_acknowledged: true },
    ]);
  });
});

describe("Start's reason in Telugu (hfu-04 independent, round 2)", () => {
  const empty: HealthRoundOut = {
    ...round, initialized: false, snapshot_at: null, total_targets: 0, targets: [], available_additions: 0,
  };

  it("describes the disabled Start button with the Telugu nothing-to-start sentence", async () => {
    serve(empty);
    renderPanel("te");
    const start = await screen.findByRole("button", { name: te["health.round.start"] ?? "--" });
    expect(start).toBeDisabled();
    await waitFor(() =>
      expect(start).toHaveAccessibleDescription(te["health.round.nothingToStart"] ?? "--"));
  });

  it("reads the server's snapshot refusal as the Telugu nothing-to-start sentence", async () => {
    server.use(http.post("/api/health/rounds/91/start", () => HttpResponse.json({
      detail: "No active animal outside batch quarantine can join this round; batch quarantine "
        + "animals follow their quarantine protocol, and kids below a course programme's "
        + "first-dose age follow the young-stock course",
      code: "VALIDATION_ERROR",
    }, { status: 422 })));
    serve({ ...empty, available_additions: 2 });
    const user = userEvent.setup();
    renderPanel("te");
    await user.click(await screen.findByRole("button", { name: te["health.round.start"] ?? "--" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(te["health.round.nothingToStart"] ?? "--");
  });
});
