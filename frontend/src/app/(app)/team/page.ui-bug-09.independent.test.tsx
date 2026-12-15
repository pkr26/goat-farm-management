/**
 * ui-bug-09, independent tests (tester): the Team page's tablet PIN fields at
 * the server's length, and its SMS controls on a server that sends no SMS.
 *
 * What the implementer's tests leave out: the exact boundary on each side
 * (eleven and twelve digits on a production server, five and six on a 6–12
 * server, a leading zero sent as typed, thirteen typed digits held to twelve,
 * a letter among the digits), a development server's 4–12 range and its
 * 4-digit Generate, the web-password mode keeping no PIN line, the server's
 * PIN_LENGTH refusal on Add worker in Telugu, the Reset-PIN dialog on a range
 * server in Telugu, and a delegated manager (not the owner) on a server with
 * SMS off.
 */

import { act, configure, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { useEffect } from "react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate, useLanguage } from "@/lib/i18n";
import { ALL_PERMISSIONS, capabilitiesHandler, server, TEST_USER } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import TeamPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/team",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  configure({ asyncUtilTimeout: 3000 });
  Object.assign(window.HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
});

type Lang = "en" | "te";

const ROLE = {
  id: 10,
  code: null,
  name: "Shed crew",
  description: null,
  permissions: [],
  revision: 1,
  member_count: 1,
};

const MEMBER_SELF = {
  id: 1,
  user_id: TEST_USER.id,
  email: TEST_USER.email,
  name: TEST_USER.name,
  role_id: null,
  role_name: null,
  is_active: true,
  can_reset_password: false,
  reset_password_block_reason: "This account must use self-service password recovery.",
};

const MEMBER_SITA = {
  id: 2,
  user_id: 22,
  email: "sita@example.com",
  name: "Sita",
  role_id: ROLE.id,
  role_name: ROLE.name,
  is_active: true,
  can_reset_password: true,
  reset_password_block_reason: null,
  pin_set: true,
};

const TEAM_PAYLOAD = {
  memberships: [MEMBER_SELF, MEMBER_SITA],
  roles: [ROLE],
  permission_groups: [{ group: "Team", codes: ["team.manage"] }],
  permission_labels: { "team.manage": "Manage team, roles & passwords" },
};

let workerPosts: Record<string, unknown>[];
let pinPosts: Record<string, unknown>[];
let prefsReads: number;

beforeEach(() => {
  vi.clearAllMocks();
  workerPosts = [];
  pinPosts = [];
  prefsReads = 0;
  server.use(
    http.get("/api/team", () => HttpResponse.json(TEAM_PAYLOAD)),
    http.post("/api/team/workers", async ({ request }) => {
      workerPosts.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ ...MEMBER_SITA, id: 9, email: "new@example.com" }, { status: 201 });
    }),
    http.post("/api/team/workers/:membershipId/reset-pin", async ({ request }) => {
      pinPosts.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(MEMBER_SITA);
    }),
    http.get("/api/team/workers/:membershipId/notifications", () => {
      prefsReads += 1;
      return HttpResponse.json(null);
    }),
  );
});

let switchLanguage: ((language: Lang) => void) | null = null;

/** Hands the test the provider's own language switch (the shell's toggle). */
function LanguageProbe() {
  const { setLanguage } = useLanguage();
  useEffect(() => {
    switchLanguage = setLanguage;
  }, [setLanguage]);
  return null;
}

async function renderTeam(language: Lang = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <LanguageProbe />
      <TeamPage />
    </LanguageProvider>,
  );
  expect((await screen.findAllByText(MEMBER_SITA.email)).length).toBeGreaterThan(0);
  await waitFor(() =>
    expect(screen.getByRole("button", { name: translate(language, "team.roles.new") })).toBeEnabled(),
  );
  return user;
}

async function openAddWorkerPin(user: ReturnType<typeof userEvent.setup>, language: Lang = "en") {
  await user.click(screen.getByRole("button", { name: translate(language, "team.workerForm.title") }));
  const dialog = await screen.findByRole("dialog");
  await user.click(within(dialog).getByRole("radio", { name: translate(language, "team.pin.pinMode") }));
  return dialog;
}

async function fillWorker(
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
  email: string,
) {
  await user.type(within(dialog).getByLabelText(/email|ఇమెయిల్/i), email);
  await user.click(within(dialog).getByRole("combobox"));
  await user.click(await screen.findByRole("option", { name: ROLE.name }));
}

function pinField(dialog: HTMLElement, language: Lang = "en"): HTMLInputElement {
  return within(dialog).getByLabelText(translate(language, "team.pin.label")) as HTMLInputElement;
}

describe("Add worker on a production server (exactly 12 digits)", () => {
  beforeEach(() => {
    server.use(capabilitiesHandler({ worker_pin_min_length: 12, worker_pin_max_length: 12 }));
  });

  it("refuses eleven digits and sends twelve exactly as typed, leading zero kept", async () => {
    const user = await renderTeam();
    const dialog = await openAddWorkerPin(user);
    await fillWorker(user, dialog, "new@example.com");
    const pin = pinField(dialog);

    await user.type(pin, "01234567890");
    await user.click(within(dialog).getByRole("button", { name: "Add worker" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "The PIN must be exactly 12 digits",
    );
    expect(pin).toHaveAttribute("aria-invalid", "true");
    expect(workerPosts).toEqual([]);

    await user.type(pin, "1");
    await user.click(within(dialog).getByRole("button", { name: "Add worker" }));
    await waitFor(() => expect(workerPosts).toHaveLength(1));
    expect(workerPosts[0]).toMatchObject({ email: "new@example.com", pin: "012345678901" });
    expect(workerPosts[0]).not.toHaveProperty("password");
  });

  it("holds thirteen typed digits to twelve and refuses a letter among the digits", async () => {
    const user = await renderTeam();
    const dialog = await openAddWorkerPin(user);
    await fillWorker(user, dialog, "new@example.com");
    const pin = pinField(dialog);

    await user.type(pin, "12345678901a");
    await user.click(within(dialog).getByRole("button", { name: "Add worker" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "The PIN must be exactly 12 digits",
    );
    expect(workerPosts).toEqual([]);

    await user.clear(pin);
    await user.type(pin, "1234567890123");
    expect(pin.value).toBe("123456789012");
    await user.click(within(dialog).getByRole("button", { name: "Add worker" }));
    await waitFor(() => expect(workerPosts).toHaveLength(1));
    expect(workerPosts[0]).toMatchObject({ pin: "123456789012" });
  });

  it("keeps no PIN line in web-password mode, and states it again on the way back", async () => {
    const user = await renderTeam();
    const dialog = await openAddWorkerPin(user);
    expect(pinField(dialog)).toHaveAccessibleDescription("The PIN must be exactly 12 digits");

    await user.click(within(dialog).getByRole("radio", { name: "Web password" }));
    expect(within(dialog).getByLabelText("Password (min 12 chars) *")).not.toHaveAttribute(
      "aria-describedby",
    );
    expect(within(dialog).queryByText("The PIN must be exactly 12 digits")).toBeNull();

    await user.click(within(dialog).getByRole("radio", { name: "Tablet PIN" }));
    expect(pinField(dialog)).toHaveAccessibleDescription("The PIN must be exactly 12 digits");

    await user.click(within(dialog).getByRole("radio", { name: "Web password" }));
    const password = within(dialog).getByLabelText("Password (min 12 chars) *");
    expect(password).toHaveAttribute("maxlength", "128");
    // A 12-character web password still goes through as a password.
    await fillWorker(user, dialog, "web@example.com");
    await user.type(password, "long-password1");
    await user.click(within(dialog).getByRole("button", { name: "Add worker" }));
    await waitFor(() => expect(workerPosts).toHaveLength(1));
    expect(workerPosts[0]).toMatchObject({ email: "web@example.com", password: "long-password1" });
    expect(workerPosts[0]).not.toHaveProperty("pin");
  });
});

describe("the PIN line follows a language switch with the dialog open", () => {
  it("restates the length, and refuses in the new language", async () => {
    server.use(capabilitiesHandler({ worker_pin_min_length: 12, worker_pin_max_length: 12 }));
    const user = await renderTeam("en");
    const dialog = await openAddWorkerPin(user);
    await fillWorker(user, dialog, "switch@example.com");
    expect(pinField(dialog)).toHaveAccessibleDescription("The PIN must be exactly 12 digits");

    act(() => switchLanguage?.("te"));
    const pin = pinField(dialog, "te");
    expect(pin).toHaveAccessibleDescription("పిన్ సరిగ్గా 12 అంకెలు ఉండాలి");
    await user.type(pin, "123456");
    await user.click(within(dialog).getByRole("button", { name: translate("te", "team.workerForm.title") }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("పిన్ సరిగ్గా 12 అంకెలు ఉండాలి");
    expect(workerPosts).toEqual([]);
  });
});

describe("Add worker on a 6–12 server", () => {
  beforeEach(() => {
    server.use(capabilitiesHandler({ worker_pin_min_length: 6, worker_pin_max_length: 12 }));
  });

  it("refuses five digits and sends six, leading zero kept", async () => {
    const user = await renderTeam();
    const dialog = await openAddWorkerPin(user);
    await fillWorker(user, dialog, "six@example.com");
    const pin = pinField(dialog);
    expect(pin).toHaveAccessibleDescription("Use 6–12 digits for the PIN");

    await user.type(pin, "01234");
    await user.click(within(dialog).getByRole("button", { name: "Add worker" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Use 6–12 digits for the PIN");
    expect(workerPosts).toEqual([]);

    await user.type(pin, "5");
    await user.click(within(dialog).getByRole("button", { name: "Add worker" }));
    await waitFor(() => expect(workerPosts).toHaveLength(1));
    expect(workerPosts[0]).toMatchObject({ pin: "012345" });
  });

  it("states the range in Telugu before and at a failure", async () => {
    const user = await renderTeam("te");
    const dialog = await openAddWorkerPin(user, "te");
    const pin = pinField(dialog, "te");
    expect(pin).toHaveAccessibleDescription("పిన్ కోసం 6–12 అంకెలు వాడండి");
    expect(
      within(dialog).getByRole("button", { name: translate("te", "team.pin.generate", { n: 6 }) }),
    ).toHaveTextContent("6 అంకెల పిన్ సృష్టించు");

    await fillWorker(user, dialog, "te@example.com");
    await user.type(pin, "123");
    await user.click(within(dialog).getByRole("button", { name: translate("te", "team.workerForm.title") }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("పిన్ కోసం 6–12 అంకెలు వాడండి");
    expect(pin).toHaveAccessibleDescription("పిన్ కోసం 6–12 అంకెలు వాడండి");
    expect(workerPosts).toEqual([]);
  });
});

describe("Add worker on a development server (4–12, the suite's default)", () => {
  it("names 4–12 and generates exactly four digits that it then sends", async () => {
    const user = await renderTeam();
    const dialog = await openAddWorkerPin(user);
    const pin = pinField(dialog);
    expect(pin).toHaveAccessibleDescription("Use 4–12 digits for the PIN");
    expect(pin).toHaveAttribute("maxlength", "12");

    await user.click(within(dialog).getByRole("button", { name: "Generate a 4-digit PIN" }));
    expect(pin.value).toMatch(/^\d{4}$/);
    const generated = pin.value;
    await fillWorker(user, dialog, "dev@example.com");
    await user.click(within(dialog).getByRole("button", { name: "Add worker" }));
    await waitFor(() => expect(workerPosts).toHaveLength(1));
    expect(workerPosts[0]).toMatchObject({ pin: generated });
  });
});

describe("the server's PIN_LENGTH refusal on Add worker", () => {
  it.each(["en", "te"] as const)(
    "names the length the server takes, never its English detail (%s)",
    async (language) => {
      server.use(
        http.post("/api/team/workers", () =>
          HttpResponse.json(
            {
              detail: "A worker PIN must be at least 12 digits on this deployment",
              reason: "PIN_LENGTH",
              params: { min: 12, max: 12 },
            },
            { status: 400 },
          ),
        ),
      );
      const user = await renderTeam(language);
      const dialog = await openAddWorkerPin(user, language);
      await fillWorker(user, dialog, "late@example.com");
      await user.type(pinField(dialog, language), "84619372");
      await user.click(
        within(dialog).getByRole("button", { name: translate(language, "team.workerForm.title") }),
      );
      const sentence = translate(language, "team.pin.validationExact", { n: 12 });
      expect(await within(dialog).findByRole("alert")).toHaveTextContent(sentence);
      expect(within(dialog).queryByText(/on this deployment/)).toBeNull();
      // The dialog stays open with the PIN kept, so the owner can correct it.
      expect(pinField(dialog, language).value).toBe("84619372");
    },
  );
});

describe("Reset tablet PIN on a 6–12 server", () => {
  it.each(["en", "te"] as const)(
    "refuses five digits and saves six, with the range stated in the field's language (%s)",
    async (language) => {
      server.use(capabilitiesHandler({ worker_pin_min_length: 6, worker_pin_max_length: 12 }));
      const user = await renderTeam(language);
      const table = document.querySelector('[class~="md:block"] table') as HTMLElement;
      const row = within(table).getByText(MEMBER_SITA.email).closest("tr") as HTMLElement;
      await user.click(within(row).getByRole("button", { name: translate(language, "team.pin.reset") }));
      const dialog = await screen.findByRole("dialog", {
        name: translate(language, "team.pin.title", { name: MEMBER_SITA.name }),
      });
      const pin = pinField(dialog, language);
      const range = translate(language, "team.pin.validation", { min: 6, max: 12 });
      expect(pin).toHaveAccessibleDescription(range);
      expect(pin).toHaveAttribute("maxlength", "12");

      await user.type(pin, "98765");
      await user.click(within(dialog).getByRole("button", { name: translate(language, "team.pin.save") }));
      expect(await within(dialog).findByRole("alert")).toHaveTextContent(range);
      expect(pinPosts).toEqual([]);

      await user.type(pin, "4");
      await user.click(within(dialog).getByRole("button", { name: translate(language, "team.pin.save") }));
      await waitFor(() => expect(pinPosts).toEqual([{ pin: "987654" }]));
    },
  );
});

describe("SMS alerts switched off, seen by a delegated manager", () => {
  it.each(["en", "te"] as const)(
    "shows the one line and no SMS control in either layout (%s)",
    async (language) => {
      server.use(capabilitiesHandler({ sms: false, screening: false }, ALL_PERMISSIONS, false));
      await renderTeam(language);

      expect(screen.getByTestId("team-sms-not-available")).toHaveTextContent(
        translate(language, "team.sms.notAvailable"),
      );
      expect(screen.getAllByTestId("team-sms-not-available")).toHaveLength(1);
      expect(
        screen.queryAllByRole("button", { name: translate(language, "team.notifications.action") }),
      ).toHaveLength(0);
      // The worker rows themselves stay (renderTeam found Sita in them).
      expect(screen.getAllByText(MEMBER_SITA.email).length).toBeGreaterThan(0);
      expect(prefsReads).toBe(0);
    },
  );

  it("offers the same manager every alert class once the server sends SMS and screens photos", async () => {
    server.use(capabilitiesHandler({ sms: true, screening: true }, ALL_PERMISSIONS, false));
    const user = await renderTeam();
    expect(screen.queryByTestId("team-sms-not-available")).toBeNull();
    const table = document.querySelector('[class~="md:block"] table') as HTMLElement;
    const row = within(table).getByText(MEMBER_SITA.email).closest("tr") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Notifications" }));
    const dialog = await screen.findByRole("dialog");
    for (const label of ["Daily digest", "Screening flags", "Kidding watch"]) {
      expect(within(dialog).getByText(label)).toBeInTheDocument();
    }
    expect(within(dialog).getAllByRole("checkbox")).toHaveLength(7);
  });
});

// --- round 2 ------------------------------------------------------------------
//
// What round 1 left out: an older server whose permissions answer carries no
// capabilities at all (the app must read it as "SMS off, PIN exactly 12", the
// length every deployment accepts, never as the 4–12 it used to assume), and
// the "Set tablet PIN" path for a web-password worker, which opens the same
// dialog from a different button.

const MEMBER_RAJU = {
  id: 3,
  user_id: 23,
  email: "raju@example.com",
  name: "Raju",
  role_id: ROLE.id,
  role_name: ROLE.name,
  is_active: true,
  can_reset_password: true,
  reset_password_block_reason: null,
  pin_set: false,
};

describe("an older server's answer without capabilities", () => {
  beforeEach(() => {
    server.use(
      http.get("/api/auth/permissions", () =>
        HttpResponse.json({ is_owner: true, permissions: ALL_PERMISSIONS }),
      ),
    );
  });

  it("is read as no SMS and a PIN of exactly 12 digits", async () => {
    const user = await renderTeam();
    expect(screen.getByTestId("team-sms-not-available")).toHaveTextContent(
      "SMS alerts are not switched on for this server.",
    );
    expect(screen.queryAllByRole("button", { name: "Notifications" })).toHaveLength(0);

    const dialog = await openAddWorkerPin(user);
    const pin = pinField(dialog);
    expect(pin).toHaveAccessibleDescription("The PIN must be exactly 12 digits");
    expect(pin).toHaveAttribute("maxlength", "12");
    await fillWorker(user, dialog, "old-server@example.com");
    await user.type(pin, "123456");
    await user.click(within(dialog).getByRole("button", { name: "Add worker" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "The PIN must be exactly 12 digits",
    );
    expect(workerPosts).toEqual([]);

    await user.click(within(dialog).getByRole("button", { name: "Generate a 12-digit PIN" }));
    expect(pin.value).toMatch(/^\d{12}$/);
    const generated = pin.value;
    await user.click(within(dialog).getByRole("button", { name: "Add worker" }));
    await waitFor(() => expect(workerPosts).toHaveLength(1));
    expect(workerPosts[0]).toMatchObject({ pin: generated, email: "old-server@example.com" });
  });
});

describe("Set tablet PIN for a web-password worker", () => {
  it.each(["en", "te"] as const)(
    "states the production length, generates it and saves it (%s)",
    async (language) => {
      server.use(
        capabilitiesHandler({ worker_pin_min_length: 12, worker_pin_max_length: 12 }),
        http.get("/api/team", () =>
          HttpResponse.json({ ...TEAM_PAYLOAD, memberships: [...TEAM_PAYLOAD.memberships, MEMBER_RAJU] }),
        ),
      );
      const user = await renderTeam(language);
      const table = document.querySelector('[class~="md:block"] table') as HTMLElement;
      const row = within(table).getByText(MEMBER_RAJU.email).closest("tr") as HTMLElement;
      // A worker without a PIN is offered "Set", not "Reset".
      expect(
        within(row).queryByRole("button", { name: translate(language, "team.pin.reset") }),
      ).toBeNull();
      await user.click(within(row).getByRole("button", { name: translate(language, "team.pin.set") }));
      const dialog = await screen.findByRole("dialog", {
        name: translate(language, "team.pin.title", { name: MEMBER_RAJU.name }),
      });
      const pin = pinField(dialog, language);
      const exact = translate(language, "team.pin.validationExact", { n: 12 });
      expect(pin).toHaveAccessibleDescription(exact);

      await user.type(pin, "12345678901");
      await user.click(within(dialog).getByRole("button", { name: translate(language, "team.pin.save") }));
      expect(await within(dialog).findByRole("alert")).toHaveTextContent(exact);
      expect(pinPosts).toEqual([]);

      await user.click(
        within(dialog).getByRole("button", { name: translate(language, "team.pin.generate", { n: 12 }) }),
      );
      const generated = pin.value;
      expect(generated).toMatch(/^\d{12}$/);
      await user.click(within(dialog).getByRole("button", { name: translate(language, "team.pin.save") }));
      await waitFor(() => expect(pinPosts).toEqual([{ pin: generated }]));
    },
  );
});
