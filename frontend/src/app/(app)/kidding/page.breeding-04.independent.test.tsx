/**
 * breeding-04 phase A, independent tests (verification round 1): Record
 * kidding pre-selects nothing.
 *
 * Aims at what the implementer's file leaves out: a kid row added by hand
 * starts unchosen too, only the unchosen row is flagged, a twin scan opens
 * two rows, a stillborn kid still posts without neonatal-care keys, and the
 * Telugu screen names the three required answers in Telugu.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { BreedingRecordOut, KiddingListOut } from "@/api/generated/models";
import { addDays, farmToday } from "@/lib/format";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import KiddingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/kidding",
  useSearchParams: () => new URLSearchParams(""),
  useParams: () => ({}),
}));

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

function pregnancy(kidCount: number | null): BreedingRecordOut {
  return {
    id: 52,
    doe_id: 10,
    buck_id: 20,
    semen_sire_name: null,
    breeding_date: addDays(TODAY, -149),
    method: "NATURAL",
    heat_cycle_number: 1,
    ultrasound_date: addDays(TODAY, -117),
    ultrasound_result_date: addDays(TODAY, -117),
    ultrasound_done: true,
    pregnant: true,
    kid_count_detected: kidCount,
    expected_kidding_date: addDays(TODAY, 1),
    outcome: "CONFIRMED_PREGNANT",
    loss_date: null,
    loss_cause: null,
    loss_notes: null,
    loss_recorded_by_id: null,
    loss_recorded_at: null,
    created_at: "2026-01-01T00:00:00Z",
    has_kidding: false,
    doe_tag: "G-052",
    buck_tag: "G-020",
  };
}

async function pick(user: User, trigger: HTMLElement, name: string | RegExp) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

describe("breeding-04 (independent): Record kidding asks for every answer", () => {
  let record: BreedingRecordOut;
  let bodies: Record<string, unknown>[];

  beforeEach(() => {
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    document.documentElement.lang = "en";
    record = pregnancy(2);
    bodies = [];
    server.use(
      http.get("/api/kidding", () => {
        const payload: KiddingListOut = {
          records: [],
          upcoming: [record],
          upcoming_total: 1,
          upcoming_limit: 25,
          upcoming_offset: 0,
          overdue: [],
          overdue_total: 0,
          overdue_limit: 25,
          overdue_offset: 0,
          total: 0,
          limit: 50,
          offset: 0,
        };
        return HttpResponse.json(payload);
      }),
      http.post("/api/kidding", async ({ request }) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json(
          {
            id: 99,
            doe_id: 10,
            date: TODAY,
            breeding_record_id: 52,
            ease: "NORMAL",
            parity: 1,
            placenta_passed: null,
            mastitis_suspected: false,
            notes: null,
            created_at: "2026-01-01T00:00:00Z",
            kids: [],
            doe_tag: "G-052",
          },
          { status: 201 },
        );
      }),
    );
  });

  async function openDialog() {
    const user = userEvent.setup();
    renderWithProviders(<KiddingPage />);
    const upcoming = (await screen.findByText("Upcoming (next 30 days)")).closest(
      "[data-slot='card']",
    ) as HTMLElement;
    // ui-bug-08: the header's Record kidding is a doe picker; the row's opens this pregnancy.
    const [button] = within(upcoming).getAllByRole("button", { name: "Record kidding" });
    await user.click(button);
    return { user, dialog: await screen.findByRole("dialog") };
  }

  it("opens two unchosen rows for twins seen on the scan", async () => {
    const { dialog } = await openDialog();
    const sexes = within(dialog).getAllByLabelText(/^Kid \d+ sex$/);
    expect(sexes).toHaveLength(2);
    for (const trigger of within(dialog).getAllByLabelText(/^Kid \d+ (sex|status)$/)) {
      expect(trigger).toHaveTextContent("Choose");
      expect(trigger).not.toHaveTextContent(/Female|Male|Alive/);
    }
    expect(within(dialog).getByLabelText("Ease")).not.toHaveTextContent("Normal");
    // Nothing is flagged before the worker saves.
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("flags only the kid row left unchosen, including a row added by hand", async () => {
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole("button", { name: "Add kid" }));
    const sexes = within(dialog).getAllByLabelText(/^Kid \d+ sex$/);
    expect(sexes).toHaveLength(3);
    expect(sexes[2]).toHaveTextContent("Choose");

    await pick(user, within(dialog).getByLabelText("Ease"), "Normal");
    for (const index of [1, 2]) {
      await pick(user, within(dialog).getByLabelText(`Kid ${index} sex`), "Female");
      await pick(user, within(dialog).getByLabelText(`Kid ${index} status`), "Alive");
    }
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));

    expect(await within(dialog).findAllByText("Choose male or female.")).toHaveLength(1);
    expect(within(dialog).getAllByText("Choose alive, stillborn or died.")).toHaveLength(1);
    expect(within(dialog).queryByText("Choose how the birth went.")).not.toBeInTheDocument();
    expect(within(dialog).getByLabelText("Kid 3 sex")).toHaveAttribute("aria-invalid", "true");
    expect(within(dialog).getByLabelText("Kid 1 sex")).not.toHaveAttribute("aria-invalid");
    expect(bodies).toEqual([]);

    await user.click(within(dialog).getByRole("button", { name: "Remove kid 3" }));
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({
      ease: "NORMAL",
      kids: [
        expect.objectContaining({ sex: "F", status: "ALIVE" }),
        expect.objectContaining({ sex: "F", status: "ALIVE" }),
      ],
    });
  });

  it("posts a stillborn kid with its chosen sex and no neonatal care", async () => {
    record = pregnancy(1);
    const { user, dialog } = await openDialog();
    await pick(user, within(dialog).getByLabelText("Ease"), "Difficult");
    await pick(user, within(dialog).getByLabelText("Kid 1 sex"), "Male");
    await pick(user, within(dialog).getByLabelText("Kid 1 status"), "Stillborn");
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    const kids = bodies[0].kids as Record<string, unknown>[];
    expect(bodies[0].ease).toBe("DIFFICULT");
    expect(kids).toHaveLength(1);
    expect(kids[0]).toMatchObject({ sex: "M", status: "STILLBORN" });
    expect(kids[0]).not.toHaveProperty("colostrum_within_2h");
    expect(kids[0]).not.toHaveProperty("navel_dipped");
  });

  it("names the three required answers in Telugu", async () => {
    record = pregnancy(1);
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <KiddingPage />
      </LanguageProvider>,
    );
    const recordName = translate("te", "kidding.record", {
      parturition: translate("te", "kidding.noun.parturition"),
    });
    const [button] = await screen.findAllByRole("button", { name: recordName });
    await user.click(button);
    const dialog = await screen.findByRole("dialog");
    const save = dialog.querySelector('button[type="submit"]') as HTMLButtonElement;
    expect(save).not.toBeNull();
    await user.click(save);

    expect(await within(dialog).findByText("మగ లేదా ఆడ ఎంచుకోండి.")).toBeInTheDocument();
    expect(
      within(dialog).getByText("బతికి ఉంది, చనిపోయి పుట్టింది లేదా తర్వాత చనిపోయింది — ఎంచుకోండి."),
    ).toBeInTheDocument();
    expect(within(dialog).getByText("ఈత ఎలా జరిగిందో ఎంచుకోండి.")).toBeInTheDocument();
    expect(within(dialog).getAllByText("ఎంచుకోండి").length).toBeGreaterThanOrEqual(3);
    expect(bodies).toEqual([]);
  });
});

/** Verification round 2: the explicit choices next to the rules that were
 *  already there (a died kid's date, an answer fixed after an error). */
describe("breeding-04 (independent, round 2): explicit answers keep the older rules", () => {
  let bodies: Record<string, unknown>[];

  beforeEach(() => {
    window.localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    document.documentElement.lang = "en";
    bodies = [];
    const record = pregnancy(1);
    server.use(
      http.get("/api/kidding", () => {
        const payload: KiddingListOut = {
          records: [],
          upcoming: [record],
          upcoming_total: 1,
          upcoming_limit: 25,
          upcoming_offset: 0,
          overdue: [],
          overdue_total: 0,
          overdue_limit: 25,
          overdue_offset: 0,
          total: 0,
          limit: 50,
          offset: 0,
        };
        return HttpResponse.json(payload);
      }),
      http.post("/api/kidding", async ({ request }) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json(
          {
            id: 99,
            doe_id: 10,
            date: TODAY,
            breeding_record_id: 52,
            ease: "ASSISTED",
            parity: 1,
            placenta_passed: null,
            mastitis_suspected: false,
            notes: null,
            created_at: "2026-01-01T00:00:00Z",
            kids: [],
            doe_tag: "G-052",
          },
          { status: 201 },
        );
      }),
    );
  });

  async function openDialog() {
    const user = userEvent.setup();
    renderWithProviders(<KiddingPage />);
    const upcoming = (await screen.findByText("Upcoming (next 30 days)")).closest(
      "[data-slot='card']",
    ) as HTMLElement;
    // ui-bug-08: the header's Record kidding is a doe picker; the row's opens this pregnancy.
    const [button] = within(upcoming).getAllByRole("button", { name: "Record kidding" });
    await user.click(button);
    return { user, dialog: await screen.findByRole("dialog") };
  }

  it("a kid chosen as died still needs its mortality date, and posts it", async () => {
    const { user, dialog } = await openDialog();
    // Nothing about the kid's death is asked before the status is chosen.
    expect(within(dialog).queryByLabelText("Kid 1 mortality date *")).not.toBeInTheDocument();
    await pick(user, within(dialog).getByLabelText("Ease"), "Assisted");
    await pick(user, within(dialog).getByLabelText("Kid 1 sex"), "Female");
    await pick(user, within(dialog).getByLabelText("Kid 1 status"), "Died");
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    expect(await within(dialog).findByText("Mortality date is required")).toBeInTheDocument();
    expect(bodies).toEqual([]);

    await user.type(within(dialog).getByLabelText("Kid 1 mortality date *"), TODAY);
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({
      ease: "ASSISTED",
      kids: [expect.objectContaining({ sex: "F", status: "DIED", mortality_reported_at: TODAY })],
    });
  });

  it("an answer chosen after the refusal clears its own message only", async () => {
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole("button", { name: "Save kidding" }));
    expect(await within(dialog).findByText("Choose how the birth went.")).toBeInTheDocument();
    expect(within(dialog).getByText("Choose male or female.")).toBeInTheDocument();
    expect(within(dialog).getByText("Choose alive, stillborn or died.")).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Ease")).toHaveAttribute("aria-invalid", "true");

    await pick(user, within(dialog).getByLabelText("Ease"), "Assisted");
    await waitFor(() =>
      expect(within(dialog).queryByText("Choose how the birth went.")).not.toBeInTheDocument(),
    );
    expect(within(dialog).getByText("Choose male or female.")).toBeInTheDocument();
    expect(bodies).toEqual([]);
  });
});
