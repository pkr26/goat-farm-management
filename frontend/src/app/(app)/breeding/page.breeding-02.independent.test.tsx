/**
 * Independent tests for breeding-02 (be-breeding-kidding-2): the add-breeding
 * dialog judges both pickers on the typed service date (?as_of), labels a buck
 * who has left the herd since, drops him once the date reaches his exit, and
 * shows the server's "left the herd" refusal in the worker's language.
 *
 * The farm clock is pinned: 2026-11-25 11:30 in Asia/Kolkata (the MSW farm).
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { formatDate } from "@/lib/format";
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

const PINNED_NOW = new Date("2026-11-25T06:00:00.000Z");
const TODAY = "2026-11-25";
/** B-1 was sold on the 20th; his services of the 12th–14th are still unkeyed. */
const SOLD_ON = "2026-11-20";
const SERVED_ON = "2026-11-12";
const ALSO_SERVED_ON = "2026-11-14";
/** Exactly max_gestation_days (200) before the farm's today: the oldest as_of. */
const OLDEST_AS_OF = "2026-05-09";

const RECORD: BreedingRecordOut = {
  id: 1,
  doe_id: 10,
  buck_id: 20,
  semen_sire_name: null,
  breeding_date: "2026-07-01",
  method: "NATURAL",
  heat_cycle_number: 1,
  ultrasound_date: "2026-08-02",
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
  buck_tag: "G-020",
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

describe("BreedingPage — breeding-02 independent checks", () => {
  let candidateRequests: URLSearchParams[];
  let breedingPosts: Record<string, unknown>[];

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(PINNED_NOW);
    candidateRequests = [];
    breedingPosts = [];
    server.use(
      http.get("/api/breeding", () =>
        HttpResponse.json({
          records: [RECORD],
          candidate_availability: { eligible_doe_count: 1, eligible_buck_count: 1 },
          total: 1,
          limit: 50,
          offset: 0,
        }),
      ),
      http.get("/api/breeding/candidates", ({ request }) => {
        const params = new URL(request.url).searchParams;
        candidateRequests.push(params);
        if (params.get("kind") === "doe") {
          return HttpResponse.json({ candidates: [DOE], total: 1, limit: 50, offset: 0 });
        }
        const asOf = params.get("as_of");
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
    vi.useRealTimers();
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  async function openNewDialog(addLabel = "Add breeding") {
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: addLabel }));
    const dialog = await screen.findByRole("dialog", { name: addLabel });
    return { user, dialog };
  }

  function setDate(dialog: HTMLElement, label: string, value: string) {
    fireEvent.change(within(dialog).getByLabelText(label), { target: { value } });
  }

  async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
    await user.click(trigger);
    await user.click(await screen.findByRole("option", { name }));
  }

  function lastRequest(kind: "doe" | "buck"): URLSearchParams | undefined {
    return candidateRequests.filter((params) => params.get("kind") === kind).at(-1);
  }

  it("sends the oldest as_of the server accepts, and none for today or a future day", async () => {
    renderWithProviders(<BreedingPage />);
    const { user, dialog } = await openNewDialog();
    const buckTrigger = () => within(dialog).getByRole("button", { name: "Buck *" });

    setDate(dialog, "Breeding date *", OLDEST_AS_OF);
    await pickOption(user, buckTrigger(), /B-1/);
    expect(lastRequest("buck")?.get("as_of")).toBe(OLDEST_AS_OF);

    // Today is the default evaluation: no as_of at all. The departed buck
    // picked for the 9 May service is taken off on the way.
    setDate(dialog, "Breeding date *", TODAY);
    await waitFor(() => expect(buckTrigger()).toHaveTextContent("Select buck"));
    await pickOption(user, buckTrigger(), /B-2/);
    expect(lastRequest("buck")?.get("as_of")).toBeNull();

    // A future day is never sent (the server would 422 it).
    setDate(dialog, "Breeding date *", "2026-11-26");
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /G-010/);
    expect(lastRequest("doe")?.get("as_of")).toBeNull();
  });

  it("keeps a departed buck across two service days before his exit and asks for each day", async () => {
    renderWithProviders(<BreedingPage />);
    const { user, dialog } = await openNewDialog();
    setDate(dialog, "Breeding date *", SERVED_ON);
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /G-010/);
    await pickOption(user, within(dialog).getByRole("button", { name: "Buck *" }), /B-1/);
    expect(lastRequest("buck")?.get("as_of")).toBe(SERVED_ON);

    setDate(dialog, "Breeding date *", ALSO_SERVED_ON);
    const buckTrigger = within(dialog).getByRole("button", { name: "Buck *" });
    expect(buckTrigger).toHaveTextContent(`B-1 — 26 mo — left the herd ${formatDate(SOLD_ON, "en")}`);
    expect(within(dialog).queryByTestId("breeding-departed-buck-cleared")).not.toBeInTheDocument();

    // The new day is its own candidate set: the picker asks again.
    await user.click(buckTrigger);
    // breeding-fu-02: titled by the service (the pen is judged on today).
    const picker = await screen.findByRole("dialog", {
      name: `Choose a buck for a service on ${formatDate(ALSO_SERVED_ON, "en")}`,
    });
    await within(picker).findByRole("option", { name: /B-1/ });
    expect(lastRequest("buck")?.get("as_of")).toBe(ALSO_SERVED_ON);
    await user.click(within(picker).getByRole("option", { name: /B-1/ }));

    await user.click(within(dialog).getByRole("button", { name: "Save breeding" }));
    await waitFor(() =>
      expect(breedingPosts).toEqual([{ doe_id: 10, buck_id: 20, breeding_date: ALSO_SERVED_ON }]),
    );
  });

  it("drops a departed buck when the date moves past his exit, not only onto it", async () => {
    renderWithProviders(<BreedingPage />);
    const { user, dialog } = await openNewDialog();
    setDate(dialog, "Breeding date *", SERVED_ON);
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /G-010/);
    await pickOption(user, within(dialog).getByRole("button", { name: "Buck *" }), /B-1/);

    setDate(dialog, "Breeding date *", "2026-11-22");
    const buckTrigger = within(dialog).getByRole("button", { name: "Buck *" });
    await waitFor(() => expect(buckTrigger).toHaveTextContent("Select buck"));
    expect(within(dialog).getByTestId("breeding-departed-buck-cleared")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Save breeding" }));
    expect(await within(dialog).findByText("Select a buck for a natural service")).toBeInTheDocument();
    expect(breedingPosts).toEqual([]);
  });

  it("keeps the departed buck while the date field is cleared, and saves nothing", async () => {
    renderWithProviders(<BreedingPage />);
    const { user, dialog } = await openNewDialog();
    setDate(dialog, "Breeding date *", SERVED_ON);
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /G-010/);
    await pickOption(user, within(dialog).getByRole("button", { name: "Buck *" }), /B-1/);

    setDate(dialog, "Breeding date *", "");
    expect(within(dialog).getByRole("button", { name: "Buck *" })).toHaveTextContent("B-1");
    expect(within(dialog).queryByTestId("breeding-departed-buck-cleared")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Save breeding" }));
    await waitFor(() =>
      expect(within(dialog).getByLabelText("Breeding date *")).toHaveAttribute("aria-invalid", "true"),
    );
    expect(breedingPosts).toEqual([]);
  });

  it("opens fresh after saving a departed buck's service: today's date, no buck, no notice", async () => {
    renderWithProviders(<BreedingPage />);
    const first = await openNewDialog();
    setDate(first.dialog, "Breeding date *", SERVED_ON);
    await pickOption(first.user, within(first.dialog).getByRole("button", { name: "Doe *" }), /G-010/);
    await pickOption(first.user, within(first.dialog).getByRole("button", { name: "Buck *" }), /B-1/);
    // Move to the exit day (notice shown), then back and re-pick him.
    setDate(first.dialog, "Breeding date *", SOLD_ON);
    expect(await within(first.dialog).findByTestId("breeding-departed-buck-cleared")).toBeInTheDocument();
    setDate(first.dialog, "Breeding date *", SERVED_ON);
    await pickOption(first.user, within(first.dialog).getByRole("button", { name: "Buck *" }), /B-1/);
    await first.user.click(within(first.dialog).getByRole("button", { name: "Save breeding" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(breedingPosts).toEqual([{ doe_id: 10, buck_id: 20, breeding_date: SERVED_ON }]);

    const second = await openNewDialog();
    expect(within(second.dialog).getByLabelText("Breeding date *")).toHaveValue(TODAY);
    expect(within(second.dialog).getByRole("button", { name: "Buck *" })).toHaveTextContent("Select buck");
    expect(within(second.dialog).queryByTestId("breeding-departed-buck-cleared")).not.toBeInTheDocument();
    await second.user.click(within(second.dialog).getByRole("button", { name: "Buck *" }));
    await screen.findByRole("dialog", { name: "Choose an active buck" });
    expect(lastRequest("buck")?.get("as_of")).toBeNull();
  });

  describe("in Telugu", () => {
    const ADD = translate("te", "breeding.add");
    const DATE_LABEL = translate("te", "breeding.form.dateLabel");
    const MALE = translate("te", "breeding.noun.male");
    const FEMALE_CAP = translate("te", "breeding.noun.femaleCap");
    const MALE_LABEL = translate("te", "breeding.form.maleLabel", {
      noun: translate("te", "breeding.noun.maleCap"),
    });
    const FEMALE_LABEL = translate("te", "breeding.form.femaleLabel", { noun: FEMALE_CAP });
    const SUBMIT = translate("te", "breeding.form.submit");

    function renderTelugu() {
      window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
      renderWithProviders(
        <LanguageProvider>
          <BreedingPage />
        </LanguageProvider>,
      );
    }

    it("shows the server's left-herd refusal as the Telugu sentence with a Telugu date", async () => {
      server.use(
        http.post("/api/breeding", () =>
          HttpResponse.json(
            {
              detail: `B-1 left the herd on ${SOLD_ON} — only services dated before that can be recorded`,
            },
            { status: 400 },
          ),
        ),
      );
      renderTelugu();
      const { user, dialog } = await openNewDialog(ADD);
      setDate(dialog, DATE_LABEL, SERVED_ON);
      await pickOption(user, within(dialog).getByRole("button", { name: FEMALE_LABEL }), /G-010/);
      await pickOption(user, within(dialog).getByRole("button", { name: MALE_LABEL }), /B-2/);
      await user.click(within(dialog).getByRole("button", { name: SUBMIT }));

      const alert = await within(dialog).findByRole("alert");
      const expected = translate("te", "serverErrors.sireLeftHerd", {
        tag: "B-1",
        date: formatDate(SOLD_ON, "te"),
      });
      expect(alert).toHaveTextContent(expected);
      expect(alert).toHaveTextContent("మంద నుండి వెళ్లిపోయింది");
      expect(alert.textContent ?? "").not.toMatch(/left the herd|Nov/);
    });

    it("shows the date hint and the taken-off notice in Telugu", async () => {
      renderTelugu();
      const { user, dialog } = await openNewDialog(ADD);
      expect(within(dialog).getByTestId("breeding-date-as-of-hint")).toHaveTextContent(
        translate("te", "breeding.form.dateAsOfHint", { noun: MALE }),
      );
      setDate(dialog, DATE_LABEL, SERVED_ON);
      await pickOption(user, within(dialog).getByRole("button", { name: FEMALE_LABEL }), /G-010/);
      await pickOption(user, within(dialog).getByRole("button", { name: MALE_LABEL }), /B-1/);
      expect(within(dialog).getByRole("button", { name: MALE_LABEL })).toHaveTextContent(
        `${formatDate(SOLD_ON, "te")}న మంద నుండి వెళ్లిపోయింది`,
      );

      setDate(dialog, DATE_LABEL, SOLD_ON);
      const notice = await within(dialog).findByTestId("breeding-departed-buck-cleared");
      expect(notice).toHaveTextContent(
        translate("te", "breeding.form.departedBuckCleared", { noun: MALE }),
      );
      expect(notice.textContent ?? "").not.toMatch(/[A-Za-z]/);
    });
  });
});
