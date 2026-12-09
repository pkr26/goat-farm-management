/**
 * breeding-fu-02: the Add-breeding dialog says what its lists do, and the
 * register names a buck the app has no record of.
 *
 * - A service date more than 200 days ago is past the window the candidates
 *   can be judged on: the lists show today's animals, and the hint says so
 *   (it used to say the lists follow the date).
 * - No breeding-ready doe today no longer hides the form: the date can still
 *   move to an earlier day, whose does the picker then lists (its own empty
 *   message covers a day with none).
 * - A since-departed buck taken off when the date reached his exit comes back
 *   when the date moves back before it, and the notice shows only while the
 *   date is on or after his exit.
 * - The buck picker's title for an earlier day no longer claims the list is
 *   "who was in the herd on" it: the pen is judged on today.
 * - A pregnancy from a buck the app has no record of (an off-farm buck, or a
 *   farm buck sold before go-live) reads "Buck not in records: <note>".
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
/** B-1 was sold five days ago; his services of the week before are unkeyed. */
const SOLD_ON = addDays(TODAY, -5);
const SERVED_ON = addDays(TODAY, -10);
const MONTH_AGO = addDays(TODAY, -30);
const LONG_AGO = addDays(TODAY, -250);

const RECORD: BreedingRecordOut = {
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

/** A doe bought in kid whose buck is in no record: the owner's note names
 *  the farm's old buck, sold before the app was set up. */
const NOT_IN_RECORDS_NOTE = "Our old buck Raju, sold before go-live";
const UNRECORDED_SIRE: BreedingRecordOut = {
  ...RECORD,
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
  external_sire_note: NOT_IN_RECORDS_NOTE,
  external_sire_breed: null,
};

const DOE = { id: 10, tag_number: "G-010", name: null, age_months: 18, latest_weight_kg: 30 };
const ACTIVE_BUCK = { id: 21, tag_number: "B-2", name: null, age_months: 30, latest_weight_kg: 40 };
const SOLD_BUCK = {
  id: 20,
  tag_number: "B-1",
  name: null,
  age_months: 26,
  latest_weight_kg: 38,
  departed_on: SOLD_ON,
};

describe("BreedingPage — breeding-fu-02", () => {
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
          records: [RECORD, UNRECORDED_SIRE],
          candidate_availability: {
            eligible_doe_count: eligibleDoeCountToday,
            eligible_buck_count: 1,
          },
          total: 2,
          limit: 50,
          offset: 0,
        }),
      ),
      http.get("/api/breeding/candidates", ({ request }) => {
        const params = new URL(request.url).searchParams;
        candidateRequests.push(params);
        const asOf = params.get("as_of");
        if (params.get("kind") === "doe") {
          // No doe is breeding-ready today; G-010 was on the earlier day.
          const does = asOf !== null || eligibleDoeCountToday > 0 ? [DOE] : [];
          return HttpResponse.json({ candidates: does, total: does.length, limit: 50, offset: 0 });
        }
        const bucks = asOf !== null && asOf < SOLD_ON ? [SOLD_BUCK, ACTIVE_BUCK] : [ACTIVE_BUCK];
        return HttpResponse.json({ candidates: bucks, total: bucks.length, limit: 50, offset: 0 });
      }),
      http.post("/api/breeding", async ({ request }) => {
        breedingPosts.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ ...RECORD, id: 99 }, { status: 201 });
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

  function lastRequest(kind: string): URLSearchParams | undefined {
    return candidateRequests.filter((params) => params.get("kind") === kind).at(-1);
  }

  it("says the lists show today's animals for a date more than 200 days ago", async () => {
    renderWithProviders(<BreedingPage />);
    const { user, dialog } = await openNewDialog();
    const hint = within(dialog).getByTestId("breeding-date-as-of-hint");
    expect(hint).toHaveTextContent(translate("en", "breeding.form.dateAsOfHint", { noun: "buck" }));

    setBreedingDate(dialog, LONG_AGO);
    expect(hint).toHaveTextContent(
      "For a date more than 200 days ago the lists show today's animals; a buck who has left cannot be picked.",
    );
    expect(hint).not.toHaveTextContent(
      translate("en", "breeding.form.dateAsOfHint", { noun: "buck" }),
    );

    // Neither picker is asked for that day.
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /G-010/);
    expect(lastRequest("doe")?.get("as_of")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Buck *" }));
    await screen.findByRole("dialog", { name: "Choose an active buck" });
    expect(lastRequest("buck")?.get("as_of")).toBeNull();
  });

  it("keeps the form when no doe is breeding-ready today, and lists an earlier day's does", async () => {
    eligibleDoeCountToday = 0;
    renderWithProviders(<BreedingPage />);
    const { user, dialog } = await openNewDialog();
    const doeTrigger = within(dialog).getByRole("button", { name: "Doe *" });
    // Today has no doe to pick: the picker waits and the guidance says why.
    expect(doeTrigger).toBeDisabled();
    expect(within(dialog).getByText(/No breeding-ready females right now/)).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Save breeding" })).toBeDisabled();

    setBreedingDate(dialog, MONTH_AGO);
    await waitFor(() => expect(doeTrigger).toBeEnabled());
    expect(within(dialog).queryByText(/No breeding-ready females right now/)).not.toBeInTheDocument();
    await pickOption(user, doeTrigger, /G-010/);
    expect(lastRequest("doe")?.get("as_of")).toBe(MONTH_AGO);
    await pickOption(user, within(dialog).getByRole("button", { name: "Buck *" }), /B-2/);
    await user.click(within(dialog).getByRole("button", { name: "Save breeding" }));
    await waitFor(() =>
      expect(breedingPosts).toEqual([{ doe_id: 10, buck_id: 21, breeding_date: MONTH_AGO }]),
    );
  });

  it("brings a taken-off buck back when the date moves back before his exit", async () => {
    renderWithProviders(<BreedingPage />);
    const { user, dialog } = await openNewDialog();
    setBreedingDate(dialog, SERVED_ON);
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /G-010/);
    await pickOption(user, within(dialog).getByRole("button", { name: "Buck *" }), /B-1/);

    // Past his exit he is taken off, and the notice says so.
    setBreedingDate(dialog, addDays(SOLD_ON, 2));
    const buckTrigger = () => within(dialog).getByRole("button", { name: "Buck *" });
    await waitFor(() => expect(buckTrigger()).toHaveTextContent("Select buck"));
    expect(within(dialog).getByTestId("breeding-departed-buck-cleared")).toBeInTheDocument();

    // Back before his exit: the notice goes, and he is the buck again.
    setBreedingDate(dialog, SERVED_ON);
    await waitFor(() =>
      expect(within(dialog).queryByTestId("breeding-departed-buck-cleared")).not.toBeInTheDocument(),
    );
    expect(buckTrigger()).toHaveTextContent(`B-1 — 26 mo — left the herd ${formatDate(SOLD_ON)}`);
    await user.click(within(dialog).getByRole("button", { name: "Save breeding" }));
    await waitFor(() =>
      expect(breedingPosts).toEqual([{ doe_id: 10, buck_id: 20, breeding_date: SERVED_ON }]),
    );
  });

  it("does not bring the buck back once another one is picked", async () => {
    renderWithProviders(<BreedingPage />);
    const { user, dialog } = await openNewDialog();
    setBreedingDate(dialog, SERVED_ON);
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /G-010/);
    await pickOption(user, within(dialog).getByRole("button", { name: "Buck *" }), /B-1/);
    setBreedingDate(dialog, SOLD_ON);
    const buckTrigger = () => within(dialog).getByRole("button", { name: "Buck *" });
    await waitFor(() => expect(buckTrigger()).toHaveTextContent("Select buck"));
    await pickOption(user, buckTrigger(), /B-2/);
    setBreedingDate(dialog, SERVED_ON);
    expect(buckTrigger()).toHaveTextContent("B-2");
    expect(within(dialog).queryByTestId("breeding-departed-buck-cleared")).not.toBeInTheDocument();
  });

  it("titles the earlier day's buck picker by the service, not by the herd that day", async () => {
    renderWithProviders(<BreedingPage />);
    const { user, dialog } = await openNewDialog();
    setBreedingDate(dialog, SERVED_ON);
    await user.click(within(dialog).getByRole("button", { name: "Buck *" }));
    await screen.findByRole("dialog", {
      name: `Choose a buck for a service on ${formatDate(SERVED_ON)}`,
    });
  });

  it("names a buck the app has no record of in the register", async () => {
    renderWithProviders(<BreedingPage />);
    await screen.findAllByText("G-011");
    const labels = screen
      .getAllByTestId("breeding-sire")
      .filter((label) => label.getAttribute("data-sire-kind") === "offFarm");
    expect(labels.length).toBeGreaterThan(0);
    for (const label of labels) {
      expect(label).toHaveTextContent(`Buck not in records: ${NOT_IN_RECORDS_NOTE}`);
      expect(label).not.toHaveTextContent("Off-farm");
    }
  });

  it("reads the old-date hint, the picker title and the register's label in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <BreedingPage />
      </LanguageProvider>,
    );
    const male = translate("te", "breeding.noun.male");
    const labels = await screen.findAllByTestId("breeding-sire");
    const offFarm = labels.filter((label) => label.getAttribute("data-sire-kind") === "offFarm");
    expect(offFarm.length).toBeGreaterThan(0);
    expect(offFarm[0]).toHaveTextContent(`రికార్డుల్లో లేని ${male}: ${NOT_IN_RECORDS_NOTE}`);

    const { user, dialog } = await openNewDialog(translate("te", "breeding.add"));
    const dateLabel = translate("te", "breeding.form.dateLabel");
    setBreedingDate(dialog, LONG_AGO, dateLabel);
    expect(within(dialog).getByTestId("breeding-date-as-of-hint")).toHaveTextContent(
      translate("te", "breeding.form.dateAsOfOld", { days: 200 }),
    );
    setBreedingDate(dialog, SERVED_ON, dateLabel);
    await user.click(
      within(dialog).getByRole("button", {
        name: translate("te", "breeding.form.maleLabel", {
          noun: translate("te", "breeding.noun.maleCap"),
        }),
      }),
    );
    await screen.findByRole("dialog", {
      name: `${formatDate(SERVED_ON, "te")}న జతకు ఒక ${male}ను ఎంచుకోండి`,
    });
  });
});
