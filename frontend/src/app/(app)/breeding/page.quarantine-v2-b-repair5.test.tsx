/**
 * quarantine-v2 round B, repair 5: the service and pregnancy forms.
 *
 * - A goat refused for breeding (a bought goat with no negative blood test, one
 *   whose brucellosis or Johne's test is not finished, one that shared the shed
 *   with an open case) is refused with what to do instead (ECm9, B3).
 * - The owner alone records a mating nobody chose: the pickers then offer every
 *   doe and male on the farm that day, and the form says so to the server.
 * - "How far on is she" says whose word it is (IR39).
 */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { UnrecordedPregnancyDialog } from "@/components/unrecorded-pregnancy-dialog";
import { addDays, farmToday } from "@/lib/format";
import { translate } from "@/lib/i18n";
import type { MessageKey } from "@/lib/i18n/en";
import { ALL_PERMISSIONS, permissionsHandler, server } from "@/test/msw-server";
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

const EN = (key: Parameters<typeof translate>[1], args?: Parameters<typeof translate>[2]) =>
  translate("en", key, args);
const SERVED = addDays(farmToday(), -2);
const goat = (id: number, tag: string) => ({
  id, tag_number: tag, name: null, age_months: 18, latest_weight_kg: 30, purchase_date: null,
  current_bucket: "FOUNDATION", status: "ACTIVE", effective_dob: addDays(farmToday(), -540),
});
/** What each picker offers: today's candidates, and every goat of that day. */
const OFFERED: Readonly<Record<string, ReturnType<typeof goat>[]>> = {
  doe: [goat(10, "D-CLEAN")],
  buck: [goat(20, "B-SIRE")],
  pregnancy_record: [goat(10, "D-CLEAN"), goat(12, "D-BOUGHT")],
  herd_sire_of_record: [goat(20, "B-SIRE"), goat(22, "M-FATTENING")],
};

let kinds: string[];
let posted: Record<string, unknown>[];
let answer: () => Response;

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

beforeEach(() => {
  kinds = [];
  posted = [];
  answer = () => HttpResponse.json({ id: 99 }, { status: 201 });
  server.use(
    http.get("/api/breeding", () =>
      HttpResponse.json({
        records: [],
        candidate_availability: { eligible_doe_count: 1, eligible_buck_count: 1 },
        total: 0, limit: 50, offset: 0,
      }),
    ),
    http.get("/api/breeding/candidates", ({ request }) => {
      const kind = new URL(request.url).searchParams.get("kind") ?? "";
      kinds.push(kind);
      const rows = OFFERED[kind] ?? [];
      return HttpResponse.json({ candidates: rows, total: rows.length, limit: 50, offset: 0 });
    }),
    http.post("/api/breeding", async ({ request }) => {
      posted.push((await request.json()) as Record<string, unknown>);
      return answer();
    }),
  );
});

async function openForm() {
  const user = userEvent.setup();
  renderWithProviders(<BreedingPage />);
  // The page's header and its empty list each have the button.
  await user.click((await screen.findAllByRole("button", { name: "Add breeding" }))[0]!);
  const dialog = await screen.findByRole("dialog", { name: "Add breeding" });
  return { user, dialog };
}

async function pick(user: User, dialog: HTMLElement, field: string, tag: RegExp) {
  await user.click(within(dialog).getByRole("button", { name: field }));
  await user.click(await screen.findByRole("option", { name: tag }));
}

describe("repair 5: a mating nobody chose", () => {
  it("lets the owner pick a goat of that day, and says that it already happened", async () => {
    const { user, dialog } = await openForm();
    // A pick from the first list is not kept: the two lists differ.
    await pick(user, dialog, "Doe *", /D-CLEAN/);
    await user.click(within(dialog).getByTestId("breeding-already-happened"));
    expect(within(dialog).getByRole("button", { name: "Doe *" })).not.toHaveTextContent("D-CLEAN");
    fireEvent.change(within(dialog).getByLabelText("Breeding date *"), { target: { value: SERVED } });
    await pick(user, dialog, "Doe *", /D-BOUGHT/);
    await pick(user, dialog, "Buck *", /M-FATTENING/);
    expect(kinds).toEqual(expect.arrayContaining(["pregnancy_record", "herd_sire_of_record"]));
    await user.click(within(dialog).getByRole("button", { name: "Save breeding" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toEqual({
      doe_id: 12, buck_id: 22, breeding_date: SERVED, already_happened: true,
    });
  });

  it("sends an ordinary service with no such word", async () => {
    const { user, dialog } = await openForm();
    await pick(user, dialog, "Doe *", /D-CLEAN/);
    await pick(user, dialog, "Buck *", /B-SIRE/);
    await user.click(within(dialog).getByRole("button", { name: "Save breeding" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).not.toHaveProperty("already_happened");
    expect(kinds).not.toContain("herd_sire_of_record");
  });

  it("is not offered to a manager", async () => {
    server.use(permissionsHandler(ALL_PERMISSIONS));
    const { dialog } = await openForm();
    expect(within(dialog).queryByTestId("breeding-already-happened")).not.toBeInTheDocument();
  });
});

describe("repair 5: a refused service says what to do", () => {
  it.each<[string, MessageKey]>([
    ["SIRE_RBPT_REQUIRED", "quarantine.bar.SIRE_RBPT_REQUIRED"],
    ["BRUCELLOSIS_PENDING", "quarantine.bar.BRUCELLOSIS_PENDING"],
    ["GROUP_BRUCELLOSIS", "quarantine.bar.GROUP_BRUCELLOSIS"],
    ["JOHNES_PENDING", "quarantine.bar.JOHNES_PENDING"],
  ])("%s", async (bar, key) => {
    answer = () =>
      HttpResponse.json(
        {
          detail: "This goat may not be bred",
          code: "LIFECYCLE_CONFLICT",
          reason: "BREEDING_BARRED",
          params: { tag: "D-CLEAN", bar },
        },
        { status: 409 },
      );
    const { user, dialog } = await openForm();
    await pick(user, dialog, "Doe *", /D-CLEAN/);
    await pick(user, dialog, "Buck *", /B-SIRE/);
    await user.click(within(dialog).getByRole("button", { name: "Save breeding" }));
    await waitFor(() =>
      expect(dialog).toHaveTextContent(
        EN("serverErrors.breedingBarred", { tag: "D-CLEAN", why: EN(key) }),
      ),
    );
  });
});

describe("repair 5: whose word a bought pregnancy rests on", () => {
  it("is never left unsaid while her arrival look stands", async () => {
    const bodies: Record<string, unknown>[] = [];
    server.use(
      http.get("/api/breeding/candidates", () =>
        HttpResponse.json({
          candidates: [{ ...goat(12, "D-BOUGHT"), looks_late_pregnant: true }],
          total: 1, limit: 50, offset: 0,
        }),
      ),
      http.post("/api/breeding/unrecorded-service", async ({ request }) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ id: 1 }, { status: 201 });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(
      <UnrecordedPregnancyDialog
        open
        onOpenChange={vi.fn()}
        isOwner
        prefill={{ id: 12, tag: "D-BOUGHT" }}
        onSaved={vi.fn()}
      />,
    );
    const dialog = await screen.findByRole("dialog", { name: EN("breeding.pregnancy.title") });
    await waitFor(() => expect(dialog).toHaveTextContent("D-BOUGHT"));
    await user.click(within(dialog).getByTestId("pregnancy-mode-foetalAge"));
    await user.type(within(dialog).getByTestId("pregnancy-foetal-age"), "62");
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    expect(await within(dialog).findByTestId("pregnancy-confirmed-by-error")).toHaveTextContent(
      EN("breeding.pregnancy.validation.confirmedBy"),
    );
    expect(bodies).toEqual([]);
    await user.click(within(dialog).getByTestId("pregnancy-confirmed-by-SELLER_WORD"));
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ confirmed_by: "SELLER_WORD" });
  });

  it.each([
    ["VET", { confirmed_by: "VET" }],
    [null, null],
  ])("sends it when given: %s", async (word, sent) => {
    const bodies: Record<string, unknown>[] = [];
    server.use(
      http.post("/api/breeding/unrecorded-service", async ({ request }) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ id: 1 }, { status: 201 });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(
      <UnrecordedPregnancyDialog
        open
        onOpenChange={vi.fn()}
        isOwner
        prefill={{ id: 12, tag: "D-BOUGHT" }}
        onSaved={vi.fn()}
      />,
    );
    const dialog = await screen.findByRole("dialog", { name: EN("breeding.pregnancy.title") });
    if (word !== null) await user.click(within(dialog).getByTestId(`pregnancy-confirmed-by-${word}`));
    await user.click(within(dialog).getByTestId("pregnancy-mode-foetalAge"));
    await user.type(within(dialog).getByTestId("pregnancy-foetal-age"), "105");
    await user.click(within(dialog).getByTestId("pregnancy-sire-offfarm"));
    await user.click(within(dialog).getByTestId("pregnancy-submit"));
    await waitFor(() => expect(bodies).toHaveLength(1));
    if (sent === null) expect(bodies[0]).not.toHaveProperty("confirmed_by");
    else expect(bodies[0]).toMatchObject(sent);
  });
});
