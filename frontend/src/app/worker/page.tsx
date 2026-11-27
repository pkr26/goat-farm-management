"use client";

/**
 * Worker tablet duty board.
 *
 * Today + overdue duties as large cards with ≥44px targets. Completion is
 * offline-aware: persist each logical action before sending it and keep the
 * same Idempotency-Key across retries until the server acknowledges it. Form-linked
 * duties deep-link to their form with ?returnTo=/worker.
 */

import { AlertTriangle, Check, ClipboardList, ExternalLink, KeyRound, WifiOff, X } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { toast } from "@/lib/toast";

import { useListTasksApiTasksGet } from "@/api/generated/endpoints";
import type { ListTasksApiTasksGetParams, TaskOut } from "@/api/generated/models";
import { EmptyState } from "@/components/empty-state";
import { ErrorState } from "@/components/error-state";
import { PageHeader } from "@/components/page-header";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { apiFetch, ApiError, currentRequestScope } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { farmToday, formatDate, formatFarmDateTime } from "@/lib/format";
import { randomIdempotencyKey } from "@/lib/idempotent-request";
import { useLanguage, useT } from "@/lib/i18n";
import { OutboxReviewRequiredError, persistWorkerOperation, settleWorkerOperation, type WorkerOperation } from "@/lib/worker-outbox";
import { withReturnTo } from "@/lib/permission-navigation";
import { mapServerError } from "@/lib/server-error-phrases";
import { permittedTaskActionPath, taskSkipUnavailable } from "@/lib/task-action-access";
import { applyOptimisticTaskPatch } from "@/lib/task-optimistic";
import { resolveTaskTitle } from "@/lib/task-title";
import { usePermissions, type PermissionsState } from "@/lib/use-permissions";
import { saveOfflineShift } from "@/lib/worker-offline-shift";
import { useQueryClient } from "@tanstack/react-query";

export function DutyCard({
  task,
  canComplete,
  canOpenAction,
  staleBoard,
  busy,
  onComplete,
  onSkip,
}: {
  task: TaskOut;
  canComplete: boolean;
  canOpenAction: (permission: string) => boolean;
  staleBoard: boolean;
  busy: boolean;
  onComplete: (task: TaskOut) => void;
  onSkip: (task: TaskOut) => void;
}) {
  const t = useT();
  const { language } = useLanguage();
  const actionPath = permittedTaskActionPath(task.action_url, canOpenAction);
  // Generated linked duties (purchase pickups, ultrasounds, weaning or moving a
  // specific animal) answer a bare skip with a definitive refusal server-side — the
  // manager board hides Skip for exactly these (taskSkipUnavailable); offering it here
  // only recorded a write the server would refuse.
  const skippable = !taskSkipUnavailable(task);
  // The farm's calendar day, not UTC: in the IST 00:00–05:30 window the UTC date is
  // still yesterday and every duty due then lost its overdue badge.
  const overdue = task.due_date < farmToday();

  return (
    <li
      className="space-y-3 rounded-xl border bg-card p-4 shadow-xs"
      data-testid={`worker-duty-${task.id}`}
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
      <p className="text-sm text-muted-foreground">{formatDate(task.due_date)}</p>
      <div className="flex flex-wrap gap-2 pt-1">
        {canComplete && task.status === "PENDING" ? (
          <>
            <Button
              size="lg"
              className="min-h-11"
              disabled={busy}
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
                disabled={busy}
                onClick={() => onSkip(task)}
                data-testid={`skip-${task.id}`}
              >
                <X aria-hidden /> {t("worker.skip")}
                {staleBoard ? (
                  <span className="sr-only"> — {t("worker.staleActionSuffix")}</span>
                ) : null}
              </Button>
            ) : null}
          </>
        ) : null}
        {actionPath !== null ? (
          <Link
            href={withReturnTo(actionPath, "/worker")}
            className="inline-flex min-h-11 items-center gap-2 rounded-lg border px-4 py-2 text-sm font-medium"
            data-testid={`open-form-${task.id}`}
          >
            <ExternalLink aria-hidden className="size-4" /> {t("worker.openForm")}
          </Link>
        ) : null}
      </div>
    </li>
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
    { query: { enabled: allowed, refetchOnWindowFocus: true } },
  );
  const payload = query.data?.status === 200 ? query.data.data : undefined;
  const staleBoard = query.isError && payload !== undefined;
  const canComplete = perms.can("tasks.complete");
  useEffect(() => {
    const scope = currentRequestScope();
    const farm = farms.find((item) => item.id === farmId);
    if (!payload || query.isError || !navigator.onLine || !user || !farm ||
      scope?.actorScope !== String(user.id) || scope.farmScope !== String(farmId)) return;
    const tasks = [...payload.overdue, ...payload.today].map((task) => ({
      id: task.id, title: resolveTaskTitle(task, language), dueDate: task.due_date,
      canComplete: canComplete && task.status === "PENDING" && !task.action_url,
      canSkip: canComplete && task.status === "PENDING" && !taskSkipUnavailable(task) && !task.action_url,
    }));
    void saveOfflineShift({ actorScope: scope.actorScope, farmScope: scope.farmScope,
      workerName: user.name ?? t("worker.title"), farmName: farm.name, tasks,
    }).catch(() => {});
  }, [payload, query.isError, user, farmId, farms, canComplete, language, t]);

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
    // The skip reason is user-authored content (like a typed reason): persist it in the
    // device's language rather than a fixed English string.
    const body = kind === "skip" ? JSON.stringify({ reason: t("worker.skipReason") }) : undefined;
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
      operation = await persistWorkerOperation(path, body, {
        actorScope: String(user.id), farmScope: String(farmId),
      }, idempotencyKey);
      await apiFetch(path, {
        method: "POST",
        body,
        headers: { "Idempotency-Key": operation.idempotencyKey },
      }, requestScope);
      await settleWorkerOperation(operation.id, "sent");
      // Fence the SUCCESS path too, not just the catch: after a farm-scope change
      // (end-shift/farm switch) mid-flight, toasting "Marked done." and refetching the
      // board under the new scope violates the fence contract every other write surface
      // follows. The write itself is safe (it carried the captured X-Farm-Id).
      if (farmScope()) {
        if (kind === "complete") toast.success(t("worker.completedToast"));
        else toast.success(t("worker.skippedToast"));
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
        rollback(); toast.error(t(error instanceof OutboxReviewRequiredError ? "worker.receipts.review" : "worker.queueFull"));
      } else if (error instanceof ApiError && error.status >= 400 && error.status < 500 &&
        ![401, 408, 429].includes(error.status)) {
        await settleWorkerOperation(operation.id, "review", error.status === 409 ? "conflict" : "rejected", error.status);
        rollback();
        // Route the server's answer through the error mapper — the common duty
        // rejections ("Task is not pending", "not due yet", …) have Telugu phrases, and
        // this Telugu-first surface must not render raw English prose.
        toast.error(
          error instanceof ApiError
            ? mapServerError(t, error.detail, error.status, error.code)
            : t("worker.genericError"),
        );
      } else toast.info(t("worker.queuedToast"));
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
        // title, a no-signal icon and the tablet's large Retry.
        <ErrorState
          icon={WifiOff}
          title={t("worker.loadFailed.title")}
          description={t("worker.loadFailed.description")}
          onRetry={() => void query.refetch()}
          retrySize="large"
        />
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
  const { user, farmId, loading } = useAuth();

  // Gate: a signed-in session without a farm belongs on the tablet login
  // (effect, never render-phase navigation).
  useEffect(() => {
    if (loading) return;
    if (user === null || farmId === null) router.replace("/worker/login");
  }, [loading, user, farmId, router]);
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
