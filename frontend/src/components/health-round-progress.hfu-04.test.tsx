/**
 * hfu-04: the round panel warns before a second dose.
 *
 * - Two open rounds can list one animal for one vaccine (a kid in the last
 *   month of its catch-up is on the PPR herd round and the 3-month kids'
 *   round). Each target row names the other round ("Also on … for PPR: give
 *   it once, record it in either round") until one of them records the dose.
 * - The add control said "Add a new arrival" and listed every active animal,
 *   so a day-2 purchase arrival went onto the Goat Pox round for a live dose
 *   its batch's day-30 duty gives again. It now adds "an animal to this
 *   round", and a purchase-batch animal in quarantine needs the vet's order,
 *   ticked, before Add works (the server answers 409 without it).
 * - The ET + HS round's note says the kids it leaves out get ET from the
 *   kids' rounds but no HS before next year's round.
 * - Component names render in the worker's language; a disabled Start points
 *   at the sentence that says why.
 */

import { screen, waitFor } from "@testing-library/react";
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

const ET = "Enterotoxaemia (ET)";
const HS = "Haemorrhagic Septicaemia (HS)";

const kidsRound: RoundAskOut = {
  task_id: 77,
  title_key: "young_stock_first_dose_round",
  title_args: {
    components: ["FMD", "PPR", "Goat Pox"],
    age_months: 3,
    month: "September",
    year: 2025,
    due_date: "2025-09-01",
  },
  title: "Kids' first vaccinations at 3 months (September 2025): FMD, PPR, Goat Pox",
  component: "PPR",
};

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

const herdRound: HealthRoundOut = {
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
    { ...target, also_asked_by: [kidsRound] },
    { ...target, animal_id: 6, animal_tag: "ADULT", current_bucket: "FOUNDATION" },
  ],
};

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}

function renderPanel(body: HealthRoundOut, language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(http.get("/api/health/rounds/91", () => HttpResponse.json(body)));
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={91} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("the 'also asked by' marker on target rows (hfu-04)", () => {
  it("names the other round and the vaccine, and says to give it once", async () => {
    renderPanel(herdRound);
    const marker = await screen.findByTestId("round-target-also-asked-5");
    const title = resolveTaskTitle(kidsRound, "en");
    expect(marker).toHaveTextContent(
      `Also on “${title}” for PPR: give it once, record it in either round.`,
    );
    expect(marker).toHaveAttribute("data-tone", "warning");
    expect(screen.queryByTestId("round-target-also-asked-6")).not.toBeInTheDocument();
  });

  it("says it in Telugu with the round's Telugu title and the Telugu vaccine name", async () => {
    const fmdAsk: RoundAskOut = {
      task_id: 93,
      title_key: "fmd_vaccination_round",
      title_args: { month: "September", year: 2025 },
      title: "FMD vaccination round (September 2025)",
      component: "FMD",
    };
    renderPanel({
      ...herdRound,
      required_components: ["FMD", "PPR", "Goat Pox"],
      targets: [{ ...target, also_asked_by: [{ ...kidsRound, task_id: 92, title_key: "ppr_vaccination_round", title_args: { year: 2025 } }, fmdAsk] }],
    }, "te");
    const marker = await screen.findByTestId("round-target-also-asked-5");
    await waitFor(() =>
      expect(marker).toHaveTextContent(
        fill(te["health.round.alsoAskedBy"] ?? "", {
          component: te["taskGen.programme.fmd"] ?? "",
          round: resolveTaskTitle(fmdAsk, "te"),
        }),
      ),
    );
    expect(marker.textContent).toContain("ఒక్కసారే వేయండి");
    expect(marker.textContent).not.toContain("Also on");
    expect(marker.querySelectorAll("p")).toHaveLength(2);
  });
});

describe("the add control (hfu-04)", () => {
  const animals = [
    { id: 31, tag_number: "NEW-31", name: null, current_bucket: "FOUNDATION", movement_restricted: false,
      restriction_version: 0, in_batch_quarantine: false },
    { id: 32, tag_number: "B7-0002", name: null, current_bucket: "QUARANTINE", movement_restricted: false,
      restriction_version: 0, in_batch_quarantine: true },
    { id: 33, tag_number: "MIDQ-1", name: null, current_bucket: "QUARANTINE", movement_restricted: false,
      restriction_version: 0, in_batch_quarantine: false },
  ];

  function withAdditions(respond?: (body: Record<string, unknown>) => Response | undefined) {
    const additions: Record<string, unknown>[] = [];
    server.use(
      http.get("/api/health/rounds/91", () => HttpResponse.json(herdRound)),
      http.get("/api/health/animals", () => HttpResponse.json({ animals, total: 3, limit: 50, offset: 0 })),
      http.post("/api/health/rounds/91/targets", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        additions.push(body);
        return respond?.(body) ?? HttpResponse.json(herdRound);
      }),
    );
    return additions;
  }

  async function pick(user: ReturnType<typeof userEvent.setup>, label: string, option: RegExp) {
    await user.click(screen.getByRole("button", { name: label }));
    await user.click(await screen.findByRole("option", { name: option }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  }

  it("asks to add an animal to this round, not a new arrival, in English and Telugu", async () => {
    const { unmount } = renderPanel(herdRound);
    expect(await screen.findByRole("button", { name: "Add an animal to this round" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Animal to add" })).toBeInTheDocument();
    expect(screen.queryByText(/new arrival/i)).not.toBeInTheDocument();
    unmount();
    renderPanel(herdRound, "te");
    expect(await screen.findByRole("button", { name: "ఈ రౌండ్‌లో ఒక మేకను చేర్చండి" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "చేర్చాల్సిన మేక" })).toBeInTheDocument();
    expect(screen.queryByText(/కొత్తగా వచ్చిన/)).not.toBeInTheDocument();
    expect(en["health.round.add"]).toBe("Add an animal to this round");
    expect(en["health.round.addAnimal"]).toBe("Animal to add");
  });

  it("warns about a batch animal in quarantine and keeps Add disabled until the vet's order is ticked", async () => {
    const additions = withAdditions();
    const user = userEvent.setup();
    renderPanel(herdRound);
    await screen.findByText("KID-MAY");
    await pick(user, "Animal to add", /B7-0002/);
    const warning = await screen.findByTestId("round-quarantine-add-warning");
    // hfu-13 re-baseline: it joins only if the round is still open at release
    // and its age allows; a round that closes first is caught up instead.
    expect(warning).toHaveTextContent(
      "B7-0002 is in purchase-batch quarantine. Its batch schedule gives deworming, PPR, ET + Tetanus, "
        + "Goat Pox and FMD. If this round is still open when the batch is released, it joins by itself "
        + "if its age allows; if the round closes first, a catch-up round asks for any CCPP or HS it gave. "
        + "Add it now only if the vet orders a vaccine its schedule does not give.",
    );
    await user.type(screen.getByRole("textbox", { name: "Reason for cohort change" }), "Village outbreak");
    const add = screen.getByRole("button", { name: "Add an animal to this round" });
    expect(add).toBeDisabled();
    // Enter cannot skip the box either.
    await user.type(screen.getByRole("textbox", { name: "Reason for cohort change" }), "{Enter}");
    expect(additions).toEqual([]);

    await user.click(screen.getByRole("checkbox", { name: "The vet ordered this dose during quarantine" }));
    expect(add).toBeEnabled();
    await user.click(add);
    await waitFor(() => expect(additions).toEqual([
      { animal_ids: [32], reason: "Village outbreak", quarantine_acknowledged: true },
    ]));
  });

  it("adds a no-batch quarantine animal or a herd animal without the box or the flag", async () => {
    const additions = withAdditions();
    const user = userEvent.setup();
    renderPanel(herdRound);
    await screen.findByText("KID-MAY");
    await pick(user, "Animal to add", /MIDQ-1/);
    expect(screen.queryByTestId("round-quarantine-add")).not.toBeInTheDocument();
    await user.type(screen.getByRole("textbox", { name: "Reason for cohort change" }), "Imported, no batch");
    await user.click(screen.getByRole("button", { name: "Add an animal to this round" }));
    await waitFor(() => expect(additions).toEqual([{ animal_ids: [33], reason: "Imported, no batch" }]));
  });

  it("a later round lists it after release when this round does not take released batches", async () => {
    withAdditions();
    const user = userEvent.setup();
    renderPanel({ ...herdRound, quarantine_joins_on_release: false });
    await screen.findByText("KID-MAY");
    await pick(user, "Animal to add", /B7-0002/);
    const warning = await screen.findByTestId("round-quarantine-add-warning");
    expect(warning).toHaveTextContent("after release a later round lists it when a dose is due");
    expect(warning.textContent).not.toContain("joins this round by itself");
  });

  it("on the server's 409 shows the box, keeps the animal and the reason, and adds once ticked", async () => {
    let refused = false;
    const additions = withAdditions((body) => {
      if (body.quarantine_acknowledged === true) return undefined;
      refused = true;
      return HttpResponse.json(
        { detail: QUARANTINE_ROUND_ADDITION_DETAIL, code: "LIFECYCLE_CONFLICT" },
        { status: 409 },
      );
    });
    const user = userEvent.setup();
    renderPanel(herdRound);
    await screen.findByText("KID-MAY");
    // The picker did not know (the animal entered quarantine since).
    await pick(user, "Animal to add", /NEW-31/);
    await user.type(screen.getByRole("textbox", { name: "Reason for cohort change" }), "Vet ordered");
    await user.click(screen.getByRole("button", { name: "Add an animal to this round" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This animal is in purchase-batch quarantine. Tick the confirmation to add it anyway.",
    );
    expect(refused).toBe(true);
    expect(screen.getByTestId("round-quarantine-add-warning")).toHaveTextContent("NEW-31 is in purchase-batch quarantine");
    expect(screen.getByRole("textbox", { name: "Reason for cohort change" })).toHaveValue("Vet ordered");
    expect(screen.getByRole("button", { name: "Animal to add" })).toHaveTextContent("NEW-31");
    const add = screen.getByRole("button", { name: "Add an animal to this round" });
    expect(add).toBeDisabled();
    await user.click(screen.getByRole("checkbox", { name: "The vet ordered this dose during quarantine" }));
    await user.click(add);
    await waitFor(() => expect(additions).toHaveLength(2));
    expect(additions[1]).toEqual({ animal_ids: [31], reason: "Vet ordered", quarantine_acknowledged: true });
    await waitFor(() => expect(screen.queryByTestId("round-quarantine-add")).not.toBeInTheDocument());
  });

  it("never lets Enter turn an addition that waits for the box into an exclusion", async () => {
    const additions = withAdditions();
    const exclusions: Record<string, unknown>[] = [];
    server.use(http.post("/api/health/rounds/91/exclusions", async ({ request }) => {
      exclusions.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(herdRound);
    }));
    const user = userEvent.setup();
    renderPanel(herdRound);
    await screen.findByText("KID-MAY");
    const reason = () => screen.getByRole("textbox", { name: "Reason for cohort change" });
    await user.click(screen.getByRole("checkbox", { name: "Select ADULT for exclusion" }));
    await pick(user, "Animal to add", /B7-0002/);
    // An addition is being prepared (animal + reason) and a target is ticked:
    // Enter means neither, box or no box.
    await user.type(reason(), "Vet ordered Goat Pox{Enter}");
    const box = screen.getByRole("checkbox", { name: "The vet ordered this dose during quarantine" });
    await user.click(box);
    await user.type(reason(), "{Enter}");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(exclusions).toEqual([]);
    expect(additions).toEqual([]);

    // Untick the target: the addition, now confirmed, is the one thing Enter means.
    await user.click(screen.getByRole("checkbox", { name: "Select ADULT for exclusion" }));
    await user.type(reason(), "{Enter}");
    await waitFor(() => expect(additions).toEqual([
      { animal_ids: [32], reason: "Vet ordered Goat Pox", quarantine_acknowledged: true },
    ]));
    expect(exclusions).toEqual([]);
  });

  it("still lets Enter run an exclusion once the waiting addition is withdrawn", async () => {
    const additions = withAdditions();
    const exclusions: Record<string, unknown>[] = [];
    server.use(http.post("/api/health/rounds/91/exclusions", async ({ request }) => {
      exclusions.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(herdRound);
    }));
    const user = userEvent.setup();
    renderPanel(herdRound);
    await screen.findByText("KID-MAY");
    await pick(user, "Animal to add", /B7-0002/);
    await user.click(screen.getByRole("checkbox", { name: "Select ADULT for exclusion" }));
    await user.type(screen.getByRole("textbox", { name: "Reason for cohort change" }), "Lame, vaccinate later");
    await pick(user, "Animal to add", /— none —/);
    await user.type(screen.getByRole("textbox", { name: "Reason for cohort change" }), "{Enter}");
    await waitFor(() => expect(exclusions).toEqual([{ animal_ids: [6], reason: "Lame, vaccinate later" }]));
    expect(additions).toEqual([]);
  });

  it("shows the Telugu warning, box and refusal", async () => {
    withAdditions(() => HttpResponse.json(
      { detail: QUARANTINE_ROUND_ADDITION_DETAIL, code: "LIFECYCLE_CONFLICT" }, { status: 409 }));
    const user = userEvent.setup();
    renderPanel(herdRound, "te");
    await screen.findByText("KID-MAY");
    await pick(user, te["health.round.addAnimal"] ?? "", /B7-0002/);
    expect(await screen.findByTestId("round-quarantine-add-warning")).toHaveTextContent(
      fill(te["health.round.quarantineAddWarning"] ?? "", { tag: "B7-0002" }),
    );
    expect(te["health.round.quarantineAddWarning"]).toContain(te["taskGen.programme.goat_pox"] ?? "");
    await user.type(screen.getByRole("textbox", { name: te["health.round.reason"] ?? "" }), "వెట్ చెప్పారు");
    await user.click(screen.getByRole("checkbox", { name: te["health.round.quarantineAddConfirm"] ?? "" }));
    await user.click(screen.getByRole("button", { name: te["health.round.add"] ?? "" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(te["serverErrors.quarantineRoundAddition"] ?? "");
  });
});

describe("the young-stock note (hfu-04)", () => {
  const etHs: HealthRoundOut = {
    ...herdRound,
    required_components: [ET, HS],
    young_stock_animals: 3,
    young_stock_gap_components: [HS],
    young_stock_min_age_months: 4,
  };

  it("tells the ET + HS round's crew the kids it leaves out get ET from the kids' rounds, not HS", async () => {
    renderPanel(etHs);
    const note = await screen.findByTestId("round-young-stock-note");
    expect(note).toHaveAttribute("data-note", "gap");
    expect(note).toHaveTextContent(
      "3 kids under 4 months are not on this list. The kids' rounds give them Enterotoxaemia (ET); "
        + "Haemorrhagic Septicaemia (HS) waits for next year's round unless the vet adds it. "
        + "Do not vaccinate them in this round.",
    );
    expect(note.textContent).not.toContain("the booster and repeat rounds vaccinate them");
  });

  it("says the same in Telugu with the Telugu vaccine names", async () => {
    renderPanel(etHs, "te");
    const note = await screen.findByTestId("round-young-stock-note");
    await waitFor(() =>
      expect(note).toHaveTextContent(
        fill(te["health.round.youngStockNoteGap"] ?? "", {
          count: 3,
          age: 4,
          course: te["taskGen.programme.et"] ?? "",
          gap: te["taskGen.programme.hs"] ?? "",
        }),
      ),
    );
  });

  it("keeps the course note for the FMD round", async () => {
    renderPanel({ ...herdRound, required_components: ["FMD"], young_stock_animals: 2 });
    const note = await screen.findByTestId("round-young-stock-note");
    expect(note).toHaveAttribute("data-note", "course");
    // dated-repeats-and-young-stock-guards repair 1: the booster rounds are
    // named as their duty title names them (the booster and repeat rounds).
    expect(note).toHaveTextContent(
      "2 animals are not on this round's list because the kids' rounds and the booster and repeat rounds vaccinate them",
    );
  });

  it("reads in the singular for one animal, in both notes and both languages", async () => {
    const { unmount } = renderPanel({ ...herdRound, required_components: ["FMD"], young_stock_animals: 1 });
    const note = await screen.findByTestId("round-young-stock-note");
    expect(note).toHaveTextContent(
      "1 animal is not on this round's list because the kids' rounds and the booster and repeat rounds vaccinate it",
    );
    expect(note.textContent).not.toContain("1 animals");
    unmount();
    const gap = renderPanel({ ...etHs, young_stock_animals: 1 });
    expect(await screen.findByTestId("round-young-stock-note")).toHaveTextContent(
      "1 kid under 4 months is not on this list. The kids' rounds give it Enterotoxaemia (ET)");
    gap.unmount();
    renderPanel({ ...etHs, young_stock_animals: 1 }, "te");
    const telugu = await screen.findByTestId("round-young-stock-note");
    await waitFor(() => expect(telugu).toHaveTextContent(
      fill(te["health.round.youngStockNoteGapOne"] ?? "", {
        count: 1, age: 4, course: te["taskGen.programme.et"] ?? "", gap: te["taskGen.programme.hs"] ?? "",
      })));
    expect(te["health.round.youngStockNoteOne"]).toContain("{count} మేక ఈ రౌండ్ లిస్టులో లేదు");
  });

  it("falls back to the course note when an older server sends no gap", async () => {
    const legacy: Record<string, unknown> = { ...etHs };
    delete legacy.young_stock_gap_components;
    delete legacy.young_stock_min_age_months;
    renderPanel(legacy as unknown as HealthRoundOut);
    expect(await screen.findByTestId("round-young-stock-note")).toHaveAttribute("data-note", "course");
  });
});

describe("component names, the explainer and Start (hfu-04)", () => {
  it("lists the components by their Telugu labels while the value stays the template name", async () => {
    const onComponentChange = vi.fn();
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(http.get("/api/health/rounds/91", () => HttpResponse.json({
      ...herdRound,
      required_components: [ET, HS],
      targets: [{ ...target, covered_components: [HS], earlier_dose_components: [HS] }],
    })));
    renderWithProviders(
      <LanguageProvider>
        <HealthRoundProgress taskId={91} component="" onComponentChange={onComponentChange} onCohortChange={vi.fn()} />
      </LanguageProvider>,
    );
    const option = await screen.findByRole("option", { name: te["taskGen.programme.et"] ?? "" });
    expect(option).toHaveValue(ET);
    expect(screen.queryByRole("option", { name: ET })).not.toBeInTheDocument();
    const user = userEvent.setup();
    await user.selectOptions(screen.getByRole("combobox", { name: te["health.round.component"] ?? "" }), option);
    expect(onComponentChange).toHaveBeenCalledWith(ET, ET);
    expect(screen.getByText(`${te["health.round.coverage"]}: ${te["taskGen.programme.hs"]}`)).toBeInTheDocument();
    expect(screen.getByTestId("round-target-earlier-5")).toHaveTextContent(
      fill(te["health.round.coveredEarlier"] ?? "", { components: te["taskGen.programme.hs"] ?? "" }));
  });

  it("explains which animals Start declares, not 'the active herd'", async () => {
    renderPanel(herdRound);
    expect(await screen.findByText(en["health.round.explainer"])).toBeInTheDocument();
    expect(en["health.round.explainer"]).toBe(
      "Start to declare which animals this round covers. Record each required component for every listed "
        + "animal; exclusions need a reason.");
    expect(en["health.round.explainer"]).not.toContain("active herd");
    expect(te["health.round.explainer"]).not.toContain("ప్రస్తుత మందను");
  });

  it("links the disabled Start button to the sentence that says why", async () => {
    renderPanel({ ...herdRound, initialized: false, snapshot_at: null, total_targets: 0, targets: [],
      available_additions: 0, quarantine_animals: 2 });
    const start = await screen.findByRole("button", { name: "Start herd round" });
    expect(start).toBeDisabled();
    const why = screen.getByTestId("round-nothing-to-start");
    expect(why.id).not.toBe("");
    expect(start).toHaveAttribute("aria-describedby", why.id);
    expect(start).toHaveAccessibleDescription(en["health.round.nothingToStart"]);
  });

  it("describes nothing when Start is available", async () => {
    renderPanel({ ...herdRound, initialized: false, snapshot_at: null, total_targets: 0, targets: [],
      available_additions: 4 });
    const start = await screen.findByRole("button", { name: "Start herd round" });
    expect(start).toBeEnabled();
    expect(start).not.toHaveAttribute("aria-describedby");
  });

  it("shows the round panel's own sentence when the server finds nobody to start", async () => {
    server.use(
      http.get("/api/health/rounds/91", () => HttpResponse.json({ ...herdRound, initialized: false,
        snapshot_at: null, total_targets: 0, targets: [], available_additions: 1 })),
      http.post("/api/health/rounds/91/start", () => HttpResponse.json({
        detail: "No active animal outside batch quarantine can join this round; batch quarantine animals "
          + "follow their quarantine protocol, and kids below a course programme's first-dose age follow "
          + "the young-stock course",
        code: "VALIDATION_ERROR",
      }, { status: 422 })),
    );
    renderWithProviders(
      <HealthRoundProgress taskId={91} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />,
    );
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Start herd round" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(en["health.round.nothingToStart"]);
  });
});
