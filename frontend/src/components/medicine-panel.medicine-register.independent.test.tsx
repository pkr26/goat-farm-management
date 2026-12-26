/**
 * The record form's medicine panel: the independent tester's cases
 * (medicine-register, verification round 1).
 *
 * - A caution no product of the record carries (the Bakrid lot's
 *   withdrawal) cannot be answered by leaving a drug out: only by leaving the
 *   goat out of a pen record, or 'Given anyway'.
 * - A one-goat record has no pen to leave her out of: 'Given anyway' only.
 * - 'Given anyway, for every marked goat' answers the goats' cautions, never
 *   a product caution, which is answered once for the record.
 * - The dose-day question is asked only for a record dated before today,
 *   and a failed check asks it only for a dosing record.
 * - Telugu renders from the catalog, never a raw key.
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import type { MedicineCheckOut } from "@/api/generated/models";
import { MedicinePanel, medicineBlocking, type PanelProduct } from "@/components/medicine-panel";
import { formatDate } from "@/lib/format";
import { LanguageProvider, translate } from "@/lib/i18n";
import { NO_MEDICINE_CHOICES, type MedicineChoices } from "@/lib/medicines";

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const TE = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

const TODAY = "2027-04-01";
const YESTERDAY = "2027-03-31";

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
const ANIMALS = [
  { id: 21, tag: "MK-021" },
  { id: 22, tag: "MK-022" },
];

const BAKRID = {
  kind: "BAKRID_WITHDRAWAL",
  animal_id: 21,
  animal_tag: "MK-021",
  requires_ack: true,
  params: { festival: "2027-05-17" },
};

function Harness({
  check,
  onChoices,
  scope = "bucket",
  eventType = "DEWORMING",
  recordDate = "",
  status = "ready",
}: {
  check: MedicineCheckOut | undefined;
  onChoices?: (next: MedicineChoices) => void;
  scope?: "animal" | "bucket" | "batch";
  eventType?: string;
  recordDate?: string;
  status?: "loading" | "error" | "ready";
}) {
  const [state, setState] = useState<MedicineChoices>(NO_MEDICINE_CHOICES);
  return (
    <MedicinePanel
      check={check}
      status={status}
      scope={scope}
      eventType={eventType}
      recordDate={recordDate}
      today={TODAY}
      animals={scope === "animal" ? [] : ANIMALS}
      products={[FEN, LEV]}
      linkedBatchDuty={false}
      offerNoMedicine={false}
      choices={state}
      onChange={(next) => {
        setState(next);
        onChoices?.(next);
      }}
    />
  );
}

describe("MedicinePanel: answers that fit the caution", () => {
  it("offers no 'Gave the rest' for the Bakrid lot's withdrawal: leave him out or 'Given anyway'", async () => {
    const user = userEvent.setup();
    let latest: MedicineChoices = NO_MEDICINE_CHOICES;
    render(<Harness check={{ ...READY, cautions: [BAKRID] }} onChoices={(next) => (latest = next)} />);
    const box = screen.getByTestId("medicine-caution-BAKRID_WITHDRAWAL-21");
    expect(box).toHaveTextContent(
      EN("health.medicine.caution.bakridWithdrawal", { date: "17 May 2027" }).slice(0, 30),
    );
    expect(within(box).queryByTestId("medicine-omit-21")).not.toBeInTheDocument();
    await user.click(within(box).getByTestId("medicine-leave-out-21"));
    expect(latest.leftOut).toEqual([21]);
    expect(latest.omitted).toEqual({});
  });

  it("answers a one-goat record's caution with 'Given anyway' only", async () => {
    const user = userEvent.setup();
    let latest: MedicineChoices = NO_MEDICINE_CHOICES;
    const caution = { ...BAKRID, kind: "LEVAMISOLE_LATE_PREGNANCY", params: { gestation_day: 104 } };
    render(
      <Harness
        scope="animal"
        check={{ ...READY, cautions: [caution] }}
        onChoices={(next) => (latest = next)}
      />,
    );
    const box = screen.getByTestId("medicine-caution-LEVAMISOLE_LATE_PREGNANCY-21");
    expect(within(box).queryByTestId("medicine-omit-21")).not.toBeInTheDocument();
    expect(within(box).queryByTestId("medicine-leave-out-21")).not.toBeInTheDocument();
    await user.click(within(box).getByTestId("medicine-ack-LEVAMISOLE_LATE_PREGNANCY-21"));
    expect(latest.acknowledged).toEqual(["LEVAMISOLE_LATE_PREGNANCY:21"]);
  });

  it("ticks every goat's caution with 'Tick all', never the record's product caution", async () => {
    const user = userEvent.setup();
    let latest: MedicineChoices = NO_MEDICINE_CHOICES;
    const check: MedicineCheckOut = {
      ...READY,
      cautions: [
        { kind: "ORGANOPHOSPHATE", animal_id: null, requires_ack: true, params: { substance: "diazinon" } },
        BAKRID,
        { ...BAKRID, animal_id: 22, animal_tag: "MK-022" },
      ],
    };
    render(<Harness check={check} onChoices={(next) => (latest = next)} />);
    expect(screen.getByTestId("medicine-caution-ORGANOPHOSPHATE")).toHaveTextContent(
      EN("health.medicine.everyGoat"),
    );
    await user.click(screen.getByTestId("medicine-ack-all"));
    expect([...latest.acknowledged].sort()).toEqual(["BAKRID_WITHDRAWAL:21", "BAKRID_WITHDRAWAL:22"]);
    // The product caution still waits for its own answer.
    expect(medicineBlocking(check, latest, { checkFailed: false, backdatedDosing: false })).toBe(true);
    await user.click(screen.getByTestId("medicine-ack-ORGANOPHOSPHATE-all"));
    expect(latest.acknowledged).toContain("ORGANOPHOSPHATE:*");
    expect(medicineBlocking(check, latest, { checkFailed: false, backdatedDosing: false })).toBe(false);
  });
});

describe("MedicinePanel: the dose-day question", () => {
  it("is not asked for a record dated today, whatever the check says", () => {
    render(<Harness check={{ ...READY, dose_day_matters: true }} recordDate="" />);
    expect(screen.queryByTestId("medicine-dose-day")).not.toBeInTheDocument();
  });

  it("is asked for a backdated record the check says it matters for", async () => {
    const user = userEvent.setup();
    let latest: MedicineChoices = NO_MEDICINE_CHOICES;
    render(
      <Harness
        check={{ ...READY, dose_day_matters: true }}
        recordDate={YESTERDAY}
        onChoices={(next) => (latest = next)}
      />,
    );
    expect(screen.getByTestId("medicine-dose-day")).toHaveTextContent(EN("health.medicine.doseDayTitle"));
    await user.click(screen.getByTestId("medicine-dose-day-today"));
    expect(latest.doseDay).toBe("today");
  });

  it("is asked after a failed check only for a dosing record, not a vaccination", () => {
    const { unmount } = render(
      <Harness check={undefined} status="error" eventType="VACCINE" recordDate={YESTERDAY} />,
    );
    expect(screen.queryByTestId("medicine-dose-day")).not.toBeInTheDocument();
    unmount();
    render(<Harness check={undefined} status="error" eventType="TREATMENT" recordDate={YESTERDAY} />);
    expect(screen.getByTestId("medicine-dose-day")).toBeInTheDocument();
  });
});

describe("MedicinePanel in Telugu", () => {
  it("renders the Bakrid caution and the dose-day question from the te catalog", () => {
    render(
      <LanguageProvider initialLanguage="te">
        <Harness check={{ ...READY, dose_day_matters: true, cautions: [BAKRID] }} recordDate={YESTERDAY} />
      </LanguageProvider>,
    );
    const day = screen.getByTestId("medicine-dose-day");
    expect(day).toHaveTextContent(TE("health.medicine.doseDayTitle"));
    expect(TE("health.medicine.doseDayTitle")).not.toBe(EN("health.medicine.doseDayTitle"));
    const box = screen.getByTestId("medicine-caution-BAKRID_WITHDRAWAL-21");
    expect(box).toHaveTextContent(TE("health.medicine.choice.givenAnyway"));
    expect(box).toHaveTextContent(TE("health.medicine.choice.leaveOut"));
    expect(box.textContent ?? "").not.toContain("health.medicine.");
  });
});

// ---------------------------------------------------------------------------
// Verification round 4: a course recorded once with 'Days given' is a dose
// on each of its days (the round-3 repair). Its marks say so in the worker's
// words, and on a pen record each is answered on the goat's own row by
// leaving the drug its mark names out for her, as a single dose's mark is.
// ---------------------------------------------------------------------------

const CLO: PanelProduct = { id: 3, name: "Closantel 5%", substances: ["closantel"] };

function CourseHarness({
  check,
  products,
  onChoices,
}: {
  check: MedicineCheckOut;
  products: readonly PanelProduct[];
  onChoices?: (next: MedicineChoices) => void;
}) {
  const [state, setState] = useState<MedicineChoices>(NO_MEDICINE_CHOICES);
  return (
    <MedicinePanel
      check={check}
      status="ready"
      scope="bucket"
      eventType="DEWORMING"
      recordDate=""
      today={TODAY}
      animals={ANIMALS}
      products={products}
      linkedBatchDuty={false}
      offerNoMedicine={false}
      choices={state}
      onChange={(next) => {
        setState(next);
        onChoices?.(next);
      }}
    />
  );
}

const CLOSANTEL_COURSE = {
  kind: "SALICYLANILIDE_REPEAT",
  animal_id: 21,
  animal_tag: "MK-021",
  requires_ack: true,
  params: { course_days: 3 },
};

const LEVAMISOLE_COURSE = {
  kind: "LEVAMISOLE_LATE_PREGNANCY",
  animal_id: 22,
  animal_tag: "MK-022",
  requires_ack: true,
  params: { gestation_day: 100, course_days: 3 },
};

describe("MedicinePanel (round 4): a course's marks", () => {
  it("names a closantel course as its own repeat and leaves closantel out for that goat", async () => {
    const user = userEvent.setup();
    let latest: MedicineChoices = NO_MEDICINE_CHOICES;
    const check: MedicineCheckOut = { ...READY, cautions: [CLOSANTEL_COURSE] };
    render(<CourseHarness check={check} products={[FEN, CLO]} onChoices={(next) => (latest = next)} />);
    const box = screen.getByTestId("medicine-caution-SALICYLANILIDE_REPEAT-21");
    expect(box).toHaveTextContent(EN("health.medicine.caution.salicylanilideCourse", { days: 3 }));
    // Not the two-drugs sentence: the record gives one closantel-type drug.
    expect(box).not.toHaveTextContent(EN("health.medicine.caution.salicylanilideTwice"));
    expect(box.textContent ?? "").not.toContain("{days}");
    expect(medicineBlocking(check, latest, { checkFailed: false, backdatedDosing: false })).toBe(true);
    const omit = within(box).getByTestId("medicine-omit-21");
    expect(omit).toHaveTextContent(EN("health.medicine.choice.omit", { drug: CLO.name }));
    await user.click(omit);
    expect(latest.omitted).toEqual({ 21: [CLO.id] });
    expect(latest.acknowledged).toEqual([]);
    expect(latest.leftOut).toEqual([]);
  });

  it("names the gestation day a levamisole course's last dose reaches, and leaves levamisole out for her", async () => {
    const user = userEvent.setup();
    let latest: MedicineChoices = NO_MEDICINE_CHOICES;
    const check: MedicineCheckOut = { ...READY, cautions: [LEVAMISOLE_COURSE] };
    render(<CourseHarness check={check} products={[FEN, LEV]} onChoices={(next) => (latest = next)} />);
    const box = screen.getByTestId("medicine-caution-LEVAMISOLE_LATE_PREGNANCY-22");
    expect(box).toHaveTextContent(EN("health.medicine.caution.levamisoleLateCourse", { day: 100 }));
    expect(box).not.toHaveTextContent(EN("health.medicine.caution.levamisoleLateBucket"));
    await user.click(within(box).getByTestId("medicine-omit-22"));
    expect(latest.omitted).toEqual({ 22: [LEV.id] });
    // 'Given anyway' stays the honest other answer.
    await user.click(within(box).getByTestId("medicine-ack-LEVAMISOLE_LATE_PREGNANCY-22"));
    expect(latest.acknowledged).toEqual(["LEVAMISOLE_LATE_PREGNANCY:22"]);
  });

  it("renders both course sentences from the te catalog", () => {
    render(
      <LanguageProvider initialLanguage="te">
        <CourseHarness check={{ ...READY, cautions: [CLOSANTEL_COURSE, LEVAMISOLE_COURSE] }} products={[FEN, CLO, LEV]} />
      </LanguageProvider>,
    );
    const closantel = screen.getByTestId("medicine-caution-SALICYLANILIDE_REPEAT-21");
    expect(closantel).toHaveTextContent(TE("health.medicine.caution.salicylanilideCourse", { days: 3 }));
    expect(TE("health.medicine.caution.salicylanilideCourse", { days: 3 })).not.toBe(
      EN("health.medicine.caution.salicylanilideCourse", { days: 3 }),
    );
    const levamisole = screen.getByTestId("medicine-caution-LEVAMISOLE_LATE_PREGNANCY-22");
    expect(levamisole).toHaveTextContent(TE("health.medicine.caution.levamisoleLateCourse", { day: 100 }));
    for (const box of [closantel, levamisole]) {
      expect(box.textContent ?? "").not.toContain("health.medicine.");
      expect(box.textContent ?? "").not.toMatch(/\{(days|day)\}/);
    }
  });
});

// ---------------------------------------------------------------------------
// Verification round 5: two products that give the same closantel-type drug
// on one record are two closantel doses at once (register Q18: never within
// 21 days of another salicylanilide; the closantel label's "do not exceed").
// When the check marks the goat, the panel says "Two closantel-type drugs in
// one record: give only one" in the worker's words, in English and Telugu,
// beside both dose lines, and Save waits for her answer; on a one-goat
// record that answer is 'Given anyway' (or picking one product), never a
// leave-out from a pen she is not in.
// ---------------------------------------------------------------------------

const CLOMECVET: PanelProduct = { id: 4, name: "Clomecvet", substances: ["closantel", "ivermectin"] };

const TWO_CLOSANTEL_DOSES = {
  kind: "SALICYLANILIDE_REPEAT",
  animal_id: 21,
  animal_tag: "MK-021",
  requires_ack: true,
  params: {},
};

const DOUBLE_DOSE_CHECK: MedicineCheckOut = {
  ...READY,
  cautions: [TWO_CLOSANTEL_DOSES],
  doses: [
    {
      animal_id: 21,
      product_id: CLO.id,
      substance: "closantel",
      weight_kg: 22.4,
      weight_date: TODAY,
      band_kg: null,
      mg: 224,
      ml: 4.4,
      own_weight: false,
      dilute: false,
      note: null,
    },
    {
      animal_id: 21,
      product_id: CLOMECVET.id,
      substance: null,
      weight_kg: null,
      weight_date: null,
      band_kg: null,
      mg: null,
      ml: null,
      own_weight: false,
      dilute: false,
      note: "BY_LABEL",
    },
  ],
};

function OneGoatHarness({
  check,
  onChoices,
}: {
  check: MedicineCheckOut;
  onChoices?: (next: MedicineChoices) => void;
}) {
  const [state, setState] = useState<MedicineChoices>(NO_MEDICINE_CHOICES);
  return (
    <MedicinePanel
      check={check}
      status="ready"
      scope="animal"
      eventType="DEWORMING"
      recordDate=""
      today={TODAY}
      animals={[]}
      products={[CLO, CLOMECVET]}
      linkedBatchDuty={false}
      offerNoMedicine={false}
      choices={state}
      onChange={(next) => {
        setState(next);
        onChoices?.(next);
      }}
    />
  );
}

describe("MedicinePanel (round 5): two products of one closantel-type drug", () => {
  it("names the double dose on one goat's record and waits for her answer before saving", async () => {
    const user = userEvent.setup();
    let latest: MedicineChoices = NO_MEDICINE_CHOICES;
    render(<OneGoatHarness check={DOUBLE_DOSE_CHECK} onChoices={(next) => (latest = next)} />);
    const box = screen.getByTestId("medicine-caution-SALICYLANILIDE_REPEAT-21");
    expect(box).toHaveTextContent(EN("health.medicine.caution.salicylanilideTwice"));
    expect(box).not.toHaveTextContent(EN("health.medicine.caution.salicylanilideCourse", { days: 2 }));
    expect(box.textContent ?? "").not.toMatch(/\{[a-z]+\}/);
    expect(within(box).queryByTestId("medicine-leave-out-21")).not.toBeInTheDocument();
    expect(screen.getByTestId("medicine-doses")).toBeInTheDocument();
    expect(medicineBlocking(DOUBLE_DOSE_CHECK, latest, { checkFailed: false, backdatedDosing: false })).toBe(
      true,
    );
    await user.click(within(box).getByTestId("medicine-ack-SALICYLANILIDE_REPEAT-21"));
    expect(latest.acknowledged).toEqual(["SALICYLANILIDE_REPEAT:21"]);
    expect(medicineBlocking(DOUBLE_DOSE_CHECK, latest, { checkFailed: false, backdatedDosing: false })).toBe(
      false,
    );
  });

  it("names the double dose from the te catalog", () => {
    render(
      <LanguageProvider initialLanguage="te">
        <OneGoatHarness check={DOUBLE_DOSE_CHECK} />
      </LanguageProvider>,
    );
    const box = screen.getByTestId("medicine-caution-SALICYLANILIDE_REPEAT-21");
    expect(box).toHaveTextContent(TE("health.medicine.caution.salicylanilideTwice"));
    expect(TE("health.medicine.caution.salicylanilideTwice")).not.toBe(
      EN("health.medicine.caution.salicylanilideTwice"),
    );
    expect(box).toHaveTextContent(TE("health.medicine.choice.givenAnyway"));
    expect(box.textContent ?? "").not.toContain("health.medicine.");
  });
});

// ---------------------------------------------------------------------------
// Verification round 7 (convergence). A pen's medicine panel: P2 step 8
// ("Read 'Not for sale until'") and step 5 ("Give each goat the dose the app
// shows") are read goat by goat. The panel shows the pen's hold, names every
// goat whose own hold differs (a goat left out of the closantel holds only her
// fenbendazole's 16 days) with her own date, and each goat's dose under her
// own tag, never a dose line for a medicine not picked now; a goat without a
// weight from the dose day is told to weigh first, with no ml. While the
// record is checked again none of it shows (the round-6 repair). In English
// and Telugu.
// ---------------------------------------------------------------------------

const PEN_GOATS = [
  { id: 31, tag: "FD-031" },
  { id: 32, tag: "FD-032" },
  { id: 33, tag: "FD-033" },
];
const FEN_R7: PanelProduct = {
  id: 1,
  name: "Fenbendazole 2.5%",
  substances: ["fenbendazole"],
  strengths: { fenbendazole: 25 },
};
const CLO_R7: PanelProduct = {
  id: 3,
  name: "Closantel 5%",
  substances: ["closantel"],
  strengths: { closantel: 50 },
};
const PEN_CHECK: MedicineCheckOut = {
  ...READY,
  substances: ["fenbendazole", "closantel"],
  withdrawal: {
    days: 56,
    rule: "TABLE",
    until: "2027-05-27",
    course_days: 1,
    source_substance: "closantel",
  },
  effective_until: "2027-05-27",
  rows: [{ animal_id: 32, until: "2027-04-17", rule: "TABLE", substances: ["fenbendazole"] }],
  doses: [
    {
      animal_id: 31,
      product_id: 3,
      substance: "closantel",
      weight_kg: 22.4,
      weight_date: TODAY,
      band_kg: null,
      mg: 224,
      ml: 4.4,
      own_weight: false,
      dilute: false,
      note: null,
    },
    {
      animal_id: 31,
      product_id: 1,
      substance: "fenbendazole",
      weight_kg: 22.4,
      weight_date: TODAY,
      band_kg: 25,
      mg: 250,
      ml: 10,
      own_weight: false,
      dilute: false,
      note: null,
    },
    {
      animal_id: 32,
      product_id: 1,
      substance: "fenbendazole",
      weight_kg: 31,
      weight_date: TODAY,
      band_kg: 35,
      mg: 350,
      ml: 14,
      own_weight: false,
      dilute: false,
      note: null,
    },
    {
      animal_id: 33,
      product_id: 3,
      substance: "closantel",
      weight_kg: null,
      weight_date: null,
      band_kg: null,
      mg: null,
      ml: null,
      own_weight: false,
      dilute: false,
      note: "WEIGH_FIRST",
    },
    // A line for a medicine that is not picked now (another bottle's ml):
    // never shown, whatever the answer holds.
    {
      animal_id: 33,
      product_id: 9,
      substance: "levamisole",
      weight_kg: 18,
      weight_date: TODAY,
      band_kg: null,
      mg: 216,
      ml: 7.2,
      own_weight: false,
      dilute: false,
      note: null,
    },
  ],
};

function PenHarness({ check, status }: { check: MedicineCheckOut | undefined; status: "loading" | "error" | "ready" }) {
  const [state, setState] = useState<MedicineChoices>(NO_MEDICINE_CHOICES);
  return (
    <MedicinePanel
      check={check}
      status={status}
      scope="bucket"
      eventType="DEWORMING"
      recordDate=""
      today={TODAY}
      animals={PEN_GOATS}
      products={[FEN_R7, CLO_R7]}
      linkedBatchDuty={false}
      offerNoMedicine={false}
      choices={state}
      onChange={setState}
    />
  );
}

describe("MedicinePanel (round 7): a pen's holds and doses, goat by goat", () => {
  it("names each goat whose hold differs with her own date, and each goat's dose under her tag", () => {
    render(<PenHarness check={PEN_CHECK} status="ready" />);
    const hold = screen.getByTestId("medicine-hold");
    expect(hold).toHaveTextContent(EN("health.medicine.holdUntil", { date: formatDate("2027-05-27") }));
    expect(hold).toHaveTextContent(EN("health.medicine.rowsTitle"));
    expect(hold).toHaveTextContent(
      EN("health.medicine.row", { tag: "FD-032", date: formatDate("2027-04-17") }),
    );
    // The goats holding the pen's own date are not listed as different.
    expect(hold).not.toHaveTextContent("FD-031:");
    expect(hold).not.toHaveTextContent("FD-033:");
    const doses = screen.getByTestId("medicine-doses");
    const lines = within(doses)
      .getAllByRole("listitem")
      .map((item) => item.textContent ?? "");
    expect(lines).toHaveLength(4);
    expect(lines.filter((line) => line.startsWith("FD-031: "))).toHaveLength(2);
    expect(lines.some((line) => line.startsWith("FD-031: ") && line.includes("4.4 ml (224 mg)"))).toBe(true);
    expect(lines.some((line) => line.startsWith("FD-031: ") && line.includes("10 ml (250 mg)"))).toBe(true);
    expect(lines.some((line) => line.startsWith("FD-032: ") && line.includes("14 ml (350 mg)"))).toBe(true);
    const weighFirst = lines.filter((line) => line.startsWith("FD-033: "));
    expect(weighFirst).toHaveLength(1);
    expect(weighFirst[0]).not.toMatch(/\d ml/);
    // No line of a medicine not picked now.
    expect(doses).not.toHaveTextContent("7.2 ml");
    expect(doses.textContent ?? "").not.toMatch(/\{[a-z]+\}/);
  });

  it("shows none of it while the record is checked again, or after the check failed", () => {
    const { unmount } = render(<PenHarness check={PEN_CHECK} status="loading" />);
    expect(screen.getByTestId("medicine-check-loading")).toBeInTheDocument();
    expect(screen.queryByTestId("medicine-hold")).not.toBeInTheDocument();
    expect(screen.queryByTestId("medicine-doses")).not.toBeInTheDocument();
    expect(screen.queryByText(/FD-032: not for sale until/)).not.toBeInTheDocument();
    unmount();
    render(<PenHarness check={PEN_CHECK} status="error" />);
    expect(screen.queryByTestId("medicine-hold")).not.toBeInTheDocument();
    expect(screen.queryByTestId("medicine-doses")).not.toBeInTheDocument();
  });

  it("names the goats with a different hold from the te catalog", () => {
    render(
      <LanguageProvider initialLanguage="te">
        <PenHarness check={PEN_CHECK} status="ready" />
      </LanguageProvider>,
    );
    const hold = screen.getByTestId("medicine-hold");
    expect(hold).toHaveTextContent(TE("health.medicine.holdUntil", { date: formatDate("2027-05-27") }));
    expect(hold).toHaveTextContent(TE("health.medicine.rowsTitle"));
    expect(hold).toHaveTextContent(
      TE("health.medicine.row", { tag: "FD-032", date: formatDate("2027-04-17") }),
    );
    expect(TE("health.medicine.rowsTitle")).not.toBe(EN("health.medicine.rowsTitle"));
    expect(hold.textContent ?? "").not.toContain("health.medicine.");
  });
});
