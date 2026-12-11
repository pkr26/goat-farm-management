/**
 * Wave-1 follow-ups on the feeding page.
 *
 * A. The ammonium-chloride finisher could be recorded as dispensed to a doe
 *    pen with no warning: the dispense dialog offered every recipe for every
 *    bucket. For a bucket that may hold pregnant or lactating does, acidifier
 *    rations now go last with a warning label; choosing one shows a
 *    prominent warning and a required confirmation that is sent as
 *    `acidifier_acknowledged`.
 * C. The ration dialog: Save on the untouched pre-fill silently fixed an
 *    automatic bucket (and, on QUARANTINE, the stover line at the TMR kg);
 *    Reset kept a typed draft; a fixed or archived ration of a bucket with no
 *    animals today (or only bucks) could not be reset or restored.
 * D. Copy: the scope said "every adult animal" on kid pens, the toasts
 *    counted bucks as getting the typed amount, "now automatic" claimed
 *    body-weight planning on unweighed pens, and the Telugu glued "లో" to
 *    plural bucket names and used plurals for one.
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
const STOVER = line({
  bucket: "QUARANTINE",
  recipe_code: "DRY_ROUGHAGE_ONLY",
  recipe_name: "Dry roughage only",
  heads: 3,
  kg_per_head: 0.85,
  recipe_dm_pct: 88,
});
const QUARANTINE_TMR = line({
  bucket: "QUARANTINE",
  recipe_code: "MAINTENANCE_75_25",
  recipe_name: "Maintenance 75:25",
  heads: 5,
  kg_per_head: 1.25,
});
const BUCK_ONLY = line({
  bucket: "BREEDING",
  recipe_code: "MAINTENANCE_75_25",
  segment: "MALE",
  heads: 1,
  kg_per_head: 2.0,
  automatic_kg_per_head: 2.0,
  supplement_kg: 0.5,
  editable: false,
  note: "includes 0.5 kg breeding-season supplement",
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

const CATALOG = {
  recipes: [
    {
      id: 1,
      code: "FATTENING_50_50",
      name: "Fattening 50:50",
      description: null,
      lines: [],
      urinary_acidifier: true,
    },
    {
      id: 2,
      code: "LACTATING_60_40",
      name: "Lactating 60:40",
      description: null,
      lines: [],
      urinary_acidifier: false,
    },
  ],
  allocation: [],
  acidifier_caution_buckets: CAUTION,
};

type RationRow = {
  bucket: string;
  setting_kg_per_head?: number | null;
  setting_updated_at?: string | null;
  archived_setting_kg_per_head?: number | null;
  archived_setting_at?: string | null;
  default_kg_per_head: number;
  supplement_kg?: number | null;
};

let lines: () => Line[];
let rationSettings: () => RationRow[];
let dispenseBodies: Record<string, unknown>[];
let settingsBodies: Record<string, unknown>[];
let deletes: string[];

beforeEach(() => {
  dispenseBodies = [];
  settingsBodies = [];
  deletes = [];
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
    http.get("/api/feeding/recipes", () => HttpResponse.json(CATALOG)),
    http.get("/api/feeding/records", () =>
      HttpResponse.json({ records: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.post("/api/feeding/dispense", async ({ request }) => {
      dispenseBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(
        {
          id: dispenseBodies.length,
          date: "2026-11-25",
          shift: "MORNING",
          bucket: "PREGNANCY_LATE",
          recipe_code: "FATTENING_50_50",
          qty_kg: 4,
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

async function renderPage(language: "en" | "te" = "en") {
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
  await screen.findAllByText(/Lactating 60:40|Maintenance 75:25|Dry roughage only|Fattening 50:50/);
  return user;
}

async function openDispense(user: ReturnType<typeof userEvent.setup>, recordLabel = "Record dispensing") {
  await user.click(await screen.findByRole("button", { name: recordLabel }));
  return screen.findByRole("dialog");
}

async function pick(
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
  index: number,
  option: string | RegExp,
) {
  await user.click(within(dialog).getAllByRole("combobox")[index]);
  await user.click(await screen.findByRole("option", { name: option }));
}

describe("A. the ammonium-chloride finisher and does", () => {
  it("lists the acidifier ration last, with a warning label, for a doe bucket", async () => {
    const user = await renderPage();
    const dialog = await openDispense(user);
    await pick(user, dialog, 0, "Pregnancy B");
    await user.click(within(dialog).getAllByRole("combobox")[2]);
    const options = await screen.findAllByRole("option");
    const names = options.map((option) => option.textContent ?? "");
    expect(names.at(-1)).toBe("Fattening 50:50 — contains ammonium chloride, not for does");
    expect(names.indexOf("Lactating 60:40")).toBeLessThan(names.length - 1);
    expect(options.at(-1)).toHaveAttribute("data-acidifier", "true");
  });

  it("warns, requires the confirmation and sends it for a doe bucket", async () => {
    const user = await renderPage();
    const dialog = await openDispense(user);
    await pick(user, dialog, 0, "Pregnancy B");
    expect(within(dialog).queryByTestId("dispense-acidifier-warning")).toBeNull();
    await pick(user, dialog, 2, /^Fattening 50:50/);
    const warning = within(dialog).getByTestId("dispense-acidifier-warning");
    expect(warning).toHaveAttribute("role", "alert");
    expect(warning).toHaveAttribute("data-tone", "destructive");
    expect(warning).toHaveTextContent(
      "Fattening 50:50 contains ammonium chloride, a urine acidifier meant for male kids. Pregnancy B can hold pregnant or nursing does, and they must not eat it.",
    );
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "4");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    expect(
      await within(dialog).findByText("Tick the confirmation to record this feed."),
    ).toBeInTheDocument();
    expect(dispenseBodies).toEqual([]);

    const ack = within(dialog).getByRole("checkbox", {
      name: "It was really fed to Pregnancy B: record it anyway.",
    });
    await user.click(ack);
    expect(within(dialog).queryByText("Tick the confirmation to record this feed.")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0]).toMatchObject({
      bucket: "PREGNANCY_LATE",
      recipe_code: "FATTENING_50_50",
      qty_kg: 4,
      acidifier_acknowledged: true,
    });
  });

  it("needs no confirmation in the male kids' pen and sends no acknowledgement", async () => {
    const user = await renderPage();
    const dialog = await openDispense(user);
    await pick(user, dialog, 0, "Male kids");
    await user.click(within(dialog).getAllByRole("combobox")[2]);
    const names = (await screen.findAllByRole("option")).map((option) => option.textContent);
    expect(names).toContain("Fattening 50:50");
    expect(names.join(" ")).not.toContain("ammonium chloride");
    await user.click(screen.getByRole("option", { name: "Fattening 50:50" }));
    expect(within(dialog).queryByTestId("dispense-acidifier-warning")).toBeNull();
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "4");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0]).toMatchObject({ bucket: "MALE_KIDS", recipe_code: "FATTENING_50_50" });
    expect(dispenseBodies[0]).not.toHaveProperty("acidifier_acknowledged");
  });

  it("drops a confirmation when the bucket changes", async () => {
    const user = await renderPage();
    const dialog = await openDispense(user);
    await pick(user, dialog, 0, "Recovery");
    await pick(user, dialog, 2, /^Fattening 50:50/);
    await user.click(within(dialog).getByRole("checkbox"));
    expect(within(dialog).getByRole("checkbox")).toBeChecked();
    await pick(user, dialog, 0, "Delivery");
    await pick(user, dialog, 2, /^Fattening 50:50/);
    expect(within(dialog).getByRole("checkbox")).not.toBeChecked();
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "2");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    expect(
      await within(dialog).findByText("Tick the confirmation to record this feed."),
    ).toBeInTheDocument();
    expect(dispenseBodies).toEqual([]);
  });

  it("translates the server's refusal for the Telugu crew", async () => {
    server.use(
      http.post("/api/feeding/dispense", () =>
        HttpResponse.json(
          {
            detail:
              "This ration contains ammonium chloride (a urine acidifier for male kids) and this bucket can hold pregnant or lactating does, who must not be fed it. If it was really fed, record it again with acidifier_acknowledged set to true.",
            code: "VALIDATION_ERROR",
          },
          { status: 422 },
        ),
      ),
    );
    const user = await renderPage("te");
    const dialog = await openDispense(user, "మేత నమోదు చేయండి");
    const lateLabel = enumLabel("bucket", "PREGNANCY_LATE", "te");
    await pick(user, dialog, 0, lateLabel);
    await pick(user, dialog, 2, /^Fattening 50:50/);
    const warning = within(dialog).getByTestId("dispense-acidifier-warning");
    expect(warning).toHaveTextContent(
      `జాగ్రత్త: Fattening 50:50 మేతలో అమ్మోనియం క్లోరైడ్ ఉంది — ఇది మగ పిల్లల్లో మూత్రంలో రాళ్లు రాకుండా వేసేది. ${lateLabel} ${TE_PEN.in} చూడి మేకలు లేదా పాలిచ్చే మేకలు ఉండొచ్చు`,
    );
    expect(warning).not.toHaveTextContent(/ammonium|pregnant|does/);
    await user.click(within(dialog).getByRole("checkbox"));
    await user.type(within(dialog).getByLabelText(/పరిమాణం/), "4");
    await user.click(within(dialog).getByRole("button", { name: "నమోదు చేయండి" }));
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        `నమోదు కాలేదు: ఈ మేతలో అమ్మోనియం క్లోరైడ్ ఉంది, ఈ ${TE_PEN.in} చూడి మేకలు లేదా పాలిచ్చే మేకలు ఉండొచ్చు. నిజంగానే పెట్టి ఉంటే, నిర్ధారణ పెట్టెను టిక్ చేసి మళ్లీ నమోదు చేయండి.`,
        scoped("feeding:dispense"),
      ),
    );
  });
});

/** The dialog's text without one of its parts. */
function textOutside(container: HTMLElement, part: HTMLElement): string {
  const copy = container.cloneNode(true) as HTMLElement;
  copy.querySelector(`[data-testid="${part.dataset.testid}"]`)?.remove();
  return copy.textContent ?? "";
}

async function openRation(user: ReturnType<typeof userEvent.setup>, bucketLabel: string) {
  await user.click(await screen.findByRole("button", { name: `Daily ration — ${bucketLabel}` }));
  return screen.findByRole("dialog");
}

function kgInput(dialog: HTMLElement) {
  return within(dialog).getByLabelText(/kg per head per day/);
}

describe("C. the ration dialog never fixes a bucket by accident", () => {
  it("keeps Save off on the untouched pre-fill and shows what changes once typed", async () => {
    lines = () => [STOVER, QUARANTINE_TMR];
    const user = await renderPage();
    const dialog = await openRation(user, "Quarantine");
    expect(kgInput(dialog)).toHaveValue(1.25);
    const save = within(dialog).getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    expect(within(dialog).queryByTestId("ration-preview")).toBeNull();
    await user.click(save);
    expect(settingsBodies).toEqual([]);

    await user.clear(kgInput(dialog));
    await user.type(kgInput(dialog), "0.85");
    expect(save).toBeEnabled();
    const preview = within(dialog).getByTestId("ration-preview");
    expect(preview).toHaveTextContent(
      "Saving fixes this bucket's ration at the amount you typed: these lines stop following the automatic ration until you reset it.",
    );
    // One kg goes to both the stover and the TMR line: the dialog says so.
    expect(within(preview).getByTestId("ration-preview-same-kg")).toHaveTextContent(
      "Every line below gets the same kg as fed, whichever mix it eats.",
    );
    const rows = within(preview).getAllByTestId("ration-preview-line");
    expect(rows.map((row) => row.getAttribute("data-change"))).toEqual(["none", "decrease"]);
    expect(rows[0]).toHaveTextContent("Dry roughage only (all animals): 3 head × 0.85 kg — no change");
    expect(rows[1]).toHaveTextContent("Maintenance 75:25 (all animals): 5 head × 1.25 → 0.85 kg");

    // Back to the pre-fill: nothing to save again.
    await user.clear(kgInput(dialog));
    await user.type(kgInput(dialog), "1.25");
    expect(save).toBeDisabled();
  });

  it("reset drops a typed draft even when the automatic amount equals the old fixed one", async () => {
    let fixedKg: number | null = 1.6;
    const fixedLine = () =>
      line({
        bucket: "RESTING",
        recipe_code: "MAINTENANCE_75_25",
        heads: 4,
        kg_per_head: fixedKg ?? 1.6,
        automatic_kg_per_head: 1.6,
        setting_source: fixedKg == null ? "default" : "override",
        setting_kg_per_head: fixedKg,
        setting_updated_at: fixedKg == null ? null : "2026-11-24T05:30:00",
      });
    lines = () => [fixedLine()];
    server.use(
      http.delete("/api/feeding/settings/:bucket", ({ params }) => {
        deletes.push(String(params.bucket));
        fixedKg = null;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const user = await renderPage();
    let dialog = await openRation(user, "Resting");
    await user.clear(kgInput(dialog));
    await user.type(kgInput(dialog), "2.2");
    await user.click(within(dialog).getByRole("button", { name: "Reset to automatic" }));
    await waitFor(() => expect(deletes).toEqual(["RESTING"]));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(screen.queryAllByTestId("ration-fixed")).toHaveLength(0));
    dialog = await openRation(user, "Resting");
    expect(kgInput(dialog)).toHaveValue(1.6);
    expect(within(dialog).getByRole("button", { name: "Save" })).toBeDisabled();
    expect(settingsBodies).toEqual([]);
  });

  it("lists a fixed bucket with no animals today and resets it", async () => {
    rationSettings = () =>
      deletes.includes("PREGNANCY_EARLY")
        ? []
        : [
            {
              bucket: "PREGNANCY_EARLY",
              setting_kg_per_head: 1.9,
              setting_updated_at: "2026-11-24T05:30:00",
              default_kg_per_head: 1.6,
            },
          ];
    const user = await renderPage();
    const idle = await screen.findByTestId("ration-idle-PREGNANCY_EARLY");
    expect(idle).toHaveTextContent("Pregnancy A");
    expect(idle).toHaveTextContent("Fixed at 1.9 kg/head");
    expect(screen.getByTestId("ration-idle")).toHaveTextContent(
      "Rations set for buckets with no animals today",
    );
    const dialog = await openRation(user, "Pregnancy A");
    expect(kgInput(dialog)).toHaveValue(1.9);
    expect(dialog).toHaveTextContent("Now fixed by the farm at 1.9 kg/head since 24 Nov 2026.");
    await user.click(within(dialog).getByRole("button", { name: "Reset to automatic" }));
    await waitFor(() => expect(deletes).toEqual(["PREGNANCY_EARLY"]));
    expect(toast.success).toHaveBeenCalledWith("Pregnancy A is back on the automatic ration.", scoped("feeding:ration"));
    await waitFor(() => expect(screen.queryByTestId("ration-idle")).toBeNull());
  });

  it("restores an archived value of an empty bucket, even when it equals the default", async () => {
    rationSettings = () => [
      {
        bucket: "FOUNDATION",
        archived_setting_kg_per_head: 1.05,
        archived_setting_at: "2026-11-25T00:00:00",
        default_kg_per_head: 1.05,
      },
    ];
    const user = await renderPage();
    expect(await screen.findByTestId("ration-idle-FOUNDATION")).toHaveTextContent(
      "Archived 1.05 kg/head (not applied)",
    );
    const dialog = await openRation(user, "Foundation");
    expect(kgInput(dialog)).toHaveValue(1.05);
    expect(within(dialog).getByRole("button", { name: "Save" })).toBeDisabled();
    await user.click(within(dialog).getByRole("button", { name: "Use 1.05 kg again" }));
    expect(within(dialog).getByRole("button", { name: "Save" })).toBeEnabled();
    expect(within(dialog).getByTestId("ration-preview")).toHaveTextContent(
      "No animals in Foundation today: the amount applies to the animals that arrive.",
    );
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(settingsBodies).toEqual([{ bucket: "FOUNDATION", daily_kg_per_head: 1.05 }]),
    );
    expect(toast.success).toHaveBeenCalledWith("Saved: Foundation is fixed at 1.05 kg/head.", scoped("feeding:ration"));
  });

  it("offers a buck-only bucket's archived value back, and says what the bucks get", async () => {
    lines = () => [
      { ...BUCK_ONLY, archived_setting_kg_per_head: 2.0, archived_setting_at: "2026-11-25T00:00:00" },
    ];
    const user = await renderPage();
    const dialog = await openRation(user, "Breeding");
    expect(within(dialog).getByTestId("ration-archived")).toHaveTextContent(
      "Before this update the farm had 2.0 kg/head fixed here.",
    );
    await user.click(within(dialog).getByRole("button", { name: "Use 2.0 kg again" }));
    expect(within(dialog).getByTestId("ration-preview-line")).toHaveTextContent(
      "Maintenance 75:25 (Male): 1 head × 2.0 → 2.5 kg",
    );
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(settingsBodies).toEqual([{ bucket: "BREEDING", daily_kg_per_head: 2 }]),
    );
    expect(toast.success).toHaveBeenCalledWith(
      "Saved: Breeding is fixed at 2.0 kg/head. Bucks (1) get 2.5 kg/head with their breeding-season supplement.",
      scoped("feeding:ration"),
    );
  });
});

describe("D. accurate scope and status copy", () => {
  it("never calls weaned kids adults, and says when nothing is weighed", async () => {
    const user = await renderPage();
    const dialog = await openRation(user, "Male kids");
    expect(dialog).toHaveTextContent("Fixes one daily amount for every animal in Male kids.");
    // feeding-fu-02: nothing outside the status says "adult". feeding-fu-04:
    // the status names animals 60 days or older (the age the line's mean
    // weight counts from), none of them weighed yet.
    const status = within(dialog).getByTestId("ration-status");
    expect(textOutside(dialog, status)).not.toMatch(/adult/i);
    expect(status).toHaveTextContent(
      "Now automatic: the standard amount for this bucket, on a dry-matter basis. No animal 60 days or older has been weighed here yet.",
    );
  });

  it("says weighed lines follow their mean weight", async () => {
    lines = () => [
      { ...DOES_LATE, basis: "weight", mean_weight_kg: 34, dmi_target_kg_per_head: 1.19 },
    ];
    const user = await renderPage();
    const dialog = await openRation(user, "Pregnancy B");
    expect(within(dialog).getByTestId("ration-status")).toHaveTextContent(
      "Now automatic, on a dry-matter basis: lines with weighed animals follow their mean body weight",
    );
  });

  it("reads correctly in Telugu for a plural bucket name and a single head", async () => {
    lines = () => [{ ...MALES, heads: 1, daily_kg: 0.85, shifts: shifts(0.85) }];
    const user = await renderPage("te");
    const maleKids = enumLabel("bucket", "MALE_KIDS", "te");
    const open = await screen.findByRole("button", { name: `రోజువారీ మేత — ${maleKids}` });
    // WCAG 2.5.3: the accessible name contains the visible label.
    expect(open.textContent).toBe("రోజువారీ మేత");
    expect(open.getAttribute("aria-label")).toContain(open.textContent ?? "");
    await user.click(open);
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(
      `${maleKids} ${TE_PEN.in} ఉన్న ప్రతి మేకకు రోజూ ఒకే మోతాదులో మేత పెడతారు.`,
    );
    // No locative glued onto the plural bucket name ("మగ పిల్లలులో").
    expect(dialog).not.toHaveTextContent(`${maleKids}లో`);
    // feeding-fu-02: only the status names "పెద్ద మేక" (none weighed yet).
    expect(textOutside(dialog, within(dialog).getByTestId("ration-status"))).not.toContain(
      "పెద్ద మేక",
    );
    const input = within(dialog).getByLabelText("రోజుకు ఒక్క మేకకు కిలోలు *");
    await user.clear(input);
    await user.type(input, "1");
    const preview = within(dialog).getByTestId("ration-preview");
    expect(preview).toHaveTextContent("ఒక్కో మేకకు 0.85 → 1.0 కిలో (మేకల సంఖ్య 1)");
    expect(preview).not.toHaveTextContent("1 మేకలు");
    await user.click(within(dialog).getByRole("button", { name: "సేవ్ చేయండి" }));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        `సేవ్ అయింది: ఇకపై ${maleKids} ${TE_PEN.in} ఒక్కో మేకకు రోజుకు 1.0 కిలో (మేకల సంఖ్య 1).`,
        scoped("feeding:ration"),
      ),
    );
  });
});
