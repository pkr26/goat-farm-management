/**
 * The record form's medicine panel (medicine-register).
 *
 * - medicineBlocking: the save waits only for the answers the check asks
 *   for (a banned drug already given, which alternative was given, the dose
 *   day of a backdated record, the vet's authority for a shorter hold, each
 *   caution), never for a check that is loading or failed, except the dose
 *   day of a backdated dosing record.
 * - The panel shows the server's hold and its basis, the goats whose hold
 *   differs, the banned-drug procedure (P4), each goat's caution with its
 *   answers ('Gave the rest', 'Not given: leave out', 'Given anyway', or
 *   'Record her on her own first' on a linked batch duty), the doses, the
 *   drench pairs, the manure heap, the acaricide procedure with its test dip
 *   and the FMD blemish caution; Telugu renders from the catalog.
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import type { MedicineCheckOut } from "@/api/generated/models";
import { MedicinePanel, medicineBlocking, type PanelProduct } from "@/components/medicine-panel";
import { LanguageProvider, translate } from "@/lib/i18n";
import { NO_MEDICINE_CHOICES, type MedicineChoices } from "@/lib/medicines";

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const TE = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

const TODAY = "2027-01-20";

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

function choices(patch: Partial<MedicineChoices> = {}): MedicineChoices {
  return { ...NO_MEDICINE_CHOICES, ...patch };
}

const FEN: PanelProduct = { id: 1, name: "Fenbendazole 2.5%", substances: ["fenbendazole"] };
const CLO: PanelProduct = { id: 2, name: "Closantel 5%", substances: ["closantel"] };
const ANIMALS = [
  { id: 11, tag: "F-011" },
  { id: 12, tag: "F-012" },
];

function Harness({
  check,
  initial = choices(),
  onChoices,
  scope = "bucket",
  eventType = "DEWORMING",
  recordDate = "",
  products = [FEN, CLO],
  linkedBatchDuty = false,
  status = "ready",
  offerNoMedicine = false,
}: {
  check: MedicineCheckOut | undefined;
  initial?: MedicineChoices;
  onChoices?: (next: MedicineChoices) => void;
  scope?: "animal" | "bucket" | "batch";
  eventType?: string;
  recordDate?: string;
  products?: PanelProduct[];
  linkedBatchDuty?: boolean;
  status?: "loading" | "error" | "ready";
  offerNoMedicine?: boolean;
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
      animals={ANIMALS}
      products={products}
      linkedBatchDuty={linkedBatchDuty}
      offerNoMedicine={offerNoMedicine}
      choices={state}
      onChange={(next) => {
        setState(next);
        onChoices?.(next);
      }}
    />
  );
}

describe("medicineBlocking", () => {
  const ok = { checkFailed: false, backdatedDosing: false };

  it("never waits for a check that has not come back, or one that applies to nothing", () => {
    expect(medicineBlocking(undefined, choices(), ok)).toBe(false);
    expect(medicineBlocking({ applies: false }, choices(), ok)).toBe(false);
    expect(medicineBlocking(undefined, choices(), { checkFailed: true, backdatedDosing: false })).toBe(false);
  });

  it("waits, after a failed check, only for the dose day of a backdated dosing record", () => {
    const failed = { checkFailed: true, backdatedDosing: true };
    expect(medicineBlocking(undefined, choices(), failed)).toBe(true);
    expect(medicineBlocking(undefined, choices({ doseDay: "record" }), failed)).toBe(false);
  });

  it("waits for each answer the check asks for, and only for those", () => {
    expect(medicineBlocking({ ...READY, prohibited: ["chloramphenicol"] }, choices(), ok)).toBe(true);
    expect(
      medicineBlocking({ ...READY, prohibited: ["chloramphenicol"] }, choices({ prohibitedGiven: true }), ok),
    ).toBe(false);
    const alternatives = { ...READY, alternatives: [["albendazole", "closantel"]] };
    expect(medicineBlocking(alternatives, choices(), ok)).toBe(true);
    expect(medicineBlocking(alternatives, choices({ alternatives: ["closantel"] }), ok)).toBe(false);
    expect(medicineBlocking({ ...READY, dose_day_matters: true }, choices(), ok)).toBe(true);
    expect(medicineBlocking({ ...READY, dose_day_matters: true }, choices({ doseDay: "today" }), ok)).toBe(false);
    expect(medicineBlocking({ ...READY, below_rule: true }, choices({ authority: "  " }), ok)).toBe(true);
    expect(medicineBlocking({ ...READY, below_rule: true }, choices({ authority: "Dr Rao, Rx 4" }), ok)).toBe(
      false,
    );
    const caution = { ...READY, cautions: [{ kind: "ALBENDAZOLE_FEMALE", animal_id: 11 }] };
    expect(medicineBlocking(caution, choices(), ok)).toBe(true);
    expect(medicineBlocking(caution, choices({ acknowledged: ["ALBENDAZOLE_FEMALE:12"] }), ok)).toBe(true);
    expect(medicineBlocking(caution, choices({ acknowledged: ["ALBENDAZOLE_FEMALE:11"] }), ok)).toBe(false);
    const product = { ...READY, cautions: [{ kind: "ORGANOPHOSPHATE", animal_id: null }] };
    expect(medicineBlocking(product, choices({ acknowledged: ["ORGANOPHOSPHATE:*"] }), ok)).toBe(false);
    expect(medicineBlocking(READY, choices(), ok)).toBe(false);
  });
});

describe("MedicinePanel", () => {
  it("shows the server's hold, its basis and the goats whose hold differs", () => {
    render(
      <Harness
        check={{
          ...READY,
          withdrawal: { days: 16, rule: "TABLE", until: "2027-02-05", course_days: 1 },
          effective_until: "2027-02-05",
          rows: [{ animal_id: 12, until: null, rule: "TABLE" }],
        }}
      />,
    );
    const hold = screen.getByTestId("medicine-hold");
    expect(hold).toHaveTextContent(EN("health.medicine.holdUntil", { date: "5 Feb 2027" }));
    expect(within(hold).getByText(EN("health.medicine.holdUntil", { date: "5 Feb 2027" }))).toHaveAttribute(
      "data-tone",
      "warning",
    );
    expect(screen.getByTestId("medicine-hold-basis")).toHaveTextContent(
      EN("health.medicine.holdBasis", { days: 16, basis: EN("medicine.rule.TABLE") }),
    );
    expect(hold).toHaveTextContent(EN("health.medicine.rowNoHold", { tag: "F-012" }));
  });

  it("names a typed product not on the list and a record naming no medicine", () => {
    const { rerender } = render(
      <Harness
        check={{
          ...READY,
          withdrawal: { days: 28, rule: "UNREGISTERED", until: "2027-02-17", course_days: 1 },
          effective_until: "2027-02-17",
        }}
      />,
    );
    expect(screen.getByTestId("medicine-unregistered")).toHaveTextContent(
      EN("health.medicine.unregistered", { days: 28 }),
    );
    const unnamed: MedicineCheckOut = {
      ...READY,
      withdrawal: { days: 28, rule: "UNNAMED", until: "2027-02-17", course_days: 1 },
      effective_until: "2027-02-17",
    };
    rerender(<Harness check={unnamed} />);
    // repair (I25): a deworming offers no 'No medicine was given', so its line
    // names no tick.
    expect(screen.getByTestId("medicine-unnamed")).toHaveTextContent(
      EN("health.medicine.unnamedNoTick", { days: 28 }),
    );
    rerender(<Harness eventType="TREATMENT" offerNoMedicine check={unnamed} />);
    expect(screen.getByTestId("medicine-unnamed")).toHaveTextContent(EN("health.medicine.unnamed", { days: 28 }));
  });

  it("shows a banned drug with the four steps and records 'It was already given'", async () => {
    const user = userEvent.setup();
    const onChoices = vi.fn();
    render(<Harness check={{ ...READY, prohibited: ["chloramphenicol"] }} onChoices={onChoices} />);
    const box = screen.getByTestId("medicine-prohibited");
    expect(box).toHaveAttribute("data-tone", "destructive");
    expect(box).toHaveTextContent(
      EN("health.medicine.prohibitedTitle", { names: EN("medicine.substance.chloramphenicol") }),
    );
    const steps = within(box).getAllByRole("listitem").map((item) => item.textContent);
    expect(steps).toEqual([1, 2, 3, 4].map((n) => EN(`health.medicine.prohibited.step${n}` as never)));
    await user.click(screen.getByTestId("medicine-prohibited-given"));
    expect(onChoices).toHaveBeenLastCalledWith(expect.objectContaining({ prohibitedGiven: true }));
  });

  it("asks which alternative was given", async () => {
    const user = userEvent.setup();
    const onChoices = vi.fn();
    render(<Harness check={{ ...READY, alternatives: [["albendazole", "closantel"]] }} onChoices={onChoices} />);
    const group = screen.getByTestId("medicine-alternatives");
    expect(group).toHaveTextContent(EN("health.medicine.alternativesTitle"));
    await user.click(screen.getByTestId("medicine-alternative-closantel"));
    expect(onChoices).toHaveBeenLastCalledWith(expect.objectContaining({ alternatives: ["closantel"] }));
  });

  it("answers a goat's caution by leaving the drug out, leaving her out, or 'Given anyway'", async () => {
    const user = userEvent.setup();
    const onChoices = vi.fn();
    render(
      <Harness
        check={{
          ...READY,
          cautions: [
            {
              kind: "SALICYLANILIDE_REPEAT",
              animal_id: 11,
              animal_tag: "F-011",
              params: { date: "2027-01-10" },
            },
            { kind: "CLOSANTEL_YEARLY_LIMIT", animal_id: 12, animal_tag: "F-012", params: { count: 4 } },
          ],
        }}
        onChoices={onChoices}
      />,
    );
    const first = screen.getByTestId("medicine-caution-SALICYLANILIDE_REPEAT-11");
    expect(first).toHaveAttribute("data-tone", "warning");
    expect(first).toHaveTextContent("F-011");
    expect(first).toHaveTextContent(
      EN("health.medicine.caution.salicylanilideRepeat", { date: "10 Jan 2027" }),
    );
    expect(screen.getByTestId("medicine-caution-CLOSANTEL_YEARLY_LIMIT-12")).toHaveTextContent(
      EN("health.medicine.caution.closantelYearlyLimit", { count: 4 }),
    );
    // Only the closantel product carries the marked drug: the fenbendazole stays.
    await user.click(within(first).getByTestId("medicine-omit-11"));
    expect(screen.getByTestId("medicine-omit-11")).toHaveTextContent(
      EN("health.medicine.choice.omit", { drug: "Closantel 5%" }),
    );
    expect(onChoices).toHaveBeenLastCalledWith(expect.objectContaining({ omitted: { 11: [2] } }));
    await user.click(screen.getByTestId("medicine-leave-out-12"));
    // She leaves the record, and the note after the save names the drug her
    // mark is about.
    expect(onChoices).toHaveBeenLastCalledWith(
      expect.objectContaining({ leftOut: [12], leftOutMarks: { 12: ["closantel"] } }),
    );
    await user.click(screen.getByTestId("medicine-ack-SALICYLANILIDE_REPEAT-11"));
    expect(onChoices).toHaveBeenLastCalledWith(
      expect.objectContaining({ acknowledged: ["SALICYLANILIDE_REPEAT:11"] }),
    );
    // Two marked goats: one tick answers every mark.
    await user.click(screen.getByTestId("medicine-ack-all"));
    expect(onChoices.mock.lastCall?.[0].acknowledged).toEqual(
      expect.arrayContaining(["SALICYLANILIDE_REPEAT:11", "CLOSANTEL_YEARLY_LIMIT:12"]),
    );
  });

  it("shows the course the hold counts until it is changed (amprolium's daily 5)", async () => {
    const user = userEvent.setup();
    const onChoices = vi.fn();
    render(
      <Harness
        eventType="TREATMENT"
        check={{
          ...READY,
          substances: ["amprolium"],
          withdrawal: { days: 28, rule: "TABLE", until: "2027-02-21", course_days: 5 },
          effective_until: "2027-02-21",
        }}
        onChoices={onChoices}
      />,
    );
    const days = screen.getByTestId("medicine-course-days");
    expect(days).toHaveValue("5");
    expect(screen.getByText(EN("health.medicine.amproliumHint"))).toBeInTheDocument();
    await user.clear(days);
    await user.type(days, "1");
    expect(onChoices).toHaveBeenLastCalledWith(expect.objectContaining({ courseDays: "1" }));
    expect(days).toHaveValue("1");
  });

  it("leaves one medicine out for the goats selected in the products-given editor", async () => {
    const user = userEvent.setup();
    const onChoices = vi.fn();
    render(<Harness check={READY} onChoices={onChoices} />);
    const editor = screen.getByTestId("medicine-given-editor");
    await user.click(within(editor).getByText(EN("health.medicine.givenEditor")));
    await user.click(screen.getByTestId("medicine-select-11"));
    await user.click(screen.getByTestId("medicine-select-12"));
    const bulk = screen.getByTestId("medicine-omit-selected-2");
    expect(bulk).toHaveTextContent(EN("health.medicine.givenEditorLeaveOut", { drug: "Closantel 5%" }));
    await user.click(bulk);
    expect(onChoices).toHaveBeenLastCalledWith(expect.objectContaining({ omitted: { 11: [2], 12: [2] } }));
    expect(screen.queryByTestId("medicine-omit-selected-2")).not.toBeInTheDocument();
    // One goat's own tick puts it back for her.
    await user.click(screen.getByTestId("medicine-given-11-2"));
    expect(onChoices).toHaveBeenLastCalledWith(expect.objectContaining({ omitted: { 12: [2] } }));
  });

  it("keeps a linked batch duty's set: no leave-out, record her on her own first", () => {
    render(
      <Harness
        scope="batch"
        linkedBatchDuty
        check={{ ...READY, cautions: [{ kind: "ALBENDAZOLE_FEMALE", animal_id: 11, animal_tag: "F-011" }] }}
        products={[{ id: 3, name: "Albendazole 2.5%", substances: ["albendazole"] }]}
      />,
    );
    const caution = screen.getByTestId("medicine-caution-ALBENDAZOLE_FEMALE-11");
    expect(caution).toHaveTextContent(EN("health.medicine.caution.albendazoleFemale"));
    expect(screen.queryByTestId("medicine-leave-out-11")).not.toBeInTheDocument();
    // One product only: there is no 'rest' to give.
    expect(screen.queryByTestId("medicine-omit-11")).not.toBeInTheDocument();
    expect(caution).toHaveTextContent(EN("health.medicine.choice.ownFirst"));
  });

  it("acknowledges a product caution once for the record", async () => {
    const user = userEvent.setup();
    const onChoices = vi.fn();
    render(
      <Harness
        eventType="TREATMENT"
        check={{ ...READY, cautions: [{ kind: "ORGANOPHOSPHATE", animal_id: null, params: { substance: "chlorpyrifos" } }] }}
        onChoices={onChoices}
      />,
    );
    const caution = screen.getByTestId("medicine-caution-ORGANOPHOSPHATE");
    expect(caution).toHaveTextContent(EN("health.medicine.everyGoat"));
    // medicine-fu-01: the sentence names every organophosphate given ({drugs}).
    expect(caution).toHaveTextContent(
      EN("health.medicine.caution.organophosphate", { drugs: EN("medicine.substance.chlorpyrifos") }),
    );
    await user.click(screen.getByTestId("medicine-ack-ORGANOPHOSPHATE-all"));
    expect(onChoices).toHaveBeenLastCalledWith(expect.objectContaining({ acknowledged: ["ORGANOPHOSPHATE:*"] }));
  });

  it("asks the dose day of a backdated record and the vet's authority for a shorter hold", async () => {
    const user = userEvent.setup();
    const onChoices = vi.fn();
    render(
      <Harness
        recordDate="2027-01-15"
        check={{
          ...READY,
          dose_day_matters: true,
          below_rule: true,
          withdrawal: { days: 16, rule: "TABLE", until: "2027-01-31", course_days: 1 },
          effective_until: "2027-01-25",
        }}
        onChoices={onChoices}
      />,
    );
    const day = screen.getByTestId("medicine-dose-day");
    expect(day).toHaveTextContent(EN("health.medicine.doseDayTitle"));
    expect(screen.getByTestId("medicine-dose-day-record")).toHaveTextContent(
      EN("health.medicine.doseDayOn", { date: "15 Jan 2027" }),
    );
    await user.click(screen.getByTestId("medicine-dose-day-today"));
    expect(onChoices).toHaveBeenLastCalledWith(expect.objectContaining({ doseDay: "today" }));
    expect(screen.getByTestId("medicine-dose-day-today")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("medicine-authority")).toHaveTextContent(
      EN("health.medicine.authorityHint", { date: "31 Jan 2027" }),
    );
    await user.type(screen.getByTestId("medicine-authority-input"), "Dr Rao");
    expect(onChoices).toHaveBeenLastCalledWith(expect.objectContaining({ authority: "Dr Rao" }));
  });

  it("offers the dose day of a backdated dosing record even when the check failed", () => {
    render(<Harness status="error" check={undefined} recordDate="2027-01-15" />);
    expect(screen.getByTestId("medicine-check-failed")).toHaveTextContent(EN("health.medicine.failed"));
    expect(screen.getByTestId("medicine-dose-day")).toBeInTheDocument();
  });

  it("says it is checking until the first answer comes back", () => {
    render(<Harness status="loading" check={undefined} />);
    expect(screen.getByTestId("medicine-check-loading")).toHaveTextContent(EN("health.medicine.loading"));
  });

  it("shows each goat's dose, the drench pairs, the manure heap, the acaricide steps and the FMD caution", () => {
    render(
      <Harness
        check={{
          ...READY,
          doses: [
            {
              animal_id: 11,
              product_id: 1,
              substance: "fenbendazole",
              weight_kg: 22.4,
              weight_date: "2027-01-19",
              band_kg: 25,
              mg: 250,
              ml: 10,
            },
            { animal_id: 12, product_id: 2, substance: "closantel", note: "WEIGH_FIRST" },
          ],
          pairs: [{ pair: "SALE_STOCK_OR_KID", substances: ["fenbendazole", "levamisole"], animal_ids: [11] }],
          manure_heap_until: "2027-03-03",
          acaricide: true,
          test_dip: true,
          fmd_blemish_caution_until: "2027-03-21",
        }}
      />,
    );
    const doses = screen.getByTestId("medicine-doses");
    expect(doses).toHaveTextContent(
      `F-011: ${EN("health.medicine.dose.band", {
        substance: EN("medicine.substance.fenbendazole"),
        ml: "10",
        mg: "250",
        band: "25",
        weight: "22.4",
        date: "19 Jan 2027",
      })}`,
    );
    expect(doses).toHaveTextContent(
      EN("health.medicine.dose.weighFirst", { substance: EN("medicine.substance.closantel") }),
    );
    expect(screen.getByTestId("medicine-pairs")).toHaveTextContent(
      EN("health.medicine.pair.saleStock", { tags: "F-011" }),
    );
    const manure = screen.getByTestId("medicine-manure");
    expect(manure).toHaveTextContent(EN("health.medicine.manure", { date: "3 Mar 2027" }));
    expect(within(manure).getAllByRole("listitem")).toHaveLength(3);
    const acaricide = screen.getByTestId("medicine-acaricide");
    // medicine-fu-01: P5 has 11 steps (the tick count before treating, the
    // label's fresh mix and the recheck joined it).
    expect(within(acaricide).getAllByRole("listitem")).toHaveLength(11);
    expect(screen.getByTestId("medicine-test-dip")).toHaveTextContent(EN("health.medicine.testDip"));
    expect(screen.getByTestId("medicine-fmd")).toHaveTextContent(
      EN("health.medicine.fmd", { date: "21 Mar 2027" }),
    );
  });

  it("renders the panel in Telugu from the catalog", () => {
    render(
      <LanguageProvider initialLanguage="te">
        <Harness
          check={{
            ...READY,
            cautions: [{ kind: "ALBENDAZOLE_FEMALE", animal_id: 11, animal_tag: "F-011" }],
            withdrawal: { days: 28, rule: "UNNAMED", until: "2027-02-17", course_days: 1 },
            effective_until: "2027-02-17",
          }}
        />
      </LanguageProvider>,
    );
    expect(screen.getByTestId("medicine-panel")).toHaveAccessibleName(TE("health.medicine.title"));
    expect(screen.getByTestId("medicine-caution-ALBENDAZOLE_FEMALE-11")).toHaveTextContent(
      TE("health.medicine.caution.albendazoleFemale"),
    );
    expect(screen.getByTestId("medicine-unnamed")).toHaveTextContent(
      TE("health.medicine.unnamedNoTick", { days: 28 }),
    );
    expect(screen.getByText(TE("health.medicine.choice.givenAnyway"))).toBeInTheDocument();
  });
});
