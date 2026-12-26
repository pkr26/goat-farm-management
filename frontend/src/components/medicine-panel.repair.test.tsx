/**
 * The record form's medicine panel, verification round 1 repair (repair
 * I24, I25): every answer that stands keeps its control on screen in every
 * state of the check; the products-given editor never leaves a goat without
 * a medicine, or on a programme record without one that gives it, and never
 * appears on a vaccination; the banned box says how to record a banned drug
 * when medicines are picked, and when the disease target's words may have
 * read as one; the hold's lines name only the tick on offer and the date a
 * crew typed; the dose-day question follows its one owner (doseDayState).
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it } from "vitest";

import type { MedicineCheckOut } from "@/api/generated/models";
import { MedicinePanel, medicineBlocking, type PanelProduct } from "@/components/medicine-panel";
import { setActiveLanguage } from "@/lib/active-language";
import { LanguageProvider, translate } from "@/lib/i18n";
import { NO_MEDICINE_CHOICES, type MedicineChoices } from "@/lib/medicines";

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const TE = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

const TODAY = "2027-04-10";

// A Telugu render sets the farm date formatter's language: put English back.
afterEach(() => setActiveLanguage("en"));

/** Base UI's checkbox is a span: disabled is aria-disabled. */
const disabled = (element: HTMLElement) => element.getAttribute("aria-disabled") === "true";

const READY: MedicineCheckOut = {
  applies: true,
  dose_day_matters: false,
  alternatives: [],
  cautions: [],
  doses: [],
  notes: [],
  pairs: [],
  rows: [],
};

const FEN: PanelProduct = { id: 1, name: "Fenbendazole 2.5%", substances: ["fenbendazole"] };
const LEV: PanelProduct = { id: 2, name: "Levamisole 3%", substances: ["levamisole"] };
const ALB: PanelProduct = { id: 3, name: "Albendazole 2.5%", substances: ["albendazole"] };
const TONIC: PanelProduct = { id: 4, name: "Liver tonic", substances: [] };
const TOL: PanelProduct = { id: 5, name: "Toltranil 2.5%", substances: ["toltrazuril"] };
const AMP: PanelProduct = { id: 6, name: "Amprolium 20%", substances: ["amprolium"] };
const CLO: PanelProduct = { id: 7, name: "Closantel 5%", substances: ["closantel"] };
const PPR: PanelProduct = { id: 8, name: "PPR vaccine", substances: [] };
const FMD: PanelProduct = { id: 9, name: "FMD vaccine", substances: [] };
const GOATS = [
  { id: 11, tag: "MK-11" },
  { id: 12, tag: "MK-12" },
];

function Harness({
  check,
  status = "ready",
  scope = "bucket",
  eventType = "DEWORMING",
  recordDate = "",
  products = [FEN, LEV],
  initial = NO_MEDICINE_CHOICES,
  onChoices,
  linkedBatchDuty = false,
  offerNoMedicine = false,
  ...extra
}: {
  check: MedicineCheckOut | undefined;
  status?: "loading" | "error" | "ready";
  scope?: "animal" | "bucket" | "batch";
  eventType?: string;
  recordDate?: string;
  products?: PanelProduct[];
  initial?: MedicineChoices;
  onChoices?: (next: MedicineChoices) => void;
  linkedBatchDuty?: boolean;
  offerNoMedicine?: boolean;
  sellerDose?: boolean;
  omissionsAllowed?: boolean;
  giverIds?: number[] | null;
  typedName?: string;
  typedDate?: string;
  targetTyped?: boolean;
  failureReason?: string | null;
  rememberedAlternatives?: string[][];
  rememberedProhibited?: string[];
}) {
  const [state, setState] = useState(initial);
  return (
    <MedicinePanel
      check={check}
      status={status}
      scope={scope}
      eventType={eventType}
      recordDate={recordDate}
      today={TODAY}
      animals={scope === "animal" ? [] : GOATS}
      products={products}
      linkedBatchDuty={linkedBatchDuty}
      offerNoMedicine={offerNoMedicine}
      choices={state}
      onChange={(next) => {
        setState(next);
        onChoices?.(next);
      }}
      {...extra}
    />
  );
}

const picks = (...ids: number[]): MedicineChoices => ({ ...NO_MEDICINE_CHOICES, productIds: ids });

describe("the products-given editor (I25)", () => {
  it("never appears on a vaccination, which says every goat gets every vaccine (M-F19)", () => {
    const { unmount } = render(
      <Harness check={READY} eventType="VACCINE" products={[PPR, FMD]} omissionsAllowed={false} />,
    );
    expect(screen.queryByTestId("medicine-given-editor")).not.toBeInTheDocument();
    expect(screen.getByTestId("medicine-vaccine-every-goat")).toHaveTextContent(EN("health.medicine.vaccineEveryGoat"));
    unmount();
    // The anti-coccidial drench and a deworming pen offer it; one goat does not.
    render(<Harness check={READY} eventType="TREATMENT" products={[TOL, AMP]} omissionsAllowed giverIds={[5, 6]} />);
    expect(screen.getByTestId("medicine-given-editor")).toBeInTheDocument();
    expect(screen.queryByTestId("medicine-vaccine-every-goat")).not.toBeInTheDocument();
  });

  it("is not offered for one goat", () => {
    render(<Harness check={READY} scope="animal" products={[FEN, LEV]} omissionsAllowed={false} />);
    expect(screen.queryByTestId("medicine-given-editor")).not.toBeInTheDocument();
  });

  it("disables the last box and the only giver's box, with the sentence why (M-F20)", async () => {
    const user = userEvent.setup();
    let latest = NO_MEDICINE_CHOICES;
    const { unmount } = render(
      <Harness
        check={READY}
        products={[FEN, LEV]}
        omissionsAllowed
        giverIds={[1, 2]}
        initial={picks(1, 2)}
        onChoices={(next) => (latest = next)}
      />,
    );
    await user.click(screen.getByTestId("medicine-given-11-1"));
    expect(latest.omitted).toEqual({ 11: [1] });
    // Levamisole is all MK-11 has left.
    expect(disabled(screen.getByTestId("medicine-given-11-2"))).toBe(true);
    expect(screen.getByTestId("medicine-given-last-product")).toHaveTextContent(
      EN("health.medicine.givenEditorLastProduct"),
    );
    unmount();
    // Albendazole is the deworming's only dewormer: the tonic alone is no giver.
    render(
      <Harness check={READY} products={[ALB, TONIC]} omissionsAllowed giverIds={[3]} initial={picks(3, 4)} />,
    );
    expect(disabled(screen.getByTestId("medicine-given-11-3"))).toBe(true);
    expect(disabled(screen.getByTestId("medicine-given-11-4"))).toBe(false);
    await user.click(screen.getByTestId("medicine-select-11"));
    expect(screen.getByTestId("medicine-omit-selected-3")).toBeDisabled();
    expect(screen.getByTestId("medicine-omit-selected-4")).toBeEnabled();
  });

  it("leaves a goat out of the record from her row, unless the record is a linked batch duty (M-F29)", async () => {
    const user = userEvent.setup();
    let latest = NO_MEDICINE_CHOICES;
    const { unmount } = render(
      <Harness check={READY} omissionsAllowed initial={picks(1, 2)} onChoices={(next) => (latest = next)} />,
    );
    const button = screen.getByTestId("medicine-given-leave-out-12");
    expect(button).toHaveAccessibleName(`MK-12: ${EN("health.medicine.choice.leaveOut")}`);
    await user.click(button);
    expect(latest.leftOut).toEqual([12]);
    expect(latest.leftOutMarks).toEqual({ 12: [] });
    unmount();
    render(<Harness check={READY} scope="batch" linkedBatchDuty omissionsAllowed initial={picks(1, 2)} />);
    expect(screen.queryByTestId("medicine-given-leave-out-12")).not.toBeInTheDocument();
  });

  it("opens when an omission stands, and offers 'Gave the rest' only when she keeps a giver (M-F30)", () => {
    const { unmount } = render(
      <Harness
        check={{ ...READY, cautions: [{ kind: "ALBENDAZOLE_FEMALE", animal_id: 11, animal_tag: "MK-11" }] }}
        products={[ALB, TONIC]}
        omissionsAllowed
        giverIds={[3]}
        initial={picks(3, 4)}
      />,
    );
    expect(screen.queryByTestId("medicine-omit-11")).not.toBeInTheDocument();
    unmount();
    render(
      <Harness
        check={{ ...READY, cautions: [{ kind: "SALICYLANILIDE_REPEAT", animal_id: 11, animal_tag: "MK-11" }] }}
        products={[FEN, CLO]}
        omissionsAllowed
        giverIds={[1, 7]}
        initial={{ ...picks(1, 7), omitted: { 12: [7] } }}
      />,
    );
    expect(screen.getByTestId("medicine-omit-11")).toBeInTheDocument();
    expect(screen.getByTestId("medicine-given-editor")).toHaveAttribute("open");
  });
});

describe("standing answers in every state of the check (I25)", () => {
  it("keeps a refused check's reason, the editor and the standing omission on screen (M-F21a)", () => {
    const reason = EN("serverErrors.omissionProgramme");
    render(
      <LanguageProvider initialLanguage="en">
        <Harness
          check={undefined}
          status="error"
          products={[TOL, LEV]}
          omissionsAllowed
          initial={{ ...picks(5, 2), omitted: { 11: [5] } }}
          failureReason={reason}
        />
      </LanguageProvider>,
    );
    expect(screen.getByTestId("medicine-check-reason")).toHaveTextContent(
      EN("health.medicine.failedReason", { reason }),
    );
    expect(screen.queryByTestId("medicine-check-failed")).not.toBeInTheDocument();
    expect(screen.getByTestId("medicine-given-editor")).toBeInTheDocument();
    expect(screen.getByTestId("medicine-given-11-5")).not.toBeChecked();
  });

  it("reads the refused check's reason in Telugu", () => {
    const reason = TE("serverErrors.omissionProgramme");
    render(
      <LanguageProvider initialLanguage="te">
        <Harness check={undefined} status="error" failureReason={reason} />
      </LanguageProvider>,
    );
    expect(screen.getByTestId("medicine-check-reason")).toHaveTextContent(
      TE("health.medicine.failedReason", { reason }),
    );
  });

  it("keeps the banned box with the remembered names and the standing tick after a failed check (M-F21b)", () => {
    render(
      <Harness
        check={undefined}
        status="error"
        scope="animal"
        eventType="DEWORMING"
        products={[]}
        initial={{ ...NO_MEDICINE_CHOICES, prohibitedGiven: true }}
        rememberedProhibited={["nitroimidazole"]}
        failureReason={EN("serverErrors.programmeDewormer")}
      />,
    );
    const box = screen.getByTestId("medicine-prohibited");
    expect(box).toHaveTextContent(
      EN("health.medicine.prohibitedTitle", { names: EN("medicine.substance.nitroimidazole") }),
    );
    expect(within(box).getByTestId("medicine-prohibited-given")).toBeChecked();
  });

  it("keeps the alternatives answered, the authority and the dose day while the check loads", () => {
    render(
      <Harness
        check={undefined}
        status="loading"
        scope="animal"
        recordDate="2027-04-07"
        products={[]}
        initial={{
          ...NO_MEDICINE_CHOICES,
          alternatives: ["oxytetracycline"],
          authority: "Dr Rao",
          doseDay: "today",
        }}
        rememberedAlternatives={[["fenbendazole", "oxytetracycline"]]}
      />,
    );
    expect(screen.getByTestId("medicine-check-loading")).toBeInTheDocument();
    expect(screen.getByTestId("medicine-alternative-oxytetracycline")).toBeChecked();
    expect(screen.getByTestId("medicine-authority-input")).toHaveValue("Dr Rao");
    expect(screen.getByTestId("medicine-dose-day-today")).toHaveAttribute("aria-pressed", "true");
  });

  it("asks a likely record's dose day at once while the check loads (I24)", () => {
    render(<Harness check={undefined} status="loading" scope="animal" recordDate="2027-04-07" products={[]} />);
    expect(screen.getByTestId("medicine-dose-day")).toBeInTheDocument();
  });

  it("hides the dose day of a seller's dose, even answered", () => {
    render(
      <Harness
        check={{ ...READY, dose_day_matters: true }}
        scope="animal"
        recordDate="2027-04-07"
        products={[]}
        sellerDose
        initial={{ ...NO_MEDICINE_CHOICES, doseDay: "today" }}
      />,
    );
    expect(screen.queryByTestId("medicine-dose-day")).not.toBeInTheDocument();
  });

  it("offers only 'On <date>' past the dose day's lag (M-F07)", () => {
    render(
      <Harness check={{ ...READY, dose_day_matters: true }} scope="animal" recordDate="2027-03-01" products={[]} />,
    );
    expect(screen.getByTestId("medicine-dose-day-record")).toBeInTheDocument();
    expect(screen.queryByTestId("medicine-dose-day-today")).not.toBeInTheDocument();
    expect(screen.getByTestId("medicine-dose-day-too-late")).toHaveTextContent(
      EN("health.medicine.doseDayTooLate", { days: 30 }),
    );
  });
});

describe("the banned box (I25, M-F32, M-F39)", () => {
  const banned = { ...READY, prohibited: ["streptomycin"] };

  it("offers no tick with picked medicines: steps 1, 2 and 4 and how to record it", () => {
    render(<Harness check={banned} scope="animal" products={[TONIC]} initial={picks(4)} targetTyped />);
    const box = screen.getByTestId("medicine-prohibited");
    expect(within(box).getAllByRole("listitem").map((item) => item.textContent)).toEqual(
      [1, 2, 4].map((n) => EN(`health.medicine.prohibited.step${n}` as never)),
    );
    expect(within(box).queryByTestId("medicine-prohibited-given")).not.toBeInTheDocument();
    expect(within(box).getByTestId("medicine-prohibited-misread")).toHaveTextContent(
      EN("health.medicine.prohibitedMisread"),
    );
    expect(within(box).getByTestId("medicine-prohibited-own-record")).toHaveTextContent(
      EN("health.medicine.prohibitedOwnRecord"),
    );
    expect(medicineBlocking(banned, picks(4), { checkFailed: false, backdatedDosing: false })).toBe(true);
  });

  it("says the target may have read as a banned drug only when a target is typed", () => {
    const { rerender } = render(<Harness check={banned} scope="animal" products={[]} targetTyped />);
    expect(screen.getByTestId("medicine-prohibited-misread")).toBeInTheDocument();
    expect(screen.getByTestId("medicine-prohibited-given")).toBeInTheDocument();
    rerender(<Harness check={banned} scope="animal" products={[]} targetTyped={false} />);
    expect(screen.queryByTestId("medicine-prohibited-misread")).not.toBeInTheDocument();
  });
});

describe("the hold's lines (I21, I25)", () => {
  const unnamed: MedicineCheckOut = {
    ...READY,
    withdrawal: { days: 28, rule: "UNNAMED", until: "2027-05-08", course_days: 1 },
    effective_until: "2027-05-08",
  };

  it("names the 'No medicine was given' tick only where it is offered (M-F24)", () => {
    const { rerender } = render(<Harness check={unnamed} eventType="DEWORMING" />);
    expect(screen.getByTestId("medicine-unnamed")).toHaveTextContent(EN("health.medicine.unnamedNoTick", { days: 28 }));
    rerender(<Harness check={unnamed} eventType="VITAMIN" />);
    expect(screen.getByTestId("medicine-unnamed")).toHaveTextContent(EN("health.medicine.unnamedNoTick", { days: 28 }));
    rerender(<Harness check={unnamed} eventType="TREATMENT" offerNoMedicine />);
    expect(screen.getByTestId("medicine-unnamed")).toHaveTextContent(EN("health.medicine.unnamed", { days: 28 }));
    rerender(
      <Harness
        check={{
          ...unnamed,
          anti_coccidial_unknown: true,
          withdrawal: { days: 116, rule: "UNNAMED", until: "2027-08-04", course_days: 1 },
        }}
        eventType="TREATMENT"
      />,
    );
    expect(screen.getByTestId("medicine-hold")).toHaveTextContent(
      EN("health.medicine.antiCoccidialUnknown", { days: 116 }),
    );
  });

  it("says an archived product holds only when its label holds (M-F31)", () => {
    const archived = { id: 12, name: "Oil HS vaccine", kind: "VACCINE" as const, route: "SC" as const };
    const { rerender } = render(
      <Harness
        check={{
          ...READY,
          archived_matches: [archived],
          withdrawal: { days: 21, rule: "UNREGISTERED", until: "2027-05-01", course_days: 1, source_product_id: 12 },
          effective_until: "2027-05-01",
        }}
        eventType="VACCINE"
        products={[]}
      />,
    );
    expect(screen.getByTestId("medicine-archived-12")).toHaveTextContent(
      EN("health.medicine.archivedMatch", { name: "Oil HS vaccine" }),
    );
    rerender(<Harness check={{ ...READY, archived_matches: [archived] }} eventType="VACCINE" products={[]} />);
    expect(screen.getByTestId("medicine-archived-12")).toHaveTextContent(
      EN("health.medicine.archivedMatchNoHold", { name: "Oil HS vaccine" }),
    );
    expect(screen.getByTestId("medicine-hold")).toHaveTextContent(EN("health.medicine.noHold"));
  });
});

describe("the Bakrid lot's caution (I20, M-F25)", () => {
  const caution = (hold?: string) => ({
    ...READY,
    cautions: [
      {
        kind: "BAKRID_WITHDRAWAL",
        animal_id: 11,
        animal_tag: "MK-11",
        params: { festival: "2027-05-17", ...(hold ? { hold } : {}) },
      },
    ],
  });

  it("asks to keep a typed date, and 'Given anyway' for the medicine's own hold, in English", () => {
    const { rerender } = render(<Harness check={caution("typed")} />);
    const box = screen.getByTestId("medicine-caution-BAKRID_WITHDRAWAL-11");
    expect(box).toHaveTextContent(EN("health.medicine.caution.bakridTypedHold", { date: "17 May 2027" }));
    expect(box).toHaveTextContent(EN("health.medicine.choice.keepDate"));
    rerender(<Harness check={caution()} />);
    const plain = screen.getByTestId("medicine-caution-BAKRID_WITHDRAWAL-11");
    expect(plain).toHaveTextContent(EN("health.medicine.caution.bakridWithdrawal", { date: "17 May 2027" }));
    expect(plain).toHaveTextContent(EN("health.medicine.choice.givenAnyway"));
  });

  it("reads both in Telugu from the catalog", () => {
    render(
      <LanguageProvider initialLanguage="te">
        <Harness check={caution("typed")} />
      </LanguageProvider>,
    );
    const box = screen.getByTestId("medicine-caution-BAKRID_WITHDRAWAL-11");
    expect(box).toHaveTextContent(TE("health.medicine.choice.keepDate"));
    expect(box.textContent ?? "").not.toContain("health.medicine.");
  });
});

describe("medicineBlocking's dose-day switch (I24, M-F43)", () => {
  const ok = { checkFailed: false, backdatedDosing: false };

  it("never waits for the dose day when the form's own owner decides it", () => {
    const matters = { ...READY, dose_day_matters: true };
    expect(medicineBlocking(matters, NO_MEDICINE_CHOICES, { ...ok, doseDay: false })).toBe(false);
    expect(
      medicineBlocking(undefined, NO_MEDICINE_CHOICES, { checkFailed: true, backdatedDosing: true, doseDay: false }),
    ).toBe(false);
    // Its default is unchanged.
    expect(medicineBlocking(matters, NO_MEDICINE_CHOICES, ok)).toBe(true);
    expect(medicineBlocking(undefined, NO_MEDICINE_CHOICES, { checkFailed: true, backdatedDosing: true })).toBe(true);
    // Every other answer still waits.
    expect(
      medicineBlocking({ ...READY, below_rule: true }, NO_MEDICINE_CHOICES, { ...ok, doseDay: false }),
    ).toBe(true);
  });
});
