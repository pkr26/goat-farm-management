/**
 * The record form's medicine panel, verification round 5 repair: a goat given
 * one drug twice (two of the medicines picked for her give it, or levamisole
 * on a day she already had it) carries the server's DOUBLE_DOSE caution. Its
 * box says which drug, and on a pen 'Gave the rest' leaves out every picked
 * medicine that gives it (tetramisole is levamisole) while she keeps another
 * medicine; 'Given anyway' answers it. The dose line of the second medicine
 * says it gives no dose.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import type { MedicineCheckOut } from "@/api/generated/models";
import { MedicinePanel, type PanelProduct } from "@/components/medicine-panel";
import { translate } from "@/lib/i18n";
import { NO_MEDICINE_CHOICES, type MedicineChoices } from "@/lib/medicines";

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);

const FEN: PanelProduct = { id: 1, name: "Fenbendazole 2.5%", substances: ["fenbendazole"] };
const LEV_A: PanelProduct = { id: 2, name: "Levamisole 3%", substances: ["levamisole"] };
const TET: PanelProduct = { id: 3, name: "Nilverm", substances: ["tetramisole"] };
const GOATS = [
  { id: 11, tag: "MK-11" },
  { id: 12, tag: "MK-12" },
];

const DOUBLED: MedicineCheckOut = {
  applies: true,
  dose_day_matters: false,
  alternatives: [],
  notes: [],
  pairs: [],
  rows: [],
  cautions: [
    {
      kind: "DOUBLE_DOSE",
      animal_id: 11,
      animal_tag: "MK-11",
      requires_ack: true,
      params: { substances: "levamisole,tetramisole" },
    },
  ],
  doses: [
    { animal_id: 11, product_id: 2, substance: "levamisole", weight_kg: 22.4, weight_date: "2027-04-10", mg: 268.8, ml: 8.9 },
    { animal_id: 11, product_id: 3, substance: "tetramisole", note: "DOUBLE_DOSE" },
  ],
};

function Harness({
  onChoices,
  check = DOUBLED,
}: {
  onChoices: (next: MedicineChoices) => void;
  check?: MedicineCheckOut;
}) {
  const [state, setState] = useState<MedicineChoices>({ ...NO_MEDICINE_CHOICES, productIds: [1, 2, 3] });
  return (
    <MedicinePanel
      check={check}
      status="ready"
      scope="bucket"
      eventType="DEWORMING"
      recordDate=""
      today="2027-04-10"
      animals={GOATS}
      products={[FEN, LEV_A, TET]}
      linkedBatchDuty={false}
      offerNoMedicine={false}
      omissionsAllowed
      giverIds={[1, 2, 3]}
      choices={state}
      onChange={(next) => {
        setState(next);
        onChoices(next);
      }}
    />
  );
}

describe("a drug given twice (repair, round 5)", () => {
  it("names the drug, leaves out every medicine giving it with 'Gave the rest', and takes 'Given anyway'", async () => {
    const user = userEvent.setup();
    let latest = NO_MEDICINE_CHOICES;
    render(<Harness onChoices={(next) => (latest = next)} />);
    const box = screen.getByTestId("medicine-caution-DOUBLE_DOSE-11");
    expect(box).toHaveTextContent(
      EN("health.medicine.caution.doubleDose", {
        drugs: `${EN("medicine.substance.levamisole")}, ${EN("medicine.substance.tetramisole")}`,
      }),
    );
    // The second medicine's dose line gives no dose.
    expect(screen.getByTestId("medicine-doses")).toHaveTextContent(
      EN("health.medicine.dose.doubleDose", { substance: EN("medicine.substance.tetramisole") }),
    );
    const omit = screen.getByTestId("medicine-omit-11");
    expect(omit).toHaveTextContent(EN("health.medicine.choice.omit", { drug: "Levamisole 3%, Nilverm" }));
    await user.click(omit);
    expect(latest.omitted).toEqual({ 11: [2, 3] });
    await user.click(screen.getByTestId("medicine-ack-DOUBLE_DOSE-11"));
    expect(latest.acknowledged).toEqual(["DOUBLE_DOSE:11"]);
  });

  it("offers 'Gave only' each medicine of the drug, keeping it and leaving the other out", async () => {
    const user = userEvent.setup();
    let latest = NO_MEDICINE_CHOICES;
    render(<Harness onChoices={(next) => (latest = next)} />);
    expect(screen.getByTestId("medicine-keep-11-2")).toHaveTextContent(
      EN("health.medicine.choice.keepOnly", { drug: "Levamisole 3%" }),
    );
    expect(screen.getByTestId("medicine-keep-11-3")).toHaveTextContent(
      EN("health.medicine.choice.keepOnly", { drug: "Nilverm" }),
    );
    expect(screen.queryByTestId("medicine-keep-11-1")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("medicine-keep-11-2"));
    expect(latest.omitted).toEqual({ 11: [3] });
  });

  it("leaves out every levamisole medicine when she had it earlier the same day", async () => {
    const user = userEvent.setup();
    let latest = NO_MEDICINE_CHOICES;
    const earlier: MedicineCheckOut = {
      ...DOUBLED,
      cautions: [
        {
          kind: "DOUBLE_DOSE",
          animal_id: 11,
          animal_tag: "MK-11",
          requires_ack: true,
          params: { substances: "levamisole", date: "2027-04-10" },
        },
      ],
    };
    render(<Harness check={earlier} onChoices={(next) => (latest = next)} />);
    expect(screen.getByTestId("medicine-caution-DOUBLE_DOSE-11")).toHaveTextContent(
      EN("health.medicine.caution.doubleDoseDay", {
        drugs: EN("medicine.substance.levamisole"),
        date: "10 Apr 2027",
      }).slice(0, 20),
    );
    expect(screen.queryByTestId("medicine-keep-11-2")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("medicine-omit-11"));
    expect(latest.omitted).toEqual({ 11: [2, 3] });
  });
});
