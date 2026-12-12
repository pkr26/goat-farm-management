/**
 * security-02, independent tests of the Team page's tablets card.
 *
 * Written by an independent tester, aimed at what the implementer's tests
 * leave out: a revoke the server refuses never makes the tablet vanish from
 * the list, a refused list read (a tablet PIN session holding team.manage
 * gets 403) is an error with Retry rather than "no tablet set up yet", and
 * the server's naive UTC times show in the farm's own time zone.
 *
 * Round 2: with two tablets listed, a revoke reaches exactly the one tapped
 * (en and te), an unnamed tablet reads "Tablet {id}" and this device is
 * marked.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { toast } from "@/lib/toast";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { TabletsCard } from "./tablets-card";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/team",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Object.assign(window.HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
});

type Tablet = {
  id: number;
  farm_id: number;
  label: string | null;
  created_at: string;
  created_by_name: string | null;
  last_seen_at: string | null;
  this_device: boolean;
};

const SHED: Tablet = {
  id: 7,
  farm_id: 1,
  label: "Shed tablet",
  // Naive UTC, as the server sends it: 05:30 UTC is 11:00 in Nizamabad.
  created_at: "2026-12-01T05:30:00",
  created_by_name: "Test Owner",
  last_seen_at: "2026-12-10T02:00:00",
  this_device: false,
};

let tablets: Tablet[];
let deletes: string[];

beforeEach(() => {
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  tablets = [SHED];
  deletes = [];
  server.use(http.get("/api/team/tablets", () => HttpResponse.json({ items: tablets })));
});

function renderCard(language: "en" | "te" = "en") {
  localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  return renderWithProviders(
    <LanguageProvider>
      <TabletsCard />
    </LanguageProvider>,
  );
}

describe("the tablets card, beyond the implementer's cases (security-02)", () => {
  it("a revoke the server refuses keeps the tablet listed and the confirm open, and a retry then revokes it", async () => {
    let refuse = true;
    server.use(
      http.delete("/api/team/tablets/:id", ({ params }) => {
        deletes.push(String(params.id));
        if (refuse) {
          return HttpResponse.json({ detail: "Service unavailable" }, { status: 503 });
        }
        tablets = [];
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const user = userEvent.setup();
    renderCard("en");
    const row = await screen.findByTestId("team-tablet-7");
    await user.click(within(row).getByRole("button", { name: "Revoke" }));
    const dialog = await screen.findByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: translate("en", "team.tablets.revokeConfirm") });
    await user.click(confirm);

    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    expect(String(vi.mocked(toast.error).mock.calls[0]?.[0] ?? "")).not.toBe("");
    expect(toast.success).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByTestId("team-tablet-7")).toBeInTheDocument();
    await waitFor(() => expect(confirm).toBeEnabled());

    refuse = false;
    await user.click(confirm);
    await waitFor(() => expect(screen.queryByTestId("team-tablet-7")).not.toBeInTheDocument());
    expect(deletes).toEqual(["7", "7"]);
    expect(toast.success).toHaveBeenCalledWith(translate("en", "team.tablets.revoked"));
    expect(await screen.findByText(translate("en", "team.tablets.empty"))).toBeInTheDocument();
  });

  it.each(["en", "te"] as const)(
    "a refused list read (a PIN session) is an error with Retry, never 'no tablet set up yet' (%s)",
    async (language) => {
      server.use(
        http.get("/api/team/tablets", () =>
          HttpResponse.json(
            { detail: "Shared tablets are set up and revoked from a password sign-in, not a tablet PIN session." },
            { status: 403 },
          ),
        ),
      );
      renderCard(language);
      const card = await screen.findByTestId("team-tablets");
      const alert = await within(card).findByRole("alert");
      expect(alert).toHaveTextContent(translate(language, "team.tablets.loadFailed"));
      expect(within(alert).getByRole("button", { name: translate(language, "common.retry") })).toBeInTheDocument();
      expect(within(card).queryByText(translate(language, "team.tablets.empty"))).not.toBeInTheDocument();
      expect(within(card).queryByTestId("team-tablet-7")).not.toBeInTheDocument();
    },
  );

  it("shows when each tablet was set up and last used in the farm's own time zone", async () => {
    renderCard("en");
    const row = await screen.findByTestId("team-tablet-7");
    expect(row).toHaveTextContent("Set up by Test Owner on 1 Dec 2026, 11:00 am");
    expect(row).toHaveTextContent("Last used 10 Dec 2026, 7:30 am");
  });
});

describe("round 2: which tablet a revoke reaches, in both languages", () => {
  const OFFICE: Tablet = {
    id: 8,
    farm_id: 1,
    label: null,
    created_at: "2026-12-02T05:30:00",
    created_by_name: "Test Owner",
    last_seen_at: null,
    this_device: true,
  };

  it.each(["en", "te"] as const)(
    "revoking the second tablet revokes exactly that one and leaves the first listed (%s)",
    async (language) => {
      tablets = [OFFICE, SHED];
      server.use(
        http.delete("/api/team/tablets/:id", ({ params }) => {
          deletes.push(String(params.id));
          tablets = tablets.filter((tablet) => String(tablet.id) !== String(params.id));
          return new HttpResponse(null, { status: 204 });
        }),
      );
      const user = userEvent.setup();
      renderCard(language);

      // The unnamed tablet reads as "Tablet 8" and is marked as this device.
      const office = await screen.findByTestId("team-tablet-8");
      expect(office).toHaveTextContent(translate(language, "team.tablets.name", { id: 8 }));
      expect(office).toHaveTextContent(translate(language, "team.tablets.thisDevice"));
      expect(office).toHaveTextContent(translate(language, "team.tablets.notUsedYet"));
      const shed = screen.getByTestId("team-tablet-7");
      expect(shed).not.toHaveTextContent(translate(language, "team.tablets.thisDevice"));

      await user.click(
        within(shed).getByRole("button", { name: translate(language, "team.tablets.revoke") }),
      );
      const dialog = await screen.findByRole("dialog");
      expect(dialog).toHaveTextContent(translate(language, "team.tablets.revokeTitle"));
      expect(dialog).toHaveTextContent(translate(language, "team.tablets.revokeBody"));
      await user.click(
        within(dialog).getByRole("button", { name: translate(language, "team.tablets.revokeConfirm") }),
      );

      await waitFor(() => expect(screen.queryByTestId("team-tablet-7")).not.toBeInTheDocument());
      expect(deletes).toEqual(["7"]);
      expect(screen.getByTestId("team-tablet-8")).toBeInTheDocument();
      expect(toast.success).toHaveBeenCalledWith(translate(language, "team.tablets.revoked"));
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    },
  );
});
