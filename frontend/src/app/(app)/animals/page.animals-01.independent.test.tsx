/**
 * animals-01 independent verification (round 1): the Add animal dialog's
 * entry modes, from the owner's side.
 *
 * - A mode switch never carries one mode's bucket or import reason into
 *   another: an owner who starts an "already on the farm" entry and then
 *   records a new purchase sends QUARANTINE and no reason (a stale reason
 *   would silently turn the purchase into an import with no quarantine).
 * - Switching between the two "already on the farm" modes clears the chosen
 *   bucket, so nothing is saved into a pen the owner did not pick for it.
 * - Neither existing mode ever offers Quarantine, and a male is offered only
 *   the pens a male may enter.
 * - The owner's deep link lands in the bought-earlier mode in Telugu too.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import AnimalsPage from "./page";

const nav = vi.hoisted(() => {
  const state = { search: "" };
  const applyUrl = (url: string) => {
    state.search = url.includes("?") ? url.slice(url.indexOf("?") + 1) : "";
  };
  const push = vi.fn(applyUrl);
  const replace = vi.fn((url: string) => applyUrl(url));
  return { state, push, replace, router: { push, replace, prefetch: vi.fn() } };
});

vi.mock("next/navigation", () => ({
  useRouter: () => nav.router,
  usePathname: () => "/animals",
  useSearchParams: () => new URLSearchParams(nav.state.search),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  (window as unknown as { ResizeObserver: typeof ResizeObserverStub }).ResizeObserver =
    ResizeObserverStub;
});

const EXISTING = "Already on the farm – bought earlier";
const NEW_PURCHASE = "New purchase (arrives into quarantine)";
const BORN = "Historical born-on-farm import";

const animal = {
  id: 1,
  tag_number: "G-001",
  name: null,
  breed: "Osmanabadi",
  sex: "F",
  date_of_birth: "2024-05-10",
  estimated_dob: null,
  birth_type: null,
  source: "PURCHASED",
  dam_id: null,
  sire_id: null,
  birth_weight: null,
  current_bucket: "FOUNDATION",
  status: "ACTIVE",
  status_date: null,
  sale_price: null,
  purchase_date: null,
  purchase_price: null,
  seller_name: null,
  cull_candidate: false,
  age_months: 30,
  latest_weight_kg: 30,
  movement_restricted: false,
};

type User = ReturnType<typeof userEvent.setup>;

async function pickOption(user: User, trigger: HTMLElement, name: string) {
  await user.click(trigger);
  await user.click(await screen.findByRole("option", { name }));
}

async function optionNames(user: User, trigger: HTMLElement): Promise<string[]> {
  await user.click(trigger);
  const names = (await screen.findAllByRole("option")).map((option) => option.textContent ?? "");
  await user.keyboard("{Escape}");
  return names;
}

let bodies: Record<string, unknown>[];

beforeEach(() => {
  nav.state.search = "";
  nav.replace.mockClear();
  bodies = [];
  server.use(
    http.get("/api/animals", () =>
      HttpResponse.json({ animals: [animal], total: 1, limit: 50, offset: 0 }),
    ),
    http.post("/api/animals", async ({ request }) => {
      bodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ ...animal, id: 100 + bodies.length }, { status: 201 });
    }),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function openDialog(user: User) {
  renderWithProviders(<AnimalsPage />);
  await screen.findAllByText("G-001");
  await user.click(screen.getByRole("button", { name: "Add animal" }));
  return await screen.findByRole("dialog", { name: "Add animal" });
}

describe("Add animal entry modes (animals-01 independent)", () => {
  it("never carries an import's bucket or reason into a new purchase", async () => {
    const user = userEvent.setup();
    const dialog = await openDialog(user);
    await pickOption(user, within(dialog).getByLabelText("Sex *"), "Male");
    await pickOption(user, within(dialog).getByLabelText("Source *"), EXISTING);
    await pickOption(user, within(dialog).getByLabelText("Bucket *"), "Male kids");
    await user.type(
      within(dialog).getByLabelText("Historical import reason *"),
      "Bought at Bodhan shandy, 2025",
    );
    // The owner changes their mind: this one was bought this week.
    await pickOption(user, within(dialog).getByLabelText("Source *"), NEW_PURCHASE);
    expect(within(dialog).queryByLabelText("Historical import reason *")).not.toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("Tag number"), "NEW-M-1");
    await user.click(within(dialog).getByRole("button", { name: "Save animal" }));

    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({
      tag_number: "NEW-M-1",
      sex: "M",
      source: "PURCHASED",
      current_bucket: "QUARANTINE",
      historical_import_reason: null,
    });
  });

  it("clears the chosen bucket when the owner switches between the existing modes", async () => {
    const user = userEvent.setup();
    const dialog = await openDialog(user);
    await pickOption(user, within(dialog).getByLabelText("Source *"), EXISTING);
    await pickOption(user, within(dialog).getByLabelText("Bucket *"), "Foundation");
    expect(within(dialog).getByLabelText("Bucket *")).toHaveTextContent("Foundation");

    await pickOption(user, within(dialog).getByLabelText("Source *"), BORN);
    expect(within(dialog).getByLabelText("Bucket *")).toHaveTextContent("Choose a bucket");
    await user.type(within(dialog).getByLabelText("Historical import reason *"), "Old register");
    await user.click(within(dialog).getByRole("button", { name: "Save animal" }));
    expect(
      await within(dialog).findByText("Choose the bucket this animal is in"),
    ).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
  });

  it("offers a male only his own pens in both existing modes, never Quarantine", async () => {
    const user = userEvent.setup();
    const dialog = await openDialog(user);
    await pickOption(user, within(dialog).getByLabelText("Sex *"), "Male");
    for (const mode of [EXISTING, BORN]) {
      await pickOption(user, within(dialog).getByLabelText("Source *"), mode);
      const offered = await optionNames(user, within(dialog).getByLabelText("Bucket *"));
      expect(offered, mode).toContain("Male kids");
      for (const forbidden of [
        "Quarantine",
        "Female kids",
        "Pregnancy A",
        "Pregnancy B",
        "Delivery",
        "Resting",
      ]) {
        expect(offered, `${mode}: ${forbidden}`).not.toContain(forbidden);
      }
    }
  });

  it("lands the owner's deep link in the bought-earlier mode in Telugu", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    nav.state.search = "new=1&mode=existing";
    renderWithProviders(
      <LanguageProvider>
        <AnimalsPage />
      </LanguageProvider>,
    );
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("ఇప్పటికే ఫారంలో ఉంది – ముందే కొన్నది")).toBeInTheDocument();
    expect(within(dialog).getByTestId("create-bucket")).toHaveTextContent("దొడ్డి ఎంచుకోండి");
    expect(within(dialog).getByTestId("create-recent-purchase-hint")).toHaveTextContent(
      "గత 45 రోజుల్లో కొన్నారా?",
    );
  });
});
