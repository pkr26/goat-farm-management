/**
 * breeding-fu-02, independent checks (tester round 1): the Add-breeding
 * dialog's lists, hints and departed-buck notice at their boundaries, and the
 * register's sire label for a long unbroken note.
 *
 * - The candidates window is 200 days: a date exactly 200 days ago is still
 *   judged on that day (as_of sent, the ordinary hint); 201 days ago shows
 *   today's animals (no as_of, the old-date hint).
 * - A departed buck is taken off on the day he left (the server refuses a
 *   service dated on it) and comes back the day before, as often as the date
 *   moves; a "select a buck" error from a save tried while he was off goes
 *   with him back; an emptied date neither restores him nor shows the notice.
 * - With no breeding-ready doe today the doe picker follows the date both
 *   ways: open for an earlier day, closed again for today and for a date
 *   past the window (whose lists are today's).
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import BreedingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/breeding",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

type User = ReturnType<typeof userEvent.setup>;

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn().mockReturnValue(false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

const TODAY = farmToday();
const WINDOW_EDGE = addDays(TODAY, -200);
const PAST_WINDOW = addDays(TODAY, -201);
/** B-1 left the herd 40 days ago; he served 50 days ago. */
const LEFT_ON = addDays(TODAY, -40);
const SERVED_ON = addDays(TODAY, -50);
const MONTH_AGO = addDays(TODAY, -30);

/** 120 characters with no space: a phone number and tag run typed as one. */
const LONG_NOTE = `SELLER-${"9".repeat(40)}-${"X".repeat(72)}`;

const HERD_RECORD: BreedingRecordOut = {
  id: 1,
  doe_id: 10,
  buck_id: 20,
  semen_sire_name: null,
  breeding_date: addDays(TODAY, -20),
  method: "NATURAL",
  heat_cycle_number: 1,
  ultrasound_date: addDays(TODAY, 12),
  ultrasound_result_date: null,
  ultrasound_done: false,
  pregnant: null,
  kid_count_detected: null,
  expected_kidding_date: null,
  outcome: "PENDING",
  loss_date: null,
  loss_cause: null,
  loss_notes: null,
  loss_recorded_by_id: null,
  loss_recorded_at: null,
  created_at: "2026-01-01T00:00:00Z",
  has_kidding: false,
  doe_tag: "G-010",
  buck_tag: "B-1",
};

const LONG_NOTE_RECORD: BreedingRecordOut = {
  ...HERD_RECORD,
  id: 2,
  doe_id: 11,
  doe_tag: "G-011",
  buck_id: null,
  buck_tag: null,
  breeding_date: addDays(TODAY, -90),
  ultrasound_date: addDays(TODAY, -10),
  ultrasound_result_date: addDays(TODAY, -10),
  ultrasound_done: true,
  pregnant: true,
  expected_kidding_date: addDays(TODAY, 60),
  outcome: "CONFIRMED_PREGNANT",
  service_origin: "EXTERNAL",
  service_date_estimated: true,
  external_sire_note: LONG_NOTE,
  external_sire_breed: "Osmanabadi",
};

const NO_NOTE_RECORD: BreedingRecordOut = {
  ...LONG_NOTE_RECORD,
  id: 3,
  doe_id: 12,
  doe_tag: "G-012",
  external_sire_note: "   ",
  external_sire_breed: null,
};

const DOE = { id: 10, tag_number: "G-010", name: null, age_months: 18, latest_weight_kg: 30 };
const ACTIVE_BUCK = { id: 21, tag_number: "B-2", name: null, age_months: 30, latest_weight_kg: 40 };
const DEPARTED_BUCK = {
  id: 20,
  tag_number: "B-1",
  name: null,
  age_months: 26,
  latest_weight_kg: 38,
  departed_on: LEFT_ON,
};

describe("BreedingPage — breeding-fu-02 independent checks", () => {
  let candidateRequests: URLSearchParams[];
  let breedingPosts: Record<string, unknown>[];
  let eligibleDoeCountToday: number;

  beforeEach(() => {
    candidateRequests = [];
    breedingPosts = [];
    eligibleDoeCountToday = 1;
    server.use(
      http.get("/api/breeding", () =>
        HttpResponse.json({
          records: [HERD_RECORD, LONG_NOTE_RECORD, NO_NOTE_RECORD],
          candidate_availability: {
            eligible_doe_count: eligibleDoeCountToday,
            eligible_buck_count: 1,
          },
          total: 3,
          limit: 50,
          offset: 0,
        }),
      ),
      http.get("/api/breeding/candidates", ({ request }) => {
        const params = new URL(request.url).searchParams;
        candidateRequests.push(params);
        const asOf = params.get("as_of");
        if (params.get("kind") === "doe") {
          const does = asOf !== null || eligibleDoeCountToday > 0 ? [DOE] : [];
          return HttpResponse.json({ candidates: does, total: does.length, limit: 50, offset: 0 });
        }
        const bucks =
          asOf !== null && asOf < LEFT_ON ? [DEPARTED_BUCK, ACTIVE_BUCK] : [ACTIVE_BUCK];
        return HttpResponse.json({ candidates: bucks, total: bucks.length, limit: 50, offset: 0 });
      }),
      http.post("/api/breeding", async ({ request }) => {
        breedingPosts.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ ...HERD_RECORD, id: 99 }, { status: 201 });
      }),
    );
  });

  afterEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  async function openNewDialog(name = "Add breeding") {
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name }));
    const dialog = await screen.findByRole("dialog", { name });
    return { user, dialog };
  }

  function setBreedingDate(dialog: HTMLElement, value: string, label = "Breeding date *") {
    fireEvent.change(within(dialog).getByLabelText(label), { target: { value } });
  }

  async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
    await user.click(trigger);
    await user.click(await screen.findByRole("option", { name }));
  }

  function requests(kind: string): URLSearchParams[] {
    return candidateRequests.filter((params) => params.get("kind") === kind);
  }

  const buckTrigger = (dialog: HTMLElement) => within(dialog).getByRole("button", { name: "Buck *" });
  const doeTrigger = (dialog: HTMLElement) => within(dialog).getByRole("button", { name: "Doe *" });

  it("judges a date exactly 200 days ago on that day, and 201 days ago on today", async () => {
    renderWithProviders(<BreedingPage />);
    const { user, dialog } = await openNewDialog();
    const hint = within(dialog).getByTestId("breeding-date-as-of-hint");

    setBreedingDate(dialog, WINDOW_EDGE);
    expect(hint).toHaveAttribute("data-window", "date");
    expect(hint).toHaveTextContent(translate("en", "breeding.form.dateAsOfHint", { noun: "buck" }));
    await user.click(buckTrigger(dialog));
    await screen.findByRole("dialog", {
      name: `Choose a buck for a service on ${formatDate(WINDOW_EDGE)}`,
    });
    await waitFor(() => expect(requests("buck").at(-1)?.get("as_of")).toBe(WINDOW_EDGE));
    await user.keyboard("{Escape}");

    setBreedingDate(dialog, PAST_WINDOW);
    expect(hint).toHaveAttribute("data-window", "today");
    expect(hint).toHaveTextContent(
      "For a date more than 200 days ago the lists show today's animals; a buck who has left cannot be picked.",
    );
    const before = requests("buck").length;
    await user.click(buckTrigger(dialog));
    await screen.findByRole("dialog", { name: "Choose an active buck" });
    await waitFor(() => expect(requests("buck").length).toBeGreaterThan(before));
    expect(requests("buck").at(-1)?.get("as_of")).toBeNull();
  });

  it("keeps the ordinary hint for today and gives no as_of", async () => {
    renderWithProviders(<BreedingPage />);
    const { user, dialog } = await openNewDialog();
    setBreedingDate(dialog, TODAY);
    const hint = within(dialog).getByTestId("breeding-date-as-of-hint");
    expect(hint).toHaveAttribute("data-window", "date");
    expect(hint).not.toHaveTextContent(/today's animals/);
    await pickOption(user, doeTrigger(dialog), /G-010/);
    expect(requests("doe").at(-1)?.get("as_of")).toBeNull();
  });

  it("takes the buck off on the day he left and back the day before, each time the date moves", async () => {
    renderWithProviders(<BreedingPage />);
    const { user, dialog } = await openNewDialog();
    setBreedingDate(dialog, SERVED_ON);
    await pickOption(user, doeTrigger(dialog), /G-010/);
    await pickOption(user, buckTrigger(dialog), /B-1/);
    const notice = () => within(dialog).queryByTestId("breeding-departed-buck-cleared");

    for (let round = 0; round < 2; round += 1) {
      // On the day he left: the server refuses it, so he is off.
      setBreedingDate(dialog, LEFT_ON);
      await waitFor(() => expect(buckTrigger(dialog)).toHaveTextContent("Select buck"));
      expect(notice()).toBeInTheDocument();
      // The day before: he is back and the notice is gone.
      setBreedingDate(dialog, addDays(LEFT_ON, -1));
      await waitFor(() => expect(buckTrigger(dialog)).toHaveTextContent(/B-1/));
      expect(notice()).not.toBeInTheDocument();
    }

    await user.click(within(dialog).getByRole("button", { name: "Save breeding" }));
    await waitFor(() =>
      expect(breedingPosts).toEqual([
        { doe_id: 10, buck_id: 20, breeding_date: addDays(LEFT_ON, -1) },
      ]),
    );
  });

  it("clears the save's 'select a buck' error when the taken-off buck comes back", async () => {
    renderWithProviders(<BreedingPage />);
    const { user, dialog } = await openNewDialog();
    setBreedingDate(dialog, SERVED_ON);
    await pickOption(user, doeTrigger(dialog), /G-010/);
    await pickOption(user, buckTrigger(dialog), /B-1/);
    setBreedingDate(dialog, addDays(LEFT_ON, 3));
    await waitFor(() => expect(buckTrigger(dialog)).toHaveTextContent("Select buck"));

    await user.click(within(dialog).getByRole("button", { name: "Save breeding" }));
    const buckError = await within(dialog).findByText(/select a buck/i, {
      selector: "#breeding-buck-error",
    });
    expect(buckError).toBeInTheDocument();
    expect(breedingPosts).toEqual([]);

    setBreedingDate(dialog, SERVED_ON);
    await waitFor(() =>
      expect(within(dialog).queryByText(/select a buck/i, { selector: "#breeding-buck-error" })).not.toBeInTheDocument(),
    );
    expect(buckTrigger(dialog)).toHaveTextContent(/B-1/);
    await user.click(within(dialog).getByRole("button", { name: "Save breeding" }));
    await waitFor(() =>
      expect(breedingPosts).toEqual([{ doe_id: 10, buck_id: 20, breeding_date: SERVED_ON }]),
    );
  });

  it("neither shows the notice nor brings the buck back while the date is empty", async () => {
    renderWithProviders(<BreedingPage />);
    const { user, dialog } = await openNewDialog();
    setBreedingDate(dialog, SERVED_ON);
    await pickOption(user, doeTrigger(dialog), /G-010/);
    await pickOption(user, buckTrigger(dialog), /B-1/);
    setBreedingDate(dialog, TODAY);
    await waitFor(() => expect(buckTrigger(dialog)).toHaveTextContent("Select buck"));
    expect(within(dialog).getByTestId("breeding-departed-buck-cleared")).toBeInTheDocument();

    setBreedingDate(dialog, "");
    expect(within(dialog).queryByTestId("breeding-departed-buck-cleared")).not.toBeInTheDocument();
    expect(buckTrigger(dialog)).toHaveTextContent("Select buck");

    setBreedingDate(dialog, SERVED_ON);
    await waitFor(() => expect(buckTrigger(dialog)).toHaveTextContent(/B-1/));
    expect(within(dialog).queryByTestId("breeding-departed-buck-cleared")).not.toBeInTheDocument();
  });

  it("does not carry a taken-off buck into the next opening of the dialog", async () => {
    renderWithProviders(<BreedingPage />);
    const { user, dialog } = await openNewDialog();
    setBreedingDate(dialog, SERVED_ON);
    await pickOption(user, buckTrigger(dialog), /B-1/);
    setBreedingDate(dialog, TODAY);
    await waitFor(() => expect(buckTrigger(dialog)).toHaveTextContent("Select buck"));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    const reopened = await openNewDialog();
    expect(within(reopened.dialog).queryByTestId("breeding-departed-buck-cleared")).not.toBeInTheDocument();
    setBreedingDate(reopened.dialog, SERVED_ON);
    // The dismissed dialog's notice state is gone: nothing comes back.
    expect(buckTrigger(reopened.dialog)).toHaveTextContent("Select buck");
  });

  it("opens and closes the doe picker with the date when no doe is breeding-ready today", async () => {
    eligibleDoeCountToday = 0;
    renderWithProviders(<BreedingPage />);
    const { user, dialog } = await openNewDialog();
    const save = () => within(dialog).getByRole("button", { name: "Save breeding" });
    const gate = () => within(dialog).queryByTestId("breeding-no-eligible-does");
    expect(doeTrigger(dialog)).toBeDisabled();
    expect(gate()).toHaveTextContent(/No breeding-ready females right now/);
    expect(doeTrigger(dialog).getAttribute("aria-describedby")?.split(" ")).toContain(
      "breeding-no-eligible-does",
    );
    expect(save()).toBeDisabled();

    setBreedingDate(dialog, MONTH_AGO);
    await waitFor(() => expect(doeTrigger(dialog)).toBeEnabled());
    expect(gate()).not.toBeInTheDocument();
    await pickOption(user, doeTrigger(dialog), /G-010/);
    expect(requests("doe").at(-1)?.get("as_of")).toBe(MONTH_AGO);

    // Back to today: nobody to pick, so nothing can be saved for today.
    setBreedingDate(dialog, TODAY);
    await waitFor(() => expect(doeTrigger(dialog)).toBeDisabled());
    expect(gate()).toBeInTheDocument();
    expect(save()).toBeDisabled();

    // Past the window the lists are today's: still nobody.
    setBreedingDate(dialog, PAST_WINDOW);
    expect(doeTrigger(dialog)).toBeDisabled();
    expect(gate()).toBeInTheDocument();
    expect(save()).toBeDisabled();
    expect(within(dialog).getByTestId("breeding-date-as-of-hint")).toHaveAttribute(
      "data-window",
      "today",
    );
    expect(breedingPosts).toEqual([]);
  });

  it("names the empty day in Telugu with the form open", async () => {
    eligibleDoeCountToday = 0;
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <BreedingPage />
      </LanguageProvider>,
    );
    const { dialog } = await openNewDialog(translate("te", "breeding.add"));
    expect(within(dialog).getByTestId("breeding-no-eligible-does")).toHaveTextContent(
      translate("te", "breeding.dialog.noEligibleFemales"),
    );
    const dateLabel = translate("te", "breeding.form.dateLabel");
    setBreedingDate(dialog, PAST_WINDOW, dateLabel);
    expect(within(dialog).getByTestId("breeding-date-as-of-hint")).toHaveTextContent(
      "200 రోజుల కంటే పాత తేదీకి లిస్టుల్లో ఈ రోజు ఉన్న మేకలే కనిపిస్తాయి; మంద నుండి వెళ్లిపోయిన మేకపోతును ఎంచుకోలేరు.",
    );
  });

  it("shows a 120-character unbroken note whole, in a label of its own, in the card and the row", async () => {
    // The wrap itself is layout jsdom cannot measure; the tester checked it
    // in Chrome at 390 px (the card's label stays inside the card).
    renderWithProviders(<BreedingPage />);
    await screen.findAllByText("G-011");
    const labels = screen
      .getAllByTestId("breeding-sire")
      .filter((label) => label.textContent?.includes(LONG_NOTE));
    // The phone card and the desktop row.
    expect(labels).toHaveLength(2);
    for (const label of labels) {
      expect(label).toHaveAttribute("data-sire-kind", "offFarm");
      expect(label).toHaveTextContent(`Buck not in records: ${LONG_NOTE} · Osmanabadi`);
      // The plain-text label sits in an element of its own (so it can wrap
      // inside the flex label), not as a bare text node.
      const text = within(label).getByText(new RegExp(LONG_NOTE));
      expect(text).not.toBe(label);
      expect(text.tagName).toBe("SPAN");
    }
  });

  it("keeps 'Off-farm buck' for a sire with no note (only blanks)", async () => {
    renderWithProviders(<BreedingPage />);
    await screen.findAllByText("G-012");
    const label = screen
      .getAllByTestId("breeding-sire")
      .find((item) => item.closest("tr")?.textContent?.includes("G-012"));
    expect(label).toBeDefined();
    expect(label).toHaveTextContent(/^Off-farm buck$/);
    expect(label).not.toHaveTextContent(/not in records/);
  });
});
