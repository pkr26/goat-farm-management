/**
 * Independent verification of the wave-1 feeding follow-ups on the feeding
 * page, aimed at what page.feeding-followups.test.tsx leaves out:
 *
 * A. The ammonium-chloride confirmation: dropped when the RATION changes
 *    (not only the bucket), never inherited by a fresh dialog, never sent
 *    for a planned ration in a doe pen or for the female kids' pen, driven
 *    by the API's flag rather than a recipe code, and readable in Telugu.
 * C. The ration dialog: Enter on the untouched pre-fill, an invalid or empty
 *    entry, a fixed bucket typed back to its own value, a farm with no
 *    animals at all, and no duplicate card for a fixed bucket with animals.
 * D. The BREEDING toasts with does AND bucks, the RECOVERY creep scope, and
 *    the idle-bucket section in Telugu.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { toast } from "@/lib/toast";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import { TE_PEN } from "@/lib/i18n/te-glossary";
import { server } from "@/test/msw-server";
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

function shifts(daily: number) {
  return [
    { shift: "MORNING", pct: 40, kg: daily * 0.4, time: "6:30 AM" },
    { shift: "AFTERNOON", pct: 20, kg: daily * 0.2, time: "1:30 PM" },
    { shift: "NIGHT", pct: 40, kg: daily * 0.4, time: "7:30 PM" },
  ];
}

type Line = Record<string, unknown> & { heads: number; kg_per_head: number };

function line(extra: Partial<Line> & Record<string, unknown>): Line {
  const heads = (extra.heads as number | undefined) ?? 1;
  const kg = (extra.kg_per_head as number | undefined) ?? 1;
  return {
    line_id: `${String(extra.bucket)}:${String(extra.recipe_code)}:${String(extra.segment ?? "ALL")}`,
    allocation_id: `${String(extra.bucket)}:${String(extra.recipe_code)}`,
    segment: "ALL",
    recipe_name: "Maintenance 75:25",
    heads,
    kg_per_head: kg,
    daily_kg: heads * kg,
    shifts: shifts(heads * kg),
    creep_band: null,
    basis: "flat",
    mean_weight_kg: null,
    note: null,
    dm_kg_per_head: null,
    recipe_dm_pct: 60.15,
    dmi_target_kg_per_head: null,
    weaning_overdue: false,
    editable: true,
    setting_source: "default",
    setting_kg_per_head: null,
    setting_updated_at: null,
    automatic_kg_per_head: kg,
    supplement_kg: null,
    archived_setting_kg_per_head: null,
    archived_setting_at: null,
    ...extra,
  } as Line;
}

const DOES_LATE = line({
  bucket: "PREGNANCY_LATE",
  recipe_code: "LACTATING_60_40",
  recipe_name: "Lactating 60:40",
  heads: 8,
  kg_per_head: 1.8,
  recipe_dm_pct: 66.12,
});
const MALES = line({
  bucket: "MALE_KIDS",
  recipe_code: "FATTENING_50_50",
  recipe_name: "Fattening 50:50",
  heads: 12,
  kg_per_head: 0.85,
  recipe_dm_pct: 70.1,
});
const BREEDING_DOES = line({
  bucket: "BREEDING",
  recipe_code: "MAINTENANCE_75_25",
  segment: "FEMALE",
  heads: 10,
  kg_per_head: 1.5,
});
const BREEDING_BUCKS = line({
  bucket: "BREEDING",
  recipe_code: "MAINTENANCE_75_25",
  segment: "MALE",
  heads: 2,
  kg_per_head: 2.0,
  automatic_kg_per_head: 2.0,
  supplement_kg: 0.5,
  editable: false,
  note: "includes 0.5 kg breeding-season supplement",
});
const RECOVERY_DOES = line({
  bucket: "RECOVERY",
  recipe_code: "LACTATING_60_40",
  recipe_name: "Lactating 60:40",
  heads: 5,
  kg_per_head: 1.95,
  recipe_dm_pct: 66.12,
});
const RECOVERY_CREEP = line({
  bucket: "RECOVERY",
  recipe_code: "CREEP",
  recipe_name: "Creep feed",
  segment: "CREEP_BAND",
  creep_band: "15-30d",
  heads: 7,
  kg_per_head: 0.05,
  editable: false,
});

const CAUTION = [
  "BREEDING",
  "DELIVERY",
  "FOUNDATION",
  "PREGNANCY_EARLY",
  "PREGNANCY_LATE",
  "QUARANTINE",
  "RECOVERY",
  "RESTING",
];

type Recipe = { code: string; name: string; urinary_acidifier: boolean };

function catalog(recipes: Recipe[]) {
  return {
    recipes: recipes.map((recipe, index) => ({
      id: index + 1,
      description: null,
      lines: [],
      ...recipe,
    })),
    allocation: [],
    acidifier_caution_buckets: CAUTION,
  };
}

const SEEDED_FLAGS: Recipe[] = [
  { code: "FATTENING_50_50", name: "Fattening 50:50", urinary_acidifier: true },
  { code: "LACTATING_60_40", name: "Lactating 60:40", urinary_acidifier: false },
  { code: "CREEP", name: "Creep feed", urinary_acidifier: false },
];

type RationRow = {
  bucket: string;
  setting_kg_per_head?: number | null;
  setting_updated_at?: string | null;
  archived_setting_kg_per_head?: number | null;
  archived_setting_at?: string | null;
  default_kg_per_head: number;
  supplement_kg?: number | null;
};

const ACK_REQUIRED = "Tick the confirmation to record this feed.";
const TAG = "contains ammonium chloride, not for does";

let lines: () => Line[];
let rationSettings: () => RationRow[];
let recipes: Recipe[];
let dispenseBodies: Record<string, unknown>[];
let settingsBodies: Record<string, unknown>[];
let deletes: string[];

beforeEach(() => {
  dispenseBodies = [];
  settingsBodies = [];
  deletes = [];
  recipes = SEEDED_FLAGS;
  lines = () => [DOES_LATE, MALES];
  rationSettings = () => [];
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  server.use(
    http.get("/api/feeding/plan", () =>
      HttpResponse.json({
        lines: lines(),
        records: [],
        records_total: 0,
        records_limit: 200,
        dispensed_totals: [],
        ration_settings: rationSettings(),
      }),
    ),
    http.get("/api/feeding/recipes", () => HttpResponse.json(catalog(recipes))),
    http.get("/api/feeding/records", () =>
      HttpResponse.json({ records: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.post("/api/feeding/dispense", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      dispenseBodies.push(body);
      return HttpResponse.json(
        {
          id: dispenseBodies.length,
          date: "2026-11-25",
          shift: "MORNING",
          bucket: body.bucket,
          recipe_code: body.recipe_code,
          qty_kg: body.qty_kg,
          created_at: "2026-11-25T05:00:00",
        },
        { status: 201 },
      );
    }),
    http.post("/api/feeding/settings", async ({ request }) => {
      settingsBodies.push((await request.json()) as Record<string, unknown>);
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
});

type User = ReturnType<typeof userEvent.setup>;

async function renderPage(language: "en" | "te" = "en", ready: RegExp | string = /Lactating 60:40|Maintenance 75:25|Fattening 50:50/) {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const user = userEvent.setup();
  renderWithProviders(
    language === "te" ? (
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>
    ) : (
      <FeedingPage />
    ),
  );
  await screen.findAllByText(ready);
  return user;
}

async function openDispense(user: User, recordLabel = "Record dispensing") {
  await user.click(await screen.findByRole("button", { name: recordLabel }));
  return screen.findByRole("dialog");
}

async function pick(user: User, dialog: HTMLElement, index: number, option: string | RegExp) {
  await user.click(within(dialog).getAllByRole("combobox")[index]);
  await user.click(await screen.findByRole("option", { name: option }));
}

async function recipeOptionNames(user: User, dialog: HTMLElement): Promise<string[]> {
  await user.click(within(dialog).getAllByRole("combobox")[2]);
  const names = (await screen.findAllByRole("option")).map((option) => option.textContent ?? "");
  await user.keyboard("{Escape}");
  return names;
}

describe("A. the acidifier confirmation", () => {
  it("drops a ticked confirmation when the ration changes, and asks again", async () => {
    const user = await renderPage();
    const dialog = await openDispense(user);
    await pick(user, dialog, 0, "Recovery");
    await pick(user, dialog, 2, /^Fattening 50:50/);
    await user.click(within(dialog).getByTestId("dispense-acidifier-ack"));
    expect(within(dialog).getByRole("checkbox")).toBeChecked();

    await pick(user, dialog, 2, "Lactating 60:40");
    expect(within(dialog).queryByTestId("dispense-acidifier-warning")).toBeNull();
    await pick(user, dialog, 2, /^Fattening 50:50/);
    expect(within(dialog).getByRole("checkbox")).not.toBeChecked();

    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "3");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    expect(await within(dialog).findByText(ACK_REQUIRED)).toBeInTheDocument();
    expect(dispenseBodies).toEqual([]);
  });

  it("never carries a confirmation into a freshly opened dialog", async () => {
    const user = await renderPage();
    let dialog = await openDispense(user);
    await pick(user, dialog, 0, "Resting");
    await pick(user, dialog, 2, /^Fattening 50:50/);
    await user.click(within(dialog).getByTestId("dispense-acidifier-ack"));
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "2");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0]).toMatchObject({
      bucket: "RESTING",
      recipe_code: "FATTENING_50_50",
      acidifier_acknowledged: true,
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    dialog = await openDispense(user);
    await pick(user, dialog, 0, "Resting");
    await pick(user, dialog, 2, /^Fattening 50:50/);
    expect(within(dialog).getByRole("checkbox")).not.toBeChecked();
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "2");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    expect(await within(dialog).findByText(ACK_REQUIRED)).toBeInTheDocument();
    expect(dispenseBodies).toHaveLength(1);
  });

  it("never carries the finisher from the male kids' pen into a doe pen", async () => {
    const user = await renderPage();
    const dialog = await openDispense(user);
    await pick(user, dialog, 0, "Male kids");
    await pick(user, dialog, 2, "Fattening 50:50");
    // Switching to a doe pen re-picks its planned ration (or none), never
    // keeps the finisher selected.
    await pick(user, dialog, 0, "Pregnancy B");
    expect(within(dialog).getAllByRole("combobox")[2]).toHaveTextContent("Lactating 60:40");
    expect(within(dialog).queryByTestId("dispense-acidifier-warning")).toBeNull();
    await pick(user, dialog, 0, "Male kids");
    await pick(user, dialog, 2, "Fattening 50:50");
    await pick(user, dialog, 0, "Resting");
    expect(within(dialog).getAllByRole("combobox")[2]).not.toHaveTextContent("Fattening");
    expect(within(dialog).queryByTestId("dispense-acidifier-warning")).toBeNull();
  });

  it("sends no acknowledgement for the planned ration of a doe pen", async () => {
    const user = await renderPage();
    const dialog = await openDispense(user);
    await pick(user, dialog, 0, "Pregnancy B");
    await pick(user, dialog, 2, "Lactating 60:40");
    expect(within(dialog).queryByTestId("dispense-acidifier-warning")).toBeNull();
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "5");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0]).toMatchObject({
      bucket: "PREGNANCY_LATE",
      recipe_code: "LACTATING_60_40",
    });
    expect(dispenseBodies[0]).not.toHaveProperty("acidifier_acknowledged");
  });

  it("lets the female kids' pen take the finisher without the doe warning", async () => {
    const user = await renderPage();
    const dialog = await openDispense(user);
    await pick(user, dialog, 0, "Female kids");
    const names = await recipeOptionNames(user, dialog);
    expect(names).toContain("Fattening 50:50");
    expect(names.join(" ")).not.toContain(TAG);
    await pick(user, dialog, 2, "Fattening 50:50");
    expect(within(dialog).queryByTestId("dispense-acidifier-warning")).toBeNull();
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "1");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0]).not.toHaveProperty("acidifier_acknowledged");
  });

  it("tags the finisher and lists it last in every doe bucket", async () => {
    const user = await renderPage();
    const dialog = await openDispense(user);
    for (const bucket of CAUTION) {
      await pick(user, dialog, 0, enumLabel("bucket", bucket, "en"));
      const names = await recipeOptionNames(user, dialog);
      expect(names.at(-1), bucket).toBe(`Fattening 50:50 — ${TAG}`);
      expect(names.filter((name) => name.includes(TAG)), bucket).toHaveLength(1);
    }
  });

  it("follows the API's acidifier flag, not the recipe code", async () => {
    recipes = [
      { code: "FATTENING_50_50", name: "Fattening 50:50", urinary_acidifier: false },
      { code: "LACTATING_60_40", name: "Lactating 60:40", urinary_acidifier: false },
      { code: "CREEP", name: "Creep feed", urinary_acidifier: true },
    ];
    const user = await renderPage();
    const dialog = await openDispense(user);
    await pick(user, dialog, 0, "Recovery");
    const names = await recipeOptionNames(user, dialog);
    expect(names.at(-1)).toBe(`Creep feed — ${TAG}`);
    expect(names).toContain("Fattening 50:50");
    await pick(user, dialog, 2, "Fattening 50:50");
    expect(within(dialog).queryByTestId("dispense-acidifier-warning")).toBeNull();
    await pick(user, dialog, 2, /^Creep feed/);
    expect(within(dialog).getByTestId("dispense-acidifier-warning")).toHaveTextContent(
      "Creep feed contains ammonium chloride",
    );
  });

  it("shows the warning label in the closed ration field too", async () => {
    const user = await renderPage();
    const dialog = await openDispense(user);
    await pick(user, dialog, 0, "Delivery");
    await pick(user, dialog, 2, /^Fattening 50:50/);
    expect(within(dialog).getAllByRole("combobox")[2]).toHaveTextContent(
      `Fattening 50:50 — ${TAG}`,
    );
  });

  it("reads in Telugu: the option tag, the confirmation and its error", async () => {
    const user = await renderPage("te");
    const dialog = await openDispense(user, "మేత నమోదు చేయండి");
    const recovery = enumLabel("bucket", "RECOVERY", "te");
    await pick(user, dialog, 0, recovery);
    const names = await recipeOptionNames(user, dialog);
    expect(names.at(-1)).toBe(
      "Fattening 50:50 — అమ్మోనియం క్లోరైడ్ ఉంది, చూడి లేదా పాలిచ్చే మేకలకు కాదు",
    );
    await pick(user, dialog, 2, /^Fattening 50:50/);
    expect(
      within(dialog).getByRole("checkbox", {
        name: `ఇది నిజంగానే ${recovery} ${TE_PEN.to} పెట్టాం: అయినా నమోదు చేయండి.`,
      }),
    ).not.toBeChecked();
    await user.type(within(dialog).getByLabelText(/పరిమాణం/), "2");
    await user.click(within(dialog).getByRole("button", { name: "నమోదు చేయండి" }));
    expect(
      await within(dialog).findByText("ఈ మేత నమోదు చేయాలంటే నిర్ధారణ పెట్టెను టిక్ చేయండి."),
    ).toBeInTheDocument();
    expect(dialog).not.toHaveTextContent(/ammonium|Tick the/);
    expect(dispenseBodies).toEqual([]);
  });
});

async function openRation(user: User, bucketLabel: string) {
  await user.click(await screen.findByRole("button", { name: `Daily ration — ${bucketLabel}` }));
  return screen.findByRole("dialog");
}

function kgInput(dialog: HTMLElement) {
  return within(dialog).getByLabelText(/kg per head per day/);
}

describe("C. the ration dialog saves only a deliberate change", () => {
  it("pressing Enter on the untouched pre-fill fixes nothing", async () => {
    const user = await renderPage();
    const dialog = await openRation(user, "Pregnancy B");
    expect(kgInput(dialog)).toHaveValue(1.8);
    await user.click(kgInput(dialog));
    await user.keyboard("{Enter}");
    // Give a stray submit every chance to reach the network.
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(settingsBodies).toEqual([]);
    expect(toast.success).not.toHaveBeenCalled();
    expect(within(dialog).getByTestId("ration-unchanged")).toHaveTextContent(
      "Type a new amount to fix this bucket's ration. Until then it stays automatic.",
    );
  });

  it("an emptied entry keeps Save off; an invalid one shows its error and saves nothing", async () => {
    const user = await renderPage();
    const dialog = await openRation(user, "Pregnancy B");
    const save = within(dialog).getByRole("button", { name: "Save" });
    await user.clear(kgInput(dialog));
    expect(save).toBeDisabled();
    await user.type(kgInput(dialog), "0");
    expect(save).toBeEnabled();
    expect(within(dialog).queryByTestId("ration-preview")).toBeNull();
    await user.click(save);
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument();
    expect(settingsBodies).toEqual([]);
  });

  it("a fixed bucket typed back to its own amount has nothing to save", async () => {
    lines = () => [
      {
        ...DOES_LATE,
        kg_per_head: 2.1,
        automatic_kg_per_head: 1.8,
        setting_source: "override",
        setting_kg_per_head: 2.1,
        setting_updated_at: "2026-11-20T05:30:00",
      },
    ];
    const user = await renderPage();
    const dialog = await openRation(user, "Pregnancy B");
    const save = within(dialog).getByRole("button", { name: "Save" });
    expect(kgInput(dialog)).toHaveValue(2.1);
    expect(save).toBeDisabled();
    expect(within(dialog).getByTestId("ration-unchanged")).toHaveTextContent(
      "Type a new amount to change the fixed ration, or reset it to automatic.",
    );
    await user.clear(kgInput(dialog));
    await user.type(kgInput(dialog), "2.4");
    expect(save).toBeEnabled();
    // Already fixed: the preview does not claim saving newly fixes it.
    expect(within(dialog).getByTestId("ration-preview")).not.toHaveTextContent(
      "Saving fixes this bucket's ration",
    );
    await user.clear(kgInput(dialog));
    await user.type(kgInput(dialog), "2.1000");
    expect(save).toBeDisabled();
    expect(settingsBodies).toEqual([]);
  });

  it("a farm with no animals at all still lists its fixed bucket and resets it", async () => {
    lines = () => [];
    rationSettings = () =>
      deletes.includes("DELIVERY")
        ? []
        : [
            {
              bucket: "DELIVERY",
              setting_kg_per_head: 2.2,
              setting_updated_at: "2026-11-24T05:30:00",
              default_kg_per_head: 1.8,
            },
          ];
    const user = await renderPage("en", "Rations set for buckets with no animals today");
    expect(screen.getByTestId("ration-idle-DELIVERY")).toHaveTextContent("Fixed at 2.2 kg/head");
    const dialog = await openRation(user, "Delivery");
    expect(within(dialog).queryByTestId("ration-preview")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Reset to automatic" }));
    await waitFor(() => expect(deletes).toEqual(["DELIVERY"]));
    expect(toast.success).toHaveBeenCalledWith("Delivery is back on the automatic ration.", scoped("feeding:ration"));
    await waitFor(() => expect(screen.queryByTestId("ration-idle")).toBeNull());
    expect(settingsBodies).toEqual([]);
  });

  it("a buck-only BREEDING bucket with a fixed ration can be reset", async () => {
    let fixed = true;
    lines = () => [
      {
        ...BREEDING_BUCKS,
        heads: 1,
        kg_per_head: fixed ? 2.3 : 2.0,
        automatic_kg_per_head: 2.0,
        setting_source: fixed ? "override" : "default",
        setting_kg_per_head: fixed ? 1.8 : null,
        setting_updated_at: fixed ? "2026-11-24T05:30:00" : null,
      },
    ];
    server.use(
      http.delete("/api/feeding/settings/:bucket", ({ params }) => {
        deletes.push(String(params.bucket));
        fixed = false;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const user = await renderPage();
    const dialog = await openRation(user, "Breeding");
    expect(kgInput(dialog)).toHaveValue(1.8);
    expect(within(dialog).getByRole("button", { name: "Save" })).toBeDisabled();
    await user.click(within(dialog).getByRole("button", { name: "Reset to automatic" }));
    await waitFor(() => expect(deletes).toEqual(["BREEDING"]));
    expect(toast.success).toHaveBeenCalledWith("Breeding is back on the automatic ration (1 head).", scoped("feeding:ration"));
    expect(settingsBodies).toEqual([]);
  });

  it("does not list a fixed bucket twice when it has animals today", async () => {
    lines = () => [
      {
        ...DOES_LATE,
        kg_per_head: 2.0,
        setting_source: "override",
        setting_kg_per_head: 2.0,
        setting_updated_at: "2026-11-24T05:30:00",
      },
      MALES,
    ];
    rationSettings = () => [
      {
        bucket: "PREGNANCY_LATE",
        setting_kg_per_head: 2.0,
        setting_updated_at: "2026-11-24T05:30:00",
        default_kg_per_head: 1.8,
      },
    ];
    await renderPage();
    expect(
      await screen.findByRole("button", { name: "Daily ration — Pregnancy B" }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Daily ration — Pregnancy B" })).toHaveLength(1);
    expect(screen.queryByTestId("ration-idle")).toBeNull();
  });
});

describe("D. toasts and scope copy", () => {
  it("counts the does on a BREEDING save and says what the bucks really get", async () => {
    lines = () => [BREEDING_DOES, BREEDING_BUCKS];
    const user = await renderPage();
    const dialog = await openRation(user, "Breeding");
    expect(dialog).toHaveTextContent(
      "Bucks get this amount plus their 0.5 kg breeding-season supplement.",
    );
    await user.clear(kgInput(dialog));
    await user.type(kgInput(dialog), "1.4");
    const rows = within(dialog).getAllByTestId("ration-preview-line");
    expect(rows.map((row) => row.textContent)).toEqual([
      "Maintenance 75:25 (Female): 10 head × 1.5 → 1.4 kg",
      "Maintenance 75:25 (Male): 2 head × 2.0 → 1.9 kg",
    ]);
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(settingsBodies).toEqual([{ bucket: "BREEDING", daily_kg_per_head: 1.4 }]),
    );
    expect(toast.success).toHaveBeenCalledWith(
      "Saved: Breeding is fixed at 1.4 kg/head (10 head). Bucks (2) get 1.9 kg/head with their breeding-season supplement.",
      scoped("feeding:ration"),
    );
  });

  it("says the same in Telugu, with the bucks counted apart", async () => {
    lines = () => [BREEDING_DOES, BREEDING_BUCKS];
    const user = await renderPage("te");
    const breeding = enumLabel("bucket", "BREEDING", "te");
    await user.click(await screen.findByRole("button", { name: `రోజువారీ మేత — ${breeding}` }));
    const dialog = await screen.findByRole("dialog");
    const input = within(dialog).getByLabelText("రోజుకు ఒక్క మేకకు కిలోలు *");
    await user.clear(input);
    await user.type(input, "1.4");
    await user.click(within(dialog).getByRole("button", { name: "సేవ్ చేయండి" }));
    await waitFor(() => expect(settingsBodies).toHaveLength(1));
    expect(toast.success).toHaveBeenCalledWith(
      `సేవ్ అయింది: ఇకపై ${breeding} ${TE_PEN.in} ఒక్కో మేకకు రోజుకు 1.4 కిలో (మేకల సంఖ్య 10). మేకపోతులకు (సంఖ్య 2) సంభోగ కాలం అదనపు దాణాతో కలిపి ఒక్కోదానికి 1.9 కిలో.`,
      scoped("feeding:ration"),
    );
    const [message] = vi.mocked(toast.success).mock.calls[0] as [string];
    expect(message).not.toMatch(/[A-Za-z]/);
  });

  it("tells the nursing pen that kids on creep are not included, in both languages", async () => {
    lines = () => [RECOVERY_DOES, RECOVERY_CREEP];
    const user = await renderPage();
    const dialog = await openRation(user, "Recovery");
    expect(dialog).toHaveTextContent(
      "Fixes one daily amount for every animal in Recovery. Kids still with their mothers are not included: their creep feed keeps following the age ramp.",
    );
    // feeding-fu-02: only the automatic status names "adult or weaned"
    // animals (none weighed yet); the scope and the rest never say "adult".
    const withoutStatus = dialog.cloneNode(true) as HTMLElement;
    withoutStatus.querySelector('[data-testid="ration-status"]')?.remove();
    expect(withoutStatus.textContent).not.toMatch(/adult/i);
    await user.clear(kgInput(dialog));
    await user.type(kgInput(dialog), "2.2");
    // The creep line is not part of the preview: it never changes.
    const rows = within(dialog).getAllByTestId("ration-preview-line");
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent("5 head × 1.95 → 2.2 kg");
  });

  it("the nursing pen's scope reads naturally in Telugu", async () => {
    lines = () => [RECOVERY_DOES, RECOVERY_CREEP];
    const user = await renderPage("te");
    const recovery = enumLabel("bucket", "RECOVERY", "te");
    await user.click(await screen.findByRole("button", { name: `రోజువారీ మేత — ${recovery}` }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(
      `${recovery} ${TE_PEN.in} ఉన్న ప్రతి మేకకు రోజూ ఒకే మోతాదులో మేత పెడతారు.`,
    );
    expect(dialog).toHaveTextContent(
      "తల్లి దగ్గర ఉన్న పిల్లలకు ఇది వర్తించదు: వాటి క్రీప్ దాణా వయసు ప్రకారమే పెరుగుతుంది.",
    );
    expect(dialog).not.toHaveTextContent(`${recovery}లో`);
  });

  it("lists an idle bucket's archived value in Telugu", async () => {
    rationSettings = () => [
      {
        bucket: "FEMALE_KIDS",
        archived_setting_kg_per_head: 0.9,
        archived_setting_at: "2026-11-25T00:00:00",
        default_kg_per_head: 0.85,
      },
    ];
    await renderPage("te");
    const idle = await screen.findByTestId("ration-idle");
    expect(idle).toHaveTextContent(`ఈ రోజు మేకలు లేని ${TE_PEN.ofMany} మేత మోతాదులు`);
    expect(screen.getByTestId("ration-idle-FEMALE_KIDS")).toHaveTextContent(
      `${enumLabel("bucket", "FEMALE_KIDS", "te")}పాత మోతాదు ఒక్కో మేకకు 0.9 కిలో (ఇప్పుడు వర్తించదు)`,
    );
    expect(idle).not.toHaveTextContent(/Archived|Rations set/);
  });
});
