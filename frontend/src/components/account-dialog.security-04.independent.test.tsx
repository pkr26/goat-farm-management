/**
 * security-04 independent verification (be-auth-api-2): the account dialog's
 * second factor for password change and account deletion.
 *
 * Aimed at what the implementer's tests leave out: a code typed with spaces
 * around it, the server's refusal named by its reason alone, the wrong-code
 * answer (dialog stays, nothing refreshes, nobody is signed out), Telugu
 * labels and messages, the code not surviving a completed change, and the
 * tablet's password-only form.
 */

import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";

import { AccountDialog } from "./account-dialog";

const mocks = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  authSessionEpochValue: vi.fn(),
  mutateAsync: vi.fn(),
  refreshSessionDetailed: vi.fn(),
  signOut: vi.fn(),
  toastSuccess: vi.fn(),
  updateUser: vi.fn(),
  user: null as { id: number; email: string; name: string | null; totp_state: string | null } | null,
}));

vi.mock("@/api/generated/endpoints", () => ({
  useChangePasswordApiAuthChangePasswordPost: () => ({ mutateAsync: mocks.mutateAsync }),
}));

vi.mock("@/lib/api-client", () => {
  // The real constructor's positions: (status, detail, validationIssues,
  // code, retryAfterSeconds, reason, params).
  class MockApiError extends Error {
    status: number;
    detail: string;
    code: string | null;
    reason: string | null;
    params: null;

    constructor(status: number, detail: string, ...rest: unknown[]) {
      super(detail);
      this.status = status;
      this.detail = detail;
      this.code = typeof rest[1] === "string" ? rest[1] : null;
      this.reason = typeof rest[3] === "string" ? rest[3] : null;
      this.params = null;
    }
  }
  return {
    ApiError: MockApiError,
    apiFetch: mocks.apiFetch,
    authSessionEpochValue: mocks.authSessionEpochValue,
    refreshSessionDetailed: mocks.refreshSessionDetailed,
  };
});

vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({ signOut: mocks.signOut, updateUser: mocks.updateUser, user: mocks.user }),
}));

vi.mock("@/lib/format", () => ({ farmToday: () => "2026-12-11" }));
vi.mock("@/lib/toast", () => ({ toast: { success: mocks.toastSuccess } }));

const CODE_REQUIRED = "Enter the code from your authenticator app.";
const CODE_INVALID = "That code is not valid right now.";

function setUser(totp_state: string | null) {
  mocks.user = { id: 1, email: "owner@goatfarm.test", name: "Owner", totp_state };
}

async function openAccount(user: ReturnType<typeof userEvent.setup>, language: "en" | "te" = "en") {
  await user.click(
    screen.getByRole("button", { name: translate(language, "account.triggerAria", { name: "Owner" }) }),
  );
  return screen.getByRole("dialog", { name: translate(language, "account.title") });
}

async function fillPasswordChange(
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
  language: "en" | "te" = "en",
) {
  await user.type(
    within(dialog).getByLabelText(translate(language, "account.password.currentLabel")),
    "old-password",
  );
  await user.type(
    within(dialog).getByLabelText(translate(language, "account.password.newLabel")),
    "new-password-123",
  );
  await user.type(
    within(dialog).getByLabelText(translate(language, "account.password.confirmLabel")),
    "new-password-123",
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.authSessionEpochValue.mockReturnValue(1);
  mocks.mutateAsync.mockResolvedValue({ status: 200 });
  mocks.refreshSessionDetailed.mockResolvedValue({
    kind: "session",
    body: {
      access_token: "rotated",
      user: { id: 1, email: "owner@goatfarm.test", name: "Owner", totp_state: "ACTIVE" },
    },
  });
  mocks.signOut.mockResolvedValue(undefined);
  setUser("ACTIVE");
});

afterEach(() => {
  cleanup();
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

describe("security-04 password change: the code", () => {
  it("sends the typed code without the spaces around it", async () => {
    const user = userEvent.setup();
    render(<AccountDialog name="Owner" email="owner@goatfarm.test" />);
    const dialog = await openAccount(user);
    await fillPasswordChange(user, dialog);
    await user.type(within(dialog).getByLabelText("Authenticator code for password change"), " 123456 ");
    await user.click(within(dialog).getByRole("button", { name: "Change password" }));
    await waitFor(() =>
      expect(mocks.mutateAsync).toHaveBeenCalledWith({
        data: { current_password: "old-password", new_password: "new-password-123", code: "123456" },
      }),
    );
  });

  it("shows the code field when the server names the reason, whatever its wording", async () => {
    setUser(null);
    mocks.mutateAsync.mockRejectedValueOnce(
      new ApiError(400, "Second factor needed.", [], null, null, "SECOND_FACTOR_REQUIRED"),
    );
    const user = userEvent.setup();
    render(<AccountDialog name="Owner" email="owner@goatfarm.test" />);
    const dialog = await openAccount(user);
    expect(within(dialog).queryByLabelText("Authenticator code for password change")).toBeNull();
    await fillPasswordChange(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Change password" }));
    expect(await within(dialog).findByText(CODE_REQUIRED)).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Authenticator code for password change")).toHaveValue("");
    expect(mocks.refreshSessionDetailed).not.toHaveBeenCalled();
  });

  it("keeps the dialog open after a wrong code: no refresh, no sign-out, no success", async () => {
    mocks.mutateAsync.mockRejectedValueOnce(new ApiError(400, CODE_INVALID));
    const user = userEvent.setup();
    render(<AccountDialog name="Owner" email="owner@goatfarm.test" />);
    const dialog = await openAccount(user);
    await fillPasswordChange(user, dialog);
    await user.type(within(dialog).getByLabelText("Authenticator code for password change"), "000000");
    await user.click(within(dialog).getByRole("button", { name: "Change password" }));
    expect(await within(dialog).findByText(CODE_INVALID)).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "Account & password" })).toBeInTheDocument();
    expect(mocks.refreshSessionDetailed).not.toHaveBeenCalled();
    expect(mocks.signOut).not.toHaveBeenCalled();
    expect(mocks.toastSuccess).not.toHaveBeenCalled();
    expect(mocks.updateUser).not.toHaveBeenCalled();
  });

  it("does not keep the code once the change is done", async () => {
    const user = userEvent.setup();
    render(<AccountDialog name="Owner" email="owner@goatfarm.test" />);
    let dialog = await openAccount(user);
    await fillPasswordChange(user, dialog);
    await user.type(within(dialog).getByLabelText("Authenticator code for password change"), "123456");
    await user.click(within(dialog).getByRole("button", { name: "Change password" }));
    await waitFor(() => expect(mocks.toastSuccess).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    dialog = await openAccount(user);
    expect(within(dialog).getByLabelText("Authenticator code for password change")).toHaveValue("");
  });

  it("asks for the code on the tablet's password-only form too", async () => {
    const user = userEvent.setup();
    render(<AccountDialog name="Worker" email="worker@goatfarm.test" passwordOnly />);
    await user.click(screen.getByTestId("worker-change-password"));
    const dialog = screen.getByRole("dialog", { name: "Account & password" });
    await fillPasswordChange(user, dialog);
    const code = within(dialog).getByTestId("account-password-code");
    expect(code).toHaveAccessibleName("Authenticator code for password change");
    await user.type(code, "ABCDE-FGHJK");
    await user.click(within(dialog).getByRole("button", { name: "Change password" }));
    await waitFor(() =>
      expect(mocks.mutateAsync).toHaveBeenCalledWith({
        data: {
          current_password: "old-password",
          new_password: "new-password-123",
          code: "ABCDE-FGHJK",
        },
      }),
    );
  });
});

describe("security-04 account deletion: the code", () => {
  async function startDelete(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement) {
    await user.click(within(dialog).getByRole("button", { name: "Delete my account…" }));
    await user.type(
      within(dialog).getByLabelText("Current password to delete account"),
      "owner-password",
    );
  }

  it("sends the typed code without the spaces around it", async () => {
    mocks.apiFetch.mockResolvedValue(undefined);
    const user = userEvent.setup();
    render(<AccountDialog name="Owner" email="owner@goatfarm.test" />);
    const dialog = await openAccount(user);
    await startDelete(user, dialog);
    await user.type(within(dialog).getByLabelText("Authenticator code to delete account"), " 654321 ");
    await user.click(within(dialog).getByRole("button", { name: "Delete account and access" }));
    await waitFor(() => expect(mocks.signOut).toHaveBeenCalledOnce());
    expect(mocks.apiFetch).toHaveBeenCalledWith("/api/auth/account", {
      method: "DELETE",
      body: JSON.stringify({ current_password: "owner-password", code: "654321" }),
    });
  });

  it("keeps the account after a wrong code: the dialog stays and nobody is signed out", async () => {
    mocks.apiFetch.mockRejectedValueOnce(new ApiError(400, CODE_INVALID));
    const user = userEvent.setup();
    render(<AccountDialog name="Owner" email="owner@goatfarm.test" />);
    const dialog = await openAccount(user);
    await startDelete(user, dialog);
    await user.type(within(dialog).getByLabelText("Authenticator code to delete account"), "000000");
    await user.click(within(dialog).getByRole("button", { name: "Delete account and access" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(CODE_INVALID);
    expect(mocks.signOut).not.toHaveBeenCalled();
    expect(within(dialog).getByRole("button", { name: "Delete account and access" })).toBeEnabled();
  });

  it("keeps the confirm button disabled while the code is only spaces", async () => {
    const user = userEvent.setup();
    render(<AccountDialog name="Owner" email="owner@goatfarm.test" />);
    const dialog = await openAccount(user);
    await startDelete(user, dialog);
    await user.type(within(dialog).getByLabelText("Authenticator code to delete account"), "   ");
    expect(within(dialog).getByRole("button", { name: "Delete account and access" })).toBeDisabled();
    expect(mocks.apiFetch).not.toHaveBeenCalled();
  });
});

describe("security-04 in Telugu", () => {
  it("labels the code fields and words the refusals in Telugu", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    mocks.apiFetch.mockRejectedValueOnce(new ApiError(400, CODE_INVALID));
    const user = userEvent.setup();
    render(
      <LanguageProvider>
        <AccountDialog name="Owner" email="owner@goatfarm.test" />
      </LanguageProvider>,
    );
    const dialog = await openAccount(user, "te");
    await fillPasswordChange(user, dialog, "te");
    const code = within(dialog).getByLabelText(translate("te", "account.password.codeLabel"));
    expect(code).toBeInTheDocument();
    expect(translate("te", "account.password.codeLabel")).not.toBe(
      translate("en", "account.password.codeLabel"),
    );
    // No code: the Telugu sentence, and nothing sent.
    await user.click(
      within(dialog).getByRole("button", { name: translate("te", "account.password.change") }),
    );
    expect(
      await within(dialog).findByText(translate("te", "serverErrors.stepUpCodeRequired")),
    ).toBeInTheDocument();
    expect(mocks.mutateAsync).not.toHaveBeenCalled();
    // Deletion: the Telugu label, then the server's wrong-code answer in Telugu.
    await user.click(within(dialog).getByRole("button", { name: translate("te", "account.delete.start") }));
    await user.type(
      within(dialog).getByLabelText(translate("te", "account.delete.passwordLabel")),
      "owner-password",
    );
    await user.type(
      within(dialog).getByLabelText(translate("te", "account.delete.codeLabel")),
      "000000",
    );
    await user.click(
      within(dialog).getByRole("button", { name: translate("te", "account.delete.confirm") }),
    );
    expect(
      await within(dialog).findByText(translate("te", "login.totpCodeInvalid")),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(CODE_INVALID)).toBeNull();
  });
});
