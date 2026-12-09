/**
 * frontend-02, independent tester (fe-auth-pages-shell-2): an owner's blocked
 * account deletion says to transfer the farm first, in English and Telugu.
 *
 * The backend answers 409 {detail, code: LIFECYCLE_CONFLICT, reason:
 * OWNER_DELETE_BLOCKED}. The dialog used to show "refresh and try again" for
 * it. The error here is a real ApiError carrying the reason, exactly as
 * apiFetch builds it; only the network call is replaced.
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";

import { AccountDialog } from "./account-dialog";

const mocks = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  authSessionEpochValue: vi.fn(),
  mutateAsync: vi.fn(),
  signOut: vi.fn(),
  updateUser: vi.fn(),
  toastSuccess: vi.fn(),
}));

vi.mock("@/api/generated/endpoints", () => ({
  useChangePasswordApiAuthChangePasswordPost: () => ({ mutateAsync: mocks.mutateAsync }),
}));

vi.mock("@/lib/api-client", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  apiFetch: mocks.apiFetch,
  authSessionEpochValue: mocks.authSessionEpochValue,
}));

vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({ signOut: mocks.signOut, updateUser: mocks.updateUser }),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: mocks.toastSuccess } }));

const OWNER_DETAIL =
  "Account deletion is unavailable while this account owns a farm; transfer ownership to a password-enabled active team member first.";

function ownerRefusal(reason: string | null): ApiError {
  return new ApiError(409, OWNER_DETAIL, [], "LIFECYCLE_CONFLICT", null, reason, null);
}

async function tryToDelete(language: "en" | "te") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const user = userEvent.setup();
  render(
    <LanguageProvider>
      <AccountDialog name="Owner" email="owner@example.test" />
    </LanguageProvider>,
  );
  const trigger = await screen.findByRole("button", {
    name: translate(language, "account.triggerAria", { name: "Owner" }),
  });
  await user.click(trigger);
  const dialog = await screen.findByRole("dialog", { name: translate(language, "account.title") });
  await user.click(
    within(dialog).getByRole("button", { name: translate(language, "account.delete.start") }),
  );
  await user.type(
    within(dialog).getByLabelText(translate(language, "account.delete.passwordLabel")),
    "owner-password",
  );
  await user.click(
    within(dialog).getByRole("button", { name: translate(language, "account.delete.confirm") }),
  );
  return dialog;
}

describe("AccountDialog — an owner's blocked deletion (frontend-02)", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
    vi.clearAllMocks();
    mocks.authSessionEpochValue.mockReturnValue(1);
  });

  it.each(["en", "te"] as const)("says to transfer the farm first (%s)", async (language) => {
    mocks.apiFetch.mockRejectedValue(ownerRefusal("OWNER_DELETE_BLOCKED"));
    const dialog = await tryToDelete(language);

    const alert = await within(dialog).findByRole("alert");
    expect(alert).toHaveTextContent(translate(language, "serverErrors.ownerDeleteBlocked"));
    expect(alert).not.toHaveTextContent(translate(language, "serverErrors.lifecycleConflict"));
    expect(alert).not.toHaveTextContent("Account deletion is unavailable");
    expect(mocks.signOut).not.toHaveBeenCalled();
    expect(mocks.toastSuccess).not.toHaveBeenCalled();
  });

  it("an older server without the reason still gets the family sentence, not a crash", async () => {
    mocks.apiFetch.mockRejectedValue(ownerRefusal(null));
    const dialog = await tryToDelete("en");

    const alert = await within(dialog).findByRole("alert");
    expect(alert).toHaveTextContent(translate("en", "serverErrors.lifecycleConflict"));
    expect(mocks.signOut).not.toHaveBeenCalled();
  });
});
