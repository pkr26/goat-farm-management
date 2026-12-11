/**
 * feeding-fu-02 on the feeding page.
 *
 * 5. "Now automatic" said "No animal here has a recorded weight" whenever no
 *    adult line was weighed, which is false when the only weighed animal is
 *    a kid still on creep feed (its weight never prices the doe line).
 * 6. The empty-bucket list implied an archived ration applies to the animals
 *    that arrive; only a fixed one does, an archived one only once restored.
 * 8. With the recipe catalog down the page knows no acidifier recipe, so a
 *    doe-pen dispense of the ammonium-chloride finisher went out without the
 *    confirmation; the API's 422 then told the feeder to tick a checkbox the
 *    dialog did not show. The refusal now brings the confirmation up and the
 *    ticked resubmit sends `acidifier_acknowledged`.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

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

// The plan the API serves for an unweighed nursing doe and her weighed
// 30-day kid: the kid is on the creep line (never weight-priced, so it
// carries no mean weight) and the doe line, priced on the does alone, has
// no weighed animal — it is on the standard amount.
const RECOVERY_DOE = line({
  bucket: "RECOVERY",
  recipe_code: "LACTATING_60_40",
  recipe_name: "Lactating 60:40",
  heads: 1,
  kg_per_head: 1.9,
  recipe_dm_pct: 66.12,
});
const RECOVERY_KID_30D = line({
  bucket: "RECOVERY",
  recipe_code: "CREEP",
  recipe_name: "Creep feed",
  segment: "CREEP_BAND",
  creep_band: "14–30 d",
  heads: 1,
  kg_per_head: 0.1,
  recipe_dm_pct: 90,
  editable: false,
});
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

const STATUS_AUTOMATIC_EN =
  "Now automatic: the standard amount for this bucket, on a dry-matter basis. No animal 60 days or older has been weighed here yet.";
const STATUS_AUTOMATIC_TE =
  "ఇప్పుడు ఆటోమేటిక్: ఈ దొడ్డికి ఉన్న మామూలు మోతాదు, పొడి పదార్థం లెక్కతో. ఇక్కడ 60 రోజులు నిండిన ఏ మేకకూ ఇంకా బరువు తూచలేదు.";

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

beforeEach(() => {
  dispenseBodies = [];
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
    http.get("/api/feeding/recipes", () =>
      HttpResponse.json({ recipes: [], allocation: [], acidifier_caution_buckets: [] }),
    ),
    http.get("/api/feeding/records", () =>
      HttpResponse.json({ records: [], total: 0, limit: 50, offset: 0 }),
    ),
  );
});

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

// services/feeding.py ACIDIFIER_FOR_DOES_DETAIL, byte-exact.
const ACIDIFIER_FOR_DOES_DETAIL =
  "This ration contains ammonium chloride (a urine acidifier for male kids) and this bucket can hold pregnant or lactating does, who must not be fed it. If it was really fed, record it again with acidifier_acknowledged set to true.";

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
  await screen.findAllByText(/Lactating 60:40|Fattening 50:50|Creep feed/);
  return user;
}

describe("5. the automatic status never denies a weighed kid", () => {
  it("an unweighed nursing doe with a weighed 30-day kid reads the new copy", async () => {
    lines = () => [RECOVERY_DOE, RECOVERY_KID_30D];
    const user = await renderPage();
    await user.click(await screen.findByRole("button", { name: "Daily ration — Recovery" }));
    const dialog = await screen.findByRole("dialog");
    const status = within(dialog).getByTestId("ration-status");
    expect(status).toHaveAttribute("data-fixed", "false");
    expect(status).toHaveTextContent(STATUS_AUTOMATIC_EN);
    expect(status).not.toHaveTextContent(/No animal here has a recorded weight/);
  });

  it("reads the same in Telugu", async () => {
    lines = () => [RECOVERY_DOE, RECOVERY_KID_30D];
    const user = await renderPage("te");
    const open = (await screen.findAllByTestId("ration-edit-RECOVERY"))[0];
    await user.click(open);
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByTestId("ration-status")).toHaveTextContent(STATUS_AUTOMATIC_TE);
  });
});

describe("6. the empty-bucket list says an archived ration applies only once restored", () => {
  beforeEach(() => {
    rationSettings = () => [
      {
        bucket: "FOUNDATION",
        archived_setting_kg_per_head: 1.05,
        archived_setting_at: "2026-11-25T00:00:00",
        default_kg_per_head: 1.05,
      },
    ];
  });

  it("in English", async () => {
    await renderPage();
    expect(await screen.findByTestId("ration-idle")).toHaveTextContent(
      "These buckets are not on today's plan. A fixed ration here applies to the animals that arrive; an archived one applies only if you restore it. Check, reset or restore it here.",
    );
  });

  it("in Telugu", async () => {
    await renderPage("te");
    expect(await screen.findByTestId("ration-idle")).toHaveTextContent(
      "ఈ దొడ్లు ఈ రోజు ప్లాన్‌లో లేవు. ఇక్కడ నిర్ణయించిన మోతాదు కొత్తగా వచ్చే మేకలకు వర్తిస్తుంది; పాత (ఆర్కైవ్ చేసిన) మోతాదు మీరు మళ్లీ వాడితేనే వర్తిస్తుంది. ఇక్కడే సరిచూడండి, ఆటోమేటిక్‌కు మార్చండి లేదా మళ్లీ వాడండి.",
    );
  });
});

async function pick(
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
  index: number,
  option: string | RegExp,
) {
  await user.click(within(dialog).getAllByRole("combobox")[index]);
  await user.click(await screen.findByRole("option", { name: option }));
}

describe("8. the API's acidifier refusal brings up the confirmation when the catalog is down", () => {
  beforeEach(() => {
    server.use(
      http.get("/api/feeding/recipes", () =>
        HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 }),
      ),
      http.post("/api/feeding/dispense", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        dispenseBodies.push(body);
        if (body.acidifier_acknowledged !== true) {
          return HttpResponse.json(
            { detail: ACIDIFIER_FOR_DOES_DETAIL, code: "VALIDATION_ERROR" },
            { status: 422 },
          );
        }
        return HttpResponse.json(
          {
            id: 1,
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
    );
  });

  it("shows the checkbox after the 422 and the ticked resubmit is recorded", async () => {
    const user = await renderPage();
    // The catalog failed: the page says so and knows no acidifier recipe.
    await screen.findByText(/Could not load the recipe catalog/);
    await user.click(await screen.findByRole("button", { name: "Record dispensing" }));
    const dialog = await screen.findByRole("dialog");
    await pick(user, dialog, 0, "Pregnancy B");
    await pick(user, dialog, 2, "Fattening 50:50");
    expect(within(dialog).queryByTestId("dispense-acidifier-warning")).toBeNull();
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "4");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));

    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0]).not.toHaveProperty("acidifier_acknowledged");
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    // The toast asks for the tick, and the box it names is now there.
    const warning = await within(dialog).findByTestId("dispense-acidifier-warning");
    expect(warning).toHaveTextContent(
      "Fattening 50:50 contains ammonium chloride, a urine acidifier meant for male kids. Pregnancy B can hold pregnant or nursing does, and they must not eat it.",
    );
    const ack = within(dialog).getByRole("checkbox", {
      name: "It was really fed to Pregnancy B: record it anyway.",
    });
    expect(ack).not.toBeChecked();

    // Unticked, the resubmit is held in the dialog.
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    expect(
      await within(dialog).findByText("Tick the confirmation to record this feed."),
    ).toBeInTheDocument();
    expect(dispenseBodies).toHaveLength(1);

    await user.click(ack);
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(2));
    expect(dispenseBodies[1]).toMatchObject({
      bucket: "PREGNANCY_LATE",
      recipe_code: "FATTENING_50_50",
      qty_kg: 4,
      acidifier_acknowledged: true,
    });
    await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("asks again for a different pen, and not for the male kids' pen", async () => {
    const user = await renderPage();
    await user.click(await screen.findByRole("button", { name: "Record dispensing" }));
    const dialog = await screen.findByRole("dialog");
    await pick(user, dialog, 0, "Pregnancy B");
    await pick(user, dialog, 2, "Fattening 50:50");
    await user.type(within(dialog).getByLabelText(/Quantity \(kg\)/), "4");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await within(dialog).findByTestId("dispense-acidifier-warning");
    await user.click(within(dialog).getByRole("checkbox"));

    // Another pen: the confirmation covers one pen and ration only.
    await pick(user, dialog, 0, "Male kids");
    await pick(user, dialog, 2, "Fattening 50:50");
    expect(within(dialog).queryByTestId("dispense-acidifier-warning")).toBeNull();
    // Back to the refused pen: asked again, unticked. feeding-fu-04: the
    // refused ration's option carries the acidifier tag there.
    await pick(user, dialog, 0, "Pregnancy B");
    await pick(user, dialog, 2, "Fattening 50:50 — contains ammonium chloride, not for does");
    expect(within(dialog).getByRole("checkbox")).not.toBeChecked();
  });
});
