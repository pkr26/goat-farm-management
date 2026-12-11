/**
 * security-05 independent verification (be-auth-api-3): the account dialog's
 * answers when turning two-factor on or making new recovery codes hits the
 * hourly mint limit (429, the backend's TOTP_ACTIVATION_LIMITED_DETAIL,
 * Retry-After 3600), and when the account's password work is busy (the
 * retryable 429 a duplicate Confirm now gets).
 *
 * Aimed at what the implementer's tests leave out: the regeneration path, both
 * paths in Telugu, the busy 429 keeping the generic sentence, a double-click
 * on Activate sending one request (the plan's stated risk), and a later
 * activation after the hour message that reveals the codes.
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
    retryAfterSeconds: number | null;
    reason: string | null;
    params: null;

    constructor(status: number, detail: string, ...rest: unknown[]) {
      super(detail);
      this.status = status;
      this.detail = detail;
      this.code = typeof rest[1] === "string" ? rest[1] : null;
      this.retryAfterSeconds = typeof rest[2] === "number" ? rest[2] : null;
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
vi.mock("@/lib/toast", () => ({ toast: { success: mocks.toastSuccess, error: vi.fn() } }));

type Lang = "en" | "te";

/** The backend's 429 detail for the fourth mint within the hour. */
const LIMITED = "Two-factor was switched on or given new recovery codes too often. Try again in an hour.";
/** The busy answer (main.py password_capacity_handler) a duplicate gets. */
const BUSY = "Password service is busy — please retry shortly.";
const CODES = [
  "AAAAA-BBBBB",
  "CCCCC-DDDDD",
  "EEEEE-FFFFF",
  "GGGGG-HHHHH",
  "JJJJJ-KKKKK",
  "MMMMM-NNNNN",
  "PPPPP-QQQQQ",
  "RRRRR-SSSSS",
  "TTTTT-UUUUU",
  "VVVVV-WWWWW",
];

function limited(): ApiError {
  return new ApiError(429, LIMITED, [], "RATE_LIMITED", 3600);
}

function setUser(totp_state: string | null) {
  mocks.user = { id: 1, email: "owner@goatfarm.test", name: "Owner", totp_state };
}

function renderDialog(language: Lang) {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  render(
    <LanguageProvider>
      <AccountDialog name="Owner" email="owner@goatfarm.test" />
    </LanguageProvider>,
  );
}

async function openTotp(user: ReturnType<typeof userEvent.setup>, language: Lang) {
  await user.click(
    screen.getByRole("button", { name: translate(language, "account.triggerAria", { name: "Owner" }) }),
  );
  screen.getByRole("dialog", { name: translate(language, "account.title") });
  return screen.getByRole("region", { name: translate(language, "totp.title") });
}

async function reachActivation(
  user: ReturnType<typeof userEvent.setup>,
  totp: HTMLElement,
  language: Lang,
) {
  await user.click(within(totp).getByRole("button", { name: translate(language, "totp.enable") }));
  await user.type(
    within(totp).getByLabelText(translate(language, "totp.currentPassword")),
    "owner-password-1",
  );
  await user.click(
    within(totp).getByRole("button", { name: translate(language, "totp.startEnrollment") }),
  );
  await user.type(
    await within(totp).findByLabelText(translate(language, "login.totpCodeLabel")),
    "123456",
  );
}

async function reachRegeneration(
  user: ReturnType<typeof userEvent.setup>,
  totp: HTMLElement,
  language: Lang,
) {
  await user.click(
    within(totp).getByRole("button", { name: translate(language, "totp.recoveryRegenerate") }),
  );
  await user.type(
    within(totp).getByLabelText(translate(language, "totp.currentPassword")),
    "owner-password-1",
  );
  await user.type(within(totp).getByLabelText(translate(language, "login.totpCodeLabel")), "123456");
}

function enrollment() {
  return {
    secret: "JBSWY3DPEHPK3PXP",
    otpauth_uri: "otpauth://totp/Herdly:owner@goatfarm.test?secret=JBSWY3DPEHPK3PXP",
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.authSessionEpochValue.mockReturnValue(1);
  setUser(null);
});

afterEach(() => {
  cleanup();
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

describe("security-05: the hourly mint limit", () => {
  it.each(["en", "te"] as const)(
    "regeneration refused for the hour says so in %s, reveals no codes and keeps the form",
    async (language) => {
      setUser("ACTIVE");
      const calls: string[] = [];
      mocks.apiFetch.mockImplementation(async (path: string) => {
        calls.push(path);
        if (path === "/api/auth/totp/recovery/regenerate") throw limited();
        throw new Error(`unexpected ${path}`);
      });
      const user = userEvent.setup();
      renderDialog(language);
      const totp = await openTotp(user, language);
      await reachRegeneration(user, totp, language);
      await user.click(
        within(totp).getByRole("button", { name: translate(language, "totp.regenConfirm") }),
      );

      const alert = await within(totp).findByRole("alert");
      expect(alert).toHaveTextContent(translate(language, "serverErrors.totpActivationLimited"));
      // Never the generic "wait a few minutes", never the server's English.
      expect(alert).not.toHaveTextContent(translate(language, "serverErrors.tooManyAttempts"));
      if (language === "te") {
        expect(translate("te", "serverErrors.totpActivationLimited")).not.toBe(
          translate("en", "serverErrors.totpActivationLimited"),
        );
        expect(alert).not.toHaveTextContent(LIMITED);
      }
      expect(within(totp).queryByText(translate(language, "totp.recoveryTitle"))).toBeNull();
      expect(calls).toEqual(["/api/auth/totp/recovery/regenerate"]);
      // Still on the regeneration form, ready to try again later.
      expect(
        within(totp).getByRole("button", { name: translate(language, "totp.regenConfirm") }),
      ).toBeEnabled();
      expect(within(totp).getByLabelText(translate(language, "login.totpCodeLabel"))).toHaveValue(
        "123456",
      );
    },
  );

  it("activation refused for the hour says so in Telugu, activates nothing, and a later try works", async () => {
    let confirms = 0;
    mocks.apiFetch.mockImplementation(async (path: string) => {
      if (path === "/api/auth/totp/enroll") return enrollment();
      if (path === "/api/auth/totp/confirm") {
        confirms += 1;
        if (confirms === 1) throw limited();
        return { codes: CODES };
      }
      throw new Error(`unexpected ${path}`);
    });
    const user = userEvent.setup();
    renderDialog("te");
    const totp = await openTotp(user, "te");
    await reachActivation(user, totp, "te");
    const activate = within(totp).getByRole("button", { name: translate("te", "totp.activate") });
    await user.click(activate);

    const alert = await within(totp).findByRole("alert");
    expect(alert).toHaveTextContent(translate("te", "serverErrors.totpActivationLimited"));
    expect(alert).toHaveTextContent("ఒక గంట తర్వాత");
    expect(alert).not.toHaveTextContent(translate("te", "login.totpCodeInvalid"));
    expect(mocks.updateUser).not.toHaveBeenCalled();
    expect(mocks.toastSuccess).not.toHaveBeenCalled();
    expect(within(totp).getByText("JBSWY3DPEHPK3PXP")).toBeInTheDocument();

    // The same pending enrollment activates once the hour has passed.
    await user.click(within(totp).getByRole("button", { name: translate("te", "totp.activate") }));
    expect(await within(totp).findByText("AAAAA-BBBBB")).toBeInTheDocument();
    expect(within(totp).queryByRole("alert")).toBeNull();
    await waitFor(() =>
      expect(mocks.updateUser).toHaveBeenCalledWith(expect.objectContaining({ totp_state: "ACTIVE" })),
    );
    expect(confirms).toBe(2);
  });
});

describe("security-05: one mint at a time", () => {
  it("a double-click on Activate sends one confirm", async () => {
    let settle!: (value: { codes: string[] }) => void;
    const pending = new Promise<{ codes: string[] }>((resolve) => {
      settle = resolve;
    });
    const confirmCalls: string[] = [];
    mocks.apiFetch.mockImplementation(async (path: string) => {
      if (path === "/api/auth/totp/enroll") return enrollment();
      if (path === "/api/auth/totp/confirm") {
        confirmCalls.push(path);
        return pending;
      }
      throw new Error(`unexpected ${path}`);
    });
    const user = userEvent.setup();
    renderDialog("en");
    const totp = await openTotp(user, "en");
    await reachActivation(user, totp, "en");
    await user.dblClick(within(totp).getByRole("button", { name: "Activate" }));

    expect(within(totp).getByRole("button", { name: "Activating…" })).toBeDisabled();
    expect(confirmCalls).toHaveLength(1);
    settle({ codes: CODES });
    expect(await within(totp).findByText("VVVVV-WWWWW")).toBeInTheDocument();
    expect(confirmCalls).toHaveLength(1);
  });

  it.each(["en", "te"] as const)(
    "a busy answer keeps the generic retry sentence in %s, not the hour",
    async (language) => {
      mocks.apiFetch.mockImplementation(async (path: string) => {
        if (path === "/api/auth/totp/enroll") return enrollment();
        if (path === "/api/auth/totp/confirm") {
          throw new ApiError(429, BUSY, [], "RATE_LIMITED", 1);
        }
        throw new Error(`unexpected ${path}`);
      });
      const user = userEvent.setup();
      renderDialog(language);
      const totp = await openTotp(user, language);
      await reachActivation(user, totp, language);
      await user.click(
        within(totp).getByRole("button", { name: translate(language, "totp.activate") }),
      );

      const alert = await within(totp).findByRole("alert");
      expect(alert).toHaveTextContent(translate(language, "serverErrors.tooManyAttempts"));
      expect(alert).not.toHaveTextContent(translate(language, "serverErrors.totpActivationLimited"));
      expect(
        within(totp).getByRole("button", { name: translate(language, "totp.activate") }),
      ).toBeEnabled();
    },
  );
});
