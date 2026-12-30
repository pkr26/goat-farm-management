"use client";

/**
 * Worker tablet duty board.
 *
 * Today + overdue duties as large cards with ≥44px targets. Completion is
 * offline-aware: persist each logical action before sending it and keep the
 * same Idempotency-Key across retries until the server acknowledges it. A duty
 * that closes only through its record form (TaskOut.requires_form, duties-05)
 * has no Done or Skip: one large Record button deep-links to its form with
 * ?returnTo=/worker. A duty the verifier sent back shows the verifier's note
 * (duties-07), and each card shows what the tablet holds for it, from the
 * worker shell's saved duties (duties-09).
 */

import { AlertTriangle, Check, ClipboardList, ExternalLink, KeyRound, TriangleAlert, WifiOff, X } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { toast } from "@/lib/toast";

import { listTasksApiTasksGet, useListTasksApiTasksGet } from "@/api/generated/endpoints";
import type { ListTasksApiTasksGetParams, TaskOut } from "@/api/generated/models";
import { EmptyState } from "@/components/empty-state";
import { ErrorState } from "@/components/error-state";
import { PageHeader } from "@/components/page-header";
import { SentBackBadge, SentBackNote } from "@/components/sent-back-note";
import { StatusBadge } from "@/components/status-badge";
import { WorkerFarmsUnavailable } from "@/components/worker-farms-unavailable";
import { Button, buttonVariants } from "@/components/ui/button";
import { apiFetch, ApiError, currentRequestScope } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { farmToday, formatDate, formatFarmDateTime } from "@/lib/format";
import { randomIdempotencyKey } from "@/lib/idempotent-request";
import { useLanguage, useT, type MessageKey } from "@/lib/i18n";
import {
  OutboxReviewRequiredError,
  persistWorkerOperation,
  retryWorkerReviewReceiptFor,
  settleWorkerOperation,
  workerActionBody,
  type WorkerOperation,
} from "@/lib/worker-outbox";
import { withReturnTo } from "@/lib/permission-navigation";
import {
  isWeighingNeedsWeightsRefusal,
  mapServerError,
  mapWorkerServerError,
} from "@/lib/server-error-phrases";
import {
  permittedTaskActionPath,
  taskRequiresForm,
  taskSkipUnavailable,
} from "@/lib/task-action-access";
import { applyOptimisticTaskPatch } from "@/lib/task-optimistic";
import { resolveTaskTitle } from "@/lib/task-title";
import { recordLinkLabelKey, treatmentHintKey } from "@/lib/task-treatment";
import { usePermissions, type PermissionsState } from "@/lib/use-permissions";
import { cn, safeAppPath } from "@/lib/utils";
import { saveOfflineShift } from "@/lib/worker-offline-shift";
import {
  dutyOutboxStates,
  useWorkerOutboxRecords,
  type DutyOutboxState,
} from "@/lib/worker-outbox-context";
import { useQueryClient } from "@tanstack/react-query";

/** duties-fu-03: the review receipt a weighing round's "no weights yet" 409
 *  leaves. It is the one refusal whose tablet sentence says to tap Done again
 *  (worker.weighingNeedsWeights), so Done on that duty retries it. */
function isWeighingRefusalReceipt(receipt: WorkerOperation): boolean {
  return receipt.status === 409 && receipt.reason === "conflict" &&
    typeof receipt.detail === "string" && isWeighingNeedsWeightsRefusal(receipt.detail);
}

/** duties-05 (UI-012): a form duty's button names the job (WCAG 2.2 SC 2.4.6,
 * labels describe the purpose). "Open form" said nothing about the job, and
 * its Telugu also read as "Open farm" (UI-073). A form duty of any other kind
 * says "Record details" (worker.openForm, the glossary's recordDetails). */
const RECORD_LABELS: Partial<Record<TaskOut["category"], MessageKey>> = {
  VACCINE: "worker.recordVaccination",
  DEWORMING: "worker.recordDeworming",
  ULTRASOUND: "worker.recordScan",
  KIDDING_DUE: "worker.recordKidding",
  // medicine-fu-01: the one spraying duty that closes through its page is
  // the tick recheck (its goats' counts).
  SPRAYING: "worker.recordTickCount",
};

function recordLabel(category: TaskOut["category"]): MessageKey {
  return RECORD_LABELS[category] ?? "worker.openForm";
}

/** duties-09: each saved state's badge on the duty card: its words and its
 * tone (a StatusBadge status). */
const OUTBOX_BADGES: Record<DutyOutboxState["kind"], { label: MessageKey; status: string }> = {
  pending: { label: "worker.card.saved", status: "PROCESSING" },
  review: { label: "worker.card.needsReview", status: "PENDING_REVIEW" },
  sent: { label: "worker.card.sent", status: "DONE" },
};

type BoardResponse = Awaited<ReturnType<typeof listTasksApiTasksGet>>;

/** duties-09: the board's answer carries the moment its server read started,
 * so a card can tell a duty sent after that read (the list may still show
 * it as to do) from one sent before it (the list already knows). */
const READ_STARTED_AT = "readStartedAt";

async function readBoard(params: ListTasksApiTasksGetParams, signal: AbortSignal): Promise<BoardResponse> {
  const startedAt = Date.now();
  const response = await listTasksApiTasksGet(params, { signal });
  return Object.assign(response, { [READ_STARTED_AT]: startedAt });
}

/** When the server read behind this board answer started; an answer the
 * board did not read itself (none today) counts from when it arrived. */
function boardReadStartedAt(data: BoardResponse | undefined, arrivedAt: number): number {
  const startedAt = (data as Record<string, unknown> | undefined)?.[READ_STARTED_AT];
  return typeof startedAt === "number" && Number.isFinite(startedAt) ? startedAt : arrivedAt;
}

export function DutyCard({
  task,
  canComplete,
  canOpenAction,
  staleBoard,
  busy,
  outbox,
  onComplete,
  onSkip,
}: {
  task: TaskOut;
  canComplete: boolean;
  canOpenAction: (permission: string) => boolean;
  staleBoard: boolean;
  busy: boolean;
  /** duties-09: what this tablet holds for the duty (none: undefined). */
  outbox?: DutyOutboxState;
  onComplete: (task: TaskOut) => void;
  onSkip: (task: TaskOut) => void;
}) {
  const t = useT();
  const { language } = useLanguage();
  const actionPath = permittedTaskActionPath(task.action_url, canOpenAction);
  // medicine-register: a duty that treats with no record form of its own
  // (FAMACHA, external parasites, the litter checks, the liver tonic) links
  // the health record with its type preset; Done still closes the duty.
  const treatmentPath =
    task.status === "PENDING" ? permittedTaskActionPath(task.treatment_record_url, canOpenAction) : null;
  // duties-05: a vaccination, deworming, pregnancy scan or kidding duty closes
  // only through its record form. The server refuses a bare Done for it (and
  // offline the tablet used to say "Saved" while no health record or
  // withdrawal date was ever written), and its skips go through the manager
  // board with a typed reason: no Done and no Skip here, only the Record
  // button, or a sentence saying why there is none.
  const requiresForm = taskRequiresForm(task);
  // Generated linked duties (purchase pickups, ultrasounds, weaning or moving a
  // specific animal) answer a bare skip with a definitive refusal server-side — the
  // manager board hides Skip for exactly these (taskSkipUnavailable); offering it here
  // only recorded a write the server would refuse.
  const skippable = !taskSkipUnavailable(task);
  // The farm's calendar day, not UTC: in the IST 00:00–05:30 window the UTC date is
  // still yesterday and every duty due then lost its overdue badge.
  const overdue = task.due_date < farmToday();
  // duties-09: a duty sent after the board was read is shown as done until
  // the board's reload arrives: no actions, and no sent-back note it already
  // answered. A duty saved on the tablet and waiting to send, or one needing
  // review, keeps its card but locks Done and Skip: a second tap used to
  // save a second action with a new key, which the server refused ('Task is
  // not pending') into a new review receipt, and the work could be done
  // twice. The weighing round refused for missing weights keeps its Done:
  // its sentence tells the Mover to tap Done again (duties-fu-03), and that
  // tap retries the saved Done itself.
  const shownDone = outbox?.kind === "sent";
  const locked = outbox?.kind === "pending" || (outbox?.kind === "review" && !outbox.retryable);
  // duties-07: a duty the verifier sent back is PENDING again with the
  // verifier's reason (the database clears it once the duty moves on).
  const sentBackNote = task.status === "PENDING" && task.verification_note && !shownDone
    ? task.verification_note : null;
  const outboxBadge = outbox !== undefined ? OUTBOX_BADGES[outbox.kind] : null;

  return (
    <li
      className="space-y-3 rounded-xl border bg-card p-4 shadow-xs"
      data-testid={`worker-duty-${task.id}`}
      data-outbox-state={outbox?.kind}
      data-sent-back={sentBackNote !== null ? "true" : undefined}
    >
      <div className="flex items-start justify-between gap-2">
        {/* Auto-generated duties carry title_key/title_args — render them in
         * the worker's language, falling back to the payload's English title. */}
        <p className="text-lg font-medium leading-snug">{resolveTaskTitle(task, language)}</p>
        {overdue ? (
          <StatusBadge status="ERROR">
            <AlertTriangle aria-hidden className="size-4" />
            <span className="sr-only">{t("worker.overdueSection")}</span>
          </StatusBadge>
        ) : null}
      </div>
      {sentBackNote !== null || outboxBadge !== null ? (
        <div className="flex flex-wrap items-center gap-2">
          {sentBackNote !== null ? <SentBackBadge testId={`sent-back-badge-${task.id}`} /> : null}
          {outboxBadge !== null ? (
            <StatusBadge
              status={outboxBadge.status}
              className="h-auto min-h-6 text-sm"
              data-testid={`worker-duty-outbox-${task.id}`}
            >
              {shownDone ? <Check aria-hidden /> : null}
              {t(outboxBadge.label)}
            </StatusBadge>
          ) : null}
        </div>
      ) : null}
      {sentBackNote !== null ? <SentBackNote note={sentBackNote} testId={`sent-back-${task.id}`} /> : null}
      <p className="text-sm text-muted-foreground">{formatDate(task.due_date)}</p>
      <div className="flex flex-wrap gap-2 pt-1">
        {shownDone ? null : requiresForm ? (
          actionPath !== null ? (
            <Link
              href={withReturnTo(actionPath, "/worker")}
              className={cn(
                buttonVariants({ size: "lg" }),
                // Full card width, and a second line for a long Telugu label
                // instead of running off the card (cn lets these replace the
                // lg size's fixed height and no-wrap).
                "h-auto min-h-11 w-full whitespace-normal py-2 text-center",
              )}
              data-testid={`open-form-${task.id}`}
            >
              <ExternalLink aria-hidden /> {t(recordLabel(task.category))}
            </Link>
          ) : (
            // Not permitted to record the form (it needs the module's manage
            // permission), or no usable link at all: say which.
            <p className="text-sm text-muted-foreground" data-testid={`form-hint-${task.id}`}>
              {t(safeAppPath(task.action_url) !== null ? "tasks.formUnavailable" : "tasks.formNoLink")}
            </p>
          )
        ) : canComplete && task.status === "PENDING" ? (
          <>
            <Button
              size="lg"
              className="min-h-11"
              disabled={busy || locked}
              onClick={() => onComplete(task)}
              data-testid={`complete-${task.id}`}
            >
              <Check aria-hidden /> {t("worker.complete")}
              {staleBoard ? (
                <span className="sr-only"> — {t("worker.staleActionSuffix")}</span>
              ) : null}
            </Button>
            {skippable ? (
              <Button
                size="lg"
                variant="outline"
                className="min-h-11"
                disabled={busy || locked}
                onClick={() => onSkip(task)}
                data-testid={`skip-${task.id}`}
              >
                <X aria-hidden /> {t("worker.skip")}
                {staleBoard ? (
                  <span className="sr-only"> — {t("worker.staleActionSuffix")}</span>
                ) : null}
              </Button>
            ) : null}
            {treatmentPath !== null ? (
              <Link
                href={withReturnTo(treatmentPath, "/worker")}
                className={cn(
                  buttonVariants({ size: "lg", variant: "outline" }),
                  "h-auto min-h-11 whitespace-normal py-2 text-center",
                )}
                data-testid={`treat-${task.id}`}
              >
                <ExternalLink aria-hidden /> {t(recordLinkLabelKey(treatmentPath, "worker"))}
              </Link>
            ) : null}
          </>
        ) : null}
      </div>
      {treatmentPath !== null && !shownDone && !requiresForm ? (
        <p className="text-sm text-muted-foreground" data-testid={`treat-hint-${task.id}`}>
          {t(treatmentHintKey(task))}
        </p>
      ) : null}
    </li>
  );
}

/**
 * A board that failed to load (UI-069): never the "no duties" state, and
 * never advice the worker cannot act on. When the server answered, the
 * signal is fine: the failure says what the server said and to tell the
 * manager if Retry keeps failing (ui-bug-02-fu R1). A request that never
 * reached the server, or a tablet that is offline, keeps the no-signal icon
 * and "Check the signal".
 *
 * A 401 is not "the server answered": api-client retries every 401 after a
 * token refresh, and a refresh the server refused signs the tablet out
 * (this board unmounts). A 401 that reaches here therefore means the
 * refresh never got through (a dropped signal, the "unavailable" outcome):
 * the session is still held and Retry works once the signal is back, so
 * "Your session ended — sign in again" would send the worker to a PIN
 * sign-in that cannot work offline.
 */
function BoardLoadFailure({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  const t = useT();
  const online = typeof navigator === "undefined" || navigator.onLine;
  if (error instanceof ApiError && error.status !== 401 && online) {
    return (
      <ErrorState
        icon={TriangleAlert}
        title={t("worker.loadFailed.title")}
        description={
          <>
            <span className="block">{mapServerError(t, error.detail, error.status, error.code, error)}</span>
            <span className="block">{t("worker.loadFailed.server")}</span>
          </>
        }
        onRetry={onRetry}
        retrySize="large"
      />
    );
  }
  return (
    <ErrorState
      icon={WifiOff}
      title={t("worker.loadFailed.title")}
      description={t("worker.loadFailed.description")}
      onRetry={onRetry}
      retrySize="large"
    />
  );
}

function WorkerBoardContent({ perms }: { perms: PermissionsState }) {
  const t = useT();
  const { language } = useLanguage();
  const { user, farmId, farms } = useAuth();
  const queryClient = useQueryClient();
  const [busyIds, setBusyIds] = useState<ReadonlySet<number>>(() => new Set<number>());
  const allowed = perms.can("tasks.view");

  const taskListParams: ListTasksApiTasksGetParams = {
      // The board must never silently drop duties: fetch up to the server cap and
      // surface the "and N more" note below when the totals say more exist.
      active_limit: 200,
      today_offset: 0,
      overdue_offset: 0,
      view: "worker",
  };
  const query = useListTasksApiTasksGet(
    taskListParams,
    {
      query: {
        enabled: allowed,
        refetchOnWindowFocus: true,
        // duties-09: never reload the board the moment the signal returns.
        // That read landed before the worker shell's outbox had sent the
        // duties finished offline, so they came back as still to do. The
        // shell reloads the board after its outbox run (worker/layout.tsx).
        refetchOnReconnect: false,
        queryFn: ({ signal }) => readBoard(taskListParams, signal),
      },
    },
  );
  const payload = query.data?.status === 200 ? query.data.data : undefined;
  const staleBoard = query.isError && payload !== undefined;
  const canComplete = perms.can("tasks.complete");
  // duties-09: what this tablet holds for each duty, from the worker shell.
  const outboxRecords = useWorkerOutboxRecords();
  const readStartedAt = boardReadStartedAt(query.data, query.dataUpdatedAt);
  const outboxStates = useMemo(
    () => dutyOutboxStates(outboxRecords, readStartedAt, isWeighingRefusalReceipt),
    [outboxRecords, readStartedAt],
  );
  useEffect(() => {
    const scope = currentRequestScope();
    const farm = farms.find((item) => item.id === farmId);
    if (!payload || query.isError || !navigator.onLine || !user || !farm ||
      scope?.actorScope !== String(user.id) || scope.farmScope !== String(farmId)) return;
    const tasks = [...payload.overdue, ...payload.today].map((task) => ({
      id: task.id, title: resolveTaskTitle(task, language), dueDate: task.due_date,
      // duties-05: the same rule as the card; a form duty needs its form and
      // a signal (worker.offlineShift.formOnline).
      canComplete: canComplete && task.status === "PENDING" && !taskRequiresForm(task),
      canSkip: canComplete && task.status === "PENDING" && !taskSkipUnavailable(task) &&
        !taskRequiresForm(task),
      // duties-07: the verifier's reason travels with a sent-back duty, so
      // the offline page shows it too.
      ...(task.status === "PENDING" && task.verification_note
        ? { sentBackNote: task.verification_note } : {}),
    }));
    void saveOfflineShift({ actorScope: scope.actorScope, farmScope: scope.farmScope,
      workerName: user.name ?? t("worker.title"), farmName: farm.name, tasks,
    }).catch(() => {});
  }, [payload, query.isError, user, farmId, farms, canComplete, language, t]);

  // Permissions that have not answered are not "no duty access"
  // (ui-bug-02-fu D2): usePermissions gives an empty set while they load,
  // while the read waits for the signal and after it failed, and the advice
  // to ask a manager replaced the whole board, today's vaccination duty
  // included, whenever a reconnect's permissions read failed or paused. The
  // worker shell leaves this failure to the board on /worker, so it is one
  // alert, with the tablet's large Retry.
  const loadingLine = (
    <div className="space-y-6">
      <PageHeader title={t("worker.title")} description={t("worker.description")} />
      <p role="status" aria-live="polite" className="text-muted-foreground">
        {t("common.loading")}
      </p>
    </div>
  );
  if (perms.loading) return loadingLine;
  if (perms.isError || perms.waitingForNetwork) {
    // A read paused for the signal has no error: it shows the no-signal
    // failure, and TanStack resumes it by itself when the signal returns.
    return (
      <div className="space-y-6">
        <PageHeader title={t("worker.title")} description={t("worker.description")} />
        <BoardLoadFailure
          error={perms.isError ? perms.error : null}
          onRetry={() => void perms.refetch()}
        />
      </div>
    );
  }
  if (!perms.answered) return loadingLine;
  if (!allowed) {
    // The tablet HAS a farm — this account simply lacks tasks.view. The old "No farm on
    // this tablet" copy sent workers re-pinning a healthy tablet instead of asking for
    // access.
    return (
      <EmptyState
        icon={ClipboardList}
        title={t("worker.noPermission.title")}
        description={t("worker.noPermission.description")}
      />
    );
  }

  /** One keyed duty mutation with offline fallback. */
  async function runDutyMutation(task: TaskOut, kind: "complete" | "skip") {
    // duties-05: never save a Done for a duty that closes only through its
    // record form: the server refuses it for certain, and with no signal the
    // tablet would have said "Saved" for a vaccination nobody recorded. Its
    // skip needs the duty board's typed reason, so the tablet saves none
    // either. Refused before the outbox write and the optimistic strike, so
    // the device acknowledges nothing; the card offers neither action.
    if (taskRequiresForm(task)) {
      toast.error(t("worker.formRequired"), { scope: `task:${task.id}` });
      return;
    }
    if (user === null || farmId === null) return;
    const requestScope = currentRequestScope();
    if (requestScope === null) return;
    const farmScope = captureFarmScope();
    const path = `/api/tasks/${task.id}/${kind}`;
    // NOT crypto.randomUUID(): that exists only in secure contexts, and this shell
    // explicitly serves plain-http tablet origins — the direct call threw before the
    // try block, so Complete/Skip silently no-opped. The helper falls back to
    // getRandomValues.
    const idempotencyKey = randomIdempotencyKey();
    // ui-bug-02-fu: this duty's toasts share one scope, so its refusal closes
    // once Done or Skip on THIS duty goes through (or is saved to send), while
    // Done on another duty leaves it on screen.
    const scope = `task:${task.id}`;
    // The skip reason is user-authored content (like a typed reason): persist it in the
    // device's language rather than a fixed English string. duties-02: the body also
    // carries the moment of this tap, so a Done or Skip that reaches the server the
    // next day is dated when the worker did the work.
    const body = workerActionBody(
      kind, new Date(), kind === "skip" ? t("worker.skipReason") : undefined,
    );
    const rollback = applyOptimisticTaskPatch(
      queryClient,
      task.id,
      kind === "complete" ? { status: "DONE" } : { status: "SKIPPED" },
    );
    // A Set, not a single slot: overwriting one busy id used to re-enable another
    // card's Complete/Skip mid-flight, so a second tap fired a fresh idempotency key
    // and the server's pending check answered a spurious 409 toast right after a
    // success.
    setBusyIds((prev) => new Set(prev).add(task.id));
    let operation: WorkerOperation | null = null;
    try {
      // Save before the first network attempt: a response lost during a
      // reload or handover must still have the original replay key.
      // duties-11: with the duty's label as this card shows it, kept on the
      // tablet for the saved-duties panel and never sent.
      operation = await persistWorkerOperation(path, body, {
        actorScope: String(user.id), farmScope: String(farmId),
      }, {
        key: idempotencyKey,
        display: { title: resolveTaskTitle(task, language), dueDate: task.due_date, animalTag: task.animal_tag },
      }).catch(async (error: unknown) => {
        // duties-fu-03: a Done the server refused because the weighing round
        // has no weights yet is kept as a review receipt, and a receipt makes
        // the outbox refuse a fresh Done on this duty. The tablet's sentence
        // tells the Mover to tap Done again once the manager has entered the
        // weigh sheet, so that tap retries the saved Done itself, with its
        // original Idempotency-Key ("Retry saved action" from the card). Any
        // other receipt still needs review first.
        if (kind === "complete" && error instanceof OutboxReviewRequiredError) {
          const retried = await retryWorkerReviewReceiptFor(
            requestScope, path, isWeighingRefusalReceipt,
          );
          if (retried !== null) return retried;
        }
        throw error;
      });
      // The saved action's own body, not this tap's: a second tap (or the
      // weighing round's retry) gets back the action saved first, whose key
      // was sent with that body and its moment (duties-02).
      await apiFetch(path, {
        method: "POST",
        body: operation.body ?? undefined,
        headers: { "Idempotency-Key": operation.idempotencyKey },
      }, requestScope);
      await settleWorkerOperation(operation.id, "sent");
      // Fence the SUCCESS path too, not just the catch: after a farm-scope change
      // (end-shift/farm switch) mid-flight, toasting "Marked done." and refetching the
      // board under the new scope violates the fence contract every other write surface
      // follows. The write itself is safe (it carried the captured X-Farm-Id).
      if (farmScope()) {
        if (kind === "complete") toast.success(t("worker.completedToast"), { scope });
        else toast.success(t("worker.skippedToast"), { scope });
        await query.refetch();
      }
    } catch (error) {
      // Guard BEFORE any rollback: after a farm-scope change (farm switch, end-shift)
      // the board cache was cleared, and restoring the pre-patch snapshots would
      // resurrect the old scope's rows.
      if (!farmScope()) {
        // The write is deliberately discarded with the old scope — say so instead of
        // vanishing with the strike-through.
        return;
      }
      if (operation === null) {
        rollback(); toast.error(t(error instanceof OutboxReviewRequiredError ? "worker.receipts.review" : "worker.queueFull"), { scope });
      } else if (error instanceof ApiError && error.status >= 400 && error.status < 500 &&
        ![401, 408, 429].includes(error.status)) {
        // The server's own words stay on the review receipt for the manager.
        await settleWorkerOperation(
          operation.id, "review", error.status === 409 ? "conflict" : "rejected", error.status,
          error.detail,
        );
        rollback();
        // Route the server's answer through the worker's error mapper — the common
        // duty rejections ("Task is not pending", "not due yet", …) and the reasons
        // the server names have Telugu sentences, and this Telugu-first surface never
        // renders raw English prose: an answer it has no sentence for reads "Not
        // saved — tell the manager (E409)" (frontend-02, UI-025).
        // duties-fu-03: the weighing round refused for missing weights. The
        // shared sentence says to open each animal (no animal pages here) or to
        // skip (one tap here, with a fixed reason, and the weigh sheet is never
        // entered), so the tablet says to hand the sheet to the manager and
        // tap Done again once it is entered; that Done retries this receipt
        // (see the persist step above).
        toast.error(
          isWeighingNeedsWeightsRefusal(error.detail)
            ? t("worker.weighingNeedsWeights")
            : mapWorkerServerError(t, error.detail, error.status, error.code, error),
          { scope },
        );
        // duties-09: the rollback restores the card the board last read,
        // which the refusal just proved stale ('Task is not pending': someone
        // already closed it). Reload the board so the card shows the server's
        // answer instead of an actionable duty that is already done.
        void query.refetch();
      } else toast.info(t("worker.queuedToast"), { scope });
    } finally {
      setBusyIds((prev) => {
        const next = new Set(prev);
        next.delete(task.id);
        return next;
      });
    }
  }

  const overdue = payload?.overdue ?? [];
  const today = payload?.today ?? [];
  // Duties past the fetched page must surface as a count, never vanish silently.
  const overdueTotal = payload?.overdue_total;
  const todayTotal = payload?.today_total;
  const overdueTotalKnown = typeof overdueTotal === "number" &&
    Number.isSafeInteger(overdueTotal) && overdueTotal >= 0;
  const todayTotalKnown = typeof todayTotal === "number" &&
    Number.isSafeInteger(todayTotal) && todayTotal >= 0;
  const overdueHidden = overdueTotalKnown ? Math.max(0, overdueTotal - overdue.length) : 0;
  const todayHidden = todayTotalKnown ? Math.max(0, todayTotal - today.length) : 0;
  const hiddenSum = overdueHidden + todayHidden;
  const hiddenSumKnown = Number.isSafeInteger(hiddenSum);
  const totalsUncertain = !overdueTotalKnown || !todayTotalKnown || !hiddenSumKnown;
  // Keep a safely representable lower bound when the complete count is uncertain.
  const hiddenDuties = hiddenSumKnown ? hiddenSum : Math.max(overdueHidden, todayHidden);
  const lastChecked = query.dataUpdatedAt > 0
    ? formatFarmDateTime(new Date(query.dataUpdatedAt).toISOString())
    : "—";

  return (
    <div className="space-y-6">
      <PageHeader title={t("worker.title")} description={t("worker.description")} />
      {staleBoard ? (
        <div
          role="alert"
          className="flex flex-col gap-3 rounded-xl border border-warning/50 bg-warning-tint p-4 text-sm text-warning-tint-foreground sm:flex-row sm:items-center sm:justify-between"
        >
          <p>{t("worker.staleBoard", { date: lastChecked })}</p>
          <Button
            variant="outline"
            size="lg"
            className="min-h-11 shrink-0"
            onClick={() => void query.refetch()}
          >
            {t("common.retry")}
          </Button>
        </div>
      ) : null}
      {query.isPending ? (
        <p role="status" aria-live="polite" className="text-muted-foreground">
          {t("common.loading")}
        </p>
      ) : !payload ? (
        // A failed board must never pass for "no duties" (UI-069): its own
        // title, an icon that says why and the tablet's large Retry.
        <BoardLoadFailure error={query.error} onRetry={() => void query.refetch()} />
      ) : overdue.length + today.length === 0 ? (
        <EmptyState
          icon={ClipboardList}
          title={t("worker.empty.title")}
          description={t("worker.empty.description")}
        />
      ) : (
        <>
          {overdue.length > 0 && (
            <section className="space-y-3" aria-labelledby="worker-overdue">
              <h2 id="worker-overdue" className="text-lg font-semibold text-destructive">
                {t("worker.overdueSection")} ({overdue.length})
              </h2>
              <ul className="space-y-3">
                {overdue.map((task) => (
                  <DutyCard
                    key={task.id}
                    task={task}
                    canComplete={canComplete}
                    canOpenAction={perms.can}
                    staleBoard={staleBoard}
                    busy={busyIds.has(task.id)}
                    outbox={outboxStates.get(task.id)}
                    onComplete={(tk) => void runDutyMutation(tk, "complete")}
                    onSkip={(tk) => void runDutyMutation(tk, "skip")}
                  />
                ))}
              </ul>
            </section>
          )}
          {today.length > 0 && (
            <section className="space-y-3" aria-labelledby="worker-today">
              <h2 id="worker-today" className="text-lg font-semibold">
                {t("worker.todaySection")} ({today.length})
              </h2>
              <ul className="space-y-3">
                {today.map((task) => (
                  <DutyCard
                    key={task.id}
                    task={task}
                    canComplete={canComplete}
                    canOpenAction={perms.can}
                    staleBoard={staleBoard}
                    busy={busyIds.has(task.id)}
                    outbox={outboxStates.get(task.id)}
                    onComplete={(tk) => void runDutyMutation(tk, "complete")}
                    onSkip={(tk) => void runDutyMutation(tk, "skip")}
                  />
                ))}
              </ul>
            </section>
          )}
        </>
      )}
      {payload && (hiddenDuties > 0 || totalsUncertain) && (
        <p className="text-sm text-muted-foreground">
          {hiddenDuties > 0
            ? t(
                totalsUncertain
                  ? hiddenDuties === 1 ? "worker.moreDutiesAtLeast_one" : "worker.moreDutiesAtLeast_many"
                  : hiddenDuties === 1 ? "worker.moreDuties_one" : "worker.moreDuties_many",
                { count: hiddenDuties },
              )
            : t("worker.remainingDutyCountUnknown")}
        </p>
      )}
    </div>
  );
}

export default function WorkerBoardPage() {
  const t = useT();
  const perms = usePermissions();
  const router = useRouter();
  const { user, farmId, farmsError, loading } = useAuth();
  // security-11: signed in, but the farm list did not load (no signal, the
  // server restarting). The session stays: say so here, with Retry, and let
  // the shell's End shift hand the tablet over. Not the PIN pad.
  const farmsUnavailable = user !== null && farmId === null && farmsError === "unavailable";

  // Gate: a signed-in session without a farm belongs on the tablet login
  // (effect, never render-phase navigation).
  useEffect(() => {
    if (loading || farmsUnavailable) return;
    if (user === null || farmId === null) router.replace("/worker/login");
  }, [loading, user, farmId, farmsUnavailable, router]);
  if (!loading && farmsUnavailable) {
    return (
      <div className="space-y-6">
        <PageHeader title={t("worker.title")} />
        <WorkerFarmsUnavailable />
      </div>
    );
  }
  if (!loading && (user === null || farmId === null)) return null;
  if (user?.must_change_password) {
    // The header exposes password rotation even for task-only workers.
    // Their task requests are intentionally forbidden until this flag
    // clears, so show the required action without mounting its query.
    return (
      <section className="space-y-6" data-testid="worker-password-required">
        <PageHeader title={t("worker.title")} />
        <EmptyState
          icon={KeyRound}
          title={t("account.password.change")}
          description={t("serverErrors.mustChangePassword")}
        />
      </section>
    );
  }
  return <WorkerBoardContent perms={perms} />;
}
