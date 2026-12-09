/**
 * feeding-02, independent verification (be-feeding-purchases-2,
 * fe-operations-1). Written from the findings' failure scenarios, not the
 * implementation:
 *
 * - the finding's exact Recovery scenario (1 doe, 2 kids at 20 days): no
 *   control on any plan row, the bucket dialog pre-fills the doe, and a
 *   creep-sized amount is previewed for the does only, flagged below need;
 * - buckets with several adult lines (quarantine stover + TMR, both male-kid
 *   recipes): one action per bucket, the largest line pre-fills, and the
 *   preview covers every adult line;
 * - the fix → refetch → reopen → reset → refetch round trip;
 * - failure paths (save / reset errors, invalid input) never toast success;
 * - the below-need warning boundaries, the farm-local "since" date, and the
 *   Telugu dialog with the archived-value restore.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { toast } from "@/lib/toast";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import { TE_PEN } from "@/lib/i18n/te-glossary";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { scoped } from "@/test/toast-scope";

import FeedingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/feeding",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Object.assign(window.HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
});

type PlanLine = Record<string, unknown> & {
  bucket: string;
  recipe_code: string;
  recipe_name: string;
  segment: string;
  heads: number;
  kg_per_head: number;
};

/** Builds a plan line; the identity, daily total and shift split are always
 *  derived, so a variant can be built by spreading another line. */
function planLine(input: Partial<PlanLine> & Pick<PlanLine, "bucket" | "recipe_code">): PlanLine {
  const fields: Partial<PlanLine> = { ...input };
  for (const key of ["line_id", "allocation_id", "daily_kg", "shifts"]) delete fields[key];
  const heads = fields.heads ?? 1;
  const kg = fields.kg_per_head ?? 1;
  const segment = fields.segment ?? "ALL";
  const daily = Math.round(heads * kg * 1000) / 1000;
  return {
    bucket: input.bucket,
    recipe_code: input.recipe_code,
    line_id: `${fields.bucket}:${fields.recipe_code}:${segment}:${String(fields.creep_band ?? "")}`,
    allocation_id: `${fields.bucket}:${fields.recipe_code}`,
    recipe_name: fields.recipe_code,
    segment,
    heads,
    kg_per_head: kg,
    daily_kg: daily,
    shifts: [
      { shift: "MORNING", pct: 40, kg: daily * 0.4, time: "6:30 AM" },
      { shift: "AFTERNOON", pct: 20, kg: daily * 0.2, time: "1:30 PM" },
      { shift: "NIGHT", pct: 40, kg: daily * 0.4, time: "7:30 PM" },
    ],
    creep_band: null,
    basis: "flat",
    mean_weight_kg: null,
    note: null,
    dm_kg_per_head: null,
    recipe_dm_pct: 60,
    dmi_target_kg_per_head: null,
    weaning_overdue: false,
    editable: segment === "ALL" || segment === "FEMALE",
    setting_source: "default",
    setting_kg_per_head: null,
    setting_updated_at: null,
    automatic_kg_per_head: kg,
    supplement_kg: null,
    archived_setting_kg_per_head: null,
    archived_setting_at: null,
    ...fields,
  } as PlanLine;
}

/** The same line once the farm fixed its bucket at `kg` (+ supplement). */
function fixedAt(base: PlanLine, kg: number, since = "2026-11-24T05:30:00"): PlanLine {
  const supplement = Number(base.supplement_kg ?? 0);
  const perHead = Math.round((kg + supplement) * 1000) / 1000;
  return planLine({
    ...base,
    kg_per_head: perHead,
    basis: "flat",
    automatic_kg_per_head: base.automatic_kg_per_head ?? base.kg_per_head,
    setting_source: "override",
    setting_kg_per_head: kg,
    setting_updated_at: since,
  });
}

// fe-operations-1's scenario: an unweighed lactating doe at 1.5 kg and her
// two 20-day-old kids on the 0.1 kg creep band.
const RECOVERY_DOE = planLine({
  bucket: "RECOVERY",
  recipe_code: "LACTATING_60_40",
  recipe_name: "Lactating 60:40",
  heads: 1,
  kg_per_head: 1.5,
  recipe_dm_pct: 66.12,
  dm_kg_per_head: 0.992,
});
const RECOVERY_CREEP = planLine({
  bucket: "RECOVERY",
  recipe_code: "CREEP",
  recipe_name: "Creep feed",
  segment: "CREEP_BAND",
  creep_band: "14–30 d",
  heads: 2,
  kg_per_head: 0.1,
  recipe_dm_pct: 90,
  dm_kg_per_head: 0.09,
});

let posts: Record<string, unknown>[];
let deletes: string[];

function planHandler(lines: PlanLine[] | (() => PlanLine[])) {
  return http.get("/api/feeding/plan", () =>
    HttpResponse.json({
      lines: typeof lines === "function" ? lines() : lines,
      records: [],
      records_total: 0,
      records_limit: 200,
      dispensed_totals: [],
    }),
  );
}

beforeEach(() => {
  posts = [];
  deletes = [];
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  server.use(
    http.get("/api/feeding/recipes", () => HttpResponse.json({ recipes: [], allocation: [] })),
    http.get("/api/feeding/records", () =>
      HttpResponse.json({ records: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.post("/api/feeding/settings", async ({ request }) => {
      posts.push((await request.json()) as Record<string, unknown>);
      return new HttpResponse(null, { status: 204 });
    }),
    http.delete("/api/feeding/settings/:bucket", ({ params }) => {
      deletes.push(String(params.bucket));
      return new HttpResponse(null, { status: 204 });
    }),
  );
});

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

async function renderPlan(lines: PlanLine[] | (() => PlanLine[])) {
  server.use(planHandler(lines));
  const user = userEvent.setup();
  renderWithProviders(<FeedingPage />);
  const first = typeof lines === "function" ? lines()[0] : lines[0];
  await screen.findAllByText(first.recipe_name);
  return user;
}

async function openDialog(user: ReturnType<typeof userEvent.setup>, bucketLabel: string) {
  await user.click(await screen.findByRole("button", { name: `Daily ration — ${bucketLabel}` }));
  return screen.findByRole("dialog");
}

function kgInput(dialog: HTMLElement): HTMLInputElement {
  return within(dialog).getByLabelText(/kg per head per day/) as HTMLInputElement;
}

async function typeKg(
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
  value: string,
): Promise<void> {
  const input = kgInput(dialog);
  await user.clear(input);
  if (value !== "") await user.type(input, value);
}

describe("feeding-02 independent: the finding's Recovery scenario", () => {
  it("puts no control on any plan row — desktop row or phone card", async () => {
    await renderPlan([RECOVERY_DOE, RECOVERY_CREEP]);
    // Desktop: no row of the plan table carries a button.
    const bodyRows = screen
      .getAllByRole("row")
      .filter((row) => within(row).queryAllByRole("columnheader").length === 0);
    expect(bodyRows).toHaveLength(2);
    for (const row of bodyRows) {
      expect(within(row).queryAllByRole("button")).toHaveLength(0);
    }
    // Phone: each plan card ("Recovery — <recipe>") carries no button.
    const cards = screen
      .getAllByText((_, element) => element?.tagName === "P" && /^Recovery — /.test(element.textContent ?? ""))
      .map((title) => title.closest("div") as HTMLElement);
    expect(cards).toHaveLength(2);
    for (const card of cards) {
      expect(within(card).queryAllByRole("button")).toHaveLength(0);
    }
    // Exactly one bucket action, and no generic "Edit" anywhere.
    expect(screen.getAllByRole("button", { name: /^Daily ration — / })).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /^Edit$/ })).toBeNull();
  });

  it("pre-fills the doe's amount and previews a creep-sized save on the does only", async () => {
    const user = await renderPlan([RECOVERY_CREEP, RECOVERY_DOE]);
    const dialog = await openDialog(user, "Recovery");
    // Never the 0.1 kg creep allowance, whichever line the plan lists first.
    expect(kgInput(dialog)).toHaveValue(1.5);
    expect(dialog).toHaveTextContent("Now automatic");
    await typeKg(user, dialog, "0.15");
    const preview = within(dialog).getByTestId("ration-preview");
    expect(preview).toHaveTextContent("Lactating 60:40 (all animals): 1 head × 1.5 → 0.15 kg");
    // The kids are not part of the change.
    expect(preview).not.toHaveTextContent("Creep feed");
    expect(preview).toHaveTextContent("below the dry-matter need");
    expect(preview).toHaveTextContent("Recovery total: −1.35 kg/day");
    expect(within(preview).getByText(/1 head × 1\.5/).closest("[data-tone]")).toHaveAttribute(
      "data-tone",
      "warning",
    );
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(posts).toEqual([{ bucket: "RECOVERY", daily_kg_per_head: 0.15 }]));
    expect(toast.success).toHaveBeenCalledWith("Saved: Recovery is fixed at 0.15 kg/head (1 head).", scoped("feeding:ration"));
  });

  // Re-baselined (follow-up): an unchanged Save used to fix the automatic
  // bucket at today's amount. The untouched pre-fill is no longer savable.
  it("the unchanged pre-fill cannot be saved: no preview, Save off, nothing posted", async () => {
    const user = await renderPlan([RECOVERY_DOE, RECOVERY_CREEP]);
    const dialog = await openDialog(user, "Recovery");
    expect(within(dialog).queryByTestId("ration-preview")).toBeNull();
    expect(within(dialog).getByTestId("ration-unchanged")).toHaveTextContent(
      "Type a new amount to fix this bucket's ration. Until then it stays automatic.",
    );
    const save = within(dialog).getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    await user.click(save);
    expect(posts).toEqual([]);
  });
});

describe("feeding-02 independent: buckets with several adult lines", () => {
  const STOVER = planLine({
    bucket: "QUARANTINE",
    recipe_code: "DRY_ROUGHAGE_ONLY",
    recipe_name: "Dry roughage only",
    heads: 3,
    kg_per_head: 0.85,
    recipe_dm_pct: 88,
  });
  const QUARANTINE_TMR = planLine({
    bucket: "QUARANTINE",
    recipe_code: "MAINTENANCE_75_25",
    recipe_name: "Maintenance 75:25",
    heads: 5,
    kg_per_head: 1.25,
    recipe_dm_pct: 60.15,
  });
  const YOUNG_MALES = planLine({
    bucket: "MALE_KIDS",
    recipe_code: "LACTATING_60_40",
    recipe_name: "Lactating 60:40",
    heads: 4,
    kg_per_head: 0.6,
  });
  const OLD_MALES = planLine({
    bucket: "MALE_KIDS",
    recipe_code: "FATTENING_50_50",
    recipe_name: "Fattening 50:50",
    heads: 6,
    kg_per_head: 0.95,
  });

  it("offers one action per bucket, pre-filled from the bucket's largest adult line", async () => {
    const user = await renderPlan([STOVER, QUARANTINE_TMR, YOUNG_MALES, OLD_MALES]);
    expect(screen.getAllByRole("button", { name: /^Daily ration — / })).toHaveLength(2);
    const quarantine = await openDialog(user, "Quarantine");
    expect(kgInput(quarantine)).toHaveValue(1.25);
    // Both quarantine lines take the fixed amount as typed.
    await typeKg(user, quarantine, "1");
    const preview = within(quarantine).getByTestId("ration-preview");
    expect(preview).toHaveTextContent("Dry roughage only (all animals): 3 head × 0.85 → 1.0 kg");
    expect(preview).toHaveTextContent("Maintenance 75:25 (all animals): 5 head × 1.25 → 1.0 kg");
    // 3 × 0.15 + 5 × (−0.25) = −0.8 kg/day
    expect(preview).toHaveTextContent("Quarantine total: −0.8 kg/day");
    expect(quarantine).not.toHaveTextContent("Kids still with their mothers");
    expect(quarantine).not.toHaveTextContent("Bucks get");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    const males = await openDialog(user, "Male kids");
    expect(kgInput(males)).toHaveValue(0.95);
  });
});

describe("feeding-02 independent: the fix and reset round trip", () => {
  it("re-opens on the fixed amount after a save and on automatic after a reset", async () => {
    let fixedKg: number | null = null;
    const does = planLine({
      bucket: "BREEDING",
      recipe_code: "MAINTENANCE_75_25",
      recipe_name: "Maintenance 75:25",
      segment: "FEMALE",
      heads: 10,
      kg_per_head: 1.5,
      basis: "weight",
      mean_weight_kg: 30,
      dmi_target_kg_per_head: 0.9,
      recipe_dm_pct: 60.15,
    });
    const bucks = planLine({
      ...does,
      segment: "MALE",
      heads: 2,
      kg_per_head: 2.5,
      automatic_kg_per_head: 2.5,
      mean_weight_kg: 40,
      dmi_target_kg_per_head: 1.2,
      supplement_kg: 0.5,
      editable: false,
    });
    server.use(
      http.post("/api/feeding/settings", async ({ request }) => {
        const body = (await request.json()) as { daily_kg_per_head: number };
        posts.push(body);
        fixedKg = body.daily_kg_per_head;
        return new HttpResponse(null, { status: 204 });
      }),
      http.delete("/api/feeding/settings/:bucket", ({ params }) => {
        deletes.push(String(params.bucket));
        fixedKg = null;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const user = await renderPlan(() =>
      fixedKg == null
        ? [does, bucks]
        : [fixedAt(does, fixedKg, "2026-11-25T03:00:00"), fixedAt(bucks, fixedKg, "2026-11-25T03:00:00")],
    );
    expect(screen.queryAllByTestId("ration-fixed")).toHaveLength(0);

    let dialog = await openDialog(user, "Breeding");
    expect(kgInput(dialog)).toHaveValue(1.5);
    expect(within(dialog).queryByRole("button", { name: "Reset to automatic" })).toBeNull();
    await typeKg(user, dialog, "1.8");
    // 10 × 0.3 + 2 × (2.3 − 2.5) = +2.6 kg/day
    expect(within(dialog).getByTestId("ration-preview")).toHaveTextContent(
      "Breeding total: +2.6 kg/day",
    );
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    // Bucks are counted apart: they get the amount plus their supplement.
    expect(toast.success).toHaveBeenCalledWith(
      "Saved: Breeding is fixed at 1.8 kg/head (10 head). Bucks (2) get 2.3 kg/head with their breeding-season supplement.",
      scoped("feeding:ration"),
    );
    // The refetched plan carries the fixed amount on both lines.
    await waitFor(() => expect(screen.getAllByTestId("ration-fixed")).toHaveLength(4));

    dialog = await openDialog(user, "Breeding");
    expect(kgInput(dialog)).toHaveValue(1.8);
    expect(within(dialog).getByTestId("ration-status")).toHaveAttribute("data-fixed", "true");
    expect(dialog).toHaveTextContent("Now fixed by the farm at 1.8 kg/head since 25 Nov 2026.");
    await user.click(within(dialog).getByRole("button", { name: "Reset to automatic" }));
    await waitFor(() => expect(deletes).toEqual(["BREEDING"]));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(screen.queryAllByTestId("ration-fixed")).toHaveLength(0));

    dialog = await openDialog(user, "Breeding");
    expect(kgInput(dialog)).toHaveValue(1.5);
    expect(within(dialog).getByTestId("ration-status")).toHaveAttribute("data-fixed", "false");
    expect(within(dialog).queryByRole("button", { name: "Reset to automatic" })).toBeNull();
    expect(posts).toEqual([{ bucket: "BREEDING", daily_kg_per_head: 1.8 }]);
  });

  it("renders the 'since' date in farm time, not the UTC wall date", async () => {
    const does = planLine({
      bucket: "BREEDING",
      recipe_code: "MAINTENANCE_75_25",
      recipe_name: "Maintenance 75:25",
      segment: "FEMALE",
      heads: 4,
      kg_per_head: 1.5,
    });
    // 20:00 UTC on 24 Nov is 01:30 on 25 Nov in Asia/Kolkata.
    const user = await renderPlan([fixedAt(does, 1.6, "2026-11-24T20:00:00")]);
    const dialog = await openDialog(user, "Breeding");
    expect(dialog).toHaveTextContent("Now fixed by the farm at 1.6 kg/head since 25 Nov 2026.");
  });
});

describe("feeding-02 independent: failure paths never claim success", () => {
  const does = planLine({
    bucket: "RESTING",
    recipe_code: "MAINTENANCE_75_25",
    recipe_name: "Maintenance 75:25",
    heads: 3,
    kg_per_head: 1.5,
  });

  it("keeps the dialog open with an error when the save fails", async () => {
    server.use(
      http.post("/api/feeding/settings", () =>
        HttpResponse.json({ detail: "Server unavailable" }, { status: 500 }),
      ),
    );
    const user = await renderPlan([does]);
    const dialog = await openDialog(user, "Resting");
    await typeKg(user, dialog, "1.7");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(toast.success).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(kgInput(screen.getByRole("dialog"))).toHaveValue(1.7);
  });

  it("keeps the dialog open with an error when the reset fails (not a 404)", async () => {
    server.use(
      http.delete("/api/feeding/settings/:bucket", () =>
        HttpResponse.json({ detail: "Server unavailable" }, { status: 500 }),
      ),
    );
    const user = await renderPlan([fixedAt(does, 1.7)]);
    const dialog = await openDialog(user, "Resting");
    await user.click(within(dialog).getByRole("button", { name: "Reset to automatic" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(toast.success).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(within(screen.getByRole("dialog")).getByRole("button", { name: "Reset to automatic" })).toBeEnabled();
  });

  it.each(["0", "51"])("refuses %j without posting", async (typed) => {
    const user = await renderPlan([does]);
    const dialog = await openDialog(user, "Resting");
    await typeKg(user, dialog, typed);
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument();
    expect(posts).toEqual([]);
    expect(toast.success).not.toHaveBeenCalled();
  });

  // Re-baselined (follow-up): an emptied field is not a change, so Save is
  // off rather than an error after the click.
  it('refuses "" without posting', async () => {
    const user = await renderPlan([does]);
    const dialog = await openDialog(user, "Resting");
    await typeKg(user, dialog, "");
    const save = within(dialog).getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    await user.click(save);
    expect(posts).toEqual([]);
    expect(toast.success).not.toHaveBeenCalled();
  });
});

describe("feeding-02 independent: the below-need warning", () => {
  it("flags only FIXED lines under 85 % of the dry-matter need", async () => {
    // Fixed, weighed: 0.9 kg × 50 % = 0.45 of a 0.5 kg need = 90 % → fine.
    const fixedEnough = fixedAt(
      planLine({
        bucket: "FEMALE_KIDS",
        recipe_code: "LACTATING_60_40",
        recipe_name: "Lactating 60:40",
        kg_per_head: 1.0,
        recipe_dm_pct: 50,
        mean_weight_kg: 16,
        dmi_target_kg_per_head: 0.5,
      }),
      0.9,
    );
    // Fixed, weighed: 1.6 kg × 50 % = 0.8 of a 1.0 kg need = 80 % → warn.
    const fixedShort = fixedAt(
      planLine({
        bucket: "RESTING",
        recipe_code: "MAINTENANCE_75_25",
        recipe_name: "Maintenance 75:25",
        kg_per_head: 2.0,
        recipe_dm_pct: 50,
        mean_weight_kg: 33,
        dmi_target_kg_per_head: 1.0,
      }),
      1.6,
    );
    // Automatic, weighed, far under its own target: never a farm problem.
    const automaticShort = planLine({
      bucket: "FOUNDATION",
      recipe_code: "LACTATING_60_40",
      recipe_name: "Frame builder 60:40",
      kg_per_head: 0.5,
      recipe_dm_pct: 50,
      basis: "weight",
      mean_weight_kg: 33,
      dmi_target_kg_per_head: 1.0,
    });
    // Fixed, UNWEIGHED: need = the automatic amount's dry matter;
    // 1.2 of 1.5 kg = 80 % → warn.
    const fixedUnweighed = fixedAt(
      planLine({
        bucket: "QUARANTINE",
        recipe_code: "MAINTENANCE_75_25",
        recipe_name: "Quarantine TMR",
        kg_per_head: 1.5,
      }),
      1.2,
    );
    await renderPlan([fixedEnough, fixedShort, automaticShort, fixedUnweighed]);
    const warnings = screen.getAllByTestId("ration-below-need");
    // Two lines, each on the desktop row and the phone card.
    expect(warnings).toHaveLength(4);
    for (const warning of warnings) {
      expect(warning).toHaveTextContent(
        "Fixed amount gives 80% of the dry-matter need — check the ration",
      );
    }
    const rows = screen.getAllByRole("row");
    const rowOf = (name: string) => rows.find((row) => within(row).queryByText(name)) as HTMLElement;
    expect(within(rowOf("Lactating 60:40")).queryByTestId("ration-below-need")).toBeNull();
    expect(within(rowOf("Frame builder 60:40")).queryByTestId("ration-below-need")).toBeNull();
    expect(within(rowOf("Maintenance 75:25")).getByTestId("ration-below-need")).toBeInTheDocument();
    expect(within(rowOf("Quarantine TMR")).getByTestId("ration-below-need")).toBeInTheDocument();
    // The automatic line carries no fixed badge either.
    expect(within(rowOf("Frame builder 60:40")).queryByTestId("ration-fixed")).toBeNull();
  });
});

describe("feeding-02 independent: an older plan payload", () => {
  it("still keeps creep and buck rows out of the editor without the new flags", async () => {
    const strip = (line: PlanLine): PlanLine => {
      const copy: PlanLine = { ...line };
      for (const key of [
        "editable",
        "setting_source",
        "setting_kg_per_head",
        "setting_updated_at",
        "automatic_kg_per_head",
        "supplement_kg",
        "archived_setting_kg_per_head",
        "archived_setting_at",
      ]) {
        delete copy[key];
      }
      return copy;
    };
    const does = planLine({
      bucket: "BREEDING",
      recipe_code: "MAINTENANCE_75_25",
      recipe_name: "Maintenance 75:25",
      segment: "FEMALE",
      heads: 8,
      kg_per_head: 1.5,
    });
    const bucks = planLine({ ...does, segment: "MALE", heads: 1, kg_per_head: 2.0 });
    const user = await renderPlan([strip(bucks), strip(does), strip(RECOVERY_CREEP), strip(RECOVERY_DOE)]);
    expect(screen.getAllByRole("button", { name: /^Daily ration — / })).toHaveLength(2);
    expect(screen.queryAllByTestId("ration-fixed")).toHaveLength(0);
    const breeding = await openDialog(user, "Breeding");
    expect(kgInput(breeding)).toHaveValue(1.5);
    expect(within(breeding).queryByRole("button", { name: "Reset to automatic" })).toBeNull();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(kgInput(await openDialog(user, "Recovery"))).toHaveValue(1.5);
  });
});

describe("feeding-02 independent: view-only users", () => {
  it("see neither the action nor the archived value", async () => {
    server.use(permissionsHandler(["feeding.view"]));
    await renderPlan([
      planLine({ ...RECOVERY_DOE, archived_setting_kg_per_head: 0.2, archived_setting_at: "2026-11-25T00:00:00" }),
      RECOVERY_CREEP,
    ]);
    expect(screen.queryAllByRole("button", { name: /^Daily ration/ })).toHaveLength(0);
    expect(screen.queryByText(/Before this update/)).toBeNull();
    // The creep hint is information, so viewers keep it.
    expect(screen.getAllByTestId("ration-creep-ramp")).toHaveLength(2);
  });
});

describe("feeding-02 independent: Telugu", () => {
  it("renders the archived-value restore, preview and toast in Telugu", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(
      planHandler([
        planLine({
          ...RECOVERY_DOE,
          kg_per_head: 1.95,
          automatic_kg_per_head: 1.95,
          basis: "weight",
          mean_weight_kg: 32,
          dmi_target_kg_per_head: 1.28,
          archived_setting_kg_per_head: 0.25,
          archived_setting_at: "2026-11-25T00:00:00",
        }),
        RECOVERY_CREEP,
      ]),
    );
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    const recovery = enumLabel("bucket", "RECOVERY", "te");
    await user.click(
      await screen.findByRole("button", { name: `రోజువారీ మేత — ${recovery}` }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(
      `${recovery} ${TE_PEN.in} ఉన్న ప్రతి మేకకు రోజూ ఒకే మోతాదులో మేత పెడతారు.`,
    );
    expect(dialog).toHaveTextContent(
      "తల్లి దగ్గర ఉన్న పిల్లలకు ఇది వర్తించదు: వాటి క్రీప్ దాణా వయసు ప్రకారమే పెరుగుతుంది.",
    );
    expect(dialog).toHaveTextContent("ఇప్పుడు ఆటోమేటిక్");
    expect(within(dialog).getByTestId("ration-archived")).toHaveTextContent(
      "ఈ అప్‌డేట్‌కు ముందు ఇక్కడ మేకకు 0.25 కిలో నిర్ణయించి ఉంది.",
    );
    const input = within(dialog).getByLabelText("రోజుకు ఒక్క మేకకు కిలోలు *");
    expect(input).toHaveValue(1.95);
    await user.click(within(dialog).getByRole("button", { name: "మళ్లీ 0.25 కిలో వాడండి" }));
    expect(input).toHaveValue(0.25);
    const preview = within(dialog).getByTestId("ration-preview");
    expect(preview).toHaveTextContent("సేవ్ చేస్తే మార్పు");
    expect(preview).toHaveTextContent("ఒక్కో మేకకు 1.95 → 0.25 కిలో (మేకల సంఖ్య 1)");
    expect(preview).toHaveTextContent(`${recovery} ${TE_PEN.one} మొత్తం: రోజుకు −1.7 కిలో`);
    expect(preview).toHaveTextContent("పొడి పదార్థం అవసరం కంటే తక్కువ");
    // No English copy leaks into the Telugu dialog.
    for (const english of ["Fixes one daily amount", "If you save", "Use 0.25", "Before this update"]) {
      expect(dialog).not.toHaveTextContent(english);
    }
    expect(posts).toEqual([]);
    await user.click(within(dialog).getByRole("button", { name: "సేవ్ చేయండి" }));
    await waitFor(() => expect(posts).toEqual([{ bucket: "RECOVERY", daily_kg_per_head: 0.25 }]));
    expect(toast.success).toHaveBeenCalledWith(
      `సేవ్ అయింది: ఇకపై ${recovery} ${TE_PEN.in} ఒక్కో మేకకు రోజుకు 0.25 కిలో (మేకల సంఖ్య 1).`,
      scoped("feeding:ration"),
    );
  });
});
