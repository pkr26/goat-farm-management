/**
 * quarantine-v2 round B, repair 6: the second blood test of a swollen testicle
 * (R43) needs the RBPT and one of iELISA and CFT on the same serum.
 *
 * The form starts with iELISA ticked beside the RBPT, so saving it as it comes
 * sends both. With neither ticked it says what to tick and holds Save; one is
 * enough. An ask with nothing to choose from is as before.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { LabResultsPageOut, SampleAskOut } from "@/api/generated/models";
import { translate } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import TestResultsPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/health/samples",
  useSearchParams: () => new URLSearchParams("task_id=41"),
  useParams: () => ({}),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
});

const BUCK: SampleAskOut = {
  animal_id: 11,
  tag: "B7-01",
  kind: "SERUM",
  tests: ["RBPT"],
  choices: ["IELISA", "CFT"],
};

let asks: SampleAskOut[];
let saved: { rows: { tests: string[] }[] }[];

beforeEach(() => {
  asks = [BUCK];
  saved = [];
  server.use(
    permissionsHandler(["health.view", "health.manage", "tasks.view"]),
    http.get("/api/health/test-results", () =>
      HttpResponse.json({
        task_id: 41,
        task_status: "PENDING",
        title_key: "quarantine_brucellosis_rbpt",
        purchase_batch_id: 7,
        asks,
        open_asks: asks,
        needs_sexes_apart: false,
        samples: [],
      } satisfies LabResultsPageOut),
    ),
    http.post("/api/health/test-results/samples", async ({ request }) => {
      saved.push((await request.json()) as (typeof saved)[number]);
      return HttpResponse.json({ task_id: 41, task_status: "DONE", samples: [], created_task_ids: [] });
    }),
  );
});

async function form() {
  const user = userEvent.setup();
  renderWithProviders(<TestResultsPage />);
  return { user, save: await screen.findByTestId("lab-results-save") };
}

describe("repair 6: the second blood of a swollen testicle", () => {
  it("sends the RBPT and iELISA when it is saved as it comes", async () => {
    const { user, save } = await form();
    expect(await screen.findByTestId("ask-test-0-IELISA")).toBeChecked();
    expect(screen.getByTestId("ask-test-0-CFT")).not.toBeChecked();
    expect(screen.queryByTestId("ask-choice-needed-0")).not.toBeInTheDocument();
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]!.rows[0]!.tests).toEqual(["RBPT", "IELISA"]);
  });

  it("asks for one of the two when neither is ticked, and takes the CFT alone", async () => {
    const { user, save } = await form();
    await user.click(await screen.findByTestId("ask-test-0-IELISA"));
    expect(screen.getByTestId("ask-choice-needed-0")).toHaveTextContent(
      translate("en", "labTest.page.chooseConfirmation"),
    );
    expect(save).toBeDisabled();
    await user.click(screen.getByTestId("ask-test-0-CFT"));
    expect(screen.queryByTestId("ask-choice-needed-0")).not.toBeInTheDocument();
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]!.rows[0]!.tests).toEqual(["RBPT", "CFT"]);
  });

  it("asks for no choice where the duty offers none", async () => {
    asks = [{ ...BUCK, choices: [], optional: ["IELISA"] }];
    const { user, save } = await form();
    expect(await screen.findByTestId("ask-test-0-IELISA")).not.toBeChecked();
    expect(screen.queryByTestId("ask-choice-needed-0")).not.toBeInTheDocument();
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]!.rows[0]!.tests).toEqual(["RBPT"]);
  });
});
