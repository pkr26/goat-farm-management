import { randomUUID } from "node:crypto";

import { expect, test, type APIRequestContext } from "@playwright/test";

import { daysAgo, e2eCredentials, expectServiceWorkerForServedBuild, monthsAgo } from "./helpers";

/**
 * Worker tablet journey on a Pixel 7 (ITEM 2 Phase 2, 2026-09-21 playbook):
 * provision a PIN worker over the API → pin the tablet → tap-name + PIN
 * sign-in → own duties only → complete a duty OFFLINE → reconnect → review
 * and confirm the draft → the write lands exactly once and is ATTRIBUTED to
 * the worker.
 *
 * Runs in the Mobile Chrome project (device emulation) — the desktop project
 * testIgnores this file.
 */

const PIN = "432198";

let cachedFarmId: number | null = null;

type ApiInit = {
  method?: string;
  data?: unknown;
  headers?: Record<string, string>;
};

async function ownerApi(request: APIRequestContext, path: string, init: ApiInit = {}) {
  const credentials = e2eCredentials();
  const login = await request.post("http://localhost:8000/api/auth/login", {
    data: { email: credentials.email, password: credentials.password },
  });
  expect(login.ok()).toBeTruthy();
  const { access_token: token } = (await login.json()) as { access_token: string };
  if (cachedFarmId === null) {
    const farms = await request.get("http://localhost:8000/api/auth/farms", {
      headers: { Authorization: `Bearer ${token}` },
    });
    expect(farms.ok()).toBeTruthy();
    const list = (await farms.json()) as { id: number }[];
    expect(list.length).toBeGreaterThan(0);
    cachedFarmId = list[0].id;
  }
  const response = await request.fetch(`http://localhost:8000${path}`, {
    ...init,
    headers: {
      ...(init.headers as Record<string, string> | undefined),
      Authorization: `Bearer ${token}`,
      "X-Farm-Id": String(cachedFarmId),
      ...(init.method ? { "Idempotency-Key": randomUUID() } : {}),
    },
  });
  return response;
}

test.describe("worker tablet", () => {
  test("PIN login, offline completion, sync with attribution", async ({
    browserName,
    page,
    request,
  }) => {
    test.setTimeout(120_000);
    const suffix = Date.now().toString(36);
    // The farm id resolves on first ownerApi call; the tablet pin uses it.
    const farmProbe = await ownerApi(request, "/api/auth/farms");
    const farmId = ((await farmProbe.json()) as unknown as { id: number }[])[0].id;

    // --- Provision over the API: role, PIN worker, personal duty. ---------
    const role = await ownerApi(request, "/api/team/roles", {
      method: "POST",
      data: {
        name: `Tablet ${suffix}`,
        permissions: ["dashboard.view", "tasks.view", "tasks.complete"],
      },
    });
    expect(role.status(), await role.text()).toBe(201);
    const roleId = ((await role.json()) as { id: number }).id;

    // PIN-only worker: the API accepts exactly one credential per worker
    // (a password would ride the must-change fence and never reach the
    // tablet door).
    const worker = await ownerApi(request, "/api/team/workers", {
      method: "POST",
      data: {
        name: `Tab Worker ${suffix}`,
        email: `tab-${suffix}@goatfarm.test`,
        role_id: roleId,
        pin: PIN,
      },
    });
    expect(worker.status(), await worker.text()).toBe(201);
    const { id: membershipId } = (await worker.json()) as { id: number };

    // A SECOND worker's personal duty must stay invisible on this tablet
    // (own duties only — the negative half of the scoping assertion).
    const coworker = await ownerApi(request, "/api/team/workers", {
      method: "POST",
      data: {
        name: `Tab Peer ${suffix}`,
        email: `peer-${suffix}@goatfarm.test`,
        password: "tablet-pass-1234",
        role_id: roleId,
      },
    });
    expect(coworker.status(), await coworker.text()).toBe(201);
    const { id: peerMembershipId } = (await coworker.json()) as { id: number };

    const roster = await request.get(
      `http://localhost:8000/api/auth/worker-roster?farm_id=${farmId}`,
    );
    const rosterBody = (await roster.json()) as { items: { membership_id: number }[] };
    expect(rosterBody.items.some((item) => item.membership_id === membershipId)).toBe(true);

    // The duty: due today, personally assigned (needs the worker's user id).
    const teamBody = (await (await ownerApi(request, "/api/team")).json()) as {
      memberships: { id: number; user_id: number }[];
    };
    const me = teamBody.memberships.find((row) => row.id === membershipId);
    if (!me) throw new Error("membership not found");
    const peer = teamBody.memberships.find((row) => row.id === peerMembershipId);
    if (!peer) throw new Error("peer membership not found");
    const today = new Date().toISOString().slice(0, 10);
    const duty = await ownerApi(request, "/api/tasks", {
      method: "POST",
      data: {
        title: `Tablet duty ${suffix}`,
        due_date: today,
        category: "OTHER",
        assigned_user_id: me.user_id,
      },
    });
    expect(duty.status(), await duty.text()).toBe(201);
    const dutyId = ((await duty.json()) as { id: number }).id;

    // A personal duty of the PEER worker that must never render on this
    // board (the negative half of the own-duties-only assertion).
    const peerDuty = await ownerApi(request, "/api/tasks", {
      method: "POST",
      data: {
        title: `Peer duty ${suffix}`,
        due_date: today,
        category: "OTHER",
        assigned_user_id: peer.user_id,
      },
    });
    expect(peerDuty.status(), await peerDuty.text()).toBe(201);

    // --- Pin the tablet and sign in by PIN. -------------------------------
    await page.addInitScript((farm) => {
      window.localStorage.setItem("herdly.tabletFarm", String(farm));
    }, farmId);
    await page.goto("/worker/login");
    await page.getByRole("button", { name: new RegExp(`Tab Worker ${suffix}`) }).click();
    // Language-stable hooks: the surface is Telugu-first, so aria-labels
    // localize but the testids do not.
    for (const digit of PIN) {
      await page.getByTestId(`pin-key-${digit}`).click();
    }
    await page.getByTestId("pin-sign-in").click();
    await expect(page).toHaveURL(/\/worker$/, { timeout: 20_000 });

    // Own duties only: this worker sees exactly their personal duties —
    // never the peer's (the board is task_scope'd to the signed-in worker).
    await expect(page.getByText(`Tablet duty ${suffix}`)).toBeVisible({ timeout: 20_000 });
    await expect(page.getByText(`Peer duty ${suffix}`)).toHaveCount(0);
    const dutyCount = await page.getByTestId(/^worker-duty-\d+$/).count();
    expect(dutyCount).toBeGreaterThanOrEqual(1);

    // Offline capability is ready only when shell assets and the authorized
    // current-shift snapshot have committed. The next page was never visited.
    await page.evaluate(() => navigator.serviceWorker.ready);
    await expect.poll(() => page.evaluate(() => navigator.serviceWorker.controller !== null)).toBe(true);
    // duties-12 release check on the tablet devices: the worker is this build's URL.
    await expectServiceWorkerForServedBuild(page);
    await expect.poll(() => page.evaluate(() => sessionStorage.getItem("herdly:offline-shift:v1") !== null)).toBe(true);

    // --- Complete OFFLINE: save an untrusted, non-replayable draft. -------
    const context = page.context();
    const webkitOfflineFallback = browserName === "webkit";
    if (webkitOfflineFallback) {
      // Playwright WebKit cannot navigate any page after context.setOffline:
      // it fails in the automation transport before the service worker can
      // return its cached response. Prove that the cold shell is cached, then
      // reproduce the platform offline signal inside the controlled page.
      await expect.poll(() => page.evaluate(async () => Boolean(await caches.match("/worker/offline")))).toBe(true);
      await page.addInitScript(() => {
        Object.defineProperty(Navigator.prototype, "onLine", {
          configurable: true,
          get: () => sessionStorage.getItem("herdly:e2e-offline") !== "1",
        });
      });
      await page.evaluate(() => sessionStorage.setItem("herdly:e2e-offline", "1"));
      await page.goto("/worker/offline");
    } else {
      await context.setOffline(true);
      await page.goto("/worker/offline");
    }
    await expect(page.getByTestId(`offline-complete-${dutyId}`)).toBeVisible({ timeout: 15_000 });
    await page.getByTestId(`offline-complete-${dutyId}`).click();
    await expect(page.getByTestId(`offline-duty-${dutyId}`).getByRole("status")).toBeVisible();
    await page.reload();
    await expect(page.getByTestId(`offline-duty-${dutyId}`).getByRole("status")).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId(`offline-complete-${dutyId}`)).toHaveCount(0);

    // --- Reconnect: do not replay until the original worker confirms. -----
    if (webkitOfflineFallback) {
      await page.evaluate(() => {
        sessionStorage.removeItem("herdly:e2e-offline");
        window.dispatchEvent(new Event("online"));
      });
    } else await context.setOffline(false);
    await page.goto("/worker");
    const confirmDraft = page.locator('[data-testid^="worker-confirm-offline-"]');
    // duties-10: the saved-duties panel opens by itself while a saved duty
    // needs review (this draft), so the worker finds Confirm without a tap; a
    // tap on the panel's title would close it.
    await expect(page.getByTestId("worker-receipts-panel")).toHaveAttribute("open", "", { timeout: 20_000 });
    await expect(confirmDraft).toBeVisible({ timeout: 20_000 });
    // duties-11: before the worker confirms it, the draft names its duty (the
    // title the offline page showed), says it is a Done, and is marked as
    // recorded without sign-in (language-independent hooks).
    const draftRow = page.locator("li", { has: confirmDraft });
    await expect(draftRow).toContainText(`Tablet duty ${suffix}`);
    await expect(draftRow).toHaveAttribute("data-kind", "complete");
    await expect(draftRow.locator('[data-testid^="worker-receipt-offline-"]')).toBeVisible();
    // duties-09: until the worker confirms the draft, the duty's card says it
    // needs checking and its Done is locked, so a second tap cannot save a
    // second action next to the draft.
    await expect(page.getByTestId(`worker-duty-${dutyId}`)).toHaveAttribute(
      "data-outbox-state", "review", { timeout: 20_000 },
    );
    await expect(page.getByTestId(`complete-${dutyId}`)).toBeDisabled();

    // Reauthentication alone is not consent to attribute the physical
    // tablet user's offline action to this worker.
    const beforeConfirmation = await ownerApi(request, `/api/tasks/${dutyId}`);
    expect(beforeConfirmation.ok()).toBeTruthy();
    expect(((await beforeConfirmation.json()) as { status: string }).status).not.toBe("DONE");

    await confirmDraft.click();
    await expect(confirmDraft).toHaveCount(0, { timeout: 20_000 });
    await expect(page.getByTestId("worker-queue-depth")).toHaveCount(0, { timeout: 30_000 });

    // The duty is DONE and attributed to the worker (exactly once).
    await expect
      .poll(
        async () => {
          const state = await ownerApi(request, `/api/tasks/${dutyId}`);
          if (!state.ok()) return null;
          const body = (await state.json()) as {
            status: string;
            completed_by_id: number | null;
          };
          return `${body.status}|${body.completed_by_id}`;
        },
        { timeout: 30_000 },
      )
      .toBe(`DONE|${me.user_id}`);
    // duties-09: once the outbox has sent it, the board reloads and the duty
    // done offline leaves the board instead of coming back with its Done.
    await expect(page.getByTestId(`worker-duty-${dutyId}`)).toHaveCount(0, { timeout: 30_000 });

    // End shift closes the cached shift and returns to the tablet login.
    await page.getByTestId("end-shift").click();
    await expect(page).toHaveURL(/\/worker\/login$/, { timeout: 20_000 });
    expect(await page.evaluate(() => sessionStorage.getItem("herdly:offline-shift:v1"))).toBeNull();
  });

  test("form-linked duty deep-links to its form and carries returnTo=/worker", async ({
    page,
    request,
  }) => {
    test.setTimeout(180_000);
    const suffix = `f${Date.now().toString(36)}`;
    const farmProbe = await ownerApi(request, "/api/auth/farms");
    const farmId = ((await farmProbe.json()) as unknown as { id: number }[])[0].id;

    // Ultrasound duties are generated (never manually created) and
    // auto-assigned to the farm's seeded VET preset role — whose permission
    // set includes breeding.manage, exactly what permittedTaskActionPath
    // needs to render the deep link. So: vet worker + backdated breeding.
    const teamPage = (await (await ownerApi(request, "/api/team")).json()) as {
      roles: { id: number; code: string | null }[];
    };
    const vetRole = teamPage.roles.find((r) => r.code === "VET");
    if (!vetRole) throw new Error("seeded VET role not found");

    const worker = await ownerApi(request, "/api/team/workers", {
      method: "POST",
      data: {
        name: `Form Worker ${suffix}`,
        email: `form-${suffix}@goatfarm.test`,
        role_id: vetRole.id,
        pin: PIN,
      },
    });
    expect(worker.status(), await worker.text()).toBe(201);

    const breedingDate = daysAgo(40);
    const doeTag = `E2E-WDOE-${suffix}`.toUpperCase();
    const buckTag = `E2E-WBUCK-${suffix}`.toUpperCase();
    const doe = await ownerApi(request, "/api/animals", {
      method: "POST",
      data: {
        tag_number: doeTag,
        sex: "F",
        source: "BORN",
        historical_import_reason: "E2E worker tablet doe fixture",
        current_bucket: "FOUNDATION",
        date_of_birth: monthsAgo(20),
        weight_kg: 24,
        weight_date: breedingDate,
      },
    });
    expect(doe.status(), await doe.text()).toBe(201);
    const doeId = ((await doe.json()) as { id: number }).id;

    const buck = await ownerApi(request, "/api/animals", {
      method: "POST",
      data: {
        tag_number: buckTag,
        sex: "M",
        source: "BORN",
        historical_import_reason: "E2E worker tablet buck fixture",
        current_bucket: "BREEDING",
        date_of_birth: monthsAgo(20),
        weight_kg: 30,
        weight_date: breedingDate,
      },
    });
    expect(buck.status(), await buck.text()).toBe(201);
    const buckId = ((await buck.json()) as { id: number }).id;

    const breeding = await ownerApi(request, "/api/breeding", {
      method: "POST",
      data: {
        doe_id: doeId,
        buck_id: buckId,
        breeding_date: breedingDate,
        method: "NATURAL",
      },
    });
    expect(breeding.status(), await breeding.text()).toBe(201);
    const breedingId = ((await breeding.json()) as { id: number }).id;

    // The generated pregnancy-check duty (due ~8 days ago at a 40-day-old
    // breeding) is VET-role scoped — find its id for the testid assertions.
    // The same breeding also generates an earlier-due HEAT_WATCH duty (not
    // form-linked), so disambiguate by category.
    const board = (await (await ownerApi(request, "/api/tasks")).json()) as {
      overdue: {
        id: number;
        title: string;
        category: string;
        breeding_record_id: number | null;
      }[];
    };
    const dutyRow = board.overdue.find(
      (row) =>
        row.breeding_record_id === breedingId && row.category === "ULTRASOUND",
    );
    if (!dutyRow) throw new Error("generated ultrasound duty not found on the overdue board");
    const dutyId = dutyRow.id;

    await page.addInitScript((farm) => {
      window.localStorage.setItem("herdly.tabletFarm", String(farm));
    }, farmId);
    await page.goto("/worker/login");
    await page.getByRole("button", { name: new RegExp(`Form Worker ${suffix}`) }).click();
    for (const digit of PIN) {
      await page.getByTestId(`pin-key-${digit}`).click();
    }
    await page.getByTestId("pin-sign-in").click();
    await expect(page).toHaveURL(/\/worker$/, { timeout: 20_000 });

    // The linked duty renders its open-form control (language-stable hook).
    const openForm = page.getByTestId(`open-form-${dutyId}`);
    await expect(openForm).toBeVisible({ timeout: 20_000 });
    await openForm.click();

    // The ultrasound shim redirects to /breeding?ultrasound_id=… PRESERVING
    // the query, so returnTo=/worker survives: closing the form returns to
    // the worker board.
    await expect(page).toHaveURL(/returnTo=%2Fworker/, { timeout: 20_000 });
    await expect(page).toHaveURL(new RegExp(`ultrasound_id=${breedingId}`));
  });
});
