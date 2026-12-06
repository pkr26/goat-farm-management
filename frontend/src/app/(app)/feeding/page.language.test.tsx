/**
 * Feeding plan worker-facing buttons/toasts through the i18n catalog:
 * English by default, Telugu when the language choice is persisted.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { toast } from "@/lib/toast";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { LanguageProvider, LANGUAGE_STORAGE_KEY, translate } from "@/lib/i18n";
import { TE_PEN } from "@/lib/i18n/te-glossary";
import { MIN_PERSISTED_KG_MESSAGE } from "@/lib/persisted-numbers";
import { renderWithProviders } from "@/test/render";
import { server } from "@/test/msw-server";
import { scoped } from "@/test/toast-scope";

import FeedingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/feeding",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

function planHandler(lines: Record<string, unknown>[] = []) {
  return http.get("/api/feeding/plan", () =>
    HttpResponse.json({
      lines,
      records: [],
      records_total: 0,
      records_limit: 200,
      dispensed_totals: [],
    }),
  );
}

const WEIGHED_BREEDING_LINE = {
  line_id: "BREEDING:MAINTENANCE_75_25:sex:F",
  allocation_id: "BREEDING:MAINTENANCE_75_25",
  segment: "FEMALE",
  bucket: "BREEDING",
  recipe_code: "MAINTENANCE_75_25",
  recipe_name: "Maintenance 75:25",
  heads: 1,
  kg_per_head: 1.5,
  daily_kg: 1.5,
  shifts: [
    { shift: "MORNING", pct: 40, kg: 0.6, time: "6:30 AM" },
    { shift: "AFTERNOON", pct: 20, kg: 0.3, time: "1:30 PM" },
    { shift: "NIGHT", pct: 40, kg: 0.6, time: "7:30 PM" },
  ],
  creep_band: null,
  basis: "weight",
  mean_weight_kg: 30,
  note: null,
  dm_kg_per_head: 0.902,
  recipe_dm_pct: 60.15,
  dmi_target_kg_per_head: 0.9,
};

// feeding-04: kids still with their dam in RECOVERY past day 60 stay on the
// terminal creep band; the API flags the line so the note is localized.
const OVERDUE_CREEP_LINE = {
  line_id: "RECOVERY:CREEP:creep:61+ d",
  allocation_id: "RECOVERY:CREEP",
  segment: "CREEP_BAND",
  bucket: "RECOVERY",
  recipe_code: "CREEP",
  recipe_name: "Creep feed",
  heads: 2,
  kg_per_head: 0.3,
  daily_kg: 0.6,
  shifts: [
    { shift: "MORNING", pct: 40, kg: 0.24, time: "6:30 AM" },
    { shift: "AFTERNOON", pct: 20, kg: 0.12, time: "1:30 PM" },
    { shift: "NIGHT", pct: 40, kg: 0.24, time: "7:30 PM" },
  ],
  creep_band: "61+ d",
  basis: "flat",
  mean_weight_kg: null,
  note: "weaning overdue — complete the weaning duty",
  dm_kg_per_head: 0.27,
  recipe_dm_pct: 90,
  dmi_target_kg_per_head: null,
  weaning_overdue: true,
};

describe("FeedingPage language wiring", () => {
  beforeEach(() => {
    server.use(
      planHandler(),
      http.get("/api/feeding/recipes", () =>
        HttpResponse.json({ recipes: [], allocation: [] }),
      ),
      http.post("/api/feeding/dispense", () => new HttpResponse(null, { status: 204 })),
    );
  });
  afterEach(() => {
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    document.documentElement.lang = "en";
  });

  it("renders the dispensing controls in English by default", async () => {
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );

    expect(
      await screen.findByRole("button", { name: "Record dispensing" }),
    ).toBeInTheDocument();
  });

  it("renders the dispensing controls and toast in Telugu", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );

    const trigger = await screen.findByRole("button", { name: "మేత నమోదు చేయండి" });
    expect(document.documentElement.lang).toBe("te");

    await user.click(trigger);
    const dialog = await screen.findByRole("dialog", { name: "మేత నమోదు చేయండి" });
    // An empty plan prefills the only available recipe (the virtual dry
    // roughage code); the operator just types the quantity.
    await user.type(within(dialog).getByLabelText("పరిమాణం (కి.గ్రా) *"), "5");
    await user.click(within(dialog).getByRole("button", { name: "నమోదు చేయండి" }));

    // ui-bug-04: the toast names the pen, shift, ration and kg recorded.
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        `${enumLabel("bucket", "QUARANTINE", "te")} — ${enumLabel("shift", "MORNING", "te")}: పొడి గ్రాసం మాత్రమే 5.0 కిలోలు నమోదైంది`,
        scoped("feeding:dispense"),
      ),
    );
  });

  it("renders the dispense dialog fields and zod validation in Telugu", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );

    await user.click(await screen.findByRole("button", { name: "మేత నమోదు చేయండి" }));
    const dialog = await screen.findByRole("dialog", { name: "మేత నమోదు చేయండి" });

    // Field labels resolve through the feeding.dispense.* catalog keys.
    expect(within(dialog).getByLabelText("పరిమాణం (కి.గ్రా) *")).toBeInTheDocument();
    expect(within(dialog).getByLabelText("తేదీ")).toBeInTheDocument();
    expect(within(dialog).getByText("రెసిపీ *")).toBeInTheDocument();
    expect(within(dialog).queryByText("Recipe *")).not.toBeInTheDocument();

    // A zero quantity fails the per-language schema with a Telugu message.
    await user.type(within(dialog).getByLabelText("పరిమాణం (కి.గ్రా) *"), "0");
    await user.click(within(dialog).getByRole("button", { name: "నమోదు చేయండి" }));
    expect(
      await within(dialog).findByText("పరిమాణం 0 కంటే ఎక్కువ ఉండాలి", {
        selector: "p[role='alert']",
      }),
    ).toBeInTheDocument();
  });

  it("renders a plan line's dry-matter note in English and Telugu", async () => {
    server.use(planHandler([WEIGHED_BREEDING_LINE]));
    const { unmount } = renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    expect(
      (await screen.findAllByText("approx. 0.90 kg dry matter, 3.0% of body weight")).length,
    ).toBeGreaterThan(0);
    unmount();

    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    expect(
      (await screen.findAllByText("సుమారు 0.90 కి.గ్రా పొడి పదార్థం, దేహ బరువులో 3.0%")).length,
    ).toBeGreaterThan(0);
    expect(screen.queryByText(/dry matter/)).not.toBeInTheDocument();
  });

  it("localizes the overdue-weaning creep note from the API flag", async () => {
    server.use(planHandler([OVERDUE_CREEP_LINE]));
    const { unmount } = renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    expect(
      (await screen.findAllByText("weaning overdue — complete the weaning duty")).length,
    ).toBeGreaterThan(0);
    unmount();

    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    expect(
      (
        await screen.findAllByText(
          "పాలు మాన్పించడం ఆలస్యమైంది — పిల్లలకు పాలు మాన్పించే పని పూర్తి చేయండి",
        )
      ).length,
    ).toBeGreaterThan(0);
    // The server's English note is replaced, never shown alongside.
    expect(screen.queryByText(/weaning overdue/)).not.toBeInTheDocument();
  });

  it("still renders an unflagged server note verbatim", async () => {
    server.use(
      planHandler([
        {
          ...OVERDUE_CREEP_LINE,
          line_id: "RECOVERY:CREEP:creep:46–60 d",
          creep_band: "46–60 d",
          note: "server note",
          weaning_overdue: false,
        },
      ]),
    );
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    expect((await screen.findAllByText("server note")).length).toBeGreaterThan(0);
    expect(screen.queryByText(/weaning overdue/)).not.toBeInTheDocument();
  });

  // feeding-02: the bucket ration surfaces — the fixed badge, the below-need
  // warning, the creep ramp hint, the localized buck supplement and the
  // bucket "Daily ration" dialog — in English and Telugu.
  const FIXED_STARVED_DOES = {
    ...WEIGHED_BREEDING_LINE,
    heads: 20,
    kg_per_head: 0.6,
    daily_kg: 12,
    basis: "flat",
    dm_kg_per_head: 0.361,
    editable: true,
    setting_source: "override",
    setting_kg_per_head: 0.6,
    setting_updated_at: "2026-11-24T05:30:00",
    automatic_kg_per_head: 1.5,
  };
  const FIXED_BUCKS = {
    ...FIXED_STARVED_DOES,
    line_id: "BREEDING:MAINTENANCE_75_25:sex:M",
    segment: "MALE",
    heads: 2,
    kg_per_head: 1.1,
    daily_kg: 2.2,
    mean_weight_kg: 40,
    dm_kg_per_head: 0.662,
    dmi_target_kg_per_head: 1.2,
    editable: false,
    automatic_kg_per_head: 2.5,
    supplement_kg: 0.5,
    note: "includes 0.5 kg breeding-season supplement",
  };
  const CREEP_LINE = { ...OVERDUE_CREEP_LINE, weaning_overdue: false, creep_band: "31–45 d" };

  it("renders the fixed-ration flags on plan lines in English", async () => {
    server.use(planHandler([FIXED_STARVED_DOES, FIXED_BUCKS, CREEP_LINE]));
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    expect((await screen.findAllByText("Fixed by farm")).length).toBe(4);
    // 0.6 kg x 60.15% = 0.361 kg DM against 0.9 kg: 40% of the need.
    expect(
      screen.getAllByText("Fixed amount gives 40% of the dry-matter need — check the ration"),
    ).toHaveLength(2);
    expect(screen.getAllByText("follows the age ramp")).toHaveLength(2);
    expect(
      screen.getAllByText("includes 0.5 kg breeding-season supplement").length,
    ).toBeGreaterThan(0);
  });

  it("renders the fixed-ration flags on plan lines in Telugu", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(planHandler([FIXED_STARVED_DOES, FIXED_BUCKS, CREEP_LINE]));
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    expect((await screen.findAllByText("ఫారం నిర్ణయించింది")).length).toBe(4);
    expect(
      screen.getAllByText(
        "నిర్ణయించిన మోతాదు పొడి పదార్థం అవసరంలో 40% మాత్రమే — మేత సరిచూడండి",
      ),
    ).toHaveLength(2);
    expect(screen.getAllByText("వయసు ప్రకారం పెరుగుతుంది")).toHaveLength(2);
    expect(
      screen.getAllByText("సంభోగ కాలం అదనపు 0.5 కిలో దాణా కలిపి").length,
    ).toBeGreaterThan(0);
    // No English leaks from the server note or the flags.
    expect(screen.queryByText(/breeding-season supplement/)).not.toBeInTheDocument();
    expect(screen.queryByText("Fixed by farm")).not.toBeInTheDocument();
  });

  it("renders the bucket ration dialog, reset and toast in Telugu", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    let deleted: string | null = null;
    server.use(
      planHandler([FIXED_STARVED_DOES, FIXED_BUCKS]),
      http.delete("/api/feeding/settings/:bucket", ({ params }) => {
        deleted = String(params.bucket);
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    const breeding = enumLabel("bucket", "BREEDING", "te");
    // The button's accessible name contains its visible label (WCAG 2.5.3).
    const open = await screen.findByRole("button", { name: `రోజువారీ మేత — ${breeding}` });
    expect(open).toHaveTextContent("రోజువారీ మేత");
    await user.click(open);
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(
      `${breeding} ${TE_PEN.in} ఉన్న ప్రతి మేకకు రోజూ ఒకే మోతాదులో మేత పెడతారు.`,
    );
    expect(dialog).toHaveTextContent(
      "మేకపోతులకు ఈ మోతాదు మీద సంభోగ కాలం అదనపు 0.5 కిలో దాణా కలుపుతారు.",
    );
    expect(dialog).toHaveTextContent("ఇప్పుడు ఫారం నిర్ణయించిన మోతాదు: మేకకు 0.6 కిలో");
    const input = within(dialog).getByLabelText("రోజుకు ఒక్క మేకకు కిలోలు *");
    expect(input).toHaveValue(0.6);
    // Unchanged: nothing to save yet, and the dialog says how to change it.
    expect(within(dialog).getByTestId("ration-unchanged")).toHaveTextContent(
      "నిర్ణయించిన మోతాదు మార్చాలంటే కొత్త మోతాదు రాయండి, లేదా ఆటోమేటిక్‌కు మార్చండి.",
    );
    await user.clear(input);
    await user.type(input, "0.5");
    expect(within(dialog).getByTestId("ration-preview")).toHaveTextContent(
      "పొడి పదార్థం అవసరం కంటే తక్కువ",
    );
    expect(dialog).not.toHaveTextContent(/[A-Za-z]{4,} [a-z]{3,}/);
    await user.click(within(dialog).getByRole("button", { name: "ఆటోమేటిక్‌కు మార్చండి" }));
    await waitFor(() => expect(deleted).toBe("BREEDING"));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        `${breeding} ${TE_PEN.one} మళ్లీ ఆటోమేటిక్ మేతకు మారింది (మేకల సంఖ్య 22).`,
        scoped("feeding:ration"),
      ),
    );
  });

  it("keeps the catalog kg floor identical to the shared persisted-kg constant", () => {
    // Same pin as health/purchases for the money floor: the shared
    // lib/persisted-numbers constants stay English until every consumer is
    // converted, so the catalog value must match byte-for-byte.
    expect(translate("en", "feeding.validation.kgMin")).toBe(MIN_PERSISTED_KG_MESSAGE);
  });
});
