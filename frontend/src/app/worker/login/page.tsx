"use client";

/**
 * Worker tablet sign-in: tap your name, enter your PIN.
 *
 * The farm is pinned once by a manager through the setup flow below (the
 * roster endpoint is unauthenticated, so the PIN pad works before any session
 * exists). Success runs the normal signIn() so the whole app's session
 * machinery is shared.
 *
 * security-02: setup also enrols the tablet (POST /api/team/tablets), whose
 * httpOnly device cookie gives this tablet a roster budget nobody elsewhere
 * can spend. The last good name list is saved on the tablet and shown when
 * the roster is throttled or out of reach, each failure with its own words
 * (UI-047). Only the owner or a team manager of the tablet's farm can move
 * it to another farm: the link at the bottom of the names opens the same
 * manager sign-in, and the server revokes this tablet's device before the
 * tablet forgets its farm (UI-046).
 */

import { ClipboardList, Clock, Delete, Fingerprint, Lock, LogOut, WifiOff } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "@/lib/toast";

import type {
  LoginOut,
  TabletDeviceListOut,
  TabletDeviceOut,
  TokenOut,
} from "@/api/generated/models";
import { useWorkerRosterApiAuthWorkerRosterGet } from "@/api/generated/endpoints";
import { EmptyState } from "@/components/empty-state";
import { ErrorState } from "@/components/error-state";
import { Button } from "@/components/ui/button";
import { useTabletFarmsRetry, WorkerFarmsUnavailable } from "@/components/worker-farms-unavailable";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  apiFetch,
  ApiError,
  authSessionEpochValue,
  revokeTabletSetupSession,
  settlePendingRevocation,
} from "@/lib/api-client";
import { failedSessionEstablishmentEpoch, useAuth, type FarmEntry } from "@/lib/auth-context";
import { useT } from "@/lib/i18n";
import { useCapabilities } from "@/lib/use-capabilities";
import { safeStorage } from "@/lib/safe-storage";
import { readOfflineShift } from "@/lib/worker-offline-shift";
import { mapServerError } from "@/lib/server-error-phrases";
import { rosterReadFailure, sameRosterFailure, type RosterFailure } from "@/lib/roster-failure";
import { clearSavedRoster, readSavedRosterPage, saveRosterPage } from "@/lib/tablet-roster-cache";
import { TABLET_FARM_STORAGE_KEY, readTabletFarmId, writeTabletFarmId } from "@/lib/tablet-farm";

type RosterEntry = { membership_id: number; display_name: string };

type SetupStep = "credentials" | "code" | "choose-farm";

/** pin: the setup of an unpinned tablet. unpin: the roster's manager link
 * (UI-046), which must release this tablet's farm on the server before the
 * farm choice. */
type SetupPurpose = "pin" | "unpin";

/** The tablet leaves its farm: forget the farm and the names saved for it. */
function forgetTabletFarm(): void {
  try {
    safeStorage("local")?.removeItem(TABLET_FARM_STORAGE_KEY);
  } catch {
    /* nothing persisted */
  }
  clearSavedRoster();
}



export default function WorkerLoginPage() {
  const t = useT();
  const router = useRouter();
  const { signIn, signOut, user, farmId, farms, farmsError, selectFarm, getFarms, getFarmsError } = useAuth();
  // security-11: the setup's farm choice reads the farm list again with this.
  const farmsRetry = useTabletFarmsRetry();
  const [tabletFarmId, setTabletFarmId] = useState<number | null>(null);
  const [offlineShiftAvailable, setOfflineShiftAvailable] = useState(false);
  const [selected, setSelected] = useState<RosterEntry | null>(null);
  const [rosterPages, setRosterPages] = useState<{ farmId: number | null; cursors: number[] }>({ farmId: null, cursors: [0] });
  const [pin, setPin] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Manager setup state: the tablet starts unpinned, a manager/owner signs in
  // once (password + optional TOTP/recovery code) and picks the farm.
  const [setupStep, setSetupStep] = useState<SetupStep | null>(null);
  const [setupPurpose, setSetupPurpose] = useState<SetupPurpose>("pin");
  const [mfaToken, setMfaToken] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  // True while the signed-in user is the setup manager, not a worker: keeps
  // the returning-session redirect below out of the middle of setup.
  const setupRef = useRef(false);
  const attemptGeneration = useRef(0);
  const requestController = useRef<AbortController | null>(null);
  const setupSession = useRef<{ epoch: number; accessToken: string } | null>(null);
  const establishingPinSession = useRef<{ epoch: number; accessToken: string } | null>(null);
  // ui-bug-09: the server's switched-off roster, read while the setup
  // manager is signed in. With it off a pinned tablet could never offer a
  // name to tap, so the setup stops before pinning (pinFarm).
  const capabilities = useCapabilities({ enabled: setupStep === "choose-farm" });
  const setupRosterOff = capabilities.known && !capabilities.workerRoster;
  // The session epoch of the setup the farm choice belongs to. A tap pins
  // only while it is still the current session (pinFarm), so only then does
  // the choice wait for the server's answer before it offers a farm.
  const [setupEpoch, setSetupEpoch] = useState<number | null>(null);

  // Back, unpin and unmount all abandon the same authority-establishing
  // attempt. Cancellation must also cover signIn's pending farm discovery:
  // its token is already staged before that promise settles. Revoke only
  // that family; a newer session owns its own local state and cookie.
  const cancelAttempt = useCallback(() => {
    attemptGeneration.current += 1;
    requestController.current?.abort();
    requestController.current = null;
    const staged = establishingPinSession.current;
    establishingPinSession.current = null;
    if (staged === null) return false;
    // The captured bearer is the exact grant to revoke, even if generic
    // session teardown is superseded while waiting for an auth-cookie lock.
    void revokeTabletSetupSession(staged.accessToken).catch(() => {});
    if (staged.epoch === authSessionEpochValue()) {
      // signOut captures this epoch's bearer before clearing local state.
      // logout-session revokes exactly that family without touching cookies.
      void signOut({ sessionOnly: true });
      return true;
    }
    return false;
  }, [signOut]);

  const abandonSetupSession = useCallback(() => {
    const staged = setupSession.current;
    setupSession.current = null;
    setupRef.current = false;
    if (staged === null) return false;
    if (staged.epoch === authSessionEpochValue()) {
      void signOut({ sessionOnly: true });
      return true;
    }
    // A replacement worker owns local state. The temporary manager's exact
    // bearer still needs revocation even after its epoch has been superseded.
    void revokeTabletSetupSession(staged.accessToken).catch(() => {});
    return false;
  }, [signOut]);

  function backToRoster() {
    const endedStagedSession = cancelAttempt();
    setSelected(null);
    setPin("");
    setError(null);
    setBusy(false);
    if (endedStagedSession) router.replace("/worker/login");
  }

  // W3: an interrupted manager setup must not leave a live manager session on the
  // shared tablet. pinFarm/cancelSetup clear setupRef on their own paths; any OTHER
  // exit from this page (navigation away mid-flow) signs the manager out here.
  useEffect(() => {
    return () => {
      cancelAttempt();
      abandonSetupSession();
    };
  }, [cancelAttempt, abandonSetupSession]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- localStorage exists only client-side; reading it during render would break SSR hydration
    setTabletFarmId(readTabletFarmId());
    let active = true;
    void readOfflineShift().then((shift) => { if (active) setOfflineShiftAvailable(shift !== null); }).catch(() => {});
    return () => { active = false; };
  }, []);

  const rosterCursor = rosterPages.farmId === tabletFarmId ? rosterPages.cursors.at(-1) ?? 0 : 0;
  const rosterQuery = useWorkerRosterApiAuthWorkerRosterGet(
    { farm_id: tabletFarmId ?? 0, after_membership_id: rosterCursor },
    { query: { enabled: tabletFarmId !== null } },
  );
  const roster =
    rosterQuery.data?.status === 200 ? rosterQuery.data.data : undefined;
  // UI-047: a read with no names in hand says what happened. A 429 or no
  // signal (a network failure, a 5xx, or a read waiting for the signal
  // because the browser knows it is offline) shows the names this tablet
  // saved the last time this page loaded; tablet sign-in switched off and
  // any other failure never do.
  const readFailure = roster === undefined ? rosterReadFailure(rosterQuery) : null;
  // Saved names on screen stay there, under their notice, while the read
  // that could replace them is on its way again: the paused read resumed
  // once the signal is back, or a reconnect's re-read. They give way to the
  // live names or to that read's own failure, never to "Loading…" under a
  // worker's finger. The failure is kept for these names only (this farm,
  // this page) and forgotten once live names show; React's pattern for
  // state that depends on an earlier render, as in number-inputs.tsx.
  const rosterKey = `${tabletFarmId}:${rosterCursor}`;
  const [lastFailure, setLastFailure] = useState<{ key: string; failure: RosterFailure } | null>(null);
  if (
    readFailure !== null &&
    !(lastFailure?.key === rosterKey && sameRosterFailure(lastFailure.failure, readFailure))
  ) {
    setLastFailure({ key: rosterKey, failure: readFailure });
  } else if (roster !== undefined && lastFailure !== null) {
    setLastFailure(null);
  }
  const heldFailure =
    readFailure === null && roster === undefined && rosterQuery.isFetching && lastFailure?.key === rosterKey
      ? lastFailure.failure
      : null;
  const savedFailure = readFailure ?? heldFailure;
  const savedRoster =
    tabletFarmId !== null &&
    (savedFailure?.kind === "rateLimited" || savedFailure?.kind === "offline")
      ? readSavedRosterPage(tabletFarmId, rosterCursor)
      : null;
  // Only names on screen are held. A failure with no names shows "Loading…"
  // while its Retry is on its way, so the tap visibly did something.
  const rosterFailure = readFailure ?? (savedRoster !== null ? heldFailure : null);
  const shownRoster = roster ?? savedRoster ?? undefined;

  // Keep each page that loaded: the names are this pinned farm's, already
  // shown on this tablet. An empty page replaces the saved one, so a name the
  // server stopped listing never comes back from the tablet's store.
  useEffect(() => {
    if (roster !== undefined && tabletFarmId !== null) {
      saveRosterPage(tabletFarmId, rosterCursor, roster);
    }
  }, [roster, tabletFarmId, rosterCursor]);

  // A returning session with a farm goes straight to the board.
  useEffect(() => {
    if (
      !setupRef.current &&
      farmId !== null &&
      tabletFarmId !== null &&
      farmId === tabletFarmId
    ) {
      router.replace("/worker");
    }
  }, [farmId, tabletFarmId, router]);

  async function submit(finalPin: string) {
    if (selected === null || tabletFarmId === null || busy) return;
    setBusy(true);
    setError(null);
    const attempt = ++attemptGeneration.current;
    const controller = new AbortController();
    requestController.current?.abort(); requestController.current = controller;
    let expectedEpoch = authSessionEpochValue();
    const isCurrent = () => attemptGeneration.current === attempt && !controller.signal.aborted &&
      expectedEpoch === authSessionEpochValue();
    try {
      // security-07: finish the previous worker's End shift first, so their
      // refresh family is revoked on the server before this sign-in's
      // cookie replaces theirs. Bounded and best-effort: never blocks.
      await settlePendingRevocation();
      if (!isCurrent()) return;
      // TokenOut is the generated contract (the login page anchors to it deliberately
      // so backend renames break tsc); the inline type here was a drift risk.
      const body = await apiFetch<TokenOut>(
        "/api/auth/worker-login",
        {
          method: "POST",
          signal: controller.signal,
          body: JSON.stringify({
            farm_id: tabletFarmId,
            membership_id: selected.membership_id,
            pin: finalPin,
          }),
        },
      );
      if (!isCurrent()) {
        void revokeTabletSetupSession(body.access_token).catch(() => {}); return;
      }
      const establishment = signIn(body.access_token, body.user);
      expectedEpoch = authSessionEpochValue();
      establishingPinSession.current = { epoch: expectedEpoch, accessToken: body.access_token };
      await establishment;
      if (!isCurrent()) return;
      establishingPinSession.current = null;
      // signIn's farm discovery auto-selects list[0] when nothing is stored;
      // a pinned tablet belongs on ITS farm. getFarms() reads the list this
      // signIn just committed (React state has not re-rendered yet), and a
      // worker who is not actually a member of the pinned farm keeps the
      // discovery fallback rather than being forced into a farm they lack.
      const pinned = getFarms().find((farm) => farm.id === tabletFarmId);
      if (pinned) selectFarm(pinned.id, pinned.timezone);
      // No glyph decorations in UI copy — the name alone is the confirmation.
      toast.success(selected.display_name);
      router.replace("/worker");
    } catch (error) {
      const failedEpoch = failedSessionEstablishmentEpoch(error);
      if (attemptGeneration.current === attempt && !controller.signal.aborted && failedEpoch === authSessionEpochValue()) {
        expectedEpoch = failedEpoch;
      }
      if (!isCurrent()) return;
      establishingPinSession.current = null;
      setPin("");
      // 401 is the server judging the PIN; any other ApiError carries the
      // server's own mapped message (429 rate limit, 5xx, …). A non-ApiError
      // (TypeError/AbortError) never reached the server at all — saying
      // "Wrong PIN" for an offline tablet sends the worker re-typing a
      // perfectly good PIN.
      setError(
        error instanceof ApiError
          ? error.status === 401
            ? t("worker.login.wrongPin")
            : mapServerError(t, error.detail, error.status, error.code, error)
          : t("worker.login.networkError"),
      );
    } finally {
      if (isCurrent()) setBusy(false);
    }
  }

  async function submitSetupCredentials() {
    if (busy) return;
    setBusy(true);
    setError(null);
    const purpose = setupPurpose;
    const attempt = ++attemptGeneration.current;
    const controller = new AbortController();
    requestController.current?.abort(); requestController.current = controller;
    let expectedEpoch = authSessionEpochValue();
    const isCurrent = () => attemptGeneration.current === attempt && !controller.signal.aborted &&
      expectedEpoch === authSessionEpochValue();
    try {
      // security-07: the setup is cookie-free and leaves a pending
      // revocation in place; try to finish it first all the same.
      await settlePendingRevocation();
      if (!isCurrent()) return;
      const body = await apiFetch<LoginOut>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password, tablet_setup: true }),
        signal: controller.signal,
      });
      if (!isCurrent()) {
        if (body.access_token) void revokeTabletSetupSession(body.access_token).catch(() => {});
        return;
      }
      if (body.mfa_token) {
        setMfaToken(body.mfa_token);
        setSetupStep("code");
        return;
      }
      if (!body.access_token || !body.user) {
        setError(t("worker.setup.failed"));
        return;
      }
      setupRef.current = true;
      const establishing = signIn(body.access_token, body.user, { sessionOnly: true });
      expectedEpoch = authSessionEpochValue();
      setupSession.current = { epoch: expectedEpoch, accessToken: body.access_token };
      await establishing;
      if (isCurrent()) {
        if (purpose === "unpin") {
          await releaseTabletFarm(isCurrent, controller.signal, expectedEpoch);
        } else {
          setSetupEpoch(expectedEpoch);
          setSetupStep("choose-farm");
        }
      }
    } catch (error) {
      const failedEpoch = failedSessionEstablishmentEpoch(error);
      if (attemptGeneration.current === attempt && !controller.signal.aborted && failedEpoch === authSessionEpochValue()) {
        expectedEpoch = failedEpoch;
        setupSession.current = null; setupRef.current = false;
      }
      if (!isCurrent()) return;
      // Mirror the PIN flow's split: an ApiError is the server judging the credentials;
      // a non-ApiError never reached the server, and "check your details" sends the
      // manager re-typing a perfectly good password.
      setError(
        error instanceof ApiError
          ? t("worker.setup.failed")
          : t("worker.login.networkError"),
      );
    } finally {
      if (isCurrent()) setBusy(false);
    }
  }

  async function submitSetupCode() {
    if (busy || mfaToken === null) return;
    setBusy(true);
    setError(null);
    const purpose = setupPurpose;
    const attempt = ++attemptGeneration.current;
    const controller = new AbortController();
    requestController.current?.abort(); requestController.current = controller;
    let expectedEpoch = authSessionEpochValue();
    const isCurrent = () => attemptGeneration.current === attempt && !controller.signal.aborted &&
      expectedEpoch === authSessionEpochValue();
    try {
      await settlePendingRevocation();
      if (!isCurrent()) return;
      const body = await apiFetch<TokenOut>("/api/auth/totp/challenge", {
        method: "POST",
        body: JSON.stringify({ mfa_token: mfaToken, code }),
        signal: controller.signal,
      });
      if (!isCurrent()) {
        void revokeTabletSetupSession(body.access_token).catch(() => {}); return;
      }
      setupRef.current = true;
      const establishing = signIn(body.access_token, body.user, { sessionOnly: true });
      expectedEpoch = authSessionEpochValue();
      setupSession.current = { epoch: expectedEpoch, accessToken: body.access_token };
      await establishing;
      if (isCurrent()) {
        setMfaToken(null);
        if (purpose === "unpin") {
          await releaseTabletFarm(isCurrent, controller.signal, expectedEpoch);
        } else {
          setSetupEpoch(expectedEpoch);
          setSetupStep("choose-farm");
        }
      }
    } catch (error) {
      const failedEpoch = failedSessionEstablishmentEpoch(error);
      if (attemptGeneration.current === attempt && !controller.signal.aborted && failedEpoch === authSessionEpochValue()) {
        expectedEpoch = failedEpoch;
        setupSession.current = null; setupRef.current = false;
      }
      if (!isCurrent()) return;
      setCode("");
      // Same split as the credentials step above: the server answered (bad
      // code) versus the request never left the tablet (network).
      setError(
        error instanceof ApiError
          ? t("worker.setup.failed")
          : t("worker.login.networkError"),
      );
    } finally {
      if (isCurrent()) setBusy(false);
    }
  }

  async function pinFarm(farm: FarmEntry) {
    if (setupSession.current?.epoch !== authSessionEpochValue()) {
      abandonSetupSession();
      setSetupStep(null);
      setBusy(false);
      return;
    }
    // The choose-farm step offers no farm while the roster is off; this keeps
    // a stray tap from pinning a tablet nobody could sign in on.
    if (setupRosterOff || busy) return;
    setBusy(true);
    setError(null);
    const attempt = ++attemptGeneration.current;
    const controller = new AbortController();
    requestController.current?.abort(); requestController.current = controller;
    const expectedEpoch = authSessionEpochValue();
    const isCurrent = () => attemptGeneration.current === attempt && !controller.signal.aborted &&
      expectedEpoch === authSessionEpochValue();
    // security-02: enrol this tablet for the chosen farm while the setup
    // manager's grant is still live. X-Farm-Id must name that farm, so select
    // it first. The answer sets the tablet's httpOnly device cookie. A refusal
    // (an account without team.manage) or a failure still pins the farm, as
    // before, and says the tablet has no allowance of its own.
    let enrolled = false;
    try {
      if (farmId !== farm.id) selectFarm(farm.id, farm.timezone);
      const device = await apiFetch<TabletDeviceOut>("/api/team/tablets", {
        method: "POST",
        body: JSON.stringify({}),
        signal: controller.signal,
      });
      enrolled = device.farm_id === farm.id;
    } catch {
      enrolled = false;
    }
    if (!isCurrent()) {
      // Cancel owns its own teardown. Another sign-in that replaced the
      // setup's session gets nothing pinned; only the manager's exact grant
      // is revoked, as for a tap that arrives after it.
      if (attemptGeneration.current === attempt && !controller.signal.aborted) {
        abandonSetupSession();
        setSetupStep(null);
        setBusy(false);
      }
      return;
    }
    if (!writeTabletFarmId(farm.id)) { setError(t("worker.setup.failed")); setBusy(false); return; }
    setTabletFarmId(farm.id);
    setSetupStep(null);
    setMfaToken(null);
    setPassword("");
    setCode("");
    setBusy(false);
    if (enrolled) toast.success(t("worker.setup.pinnedToast"));
    else toast.warning(t("worker.setup.enrollFailed"));
    // Revoke only this temporary setup family and return to the PIN door.
    // Clear the setup flag BEFORE signOut so the unmount teardown (W3)
    // cannot fire a second sign-out; signOut navigates to the manager's
    // /login, so hand the tablet back to the workers' PIN pad explicitly.
    setupRef.current = false;
    setupSession.current = null;
    attemptGeneration.current += 1; requestController.current?.abort();
    const revocation = signOut({ sessionOnly: true });
    router.replace("/worker/login");
    await revocation;
  }

  async function cancelSetup() {
    // Abandoning midway must not leave the manager's session behind (W3).
    // For the manager link (UI-046) the tablet keeps its farm: Cancel goes
    // back to the names exactly as they were.
    const hadManagerSession = abandonSetupSession();
    attemptGeneration.current += 1; requestController.current?.abort();
    setupRef.current = false;
    setSetupStep(null);
    setSetupPurpose("pin");
    setMfaToken(null);
    setPassword("");
    setCode("");
    setError(null);
    setBusy(false);
    if (hadManagerSession) {
      // The manager signed in but never pinned: end that session, then hand
      // the tablet back to the PIN pad — signOut itself navigates to the
      // manager's /login form.
      router.replace("/worker/login");
    }
  }

  /** The manager sign-in, empty, for setup or for the manager link. */
  function openManagerSignIn(purpose: SetupPurpose) {
    const endedStagedSession = cancelAttempt();
    setSelected(null);
    setPin("");
    setError(null);
    setBusy(false);
    setEmail("");
    setPassword("");
    setCode("");
    setMfaToken(null);
    setSetupPurpose(purpose);
    setSetupStep("credentials");
    if (endedStagedSession) router.replace("/worker/login");
  }

  /** UI-046: the manager link's sign-in has a session; release this tablet's
   * farm on the server first. GET /api/team/tablets and DELETE check, on the
   * server, that the account is the owner or a team manager of the tablet's
   * farm signed in with a password; the DELETE revokes this tablet's own
   * device (this_device). Only then does the tablet forget its farm, and the
   * same manager chooses the new one. A refusal or a failure keeps the farm
   * and ends the temporary manager session. */
  async function releaseTabletFarm(isCurrent: () => boolean, signal: AbortSignal, epoch: number) {
    const pinnedFarmId = tabletFarmId;
    const farm =
      pinnedFarmId === null ? undefined : getFarms().find((entry) => entry.id === pinnedFarmId);
    if (pinnedFarmId === null || farm === undefined) {
      // Not an owner or member of this tablet's farm: nothing to ask the
      // server. Unless the farm list did not load at all (security-11): then
      // the move failed for want of a signal, not of authority.
      refuseRelease(
        t(getFarmsError() === "unavailable" ? "worker.manageTablet.failed" : "worker.manageTablet.refused"),
      );
      return;
    }
    try {
      selectFarm(farm.id, farm.timezone);
      const list = await apiFetch<TabletDeviceListOut>("/api/team/tablets", { signal });
      if (!isCurrent()) return;
      for (const device of list.items) {
        if (!device.this_device || device.farm_id !== pinnedFarmId) continue;
        await apiFetch<void>(`/api/team/tablets/${device.id}`, { method: "DELETE", signal });
        if (!isCurrent()) return;
      }
    } catch (error) {
      if (!isCurrent()) return;
      refuseRelease(
        error instanceof ApiError && (error.status === 403 || error.status === 404)
          ? t("worker.manageTablet.refused")
          : t("worker.manageTablet.failed"),
      );
      return;
    }
    forgetTabletFarm();
    setTabletFarmId(null);
    setSelected(null);
    setSetupPurpose("pin");
    setSetupEpoch(epoch);
    setSetupStep("choose-farm");
  }

  function refuseRelease(message: string) {
    const hadManagerSession = abandonSetupSession();
    setMfaToken(null);
    setPassword("");
    setCode("");
    setSetupStep("credentials");
    setError(message);
    setBusy(false);
    if (hadManagerSession) router.replace("/worker/login");
  }

  function pressDigit(digit: string) {
    if (busy) return;
    const next = (pin + digit).slice(0, 12);
    setPin(next);
    setError(null);
  }

  if (setupStep === "code") {
    return (
      <div className="mx-auto max-w-sm space-y-4 p-6" data-testid="worker-setup-code">
        <h1 className="text-2xl font-semibold">{t("worker.setup.code")}</h1>
        <p className="text-muted-foreground">{t("worker.setup.codeHint")}</p>
        <form
          className="space-y-2"
          onSubmit={(event) => {
            event.preventDefault();
            void submitSetupCode();
          }}
        >
          <Label htmlFor="worker-setup-code">{t("worker.setup.code")}</Label>
          <Input
            id="worker-setup-code"
            className="h-14 text-center text-2xl tracking-[0.3em]"
            value={code}
            onChange={(event) => setCode(event.target.value)}
            autoComplete="one-time-code"
            inputMode="text"
            autoFocus
          />
          {error && (
            <p role="alert" className="text-destructive">
              {error}
            </p>
          )}
          <Button type="submit" className="h-14 w-full text-lg" disabled={busy || code.length < 6}>
            {t("worker.setup.continue")}
          </Button>
          <Button
            type="button"
            variant="ghost"
            className="h-11 w-full"
            onClick={() => void cancelSetup()}
          >
            {t("common.cancel")}
          </Button>
        </form>
      </div>
    );
  }

  if (setupStep === "credentials") {
    const unpinning = setupPurpose === "unpin";
    return (
      <div className="mx-auto max-w-sm space-y-4 p-6" data-testid="worker-setup-credentials">
        <h1 className="text-2xl font-semibold">{t("worker.setup.title")}</h1>
        <p className="text-muted-foreground">
          {t(unpinning ? "worker.manageTablet.description" : "worker.setup.description")}
        </p>
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            void submitSetupCredentials();
          }}
        >
          <div className="space-y-2">
            <Label htmlFor="worker-setup-email">{t("worker.setup.email")}</Label>
            <Input
              id="worker-setup-email"
              type="email"
              className="h-14 text-lg"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              autoComplete="username"
              required
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="worker-setup-password">{t("worker.setup.password")}</Label>
            <Input
              id="worker-setup-password"
              type="password"
              className="h-14 text-lg"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
              required
            />
          </div>
          {error && (
            <p role="alert" className="text-destructive">
              {error}
            </p>
          )}
          <Button type="submit" className="h-14 w-full text-lg" disabled={busy}>
            {t("worker.setup.continue")}
          </Button>
          <Button
            type="button"
            variant="ghost"
            className="h-11 w-full"
            onClick={() => void cancelSetup()}
          >
            {t("common.cancel")}
          </Button>
        </form>
      </div>
    );
  }

  if (tabletFarmId === null) {
    if (setupStep === "choose-farm") {
      // The read starts once the setup sign-in has selected a farm; without
      // one it cannot run, and the farms are offered as before (a pinned
      // tablet still says when the roster is off). Once another sign-in has
      // replaced the setup's session no tap here can pin (pinFarm abandons
      // the setup), so its farms stay while that session's read is on its
      // way, as they did before ui-bug-09. Same epoch test as pinFarm.
      const setupSessionCurrent = setupEpoch === authSessionEpochValue();
      const checkingRoster =
        setupSessionCurrent && !capabilities.known && capabilities.loading && farmId !== null;
      return (
        <div className="mx-auto max-w-xl space-y-4 p-6" data-testid="worker-setup-farms">
          <h1 className="text-2xl font-semibold">
            {t(setupRosterOff ? "worker.setup.title" : "worker.setup.chooseFarm")}
          </h1>
          {setupRosterOff ? (
            <div role="alert" data-testid="worker-setup-roster-disabled">
              <EmptyState icon={Lock} title={t("worker.roster.disabled")} />
            </div>
          ) : checkingRoster ? (
            <p role="status" aria-live="polite" className="text-muted-foreground">
              {t("common.loading")}
            </p>
          ) : farms.length === 0 && farmsError === "unavailable" ? (
            // security-11: the manager is signed in but the farm list did
            // not load. Not "this account has no farms to pin": Retry reads
            // it again, and Cancel below still ends the setup sign-in.
            <div data-testid="worker-setup-farms-unavailable">
              <ErrorState
                icon={WifiOff}
                title={t("farmSelect.loadFailed.title")}
                description={t("farmSelect.loadFailed.description")}
                onRetry={() => void farmsRetry.retry()}
                retryDisabled={farmsRetry.retrying}
                retryLabel={farmsRetry.retrying ? t("common.loading") : undefined}
                retrySize="large"
              />
            </div>
          ) : farms.length === 0 ? (
            <EmptyState
              icon={ClipboardList}
              title={t("worker.setup.noFarms")}
              description={t("worker.setup.description")}
            />
          ) : (
            <ul className="grid gap-3 sm:grid-cols-2">
              {farms.map((farm) => (
                <li key={farm.id}>
                  <Button
                    variant="outline"
                    className="h-16 w-full justify-center text-lg"
                    data-testid={`setup-farm-${farm.id}`}
                    disabled={busy}
                    onClick={() => void pinFarm(farm)}
                  >
                    {farm.name}
                  </Button>
                </li>
              ))}
            </ul>
          )}
          <Button
            variant="ghost"
            className="h-11 w-full"
            onClick={() => void cancelSetup()}
          >
            {t("common.cancel")}
          </Button>
        </div>
      );
    }

    return (
      <div className="flex min-h-dvh items-center justify-center p-6">
        <EmptyState
          icon={ClipboardList}
          title={t("worker.needFarm.title")}
          description={t("worker.needFarm.description")}
        >
          <Button
            className="mt-2 h-11"
            data-testid="worker-setup-start"
            onClick={() => openManagerSignIn("pin")}
          >
            <Fingerprint aria-hidden /> {t("worker.setup.title")}
          </Button>
        </EmptyState>
      </div>
    );
  }

  if (setupStep === null && !busy && user !== null && farmId === null && farmsError === "unavailable") {
    // security-11: someone is still signed in on this tablet (a reload of
    // the PIN door), but the farm list did not load. Retry opens the board
    // once it loads; End shift hands the tablet over, deleting nothing saved.
    return (
      <div className="mx-auto max-w-xl space-y-4 p-6">
        <h1 className="text-2xl font-semibold">{user.name ?? user.email}</h1>
        <WorkerFarmsUnavailable>
          <Button
            type="button"
            variant="destructive"
            className="h-14 min-w-40 px-8 text-lg"
            data-testid="worker-farms-end-shift"
            onClick={() => {
              setSelected(null);
              setPin("");
              setError(null);
              void signOut({ redirectTo: "/worker/login" });
            }}
          >
            <LogOut aria-hidden /> {t("worker.endShift")}
          </Button>
        </WorkerFarmsUnavailable>
      </div>
    );
  }

  if (selected === null) {
    const retryRoster = () => void rosterQuery.refetch();
    const rateLimitedText = (minutes: number) =>
      minutes === 1
        ? t("worker.roster.rateLimited_one")
        : t("worker.roster.rateLimited", { minutes });
    return (
      <div className="mx-auto max-w-xl space-y-4 p-6">
        <h1 className="text-2xl font-semibold">{t("worker.login.title")}</h1>
        <p className="text-muted-foreground">{t("worker.login.description")}</p>
        {offlineShiftAvailable && <a href="/worker/offline" className="inline-flex min-h-11 items-center rounded-lg border px-4 py-2 font-medium">{t("worker.offlineShift.continue")}</a>}
        {rosterQuery.isPending && rosterFailure === null ? (
          // On its way with nothing to say yet. A read waiting for the
          // signal, or a re-read of saved names, has its failure to show.
          <p role="status" aria-live="polite" className="text-muted-foreground">
            {t("common.loading")}
          </p>
        ) : rosterFailure?.kind === "disabled" ? (
          // ui-bug-09: the server has tablet sign-in off. No retry can fix
          // that, so no "check your connection", no Retry and no saved names.
          <div role="alert" data-testid="worker-roster-disabled">
            <EmptyState icon={Lock} title={t("worker.roster.disabled")} />
          </div>
        ) : shownRoster === undefined ? (
          // UI-047: no names in hand. Each failure says what happened.
          rosterFailure?.kind === "rateLimited" ? (
            <ErrorState
              icon={Clock}
              title={rateLimitedText(rosterFailure.minutes)}
              onRetry={retryRoster}
              retryLabel={t("worker.login.retry")}
              retrySize="large"
            />
          ) : rosterFailure?.kind === "offline" ? (
            <ErrorState
              icon={WifiOff}
              title={t("worker.roster.offlineNone")}
              onRetry={retryRoster}
              retryLabel={t("worker.login.retry")}
              retrySize="large"
            />
          ) : (
            <ErrorState
              title={t("common.somethingWentWrong")}
              description={t("worker.login.loadFailed")}
              onRetry={retryRoster}
              retryLabel={t("worker.login.retry")}
              retrySize="large"
            />
          )
        ) : shownRoster.items.length === 0 ? (
          // Nobody here has a tablet PIN yet: not "no farm on this tablet"
          // and not a connection failure (ui-bug-09).
          <div data-testid="worker-roster-empty">
            <EmptyState icon={Fingerprint} title={t("worker.roster.empty")} />
          </div>
        ) : (
          <>
            {rosterFailure !== null && (
              // The names below are the ones this tablet saved: the PIN pad
              // still opens, and PIN sign-in is not limited by the roster.
              <p
                role="status"
                aria-live="polite"
                data-testid="worker-roster-notice"
                data-kind={rosterFailure.kind}
                className="flex items-center gap-2 rounded-lg border border-warning/40 bg-warning-tint px-4 py-3 text-base text-warning-tint-foreground"
              >
                {rosterFailure.kind === "rateLimited" ? (
                  <Clock aria-hidden className="size-5 shrink-0" />
                ) : (
                  <WifiOff aria-hidden className="size-5 shrink-0" />
                )}
                {rosterFailure.kind === "rateLimited"
                  ? rateLimitedText(rosterFailure.minutes)
                  : t("worker.roster.offlineSaved")}
              </p>
            )}
            <ul className="grid gap-3 sm:grid-cols-2" data-testid="worker-roster">
              {shownRoster.items.map((entry) => (
                <li key={entry.membership_id}>
                  <Button
                    variant="outline"
                    className="h-16 w-full justify-center text-lg"
                    onClick={() => {
                      cancelAttempt();
                      setSelected(entry);
                      setPin("");
                      setError(null);
                      setBusy(false);
                    }}
                  >
                    {entry.display_name}
                  </Button>
                </li>
              ))}
            </ul>
          </>
        )}
        {shownRoster && <nav aria-label={t("worker.login.title")} className="flex gap-3">
          <Button variant="outline" className="h-11" disabled={rosterQuery.isFetching || rosterPages.farmId !== tabletFarmId || rosterPages.cursors.length <= 1}
            onClick={() => setRosterPages((pages) => ({ farmId: tabletFarmId, cursors: pages.cursors.length > 1 ? pages.cursors.slice(0, -1) : pages.cursors }))}>
            {t("pagination.previous")}
          </Button>
          <Button variant="outline" className="h-11" disabled={rosterQuery.isFetching || shownRoster.next_after_membership_id == null}
            onClick={() => { if (shownRoster.next_after_membership_id != null) setRosterPages((pages) => ({ farmId: tabletFarmId, cursors: [...(pages.farmId === tabletFarmId ? pages.cursors : [0]), shownRoster.next_after_membership_id!] })); }}>
            {t("pagination.next")}
          </Button>
        </nav>}
        {/* UI-046: moving the shared tablet to another farm is a manager's
            act, never one stray tap: this opens the manager sign-in, and the
            server must agree before the tablet forgets its farm. */}
        <Button
          variant="link"
          className="h-11 w-full text-sm text-muted-foreground"
          data-testid="worker-manage-tablet"
          onClick={() => openManagerSignIn("unpin")}
        >
          {t("worker.manageTablet")}
        </Button>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-sm space-y-6 p-6" data-testid="worker-pin-pad">
      <div className="space-y-1">
        <h1 className="text-2xl font-semibold">{selected.display_name}</h1>
        <p className="text-muted-foreground">{t("worker.login.description")}</p>
      </div>

      <div className="space-y-2">
        <p className="text-center font-mono text-3xl tracking-[0.5em]" data-testid="pin-dots">
          {"•".repeat(pin.length) || "—"}
        </p>
        {error && (
          <p role="alert" className="text-center text-destructive">
            {error}
          </p>
        )}
      </div>

      <div className="grid grid-cols-3 gap-3">
        {["1", "2", "3", "4", "5", "6", "7", "8", "9"].map((digit) => (
          <Button
            key={digit}
            variant="outline"
            className="h-16 text-2xl"
            onClick={() => pressDigit(digit)}
            aria-label={`${t("worker.login.pinLabel")} ${digit}`}
            data-testid={`pin-key-${digit}`}
          >
            {digit}
          </Button>
        ))}
        <Button
          variant="ghost"
          className="h-16"
          onClick={() => setPin(pin.slice(0, -1))}
          aria-label={t("worker.login.deleteDigit")}
        >
          <Delete aria-hidden className="size-6" />
        </Button>
        <Button
          variant="outline"
          className="h-16 text-2xl"
          onClick={() => pressDigit("0")}
          data-testid="pin-key-0"
        >
          0
        </Button>
        <Button
          className="h-16 text-lg"
          disabled={busy || pin.length < 4}
          onClick={() => void submit(pin)}
          data-testid="pin-sign-in"
        >
          {t("worker.login.signIn")}
        </Button>
      </div>

      <Button
        variant="ghost"
        className="h-11 w-full"
        onClick={backToRoster}
      >
        {/* No glyph decorations in UI copy — the title alone is the back
            action (the stray "←" contradicted this page's own convention,
            shared tablet setup). */}
        {t("worker.login.title")}
      </Button>
    </div>
  );
}
