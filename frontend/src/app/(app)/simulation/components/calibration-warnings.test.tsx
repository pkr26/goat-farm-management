/**
 * The calibration's warning list, shared by the Simulation editor's
 * calibration card and the Planner's basis (ui-bug-11): nothing when the
 * calibration has no warnings, one line per warning in a status region, an
 * optional heading, and Telugu through calibrationWarningText.
 */

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, interpolate } from "@/lib/i18n";
import te from "@/lib/i18n/te";

import { CalibrationWarnings } from "./calibration-warnings";

const LOW = "2 calibrated input(s) have low confidence; review them before lending or investment decisions.";
const MISSING = "No sufficient farm evidence for: costs, feed; preset values remain.";

describe("CalibrationWarnings", () => {
  it("renders nothing when the calibration carries no warning", () => {
    const { container } = render(<CalibrationWarnings warnings={[]} title="Check" />);
    expect(container).toBeEmptyDOMElement();
  });

  it("lists every warning in a status region, under the optional heading", () => {
    render(<CalibrationWarnings warnings={[MISSING, LOW]} title="Check first" testId="list" />);
    const region = screen.getByTestId("list");
    expect(region).toHaveAttribute("role", "status");
    const lines = [...region.querySelectorAll("p")].map((line) => line.textContent);
    expect(lines).toEqual(["Check first", MISSING, LOW]);
  });

  it("has no heading line when none is given (the Simulation card)", () => {
    render(<CalibrationWarnings warnings={[LOW]} />);
    const region = screen.getByRole("status");
    expect([...region.querySelectorAll("p")].map((line) => line.textContent)).toEqual([LOW]);
  });

  it("speaks Telugu through the evidence text helper", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    render(
      <LanguageProvider>
        <CalibrationWarnings warnings={[LOW]} />
      </LanguageProvider>,
    );
    const template = te["simulation.evidence.warning.lowConfidence"];
    expect(template).toBeTruthy();
    expect(await screen.findByText(interpolate(template as string, { count: "2" }))).toBeInTheDocument();
    expect(screen.queryByText(LOW)).toBeNull();
  });
});
