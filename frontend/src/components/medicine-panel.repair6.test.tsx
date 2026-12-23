/**
 * The record form's medicine panel, verification round 6 repair: what the
 * check answered (each goat's dose and the strength it is worked out from,
 * the 'Not for sale until' date and its rows, the marks and cautions, the
 * pairs, notes, manure heap, acaricide steps, FMD caution, the course the
 * hold counts) is shown only while the check's status is "ready", the answer
 * for the record exactly as it stands. While the check loads the panel says
 * it is checking and shows none of an earlier answer; a failed check shows
 * its failed line and none of it either; a dose line always names a medicine
 * picked now.
 */

import { render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it } from "vitest";

import type { MedicineCheckOut } from "@/api/generated/models";
import { MedicinePanel, type PanelProduct } from "@/components/medicine-panel";
import { setActiveLanguage } from "@/lib/active-language";
import { formatDate } from "@/lib/format";
import { LanguageProvider, translate } from "@/lib/i18n";
import { NO_MEDICINE_CHOICES, type MedicineChoices } from "@/lib/medicines";

const EN = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const TE = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

const TODAY = "2027-04-10";

afterEach(() => setActiveLanguage("en"));

const LEV: PanelProduct = {
  id: 2,
  name: "Levamisole 3%",
  substances: ["levamisole"],
  strengths: { levamisole: 30 },
};
const AMP: PanelProduct = { id: 6, name: "Amprolium 20%", substances: ["amprolium"], strengths: { amprolium: 200 } };
const GOATS = [
  { id: 11, tag: "MK-11" },
  { id: 12, tag: "MK-12" },
];

/** An answer naming every part the panel can show from a check. */
const FULL: MedicineCheckOut = {
  applies: true,
  dose_day_matters: false,
  substances: ["levamisole", "amprolium"],
  alternatives: [],
  withdrawal: { days: 56, rule: "TABLE", until: "2027-06-05", course_days: 5 },
  effective_until: "2027-06-05",
  below_rule: true,
  archived_matches: [{ id: 40, name: "Old Levamisole", kind: "MEDICINE", route: "ORAL" }],
  rows: [{ animal_id: 12, until: "2027-06-09", rule: "TABLE", substances: ["levamisole"] }],
  manure_heap_until: "2027-05-22",
  acaricide: true,
  test_dip: true,
  fmd_blemish_caution_until: "2027-06-09",
  pairs: [{ pair: "SALE_STOCK_OR_KID", substances: ["fenbendazole", "levamisole"], animal_ids: [11] }],
  notes: [{ kind: "SALE_STOCK_PAIR", animal_id: 11, params: {} }],
  cautions: [
    {
      kind: "SALICYLANILIDE_REPEAT",
      animal_id: 11,
      animal_tag: "MK-11",
      requires_ack: true,
      params: { date: "2027-04-01" },
    },
    { kind: "ORGANOPHOSPHATE", animal_id: null, requires_ack: true, params: { drug: "Butox" } },
  ],
  doses: [
    {
      animal_id: 11,
      product_id: 2,
      substance: "levamisole",
      weight_kg: 22.4,
      weight_date: TODAY,
      band_kg: null,
      mg: 268.8,
      ml: 8.9,
      own_weight: false,
      dilute: false,
      note: null,
    },
  ],
};

/** Every element the panel renders from a check's answer. */
const ANSWER_TEST_IDS = [
  "medicine-hold",
  "medicine-hold-basis",
  "medicine-archived-40",
  "medicine-doses",
  "medicine-dose-strengths",
  "medicine-dose-strength-2",
  "medicine-cautions",
  "medicine-caution-SALICYLANILIDE_REPEAT-11",
  "medicine-caution-ORGANOPHOSPHATE",
  "medicine-pairs",
  "medicine-notes",
  "medicine-manure",
  "medicine-acaricide",
  "medicine-test-dip",
  "medicine-fmd",
];

function Harness({
  check,
  status,
  initial = NO_MEDICINE_CHOICES,
  products = [LEV, AMP],
  failureReason = null,
}: {
  check: MedicineCheckOut | undefined;
  status: "loading" | "error" | "ready";
  initial?: MedicineChoices;
  products?: PanelProduct[];
  failureReason?: string | null;
}) {
  const [state, setState] = useState(initial);
  return (
    <MedicinePanel
      check={check}
      status={status}
      scope="bucket"
      eventType="DEWORMING"
      recordDate=""
      today={TODAY}
      animals={GOATS}
      products={products}
      linkedBatchDuty={false}
      offerNoMedicine={false}
      choices={state}
      onChange={setState}
      failureReason={failureReason}
    />
  );
}

const picked = (...ids: number[]): MedicineChoices => ({ ...NO_MEDICINE_CHOICES, productIds: ids });

function expectNoAnswer() {
  for (const id of ANSWER_TEST_IDS) expect(screen.queryByTestId(id), id).not.toBeInTheDocument();
  const panel = screen.getByTestId("medicine-panel");
  expect(panel).not.toHaveTextContent(EN("health.medicine.holdUntil", { date: formatDate("2027-06-05") }));
  expect(panel).not.toHaveTextContent("8.9 ml");
  expect(panel).not.toHaveTextContent(EN("health.medicine.amproliumHint"));
  // The course box shows the crew's own answer only, never the answer's course.
  expect(screen.getByTestId("medicine-course-days")).toHaveValue("");
}

describe("the panel shows an answer only for the record as it stands (round 6)", () => {
  it("renders every part of a ready answer (the fixture the cases below withhold)", () => {
    render(<Harness check={FULL} status="ready" initial={picked(2, 6)} />);
    for (const id of ANSWER_TEST_IDS) expect(screen.getByTestId(id), id).toBeInTheDocument();
    expect(screen.queryByTestId("medicine-check-loading")).not.toBeInTheDocument();
    expect(screen.getByTestId("medicine-doses")).toHaveTextContent("8.9 ml");
    expect(screen.getByTestId("medicine-course-days")).toHaveValue("5");
    expect(screen.getByTestId("medicine-authority")).toBeInTheDocument();
  });

  it("says it is checking, and shows none of an earlier answer, while the check loads", () => {
    render(<Harness check={FULL} status="loading" initial={picked(2, 6)} />);
    expect(screen.getByTestId("medicine-check-loading")).toHaveTextContent(EN("health.medicine.loading"));
    expectNoAnswer();
    // The authority box is the answer's question: not asked from an earlier answer.
    expect(screen.queryByTestId("medicine-authority")).not.toBeInTheDocument();
  });

  it("keeps a standing authority's box while loading, with no date from an earlier answer", () => {
    render(
      <Harness check={FULL} status="loading" initial={{ ...picked(2, 6), authority: "Dr Rao, Rx 12" }} />,
    );
    const box = screen.getByTestId("medicine-authority");
    expect(within(box).getByTestId("medicine-authority-input")).toHaveValue("Dr Rao, Rx 12");
    expect(box).not.toHaveTextContent(formatDate("2027-06-05"));
    expectNoAnswer();
  });

  it("shows the failed line, and none of an earlier answer, once the check fails", () => {
    const { unmount } = render(<Harness check={FULL} status="error" initial={picked(2, 6)} />);
    expect(screen.getByTestId("medicine-check-failed")).toHaveTextContent(EN("health.medicine.failed"));
    expect(screen.queryByTestId("medicine-check-loading")).not.toBeInTheDocument();
    expectNoAnswer();
    unmount();
    render(
      <Harness
        check={FULL}
        status="error"
        initial={picked(2, 6)}
        failureReason={EN("serverErrors.programmeDewormer")}
      />,
    );
    expect(screen.getByTestId("medicine-check-reason")).toHaveTextContent(EN("serverErrors.programmeDewormer"));
    expectNoAnswer();
  });

  it("never shows a dose line for a medicine that is not picked now", () => {
    const stale: MedicineCheckOut = {
      ...FULL,
      doses: [
        { ...FULL.doses![0]!, product_id: 21, ml: 17.9 },
        { ...FULL.doses![0]!, animal_id: 12, product_id: 2, ml: 8.9 },
        // A name typed in the box has no product: its line stays.
        { ...FULL.doses![0]!, animal_id: 12, product_id: null, substance: null, ml: null, mg: null, note: "FROM_LIST" },
      ],
    };
    render(<Harness check={stale} status="ready" initial={picked(2, 6)} />);
    const doses = screen.getByTestId("medicine-doses");
    expect(doses).not.toHaveTextContent("17.9 ml");
    expect(doses).toHaveTextContent("8.9 ml");
    expect(doses).toHaveTextContent(EN("health.medicine.dose.fromList"));
    expect(within(doses).getAllByRole("listitem")).toHaveLength(2);
    // No strength line for the product that is not picked either.
    expect(screen.queryByTestId("medicine-dose-strength-21")).not.toBeInTheDocument();
    expect(screen.getByTestId("medicine-dose-strength-2")).toBeInTheDocument();
  });

  it("says it is checking in Telugu, with none of an earlier answer", () => {
    render(
      <LanguageProvider initialLanguage="te">
        <Harness check={FULL} status="loading" initial={picked(2, 6)} />
      </LanguageProvider>,
    );
    expect(screen.getByTestId("medicine-check-loading")).toHaveTextContent(TE("health.medicine.loading"));
    for (const id of ANSWER_TEST_IDS) expect(screen.queryByTestId(id), id).not.toBeInTheDocument();
    expect(screen.getByTestId("medicine-panel")).not.toHaveTextContent("8.9");
  });
});
