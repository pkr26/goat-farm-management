/**
 * feeding-fu-02, independent tester: the feeding page.
 *
 * 5. "Now automatic" copy: shown only while no adult or weaned line is
 *    weighed (weaned male kids, a weighed orphan kid); a weighed line and a
 *    fixed ration keep their own sentences. English and Telugu.
 * 6. The empty-bucket list: a fixed ration applies to arrivals, an archived
 *    one only once restored. English and Telugu, with both kinds of row.
 * 8. The API's ammonium-chloride refusal (422 ACIDIFIER_FOR_DOES_DETAIL)
 *    brings up the warning and confirmation when the dialog could not know:
 *    - a correction (Correct entry) with the recipe catalog down;
 *    - a stale catalog that does not flag the ration;
 *    - in Telugu;
 *    - the acknowledged retry is a NEW request (own Idempotency-Key) whose
 *      body is the refused one plus `acidifier_acknowledged: true`;
 *    - a different 422 never brings the checkbox up, and an unrelated
 *      ration's body never carries the field;
 *    - once refused, the pair asks for the tick again on the next entry.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { farmToday } from "@/lib/format";
import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { server, TEST_USER } from "@/test/msw-server";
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

// backend services/feeding.py ACIDIFIER_FOR_DOES_DETAIL, byte-exact.
const ACIDIFIER_DETAIL =
  "This ration contains ammonium chloride (a urine acidifier for male kids) and this bucket can hold pregnant or lactating does, who must not be fed it. If it was really fed, record it again with acidifier_acknowledged set to true.";

const NEW_AUTOMATIC_EN =
  "Now automatic: the standard amount for this bucket, on a dry-matter basis. No animal 60 days or older has been weighed here yet.";
const NEW_AUTOMATIC_TE =
  "ఇప్పుడు ఆటోమేటిక్: ఈ దొడ్డికి ఉన్న మామూలు మోతాదు, పొడి పదార్థం లెక్కతో. ఇక్కడ 60 రోజులు నిండిన ఏ మేకకూ ఇంకా బరువు తూచలేదు.";
const WEIGHED_EN =
  "Now automatic, on a dry-matter basis: lines with weighed animals follow their mean body weight; any other line gets the standard amount for this bucket.";
const IDLE_EN =
  "These buckets are not on today's plan. A fixed ration here applies to the animals that arrive; an archived one applies only if you restore it. Check, reset or restore it here.";
const IDLE_TE =
  "ఈ దొడ్లు ఈ రోజు ప్లాన్‌లో లేవు. ఇక్కడ నిర్ణయించిన మోతాదు కొత్తగా వచ్చే మేకలకు వర్తిస్తుంది; పాత (ఆర్కైవ్ చేసిన) మోతాదు మీరు మళ్లీ వాడితేనే వర్తిస్తుంది. ఇక్కడే సరిచూడండి, ఆటోమేటిక్‌కు మార్చండి లేదా మళ్లీ వాడండి.";
const TOAST_TE =
  "నమోదు కాలేదు: ఈ మేతలో అమ్మోనియం క్లోరైడ్ ఉంది, ఈ దొడ్డిలో చూడి మేకలు లేదా పాలిచ్చే మేకలు ఉండొచ్చు. నిజంగానే పెట్టి ఉంటే, నిర్ధారణ పెట్టెను టిక్ చేసి మళ్లీ నమోదు చేయండి.";

type Line = Record<string, unknown>;

function line(extra: Line): Line {
  const heads = (extra.heads as number | undefined) ?? 1;
  const kg = (extra.kg_per_head as number | undefined) ?? 1;
  const daily = heads * kg;
  return {
    line_id: `${String(extra.bucket)}:${String(extra.recipe_code)}:all`,
    allocation_id: `${String(extra.bucket)}:${String(extra.recipe_code)}`,
    segment: "ALL",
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
    recipe_dm_pct: 66.12,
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
  };
}

const BREEDING_DOES = line({
  bucket: "BREEDING",
  recipe_code: "MAINTENANCE_75_25",
  recipe_name: "Maintenance 75:25",
  segment: "FEMALE",
  line_id: "BREEDING:MAINTENANCE_75_25:sex:F",
  heads: 10,
  kg_per_head: 1.5,
  recipe_dm_pct: 60.15,
});
const DOES_LATE = line({
  bucket: "PREGNANCY_LATE",
  recipe_code: "LACTATING_60_40",
  recipe_name: "Lactating 60:40",
  heads: 6,
  kg_per_head: 1.8,
});
// Weaned male kids, none weighed: the 61-90-day grower and the finisher.
const MK_GROWER = line({
  bucket: "MALE_KIDS",
  recipe_code: "LACTATING_60_40",
  recipe_name: "Lactating 60:40",
  heads: 4,
  kg_per_head: 0.8,
});
const MK_FINISHER = line({
  bucket: "MALE_KIDS",
  recipe_code: "FATTENING_50_50",
  recipe_name: "Fattening 50:50",
  heads: 9,
  kg_per_head: 0.85,
  recipe_dm_pct: 70.1,
});
// A weighed 30-day orphan eats from FOUNDATION's adult line but never
// prices it: the API sends no mean weight (backend FILTER age >= 60).
const FOUNDATION_WITH_ORPHAN = line({
  bucket: "FOUNDATION",
  recipe_code: "LACTATING_60_40",
  recipe_name: "Lactating 60:40",
  heads: 3,
  kg_per_head: 1.05,
});

type Entry = {
  id: number;
  date: string;
  shift: string;
  bucket: string;
  recipe_code: string | null;
  qty_kg: number;
  created_at: string;
  created_by_id: number | null;
  voided_at: string | null;
  void_reason: string | null;
  replaced_by_id: number | null;
};

function entry(id: number, overrides: Partial<Entry> = {}): Entry {
  return {
    id,
    date: farmToday(),
    shift: "MORNING",
    bucket: "BREEDING",
    recipe_code: "MAINTENANCE_75_25",
    qty_kg: 4,
    created_at: "2026-11-27T01:00:00",
    created_by_id: TEST_USER.id,
    voided_at: null,
    void_reason: null,
    replaced_by_id: null,
    ...overrides,
  };
}

let lines: Line[];
let rationSettings: Record<string, unknown>[];
let records: Entry[];
let catalog: { status: number; body: unknown };
let dispenseCalls: { body: Record<string, unknown>; key: string | null }[];
let voidCalls: { body: Record<string, unknown>; key: string | null }[];
let refuseUnacknowledged: boolean;

const STALE_CATALOG = {
  // The catalog loaded, but it does not (yet) flag the finisher: the page
  // cannot know; only the API's refusal can tell it.
  recipes: [
    { id: 1, code: "MAINTENANCE_75_25", name: "Maintenance 75:25", description: null, lines: [], urinary_acidifier: false },
    { id: 2, code: "LACTATING_60_40", name: "Lactating 60:40", description: null, lines: [], urinary_acidifier: false },
    { id: 3, code: "FATTENING_50_50", name: "Fattening 50:50", description: null, lines: [], urinary_acidifier: false },
  ],
  allocation: [],
  acidifier_caution_buckets: [
    "QUARANTINE",
    "FOUNDATION",
    "BREEDING",
    "PREGNANCY_EARLY",
    "PREGNANCY_LATE",
    "DELIVERY",
    "RECOVERY",
    "RESTING",
  ],
};

function needsTick(body: Record<string, unknown>): boolean {
  return (
    refuseUnacknowledged &&
    body.bucket !== "MALE_KIDS" &&
    body.bucket !== "FEMALE_KIDS" &&
    body.recipe_code === "FATTENING_50_50" &&
    body.acidifier_acknowledged !== true
  );
}

beforeEach(() => {
  lines = [BREEDING_DOES, DOES_LATE, MK_GROWER, MK_FINISHER];
  rationSettings = [];
  records = [];
  catalog = { status: 500, body: { detail: "Internal Server Error" } };
  dispenseCalls = [];
  voidCalls = [];
  refuseUnacknowledged = true;
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  server.use(
    http.get("/api/feeding/plan", () =>
      HttpResponse.json({
        lines,
        records,
        records_total: records.length,
        records_limit: 200,
        dispensed_totals: [],
        ration_settings: rationSettings,
      }),
    ),
    http.get("/api/feeding/recipes", () =>
      HttpResponse.json(catalog.body as Record<string, unknown>, { status: catalog.status }),
    ),
    http.get("/api/feeding/records", () =>
      HttpResponse.json({ records: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.post("/api/feeding/dispense", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      dispenseCalls.push({ body, key: request.headers.get("Idempotency-Key") });
      if (needsTick(body)) {
        return HttpResponse.json(
          { detail: ACIDIFIER_DETAIL, code: "VALIDATION_ERROR" },
          { status: 422 },
        );
      }
      return HttpResponse.json(
        entry(70 + dispenseCalls.length, {
          bucket: String(body.bucket),
          shift: String(body.shift),
          recipe_code: String(body.recipe_code),
          qty_kg: Number(body.qty_kg),
        }),
        { status: 201 },
      );
    }),
    http.post("/api/feeding/records/:id/void", async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      voidCalls.push({ body, key: request.headers.get("Idempotency-Key") });
      const replacement = body.replacement as Record<string, unknown> | undefined;
      if (replacement && needsTick(replacement)) {
        return HttpResponse.json(
          { detail: ACIDIFIER_DETAIL, code: "VALIDATION_ERROR" },
          { status: 422 },
        );
      }
      return HttpResponse.json({
        voided: entry(Number(params.id), {
          voided_at: "2026-11-27T02:00:00",
          void_reason: String(body.reason),
          replaced_by_id: replacement ? 99 : null,
        }),
        replacement: replacement
          ? entry(99, {
              bucket: String(replacement.bucket),
              shift: String(replacement.shift),
              recipe_code: String(replacement.recipe_code),
              qty_kg: Number(replacement.qty_kg),
            })
          : null,
        restored_kg: 4,
      });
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
  await screen.findAllByText(/Maintenance 75:25|Lactating 60:40|Fattening 50:50/);
  return user;
}

async function pick(
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
  index: number,
  option: string,
) {
  await user.click(within(dialog).getAllByRole("combobox")[index]);
  await user.click(await screen.findByRole("option", { name: option }));
}

async function openRation(user: ReturnType<typeof userEvent.setup>, bucket: string) {
  await user.click((await screen.findAllByTestId(`ration-edit-${bucket}`))[0]);
  return screen.findByRole("dialog");
}

// ---------------------------------------------------------------------------
// 5. "Now automatic"
// ---------------------------------------------------------------------------
describe("5. the automatic status copy", () => {
  it("weaned male kids, none weighed, read the new sentence", async () => {
    const user = await renderPage();
    const dialog = await openRation(user, "MALE_KIDS");
    const status = within(dialog).getByTestId("ration-status");
    expect(status).toHaveAttribute("data-fixed", "false");
    expect(status).toHaveTextContent(NEW_AUTOMATIC_EN);
    expect(dialog).not.toHaveTextContent("No animal here has a recorded weight");
  });

  it("a weighed weaned line keeps the weighed sentence, not the new one", async () => {
    lines = [
      BREEDING_DOES,
      MK_GROWER,
      { ...MK_FINISHER, basis: "weight", mean_weight_kg: 24.5, dmi_target_kg_per_head: 0.86 },
    ];
    const user = await renderPage();
    const status = within(await openRation(user, "MALE_KIDS")).getByTestId("ration-status");
    expect(status).toHaveTextContent(WEIGHED_EN);
    expect(status).not.toHaveTextContent(/has been weighed here yet/);
  });

  it("a fixed ration says it is fixed, whatever is weighed", async () => {
    lines = [
      BREEDING_DOES,
      {
        ...MK_GROWER,
        kg_per_head: 1.1,
        setting_source: "override",
        setting_kg_per_head: 1.1,
        setting_updated_at: "2026-11-20T08:00:00",
      },
      {
        ...MK_FINISHER,
        kg_per_head: 1.1,
        setting_source: "override",
        setting_kg_per_head: 1.1,
        setting_updated_at: "2026-11-20T08:00:00",
      },
    ];
    const user = await renderPage();
    const status = within(await openRation(user, "MALE_KIDS")).getByTestId("ration-status");
    expect(status).toHaveAttribute("data-fixed", "true");
    expect(status).toHaveTextContent(/^Now fixed by the farm at 1\.1/);
    expect(status).not.toHaveTextContent(/has been weighed here yet/);
  });

  it("a weighed orphan kid on the adult line reads the new sentence in Telugu", async () => {
    lines = [BREEDING_DOES, FOUNDATION_WITH_ORPHAN];
    const user = await renderPage("te");
    const status = within(await openRation(user, "FOUNDATION")).getByTestId("ration-status");
    expect(status).toHaveTextContent(NEW_AUTOMATIC_TE);
    expect(status).not.toHaveTextContent("ఇక్కడ ఏ మేకకూ బరువు నమోదు కాలేదు");
  });
});

// ---------------------------------------------------------------------------
// 6. The empty-bucket list
// ---------------------------------------------------------------------------
describe("6. the empty-bucket list", () => {
  beforeEach(() => {
    rationSettings = [
      {
        bucket: "DELIVERY",
        setting_kg_per_head: 2.1,
        setting_updated_at: "2026-11-20T08:00:00",
        archived_setting_kg_per_head: null,
        archived_setting_at: null,
        default_kg_per_head: 1.85,
        supplement_kg: null,
      },
      {
        bucket: "RESTING",
        setting_kg_per_head: null,
        setting_updated_at: null,
        archived_setting_kg_per_head: 1.4,
        archived_setting_at: "2026-11-24T00:00:00",
        default_kg_per_head: 1.5,
        supplement_kg: null,
      },
    ];
  });

  it("says what a fixed and an archived ration do, next to both rows (English)", async () => {
    await renderPage();
    const idle = await screen.findByTestId("ration-idle");
    expect(idle).toHaveTextContent(IDLE_EN);
    expect(idle).not.toHaveTextContent("is waiting for the animals that arrive");
    expect(idle).toHaveTextContent("Fixed at 2.1 kg/head");
    expect(idle).toHaveTextContent("Archived 1.4 kg/head (not applied)");
  });

  it("in Telugu", async () => {
    await renderPage("te");
    const idle = await screen.findByTestId("ration-idle");
    expect(idle).toHaveTextContent(IDLE_TE);
    expect(idle).not.toHaveTextContent("కానీ కొత్తగా వచ్చే మేకల కోసం నిర్ణయించిన లేదా పాత మోతాదు ఉంది");
    expect(idle).toHaveTextContent("పాత మోతాదు ఒక్కో మేకకు 1.4 కిలో (ఇప్పుడు వర్తించదు)");
  });
});

// ---------------------------------------------------------------------------
// 8. The API's acidifier refusal brings the confirmation up
// ---------------------------------------------------------------------------
async function recordFinisherForLateDoes(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "Record dispensing" }));
  const dialog = await screen.findByRole("dialog");
  await pick(user, dialog, 0, "Pregnancy B");
  await pick(user, dialog, 2, "Fattening 50:50");
  await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "3");
  await user.click(within(dialog).getByRole("button", { name: "Record" }));
  return dialog;
}

describe("8. the 422 brings up the confirmation", () => {
  it("in a correction with the recipe catalog down: the ticked correction is sent and the entry replaced", async () => {
    records = [entry(1)];
    const user = await renderPage();
    await screen.findByText(/Could not load the recipe catalog/);
    await user.click(await screen.findByTestId("entry-correct-1"));
    const dialog = await screen.findByRole("dialog", { name: "Correct entry" });
    await pick(user, dialog, 0, "Pregnancy B");
    await pick(user, dialog, 2, "Fattening 50:50");
    expect(within(dialog).queryByTestId("dispense-acidifier-warning")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));

    await waitFor(() => expect(voidCalls).toHaveLength(1));
    expect(voidCalls[0].body).toEqual({
      reason: "Entered by mistake",
      replacement: {
        bucket: "PREGNANCY_LATE",
        shift: "MORNING",
        recipe_code: "FATTENING_50_50",
        qty_kg: 4,
      },
    });
    // feeding-fu-04: a correction's refusal is the correction's own message.
    // The new entry's "Not recorded ... record it again" would send the
    // manager to Record dispensing, beside the uncorrected entry: its feed
    // counted twice.
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "Not corrected: 4.0 kg Maintenance 75:25 → Breeding, Morning is still recorded as it was. The new ration contains ammonium chloride, and Pregnancy B can hold pregnant or nursing does. If it was really fed, tick the confirmation below and press Save correction.",
        scoped("feeding:entry"),
      ),
    );
    const warning = await within(dialog).findByTestId("dispense-acidifier-warning");
    expect(warning).toHaveTextContent(
      "Fattening 50:50 contains ammonium chloride, a urine acidifier meant for male kids. Pregnancy B can hold pregnant or nursing does, and they must not eat it.",
    );
    // Still the correction dialog: nothing was cancelled.
    expect(screen.getByRole("dialog", { name: "Correct entry" })).toBe(dialog);
    expect(toast.success).not.toHaveBeenCalled();

    // feeding-fu-04: the correction's tick box saves the correction.
    await user.click(
      within(dialog).getByRole("checkbox", {
        name: "It was really fed to Pregnancy B: save the correction anyway.",
      }),
    );
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(voidCalls).toHaveLength(2));
    expect(voidCalls[1].body).toEqual({
      reason: "Entered by mistake",
      replacement: {
        bucket: "PREGNANCY_LATE",
        shift: "MORNING",
        recipe_code: "FATTENING_50_50",
        qty_kg: 4,
        acidifier_acknowledged: true,
      },
    });
    expect(voidCalls[1].key).not.toBeNull();
    expect(voidCalls[1].key).not.toBe(voidCalls[0].key);
    await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(dispenseCalls).toHaveLength(0);
  });

  it("with a stale catalog that does not flag the ration", async () => {
    catalog = { status: 200, body: STALE_CATALOG };
    const user = await renderPage();
    const dialog = await recordFinisherForLateDoes(user);
    await waitFor(() => expect(dispenseCalls).toHaveLength(1));
    expect(dispenseCalls[0].body).not.toHaveProperty("acidifier_acknowledged");
    await within(dialog).findByTestId("dispense-acidifier-warning");
    await user.click(within(dialog).getByTestId("dispense-acidifier-ack"));
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseCalls).toHaveLength(2));
    expect(dispenseCalls[1].body).toEqual({
      ...dispenseCalls[0].body,
      acidifier_acknowledged: true,
    });
    // A new request, not a replay of the refused one.
    expect(dispenseCalls[1].key).not.toBeNull();
    expect(dispenseCalls[1].key).not.toBe(dispenseCalls[0].key);
    await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(1));
  });

  it("in Telugu: the toast, the warning and the checkbox speak Telugu", async () => {
    const user = await renderPage("te");
    await user.click(await screen.findByRole("button", { name: "మేత నమోదు చేయండి" }));
    const dialog = await screen.findByRole("dialog");
    await pick(user, dialog, 0, "గర్భం B");
    await pick(user, dialog, 2, "Fattening 50:50");
    await user.type(within(dialog).getByLabelText("పరిమాణం (కి.గ్రా) *"), "3");
    await user.click(within(dialog).getByRole("button", { name: "నమోదు చేయండి" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(TOAST_TE, scoped("feeding:dispense")));
    const warning = await within(dialog).findByTestId("dispense-acidifier-warning");
    expect(warning).toHaveTextContent("జాగ్రత్త: Fattening 50:50 మేతలో అమ్మోనియం క్లోరైడ్ ఉంది");
    expect(warning).toHaveTextContent("గర్భం B దొడ్డిలో చూడి మేకలు లేదా పాలిచ్చే మేకలు ఉండొచ్చు");
    const ack = within(dialog).getByRole("checkbox", {
      name: "ఇది నిజంగానే గర్భం B దొడ్డికి పెట్టాం: అయినా నమోదు చేయండి.",
    });
    await user.click(ack);
    await user.click(within(dialog).getByRole("button", { name: "నమోదు చేయండి" }));
    await waitFor(() => expect(dispenseCalls).toHaveLength(2));
    expect(dispenseCalls[1].body).toMatchObject({ acidifier_acknowledged: true });
  });

  it("another 422 never brings the checkbox up", async () => {
    server.use(
      http.post("/api/feeding/dispense", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        dispenseCalls.push({ body, key: request.headers.get("Idempotency-Key") });
        return HttpResponse.json(
          { detail: "Quantity must be a whole number of grams", code: "VALIDATION_ERROR" },
          { status: 422 },
        );
      }),
    );
    const user = await renderPage();
    const dialog = await recordFinisherForLateDoes(user);
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    expect(within(dialog).queryByTestId("dispense-acidifier-warning")).toBeNull();
    expect(within(dialog).queryByRole("checkbox")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseCalls).toHaveLength(2));
    expect(dispenseCalls[1].body).not.toHaveProperty("acidifier_acknowledged");
  });

  it("asks again for the refused pair on the next entry, and never for an ordinary ration", async () => {
    const user = await renderPage();
    const dialog = await recordFinisherForLateDoes(user);
    await within(dialog).findByTestId("dispense-acidifier-warning");
    await user.click(within(dialog).getByTestId("dispense-acidifier-ack"));
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(dispenseCalls).toHaveLength(2);

    // The next entry of the same pair: the warning is up before any request,
    // and an unticked submit is held in the dialog.
    await user.click(screen.getByRole("button", { name: "Record dispensing" }));
    const again = await screen.findByRole("dialog");
    await pick(user, again, 0, "Pregnancy B");
    // feeding-fu-04: the refused ration's option carries the acidifier tag.
    await pick(user, again, 2, "Fattening 50:50 — contains ammonium chloride, not for does");
    expect(within(again).getByTestId("dispense-acidifier-warning")).toBeInTheDocument();
    expect(within(again).getByTestId("dispense-acidifier-ack")).not.toBeChecked();
    await user.type(within(again).getByLabelText("Quantity (kg) *"), "2");
    await user.click(within(again).getByRole("button", { name: "Record" }));
    expect(
      await within(again).findByText("Tick the confirmation to record this feed."),
    ).toBeInTheDocument();
    expect(dispenseCalls).toHaveLength(2);

    // An ordinary ration for the same pen: no warning, no field in the body.
    await pick(user, again, 2, "Lactating 60:40");
    expect(within(again).queryByTestId("dispense-acidifier-warning")).toBeNull();
    await user.click(within(again).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseCalls).toHaveLength(3));
    expect(dispenseCalls[2].body).toEqual({
      bucket: "PREGNANCY_LATE",
      shift: "MORNING",
      recipe_code: "LACTATING_60_40",
      qty_kg: 2,
      date: farmToday(),
    });
  });
});
