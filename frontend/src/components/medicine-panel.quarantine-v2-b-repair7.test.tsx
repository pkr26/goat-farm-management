/**
 * quarantine-v2 round B, repair 7: a goat somebody left out of a quarantine
 * treatment, on any form that is about to record it for her (her own page, the
 * pen's, a batch's).
 *
 * The medicine check says so in a warning of its own, with the reason and the day
 * (or the day she is put off to): never a grey remark among the others, and never
 * a refusal, for the vet may have said otherwise since.
 */

import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { MedicineCheckOut, MedicineNoteOut } from "@/api/generated/models";
import { MedicinePanel, medicineBlocking } from "@/components/medicine-panel";
import { formatDate } from "@/lib/format";
import { LanguageProvider, translate } from "@/lib/i18n";
import { NO_MEDICINE_CHOICES } from "@/lib/medicines";

const OUT: MedicineNoteOut = {
  kind: "LEFT_OUT",
  animal_id: 13,
  params: { tag: "B7-03", reason: "Too young for the drug's label", on: "2027-03-01" },
};
const PUT_OFF: MedicineNoteOut = {
  kind: "LEFT_OUT",
  animal_id: 12,
  params: { tag: "B7-02", reason: "Fever today", on: "2027-03-01", again_on: "2027-03-04" },
};
const DIP = { id: 3, name: "Amitraz 12.5% EC", substances: ["amitraz"] };

function check(notes: MedicineNoteOut[]): MedicineCheckOut {
  return {
    applies: true, dose_day_matters: false, alternatives: [], cautions: [], doses: [], notes, pairs: [], rows: [],
  };
}

function shown(notes: MedicineNoteOut[], language: "en" | "te" = "en") {
  render(
    <LanguageProvider initialLanguage={language}>
      <MedicinePanel
        check={check(notes)}
        status="ready"
        scope="bucket"
        eventType="TREATMENT"
        recordDate=""
        today="2027-03-01"
        animals={[{ id: 12, tag: "B7-02" }, { id: 13, tag: "B7-03" }]}
        products={[DIP]}
        linkedBatchDuty={false}
        offerNoMedicine={false}
        choices={NO_MEDICINE_CHOICES}
        onChange={vi.fn()}
      />
    </LanguageProvider>,
  );
}

describe("repair 7: the medicine check about a goat left out", () => {
  it("warns with the reason and the day, and the day she is put off to", () => {
    shown([OUT, PUT_OFF, { kind: "SALE_STOCK_PAIR", params: {} }]);
    const warned = screen.getByTestId("medicine-left-out");
    expect(warned).toHaveAttribute("data-tone", "warning");
    expect(warned).toHaveTextContent(
      translate("en", "quarantine.leaveOut.formNote", {
        tag: "B7-03", reason: "Too young for the drug's label", date: formatDate("2027-03-01", "en"),
      }),
    );
    expect(warned).toHaveTextContent(
      translate("en", "quarantine.leaveOut.putOff", {
        tag: "B7-02", reason: "Fever today", date: formatDate("2027-03-04", "en"),
      }),
    );
    // The other remarks stay where they were, without her.
    expect(within(screen.getByTestId("medicine-notes")).getAllByRole("listitem")).toHaveLength(1);
  });

  it("says it in Telugu", () => {
    shown([OUT], "te");
    const warned = screen.getByTestId("medicine-left-out");
    expect(warned).toHaveTextContent("B7-03");
    expect(warned).toHaveTextContent("వదిలేశారు");
    expect(screen.queryByTestId("medicine-notes")).not.toBeInTheDocument();
  });

  it("never stops the save", () => {
    const how = { checkFailed: false, backdatedDosing: false };
    expect(medicineBlocking(check([OUT, PUT_OFF]), NO_MEDICINE_CHOICES, how)).toBe(false);
  });

  it("shows nothing while nobody is left out", () => {
    shown([]);
    expect(screen.queryByTestId("medicine-left-out")).not.toBeInTheDocument();
  });
});
