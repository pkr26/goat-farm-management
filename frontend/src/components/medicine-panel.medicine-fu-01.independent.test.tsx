/**
 * medicine-fu-01, independent tests (verification round 1): the medicine
 * panel's paperwork and tick question as the save gate reads them.
 *
 * - 'Vet's authority' lets a record keep an earlier 'Not for sale until'
 *   date than the medicine's rule. The panel may fill it from the vet and
 *   the prescription only when an earlier date is typed (the check's
 *   below_rule), only with the vet's name, and once per check: a cleared
 *   authority stays clear, so the save waits again.
 * - The save waits for the paperwork unless it was already given (the
 *   escape) or the drug is a banned one already given (MISSING by itself).
 * - A pen's tick question waits for its answer and, for COUNTED, a count for
 *   each of the asked number of eligible goats; a question not asked never
 *   waits.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import type { MedicineCheckOut, TickCheckAskOut } from "@/api/generated/models";
import { MedicinePanel, medicineBlocking, type PanelProduct } from "@/components/medicine-panel";
import { NO_MEDICINE_CHOICES, type MedicineChoices } from "@/lib/medicines";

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
const ANIMALS = [11, 12, 13, 14, 15, 16].map((id) => ({ id, tag: `T-${id}` }));
const RX_CHECK: MedicineCheckOut = {
  ...READY,
  substances: ["oxytetracycline"],
  withdrawal: { days: 28, rule: "TABLE", until: "2027-05-08", course_days: 1 },
  prescription: { substances: ["oxytetracycline"], reserve: [], category: "D", culture_only: false },
};

function choices(patch: Partial<MedicineChoices> = {}): MedicineChoices {
  return { ...NO_MEDICINE_CHOICES, ...patch };
}

function Harness({
  check,
  initial,
  vetName,
  onChoices,
}: {
  check: MedicineCheckOut;
  initial: MedicineChoices;
  vetName: string;
  onChoices: (next: MedicineChoices) => void;
}) {
  const [state, setState] = useState(initial);
  return (
    <MedicinePanel
      check={check}
      status="ready"
      scope="animal"
      eventType="TREATMENT"
      recordDate=""
      today={TODAY}
      animals={ANIMALS.slice(0, 1)}
      products={[OXY]}
      linkedBatchDuty={false}
      offerNoMedicine={false}
      choices={state}
      vetName={vetName}
      onChange={(next) => {
        setState(next);
        onChoices(next);
      }}
    />
  );
}

describe("'Vet's authority' is filled only for an earlier date, with the vet's name, once", () => {
  it("never fills it while no earlier date is typed", () => {
    const onChoices = vi.fn();
    render(
      <Harness
        check={{ ...RX_CHECK, below_rule: false }}
        initial={choices({ prescriptionRef: "Rx 12" })}
        vetName="Dr Rao"
        onChoices={onChoices}
      />,
    );
    expect(screen.queryByTestId("medicine-authority-input")).toBeNull();
    for (const [next] of onChoices.mock.calls as [MedicineChoices][]) expect(next.authority).toBe("");
  });

  it("never fills it without the vet's name, and the save waits for it", () => {
    const onChoices = vi.fn();
    const check = { ...RX_CHECK, below_rule: true };
    const initial = choices({ prescriptionRef: "Rx 12" });
    render(<Harness check={check} initial={initial} vetName="" onChoices={onChoices} />);
    expect(screen.getByTestId("medicine-authority-input")).toHaveValue("");
    for (const [next] of onChoices.mock.calls as [MedicineChoices][]) expect(next.authority).toBe("");
    expect(medicineBlocking(check, initial, { checkFailed: false, backdatedDosing: false, vetName: "" })).toBe(true);
  });

  it("keeps a cleared authority clear for the same check, so the save waits again", async () => {
    const user = userEvent.setup();
    const onChoices = vi.fn();
    const check = { ...RX_CHECK, below_rule: true };
    render(
      <Harness check={check} initial={choices({ prescriptionRef: "Rx 12" })} vetName="Dr Rao" onChoices={onChoices} />,
    );
    const input = await screen.findByDisplayValue("Dr Rao, Rx 12");
    await user.clear(input);
    expect(screen.getByTestId("medicine-authority-input")).toHaveValue("");
    const last = onChoices.mock.lastCall![0] as MedicineChoices;
    expect(last.authority).toBe("");
    expect(medicineBlocking(check, last, { checkFailed: false, backdatedDosing: false, vetName: "Dr Rao" })).toBe(true);
  });
});

describe("the save gate for the paperwork", () => {
  const gate = { checkFailed: false, backdatedDosing: false };

  it("waits for the vet and the reference, unless already given or a banned drug already given", () => {
    expect(medicineBlocking(RX_CHECK, choices({ prescriptionRef: "Rx 1" }), { ...gate, vetName: "" })).toBe(true);
    expect(medicineBlocking(RX_CHECK, choices(), { ...gate, vetName: "Dr Rao" })).toBe(true);
    expect(medicineBlocking(RX_CHECK, choices({ prescriptionRef: "  " }), { ...gate, vetName: "Dr Rao" })).toBe(true);
    expect(medicineBlocking(RX_CHECK, choices({ prescriptionRef: "Rx 1" }), { ...gate, vetName: "Dr Rao" })).toBe(false);
    expect(medicineBlocking(RX_CHECK, choices({ prescriptionMissing: true }), { ...gate, vetName: "" })).toBe(false);
    expect(medicineBlocking(RX_CHECK, choices({ prohibitedGiven: true }), { ...gate, vetName: "" })).toBe(false);
  });

  it("waits for a reserve antibiotic's justification, and only a culture result where only one will do", () => {
    const reserve: MedicineCheckOut = {
      ...READY,
      prescription: {
        substances: ["enrofloxacin"],
        reserve: ["enrofloxacin"],
        category: "B",
        culture_only: false,
      },
    };
    const facts = choices({ prescriptionRef: "Rx 1" });
    const withVet = { ...gate, vetName: "Dr Rao" };
    expect(medicineBlocking(reserve, facts, withVet)).toBe(true);
    const reasoned = { ...facts, justificationKind: "VET_REASON" as const, justification: "No response to OTC" };
    expect(medicineBlocking(reserve, reasoned, withVet)).toBe(false);
    const lot = { ...reserve, prescription: { ...reserve.prescription!, culture_only: true, culture_reason: "BAKRID_LOT" as const } };
    expect(medicineBlocking(lot, reasoned, withVet)).toBe(true);
    expect(
      medicineBlocking(lot, { ...facts, justificationKind: "CULTURE", justification: "ADDL 1234" }, withVet),
    ).toBe(false);
  });
});

describe("the save gate for a pen's tick question", () => {
  const gate = { checkFailed: false, backdatedDosing: false, vetName: "" };
  const ask: TickCheckAskOut = {
    asked: true,
    reason: "ASK",
    treated_on: TODAY,
    recheck_from: "2027-04-15",
    recheck_to: "2027-04-17",
    substances: ["cypermethrin"],
    classes: ["PYRETHROID"],
    count_goats: 5,
    max_ticks: 999,
    min_ticks_before: 20,
    eligible_animal_ids: [11, 12, 13, 14, 15],
    ineligible: [{ animal_id: 16, why: "RECENTLY_TREATED" }],
  };
  const check: MedicineCheckOut = { ...READY, substances: ["cypermethrin"], acaricide: true, tick_check: ask };
  const rows = (ids: number[], ticks = "12") => ids.map((animalId) => ({ animalId, ticks }));

  it("waits for an answer, and for COUNTED a valid count on each asked eligible goat", () => {
    expect(medicineBlocking(check, choices(), gate)).toBe(true);
    expect(medicineBlocking(check, choices({ tickAnswer: "COUNTED", tickRows: rows([11, 12, 13, 14]) }), gate)).toBe(
      true,
    );
    // A goat the check bars (given another tick drug days before) is no count.
    expect(
      medicineBlocking(check, choices({ tickAnswer: "COUNTED", tickRows: rows([11, 12, 13, 14, 16]) }), gate),
    ).toBe(true);
    // A count of 0 is no count before treating (1 to the check's largest).
    expect(
      medicineBlocking(
        check,
        choices({ tickAnswer: "COUNTED", tickRows: [...rows([11, 12, 13, 14]), { animalId: 15, ticks: "0" }] }),
        gate,
      ),
    ).toBe(true);
    expect(
      medicineBlocking(check, choices({ tickAnswer: "COUNTED", tickRows: rows([11, 12, 13, 14, 15]) }), gate),
    ).toBe(false);
    for (const answer of ["NOT_COUNTED", "NO_TICKS", "TEST_DIP"] as const) {
      expect(medicineBlocking(check, choices({ tickAnswer: answer }), gate)).toBe(false);
    }
  });

  it("never waits for a question it does not ask", () => {
    for (const reason of ["LATE", "SAME_TREATMENT", "SPOT_ONLY_PEN"] as const) {
      expect(medicineBlocking({ ...check, tick_check: { ...ask, asked: false, reason } }, choices(), gate)).toBe(false);
    }
  });
});
