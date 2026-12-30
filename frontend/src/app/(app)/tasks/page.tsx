"use client";

/** Tasks/duties board — parity with v1's tasks/list.html + tasks/new.html. */

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { ListChecks, Plus } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import { toast } from "@/lib/toast";
import { z } from "zod";

import {
  useCreateTaskApiTasksPost,
  useListTaskAssigneesApiTasksAssigneesGet,
  useListTasksApiTasksGet,
  useTeamPageApiTeamGet,
} from "@/api/generated/endpoints";
import {
  TaskCreateInCategory,
  type ListTasksApiTasksGetParams,
  type TaskOut,
} from "@/api/generated/models";
import { AnimalPicker } from "@/components/animal-picker";
import { DataTableCard } from "@/components/data-table-card";
import { EmptyState } from "@/components/empty-state";
import { ErrorState } from "@/components/error-state";
import { PageHeader } from "@/components/page-header";
import { PermissionGate } from "@/components/permission-gate";
import { StaleDataNotice } from "@/components/stale-data-notice";
import { PaginationControls } from "@/components/pagination-controls";
import { InlineLoading, PageSkeleton } from "@/components/skeletons";
import { StatusBadge } from "@/components/status-badge";
import { RowActions } from "@/components/task-row-actions";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ApiError } from "@/lib/api-client";
import { useMutationError } from "@/lib/mutations";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { MAX_TASK_TITLE_LENGTH, MAX_RECUR_DAYS } from "@/lib/backend-caps";
import { useAuth } from "@/lib/auth-context";
import { addDays, daysBetween, farmToday, formatDate, formatFarmDateTime } from "@/lib/format";
import { invalidateFarmData } from "@/lib/query-invalidation";
import { closedByAlertLevelChange, closedByStockRecovery } from "@/lib/feed-reorder";
import { withReturnTo } from "@/lib/permission-navigation";
import { useLanguage, useT, type TFn } from "@/lib/i18n";
import { mapServerError } from "@/lib/server-error-phrases";
import { resolveTaskTitle } from "@/lib/task-title";
import { type PermissionCheck } from "@/lib/task-action-access";
import { usePermissions, type PermissionsState } from "@/lib/use-permissions";
import { useSingleFlight } from "@/lib/use-single-flight";
import { MAX_PAGE_OFFSET } from "@/lib/use-url-state";
import { enumLabel } from "@/lib/enum-labels";

const CATEGORIES = Object.values(TaskCreateInCategory);
/** Sentinel for "no selection" in optional selects (empty string is not a valid item value). */
const NONE = "none";
/** Tabs addressable via /tasks?tab=… deep links (dashboard links here). */
const TASK_TABS = ["today", "overdue", "upcoming", "awaiting", "completed"] as const;
type TaskTab = (typeof TASK_TABS)[number];
type TaskOffsets = Record<TaskTab, number>;
type TaskOffsetKey = `${TaskTab}_offset`;

const VALID_TABS = new Set<string>(TASK_TABS);
/** Wire form for an optional select value: NONE/empty → null, real ids → numbers. */
function noneToNull(value: string | undefined): number | null {
  return value && value !== NONE ? Number(value) : null;
}
/** Full-phrase empty-state titles ("No today tasks" reads wrong). */
function taskEmptyTitle(tab: TaskTab, t: TFn): string {
  switch (tab) {
    case "today":
      return t("tasks.empty.today");
    case "overdue":
      return t("tasks.empty.overdue");
    case "upcoming":
      return t("tasks.empty.upcoming");
    case "awaiting":
      return t("tasks.empty.awaiting");
    case "completed":
      return t("tasks.empty.completed");
  }
}
/** Per-tab guidance for an empty board column: point at the sibling tab that
 * actually carries work instead of dead-ending (no fake CTA — the tabs are
 * one click away). */
function tabEmptyGuidance(tab: TaskTab, t: TFn): string {
  switch (tab) {
    case "today":
      return t("tasks.guidance.today");
    case "overdue":
      return t("tasks.guidance.overdue");
    case "upcoming":
      return t("tasks.guidance.upcoming");
    case "awaiting":
      return t("tasks.guidance.awaiting");
    case "completed":
      return t("tasks.guidance.completed");
  }
}
const TASK_PAGE_SIZE = 50;
/** Shared backend mirror (pinned by backend-constants-parity.test.ts):
 * the tasks endpoints 422 any deeper offset, so the clamp must match the
 * backend's ceiling exactly (P2-16). */
const MAX_TASK_OFFSET = MAX_PAGE_OFFSET;
const TASK_OFFSET_KEYS: Record<TaskTab, TaskOffsetKey> = {
  today: "today_offset",
  overdue: "overdue_offset",
  upcoming: "upcoming_offset",
  awaiting: "awaiting_offset",
  completed: "completed_offset",
};

function validTaskTab(value: string | null): value is TaskTab {
  return value !== null && VALID_TABS.has(value);
}

function parseTaskOffset(raw: string | null): number {
  if (raw === null || !/^(0|[1-9]\d*)$/.test(raw)) return 0;
  const parsed = Number(raw);
  return Number.isSafeInteger(parsed) && parsed <= MAX_TASK_OFFSET ? parsed : 0;
}

function taskOffsetsFromParams(params: URLSearchParams): TaskOffsets {
  return Object.fromEntries(
    TASK_TABS.map((taskTab) => [taskTab, parseTaskOffset(params.get(TASK_OFFSET_KEYS[taskTab]))]),
  ) as TaskOffsets;
}

function hasInvalidTaskOffset(params: URLSearchParams): boolean {
  return TASK_TABS.some((taskTab) => {
    const raw = params.get(TASK_OFFSET_KEYS[taskTab]);
    return raw !== null && String(parseTaskOffset(raw)) !== raw;
  });
}

function taskListUrl({
  pathname,
  paramsKey,
  tab,
  offsets,
}: {
  pathname: string;
  paramsKey: string;
  tab: TaskTab;
  offsets: TaskOffsets;
}): string {
  const params = new URLSearchParams(paramsKey);
  params.set("tab", tab);
  for (const taskTab of TASK_TABS) {
    const key = TASK_OFFSET_KEYS[taskTab];
    const offset = offsets[taskTab];
    if (offset > 0) params.set(key, String(offset));
    else params.delete(key);
  }
  const rest = params.toString();
  return rest ? `${pathname}?${rest}` : pathname;
}

function lastTaskOffset(total: number, limit: number): number {
  if (total <= 0 || limit <= 0) return 0;
  return Math.floor((total - 1) / limit) * limit;
}

function sameTaskOffsets(left: TaskOffsets, right: TaskOffsets): boolean {
  return TASK_TABS.every((taskTab) => left[taskTab] === right[taskTab]);
}

/** One urgency vocabulary for BOTH renderings of a duty (the below-md card
 * and the desktop row). The mobile card used to flag only due-today while
 * the desktop row flagged the whole 2-day "due soon" window, so the same
 * duty changed highlight across the md breakpoint.
 */
function taskIsOverdue(task: TaskOut, today: string): boolean {
  return task.status === "PENDING" && task.due_date < today;
}

function taskIsDueSoon(task: TaskOut, today: string): boolean {
  return (
    task.status === "PENDING" &&
    !taskIsOverdue(task, today) &&
    daysBetween(today, task.due_date) <= 2
  );
}





function TaskTable({
  tasks,
  tab,
  returnTo,
  canComplete,
  canVerify,
  can,
  canViewAnimals,
  today,
  currentUserId,
  isOwner,
  resolveMemberName,
}: {
  tasks: TaskOut[];
  tab: string;
  returnTo: string;
  canComplete: boolean;
  canVerify: boolean;
  can: PermissionCheck;
  canViewAnimals: boolean;
  today: string;
  currentUserId: number | null;
  isOwner: boolean;
  /** Resolves completed_by/skipped_by ids to a worker name; returns null when
   * the lookup is not permitted (workers hold no team.manage) or failed —
   * never a raw id. */
  resolveMemberName: (id: number | null) => string | null;
}) {
  const t = useT();
  const { language } = useLanguage();

  if (tasks.length === 0) {
    const emptyTitle = validTaskTab(tab) ? taskEmptyTitle(tab, t) : t("tasks.empty.fallbackTitle");
    const emptyGuidance = validTaskTab(tab)
      ? tabEmptyGuidance(tab, t)
      : t("tasks.empty.fallbackGuidance");
    return <EmptyState icon={ListChecks} title={emptyTitle} description={emptyGuidance} />;
  }
  const completedTab = tab === "completed";
  /** The worker who produced the Finished timestamp (skipped_by for skips,
   * completed_by otherwise) — rendered as "by {name}" only when resolvable. */
  const finishedActorName = (task: TaskOut): string | null =>
    resolveMemberName(task.status === "SKIPPED" ? task.skipped_by_id : task.completed_by_id);

  const animalCell = (task: TaskOut) =>
    task.animal_tag && task.animal_id && canViewAnimals ? (
      <Link
        href={withReturnTo(`/animals/${task.animal_id}`, returnTo)}
        className="text-primary underline"
      >
        {task.animal_tag}
      </Link>
    ) : task.animal_tag && task.animal_id ? (
      task.animal_tag
    ) : (
      "—"
    );

  return (
    <DataTableCard>
      {/* Below md the 7+-column board becomes a card per duty — panning a
       * 720px table inside a 390px phone is not a board, it's a scroll toy
       * (same pattern as the animals register). */}
      <div className="space-y-2 md:hidden">
        {tasks.map((task) => {
          const overdue = taskIsOverdue(task, today);
          const dueSoon = taskIsDueSoon(task, today);
          const finishedAt =
            task.status === "SKIPPED" ? task.skipped_at : task.completed_at;
          const showFinishedAt = completedTab && finishedAt;
          const actorName = finishedActorName(task);
          return (
            <div key={task.id} className="space-y-2 rounded-xl border bg-card p-3 shadow-xs">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={overdue ? "destructive" : dueSoon ? "warning" : "secondary"}>
                  {formatDate(task.due_date)}
                </Badge>
                {overdue && (
                  <span className="text-xs text-destructive">
                    {t("tasks.daysLate", { days: daysBetween(task.due_date, today) })}
                  </span>
                )}
                {task.recur_days !== null && (
                  <Badge variant="secondary">
                    {t("tasks.everyDays", { days: task.recur_days })}
                  </Badge>
                )}
                {completedTab && (
                  <StatusBadge status={task.status}>
                    {enumLabel("taskStatus", task.status, language)}
                  </StatusBadge>
                )}
              </div>
              <div>
                {/* Optimistic completion marks the row DONE before the
                 * refetch lands — strike it through immediately. */}
                <p
                  dir="auto"
                  // data-done is the semantic state; the strike-through is only its
                  // styling.
                  data-done={task.status !== "PENDING" || undefined}
                  className={
                    task.status === "PENDING"
                      ? "font-medium"
                      : "font-medium text-muted-foreground line-through"
                  }
                >
                  {resolveTaskTitle(task, language)}
                </p>
                {task.status === "PENDING" && task.verification_note && (
                  <p className="text-sm text-destructive">
                    {t("tasks.sentBack", { note: task.verification_note })}
                  </p>
                )}
                {completedTab && task.status === "SKIPPED" && task.skip_reason && (
                  <p className="text-xs text-muted-foreground">
                    {t("tasks.skipReasonLabel", { reason: task.skip_reason })}
                  </p>
                )}
                {completedTab && closedByStockRecovery(task) && (
                  <p data-testid={`auto-closed-${task.id}`} className="text-xs text-muted-foreground">
                    {t(
                      closedByAlertLevelChange(task)
                        ? "tasks.feedStockAutoClosedLevel"
                        : "tasks.feedStockAutoClosed",
                    )}
                  </p>
                )}
              </div>
              <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
                <Badge variant="secondary">
                  {enumLabel("taskCategory", task.category, language)}
                </Badge>
                <span>
                  {/* A personal assignment always carries a continuity role as
                   * well (tasks.py `effective_role_id`), so the named worker
                   * must win — otherwise every personal duty is displayed as
                   * if it were assigned to the whole role. */}
                  {task.assigned_user_name
                    ? task.assigned_role_name
                      ? `${task.assigned_user_name} ${t("tasks.viaRole", { role: task.assigned_role_name })}`
                      : task.assigned_user_name
                    : (task.assigned_role_name ?? "—")}
                </span>
                {task.animal_tag && <span>· {animalCell(task)}</span>}
                {showFinishedAt && (
                  <span>
                    · {formatFarmDateTime(finishedAt)}
                    {actorName && ` ${t("tasks.by", { name: actorName })}`}
                  </span>
                )}
              </p>
              <RowActions
                task={task}
                tab={tab}
                returnTo={returnTo}
                canComplete={canComplete}
                can={can}
                isOwner={isOwner}
                canVerify={
                  // The API 409s self-verification for non-owners — don't
                  // offer the action.
                  canVerify && (isOwner || task.completed_by_id !== currentUserId)
                }
                today={today}
                touch
              />
            </div>
          );
        })}
      </div>
      {/* 6–8 columns: keep a floor so the board rows don't crush on tablets;
       * phones use the card list above. */}
      <div className="hidden md:block">
        <Table className="min-w-[720px]">
          <TableHeader>
            <TableRow>
              <TableHead>{t("tasks.col.due")}</TableHead>
              <TableHead>{t("tasks.col.task")}</TableHead>
              <TableHead>{t("tasks.col.category")}</TableHead>
              <TableHead>{t("tasks.col.assignedTo")}</TableHead>
              <TableHead>{t("tasks.col.animal")}</TableHead>
              {completedTab && <TableHead>{t("tasks.col.status")}</TableHead>}
              {completedTab && <TableHead>{t("tasks.col.finished")}</TableHead>}
              <TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {tasks.map((t2) => {
              const overdue = taskIsOverdue(t2, today);
              const dueSoon = taskIsDueSoon(t2, today);
              const actorName = finishedActorName(t2);
              return (
                <TableRow key={t2.id}>
                  <TableCell>
                    {(overdue || dueSoon) && (
                      <Badge variant={overdue ? "destructive" : "warning"}>
                        {formatDate(t2.due_date)}
                      </Badge>
                    )}
                    {!(overdue || dueSoon) && (
                      <span>{formatDate(t2.due_date)}</span>
                    )}
                    {overdue && (
                      <span className="text-destructive">
                        {" "}
                        {t("tasks.daysLate", { days: daysBetween(t2.due_date, today) })}
                      </span>
                    )}
                  </TableCell>
                  <TableCell>
                    {/* Optimistic completion strikes the duty through before
                     * the board refetch lands. */}
                    <span
                      dir="auto"
                      data-done={t2.status !== "PENDING" || undefined}
                      className={t2.status === "PENDING" ? undefined : "text-muted-foreground line-through"}
                    >
                      {resolveTaskTitle(t2, language)}
                    </span>
                    {t2.recur_days !== null && (
                      <Badge variant="secondary" className="ml-2">
                        {t("tasks.everyDays", { days: t2.recur_days })}
                      </Badge>
                    )}
                    {t2.status === "PENDING" && t2.verification_note && (
                      <>
                        <br />
                        <span className="text-destructive">
                          {t("tasks.sentBack", { note: t2.verification_note })}
                        </span>
                      </>
                    )}
                    {completedTab && t2.status === "SKIPPED" && t2.skip_reason && (
                      <>
                        <br />
                        <span className="text-xs text-muted-foreground">
                          {t("tasks.skipReasonLabel", { reason: t2.skip_reason })}
                        </span>
                      </>
                    )}
                    {completedTab && closedByStockRecovery(t2) && (
                      <>
                        <br />
                        <span
                          data-testid={`auto-closed-${t2.id}`}
                          className="text-xs text-muted-foreground"
                        >
                          {t(
                            closedByAlertLevelChange(t2)
                              ? "tasks.feedStockAutoClosedLevel"
                              : "tasks.feedStockAutoClosed",
                          )}
                        </span>
                      </>
                    )}
                  </TableCell>
                  <TableCell>
                    <Badge variant="secondary">
                      {enumLabel("taskCategory", t2.category, language)}
                    </Badge>
                  </TableCell>
                  <TableCell>
                    {t2.assigned_user_name ? (
                      <>
                        {t2.assigned_user_name}
                        {t2.assigned_role_name && (
                          <>
                            <br />
                            <span className="text-xs text-muted-foreground">
                              {t("tasks.viaRole", { role: t2.assigned_role_name })}
                            </span>
                          </>
                        )}
                      </>
                    ) : (
                      t2.assigned_role_name ?? "—"
                    )}
                  </TableCell>
                  <TableCell>{animalCell(t2)}</TableCell>
                  {completedTab && (
                    <TableCell>
                      <StatusBadge status={t2.status}>
                        {enumLabel("taskStatus", t2.status, language)}
                      </StatusBadge>
                      {t2.status !== "VERIFIED" && t2.needs_verification && (
                        <span className="ml-1 text-xs text-muted-foreground">
                          {t("tasks.awaitingMarker")}
                        </span>
                      )}
                    </TableCell>
                  )}
                  {completedTab && (
                    <TableCell>
                      <span>
                        {formatFarmDateTime(
                          t2.status === "SKIPPED" ? t2.skipped_at : t2.completed_at,
                        )}
                      </span>
                      {actorName && (
                        <span className="ml-1 text-xs text-muted-foreground">
                          {t("tasks.by", { name: actorName })}
                        </span>
                      )}
                    </TableCell>
                  )}
                  <TableCell>
                    <RowActions
                      task={t2}
                      tab={tab}
                      returnTo={returnTo}
                      canComplete={canComplete}
                      can={can}
                      isOwner={isOwner}
                      canVerify={
                        // The API 409s self-verification for non-owners — don't
                        // offer the action.
                        canVerify && (isOwner || t2.completed_by_id !== currentUserId)
                      }
                      today={today}
                    />
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </div>
    </DataTableCard>
  );
}

/** Duty form schema is rebuilt per language so inline validation messages
 * follow the worker's chosen language (server-side 422s stay English — the
 * backend has no i18n contract yet). Exported for direct schema-level
 * testing of the inline gates.
 *
 * `assignmentRequired` (duties-03): anyone but the owner gives the duty to a
 * role or a worker — the API refuses an unassigned duty from them (400), since
 * an unassigned duty is the owner's own to-do that reaches no tablet. */
export function makeDutySchema(
  t: TFn,
  { assignmentRequired = false }: { assignmentRequired?: boolean } = {},
) {
  return z
    .object({
      title: z
        .string()
        .trim()
        .min(1, t("tasks.form.titleRequired"))
        .max(MAX_TASK_TITLE_LENGTH),
      due_date: z
        .string()
        .min(1, t("tasks.form.dueRequired"))
        .regex(
          /^\d{4}-\d{2}-\d{2}$/,
          t("tasks.form.dueInvalid"),
        )
        // Mirror the backend's year band so impossible dates fail inline
        // instead of as a 422 after submit.
        .refine((v) => {
          const year = Number(v.slice(0, 4));
          return year >= 2000 && year <= 2100;
        }, t("tasks.form.yearBand")),
      category: z.enum(["FEED", "CLEANING", "OTHER"]),
      recur_days: z
        .string()
        .refine(
          (s) =>
            s === "" ||
            (/^\d+$/.test(s) && Number(s) >= 1 && Number(s) <= MAX_RECUR_DAYS),
          t("tasks.form.recurInvalid", { max: MAX_RECUR_DAYS }),
        )
        .optional(),
      assigned_role_id: z.string().optional(),
      assigned_user_id: z.string().optional(),
      animal_id: z.string().optional(),
    })
    .superRefine((values, ctx) => {
      if (
        assignmentRequired &&
        (values.assigned_role_id || NONE) === NONE &&
        (values.assigned_user_id || NONE) === NONE
      ) {
        ctx.addIssue({
          code: "custom",
          path: ["assigned_role_id"],
          message: t("tasks.form.assignmentRequired"),
        });
      }
      if (!values.recur_days || !/^\d+$/.test(values.recur_days)) return;
      const recurrenceDays = Number(values.recur_days);
      if (!Number.isInteger(recurrenceDays) || recurrenceDays < 1 || recurrenceDays > MAX_RECUR_DAYS) {
        return;
      }
      // The backend validates the 2000–2100 band only on the create request
      // (schemas/tasks.py); successors are inserted by services/tasks.py, which
      // bypasses that validator. Reject inline any series whose first occurrence
      // would already leave the band — forward-consistent with the backend's
      // contract even though today's spawn path would not 422.
      const latestDueDate = addDays("2100-12-31", -recurrenceDays);
      if (values.due_date > latestDueDate) {
        ctx.addIssue({
          code: "custom",
          path: ["due_date"],
          message: t("tasks.form.recurTooLate"),
        });
      }
    });
}
type DutyValues = z.infer<ReturnType<typeof makeDutySchema>>;

/** Rebuilt on every reset: a bare reset() restores react-hook-form's
 * mount-time snapshot, which dates duties to the day the tab was opened. */
function dutyDefaults(): DutyValues {
  return {
    title: "",
    due_date: farmToday(),
    category: "OTHER",
    recur_days: "",
    assigned_role_id: NONE,
    assigned_user_id: NONE,
    animal_id: NONE,
  };
}

function TasksPageContent({ perms }: { perms: PermissionsState }) {
  const mutationErrorMessage = useMutationError();
  const { can, isOwner } = perms;
  const { user } = useAuth();
  const t = useT();
  const { language } = useLanguage();
  const allowed = can("tasks.view");
  const canCreate = can("tasks.create");
  const canComplete = can("tasks.complete");
  const canVerify = can("tasks.verify");
  const canSeeTeam = can("team.manage");
  const canViewAnimals = can("animals.view");
  const queryClient = useQueryClient();

  const searchParams = useSearchParams();
  const pathname = usePathname();
  const router = useRouter();
  const paramsKey = searchParams.toString();
  // Memoized on paramsKey: a fresh object per render gave `offsets` a new identity
  // every render, so the offset-normalization effect below re-ran on every render — its
  // dedupe refs absorbed the work, but the run itself was pure churn.
  const paramsOffsets = useMemo(
    () => taskOffsetsFromParams(new URLSearchParams(paramsKey)),
    [paramsKey],
  );
  // Honor ?tab= deep links (the dashboard links to /tasks?tab=overdue etc.);
  // unknown values fall back to "today".
  const requestedTab = searchParams.get("tab");
  const paramsTab: TaskTab = validTaskTab(requestedTab) ? requestedTab : "today";
  const [navigationOverride, setNavigationOverride] = useState<{
    sourceParamsKey: string;
    tab: TaskTab;
    offsets: TaskOffsets;
  } | null>(null);
  const activeNavigationOverride =
    navigationOverride?.sourceParamsKey === paramsKey ? navigationOverride : null;
  const tab = activeNavigationOverride?.tab ?? paramsTab;
  const offsets = activeNavigationOverride?.offsets ?? paramsOffsets;
  const normalizedUrlRef = useRef<string | null>(null);
  const [open, setOpen] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  const taskListParams: ListTasksApiTasksGetParams = {
      active_limit: TASK_PAGE_SIZE,
      today_offset: offsets.today,
      overdue_offset: offsets.overdue,
      upcoming_offset: offsets.upcoming,
      awaiting_offset: offsets.awaiting,
      completed_limit: TASK_PAGE_SIZE,
      completed_offset: offsets.completed,
      view: tab,
  };
  const query = useListTasksApiTasksGet(
    taskListParams,
    {
      query: {
        enabled: allowed,
        // The key embeds five tab offsets; without the previous payload a
        // page turn unmounted the whole board into "Loading…" (M-12).
        placeholderData: (previous) => previous,
        // staleness strategy is "navigate again" no more — returning
        // to the tab refreshes the board (same farm, same key, cheap refetch).
        refetchOnWindowFocus: true,
      },
    },
  );
  const payload = query.data?.status === 200 ? query.data.data : undefined;

  // A same-route navigation eventually supplies a new search-param string. At
  // that point the URL is authoritative again; the override only bridges the
  // render before Next publishes those params (and keeps unit tests honest).
  useEffect(() => {
    if (!navigationOverride || navigationOverride.sourceParamsKey === paramsKey) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setNavigationOverride(null);
  }, [navigationOverride, paramsKey]);

  // Mutations can shrink a bucket while it is open. Recover every independently
  // paged bucket in one URL replacement so no tab is stranded beyond its last
  // real page. Malformed URL offsets are canonicalized through the same path.
  useEffect(() => {
    if (!payload) return;
    const nextOffsets: TaskOffsets = {
      today: Math.min(
        offsets.today,
        Math.min(MAX_TASK_OFFSET, lastTaskOffset(payload.today_total, payload.active_limit)),
      ),
      overdue: Math.min(
        offsets.overdue,
        Math.min(MAX_TASK_OFFSET, lastTaskOffset(payload.overdue_total, payload.active_limit)),
      ),
      upcoming: Math.min(
        offsets.upcoming,
        Math.min(MAX_TASK_OFFSET, lastTaskOffset(payload.upcoming_total, payload.active_limit)),
      ),
      awaiting: Math.min(
        offsets.awaiting,
        Math.min(MAX_TASK_OFFSET, lastTaskOffset(payload.awaiting_total, payload.active_limit)),
      ),
      completed: Math.min(
        offsets.completed,
        Math.min(
          MAX_TASK_OFFSET,
          lastTaskOffset(payload.completed_total, payload.completed_limit),
        ),
      ),
    };
    const invalidUrlOffset = hasInvalidTaskOffset(new URLSearchParams(paramsKey));
    if (!invalidUrlOffset && sameTaskOffsets(nextOffsets, offsets)) {
      normalizedUrlRef.current = null;
      return;
    }

    const normalizedUrl = taskListUrl({
      pathname,
      paramsKey,
      tab,
      offsets: nextOffsets,
    });
    if (normalizedUrlRef.current === normalizedUrl) return;
    normalizedUrlRef.current = normalizedUrl;
    const handle = window.setTimeout(() => {
      setNavigationOverride({ sourceParamsKey: paramsKey, tab, offsets: nextOffsets });
    }, 0);
    router.replace(normalizedUrl);
    return () => window.clearTimeout(handle);
  }, [offsets, paramsKey, pathname, payload, router, tab]);

  // A deep-linked tab the user cannot view (e.g. ?tab=awaiting without
  // tasks.verify) falls back visually to "today"; rewrite the URL to the tab
  // actually shown so reloads and shared links agree with the screen.
  useEffect(() => {
    if (!payload) return;
    const canonical =
      validTaskTab(tab) && (tab !== "awaiting" || canVerify) ? tab : "today";
    if (tab === canonical) return;
    router.replace(taskListUrl({ pathname, paramsKey, tab: canonical, offsets }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [payload, tab, canVerify]);

  // The New-duty dialog's directory (duties-03): every tasks.create holder
  // reads the live roles and active workers, named without emails. It used to
  // be /api/team, behind team.manage, so the Farm Manager could not assign
  // anyone and each duty he created reached no worker.
  const assigneesQuery = useListTaskAssigneesApiTasksAssigneesGet({
    query: { enabled: canCreate && open },
  });
  // Completed-by name resolution uses /api/team, which requires team.manage,
  // so workers get no resolution at all — the Finished cell then renders only
  // the timestamp, never a raw user id. The fetch waits until the Completed
  // tab actually shows rows; no other tab pays for it.
  const completedRows = payload?.completed ?? [];
  const memberNamesQuery = useTeamPageApiTeamGet({
    query: { enabled: canSeeTeam && tab === "completed" && completedRows.length > 0 },
  });
  const memberNames = new Map(
    (memberNamesQuery.data?.status === 200
      ? memberNamesQuery.data.data.memberships
      : []
    ).map((m) => [m.user_id, m.name ?? m.email]),
  );
  const resolveMemberName = (id: number | null): string | null =>
    id === null ? null : (memberNames.get(id) ?? null);
  const directory =
    assigneesQuery.data?.status === 200 ? assigneesQuery.data.data : undefined;
  /** Roles whose members can see and close a duty; the API refuses the rest. */
  const completingRoleIds = new Set(
    (directory?.roles ?? []).filter((r) => r.can_complete).map((r) => r.id),
  );
  const workerLabel = (m: { label: string; role_name: string }) =>
    `${m.label} (${m.role_name})`;
  /** value → label maps for the root `items` prop: without it, Base UI's
   * Select.Value renders the raw value in the closed trigger. */
  const roleItems: Record<string, string> = {
    [NONE]: t("common.none"),
    ...Object.fromEntries((directory?.roles ?? []).map((r) => [String(r.id), r.name])),
  };
  const workerItems: Record<string, string> = {
    [NONE]: t("common.none"),
    ...Object.fromEntries(
      (directory?.members ?? []).map((m) => [String(m.user_id), workerLabel(m)]),
    ),
  };
  /** value → label map for the category select (language-aware). */
  const categoryItems: Record<string, string> = Object.fromEntries(
    CATEGORIES.map((c) => [c, enumLabel("taskCategory", c, language)]),
  );
  // Rendered only under the `directory && !assigneesQuery.isError` gate inside the dialog.
  const roleSelectOptions = directory?.roles ?? [];
  const workerSelectOptions = directory?.members ?? [];
  const createMutation = useCreateTaskApiTasksPost();
  const createFlight = useSingleFlight();
  /** Identifies one open/submit cycle of this never-unmounting dialog, so a
   *  submission that resolves after the operator dismissed (and possibly
   *  reopened) it cannot close or reset the fresh session — the finance
   *  add-dialog's attempt fence. */
  const createAttempt = useRef(0);
  // Anyone but the owner names who does the duty (duties-03).
  const assignmentRequired = !isOwner;
  const dutySchema = useMemo(
    () => makeDutySchema(t, { assignmentRequired }),
    [t, assignmentRequired],
  );
  const {
    register,
    handleSubmit,
    reset,
    control,
    setValue,
    trigger,
    clearErrors,
    formState: { errors, isSubmitting },
  } = useForm<DutyValues>({
    resolver: zodResolver(dutySchema),
    defaultValues: dutyDefaults(),
  });
  const wAssignedRoleId = useWatch({ control, name: "assigned_role_id" });
  const wAssignedUserId = useWatch({ control, name: "assigned_user_id" });
  const wCategory = useWatch({ control, name: "category" });
  const wAnimalId = useWatch({ control, name: "animal_id" });
  // The owner may leave both selects at NONE (an owner-only to-do), so the
  // directory's load state only matters once a role/worker is chosen from it:
  // a failing directory must not stop the owner's own to-do. Anyone else must
  // choose (the schema blocks the submit and the dialog says so).
  const assignmentChosen =
    (wAssignedRoleId || NONE) !== NONE || (wAssignedUserId || NONE) !== NONE;
  /** The category preselects the role its generated duties route to (Feed →
   * Feeder, Cleaning → Cleaner; Other has none) until the user picks a role or
   * a worker themselves (UI-070). Reset with the dialog. */
  const assignmentPicked = useRef(false);
  const categoryRoleId = directory?.category_roles[wCategory];
  useEffect(() => {
    if (!open || !directory || assignmentPicked.current) return;
    const preset =
      categoryRoleId !== undefined && completingRoleIds.has(categoryRoleId)
        ? String(categoryRoleId)
        : NONE;
    if ((wAssignedRoleId || NONE) === preset && (wAssignedUserId || NONE) === NONE) return;
    setValue("assigned_role_id", preset);
    setValue("assigned_user_id", NONE);
    if (preset !== NONE) clearErrors("assigned_role_id");
    // completingRoleIds is derived from `directory` on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, directory, categoryRoleId, wAssignedRoleId, wAssignedUserId, setValue, clearErrors]);

  async function createDuty(values: DutyValues) {
    setCreateError(null);
    const farmScope = captureFarmScope();
    const attempt = ++createAttempt.current;
    try {
      const created = await createMutation.mutateAsync({
        data: {
          title: values.title.trim(),
          due_date: values.due_date,
          category: values.category,
          animal_id: noneToNull(values.animal_id),
          recur_days: values.recur_days ? Number(values.recur_days) : null,
          assigned_role_id: noneToNull(values.assigned_role_id),
          assigned_user_id: noneToNull(values.assigned_user_id),
        },
      });
      // The write landed: confirm it and refresh the board whatever the
      // dialog has since done — unless the farm changed, in which case this
      // continuation belongs to the previous farm's UI.
      if (!farmScope()) return;
      // Name who the duty went to, as the server stored it (a worker, else
      // the role); the owner's own to-do has neither.
      const createdTask = created.status === 201 ? created.data : undefined;
      const assignee = createdTask?.assigned_user_name ?? createdTask?.assigned_role_name;
      toast.success(
        assignee ? t("tasks.toast.createdFor", { assignee }) : t("tasks.toast.created"),
      );
      invalidateFarmData(queryClient);
      if (createAttempt.current !== attempt) return;
      setOpen(false);
      reset(dutyDefaults());
      assignmentPicked.current = false;
    } catch (err) {
      if (!farmScope() || createAttempt.current !== attempt) return;
      const message = mutationErrorMessage(err, t("common.somethingWentWrong"));
      setCreateError(message);
      toast.error(message);
    }
  }

  async function onSubmit(values: DutyValues) {
    await createFlight.run(() => createDuty(values));
  }

  function changeTab(nextTab: TaskTab) {
    setNavigationOverride({ sourceParamsKey: paramsKey, tab: nextTab, offsets });
    router.replace(taskListUrl({ pathname, paramsKey, tab: nextTab, offsets }));
  }

  function changeOffset(taskTab: TaskTab, nextOffset: number) {
    const boundedOffset = Math.max(0, Math.min(MAX_TASK_OFFSET, Math.trunc(nextOffset)));
    if (boundedOffset === offsets[taskTab]) return;
    const nextOffsets = { ...offsets, [taskTab]: boundedOffset };
    setNavigationOverride({ sourceParamsKey: paramsKey, tab: taskTab, offsets: nextOffsets });
    // The URL is only ever replaced (never pushed) — Back returns to the page the user
    // came from, not to every visited page offset, matching the
    // purchases/feeding/simulation/insurance pagers and the tab changes right above
    // (which also replace).
    router.replace(taskListUrl({ pathname, paramsKey, tab: taskTab, offsets: nextOffsets }));
  }

  if (query.isLoading || !payload) {
    // A failed board is an error state under the page header (UI-069),
    // never a bare line in place of the page.
    return (
      <div className="space-y-6">
        <PageHeader title={t("tasks.title")} description={t("tasks.description")} />
        {query.isError ? (
          <ErrorState
            title={t("common.somethingWentWrong")}
            description={
              query.error instanceof ApiError
                ? mapServerError(t, query.error.detail, query.error.status, query.error.code)
                : t("tasks.loadFailed")
            }
            onRetry={() => void query.refetch()}
            retryLabel={t("tasks.retryTasks")}
          />
        ) : (
          <div role="status" aria-live="polite">
            <span className="sr-only">{t("tasks.loadingTasks")}</span>
            <PageSkeleton cards={2} />
          </div>
        )}
      </div>
    );
  }

  // Comparisons use the active farm's calendar day, not the browser's local
  // date (avoids the IST 00:00–05:30 off-by-one window).
  const today = farmToday();
  const visibleTabs: {
    value: TaskTab;
    label: string;
    paginationLabel: string;
    tasks: TaskOut[];
    total: number;
    limit: number;
    offset: number;
  }[] = [
    {
      value: "today",
      label: `${t("tasks.tab.today")} (${payload.today_total})`,
      paginationLabel: t("tasks.pagination.today"),
      tasks: payload.today,
      total: payload.today_total,
      limit: payload.active_limit,
      offset: payload.today_offset,
    },
    {
      value: "overdue",
      label: `${t("tasks.tab.overdue")} (${payload.overdue_total})`,
      paginationLabel: t("tasks.pagination.overdue"),
      tasks: payload.overdue,
      total: payload.overdue_total,
      limit: payload.active_limit,
      offset: payload.overdue_offset,
    },
    {
      value: "upcoming",
      label: `${t("tasks.tab.upcoming")} (${payload.upcoming_total})`,
      paginationLabel: t("tasks.pagination.upcoming"),
      tasks: payload.upcoming,
      total: payload.upcoming_total,
      limit: payload.active_limit,
      offset: payload.upcoming_offset,
    },
  ];
  if (canVerify) {
    visibleTabs.push({
      value: "awaiting",
      label: `${t("tasks.tab.awaiting")} (${payload.awaiting_total})`,
      paginationLabel: t("tasks.pagination.awaiting"),
      tasks: payload.awaiting,
      total: payload.awaiting_total,
      limit: payload.active_limit,
      offset: payload.awaiting_offset,
    });
  }
  // The API already scopes this history to the current worker. Verification
  // permission controls the review queue/actions, not whether someone may
  // review duties they personally completed or skipped.
  visibleTabs.push({
    value: "completed",
    label: `${t("tasks.tab.completed")} (${payload.completed_total})`,
    paginationLabel: t("tasks.pagination.completed"),
    tasks: payload.completed,
    total: payload.completed_total,
    limit: payload.completed_limit,
    offset: payload.completed_offset,
  });
  // A deep-linked tab may not exist for this user (e.g. ?tab=awaiting
  // without tasks.verify) — fall back to "today".
  const activeTab = visibleTabs.some((tabItem) => tabItem.value === tab) ? tab : "today";
  const boardSettling = query.isPlaceholderData;

  return (
    <div className="space-y-6">
      {query.isError && <StaleDataNotice onRetry={() => void query.refetch()} />}
      <PageHeader
        title={t("tasks.title")}
        description={t("tasks.description")}
        actions={
          canCreate && (
            <Button
              onClick={() => {
                reset(dutyDefaults());
                assignmentPicked.current = false;
                setCreateError(null);
                setOpen(true);
              }}
            >
              <Plus /> {t("tasks.newDuty")}
            </Button>
          )
        }
      />

      {boardSettling && (
        <p role="status" className="text-sm text-muted-foreground">
          {t("tasks.updatingBoard")}
        </p>
      )}
      <Tabs value={activeTab} onValueChange={(v) => changeTab(v as TaskTab)}>
        <TabsList className="max-w-full justify-start overflow-x-auto">
          {visibleTabs.map((tabItem) => (
            <TabsTrigger key={tabItem.value} value={tabItem.value}>
              {tabItem.label}
            </TabsTrigger>
          ))}
        </TabsList>
        {visibleTabs.map((tabItem) => (
          <TabsContent key={tabItem.value} value={tabItem.value} className="pt-4">
            <TaskTable
              tasks={tabItem.tasks}
              tab={tabItem.value}
              returnTo={taskListUrl({
                pathname,
                paramsKey,
                tab: tabItem.value,
                offsets,
              })}
              canComplete={canComplete}
              canVerify={canVerify}
              can={can}
              canViewAnimals={canViewAnimals}
              today={today}
              currentUserId={user?.id ?? null}
              isOwner={isOwner}
              resolveMemberName={canSeeTeam ? resolveMemberName : () => null}
            />
            <PaginationControls
              total={tabItem.total}
              limit={tabItem.limit}
              offset={tabItem.offset}
              onOffsetChange={(nextOffset) => changeOffset(tabItem.value, nextOffset)}
              label={tabItem.paginationLabel}
              disabled={boardSettling}
            />
          </TabsContent>
        ))}
      </Tabs>

      <Dialog
        open={open}
        onOpenChange={(nextOpen) => {
          // Never block dismissal on an in-flight write: Escape, the backdrop and the X
          // must always work, even on a slow rural connection — a blocked close was an
          // up-to- 60s unclosable modal. The continuation is fenced by createAttempt
          // instead, so a late resolve cannot close or reset a dialog the operator has
          // since reopened.
          if (!nextOpen) {
            setCreateError(null);
            createAttempt.current += 1;
          }
          setOpen(nextOpen);
        }}
      >
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>{t("tasks.newDuty")}</DialogTitle>
          </DialogHeader>
          <p className="text-sm text-muted-foreground">{t("tasks.form.intro")}</p>
          {/* Build the submit handler at event time, not during render:
              onSubmit reads the createAttempt ref, and refs must not be read
              while rendering (same shape as the finance add-dialog). */}
          <form
            onSubmit={(event) => void handleSubmit(onSubmit)(event)}
            noValidate
          >
            <fieldset
              disabled={isSubmitting || createFlight.pending}
              className="space-y-4"
            >
            <div className="space-y-1.5">
              <Label htmlFor="title">{t("tasks.form.titleLabel")}</Label>
              <Input
                id="title"
                  maxLength={MAX_TASK_TITLE_LENGTH}
                  placeholder={t("tasks.form.titlePlaceholder")}
                  aria-invalid={Boolean(errors.title) || undefined}
                  aria-describedby={errors.title ? "duty-title-error" : undefined}
                  {...register("title")}
                />
                {errors.title && (
                  <p id="duty-title-error" role="alert" className="text-sm text-destructive">
                    {errors.title.message}
                  </p>
                )}
              </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label htmlFor="due_date">{t("tasks.form.dueDateLabel")}</Label>
                <Input
                  id="due_date"
                  type="date"
                  aria-invalid={Boolean(errors.due_date) || undefined}
                  aria-describedby={errors.due_date ? "duty-due-date-error" : undefined}
                  {...register("due_date")}
                />
                {errors.due_date && (
                  <p
                    id="duty-due-date-error"
                    role="alert"
                    className="text-sm text-destructive"
                  >
                    {errors.due_date.message}
                  </p>
                )}
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="duty-category">{t("tasks.form.categoryLabel")}</Label>
                <Select
                  value={wCategory}
                  onValueChange={(v) =>
                    setValue("category", v as DutyValues["category"], { shouldValidate: true })
                  }
                  items={categoryItems}
                >
                  <SelectTrigger id="duty-category" className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {CATEGORIES.map((c) => (
                      <SelectItem key={c} value={c}>
                        {enumLabel("taskCategory", c, language)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="recur_days">{t("tasks.form.recurLabel")}</Label>
                <Input
                  id="recur_days"
                  inputMode="numeric"
                  placeholder={t("tasks.form.recurPlaceholder")}
                  aria-invalid={Boolean(errors.recur_days) || undefined}
                  aria-describedby={errors.recur_days ? "duty-recur-days-error" : undefined}
                  {...register("recur_days")}
                />
                {errors.recur_days && (
                  <p
                    id="duty-recur-days-error"
                    role="alert"
                    className="text-sm text-destructive"
                  >
                    {errors.recur_days.message}
                  </p>
                )}
              </div>
              {canViewAnimals ? (
                <div className="space-y-1.5 sm:col-span-2">
                  <Label htmlFor="duty-animal">{t("tasks.form.animalLabel")}</Label>
                  <AnimalPicker
                    id="duty-animal"
                    value={wAnimalId || NONE}
                    onValueChange={(value) => setValue("animal_id", value)}
                    placeholder={t("tasks.form.animalPlaceholder")}
                    dialogTitle={t("tasks.form.animalDialogTitle")}
                    labelVariant="name-dash"
                    staticOptions={[{ value: NONE, label: t("common.none") }]}
                  />
                  <p className="text-xs text-muted-foreground">
                    {t("tasks.form.animalHelp")}
                  </p>
                </div>
              ) : (
                <p className="text-sm text-muted-foreground sm:col-span-2">
                  {t("tasks.form.noAnimalAccess")}
                </p>
              )}
            </div>
            <div className="space-y-2" data-testid="duty-assignment">
              <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                {t("tasks.form.assignment")}
              </p>
              {assigneesQuery.isLoading && (
                <InlineLoading>{t("tasks.form.loadingAssignments")}</InlineLoading>
              )}
              {assigneesQuery.isError && (
                <div
                  role="alert"
                  className="space-y-2 rounded-lg border border-destructive/40 p-3 text-sm"
                >
                  <p className="text-destructive">
                    {assigneesQuery.error instanceof ApiError
                      ? mapServerError(
                          t,
                          assigneesQuery.error.detail,
                          assigneesQuery.error.status,
                          assigneesQuery.error.code,
                        )
                      : t("tasks.form.assignmentsFailed")}
                  </p>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => void assigneesQuery.refetch()}
                  >
                    {t("tasks.form.retryAssignments")}
                  </Button>
                </div>
              )}
              {directory && !assigneesQuery.isError && (
                <div className="grid gap-3 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <Label htmlFor="duty-role">{t("tasks.form.assignToRole")}</Label>
                    <Select
                      value={wAssignedRoleId || NONE}
                      onValueChange={(v) => {
                        assignmentPicked.current = true;
                        setValue("assigned_role_id", v, {
                          shouldValidate: Boolean(errors.assigned_role_id),
                        });
                        if (v !== NONE) setValue("assigned_user_id", NONE);
                      }}
                      items={roleItems}
                    >
                      <SelectTrigger
                        id="duty-role"
                        className="w-full"
                        aria-invalid={Boolean(errors.assigned_role_id) || undefined}
                        aria-describedby={
                          assignmentRequired && !assignmentChosen
                            ? "duty-assignment-required"
                            : undefined
                        }
                      >
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value={NONE}>{t("common.none")}</SelectItem>
                        {roleSelectOptions.map((r) => (
                          <SelectItem
                            key={r.id}
                            value={String(r.id)}
                            disabled={!r.can_complete}
                            data-testid={`duty-role-option-${r.id}`}
                          >
                            {r.name}
                            {!r.can_complete && (
                              <span className="text-xs text-muted-foreground">
                                {t("tasks.form.cannotComplete")}
                              </span>
                            )}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="duty-worker">{t("tasks.form.assignToWorker")}</Label>
                    <Select
                      value={wAssignedUserId || NONE}
                      onValueChange={(v) => {
                        assignmentPicked.current = true;
                        setValue("assigned_user_id", v);
                        if (v !== NONE) {
                          setValue("assigned_role_id", NONE, {
                            shouldValidate: Boolean(errors.assigned_role_id),
                          });
                        } else if (errors.assigned_role_id) {
                          void trigger("assigned_role_id");
                        }
                      }}
                      items={workerItems}
                    >
                      <SelectTrigger id="duty-worker" className="w-full">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value={NONE}>{t("common.none")}</SelectItem>
                        {workerSelectOptions.map((m) => {
                          const canComplete = completingRoleIds.has(m.role_id);
                          return (
                            <SelectItem
                              key={m.user_id}
                              value={String(m.user_id)}
                              disabled={!canComplete}
                              data-testid={`duty-worker-option-${m.user_id}`}
                            >
                              {workerLabel(m)}
                              {!canComplete && (
                                <span className="text-xs text-muted-foreground">
                                  {t("tasks.form.cannotComplete")}
                                </span>
                              )}
                            </SelectItem>
                          );
                        })}
                      </SelectContent>
                    </Select>
                  </div>
                </div>
              )}
              {/* Nobody chosen: anyone but the owner must choose (the API
               * refuses it); the owner is told the duty stays theirs alone. */}
              {!assignmentChosen &&
                (assignmentRequired ? (
                  <p
                    id="duty-assignment-required"
                    data-testid="duty-assignment-required"
                    role={errors.assigned_role_id ? "alert" : undefined}
                    className={
                      errors.assigned_role_id
                        ? "text-sm text-destructive"
                        : "text-sm text-muted-foreground"
                    }
                  >
                    {t("tasks.form.assignmentRequired")}
                  </p>
                ) : (
                  <p
                    data-testid="duty-owner-only-note"
                    className="text-sm text-muted-foreground"
                  >
                    {t("tasks.form.ownerOnlyNote")}
                  </p>
                ))}
            </div>
            {createError && (
              <p role="alert" className="text-sm text-destructive">
                {createError} {t("tasks.form.createErrorSuffix")}
              </p>
            )}
            <DialogFooter>
              <Button
                type="submit"
                disabled={
                  isSubmitting ||
                  createFlight.pending ||
                  (assignmentChosen && (assigneesQuery.isLoading || assigneesQuery.isError))
                }
              >
                {isSubmitting || createFlight.pending
                  ? t("tasks.form.creating")
                  : createError
                    ? t("tasks.form.retryCreate")
                    : t("tasks.form.create")}
              </Button>
            </DialogFooter>
            </fieldset>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}

/** Suspense boundary required because the content reads useSearchParams(). */
export default function TasksPage() {
  const perms = usePermissions();
  const t = useT();
  return (
    <Suspense
      fallback={
        <div className="space-y-6" role="status" aria-live="polite">
          {/* the fallback hardcoded the English page
           * chrome; the boundary already has `t` in scope, so reuse the exact
           * keys the loaded header renders. */}
          <PageHeader title={t("tasks.title")} description={t("tasks.description")} />
          <span className="sr-only">{t("tasks.loadingTasks")}</span>
          <PageSkeleton cards={2} />
        </div>
      }
    >
      <PermissionGate
        perms={perms}
        perm="tasks.view"
        label={t("tasks.title")}
        description={t("tasks.description")}
        cards={2}
        noAccessMessage={t("tasks.noAccess")}
      >
        <TasksPageContent perms={perms} />
      </PermissionGate>
    </Suspense>
  );
}
