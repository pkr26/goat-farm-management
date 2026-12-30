/**
 * quarantine-v2 round B, repair 5 (B7, R44): a single male bought now is asked
 * whether he was bought to breed with; then his brucellosis and Johne's tests
 * start with his quarantine. The question stands only on a new purchase of a
 * male, and its answer is sent only while it applies.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import AnimalsPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/animals",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));
vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

type User = ReturnType<typeof userEvent.setup>;

const NEW_PURCHASE = translate("en", "animals.create.sourcePurchased");
let posted: Record<string, unknown>[];

beforeEach(() => {
  posted = [];
  server.use(
    http.get("/api/animals", () => HttpResponse.json({ animals: [], total: 0, limit: 50, offset: 0 })),
    http.post("/api/animals", async ({ request }) => {
      posted.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ id: 100 + posted.length, tag_number: "NEW-M-1" }, { status: 201 });
    }),
  );
});

async function pick(user: User, dialog: HTMLElement, field: string, option: string) {
  await user.click(within(dialog).getByLabelText(field));
  await user.click(await screen.findByRole("option", { name: option }));
}

async function newPurchase(sex: "Male" | "Female") {
  const user = userEvent.setup();
  renderWithProviders(<AnimalsPage />);
  await user.click((await screen.findAllByRole("button", { name: "Add animal" }))[0]!);
  const dialog = await screen.findByRole("dialog", { name: "Add animal" });
  await pick(user, dialog, "Sex *", sex);
  await pick(user, dialog, "Source *", NEW_PURCHASE);
  await user.type(within(dialog).getByLabelText("Tag number"), "NEW-M-1");
  return { user, dialog };
}

const save = (dialog: HTMLElement) => within(dialog).getByRole("button", { name: "Save animal" });

describe("repair 5: what a single bought male was bought for", () => {
  it.each([
    ["to breed with", true],
    ["for meat", false],
  ])("%s", async (_name, forBreeding) => {
    const { user, dialog } = await newPurchase("Male");
    const box = within(dialog).getByTestId("animal-for-breeding");
    expect(box).not.toBeChecked();
    if (forBreeding) await user.click(box);
    await user.click(save(dialog));
    await waitFor(() => expect(posted).toHaveLength(1));
    if (forBreeding) expect(posted[0]).toMatchObject({ sex: "M", purpose: "BREEDING_SIRE" });
    else expect(posted[0]).not.toHaveProperty("purpose");
  });

  it("is not asked of a female, and a male's answer goes with him", async () => {
    const { user, dialog } = await newPurchase("Male");
    await user.click(within(dialog).getByTestId("animal-for-breeding"));
    await pick(user, dialog, "Sex *", "Female");
    expect(within(dialog).queryByTestId("animal-for-breeding")).not.toBeInTheDocument();
    await user.click(save(dialog));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ sex: "F" });
    expect(posted[0]).not.toHaveProperty("purpose");
  });
});
