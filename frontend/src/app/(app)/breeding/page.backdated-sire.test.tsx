/**
 * Breeding page — a late-entered service by a buck sold, culled or dead since
 * (breeding-02). The add-breeding dialog asks for the candidates as of the
 * typed breeding date, labels a buck who has left the herd since, takes him
 * off once the date reaches his exit, keeps the buck picker open for an
 * earlier day even when no buck is eligible today, and reads the server's
 * "left the herd" refusal in the worker's language.
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate, type TFn } from "@/lib/i18n";
import { mapServerError } from "@/lib/server-error-phrases";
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
/** B-1 was sold five days ago; his services of the week before are still unkeyed. */
const SOLD_ON = addDays(TODAY, -5);
const SERVED_ON = addDays(TODAY, -10);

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

describe("BreedingPage — backdated service by a since-departed buck", () => {
  let candidateRequests: URLSearchParams[];
  let breedingPostBody: Record<string, unknown> | null;
  let eligibleBuckCountToday: number;

  beforeEach(() => {
    candidateRequests = [];
    breedingPostBody = null;
    eligibleBuckCountToday = 1;
    server.use(
      http.get("/api/breeding", () =>
        HttpResponse.json({
          records: [RECORD],
          candidate_availability: {
            eligible_doe_count: 1,
            eligible_buck_count: eligibleBuckCountToday,
          },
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
        // The server lists B-1 only for a day before his sale.
        const asOf = params.get("as_of");
        const bucks =
          asOf !== null && asOf < SOLD_ON
            ? [SOLD_BUCK, ACTIVE_BUCK]
            : eligibleBuckCountToday > 0
              ? [ACTIVE_BUCK]
              : [];
        return HttpResponse.json({ candidates: bucks, total: bucks.length, limit: 50, offset: 0 });
      }),
      http.post("/api/breeding", async ({ request }) => {
        breedingPostBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ ...RECORD, id: 99 }, { status: 201 });
      }),
    );
  });

  afterEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
  });

  async function openNewDialog() {
    const user = userEvent.setup();
    renderWithProviders(<BreedingPage />);
    await user.click(await screen.findByRole("button", { name: "Add breeding" }));
    const dialog = await screen.findByRole("dialog", { name: "Add breeding" });
    return { user, dialog };
  }

  function setBreedingDate(dialog: HTMLElement, value: string) {
    fireEvent.change(within(dialog).getByLabelText("Breeding date *"), { target: { value } });
  }

  async function pickOption(user: User, trigger: HTMLElement, name: string | RegExp) {
    await user.click(trigger);
    await user.click(await screen.findByRole("option", { name }));
  }

  function buckRequests(): URLSearchParams[] {
    return candidateRequests.filter((params) => params.get("kind") === "buck");
  }

  it("asks both pickers for the candidates on the typed breeding date", async () => {
    const { user, dialog } = await openNewDialog();
    // The date comes first: the pickers below are judged on it.
    const dateInput = within(dialog).getByLabelText("Breeding date *");
    const doeTrigger = within(dialog).getByRole("button", { name: "Doe *" });
    expect(
      dateInput.compareDocumentPosition(doeTrigger) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(within(dialog).getByTestId("breeding-date-as-of-hint")).toHaveTextContent(
      translate("en", "breeding.form.dateAsOfHint", { noun: "buck" }),
    );

    // Today: no as_of, so the request and its cache stay as before.
    await pickOption(user, doeTrigger, /G-010/);
    expect(candidateRequests.at(-1)?.get("as_of")).toBeNull();

    setBreedingDate(dialog, SERVED_ON);
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /G-010/);
    const doeRequest = candidateRequests.filter((params) => params.get("kind") === "doe").at(-1);
    expect(doeRequest?.get("as_of")).toBe(SERVED_ON);

    await user.click(within(dialog).getByRole("button", { name: "Buck *" }));
    // breeding-fu-02: titled by the service (the pen is judged on today).
    const picker = await screen.findByRole("dialog", {
      name: `Choose a buck for a service on ${formatDate(SERVED_ON)}`,
    });
    await within(picker).findByRole("option", { name: /B-1/ });
    expect(buckRequests().at(-1)?.get("as_of")).toBe(SERVED_ON);
  });

  it("labels a since-departed buck, and records his service with its true date", async () => {
    const { user, dialog } = await openNewDialog();
    setBreedingDate(dialog, SERVED_ON);
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /G-010/);
    const departedLabel = `B-1 — 26 mo — left the herd ${formatDate(SOLD_ON)}`;
    await pickOption(
      user,
      within(dialog).getByRole("button", { name: "Buck *" }),
      departedLabel,
    );
    // The closed trigger keeps the label, so the exit date stays in view.
    expect(within(dialog).getByRole("button", { name: "Buck *" })).toHaveTextContent(
      departedLabel,
    );

    await user.click(within(dialog).getByRole("button", { name: "Save breeding" }));
    await waitFor(() =>
      expect(breedingPostBody).toEqual({ doe_id: 10, buck_id: 20, breeding_date: SERVED_ON }),
    );
  });

  it("takes the departed buck off when the date reaches the day he left", async () => {
    const { user, dialog } = await openNewDialog();
    setBreedingDate(dialog, SERVED_ON);
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /G-010/);
    await pickOption(user, within(dialog).getByRole("button", { name: "Buck *" }), /B-1/);

    // A day before his sale keeps him.
    setBreedingDate(dialog, addDays(SOLD_ON, -1));
    expect(within(dialog).getByRole("button", { name: "Buck *" })).toHaveTextContent("B-1");
    expect(within(dialog).queryByTestId("breeding-departed-buck-cleared")).not.toBeInTheDocument();

    // The sale day itself is refused by the server, so the form drops him.
    setBreedingDate(dialog, SOLD_ON);
    const buckTrigger = within(dialog).getByRole("button", { name: "Buck *" });
    await waitFor(() => expect(buckTrigger).toHaveTextContent("Select buck"));
    expect(within(dialog).getByTestId("breeding-departed-buck-cleared")).toHaveTextContent(
      translate("en", "breeding.form.departedBuckCleared", { noun: "buck" }),
    );

    // Saving now asks for a buck instead of posting the stale one.
    await user.click(within(dialog).getByRole("button", { name: "Save breeding" }));
    expect(
      await within(dialog).findByText("Select a buck for a natural service"),
    ).toBeInTheDocument();
    expect(breedingPostBody).toBeNull();

    // Picking a buck again dismisses the notice.
    await pickOption(user, buckTrigger, /B-2/);
    expect(within(dialog).queryByTestId("breeding-departed-buck-cleared")).not.toBeInTheDocument();
  });

  it("keeps an active buck when the date changes", async () => {
    const { user, dialog } = await openNewDialog();
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /G-010/);
    await pickOption(user, within(dialog).getByRole("button", { name: "Buck *" }), /B-2/);
    setBreedingDate(dialog, SERVED_ON);
    setBreedingDate(dialog, TODAY);
    expect(within(dialog).getByRole("button", { name: "Buck *" })).toHaveTextContent("B-2");
    expect(within(dialog).queryByTestId("breeding-departed-buck-cleared")).not.toBeInTheDocument();
  });

  it("opens the buck picker for an earlier day even when no buck is eligible today", async () => {
    eligibleBuckCountToday = 0;
    const { user, dialog } = await openNewDialog();
    const buckTrigger = within(dialog).getByRole("button", { name: "Buck *" });
    expect(buckTrigger).toBeDisabled();
    expect(within(dialog).getByRole("button", { name: "Save breeding" })).toBeDisabled();

    setBreedingDate(dialog, SERVED_ON);
    await waitFor(() => expect(buckTrigger).toBeEnabled());
    expect(within(dialog).getByRole("button", { name: "Save breeding" })).toBeEnabled();
    expect(within(dialog).queryByText(/No eligible bucks are available/)).not.toBeInTheDocument();
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /G-010/);
    await pickOption(user, buckTrigger, /B-1/);
    await user.click(within(dialog).getByRole("button", { name: "Save breeding" }));
    await waitFor(() =>
      expect(breedingPostBody).toEqual({ doe_id: 10, buck_id: 20, breeding_date: SERVED_ON }),
    );
  });

  it("judges a date older than the server's window on today, as before", async () => {
    const { user, dialog } = await openNewDialog();
    setBreedingDate(dialog, addDays(TODAY, -201));
    await pickOption(user, within(dialog).getByRole("button", { name: "Buck *" }), /B-2/);
    expect(buckRequests().at(-1)?.get("as_of")).toBeNull();
  });

  it("shows the server's 'left the herd' refusal with the tag and date", async () => {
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
    const { user, dialog } = await openNewDialog();
    setBreedingDate(dialog, SERVED_ON);
    await pickOption(user, within(dialog).getByRole("button", { name: "Doe *" }), /G-010/);
    await pickOption(user, within(dialog).getByRole("button", { name: "Buck *" }), /B-2/);
    await user.click(within(dialog).getByRole("button", { name: "Save breeding" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      `B-1 left the herd on ${formatDate(SOLD_ON)}. Only services dated before that day can be recorded for him`,
    );
  });

  it("reads the refusal and the departed label in Telugu", async () => {
    const detail = `B-1 left the herd on ${SOLD_ON} — only services dated before that can be recorded`;
    const te: TFn = (key, vars) => translate("te", key, vars);
    expect(mapServerError(te, detail, 400)).toBe(
      translate("te", "serverErrors.sireLeftHerd", {
        tag: "B-1",
        date: formatDate(SOLD_ON),
      }),
    );
    expect(mapServerError(te, detail, 400)).toContain("మంద నుండి వెళ్లిపోయింది");

    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <BreedingPage />
      </LanguageProvider>,
    );
    await user.click(await screen.findByRole("button", { name: "సంతానోత్పత్తి జోడించండి" }));
    const dialog = await screen.findByRole("dialog", { name: "సంతానోత్పత్తి జోడించండి" });
    fireEvent.change(within(dialog).getByLabelText("సంతానోత్పత్తి తేదీ *"), {
      target: { value: SERVED_ON },
    });
    await user.click(within(dialog).getByRole("button", { name: "మగ మేక *" }));
    const picker = await screen.findByRole("dialog", {
      name: `${formatDate(SERVED_ON, "te")}న జతకు ఒక మగ మేకను ఎంచుకోండి`,
    });
    expect(
      await within(picker).findByRole("option", {
        name: `B-1 — 26 mo — ${formatDate(SOLD_ON, "te")}న మంద నుండి వెళ్లిపోయింది`,
      }),
    ).toBeInTheDocument();
  });
});
