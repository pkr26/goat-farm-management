/**
 * medicine-fu-01: the medicine panel's paperwork, tick question, tick drug
 * and tick fever blocks, shown only from a ready check (the round-6 rule).
 *
 * - F03: the prescription block (P2 step 2 as its hint), the reserve block
 *   (P2 step 3; only a culture result where the check says so), the escape;
 *   the save waits until the vet, the reference and the justification, or
 *   the escape, are given; 'Vet's authority' is filled from the
 *   prescription; nothing shows while the check loads or after it failed.
 * - F04: a pen acaricide treatment's tick question (P5 step 5 as its hint),
 *   its count rows, and the notes for a late, a repeated and a spot-only
 *   treatment.
 * - F18: the tick fever note, and the farm's tick drug in the acaricide
 *   block (never 'pyrethroids only' once they failed).
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import type { MedicineCheckOut, TickCheckAskOut } from "@/api/generated/models";
import { MedicinePanel, medicineBlocking, type PanelProduct } from "@/components/medicine-panel";
import { translate } from "@/lib/i18n";
import { NO_MEDICINE_CHOICES, type MedicineChoices } from "@/lib/medicines";

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);

const TODAY = "2027-04-10";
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
const OXY: PanelProduct = { id: 1, name: "Oxytetracycline LA", substances: ["oxytetracycline"] };
const DELTA: PanelProduct = { id: 2, name: "Butox", substances: ["deltamethrin"] };
const ANIMALS = [11, 12, 13, 14, 15, 16].map((id) => ({ id, tag: `T-${id}` }));

function choices(patch: Partial<MedicineChoices> = {}): MedicineChoices {
  return { ...NO_MEDICINE_CHOICES, ...patch };
}

function Harness({
  check,
  status = "ready",
  initial = choices(),
  onChoices,
  scope = "animal",
  eventType = "TREATMENT",
  products = [OXY],
  vetName = "",
}: {
  check: MedicineCheckOut | undefined;
  status?: "loading" | "error" | "ready";
  initial?: MedicineChoices;
  onChoices?: (next: MedicineChoices) => void;
  scope?: "animal" | "bucket" | "batch";
  eventType?: string;
  products?: PanelProduct[];
  vetName?: string;
}) {
  const [state, setState] = useState(initial);
  return (
    <MedicinePanel
      check={check}
      status={status}
      scope={scope}
      eventType={eventType}
      recordDate=""
      today={TODAY}
      animals={scope === "animal" ? ANIMALS.slice(0, 1) : ANIMALS}
      products={products}
      linkedBatchDuty={false}
      offerNoMedicine={false}
      choices={state}
      vetName={vetName}
      onChange={(next) => {
        setState(next);
        onChoices?.(next);
      }}
    />
  );
}

const RX_CHECK: MedicineCheckOut = {
  ...READY,
  substances: ["oxytetracycline"],
  prescription: { substances: ["oxytetracycline"], reserve: [], category: "D", culture_only: false },
};
const RESERVE_CHECK: MedicineCheckOut = {
  ...READY,
  substances: ["enrofloxacin"],
  prescription: { substances: ["enrofloxacin"], reserve: ["enrofloxacin"], category: "B", culture_only: false },
};

describe("F03: the prescription and reserve blocks", () => {
  it("asks for the prescription's reference, points to 'Vet', and waits until it is given", async () => {
    const user = userEvent.setup();
    const onChoices = vi.fn();
    render(<Harness check={RX_CHECK} onChoices={onChoices} />);
    const block = screen.getByTestId("medicine-prescription");
    expect(block).toHaveAttribute("data-tone", "warning");
    expect(screen.getByTestId("medicine-prescription-hint")).toHaveTextContent(EN("health.medicine.procedure.step2"));
    expect(screen.getByTestId("medicine-prescription-vet")).toHaveTextContent(EN("health.medicine.prescriptionVet"));
    expect(screen.queryByTestId("medicine-reserve")).toBeNull();
    expect(medicineBlocking(RX_CHECK, choices(), { checkFailed: false, backdatedDosing: false, vetName: "Dr Rao" })).toBe(
      true,
    );
    await user.type(screen.getByTestId("medicine-prescription-ref"), "Rx 7");
    const latest = onChoices.mock.lastCall![0] as MedicineChoices;
    expect(latest.prescriptionRef).toBe("Rx 7");
    expect(medicineBlocking(RX_CHECK, latest, { checkFailed: false, backdatedDosing: false, vetName: "Dr Rao" })).toBe(
      false,
    );
    expect(medicineBlocking(RX_CHECK, latest, { checkFailed: false, backdatedDosing: false, vetName: " " })).toBe(true);
  });

  it("asks a reserve antibiotic's justification, and only a culture result where only one will do", async () => {
    const user = userEvent.setup();
    const onChoices = vi.fn();
    const { rerender } = render(<Harness check={RESERVE_CHECK} onChoices={onChoices} vetName="Dr Rao" />);
    expect(screen.queryByTestId("medicine-prescription-vet")).toBeNull();
    expect(screen.getByTestId("medicine-reserve-hint")).toHaveTextContent(EN("health.medicine.procedure.step3"));
    await user.type(screen.getByTestId("medicine-prescription-ref"), "Rx 9");
    await user.click(screen.getByTestId("medicine-justification-VET_REASON"));
    let latest = onChoices.mock.lastCall![0] as MedicineChoices;
    expect(medicineBlocking(RESERVE_CHECK, latest, { checkFailed: false, backdatedDosing: false, vetName: "Dr Rao" })).toBe(
      true,
    );
    await user.type(screen.getByTestId("medicine-justification"), "No response to oxytetracycline");
    latest = onChoices.mock.lastCall![0] as MedicineChoices;
    expect(medicineBlocking(RESERVE_CHECK, latest, { checkFailed: false, backdatedDosing: false, vetName: "Dr Rao" })).toBe(
      false,
    );
    for (const reason of ["CATEGORY_A", "BAKRID_LOT"] as const) {
      const cultureOnly: MedicineCheckOut = {
        ...RESERVE_CHECK,
        prescription: { ...RESERVE_CHECK.prescription!, culture_only: true, culture_reason: reason },
      };
      rerender(<Harness check={cultureOnly} onChoices={onChoices} vetName="Dr Rao" initial={latest} />);
      expect(screen.getByTestId("medicine-culture-only")).toHaveTextContent(
        EN(`health.medicine.cultureOnly.${reason}`),
      );
      expect(screen.getByTestId("medicine-justification-VET_REASON")).toBeDisabled();
      // A written reason never stands where only a culture result will do,
      // not even with the escape.
      expect(
        medicineBlocking(cultureOnly, { ...latest, prescriptionMissing: true }, {
          checkFailed: false,
          backdatedDosing: false,
          vetName: "Dr Rao",
        }),
      ).toBe(true);
    }
  });

  it("lets the escape stand in for missing paperwork, and keeps its box while the check reloads", async () => {
    const user = userEvent.setup();
    const onChoices = vi.fn();
    const first = render(<Harness check={RX_CHECK} onChoices={onChoices} />);
    await user.click(screen.getByTestId("medicine-prescription-missing"));
    const latest = onChoices.mock.lastCall![0] as MedicineChoices;
    expect(latest.prescriptionMissing).toBe(true);
    expect(medicineBlocking(RX_CHECK, latest, { checkFailed: false, backdatedDosing: false })).toBe(false);
    first.rerender(<Harness check={undefined} status="loading" initial={latest} />);
    expect(screen.queryByTestId("medicine-prescription-ref")).toBeNull();
    expect(screen.getByTestId("medicine-prescription-missing")).toBeChecked();
    first.unmount();
    // A banned drug already given needs no escape: no box, nothing waits.
    render(<Harness check={RX_CHECK} initial={choices({ prohibitedGiven: true })} />);
    expect(screen.queryByTestId("medicine-prescription-missing")).toBeNull();
    expect(screen.getByTestId("medicine-prescription-prohibited")).toHaveTextContent(
      EN("health.medicine.prescriptionProhibited"),
    );
    expect(medicineBlocking(RX_CHECK, choices({ prohibitedGiven: true }), { checkFailed: false, backdatedDosing: false })).toBe(
      false,
    );
  });

  it("shows nothing from a check that loads or failed", () => {
    const { rerender } = render(<Harness check={RX_CHECK} status="loading" />);
    expect(screen.queryByTestId("medicine-prescription")).toBeNull();
    rerender(<Harness check={RX_CHECK} status="error" />);
    expect(screen.queryByTestId("medicine-prescription")).toBeNull();
    expect(medicineBlocking(undefined, choices(), { checkFailed: true, backdatedDosing: false })).toBe(false);
  });

  it("fills 'Vet's authority' from the vet and the prescription when an earlier date is typed", async () => {
    const onChoices = vi.fn();
    render(
      <Harness
        check={{ ...RX_CHECK, below_rule: true, withdrawal: { days: 28, rule: "TABLE", until: "2027-05-08", course_days: 1 } }}
        onChoices={onChoices}
        vetName="Dr Rao"
        initial={choices({ prescriptionRef: "Rx 12" })}
      />,
    );
    expect(await screen.findByDisplayValue("Dr Rao, Rx 12")).toBeInTheDocument();
    expect((onChoices.mock.lastCall![0] as MedicineChoices).authority).toBe("Dr Rao, Rx 12");
  });
});

// ---------------------------------------------------------------------------
// F04: the tick question
// ---------------------------------------------------------------------------
const TICK: TickCheckAskOut = {
  asked: true,
  reason: "ASK",
  treated_on: TODAY,
  recheck_from: "2027-04-15",
  recheck_to: "2027-04-17",
  substances: ["deltamethrin"],
  classes: ["PYRETHROID"],
  count_goats: 5,
  max_ticks: 999,
  min_ticks_before: 20,
  eligible_animal_ids: [11, 12, 13, 14, 15],
  ineligible: [{ animal_id: 16, why: "LATE_PREGNANT" }],
};
const TICK_CHECK: MedicineCheckOut = {
  ...READY,
  substances: ["deltamethrin"],
  acaricide: true,
  test_dip: true,
  tick_check: TICK,
  tick_drug: { drug: "PYRETHROID", failures: [] },
};

async function choose(user: ReturnType<typeof userEvent.setup>, n: number, tag: string) {
  await user.click(screen.getByTestId(`medicine-tick-goat-${n}`));
  await user.click(await screen.findByRole("option", { name: tag }));
}

describe("F04: the tick question of a pen's acaricide treatment", () => {
  it("asks the count first, then waits for an answer and every count row", async () => {
    const user = userEvent.setup();
    const onChoices = vi.fn();
    render(<Harness check={TICK_CHECK} scope="bucket" products={[DELTA]} onChoices={onChoices} />);
    const block = screen.getByTestId("medicine-tick-check");
    expect(screen.getByTestId("medicine-tick-hint")).toHaveTextContent(EN("health.medicine.acaricide.step5"));
    expect(screen.getByTestId("medicine-tick-ineligible-LATE_PREGNANT")).toHaveTextContent("T-16");
    expect(medicineBlocking(TICK_CHECK, choices(), { checkFailed: false, backdatedDosing: false })).toBe(true);
    await user.click(within(block).getByTestId("medicine-tick-answer-COUNTED"));
    expect(screen.getByTestId("medicine-tick-recheck")).toBeInTheDocument();
    let latest = onChoices.mock.lastCall![0] as MedicineChoices;
    expect(medicineBlocking(TICK_CHECK, latest, { checkFailed: false, backdatedDosing: false })).toBe(true);
    for (const [index, tag] of ["T-11", "T-12", "T-13", "T-14", "T-15"].entries()) {
      await choose(user, index + 1, tag);
      await user.type(screen.getByTestId(`medicine-tick-count-${index + 1}`), String(30 + index));
    }
    latest = onChoices.mock.lastCall![0] as MedicineChoices;
    expect(latest.tickRows.map((row) => row.animalId)).toEqual([11, 12, 13, 14, 15]);
    expect(latest.tickRows.map((row) => row.ticks)).toEqual(["30", "31", "32", "33", "34"]);
    expect(medicineBlocking(TICK_CHECK, latest, { checkFailed: false, backdatedDosing: false })).toBe(false);
    // A goat already chosen is not offered again.
    await user.click(screen.getByTestId("medicine-tick-goat-1"));
    const options = (await screen.findAllByRole("option")).map((option) => option.textContent);
    expect(options).toEqual(["T-11"]);
  });

  it("asks no rows for the other answers, which do not wait", async () => {
    const user = userEvent.setup();
    const onChoices = vi.fn();
    render(<Harness check={TICK_CHECK} scope="bucket" products={[DELTA]} onChoices={onChoices} />);
    for (const answer of ["NO_TICKS", "TEST_DIP", "NOT_COUNTED"] as const) {
      await user.click(screen.getByTestId(`medicine-tick-answer-${answer}`));
      expect(screen.queryByTestId("medicine-tick-rows")).toBeNull();
      const latest = onChoices.mock.lastCall![0] as MedicineChoices;
      expect(latest.tickAnswer).toBe(answer);
      expect(medicineBlocking(TICK_CHECK, latest, { checkFailed: false, backdatedDosing: false })).toBe(false);
    }
    expect(screen.getByTestId("medicine-tick-answer-NOT_COUNTED")).toHaveAttribute("aria-pressed", "true");
  });

  it("explains a late, a repeated and a spot-only treatment, asking nothing", () => {
    for (const [reason, testId, key] of [
      ["LATE", "medicine-tick-late", null],
      ["SAME_TREATMENT", "medicine-tick-same-treatment", "health.medicine.tick.sameTreatment"],
      ["SPOT_ONLY_PEN", "medicine-tick-spot-only", "health.medicine.tick.spotOnly"],
    ] as const) {
      const check = { ...TICK_CHECK, tick_check: { ...TICK, asked: false, reason } };
      const { unmount } = render(<Harness check={check} scope="bucket" products={[DELTA]} />);
      const note = screen.getByTestId(testId);
      if (key !== null) expect(note).toHaveTextContent(EN(key));
      else expect(note).toHaveTextContent(EN("health.medicine.tick.late", { date: "10 Apr 2027", from: "15 Apr 2027", to: "17 Apr 2027" }));
      expect(screen.queryByTestId("medicine-tick-answer-COUNTED")).toBeNull();
      expect(medicineBlocking(check, choices(), { checkFailed: false, backdatedDosing: false })).toBe(false);
      unmount();
    }
  });
});

describe("F18: the tick fever note and the farm's tick drug", () => {
  it("shows the handling note for a tick fever medicine", () => {
    render(<Harness check={{ ...RX_CHECK, substances: ["imidocarb"] }} />);
    expect(screen.getByTestId("medicine-tick-fever-note")).toHaveTextContent(EN("health.medicine.tickFeverNote"));
  });

  it("names the farm's tick drug in each state, never 'pyrethroids only' once they failed", () => {
    for (const drug of ["PYRETHROID", "AMITRAZ", "VET"] as const) {
      const { unmount } = render(
        <Harness
          check={{
            ...TICK_CHECK,
            tick_drug: { drug, failures: [] },
            cautions:
              drug === "PYRETHROID"
                ? []
                : [{ kind: "NON_PYRETHROID_ACARICIDE", animal_id: null, params: { substance: "fipronil", farm_drug: drug } }],
          }}
          scope="bucket"
          products={[DELTA]}
        />,
      );
      expect(screen.getByTestId("medicine-tick-drug")).toHaveTextContent(EN(`health.medicine.tickDrug.${drug}`));
      if (drug !== "PYRETHROID") {
        expect(screen.getByTestId("medicine-panel")).not.toHaveTextContent(/pyrethroids only/i);
      }
      unmount();
    }
  });
});
