/**
 * Breeding page i18n: with the language set to te the list chrome and the
 * add-breeding dialog render in Telugu, and the zod validation messages
 * resolve through the per-language schema (health page precedent). Also pins
 * that the English instances stay byte-identical to the pre-i18n copy.
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BreedingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/breeding",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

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

const RECORD: BreedingRecordOut = {
  id: 1,
  doe_id: 10,
  buck_id: 20,
  semen_sire_name: null,
  breeding_date: "2026-07-01",
  method: "NATURAL",
  heat_cycle_number: 1,
  ultrasound_date: "2026-08-02",
  ultrasound_result_date: null,
  ultrasound_done: false,
  pregnant: null,
  kid_count_detected: null,
  expected_kidding_date: null,
  outcome: "PENDING",
  loss_date: null,
  loss_cause: null,
  loss_notes: null,
  loss_recorded_by_id: null,
  loss_recorded_at: null,
  created_at: "2026-01-01T00:00:00Z",
  has_kidding: false,
  doe_tag: "G-010",
  buck_tag: "G-020",
};

beforeEach(() => {
  server.use(
    http.get("/api/breeding", () =>
      HttpResponse.json({
        records: [RECORD],
        candidate_availability: { eligible_doe_count: 1, eligible_buck_count: 1 },
        total: 1,
        limit: 50,
        offset: 0,
      }),
    ),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function openAddDialogInTelugu() {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <BreedingPage />
    </LanguageProvider>,
  );
  await user.click(await screen.findByRole("button", { name: "సంతానోత్పత్తి జోడించండి" }));
  const dialog = await screen.findByRole("dialog", { name: "సంతానోత్పత్తి జోడించండి" });
  return { user, dialog };
}

describe("BreedingPage add-breeding dialog — Telugu", () => {
  it("renders the page chrome and dialog labels in Telugu", async () => {
    const { dialog } = await openAddDialogInTelugu();

    // Page chrome localized behind the dialog (text queries: the modal hides
    // the background from role queries).
    expect(screen.getByText("సంతానోత్పత్తి", { selector: "h1" })).toBeInTheDocument();
    expect(screen.getByText("సంతానోత్పత్తి నమోదులు")).toBeInTheDocument();
    // The form's key fields carry Telugu labels and the Telugu submit action.
    expect(within(dialog).getByRole("button", { name: "ఆడ మేక *" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "మగ మేక *" })).toBeInTheDocument();
    expect(within(dialog).getByLabelText("సంతానోత్పత్తి తేదీ *")).toBeInTheDocument();
    expect(
      within(dialog).getByRole("button", { name: "సంతానోత్పత్తి సేవ్ చేయండి" }),
    ).toBeInTheDocument();
    // No stray English label survives on the form's key fields.
    expect(within(dialog).queryByText("Breeding date *")).not.toBeInTheDocument();
    expect(within(dialog).queryByText("Save breeding")).not.toBeInTheDocument();
  });

  it("shows zod validation messages in Telugu", async () => {
    const { user, dialog } = await openAddDialogInTelugu();

    await user.click(
      within(dialog).getByRole("button", { name: "సంతానోత్పత్తి సేవ్ చేయండి" }),
    );

    expect(
      await within(dialog).findByText("ఒక ఆడ మేకను ఎంచుకోండి", {
        selector: "p[role='alert']",
      }),
    ).toHaveAttribute("id", "breeding-doe-error");
  });

  it("keeps key breeding translations resolving to Telugu, never the raw key", () => {
    expect(translate("te", "breeding.add")).toBe("సంతానోత్పత్తి జోడించండి");
    expect(translate("te", "breeding.toast.saved")).toBe("సంతానోత్పత్తి సేవ్ అయింది.");
    expect(
      translate("te", "breeding.validation.selectFemale", { noun: translate("te", "breeding.noun.female") }),
    ).toBe("ఒక ఆడ మేకను ఎంచుకోండి");
    // English instances stay byte-identical to the pre-i18n copy.
    expect(
      translate("en", "breeding.validation.selectFemale", { noun: "doe" }),
    ).toBe("Select a doe");
    expect(translate("en", "breeding.empty.title")).toBe("No breeding records yet.");
    expect(
      translate("en", "breeding.form.noEligibleMales", { nouns: "bucks", nounsCap: "Bucks" }),
    ).toBe(
      "No eligible bucks are available. Bucks on hold, in quarantine, or otherwise restricted cannot be selected.",
    );
  });
});

// breeding-09 (fe-livestock-7): the sire of a record with no herd buck reads
// in Telugu too, in the register and in the ultrasound dialog.
describe("BreedingPage records with no herd buck — Telugu", () => {
  it("names the semen buck, its method and an off-farm buck in Telugu", async () => {
    server.use(
      http.get("/api/breeding", () =>
        HttpResponse.json({
          records: [
            { ...RECORD, id: 41, method: "AI", buck_id: null, buck_tag: null, semen_sire_name: null },
            { ...RECORD, id: 42, method: "NATURAL", buck_id: null, buck_tag: null },
          ],
          candidate_availability: { eligible_doe_count: 1, eligible_buck_count: 1 },
          total: 2,
          limit: 50,
          offset: 0,
        }),
      ),
    );
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <BreedingPage />
      </LanguageProvider>,
    );
    const table = within(await screen.findByRole("table"));
    expect(await table.findByText("వీర్యం ఇచ్చిన మగ మేక పేరు నమోదు కాలేదు")).toBeInTheDocument();
    expect(table.getByText("బయటి మగ మేక")).toBeInTheDocument();
    expect(table.getByTestId("breeding-method-chip")).toHaveTextContent("AI");
    expect(screen.getByRole("table").textContent).not.toMatch(/#null|Semen buck|Off-farm/);

    const aiRow = table.getByText("వీర్యం ఇచ్చిన మగ మేక పేరు నమోదు కాలేదు").closest("tr")!;
    await user.click(
      within(aiRow as HTMLElement).getByRole("button", {
        name: translate("te", "breeding.ultrasound.title"),
      }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(
      within(dialog).getByText(/^ఆడ మేక G-010 · .+ న AI · వీర్యం ఇచ్చిన మగ మేక: నమోదు కాలేదు/),
    ).toBeInTheDocument();
  });

  it("keeps the new sire strings in Telugu, never the raw key", () => {
    const male = translate("te", "breeding.noun.male");
    expect(translate("te", "breeding.sire.semenNotRecorded", { noun: male })).toBe(
      "వీర్యం ఇచ్చిన మగ మేక పేరు నమోదు కాలేదు",
    );
    expect(translate("te", "breeding.sire.offFarm", { noun: male })).toBe("బయటి మగ మేక");
    expect(translate("te", "breeding.sire.offFarmPhrase", { noun: male })).toBe("బయటి మగ మేక");
    expect(translate("te", "breeding.sire.notRecorded")).toBe("నమోదు కాలేదు");
    expect(translate("en", "breeding.sire.offFarmPhrase", { noun: "buck" })).toBe(
      "an off-farm buck",
    );
  });
});

describe("BreedingPage pregnancy from an off-farm or unrecorded service — Telugu (breeding-01)", () => {
  it("renders the dialog's labels, modes and errors in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <BreedingPage />
      </LanguageProvider>,
    );
    await user.click(
      await screen.findByRole("button", { name: translate("te", "breeding.pregnancy.open") }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: translate("te", "breeding.pregnancy.title"),
    });
    expect(within(dialog).getByRole("button", { name: "ఆడ మేక *" })).toBeInTheDocument();
    expect(
      within(dialog).getByText(translate("te", "breeding.pregnancy.mode.monthsPregnant")),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByLabelText(translate("te", "breeding.pregnancy.confirmedOnLabel")),
    ).toBeInTheDocument();
    await user.click(
      within(dialog).getByRole("button", { name: translate("te", "breeding.pregnancy.submit") }),
    );
    expect(
      await within(dialog).findByText(
        translate("te", "breeding.pregnancy.validation.selectDoe", { noun: "ఆడ మేక" }),
      ),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText("Record pregnancy")).not.toBeInTheDocument();
  });
});
