"use client";

/**
 * Worker tablet shell.
 *
 * A deliberately minimal surface OUTSIDE the (app) group: no sidebar, no
 * dense tables — big touch targets, farm + worker identity, an offline/queue
 * badge, and one End-shift button. Gates: this shell redirects signed-out
 * sessions to the /worker/login PIN pad; the
 * signed-in-without-a-farm gate lives in worker/page.tsx.
 */

import { useQueryClient } from "@tanstack/react-query";
import { Check, LogOut, WifiOff, X } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { toast } from "@/lib/toast";

import { AccountDialog } from "@/components/account-dialog";
import { ErrorState } from "@/components/error-state";
import { LanguageToggle } from "@/components/language-toggle";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useAuth } from "@/lib/auth-context";
import {
  authSessionEpochValue,
  currentRequestScope,
  farmScopeEpochValue,
  type RequestScope,
} from "@/lib/api-client";
import { LANGUAGE_STORAGE_KEY, loadLanguageCatalog, useLanguage, useT, type MessageKey } from "@/lib/i18n";
import { safeStorage } from "@/lib/safe-storage";
import { formatDate, formatFarmDateTime } from "@/lib/format";
import {
  pendingRevocationNoticeVisible,
  subscribePendingRevocation,
} from "@/lib/pending-revocation";
import {
  clearAcceptedWorkerReceipts,
  confirmOfflineWorkerDraft,
  discardOfflineWorkerDraft,
  readLegacyQueueQuarantine,
  readWorkerOutbox,
  resolveWorkerReviewReceipt,
  shouldRefreshBoardAfter,
  startWorkerOutbox,
  type OutboxRun,
  type OutboxTrigger,
  type WorkerOperation,
} from "@/lib/worker-outbox";
import { WorkerOutboxContext } from "@/lib/worker-outbox-context";
import {
  allAcceptedWorkerReceiptsPanel,
  closedWorkerReceiptsPanel,
  titleNamesTag,
  toggledWorkerReceiptsPanel,
  workerReceiptLabel,
  workerReceiptsList,
  workerReceiptsPanelFor,
} from "@/lib/worker-receipts";
import { usePermissions } from "@/lib/use-permissions";

/** No saved duties for the live worker and farm (one array, so the board's
 * context value stays the same between renders). */
const NO_RECORDS: WorkerOperation[] = [];

/** Each saved state's words and tone (a StatusBadge status), as the duty
 * card shows the same states (duties-09). */
const RECEIPT_STATES: Record<WorkerOperation["state"], { label: MessageKey; status: string }> = {
  pending: { label: "worker.receipts.pending", status: "PROCESSING" },
  review: { label: "worker.receipts.review", status: "PENDING_REVIEW" },
  sent: { label: "worker.receipts.sent", status: "DONE" },
};

/** A receipt's badges wrap instead of clipping (Badge is one line by default). */
const RECEIPT_BADGE = "h-auto min-h-6 max-w-full whitespace-normal text-left text-sm";

/**
 * duties-11 (fe-worker-offline-9): what one saved action is, as the worker
 * saw the duty: 'Completed: <title>' with a tick or 'Skipped: <title>' with
 * a cross (Done or Skip read from the saved request itself), the animal when
 * the title does not name it, the due date, when it was recorded, and
 * 'Recorded without sign-in' for an action saved on the offline page, kept
 * after the worker confirms it. A record an older build saved has no label:
 * it says 'Duty {id}' and when it was recorded. The panel's rows and the
 * Dismiss question both use it.
 */
function ReceiptSummary({ record, lineTestId, metaTestId }: {
  record: WorkerOperation;
  lineTestId: string;
  metaTestId: string;
}) {
  const t = useT();
  const label = workerReceiptLabel(record);
  const name = label.title ?? t("worker.receipts.task", { id: label.taskId });
  const line = label.kind === "complete"
    ? t("worker.receipts.completedLine", { title: name })
    : label.kind === "skip" ? t("worker.receipts.skippedLine", { title: name }) : name;
  const KindIcon = label.kind === "complete" ? Check : label.kind === "skip" ? X : null;
  const details = [
    label.animalTag !== null && !titleNamesTag(name, label.animalTag)
      ? t("worker.receipts.animal", { tag: label.animalTag }) : null,
    label.dueDate !== null ? t("worker.receipts.due", { date: formatDate(label.dueDate) }) : null,
    t("worker.receipts.recordedAt", {
      time: Number.isFinite(record.queuedAt) ? formatFarmDateTime(new Date(record.queuedAt).toISOString()) : "—",
    }),
  ].filter((part): part is string => part !== null);
  return <>
    <p className="flex items-start gap-2 text-base font-medium" data-testid={lineTestId}>
      {KindIcon !== null ? <KindIcon aria-hidden className="mt-1 size-4 shrink-0" /> : null}
      <span className="min-w-0 break-words">{line}</span>
    </p>
    <p className="text-muted-foreground" data-testid={metaTestId}>{details.join(" · ")}</p>
  </>;
}

/** The duty board's queries: every GET /api/tasks list (duties-09). */
const TASK_BOARD_QUERY_KEY = ["/api/tasks"] as const;

/** How long End shift waits for the count of unsent duties (security-10). A
 * healthy outbox answers in milliseconds; one that never answers (a stalled
 * IndexedDB open) must not keep the worker signed in, so the End shift
 * question then opens with the 'could not check' copy. */
const END_SHIFT_COUNT_WAIT_MS = 5_000;

/** The session and the farm an End shift question belongs to: their epochs
 * alone, so the question also works with no farm selected (security-11: the
 * farm list did not load after the sign-in or a reload). It closes as soon
 * as either changes under it. */
type ShiftEpochs = Pick<RequestScope, "sessionEpoch" | "farmEpoch">;

function liveShiftEpochs(): ShiftEpochs {
  return { sessionEpoch: authSessionEpochValue(), farmEpoch: farmScopeEpochValue() };
}

function sameShift(left: ShiftEpochs, right: ShiftEpochs): boolean {
  return left.sessionEpoch === right.sessionEpoch && left.farmEpoch === right.farmEpoch;
}

/** An End shift whose sign-out the server has not answered yet
 * (security-07). The server render never shows it. */
function usePendingSignOutNotice(): boolean {
  return useSyncExternalStore(subscribePendingRevocation, pendingRevocationNoticeVisible, () => false);
}

export function WorkerShell({ children }: { children: ReactNode }) {
  const { user, farmId, farms, signOut, loading } = useAuth();
  const pendingSignOut = usePendingSignOutNotice();
  const perms = usePermissions();
  const router = useRouter();
  const pathname = usePathname();
  const t = useT();
  const { setLanguage } = useLanguage();
  const queryClient = useQueryClient();
  const [online, setOnline] = useState(true);
  const [outbox, setOutbox] = useState<{ scopeKey: string; records: WorkerOperation[]; error: boolean }>({ scopeKey: "", records: [], error: false });
  const scopeKey = `${user?.id ?? ""}:${farmId ?? ""}`;
  const receipts = outbox.scopeKey === scopeKey ? outbox.records : NO_RECORDS;
  // duties-09: the board's cards read this worker's saved duties from here.
  const outboxView = useMemo(() => ({ records: receipts }), [receipts]);
  const depth = receipts.filter((record) => record.state === "pending").length;
  const reviewCount = receipts.filter((record) => record.state === "review").length;
  // duties-10: the saved-duties panel lists every saved duty still waiting to
  // send or needing review, then the newest accepted receipts, and opens by
  // itself when a saved duty comes to need review (lib/worker-receipts.ts).
  // Its open state is React's, adjusted while rendering, so the panel is
  // never painted closed first.
  const [receiptsPanelState, setReceiptsPanel] = useState(() => closedWorkerReceiptsPanel(scopeKey));
  const receiptsPanel = workerReceiptsPanelFor(receiptsPanelState, scopeKey, receipts);
  if (receiptsPanel !== receiptsPanelState) setReceiptsPanel(receiptsPanel);
  const receiptsList = workerReceiptsList(receipts, receiptsPanel.showAllAccepted);
  const storageError = outbox.scopeKey === scopeKey && outbox.error;
  /** Non-null = the End shift confirm is open. count is the number of saved
   * duties not yet sent (snapshot at open time, so the copy can't shift
   * under the dialog while the 1.5s badge tick continues), or null when the
   * tablet could not read them (security-10): signing out deletes nothing,
   * so a failed read still offers to end the shift, with copy that says the
   * saved duties were not checked. */
  const [endShiftConfirmation, setEndShiftConfirmation] = useState<{ count: number | null; scope: ShiftEpochs } | null>(null);
  const [acceptedCleanupConfirmation, setAcceptedCleanupConfirmation] = useState<{ ids: string[]; scope: RequestScope } | null>(null);
  const [reviewDismissal, setReviewDismissal] = useState<{ record: WorkerOperation; scope: RequestScope } | null>(null);
  const receiptActionFlight = useRef(false);
  const [receiptActionBusy, setReceiptActionBusy] = useState(false);
  const [draftApprovalBusy, setDraftApprovalBusy] = useState<ReadonlySet<string>>(new Set());
  // Native activations can share one React commit. Fence durable receipt
  // actions synchronously while state provides the disabled feedback.
  const draftApprovalFlight = useRef(new Set<string>());
  const ownsScope = (scope: RequestScope) => {
    const current = currentRequestScope();
    return current?.actorScope === scope.actorScope && current.farmScope === scope.farmScope &&
      current.sessionEpoch === scope.sessionEpoch && current.farmEpoch === scope.farmEpoch;
  };
  const cleanupConfirmation = acceptedCleanupConfirmation !== null && ownsScope(acceptedCleanupConfirmation.scope)
    ? acceptedCleanupConfirmation : null;
  const dismissalConfirmation = reviewDismissal !== null && ownsScope(reviewDismissal.scope)
    ? reviewDismissal : null;
  // The dialog shows only while its session and farm are still the live ones.
  const endShiftDialog = endShiftConfirmation !== null &&
    sameShift(liveShiftEpochs(), endShiftConfirmation.scope)
      ? endShiftConfirmation : null;

  // Telugu-first: field workers are the primary audience of this surface; a
  // manager who chose a language keeps their choice. The root provider
  // resolves a fresh worker route before it persists a fallback; this also
  // covers standalone mounts and arrival by client-side navigation.
  useEffect(() => {
    try {
      if (safeStorage("local")?.getItem(LANGUAGE_STORAGE_KEY) === null) {
        setLanguage("te");
      }
    } catch {
      /* blocked storage: the default language simply stays */
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // duties-12: each deployment moves every offline worker page to this build,
  // and this build's Telugu catalog is a lazily loaded chunk that no page's
  // HTML lists. Fetch it through the tablet's service worker whatever language
  // the tablet shows now, so a worker can still switch to Telugu with no signal.
  useEffect(() => {
    if (!("serviceWorker" in navigator) || !navigator.serviceWorker.controller) return;
    void loadLanguageCatalog("te").catch(() => {
      /* no signal: switching to Telugu keeps its own retry */
    });
  }, []);

  // Mark the document as the touch surface while this shell is mounted. The
  // root Toaster renders outside this tree, so globals.css keys the tablet's
  // 44px toast close button off this attribute (UI-068).
  useEffect(() => {
    const root = document.documentElement;
    root.dataset.surface = "worker";
    return () => {
      delete root.dataset.surface;
    };
  }, []);

  // Register the service worker (PWA shell + static cache; /api is always
  // network-first in sw.js, so no operational data is ever served stale).
  // duties-12: sw.js is a static file whose bytes never change between
  // builds, and the browser installs a new worker only for a new script URL
  // or new bytes. Naming this build in the URL makes every deployment's first
  // page install a fresh worker, which re-caches every /worker page
  // (/worker/login and /worker/offline included) for the new build.
  useEffect(() => {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker
        .register(`/sw.js?build=${encodeURIComponent(process.env.NEXT_PUBLIC_HERDLY_BUILD_ID ?? "development")}`)
        .then((registration) => {
          // Force an update check on every shell mount: the browser otherwise throttles
          // sw.js revalidation to ~once per 24h, which is what kept tablets pinned to
          // their install-time build.
          registration.update().catch(() => {
            /* offline tablets simply keep the current worker */
          });
          // The initial Telugu import can finish before this first worker
          // gains control. Explicitly warm already loaded immutable assets,
          // so its first offline reload does not depend on the HTTP cache.
          void navigator.serviceWorker.ready?.then((ready) => {
            const assets = performance.getEntriesByType?.("resource")
              .map((entry) => entry.name)
              .filter((name) => {
                const url = new URL(name, window.location.origin);
                return url.origin === window.location.origin && url.pathname.startsWith("/_next/static/");
              }) ?? [];
            ready.active?.postMessage({ type: "CACHE_RUNTIME_ASSETS", assets });
          }).catch(() => { /* unavailable worker: online UI remains usable */ });
        })
        .catch(() => {
          /* non-installed contexts (http:// IP dev) simply run without */
        });
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- mount-time truth sync: no online/offline event fires on first paint
    setOnline(navigator.onLine);
    const onOnline = () => setOnline(true);
    const onOffline = () => setOnline(false);
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    return () => {
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
    };
  }, []);

  // Drain workers + a live queue-depth badge for the shell.
  useEffect(() => {
    if (user === null || farmId === null) return;
    // Read module state at every asynchronous edge. A closed-over React
    // user/farm from the previous effect is not a live authorization check.
    const scopes = () => {
      const current = currentRequestScope();
      return current?.actorScope === String(user.id) && current.farmScope === String(farmId) ? current : null;
    };
    // duties-09: the duty board reloads after the outbox, never before it.
    // The board no longer reloads itself when the signal returns (that read
    // landed before the queued duties were sent, so duties finished offline
    // came back as still to do); this reload follows a run that sent or had
    // refused a saved duty, and the run the returning signal started, even
    // one that failed. An idle poll reloads nothing.
    const refreshBoard = () => {
      void queryClient.invalidateQueries({ queryKey: TASK_BOARD_QUERY_KEY });
    };
    return startWorkerOutbox(scopes, (records, run?: OutboxRun) => {
      setOutbox({ scopeKey: `${user.id}:${farmId}`, records, error: false });
      if (run !== undefined && shouldRefreshBoardAfter(run)) refreshBoard();
    }, (trigger?: OutboxTrigger) => {
      setOutbox({ scopeKey: `${user.id}:${farmId}`, records: [], error: true });
      if (trigger === "online") refreshBoard();
    },
    // Rotation is an authentication prerequisite, not a rejection of the
    // saved duty. Keep receipts visible without converting pending work to
    // definitive 403 review receipts before the worker can rotate it.
    () => !user.must_change_password);
  }, [user, farmId, t, queryClient]);

  // Session gates: mirror the app shell's, aimed at the worker surface. PIN-only
  // workers hold no password, so a signed-out session belongs on the PIN pad
  // (/worker/login), not the manager's email/password form — the board page has the
  // same gate; both must point the same way.
  useEffect(() => {
    if (loading) return;
    if (user === null && pathname !== "/worker/login" && pathname !== "/worker/offline") {
      router.replace("/worker/login");
    }
  }, [loading, user, pathname, router]);

  if (loading) {
    return (
      <main className="flex min-h-dvh items-center justify-center">
        <p role="status" aria-live="polite" className="text-lg text-muted-foreground">
          {t("common.loading")}
        </p>
      </main>
    );
  }

  // These public pages own their own session transitions. Keep the same
  // parent element when setup commits its temporary manager: replacing it
  // with authenticated chrome would unmount the login page and trigger its
  // abandonment revocation before it can show the farm choices.
  if (user === null || pathname === "/worker/login" || pathname === "/worker/offline") {
    return (
      <div className="min-h-dvh">
        <header className="flex justify-end border-b bg-card px-3 py-2">
          <LanguageToggle />
        </header>
        {/* security-07: the worker is signed out on this tablet already; the
         * server learns of it once the tablet is back online. */}
        {user === null && pendingSignOut && (
          <p
            role="status"
            data-testid="worker-pending-revocation"
            className="flex items-center gap-2 border-b border-warning/40 bg-warning-tint px-4 py-3 text-base text-warning-tint-foreground"
          >
            <WifiOff aria-hidden className="size-5 shrink-0" />
            {t("worker.endShift.pendingRevocation")}
          </p>
        )}
        <main>{children}</main>
      </div>
    );
  }

  const farm = farms.find((f) => f.id === farmId);

  async function endShift() {
    const revocation = signOut();
    router.replace("/worker/login");
    await revocation;
  }

  /** The outbox is read only to say how many saved duties are unsent. Ending
   * the shift never depends on that read (security-10): a tablet that cannot
   * read it, or whose read has not answered within END_SHIFT_COUNT_WAIT_MS,
   * asks with the 'could not check' copy, and confirming signs out through
   * the same durable endShift. */
  async function requestEndShift() {
    const scope = currentRequestScope();
    if (scope === null) {
      // security-11: signed in, but the farm list did not load, so no farm
      // is selected and the saved duties cannot be counted. Ending the shift
      // deletes none of them: ask with the 'could not check' words, as for
      // an outbox the tablet cannot read.
      setEndShiftConfirmation({ count: null, scope: liveShiftEpochs() });
      return;
    }
    const counted = (async (): Promise<number | "failed"> => {
      try {
        const records = await readWorkerOutbox(scope);
        return records.filter((record) => record.state !== "sent").length;
      } catch {
        return "failed";
      }
    })();
    let wait: ReturnType<typeof setTimeout> | undefined;
    const unanswered = new Promise<"unanswered">((resolve) => {
      wait = setTimeout(() => resolve("unanswered"), END_SHIFT_COUNT_WAIT_MS);
    });
    const read = await Promise.race([counted, unanswered]);
    clearTimeout(wait);
    const live = currentRequestScope();
    if (live?.sessionEpoch !== scope.sessionEpoch || live.farmEpoch !== scope.farmEpoch) return;
    if (typeof read === "number") {
      if (read > 0) setEndShiftConfirmation({ count: read, scope });
      else await endShift();
      return;
    }
    // The shell's alert names a failed read (a slow one is not a failure);
    // the receipts already shown stay.
    if (read === "failed") {
      setOutbox((previous) => previous.scopeKey === scopeKey
        ? { ...previous, error: true }
        : { scopeKey, records: [], error: true });
    }
    setEndShiftConfirmation({ count: null, scope });
  }

  async function exportReceipts() {
    const scope = currentRequestScope();
    if (scope === null) return;
    try {
      const records = await readWorkerOutbox(scope);
      const legacyQuarantine = await readLegacyQueueQuarantine();
      const live = currentRequestScope();
      if (live?.sessionEpoch !== scope.sessionEpoch || live.farmEpoch !== scope.farmEpoch) return;
      const url = URL.createObjectURL(new Blob([JSON.stringify({
        version: 3,
        operations: records,
        legacy_quarantine: legacyQuarantine,
      }, null, 2)], { type: "application/json" }));
      const anchor = document.createElement("a"); anchor.href = url; anchor.download = "herdly-duty-receipts.json";
      anchor.click(); URL.revokeObjectURL(url);
    } catch { setOutbox({ scopeKey, records: receipts, error: true }); }
  }

  async function requestAcceptedCleanup() {
    const scope = currentRequestScope();
    if (scope === null || scope.actorScope !== String(user?.id) || scope.farmScope !== String(farmId) ||
      receiptActionFlight.current) return;
    receiptActionFlight.current = true; setReceiptActionBusy(true);
    try {
      const records = await readWorkerOutbox(scope);
      if (!ownsScope(scope)) return;
      const ids = records.filter((record) => record.state === "sent").map((record) => record.id);
      if (ids.length > 0) setAcceptedCleanupConfirmation({ ids, scope });
    } catch {
      if (ownsScope(scope)) toast.error(t("worker.receipts.clearAcceptedFailed"));
    } finally { receiptActionFlight.current = false; setReceiptActionBusy(false); }
  }

  async function confirmAcceptedCleanup() {
    const confirmation = acceptedCleanupConfirmation;
    if (confirmation === null || !ownsScope(confirmation.scope) || receiptActionFlight.current) return;
    receiptActionFlight.current = true; setReceiptActionBusy(true);
    try {
      const cleared = await clearAcceptedWorkerReceipts(confirmation.scope, confirmation.ids);
      if (!ownsScope(confirmation.scope)) return;
      setAcceptedCleanupConfirmation(null);
      const clearedIds = new Set(confirmation.ids);
      setOutbox((previous) => previous.scopeKey === `${confirmation.scope.actorScope}:${confirmation.scope.farmScope}`
        ? { ...previous, records: previous.records.filter((record) => !clearedIds.has(record.id)) }
        : previous);
      toast.success(t("worker.receipts.clearAcceptedSuccess", { count: cleared }));
    } catch {
      if (ownsScope(confirmation.scope)) toast.error(t("worker.receipts.clearAcceptedFailed"));
    } finally { receiptActionFlight.current = false; setReceiptActionBusy(false); }
  }

  async function approveOfflineDraft(record: WorkerOperation) {
    const scope = currentRequestScope();
    if (scope === null || draftApprovalFlight.current.has(record.id)) return;
    draftApprovalFlight.current.add(record.id);
    setDraftApprovalBusy((previous) => new Set(previous).add(record.id));
    try {
      const confirmed = await confirmOfflineWorkerDraft(scope, record.id);
      if (!ownsScope(scope)) return;
      if (!confirmed) throw new Error("Draft is no longer confirmable");
      setOutbox((previous) => previous.scopeKey === `${scope.actorScope}:${scope.farmScope}`
        ? { ...previous, records: previous.records.map((item) => item.id === record.id
          ? { ...item, state: "pending", reason: undefined, confirmedAt: Date.now() }
          : item) }
        : previous);
      toast.success(t("worker.receipts.offlineConfirmed"));
    } catch {
      if (ownsScope(scope)) toast.error(t("worker.receipts.offlineConfirmFailed"));
    } finally {
      draftApprovalFlight.current.delete(record.id);
      setDraftApprovalBusy((previous) => {
        const next = new Set(previous); next.delete(record.id); return next;
      });
    }
  }

  async function discardOfflineDraft(record: WorkerOperation) {
    const scope = currentRequestScope();
    if (scope === null || draftApprovalFlight.current.has(record.id)) return;
    draftApprovalFlight.current.add(record.id);
    setDraftApprovalBusy((previous) => new Set(previous).add(record.id));
    try {
      const discarded = await discardOfflineWorkerDraft(scope, record.id);
      if (!ownsScope(scope)) return;
      if (!discarded) throw new Error("Draft is no longer discardable");
      setOutbox((previous) => previous.scopeKey === `${scope.actorScope}:${scope.farmScope}`
        ? { ...previous, records: previous.records.filter((item) => item.id !== record.id) }
        : previous);
      toast.success(t("worker.receipts.offlineDiscarded"));
    } catch {
      if (ownsScope(scope)) toast.error(t("worker.receipts.offlineDiscardFailed"));
    } finally {
      draftApprovalFlight.current.delete(record.id);
      setDraftApprovalBusy((previous) => {
        const next = new Set(previous); next.delete(record.id); return next;
      });
    }
  }

  async function retryReviewReceipt(record: WorkerOperation) {
    const scope = currentRequestScope();
    if (scope === null || draftApprovalFlight.current.has(record.id)) return;
    draftApprovalFlight.current.add(record.id);
    setDraftApprovalBusy((previous) => new Set(previous).add(record.id));
    try {
      const retried = await resolveWorkerReviewReceipt(scope, record.id, "retry");
      if (!ownsScope(scope)) return;
      if (!retried) throw new Error("Receipt is no longer retryable");
      setOutbox((previous) => previous.scopeKey === `${scope.actorScope}:${scope.farmScope}`
        ? { ...previous, records: previous.records.map((item) => item.id === record.id
          ? {
              ...item,
              state: "pending",
              reason: undefined,
              status: undefined,
              settledAt: undefined,
              lastRetriedAt: Date.now(),
            }
          : item) }
        : previous);
      toast.success(t("worker.receipts.retrySuccess"));
    } catch {
      if (ownsScope(scope)) toast.error(t("worker.receipts.retryFailed"));
    } finally {
      draftApprovalFlight.current.delete(record.id);
      setDraftApprovalBusy((previous) => {
        const next = new Set(previous); next.delete(record.id); return next;
      });
    }
  }

  function requestReviewDismissal(record: WorkerOperation) {
    const scope = currentRequestScope();
    if (scope === null || draftApprovalBusy.has(record.id) ||
      record.actorScope !== scope.actorScope || record.farmScope !== scope.farmScope) return;
    setReviewDismissal({ record, scope });
  }

  async function confirmReviewDismissal() {
    const confirmation = reviewDismissal;
    if (confirmation === null || !ownsScope(confirmation.scope) ||
      draftApprovalFlight.current.has(confirmation.record.id)) return;
    draftApprovalFlight.current.add(confirmation.record.id);
    setDraftApprovalBusy((previous) => new Set(previous).add(confirmation.record.id));
    try {
      const dismissed = await resolveWorkerReviewReceipt(
        confirmation.scope,
        confirmation.record.id,
        "dismiss",
      );
      if (!ownsScope(confirmation.scope)) return;
      if (!dismissed) throw new Error("Receipt is no longer dismissible");
      setOutbox((previous) => previous.scopeKey ===
        `${confirmation.scope.actorScope}:${confirmation.scope.farmScope}`
        ? { ...previous, records: previous.records.filter((item) => item.id !== confirmation.record.id) }
        : previous);
      setReviewDismissal(null);
      toast.success(t("worker.receipts.dismissSuccess"));
    } catch {
      if (ownsScope(confirmation.scope)) toast.error(t("worker.receipts.dismissFailed"));
    } finally {
      draftApprovalFlight.current.delete(confirmation.record.id);
      setDraftApprovalBusy((previous) => {
        const next = new Set(previous); next.delete(confirmation.record.id); return next;
      });
    }
  }

  /** One saved duty in the panel, with the buttons its state calls for. */
  function renderReceipt(record: WorkerOperation) {
    const label = workerReceiptLabel(record);
    const state = RECEIPT_STATES[record.state] ?? RECEIPT_STATES.review;
    return <li key={record.id} className="space-y-1 rounded border p-3 text-sm" data-testid={`worker-receipt-${record.id}`}
      data-kind={label.kind ?? undefined} data-receipt-state={record.state}
      data-offline-draft={label.offlineDraft ? "true" : undefined}>
      {/* duties-11: the duty's name, Done or Skip, its due date and when it
       * was recorded, instead of 'Duty 4821'. */}
      <ReceiptSummary record={record} lineTestId={`worker-receipt-line-${record.id}`}
        metaTestId={`worker-receipt-meta-${record.id}`} />
      <div className="flex flex-wrap items-center gap-2">
        {/* Wraps instead of clipping: the Telugu state words are long. */}
        <StatusBadge status={state.status} className={RECEIPT_BADGE}>{t(state.label)}</StatusBadge>
        {label.offlineDraft &&
          <StatusBadge status={record.state === "review" ? "PENDING_REVIEW" : "PROCESSING"}
            className={RECEIPT_BADGE} data-testid={`worker-receipt-offline-${record.id}`}>
            {t("worker.receipts.recordedOffline")}
          </StatusBadge>}
      </div>
      {/* frontend-02: the board's toast said "tell the manager (E409)"; the
       * receipt keeps that code and the server's own words for the manager. */}
      {record.state === "review" && typeof record.status === "number" && record.detail &&
        <p className="break-words text-xs text-muted-foreground"
          data-testid={`worker-receipt-detail-${record.id}`}>
          E{record.status} · <span lang="en">{record.detail}</span>
        </p>}
      {record.state === "review" && record.reason === "offline-untrusted" &&
        <div className="mt-2 space-y-2">
          {/* duties-11: anyone holding the tablet during the shift could have
           * recorded it, so the worker confirms only their own. */}
          <p className="text-muted-foreground">{t("worker.receipts.offlineHelp")}</p>
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" className="h-11"
              data-testid={`worker-confirm-offline-${record.id}`}
              disabled={draftApprovalBusy.has(record.id)}
              onClick={() => void approveOfflineDraft(record)}>
              {t("worker.receipts.confirmOffline")}
            </Button>
            <Button variant="ghost" className="h-11"
              data-testid={`worker-discard-offline-${record.id}`}
              disabled={draftApprovalBusy.has(record.id)}
              onClick={() => void discardOfflineDraft(record)}>
              {t("worker.receipts.discardOffline")}
            </Button>
          </div>
        </div>}
      {record.state === "review" && record.reason !== "offline-untrusted" &&
        <div className="mt-2 space-y-2">
          <p className="text-muted-foreground">{t("worker.receipts.reviewHelp")}</p>
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" className="h-11"
              data-testid={`worker-retry-review-${record.id}`}
              disabled={draftApprovalBusy.has(record.id)}
              onClick={() => void retryReviewReceipt(record)}>
              {t("worker.receipts.retry")}
            </Button>
            <Button variant="ghost" className="h-11"
              data-testid={`worker-dismiss-review-${record.id}`}
              disabled={draftApprovalBusy.has(record.id)}
              onClick={() => requestReviewDismissal(record)}>
              {t("worker.receipts.dismiss")}
            </Button>
          </div>
        </div>}
    </li>;
  }

  return (
    <div className="min-h-dvh bg-background">
      <header className="sticky top-0 z-10 border-b bg-card px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <p className="text-xs text-muted-foreground">{farm?.name ?? t("worker.title")}</p>
            <p className="text-lg font-semibold" data-testid="worker-identity">
              {user.name ?? user.email}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <LanguageToggle />
            {user.must_change_password && (
              <AccountDialog name={user.name} email={user.email} passwordOnly />
            )}
            {!online && (
              <span className="inline-flex items-center gap-1 rounded-full border border-destructive/40 px-3 py-1 text-sm text-destructive">
                <WifiOff aria-hidden className="size-4" /> {t("worker.offlineBadge")}
              </span>
            )}
            {depth > 0 && (
              <span
                className="rounded-full bg-secondary px-3 py-1 text-sm"
                data-testid="worker-queue-depth"
              >
                {t("worker.queued", { count: depth })}
              </span>
            )}
            {reviewCount > 0 && <span className="rounded-full border border-destructive/40 px-3 py-1 text-sm text-destructive">{t("worker.receipts.reviewCount", { count: reviewCount })}</span>}
            {/* h-11: the worker surface's ≥44px touch floor — the default
             * h-9 left End shift at 36px. A non-empty
             * queue routes through the confirm dialog: the badge promised
             * "will send when online", so handing over with writes still
             * unsent must be an explicit choice. So does a queue the tablet
             * could not read (security-10): it asks, then signs out anyway. */}
            <Button
              variant="destructive"
              className="h-11"
              onClick={() => void requestEndShift()}
              data-testid="end-shift"
            >
              <LogOut aria-hidden /> {t("worker.endShift")}
            </Button>
          </div>
        </div>
        {/* On the duty board itself the board shows this failure in place of
         * the duties, with the tablet's large Retry (ui-bug-02-fu D2), so the
         * header leaves it out there: one alert, not two. The board's
         * change-password screen shows no duties, so it keeps this one. */}
        {!perms.loading && perms.isError &&
          !(pathname === "/worker" && !user.must_change_password) && (
          <ErrorState
            variant="inline"
            className="mt-2"
            title={t("common.somethingWentWrong")}
            onRetry={() => void perms.refetch()}
          />
        )}
      </header>
      <main id="main-content" className="mx-auto max-w-3xl space-y-6 p-4">
        {/* Set only when the tablet's storage failed under the shell's own
         * reads of the saved duties or the background send, never by a full
         * queue (security-10): the board says that one when a save fails. */}
        {storageError && <p role="alert" className="text-destructive">{t("worker.outboxUnreadable")}</p>}
        {/* duties-10: every saved duty still waiting to send or needing review
         * is listed first, oldest first, with its buttons; only the accepted
         * history is capped (the newest 20, then 'Show all'). The panel opens
         * by itself when a saved duty comes to need review. */}
        {receipts.length > 0 && <details
          className="rounded-lg border bg-card p-4"
          data-testid="worker-receipts-panel"
          open={receiptsPanel.open}
          onToggle={(event) => {
            // Take back into state only an opening or closing React did not
            // make, such as the browser's find-in-page opening the panel.
            const open = event.currentTarget.open;
            if (open !== receiptsPanel.open) {
              setReceiptsPanel((previous) => toggledWorkerReceiptsPanel(previous, scopeKey, open));
            }
          }}
        >
          <summary
            className="min-h-11 cursor-pointer font-semibold"
            onClick={(event) => {
              // The tap opens or closes the panel through its state, so the
              // element never differs from it.
              event.preventDefault();
              setReceiptsPanel((previous) => toggledWorkerReceiptsPanel(previous, scopeKey, !previous.open));
            }}
          >{t("worker.receipts.title")}</summary>
          <p className="my-2 text-sm text-muted-foreground">{t("worker.receipts.description")}</p>
          <div className="space-y-4" data-testid="worker-receipts">
            {receiptsList.needsAction.length > 0 && <div className="space-y-2">
              <p id="worker-receipts-needs-action-label" className="font-semibold">
                {t("worker.receipts.needsAction")}
              </p>
              <ul className="space-y-2" data-testid="worker-receipts-needs-action"
                aria-labelledby="worker-receipts-needs-action-label">
                {receiptsList.needsAction.map(renderReceipt)}
              </ul>
            </div>}
            {receiptsList.accepted.length > 0 && <div className="space-y-2">
              <p id="worker-receipts-accepted-label" className="font-semibold">
                {t("worker.receipts.acceptedList")}
              </p>
              <ul className="space-y-2" data-testid="worker-receipts-accepted"
                aria-labelledby="worker-receipts-accepted-label">
                {receiptsList.accepted.map(renderReceipt)}
              </ul>
              {receiptsList.acceptedTotal > receiptsList.accepted.length && <Button variant="outline"
                className="h-11" data-testid="worker-receipts-show-all-accepted"
                onClick={() => setReceiptsPanel((previous) => allAcceptedWorkerReceiptsPanel(previous, scopeKey))}>
                {t("worker.receipts.showAllAccepted", { count: receiptsList.acceptedTotal })}
              </Button>}
            </div>}
          </div>
          <div className="mt-3 flex flex-wrap gap-3">
            <Button variant="outline" className="h-11" onClick={() => void exportReceipts()}>{t("worker.receipts.export")}</Button>
            {receipts.some((record) => record.state === "sent") && <Button variant="outline" className="h-11"
              data-testid="worker-clear-accepted" disabled={receiptActionBusy} onClick={() => void requestAcceptedCleanup()}>
              {t("worker.receipts.clearAccepted")}
            </Button>}
          </div>
        </details>}
        {/* duties-09: each duty card shows its saved state from these. */}
        <WorkerOutboxContext.Provider value={outboxView}>{children}</WorkerOutboxContext.Provider>
      </main>
      <Dialog
        open={endShiftDialog !== null}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) setEndShiftConfirmation(null);
        }}
      >
        <DialogContent role="alertdialog">
          <DialogHeader>
            {/* security-10: a count the tablet could not read is never shown
             * as a number, and the title does not claim unsent duties. */}
            <DialogTitle>
              {t(endShiftDialog?.count === null
                ? "worker.endShiftConfirm.title_unknown"
                : "worker.endShiftConfirm.title")}
            </DialogTitle>
            <DialogDescription>
              {endShiftDialog?.count === null
                ? t("worker.endShiftConfirm.description_unknown")
                : t(
                  endShiftDialog?.count === 1
                    ? "worker.endShiftConfirm.description_one"
                    : "worker.endShiftConfirm.description_many",
                  { count: endShiftDialog?.count ?? 0 },
                )}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              className="h-11"
              onClick={() => setEndShiftConfirmation(null)}
              data-testid="end-shift-cancel"
            >
              {t("common.cancel")}
            </Button>
            <Button
              variant="destructive"
              className="h-11"
              onClick={() => {
                if (endShiftConfirmation !== null &&
                  sameShift(liveShiftEpochs(), endShiftConfirmation.scope)) void endShift();
                setEndShiftConfirmation(null);
              }}
              data-testid="end-shift-confirm"
            >
              {t("worker.endShiftConfirm.confirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog open={cleanupConfirmation !== null} onOpenChange={(open) => {
        if (!open && !receiptActionFlight.current) setAcceptedCleanupConfirmation(null);
      }}>
        <DialogContent role="alertdialog">
          <DialogHeader>
            <DialogTitle>{t("worker.receipts.clearAcceptedTitle")}</DialogTitle>
            <DialogDescription>{t("worker.receipts.clearAcceptedDescription", { count: cleanupConfirmation?.ids.length ?? 0 })}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" className="h-11" disabled={receiptActionBusy}
              data-testid="worker-clear-accepted-cancel" onClick={() => setAcceptedCleanupConfirmation(null)}>{t("common.cancel")}</Button>
            <Button variant="destructive" className="h-11" disabled={receiptActionBusy}
              data-testid="worker-clear-accepted-confirm" onClick={() => void confirmAcceptedCleanup()}>{t("worker.receipts.clearAcceptedConfirm")}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog open={dismissalConfirmation !== null} onOpenChange={(open) => {
        if (!open && (dismissalConfirmation === null ||
          !draftApprovalBusy.has(dismissalConfirmation.record.id))) setReviewDismissal(null);
      }}>
        <DialogContent role="alertdialog">
          <DialogHeader>
            <DialogTitle>{t("worker.receipts.dismissTitle")}</DialogTitle>
            {/* duties-11: the question names the duty as the panel does (it
             * used to say 'Duty 4821'), and a screen reader hears it with the
             * question. */}
            <DialogDescription render={<div />} className="space-y-2">
              {dismissalConfirmation !== null &&
                <div className="space-y-1 rounded border p-3 text-sm text-foreground"
                  data-testid="worker-dismiss-review-duty">
                  <ReceiptSummary record={dismissalConfirmation.record}
                    lineTestId="worker-dismiss-review-duty-line" metaTestId="worker-dismiss-review-duty-meta" />
                </div>}
              <p>{t("worker.receipts.dismissDescription")}</p>
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" className="h-11"
              disabled={dismissalConfirmation !== null && draftApprovalBusy.has(dismissalConfirmation.record.id)}
              data-testid="worker-dismiss-review-cancel" onClick={() => setReviewDismissal(null)}>
              {t("common.cancel")}
            </Button>
            <Button variant="destructive" className="h-11"
              disabled={dismissalConfirmation !== null && draftApprovalBusy.has(dismissalConfirmation.record.id)}
              data-testid="worker-dismiss-review-confirm" onClick={() => void confirmReviewDismissal()}>
              {t("worker.receipts.dismissConfirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

export default function WorkerLayout({ children }: { children: ReactNode }) {
  // The login page renders inside the shell too (big-type name list), but the
  // shell's session chrome hides itself when signed out.
  return <WorkerShell>{children}</WorkerShell>;
}
