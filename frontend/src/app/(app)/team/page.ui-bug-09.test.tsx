/**
 * ui-bug-09: the Team page on a server with SMS or Photo screening off, and
 * tablet PINs at the server's length.
 *
 * Before the fix every worker row offered SMS alerts (phone, six alert
 * classes, a 'verified' box) on a server that never sends SMS, and the
 * Add-worker and PIN dialogs accepted 4–12 digits and generated 12 whatever
 * the server took, so a 6-digit PIN passed the form and was refused on a
 * production server (minimum 12).
 */

import { configure, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { capabilitiesHandler, server, TEST_USER } from "@/test/msw-server";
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

const ROLE_TABLET = {
  id: 10,
  code: null,
  name: "Tablet crew",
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

const MEMBER_RAVI = {
  id: 2,
  user_id: 22,
  email: "ravi@example.com",
  name: "Ravi Kumar",
  role_id: ROLE_TABLET.id,
  role_name: ROLE_TABLET.name,
  is_active: true,
  can_reset_password: true,
  reset_password_block_reason: null,
  pin_set: true,
};

const TEAM_PAYLOAD = {
  memberships: [MEMBER_SELF, MEMBER_RAVI],
  roles: [ROLE_TABLET],
  permission_groups: [{ group: "Team", codes: ["team.manage"] }],
  permission_labels: { "team.manage": "Manage team, roles & passwords" },
};

const SAVED_PREFS = {
  membership_id: MEMBER_RAVI.id,
  phone: "+919876543210",
  daily_digest: true,
  screening_flags: true,
  kidding_watch: false,
  overdue_critical: false,
  feed_reorder: false,
  movement_restriction: false,
  verified: true,
};

type Lang = "en" | "te";

let workerPosts: Record<string, unknown>[];
let pinPosts: Record<string, unknown>[];

beforeEach(() => {
  vi.clearAllMocks();
  workerPosts = [];
  pinPosts = [];
  server.use(
    http.get("/api/team", () => HttpResponse.json(TEAM_PAYLOAD)),
    http.post("/api/team/workers", async ({ request }) => {
      workerPosts.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ ...MEMBER_RAVI, id: 9, email: "new@example.com" }, { status: 201 });
    }),
    http.post("/api/team/workers/:membershipId/reset-pin", async ({ request }) => {
      pinPosts.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(MEMBER_RAVI);
    }),
  );
});

function workerRow(email: string): HTMLElement {
  const table = document.querySelector('[class~="md:block"] table') as HTMLElement;
  const row = within(table).getByText(email).closest("tr");
  expect(row).not.toBeNull();
  return row as HTMLElement;
}

async function renderTeam(language: Lang = "en") {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <TeamPage />
    </LanguageProvider>,
  );
  expect((await screen.findAllByText(MEMBER_RAVI.email)).length).toBeGreaterThan(0);
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: translate(language, "team.roles.new") }),
    ).toBeEnabled(),
  );
  return user;
}

describe("SMS alerts on a server that sends no SMS", () => {
  it.each(["en", "te"] as const)(
    "hides every worker's SMS controls and says so in one line (%s)",
    async (language) => {
      let prefsReads = 0;
      server.use(
        capabilitiesHandler({ sms: false }),
        http.get("/api/team/workers/:membershipId/notifications", () => {
          prefsReads += 1;
          return HttpResponse.json(SAVED_PREFS);
        }),
      );
      await renderTeam(language);

      const notice = screen.getByTestId("team-sms-not-available");
      expect(notice).toHaveTextContent(translate(language, "team.sms.notAvailable"));
      const action = translate(language, "team.notifications.action");
      expect(screen.queryAllByRole("button", { name: action })).toHaveLength(0);
      expect(within(workerRow(MEMBER_RAVI.email)).queryByRole("button", { name: action })).toBeNull();
      expect(screen.queryByLabelText(translate(language, "team.notifications.phoneLabel"))).toBeNull();
      expect(screen.queryByText(translate(language, "team.notifications.verified"))).toBeNull();
      expect(prefsReads).toBe(0);
    },
  );

  it("offers the SMS controls when the server sends SMS", async () => {
    server.use(
      capabilitiesHandler({ sms: true }),
      http.get("/api/team/workers/:membershipId/notifications", () => HttpResponse.json(SAVED_PREFS)),
    );
    const user = await renderTeam();
    expect(screen.queryByTestId("team-sms-not-available")).toBeNull();
    await user.click(within(workerRow(MEMBER_RAVI.email)).getByRole("button", { name: "Notifications" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("Phone number *")).toHaveValue(SAVED_PREFS.phone);
    expect(within(dialog).getByText("Screening flags")).toBeInTheDocument();
  });

  it("leaves out the screening alert class on a server without Photo screening, and keeps its saved value", async () => {
    let putBody: Record<string, unknown> | null = null;
    server.use(
      capabilitiesHandler({ sms: true, screening: false }),
      http.get("/api/team/workers/:membershipId/notifications", () => HttpResponse.json(SAVED_PREFS)),
      http.put("/api/team/workers/:membershipId/notifications", async ({ request }) => {
        putBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(putBody);
      }),
    );
    const user = await renderTeam();
    await user.click(within(workerRow(MEMBER_RAVI.email)).getByRole("button", { name: "Notifications" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByText("Screening flags")).toBeNull();
    expect(within(dialog).getByText("Daily digest")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(putBody).not.toBeNull());
    // Hidden is not cleared: the saved opt-in goes back as it was.
    expect(putBody).toMatchObject({ screening_flags: true, daily_digest: true });
  });
});

async function openAddWorker(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "Add worker" }));
  const dialog = await screen.findByRole("dialog");
  await user.click(within(dialog).getByRole("radio", { name: "Tablet PIN" }));
  return dialog;
}

async function pickRole(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement) {
  await user.click(within(dialog).getByRole("combobox"));
  await user.click(await screen.findByRole("option", { name: ROLE_TABLET.name }));
}

describe("Add worker: the tablet PIN at the server's length", () => {
  it("rejects a 6-digit PIN on a production server (exactly 12) before sending it", async () => {
    server.use(capabilitiesHandler({ worker_pin_min_length: 12, worker_pin_max_length: 12 }));
    const user = await renderTeam();
    const dialog = await openAddWorker(user);
    const pin = within(dialog).getByLabelText("Worker PIN");
    // Stated before any failure (WCAG 2.2 SC 3.3.2).
    expect(pin).toHaveAccessibleDescription("The PIN must be exactly 12 digits");
    expect(pin).toHaveAttribute("maxlength", "12");

    await user.type(within(dialog).getByLabelText(/email/i), "new@example.com");
    await user.type(pin, "123456");
    await pickRole(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Add worker" }));

    // And at the failure, by the error that replaces it (SC 3.3.3).
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "The PIN must be exactly 12 digits",
    );
    expect(pin).toHaveAccessibleDescription("The PIN must be exactly 12 digits");
    expect(workerPosts).toEqual([]);
  });

  it("generates exactly 12 digits on a production server and sends them", async () => {
    server.use(capabilitiesHandler({ worker_pin_min_length: 12, worker_pin_max_length: 12 }));
    const user = await renderTeam();
    const dialog = await openAddWorker(user);
    await user.click(within(dialog).getByRole("button", { name: "Generate a 12-digit PIN" }));
    const generated = (within(dialog).getByLabelText("Worker PIN") as HTMLInputElement).value;
    expect(generated).toMatch(/^\d{12}$/);

    await user.type(within(dialog).getByLabelText(/email/i), "new@example.com");
    await pickRole(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Add worker" }));
    await waitFor(() => expect(workerPosts).toHaveLength(1));
    expect(workerPosts[0]).toMatchObject({ email: "new@example.com", pin: generated });
  });

  it("names a range server's lengths and generates its minimum", async () => {
    server.use(capabilitiesHandler({ worker_pin_min_length: 6, worker_pin_max_length: 12 }));
    const user = await renderTeam();
    const dialog = await openAddWorker(user);
    const pin = within(dialog).getByLabelText("Worker PIN") as HTMLInputElement;
    expect(pin).toHaveAccessibleDescription("Use 6–12 digits for the PIN");

    await user.type(within(dialog).getByLabelText(/email/i), "new@example.com");
    await user.type(pin, "12345");
    await pickRole(user, dialog);
    await user.click(within(dialog).getByRole("button", { name: "Add worker" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Use 6–12 digits for the PIN");
    // 13 digits pasted past the 12-character cap are refused too.
    fireEvent.change(pin, { target: { value: "1234567890123" } });
    await user.click(within(dialog).getByRole("button", { name: "Add worker" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Use 6–12 digits for the PIN");
    expect(workerPosts).toEqual([]);

    await user.click(within(dialog).getByRole("button", { name: "Generate a 6-digit PIN" }));
    const generated = pin.value;
    expect(generated).toMatch(/^\d{6}$/);
    await user.click(within(dialog).getByRole("button", { name: "Add worker" }));
    await waitFor(() => expect(workerPosts).toHaveLength(1));
    expect(workerPosts[0]).toMatchObject({ pin: generated });
  });

  it("says the length in Telugu", async () => {
    server.use(capabilitiesHandler({ worker_pin_min_length: 12, worker_pin_max_length: 12 }));
    const user = await renderTeam("te");
    await user.click(screen.getByRole("button", { name: translate("te", "team.workerForm.title") }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("radio", { name: translate("te", "team.pin.pinMode") }));
    const pin = within(dialog).getByLabelText(translate("te", "team.pin.label"));
    expect(pin).toHaveAccessibleDescription("పిన్ సరిగ్గా 12 అంకెలు ఉండాలి");
    expect(
      within(dialog).getByRole("button", { name: translate("te", "team.pin.generate", { n: 12 }) }),
    ).toBeInTheDocument();
  });
});

describe("Reset tablet PIN at the server's length", () => {
  async function openPinDialog(user: ReturnType<typeof userEvent.setup>) {
    await user.click(
      within(workerRow(MEMBER_RAVI.email)).getByRole("button", { name: "Reset tablet PIN" }),
    );
    return screen.findByRole("dialog", { name: `Tablet PIN for ${MEMBER_RAVI.name}` });
  }

  it("rejects a 6-digit PIN on a production server and generates 12 digits", async () => {
    server.use(capabilitiesHandler({ worker_pin_min_length: 12, worker_pin_max_length: 12 }));
    const user = await renderTeam();
    const dialog = await openPinDialog(user);
    const pin = within(dialog).getByLabelText("Worker PIN") as HTMLInputElement;
    expect(pin).toHaveAttribute("maxlength", "12");
    expect(pin).toHaveAccessibleDescription("The PIN must be exactly 12 digits");

    await user.type(pin, "123456");
    await user.click(within(dialog).getByRole("button", { name: "Save PIN" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "The PIN must be exactly 12 digits",
    );
    expect(pinPosts).toEqual([]);

    await user.click(within(dialog).getByRole("button", { name: "Generate a 12-digit PIN" }));
    const generated = pin.value;
    expect(generated).toMatch(/^\d{12}$/);
    await user.click(within(dialog).getByRole("button", { name: "Save PIN" }));
    await waitFor(() => expect(pinPosts).toEqual([{ pin: generated }]));
  });

  it.each(["en", "te"] as const)(
    "answers the server's PIN_LENGTH refusal with the length it takes (%s)",
    async (language) => {
      // A server whose floor rose after this page loaded its capabilities.
      server.use(
        http.post("/api/team/workers/:membershipId/reset-pin", () =>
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
      await user.click(
        within(workerRow(MEMBER_RAVI.email)).getByRole("button", {
          name: translate(language, "team.pin.reset"),
        }),
      );
      const dialog = await screen.findByRole("dialog", {
        name: translate(language, "team.pin.title", { name: MEMBER_RAVI.name }),
      });
      await user.type(within(dialog).getByLabelText(translate(language, "team.pin.label")), "84619372");
      await user.click(within(dialog).getByRole("button", { name: translate(language, "team.pin.save") }));
      const sentence = translate(language, "team.pin.validationExact", { n: 12 });
      expect(await within(dialog).findByRole("alert")).toHaveTextContent(sentence);
      expect(within(dialog).queryByText(/on this deployment/)).toBeNull();
      await waitFor(() => expect(toast.error).toHaveBeenCalledWith(sentence));
    },
  );
});
