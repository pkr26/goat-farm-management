/**
 * security-04 independent verification (be-auth-api-2): the farm-ownership
 * transfer dialog's second factor.
 *
 * Aimed at what the implementer's tests leave out: a code typed with spaces
 * around it, a lower-case recovery code, the server's wrong-code answer in
 * English and Telugu (the dialog stays, nothing navigates), a code of spaces
 * keeping the button disabled, and Cancel forgetting the typed code.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { ALL_PERMISSIONS, server, TEST_ACCESS_TOKEN, TEST_FARMS, TEST_USER } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import TeamPage from "../page";

const { replace, success, toastError } = vi.hoisted(() => ({
  replace: vi.fn(),
  success: vi.fn(),
  toastError: vi.fn(),
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace, prefetch: vi.fn() }),
  usePathname: () => "/team",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));
vi.mock("@/lib/toast", () => ({ toast: { success, error: toastError } }));

const CODE_INVALID = "That code is not valid right now.";
const successor = {
  id: 5,
  user_id: 50,
  email: "next@example.com",
  name: "Successor",
  role_id: 1,
  role_name: "Keeper",
  is_active: true,
  can_reset_password: true,
  reset_password_block_reason: null,
  pin_set: false,
};
const payload = { memberships: [successor], roles: [], permission_groups: [], permission_labels: {} };

beforeEach(() => {
  replace.mockClear();
  success.mockClear();
  toastError.mockClear();
  Object.assign(HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
  server.use(
    http.get("/api/team", () => HttpResponse.json(payload)),
    http.get("/api/auth/permissions", () => HttpResponse.json({ is_owner: true, permissions: ALL_PERMISSIONS })),
    // The signed-in owner has two-factor on.
    http.post("/api/auth/refresh", () =>
      HttpResponse.json({ access_token: TEST_ACCESS_TOKEN, user: { ...TEST_USER, totp_state: "ACTIVE" } }),
    ),
  );
});

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

async function openTransfer(language: "en" | "te" = "en") {
  const user = userEvent.setup();
  if (language === "te") {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(<LanguageProvider><TeamPage /></LanguageProvider>);
  } else {
    renderWithProviders(<TeamPage />);
  }
  await screen.findAllByText(successor.email);
  await user.click(screen.getByRole("button", { name: translate(language, "team.transfer.action") }));
  const dialog = await screen.findByRole("dialog", { name: translate(language, "team.transfer.title") });
  await user.click(within(dialog).getByRole("combobox", { name: translate(language, "team.transfer.recipient") }));
  await user.click(await screen.findByRole("option", { name: /Successor/ }));
  await user.type(within(dialog).getByLabelText(translate(language, "team.transfer.password")), "owner-current-secret");
  await user.click(within(dialog).getByRole("checkbox"));
  return { user, dialog };
}

describe("security-04 transfer: the code", () => {
  it("sends the typed code without the spaces around it", async () => {
    let body: unknown;
    server.use(http.post("/api/auth/farms/:farmId/transfer-ownership", async ({ request }) => {
      body = await request.json();
      return HttpResponse.json(TEST_FARMS[0]);
    }));
    const { user, dialog } = await openTransfer();
    await user.type(within(dialog).getByLabelText("Your authenticator code"), " 123456 ");
    await user.click(within(dialog).getByRole("button", { name: "Transfer ownership" }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/farm-select"));
    expect(body).toEqual({ membership_id: 5, current_password: "owner-current-secret", code: "123456" });
  });

  it("accepts a lower-case recovery code", async () => {
    let body: unknown;
    server.use(http.post("/api/auth/farms/:farmId/transfer-ownership", async ({ request }) => {
      body = await request.json();
      return HttpResponse.json(TEST_FARMS[0]);
    }));
    const { user, dialog } = await openTransfer();
    await user.type(within(dialog).getByLabelText("Your authenticator code"), "abcde-fghjk");
    await user.click(within(dialog).getByRole("button", { name: "Transfer ownership" }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/farm-select"));
    expect(body).toEqual({ membership_id: 5, current_password: "owner-current-secret", code: "abcde-fghjk" });
  });

  it("keeps the dialog after a wrong code and moves nowhere", async () => {
    let calls = 0;
    server.use(http.post("/api/auth/farms/:farmId/transfer-ownership", () => {
      calls += 1;
      return HttpResponse.json({ detail: CODE_INVALID }, { status: 400 });
    }));
    const { user, dialog } = await openTransfer();
    await user.type(within(dialog).getByLabelText("Your authenticator code"), "000000");
    await user.click(within(dialog).getByRole("button", { name: "Transfer ownership" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(CODE_INVALID);
    expect(calls).toBe(1);
    expect(replace).not.toHaveBeenCalled();
    expect(success).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "Transfer farm ownership" })).toBeInTheDocument();
  });

  it("keeps the button disabled while the code is only spaces", async () => {
    let calls = 0;
    server.use(http.post("/api/auth/farms/:farmId/transfer-ownership", () => {
      calls += 1;
      return HttpResponse.json(TEST_FARMS[0]);
    }));
    const { user, dialog } = await openTransfer();
    await user.type(within(dialog).getByLabelText("Your authenticator code"), "   ");
    const submit = within(dialog).getByRole("button", { name: "Transfer ownership" });
    expect(submit).toBeDisabled();
    await user.click(submit);
    expect(calls).toBe(0);
  });

  it("forgets the typed code when the dialog is cancelled", async () => {
    const { user, dialog } = await openTransfer();
    await user.type(within(dialog).getByLabelText("Your authenticator code"), "123456");
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Transfer farm ownership" })).toBeNull());
    await user.click(screen.getByRole("button", { name: "Transfer ownership" }));
    const reopened = await screen.findByRole("dialog", { name: "Transfer farm ownership" });
    expect(within(reopened).getByLabelText("Your authenticator code")).toHaveValue("");
  });

  it("words the server's wrong-code answer in Telugu", async () => {
    server.use(http.post("/api/auth/farms/:farmId/transfer-ownership", () =>
      HttpResponse.json({ detail: CODE_INVALID }, { status: 400 }),
    ));
    const { user, dialog } = await openTransfer("te");
    const code = within(dialog).getByLabelText(translate("te", "team.transfer.codeLabel"));
    await user.type(code, "000000");
    await user.click(within(dialog).getByRole("button", { name: translate("te", "team.transfer.action") }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(translate("te", "login.totpCodeInvalid"));
    expect(within(dialog).queryByText(CODE_INVALID)).toBeNull();
    expect(replace).not.toHaveBeenCalled();
  });
});
