"use client";

/** Team management: workers, roles, permission matrix — parity with v1's team/list.html + worker_new.html + role_form.html. */

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { Bell, Lock, ShieldCheck, Users } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import { toast } from "@/lib/toast";
import { z } from "zod";

import {
  getGetNotificationPrefsApiTeamWorkersMembershipIdNotificationsGetQueryKey,
  getPermissionsApiAuthPermissionsGetQueryKey,
  getTeamPageApiTeamGetQueryKey,
  useChangeRoleApiTeamWorkersMembershipIdRolePost,
  useCreateRoleApiTeamRolesPost,
  useCreateWorkerApiTeamWorkersPost,
  useDeleteRoleApiTeamRolesRoleIdDelete,
  useDismissRoleChangeApiTeamRoleChangesNoticeIdDismissPost,
  useGetNotificationPrefsApiTeamWorkersMembershipIdNotificationsGet,
  useResetPasswordApiTeamWorkersMembershipIdResetPasswordPost,
  useResetPinApiTeamWorkersMembershipIdResetPinPost,
  useSetNotificationPrefsApiTeamWorkersMembershipIdNotificationsPut,
  useSetWorkerStatusApiTeamWorkersMembershipIdStatusPut,
  useTeamPageApiTeamGet,
  useUpdateRoleApiTeamRolesRoleIdPut,
} from "@/api/generated/endpoints";
import type {
  MembershipOut,
  NotificationPrefsOut,
  RoleChangeNoticeOut,
  RoleOut,
  TeamOut,
} from "@/api/generated/models";
import { AccountDialog } from "@/components/account-dialog";
import { DataTableCard } from "@/components/data-table-card";
import { EmptyState } from "@/components/empty-state";
import { PageHeader } from "@/components/page-header";
import { PermissionGate } from "@/components/permission-gate";
import { PageSkeleton } from "@/components/skeletons";
import { StatusBadge } from "@/components/status-badge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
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
import { ApiError } from "@/lib/api-client";
import { useEnumLabel } from "@/lib/enum-labels";
import { useMutationError } from "@/lib/mutations";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { useAuth } from "@/lib/auth-context";
import { useT, type TFn } from "@/lib/i18n";
import { mapServerError } from "@/lib/server-error-phrases";
import { usePermissions, type PermissionsState } from "@/lib/use-permissions";
import { useSingleFlight } from "@/lib/use-single-flight";
import {
  generateWorkerPin,
  pinLengthMessage,
  pinLengthRule,
  workerPinPattern,
  type PinLengthRule,
} from "@/lib/worker-pin";
import { OwnershipTransferDialog } from "./components/ownership-transfer-dialog";
import { TabletsCard } from "./components/tablets-card";

/** Sentinel for "no role" (empty string is not a valid item value). */
const NONE = "none";
type CredentialMode = "password" | "pin";

function useTeamMutationError() {
  const fallback = useMutationError();
  return (error: unknown) => error instanceof ApiError && error.status === 409
    ? error.detail : fallback(error);
}

type TeamAuthority = {
  blocked: boolean;
  canStart: () => boolean;
};


function useInvalidateTeam() {
  const queryClient = useQueryClient();
  return () => {
    queryClient.invalidateQueries({ queryKey: getTeamPageApiTeamGetQueryKey() });
    // A role edit can change the EDITOR's own grants (including their own
    // membership row); /api/auth/permissions is deliberately excluded from
    // invalidateFarmData, so refresh it explicitly or elevated buttons stay
    // live on stale grants (M-5).
    queryClient.invalidateQueries({
      queryKey: getPermissionsApiAuthPermissionsGetQueryKey(),
    });
  };
}

/** Validation messages resolve through the i18n catalog, so each schema is
 * built by a factory taking the caller's `t`; the mounted dialogs rebuild
 * their resolver whenever the active language changes. A tablet PIN is
 * checked at this server's length (`pinRule`, ui-bug-09), so a PIN the server
 * would refuse never leaves the form, and the message names the length. */
function buildWorkerSchema(t: TFn, mode: CredentialMode, pinRule: PinLengthRule) {
  return z.object({
    name: z.string().trim().max(120).optional(),
    email: z
      .string()
      .trim()
      .email(t("team.validation.emailInvalid"))
      .max(254, t("team.validation.emailMax")),
    role_id: z.string().min(1, t("team.validation.pickRole")),
    password: mode === "pin"
      ? z.string().regex(workerPinPattern(pinRule), pinLengthMessage(t, pinRule))
      : z.string().min(12, t("team.validation.passwordMin")).max(128, t("team.validation.passwordMax")),
  });
}
type WorkerValues = z.infer<ReturnType<typeof buildWorkerSchema>>;

function buildResetSchema(t: TFn, mode: CredentialMode, pinRule: PinLengthRule) {
  return z.object({
    password: mode === "pin"
      ? z.string().regex(workerPinPattern(pinRule), pinLengthMessage(t, pinRule))
      : z.string().min(12, t("team.validation.passwordMin")).max(128),
  });
}
type ResetValues = z.infer<ReturnType<typeof buildResetSchema>>;

/** Mirrors the backend's phone pattern (^\+?[0-9]{10,19}$). */
const PHONE_PATTERN = /^\+?[0-9]{10,19}$/;

/** Per-worker SMS notification preferences. All six class booleans are sent
 * explicitly so a save is a full snapshot, never a partial patch. */
type NotificationPrefsValues = {
  phone: string;
  daily_digest: boolean;
  screening_flags: boolean;
  kidding_watch: boolean;
  overdue_critical: boolean;
  feed_reorder: boolean;
  movement_restriction: boolean;
  verified: boolean;
};

/** The six alert classes the owner opts each worker into, in display order. */
const ALERT_CLASSES = [
  { field: "daily_digest", labelKey: "team.notifications.class.daily_digest" },
  { field: "screening_flags", labelKey: "team.notifications.class.screening_flags" },
  { field: "kidding_watch", labelKey: "team.notifications.class.kidding_watch" },
  { field: "overdue_critical", labelKey: "team.notifications.class.overdue_critical" },
  { field: "feed_reorder", labelKey: "team.notifications.class.feed_reorder" },
  { field: "movement_restriction", labelKey: "team.notifications.class.movement_restriction" },
] as const;

function buildRoleSchema(t: TFn) {
  return z.object({
    name: z.string().trim().min(1, t("team.validation.nameRequired")).max(80),
    description: z.string().trim().max(255).optional(),
  });
}
type RoleValues = z.infer<ReturnType<typeof buildRoleSchema>>;

/** Every action is unusable in the UI unless its module's view permission is
 * also present. Keep this dependency visible and enforce it while roles are
 * edited instead of allowing action-only combinations that lead to a page
 * denial or a missing button. */
const PERMISSION_DEPENDENCIES: Record<string, string> = {
  "animals.create": "animals.view",
  "animals.move": "animals.view",
  "animals.weight": "animals.view",
  "animals.status": "animals.view",
  "breeding.manage": "breeding.view",
  "kidding.manage": "kidding.view",
  "health.manage": "health.view",
  "purchases.manage": "purchases.view",
  "feeding.manage": "feeding.view",
  // Pen rations, split off feeding.manage (ui-bug-03).
  "feeding.rations": "feeding.view",
  // milk.manage/milk.quality left the server vocabulary with the goat-only
  // simplification; the dead entries are gone so nobody re-wires a role to a permission
  // no endpoint checks.
  // The Farm Manager's view of the whole team's duties (duties-03).
  "tasks.view_all": "tasks.view",
  "tasks.create": "tasks.view",
  "tasks.complete": "tasks.view",
  "tasks.verify": "tasks.view",
  "finance.manage": "finance.view",
  "simulation.manage": "simulation.view",
};

function roleWithinCeiling(
  role: RoleOut,
  can: (code: string) => boolean,
  isOwner: boolean,
): boolean {
  return (
    isOwner ||
    (!role.permissions.includes("team.manage") && role.permissions.every((code) => can(code)))
  );
}

/** Per-worker controls: role reassign, activate/deactivate (never for self),
 * reset password — shared by the desktop table row and the below-md card. */
interface WorkerControlsProps {
  m: MembershipOut;
  roles: RoleOut[];
  can: (code: string) => boolean;
  isSelf: boolean;
  protectedTarget: boolean;
  isOwner: boolean;
  onReset: (m: MembershipOut, release: () => void, mode: CredentialMode) => void;
  /** Opens the per-worker notification preferences dialog; null when this
   * server sends no SMS (ui-bug-09), which hides the button. */
  onNotifications: ((m: MembershipOut) => void) | null;
  authority: TeamAuthority;
  /** Row and card render side by side — ids must not collide across them. */
  idPrefix: string;
}

function useWorkerControls({ m, roles, can, isOwner, onReset, authority }: WorkerControlsProps) {
  const mutationErrorMessage = useTeamMutationError();
  const t = useT();
  const invalidate = useInvalidateTeam();
  const roleMutation = useChangeRoleApiTeamWorkersMembershipIdRolePost();
  const statusMutation = useSetWorkerStatusApiTeamWorkersMembershipIdStatusPut();
  // One lock covers BOTH row actions, but each control used to disable only on
  // its OWN mutation. The role Select therefore stayed interactive during a
  // status change, and the lock refused the pick as its very first statement —
  // no request, no error, and (being a fully controlled Select) no visible
  // movement at all. Union the busy state so the lock can never refuse an
  // action the UI still presents as available.
  const actionLock = useRef<"role" | "status" | "reset" | null>(null);
  const [actionSettling, setActionSettling] = useState(false);
  const [resetOwned, setResetOwned] = useState(false);
  const [actionError, setActionError] = useState<{
    action: "role" | "status";
    message: string;
    roleId?: number;
    desiredActive?: boolean;
  } | null>(null);
  /** value → label map for the root `items` prop: without it, Base UI's
   * Select.Value renders the raw value in the closed trigger. */
  const rowBusy =
    authority.blocked ||
    actionSettling ||
    roleMutation.isPending ||
    statusMutation.isPending ||
    resetOwned;
  const assignableRoles = roles.filter((role) => roleWithinCeiling(role, can, isOwner));
  const roleItems: Record<string, string> = {
    [NONE]: t("team.workers.noRole"),
    ...Object.fromEntries(roles.map((r) => [String(r.id), r.name])),
  };
  const [confirmDeactivateOpen, setConfirmDeactivateOpen] = useState(false);

  async function changeRole(roleId: number) {
    if (!authority.canStart() || actionLock.current !== null) return;
    actionLock.current = "role";
    setActionSettling(true);
    setActionError(null);
    const farmScope = captureFarmScope();
    try {
      await roleMutation.mutateAsync({ membershipId: m.id, data: { role_id: roleId } });
      if (!farmScope()) return;
      toast.success(t("team.toast.roleUpdated"));
      // Keep the row claimed until the server-owned role/status snapshot has
      // landed. Unlocking after only the POST response exposes stale controls
      // (including controls the newly assigned role may make protected).
      await invalidate();
    } catch (err) {
      if (!farmScope()) return;
      const message = mutationErrorMessage(err);
      setActionError({ action: "role", message, roleId });
      toast.error(message);
    } finally {
      actionLock.current = null;
      setActionSettling(false);
    }
  }

  async function setWorkerActive(desiredActive: boolean, confirmDeactivation = true) {
    if (!authority.canStart() || actionLock.current !== null) return;
    if (!desiredActive && m.is_active && confirmDeactivation) {
      setConfirmDeactivateOpen(true);
      return;
    }
    actionLock.current = "status";
    setActionSettling(true);
    setActionError(null);
    const farmScope = captureFarmScope();
    try {
      await statusMutation.mutateAsync({
        membershipId: m.id,
        data: { is_active: desiredActive },
      });
      if (!farmScope()) return;
      toast.success(
        desiredActive ? t("team.toast.workerActivated") : t("team.toast.workerDeactivated"),
      );
      await invalidate();
    } catch (err) {
      if (!farmScope()) return;
      const message = mutationErrorMessage(err);
      setActionError({ action: "status", message, desiredActive });
      toast.error(message);
    } finally {
      actionLock.current = null;
      setActionSettling(false);
    }
  }

  function startReset(mode: CredentialMode = "password") {
    if ((mode === "password" ? !m.can_reset_password : !m.is_active || m.role_id === null) || !authority.canStart() || actionLock.current !== null)
      return;
    actionLock.current = "reset";
    setResetOwned(true);
    onReset(m, () => {
      if (actionLock.current !== "reset") return;
      actionLock.current = null;
      setResetOwned(false);
    }, mode);
  }

  return {
    rowBusy,
    assignableRoles,
    roleItems,
    actionError,
    actionLock,
    changeRole,
    setWorkerActive,
    confirmDeactivateOpen,
    setConfirmDeactivateOpen,
    startReset,
  };
}

type WorkerControls = ReturnType<typeof useWorkerControls>;

function WorkerIdentity({ m }: { m: MembershipOut }) {
  return (
    <div className="flex items-center gap-3">
      <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-accent text-xs font-semibold text-accent-foreground">
        {(m.name ?? m.email).trim().charAt(0).toUpperCase()}
      </span>
      <span>{m.name ?? "—"}</span>
    </div>
  );
}

function WorkerRoleField({
  m,
  controls,
  isSelf,
  protectedTarget,
}: {
  m: MembershipOut;
  controls: WorkerControls;
  isSelf: boolean;
  protectedTarget: boolean;
}) {
  const t = useT();
  const { rowBusy, assignableRoles, roleItems, actionError, changeRole } = controls;
  return (
    <>
      <Select
        value={m.role_id !== null ? String(m.role_id) : NONE}
        onValueChange={(v) => {
          if (v === NONE) return;
          void changeRole(Number(v));
        }}
        disabled={rowBusy || isSelf || protectedTarget}
        items={roleItems}
      >
        <SelectTrigger
          size="sm"
          className="w-full"
          aria-label={t("team.workers.roleFieldAria", { name: m.name ?? m.email })}
        >
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {m.role_id === null && (
            <SelectItem value={NONE} disabled>
              {t("team.workers.noRole")}
            </SelectItem>
          )}
          {assignableRoles.map((r) => (
            <SelectItem key={r.id} value={String(r.id)}>
              {r.name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {actionError?.action === "role" && (
        <div className="mt-1 flex flex-wrap items-center gap-2">
          <span role="alert" className="text-xs text-destructive">
            {actionError.message}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={rowBusy}
            onClick={() => {
              if (actionError.roleId !== undefined) void changeRole(actionError.roleId);
            }}
          >
            {t("team.actions.retryRoleChange")}
          </Button>
        </div>
      )}
    </>
  );
}

/** Activate/deactivate + reset + the deactivation confirm dialog. `touch`
 * lifts the buttons to ≥44px (h-11) on the below-md card list. */
function WorkerActions({
  m,
  isSelf,
  protectedTarget,
  isOwner,
  controls,
  onNotifications,
  touch = false,
  idPrefix,
}: {
  m: MembershipOut;
  isSelf: boolean;
  protectedTarget: boolean;
  isOwner: boolean;
  controls: WorkerControls;
  onNotifications: ((m: MembershipOut) => void) | null;
  touch?: boolean;
  idPrefix: string;
}) {
  const t = useT();
  const {
    rowBusy,
    actionError,
    actionLock,
    setWorkerActive,
    confirmDeactivateOpen,
    setConfirmDeactivateOpen,
    startReset,
  } = controls;
  const actionClass = touch ? "h-11 px-4" : undefined;
  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        {isSelf ? (
          <span className="text-xs text-muted-foreground">
            {t("team.workers.selfPasswordHint")}
          </span>
        ) : protectedTarget ? (
          <span className="text-xs text-muted-foreground">
            {t("team.workers.protectedHint")}
          </span>
        ) : (
          <Button
            size="sm"
            variant="outline"
            className={actionClass}
            disabled={rowBusy}
            onClick={() => void setWorkerActive(!m.is_active)}
          >
            {m.is_active ? t("team.actions.deactivate") : t("team.actions.activate")}
          </Button>
        )}
        {isOwner && !isSelf && !protectedTarget && (
          <div className="space-y-1">
            <Button
              size="sm"
              variant="outline"
              className={actionClass}
              disabled={!m.can_reset_password || rowBusy}
              aria-describedby={
                !m.can_reset_password ? `${idPrefix}-reset-password-reason-${m.id}` : undefined
              }
              onClick={() => startReset("password")}
            >
              {t("team.actions.resetPassword")}
            </Button>
            {!m.can_reset_password && m.reset_password_block_reason && (
              <p
                id={`${idPrefix}-reset-password-reason-${m.id}`}
                className="max-w-64 text-xs text-muted-foreground"
              >
                {m.reset_password_block_reason}
              </p>
            )}
          </div>
        )}
        {isOwner && !isSelf && !protectedTarget && (
          <Button size="sm" variant="outline" className={actionClass}
            disabled={rowBusy || !m.is_active || m.role_id === null}
            onClick={() => startReset("pin")}>
            {t(m.pin_set ? "team.pin.reset" : "team.pin.set")}
          </Button>
        )}
        {/* Notification prefs are readable by every team.manage holder —
         * only the SAVE is owner-only (the dialog marks that itself). A
         * server that sends no SMS gets no button at all (ui-bug-09). */}
        {onNotifications !== null && !isSelf && !protectedTarget && (
          <Button
            size="sm"
            variant="outline"
            className={actionClass}
            disabled={rowBusy}
            onClick={() => onNotifications(m)}
          >
            <Bell aria-hidden="true" className="size-3.5" />
            {t("team.notifications.action")}
          </Button>
        )}
      </div>
      <Dialog
        open={confirmDeactivateOpen}
        onOpenChange={(nextOpen) => {
          if (!nextOpen && actionLock.current === "status") return;
          setConfirmDeactivateOpen(nextOpen);
        }}
      >
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{t("team.deactivate.title", { name: m.name ?? m.email })}</DialogTitle>
          </DialogHeader>
          <p className="text-sm text-muted-foreground">
            {t("team.deactivate.body")}
          </p>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={() => setConfirmDeactivateOpen(false)}
            >
              {t("common.cancel")}
            </Button>
            <Button
              type="button"
              variant="destructive"
              onClick={() => {
                setConfirmDeactivateOpen(false);
                void setWorkerActive(false, false);
              }}
            >
              {t("team.deactivate.confirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      {actionError?.action === "status" && (
        <div className="mt-1 flex flex-wrap items-center gap-2">
          <span role="alert" className="text-xs text-destructive">
            {actionError.message}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            className={actionClass}
            disabled={rowBusy}
            onClick={() =>
              void setWorkerActive(actionError.desiredActive ?? !m.is_active, false)
            }
          >
            {m.is_active ? t("team.actions.retryDeactivate") : t("team.actions.retryActivate")}
          </Button>
        </div>
      )}
    </>
  );
}

function WorkerRow(props: WorkerControlsProps) {
  const { m, isSelf, protectedTarget, isOwner, idPrefix } = props;
  const controls = useWorkerControls(props);
  const enumLabel = useEnumLabel();
  return (
    <TableRow>
      <TableCell>
        <WorkerIdentity m={m} />
      </TableCell>
      <TableCell>{m.email}</TableCell>
      <TableCell>
        <WorkerRoleField m={m} controls={controls} isSelf={isSelf} protectedTarget={protectedTarget} />
      </TableCell>
      <TableCell>
        {/* Localized children — the badge's humanize fallback is English-only. */}
        <StatusBadge status={m.is_active ? "ACTIVE" : "INACTIVE"}>
          {enumLabel("status", m.is_active ? "ACTIVE" : "INACTIVE")}
        </StatusBadge>
      </TableCell>
      <TableCell>
        <WorkerActions
          m={m}
          isSelf={isSelf}
          protectedTarget={protectedTarget}
          isOwner={isOwner}
          controls={controls}
          onNotifications={props.onNotifications}
          idPrefix={idPrefix}
        />
      </TableCell>
    </TableRow>
  );
}

/** Below-md card per worker — the same controls as the desktop row at ≥44px
 * touch targets; panning a 760px table inside a 390px phone is not a team
 * list, it's a scroll toy (same pattern as the tasks board). */
function WorkerCard(props: WorkerControlsProps) {
  const { m, isSelf, protectedTarget, isOwner, idPrefix } = props;
  const controls = useWorkerControls(props);
  const enumLabel = useEnumLabel();
  return (
    <div className="space-y-3 rounded-xl border bg-card p-3 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <WorkerIdentity m={m} />
        {/* Localized children — same status family as the desktop row. */}
        <StatusBadge status={m.is_active ? "ACTIVE" : "INACTIVE"}>
          {enumLabel("status", m.is_active ? "ACTIVE" : "INACTIVE")}
        </StatusBadge>
      </div>
      <p className="text-xs text-muted-foreground">{m.email}</p>
      <WorkerRoleField m={m} controls={controls} isSelf={isSelf} protectedTarget={protectedTarget} />
      <WorkerActions
        m={m}
        isSelf={isSelf}
        protectedTarget={protectedTarget}
        isOwner={isOwner}
        controls={controls}
        onNotifications={props.onNotifications}
        touch
        idPrefix={idPrefix}
      />
    </div>
  );
}

function AddWorkerDialog({
  open,
  onOpenChange,
  roles,
  authority,
  pinRule,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  roles: RoleOut[];
  authority: TeamAuthority;
  /** The tablet PIN lengths this server accepts (ui-bug-09). */
  pinRule: PinLengthRule;
}) {
  const mutationErrorMessage = useTeamMutationError();
  const t = useT();
  const invalidate = useInvalidateTeam();
  const createMutation = useCreateWorkerApiTeamWorkersPost();
  const createFlight = useSingleFlight();
  const [credentialMode, setCredentialMode] = useState<CredentialMode>("password");
  const [showPin, setShowPin] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  // Rebuilt when the language changes so client-side validation messages
  // render in the active language; react-hook-form re-reads the resolver
  // option every render (health page pattern).
  const { min: pinMin, max: pinMax } = pinRule;
  const localizedSchema = useMemo(
    () => buildWorkerSchema(t, credentialMode, { min: pinMin, max: pinMax }),
    [t, credentialMode, pinMin, pinMax],
  );
  const {
    register,
    handleSubmit,
    reset,
    control,
    setValue,
    formState: { errors, isSubmitting },
  } = useForm<WorkerValues>({
    resolver: zodResolver(localizedSchema),
    defaultValues: { name: "", email: "", role_id: "", password: "" },
  });
  const wRoleId = useWatch({ control, name: "role_id" });
  /** value → label map for the root `items` prop: without it, Base UI's
   * Select.Value renders the raw value in the closed trigger. */
  const roleItems: Record<string, string> = Object.fromEntries(
    roles.map((r) => [String(r.id), `${r.name}${r.description ? ` — ${r.description}` : ""}`]),
  );

  async function onSubmit(values: WorkerValues) {
    if (!authority.canStart()) return;
    await createFlight.run(async () => {
      const farmScope = captureFarmScope();
      setFormError(null);
      try {
        await createMutation.mutateAsync({
          data: {
            email: values.email.trim(),
            name: values.name?.trim() || null,
            role_id: Number(values.role_id),
            ...(credentialMode === "pin" ? { pin: values.password } : { password: values.password }),
          },
        });
        if (!farmScope()) return;
        toast.success(t("team.toast.workerAdded"));
        await invalidate();
        onOpenChange(false);
        reset();
        setCredentialMode("password");
      } catch (err) {
        if (!farmScope()) return;
        const message = mutationErrorMessage(err);
        setFormError(message);
        toast.error(message);
      }
    });
  }

  // Every dismissal path (Esc, backdrop, X, Cancel) funnels through here so
  // the form AND any stale error banner are cleared alike: the dialog stays
  // mounted for owners, and a half-typed password must not survive into the
  // next open (RT-P2-1).
  const dismiss = () => {
    if (isSubmitting || createFlight.pending) return;
    setFormError(null);
    reset();
    setCredentialMode("password");
    setShowPin(false);
    onOpenChange(false);
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (nextOpen) {
          onOpenChange(true);
          return;
        }
        dismiss();
      }}
    >
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{t("team.workerForm.title")}</DialogTitle>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">
          {t("team.workerForm.description")}
        </p>
        <form onSubmit={handleSubmit(onSubmit)} noValidate>
          <fieldset
            disabled={authority.blocked || isSubmitting || createFlight.pending}
            className="space-y-4"
          >
          {formError && (
            <p role="alert" className="text-sm text-destructive">
              {formError}
            </p>
          )}
          {roles.length === 0 && (
            <p role="alert" className="text-sm text-destructive">
              {t("team.workerForm.noAssignableRoles")}
            </p>
          )}
          <div className="space-y-1.5">
            <Label htmlFor="worker-name">{t("team.workerForm.nameLabel")}</Label>
            <Input
              id="worker-name"
              maxLength={120}
              placeholder={t("team.workerForm.namePlaceholder")}
              aria-invalid={Boolean(errors.name) || undefined}
              aria-describedby={errors.name ? "worker-name-error" : undefined}
              {...register("name")}
            />
            {errors.name && (
              <p id="worker-name-error" role="alert" className="text-sm text-destructive">
                {errors.name.message}
              </p>
            )}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="worker-email">{t("team.workerForm.emailLabel")}</Label>
            <Input
              id="worker-email"
              type="email"
              maxLength={254}
              placeholder="worker@example.com"
              autoFocus
              aria-invalid={Boolean(errors.email) || undefined}
              aria-describedby={errors.email ? "worker-email-error" : undefined}
              {...register("email")}
            />
            {errors.email && (
              <p id="worker-email-error" role="alert" className="text-sm text-destructive">
                {errors.email.message}
              </p>
            )}
          </div>
          <fieldset className="space-y-2">
            <legend className="text-sm font-medium">{t("team.pin.credentialLabel")}</legend>
            <div className="flex flex-wrap gap-4">
              {(["password", "pin"] as const).map((mode) => (
                <label key={mode} className="flex min-h-11 cursor-pointer items-center gap-2 text-sm">
                  <input type="radio" name="worker-credential-mode" value={mode}
                    checked={credentialMode === mode}
                    onChange={() => { setCredentialMode(mode); setShowPin(false); setValue("password", ""); }} />
                  {t(mode === "pin" ? "team.pin.pinMode" : "team.pin.passwordMode")}
                </label>
              ))}
            </div>
          </fieldset>
          <div className="space-y-1.5">
            <Label htmlFor="worker-password">{t(credentialMode === "pin" ? "team.pin.label" : "team.workerForm.passwordLabel")}</Label>
            <Input
              id="worker-password"
              type={credentialMode === "pin" && showPin ? "text" : "password"}
              maxLength={credentialMode === "pin" ? pinMax : 128}
              inputMode={credentialMode === "pin" ? "numeric" : undefined}
              autoComplete="new-password"
              aria-invalid={Boolean(errors.password) || undefined}
              aria-describedby={
                errors.password
                  ? "worker-password-error"
                  : credentialMode === "pin"
                    ? "worker-password-length"
                    : undefined
              }
              {...register("password")}
            />
            {/* The PIN's length is stated before any failure and again by the
                error that replaces it (WCAG 2.2 SC 3.3.2, 3.3.3). */}
            {errors.password ? (
              <p id="worker-password-error" role="alert" className="text-sm text-destructive">
                {errors.password.message}
              </p>
            ) : credentialMode === "pin" ? (
              <p id="worker-password-length" className="text-sm text-muted-foreground">
                {pinLengthMessage(t, pinRule)}
              </p>
            ) : null}
          </div>
          {credentialMode === "pin" && <div className="space-y-2">
            <p className="text-sm text-muted-foreground">{t("team.pin.help")}</p>
            <Button type="button" variant="outline" onClick={() => { setValue("password", generateWorkerPin(pinMin), { shouldValidate: true }); setShowPin(true); }}>{t("team.pin.generate", { n: pinMin })}</Button>
            <Button type="button" variant="outline" onClick={() => setShowPin((shown) => !shown)}>{t(showPin ? "team.pin.hide" : "team.pin.show")}</Button>
          </div>}
          <div className="space-y-1.5">
            <Label htmlFor="worker-role">{t("team.workerForm.roleLabel")}</Label>
            <Select value={wRoleId} onValueChange={(v) => setValue("role_id", v, { shouldValidate: true })} items={roleItems}>
              <SelectTrigger
                id="worker-role"
                className="w-full"
                aria-invalid={Boolean(errors.role_id) || undefined}
                aria-describedby={errors.role_id ? "worker-role-error" : undefined}
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {roles.map((r) => (
                  <SelectItem key={r.id} value={String(r.id)}>
                    {r.name}
                    {r.description ? ` — ${r.description}` : ""}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            {errors.role_id && (
              <p id="worker-role-error" role="alert" className="text-sm text-destructive">
                {errors.role_id.message}
              </p>
            )}
          </div>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={isSubmitting || createFlight.pending}
              onClick={() => {
                dismiss();
              }}
            >
              {t("common.cancel")}
            </Button>
            <Button
              type="submit"
              disabled={
                authority.blocked ||
                isSubmitting ||
                createFlight.pending ||
                roles.length === 0
              }
            >
              {isSubmitting || createFlight.pending
                ? t("team.workerForm.adding")
                : formError
                  ? t("team.workerForm.retry")
                  : t("team.workerForm.title")}
            </Button>
          </DialogFooter>
          </fieldset>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function ResetPasswordDialog({
  membership,
  onClose,
  authority,
  credentialMode,
  pinRule,
}: {
  credentialMode: CredentialMode;
  membership: MembershipOut;
  onClose: () => void;
  authority: TeamAuthority;
  /** The tablet PIN lengths this server accepts (ui-bug-09). */
  pinRule: PinLengthRule;
}) {
  const mutationErrorMessage = useTeamMutationError();
  const t = useT();
  const invalidate = useInvalidateTeam();
  const resetMutation = useResetPasswordApiTeamWorkersMembershipIdResetPasswordPost();
  const pinMutation = useResetPinApiTeamWorkersMembershipIdResetPinPost();
  const resetFlight = useSingleFlight();
  const [showPin, setShowPin] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  // Rebuilt when the language changes so the validation message localises.
  const { min: pinMin, max: pinMax } = pinRule;
  const localizedSchema = useMemo(
    () => buildResetSchema(t, credentialMode, { min: pinMin, max: pinMax }),
    [t, credentialMode, pinMin, pinMax],
  );
  const {
    register,
    handleSubmit,
    setValue,
    formState: { errors, isSubmitting },
  } = useForm<ResetValues>({
    resolver: zodResolver(localizedSchema),
    defaultValues: { password: "" },
  });

  async function onSubmit(values: ResetValues) {
    if (!authority.canStart()) return;
    await resetFlight.run(async () => {
      const farmScope = captureFarmScope();
      setFormError(null);
      try {
        if (credentialMode === "pin") {
          await pinMutation.mutateAsync({ membershipId: membership.id, data: { pin: values.password } });
        } else {
          await resetMutation.mutateAsync({ membershipId: membership.id, data: { password: values.password } });
        }
        if (!farmScope()) return;
        toast.success(t(credentialMode === "pin" ? "team.pin.saved" : "team.toast.passwordReset"));
        void invalidate();
        onClose();
      } catch (err) {
        if (!farmScope()) return;
        const message = mutationErrorMessage(err);
        setFormError(message);
        toast.error(message);
      }
    });
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => !open && !isSubmitting && !resetFlight.pending && onClose()}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t(credentialMode === "pin" ? "team.pin.title" : "team.resetForm.title", { name: membership.name ?? membership.email })}</DialogTitle>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">{t(credentialMode === "pin" ? "team.pin.resetHelp" : "team.pin.passwordResetHelp")}</p>
        <form onSubmit={handleSubmit(onSubmit)} noValidate>
          <fieldset
            disabled={authority.blocked || isSubmitting || resetFlight.pending}
            className="space-y-4"
          >
          {formError && (
            <p role="alert" className="text-sm text-destructive">
              {formError}
            </p>
          )}
          <div className="space-y-1.5">
            <Label htmlFor="reset-password">{t(credentialMode === "pin" ? "team.pin.label" : "team.resetForm.passwordLabel")}</Label>
            <Input
              id="reset-password"
              type={credentialMode === "pin" && showPin ? "text" : "password"}
              maxLength={credentialMode === "pin" ? pinMax : 128}
              inputMode={credentialMode === "pin" ? "numeric" : undefined}
              autoComplete="new-password"
              autoFocus
              aria-invalid={Boolean(errors.password) || undefined}
              aria-describedby={
                errors.password
                  ? "reset-password-error"
                  : credentialMode === "pin"
                    ? "reset-password-length"
                    : undefined
              }
              {...register("password")}
            />
            {/* The PIN's length is stated before any failure and again by the
                error that replaces it (WCAG 2.2 SC 3.3.2, 3.3.3). */}
            {errors.password ? (
              <p id="reset-password-error" role="alert" className="text-sm text-destructive">
                {errors.password.message}
              </p>
            ) : credentialMode === "pin" ? (
              <p id="reset-password-length" className="text-sm text-muted-foreground">
                {pinLengthMessage(t, pinRule)}
              </p>
            ) : null}
          </div>
          {credentialMode === "pin" && <div className="flex flex-wrap gap-2">
            <Button type="button" variant="outline" onClick={() => { setValue("password", generateWorkerPin(pinMin), { shouldValidate: true }); setShowPin(true); }}>{t("team.pin.generate", { n: pinMin })}</Button>
            <Button type="button" variant="outline" onClick={() => setShowPin((shown) => !shown)}>{t(showPin ? "team.pin.hide" : "team.pin.show")}</Button>
          </div>}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={isSubmitting || resetFlight.pending}
              onClick={onClose}
            >
              {t("common.cancel")}
            </Button>
            <Button
              type="submit"
              disabled={authority.blocked || isSubmitting || resetFlight.pending}
            >
              {isSubmitting || resetFlight.pending
                ? t("team.resetForm.resetting")
                : formError
                  ? t("team.resetForm.retry")
                  : t(credentialMode === "pin" ? "team.pin.save" : "team.actions.resetPassword")}
            </Button>
          </DialogFooter>
          </fieldset>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Owner-managed SMS notification preferences for one worker:
 * phone number + per-alert-class opt-in toggles + the "verified with the
 * worker" assertion. GET is team.manage-wide, PUT is owner-only, so a
 * delegated manager gets a read-only view with a hint instead of a save. */
function NotificationPrefsDialog({
  membership,
  isOwner,
  authority,
  screeningAlerts,
  onClose,
}: {
  membership: MembershipOut;
  isOwner: boolean;
  authority: TeamAuthority;
  /** This server screens photos, so its screening-flag alert can fire. */
  screeningAlerts: boolean;
  onClose: () => void;
}) {
  const mutationErrorMessage = useTeamMutationError();
  const t = useT();
  const prefsQuery = useGetNotificationPrefsApiTeamWorkersMembershipIdNotificationsGet(
    membership.id,
  );
  const name = membership.name ?? membership.email;

  if (prefsQuery.isLoading) {
    return (
      <Dialog open onOpenChange={(open) => !open && onClose()}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{t("team.notifications.title", { name })}</DialogTitle>
          </DialogHeader>
          <p role="status" className="text-sm text-muted-foreground">
            {t("common.loading")}
          </p>
        </DialogContent>
      </Dialog>
    );
  }

  if (prefsQuery.isError) {
    return (
      <Dialog open onOpenChange={(open) => !open && onClose()}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{t("team.notifications.title", { name })}</DialogTitle>
          </DialogHeader>
          <p role="alert" className="text-sm text-destructive">
            {mutationErrorMessage(prefsQuery.error)}
          </p>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              {t("common.close")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    );
  }

  return (
    <NotificationPrefsForm
      membership={membership}
      prefs={prefsQuery.data?.status === 200 ? prefsQuery.data.data : null}
      isOwner={isOwner}
      authority={authority}
      screeningAlerts={screeningAlerts}
      onClose={onClose}
    />
  );
}

function NotificationPrefsForm({
  membership,
  prefs,
  isOwner,
  authority,
  screeningAlerts,
  onClose,
}: {
  membership: MembershipOut;
  /** null when the worker has no saved preferences yet (GET answers null). */
  prefs: NotificationPrefsOut | null;
  isOwner: boolean;
  authority: TeamAuthority;
  screeningAlerts: boolean;
  onClose: () => void;
}) {
  const mutationErrorMessage = useTeamMutationError();
  const t = useT();
  const queryClient = useQueryClient();
  const saveMutation = useSetNotificationPrefsApiTeamWorkersMembershipIdNotificationsPut();
  const saveFlight = useSingleFlight();
  const [formError, setFormError] = useState<string | null>(null);
  const name = membership.name ?? membership.email;
  const readOnly = !isOwner;
  // The message must localise, so the schema (and its resolver) is rebuilt
  // with the active catalog's phone hint.
  const schema = useMemo(
    () =>
      z.object({
        phone: z.string().trim().regex(PHONE_PATTERN, t("team.notifications.phoneInvalid")),
        daily_digest: z.boolean(),
        screening_flags: z.boolean(),
        kidding_watch: z.boolean(),
        overdue_critical: z.boolean(),
        feed_reorder: z.boolean(),
        movement_restriction: z.boolean(),
        verified: z.boolean(),
      }),
    [t],
  );
  const {
    register,
    handleSubmit,
    control,
    setValue,
    formState: { errors, isSubmitting },
  } = useForm<NotificationPrefsValues>({
    resolver: zodResolver(schema),
    // An unset preference row (GET null) pre-fills an empty phone and every
    // toggle off; the PUT then creates the prefs for the first time.
    defaultValues: {
      phone: prefs?.phone ?? "",
      daily_digest: prefs?.daily_digest ?? false,
      screening_flags: prefs?.screening_flags ?? false,
      kidding_watch: prefs?.kidding_watch ?? false,
      overdue_critical: prefs?.overdue_critical ?? false,
      feed_reorder: prefs?.feed_reorder ?? false,
      movement_restriction: prefs?.movement_restriction ?? false,
      verified: prefs?.verified ?? false,
    },
  });
  const values = useWatch({ control });

  async function onSubmit(values: NotificationPrefsValues) {
    if (!authority.canStart()) return;
    await saveFlight.run(async () => {
      const farmScope = captureFarmScope();
      setFormError(null);
      try {
        await saveMutation.mutateAsync({
          membershipId: membership.id,
          data: {
            phone: values.phone.trim(),
            daily_digest: values.daily_digest,
            screening_flags: values.screening_flags,
            kidding_watch: values.kidding_watch,
            overdue_critical: values.overdue_critical,
            feed_reorder: values.feed_reorder,
            movement_restriction: values.movement_restriction,
            verified: values.verified,
          },
        });
        if (!farmScope()) return;
        toast.success(t("team.notifications.savedToast"));
        await queryClient.invalidateQueries({
          queryKey:
            getGetNotificationPrefsApiTeamWorkersMembershipIdNotificationsGetQueryKey(
              membership.id,
            ),
        });
        onClose();
      } catch (err) {
        if (!farmScope()) return;
        const message = mutationErrorMessage(err);
        setFormError(message);
        toast.error(message);
      }
    });
  }

  const busy = isSubmitting || saveFlight.pending;

  return (
    <Dialog
      open
      onOpenChange={(open) => !open && !busy && onClose()}
    >
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t("team.notifications.title", { name })}</DialogTitle>
          <DialogDescription>{t("team.notifications.description")}</DialogDescription>
        </DialogHeader>
        <form onSubmit={handleSubmit(onSubmit)} noValidate>
          <fieldset
            disabled={readOnly || busy}
            className="space-y-4"
            data-readonly={readOnly || undefined}
          >
          {formError && (
            <p role="alert" className="text-sm text-destructive">
              {formError}
            </p>
          )}
          {readOnly && (
            <p className="text-sm text-muted-foreground">
              {t("team.notifications.readOnlyHint")}
            </p>
          )}
          {prefs === null && (
            <p className="text-sm text-muted-foreground">
              {t("team.notifications.noneYet")}
            </p>
          )}
          <div className="space-y-1.5">
            <Label htmlFor="notification-phone">{t("team.notifications.phoneLabel")}</Label>
            <Input
              id="notification-phone"
              type="tel"
              inputMode="tel"
              maxLength={20}
              autoComplete="tel"
              placeholder={t("team.notifications.phonePlaceholder")}
              aria-invalid={Boolean(errors.phone) || undefined}
              aria-describedby={errors.phone ? "notification-phone-error" : undefined}
              {...register("phone")}
            />
            {errors.phone && (
              <p id="notification-phone-error" role="alert" className="text-sm text-destructive">
                {errors.phone.message}
              </p>
            )}
          </div>
          <div className="space-y-2">
            <h3 className="text-sm font-medium">{t("team.notifications.classesTitle")}</h3>
            <p className="text-sm text-muted-foreground">
              {t("team.notifications.classesHint")}
            </p>
            <div className="space-y-2">
              {/* Without Photo screening there is no screening flag to send
                  (ui-bug-09). The hidden class keeps its saved value: the
                  save below still sends every class as it was. */}
              {ALERT_CLASSES.filter(
                (alertClass) => screeningAlerts || alertClass.field !== "screening_flags",
              ).map((alertClass) => {
                const controlId = `notification-${alertClass.field}`;
                const labelId = `${controlId}-label`;
                return (
                  <div key={alertClass.field} className="flex items-center gap-2 text-sm">
                    <Checkbox
                      id={controlId}
                      aria-labelledby={labelId}
                      checked={values[alertClass.field] ?? false}
                      disabled={readOnly}
                      onCheckedChange={(checked) =>
                        setValue(alertClass.field, checked === true)
                      }
                    />
                    <Label id={labelId} htmlFor={controlId} className="font-normal">
                      {t(alertClass.labelKey)}
                    </Label>
                  </div>
                );
              })}
            </div>
          </div>
          <div className="space-y-1.5 rounded-lg border bg-muted/40 p-3">
            <div className="flex items-center gap-2 text-sm">
              <Checkbox
                id="notification-verified"
                aria-labelledby="notification-verified-label"
                checked={values.verified ?? false}
                disabled={readOnly}
                onCheckedChange={(checked) => setValue("verified", checked === true)}
              />
              <Label id="notification-verified-label" htmlFor="notification-verified" className="font-normal">
                {t("team.notifications.verified")}
              </Label>
            </div>
            <p className="text-xs text-muted-foreground">
              {t("team.notifications.verifiedHint")}
            </p>
          </div>
          </fieldset>
          {/* The footer stays OUTSIDE the disabled fieldset: a read-only
           * manager must always be able to close the dialog. */}
          <DialogFooter>
            <Button type="button" variant="outline" disabled={busy} onClick={onClose}>
              {t("common.cancel")}
            </Button>
            <Button
              type="submit"
              disabled={authority.blocked || readOnly || busy}
            >
              {busy
                ? t("team.notifications.saving")
                : formError
                  ? t("team.notifications.retrySave")
                  : t("common.save")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Create/edit role dialog. Permissions the editor cannot grant remain
 * visible and, when already selected, are preserved in the update payload. */
function RoleDialog({
  role,
  team,
  can,
  isOwner,
  onClose,
  authority,
}: {
  role: RoleOut | null;
  team: TeamOut;
  can: (code: string) => boolean;
  isOwner: boolean;
  onClose: () => void;
  authority: TeamAuthority;
}) {
  const mutationErrorMessage = useTeamMutationError();
  const t = useT();
  const invalidate = useInvalidateTeam();
  const createMutation = useCreateRoleApiTeamRolesPost();
  const updateMutation = useUpdateRoleApiTeamRolesRoleIdPut();
  const saveFlight = useSingleFlight();
  const [formError, setFormError] = useState<string | null>(null);
  const canGrant = (code: string) => can(code) && (isOwner || code !== "team.manage");
  const [selected, setSelected] = useState<Set<string>>(
    () => {
      const initial = new Set(role?.permissions ?? []);
      // Repair an action-only role when this editor can grant its missing
      // view dependency. Dependencies they cannot grant stay untouched and
      // visibly flagged rather than being silently discarded.
      for (const code of initial) {
        const dependency = PERMISSION_DEPENDENCIES[code];
        if (dependency && canGrant(dependency)) initial.add(dependency);
      }
      return initial;
    },
  );
  // Rebuilt when the language changes so the validation message localises.
  const localizedSchema = useMemo(() => buildRoleSchema(t), [t]);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<RoleValues>({
    resolver: zodResolver(localizedSchema),
    defaultValues: { name: role?.name ?? "", description: role?.description ?? "" },
  });

  function togglePerm(code: string, checked: boolean) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (checked) {
        next.add(code);
        const dependency = PERMISSION_DEPENDENCIES[code];
        if (dependency && canGrant(dependency)) next.add(dependency);
      } else {
        next.delete(code);
      }
      return next;
    });
  }

  async function onSubmit(values: RoleValues) {
    if (!authority.canStart()) return;
    await saveFlight.run(async () => {
      const farmScope = captureFarmScope();
      setFormError(null);
      const data = {
        name: values.name.trim(),
        description: values.description?.trim() || null,
        permissions: [...selected],
      };
      try {
        if (role) {
          await updateMutation.mutateAsync({
            roleId: role.id,
            data: { ...data, expected_revision: role.revision },
          });
          if (!farmScope()) return;
          toast.success(t("team.toast.roleSaved"));
        } else {
          await createMutation.mutateAsync({ data });
          if (!farmScope()) return;
          toast.success(t("team.toast.roleCreated"));
        }
        await invalidate();
        onClose();
      } catch (err) {
        if (!farmScope()) return;
        // A 409 means another admin already changed this role, so the
        // `expected_revision` closed over here is stale. Without refreshing
        // the cache a retry replays the same stale revision and is guaranteed
        // to 409 forever. The parent keys this dialog by the refreshed
        // revision, so invalidation remounts a truthful editor instead of
        // preserving stale permissions and overwriting the other admin.
        if (err instanceof ApiError && err.status === 409) await invalidate();
        const message = mutationErrorMessage(err);
        setFormError(message);
        toast.error(message);
      }
    });
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => !open && !isSubmitting && !saveFlight.pending && onClose()}
    >
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{role ? t("team.roles.editTitle", { name: role.name }) : t("team.roles.new")}</DialogTitle>
        </DialogHeader>
        <form onSubmit={handleSubmit(onSubmit)} noValidate>
          <fieldset
            disabled={authority.blocked || isSubmitting || saveFlight.pending}
            className="space-y-4"
          >
          {formError && (
            <p role="alert" className="text-sm text-destructive">
              {formError}
            </p>
          )}
          <div className="space-y-1.5">
            <Label htmlFor="role-name">{t("team.roles.nameLabel")}</Label>
            <Input
              id="role-name"
              maxLength={80}
              placeholder={t("team.roles.namePlaceholder")}
              autoFocus
              aria-invalid={Boolean(errors.name) || undefined}
              aria-describedby={errors.name ? "role-name-error" : undefined}
              {...register("name")}
            />
            {errors.name && (
              <p id="role-name-error" role="alert" className="text-sm text-destructive">
                {errors.name.message}
              </p>
            )}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="role-description">{t("team.roles.descriptionLabel")}</Label>
            <Input
              id="role-description"
              maxLength={255}
              placeholder={t("team.roles.descriptionPlaceholder")}
              aria-invalid={Boolean(errors.description) || undefined}
              aria-describedby={errors.description ? "role-description-error" : undefined}
              {...register("description")}
            />
            {errors.description && (
              <p
                id="role-description-error"
                role="alert"
                className="text-sm text-destructive"
              >
                {errors.description.message}
              </p>
            )}
          </div>
          <div className="space-y-2">
            <h3 className="text-sm font-medium">{t("team.roles.permissionsTitle")}</h3>
            <p className="text-sm text-muted-foreground">
              {t("team.roles.permissionsHint")}
            </p>
            <div className="grid gap-3 sm:grid-cols-2">
              {team.permission_groups.map((g) => (
                <fieldset key={g.group} className="space-y-1.5">
                  <legend className="text-sm font-medium">{g.group}</legend>
                  {g.codes.map((code) => {
                    const held = can(code);
                    const grantable = canGrant(code);
                    const checked = selected.has(code);
                    const dependency = PERMISSION_DEPENDENCIES[code];
                    const missingDependency = dependency ? !selected.has(dependency) : false;
                    const requiredBy = Object.entries(PERMISSION_DEPENDENCIES)
                      .filter(([action, view]) => view === code && selected.has(action))
                      .map(([action]) => action);
                    const disabled =
                      !grantable ||
                      (checked && requiredBy.length > 0) ||
                      (!checked && Boolean(dependency) && missingDependency && !canGrant(dependency));
                    const controlId = `permission-${code.replaceAll(".", "-")}`;
                    const labelId = `${controlId}-label`;
                    return (
                      <div
                        key={code}
                        className="flex items-start gap-2 text-sm data-[disabled=true]:text-muted-foreground"
                        data-disabled={disabled}
                      >
                        <Checkbox
                          id={controlId}
                          aria-labelledby={labelId}
                          checked={checked}
                          disabled={disabled}
                          onCheckedChange={(value) => togglePerm(code, value === true)}
                        />
                        <span>
                          <Label id={labelId} htmlFor={controlId} className="inline text-sm">
                            {team.permission_labels[code] ?? code}
                          </Label>
                          {!grantable && checked && (
                            <span className="ml-1 text-xs">{t("team.roles.retainedHint")}</span>
                          )}
                          {!grantable && !checked && (
                            <span className="ml-1 text-xs">
                              {held && code === "team.manage"
                                ? t("team.roles.ownerGrantOnlyHint")
                                : t("team.roles.cannotGrantHint")}
                            </span>
                          )}
                          {missingDependency && (
                            <span className="block text-xs text-warning-tint-foreground">
                              {t("team.roles.requiresHint", {
                                label: team.permission_labels[dependency] ?? dependency,
                              })}
                            </span>
                          )}
                          {requiredBy.length > 0 && (
                            <span className="block text-xs text-muted-foreground">
                              {t("team.roles.requiredByHint", {
                                labels: requiredBy
                                  .map((action) => team.permission_labels[action] ?? action)
                                  .join(", "),
                              })}
                            </span>
                          )}
                        </span>
                      </div>
                    );
                  })}
                </fieldset>
              ))}
            </div>
          </div>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={isSubmitting || saveFlight.pending}
              onClick={onClose}
            >
              {t("common.cancel")}
            </Button>
            <Button
              type="submit"
              disabled={authority.blocked || isSubmitting || saveFlight.pending}
            >
              {isSubmitting || saveFlight.pending
                ? t("team.roles.saving")
                : formError
                  ? role
                    ? t("team.roles.retrySave")
                    : t("team.roles.retryCreate")
                  : role
                    ? t("team.roles.save")
                    : t("team.roles.create")}
            </Button>
          </DialogFooter>
          </fieldset>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** What data migration b5d7f9a1c3e6 took off an unedited Farm Manager role:
 * Plan (simulation.view) and Money (finance.view). The notice's words name
 * exactly these, so a notice of any other kind is not rendered with them. */
const PLAN_AND_MONEY_NOTICE = "manager_plan_and_money";
const PLAN = "simulation.view";
const MONEY = "finance.view";

/** Which words fit what the role still lacks: both, only Plan, or only Money. */
function noticeVariant(missing: readonly string[]): "both" | "plan" | "money" | null {
  const plan = missing.includes(PLAN);
  const money = missing.includes(MONEY);
  if (plan && money) return "both";
  if (plan) return "plan";
  if (money) return "money";
  return null;
}

/** The farm owner's one-time notice for a Farm Manager role the upgrade
 * trimmed (ui-bug-01). Give back re-adds what the role still lacks through
 * the ordinary role update, with the server's true description and the
 * role's current revision; Keep as is answers the notice and makes older role
 * forms stale. Either one, or the owner's own save of the role, closes it. */
function RoleChangeNotice({
  notice,
  role,
  authority,
}: {
  notice: RoleChangeNoticeOut;
  role: RoleOut;
  authority: TeamAuthority;
}) {
  const t = useT();
  const invalidate = useInvalidateTeam();
  const mutationErrorMessage = useMutationError();
  const updateMutation = useUpdateRoleApiTeamRolesRoleIdPut();
  const dismissMutation = useDismissRoleChangeApiTeamRoleChangesNoticeIdDismissPost();
  const flight = useSingleFlight();
  const [error, setError] = useState<string | null>(null);
  const variant = noticeVariant(notice.missing_permissions);
  const titleId = `role-change-${notice.notice_id}-title`;
  const scope = `team:roleChange:${notice.notice_id}`;

  async function settle(action: "giveBack" | "keep") {
    if (!authority.canStart()) return;
    await flight.run(async () => {
      const farmScope = captureFarmScope();
      setError(null);
      try {
        if (action === "giveBack") {
          await updateMutation.mutateAsync({
            roleId: role.id,
            data: {
              name: role.name,
              description: notice.give_back_description,
              permissions: [...new Set([...role.permissions, ...notice.missing_permissions])],
              expected_revision: role.revision,
            },
          });
          if (!farmScope()) return;
          toast.success(t("team.roleChange.givenBack", { name: role.name }), { scope });
        } else {
          await dismissMutation.mutateAsync({ noticeId: notice.notice_id });
          if (!farmScope()) return;
          toast.success(t("team.roleChange.kept", { name: role.name }), { scope });
        }
        await invalidate();
      } catch (err) {
        if (!farmScope()) return;
        // The notice or the role changed since this snapshot (another tab, a
        // team admin): refresh first, so what is shown and any retry are
        // built from the current state.
        if (err instanceof ApiError && (err.status === 404 || err.status === 409)) {
          await invalidate();
        }
        const message = mutationErrorMessage(err);
        setError(message);
        toast.error(message, { scope });
      }
    });
  }

  if (variant === null) return null;
  const titleKey =
    variant === "both"
      ? "team.roleChange.title"
      : variant === "plan"
        ? "team.roleChange.titlePlan"
        : "team.roleChange.titleMoney";
  const bodyKey =
    variant === "both"
      ? "team.roleChange.body"
      : variant === "plan"
        ? "team.roleChange.bodyPlan"
        : "team.roleChange.bodyMoney";
  const busy = authority.blocked || flight.pending;
  return (
    <section
      aria-labelledby={titleId}
      data-testid={`role-change-notice-${notice.notice_id}`}
      className="flex flex-col gap-3 rounded-lg border border-info/40 bg-info-tint p-4 text-sm text-info-tint-foreground dark:border-info/30 sm:flex-row sm:items-center sm:justify-between"
    >
      <div className="flex gap-3">
        <ShieldCheck aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
        <div className="space-y-1">
          <h2 id={titleId} className="font-medium">
            {t(titleKey, { name: role.name })}
          </h2>
          <p>{t(bodyKey)}</p>
          {error && (
            <p role="alert" className="text-destructive">
              {error}
            </p>
          )}
        </div>
      </div>
      <div className="flex flex-wrap gap-2 sm:shrink-0">
        <Button
          type="button"
          size="sm"
          disabled={busy}
          data-testid={`role-change-keep-${notice.notice_id}`}
          onClick={() => void settle("keep")}
        >
          {t("team.roleChange.keep")}
        </Button>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={busy}
          data-testid={`role-change-give-back-${notice.notice_id}`}
          onClick={() => void settle("giveBack")}
        >
          {t("team.roleChange.giveBack")}
        </Button>
      </div>
    </section>
  );
}

function RoleCard({
  role,
  team,
  canManageRole,
  onEdit,
  authority,
}: {
  role: RoleOut;
  team: TeamOut;
  canManageRole: boolean;
  onEdit: (role: RoleOut) => void;
  authority: TeamAuthority;
}) {
  const mutationErrorMessage = useTeamMutationError();
  const t = useT();
  const invalidate = useInvalidateTeam();
  const deleteMutation = useDeleteRoleApiTeamRolesRoleIdDelete();
  const deleteLock = useRef(false);
  const [deleteSettling, setDeleteSettling] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);
  const memberCount = role.member_count ?? 0;
  const managerRole = role.permissions.includes("team.manage");
  const scopeHint = !canManageRole
    ? managerRole
      ? t("team.roles.ownerOnlyHint")
      : t("team.roles.ceilingHint")
    : undefined;
  const deleteHint = scopeHint ?? (role.code
    ? t("team.roles.presetDeleteHint")
    : memberCount > 0
      ? t("team.roles.assignedDeleteHint")
      : undefined);

  async function deleteRole() {
    if (!authority.canStart() || deleteLock.current || deleteHint !== undefined) return;
    deleteLock.current = true;
    setDeleteSettling(true);
    setDeleteError(null);
    const farmScope = captureFarmScope();
    try {
      await deleteMutation.mutateAsync({ roleId: role.id });
      if (!farmScope()) return;
      toast.success(t("team.toast.roleDeleted"));
      // The cached card survives while /api/team refetches. Hold both actions
      // through that refresh so the deleted role cannot be edited or deleted
      // again from the stale card.
      await invalidate();
    } catch (err) {
      if (!farmScope()) return;
      const message = mutationErrorMessage(err);
      setDeleteError(message);
      toast.error(message);
    } finally {
      deleteLock.current = false;
      setDeleteSettling(false);
    }
  }

  function editRole() {
    // The ref closes the same-render gap before deleteSettling can paint.
    if (
      !authority.canStart() ||
      deleteLock.current ||
      deleteSettling ||
      deleteMutation.isPending
    ) return;
    onEdit(role);
  }

  return (
    <Card className="gap-3 p-4">
      <div className="flex flex-col items-start justify-between gap-3 sm:flex-row">
        <div>
          <span className="font-medium">{role.name}</span>{" "}
          {role.code && (
            <Badge variant="secondary">
              <Lock aria-hidden="true" className="size-3" />
              {t("team.roles.preset")}
            </Badge>
          )}
          <div className="text-sm text-muted-foreground">{role.description ?? "—"}</div>
          <div className="text-xs text-muted-foreground">
            {t(memberCount === 1 ? "team.roles.memberCount_one" : "team.roles.memberCount_many", {
              count: memberCount,
            })}
            {role.code && t("team.roles.presetSuffix")}
          </div>
        </div>
        <div className="flex w-full flex-wrap gap-2 sm:w-auto sm:shrink-0">
          <Button
            size="sm"
            variant="outline"
            disabled={
              authority.blocked ||
              scopeHint !== undefined ||
              deleteSettling ||
              deleteMutation.isPending
            }
            title={scopeHint}
            onClick={editRole}
          >
            {t("team.actions.edit")}
          </Button>
          <Button
            size="sm"
            variant="destructive"
            disabled={
              authority.blocked ||
              deleteHint !== undefined ||
              deleteSettling ||
              deleteMutation.isPending
            }
            title={deleteHint}
            onClick={() => setConfirmDeleteOpen(true)}
          >
            {t("team.actions.delete")}
          </Button>
        </div>
      </div>
      <Dialog
        open={confirmDeleteOpen}
        onOpenChange={(nextOpen) => {
          if (!nextOpen && (deleteLock.current || deleteMutation.isPending)) return;
          setConfirmDeleteOpen(nextOpen);
        }}
      >
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{t("team.roles.deleteTitle", { name: role.name })}</DialogTitle>
          </DialogHeader>
          <p className="text-sm text-muted-foreground">
            {t("team.roles.deleteBody")}
          </p>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setConfirmDeleteOpen(false)}>
              {t("common.cancel")}
            </Button>
            <Button
              type="button"
              variant="destructive"
              onClick={() => {
                setConfirmDeleteOpen(false);
                void deleteRole();
              }}
            >
              {t("team.roles.deleteConfirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      {deleteError && (
        <div className="flex flex-wrap items-center gap-2">
          <span role="alert" className="text-xs text-destructive">
            {deleteError}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={authority.blocked || deleteSettling || deleteMutation.isPending}
            onClick={() => void deleteRole()}
          >
            {t("team.roles.retryDelete")}
          </Button>
        </div>
      )}
      <div className="flex flex-wrap gap-1">
        {role.permissions.length === 0 ? (
          <span className="text-xs text-muted-foreground">{t("team.roles.noPermissions")}</span>
        ) : (
          role.permissions.map((code) => (
            <Badge key={code} variant="secondary">
              {team.permission_labels[code] ?? code}
            </Badge>
          ))
        )}
      </div>
    </Card>
  );
}

function TeamPageContent({ perms }: { perms: PermissionsState }) {
  const { user } = useAuth();
  const { can, isOwner, capabilities } = perms;
  const t = useT();
  const allowed = can("team.manage");
  const queryClient = useQueryClient();

  const [workerOpen, setWorkerOpen] = useState(false);
  type ResetTarget = {
    membership: MembershipOut;
    release: () => void;
    mode: CredentialMode;
  };
  const [resetTarget, setResetTarget] = useState<ResetTarget | null>(null);
  const resetTargetRef = useRef<ResetTarget | null>(null);
  const [notificationsTarget, setNotificationsTarget] = useState<MembershipOut | null>(null);
  const [roleDialog, setRoleDialog] = useState<{ role: RoleOut | null } | null>(null);
  // ui-bug-09: this server's SMS switch and tablet PIN length, from the same
  // permissions answer the gate waited for.
  const pinRule = pinLengthRule(capabilities);
  const openNotifications = capabilities.sms
    ? (membership: MembershipOut) => setNotificationsTarget(membership)
    : null;

  const query = useTeamPageApiTeamGet({ query: { enabled: allowed } });
  const payload = query.data?.status === 200 ? query.data.data : undefined;
  const authority: TeamAuthority = {
    blocked: query.fetchStatus !== "idle" || query.isError,
    // Read the cache synchronously as well as disabling painted controls.
    // TanStack batches observer renders, so another click can otherwise land
    // after invalidateQueries starts a replacement GET but before React shows
    // query.isFetching. A failed background GET also leaves cached rows on
    // screen; status=error keeps those stale controls inert until retry wins.
    canStart: () => {
      const state = queryClient.getQueryState(getTeamPageApiTeamGetQueryKey());
      return state?.status === "success" && state.fetchStatus === "idle";
    },
  };

  if (query.isLoading || !payload) {
    if (query.isError) {
      return (
        <div className="space-y-3" role="alert">
          <p className="text-sm text-destructive">
            {query.error instanceof ApiError
              ? mapServerError(t, query.error.detail, query.error.status, query.error.code)
              : t("team.loadFailed")}
          </p>
          <Button type="button" variant="outline" onClick={() => void query.refetch()}>
            {t("team.retryTeam")}
          </Button>
        </div>
      );
    }
    return (
      <div className="space-y-6">
        <PageHeader
        title={t("team.title")}
        description={t("team.headerDescription")}
      />
        <div role="status" aria-live="polite">
          <span className="sr-only">{t("team.loading")}</span>
          <PageSkeleton cards={2} />
        </div>
      </div>
    );
  }

  const roles = payload.roles;
  const assignableRoles = roles.filter(
    (role) => roleWithinCeiling(role, can, isOwner),
  );
  // The dialog state records which role was opened, while the query payload
  // owns its current revision. A 409 invalidation must therefore remount the
  // editor from the refreshed role instead of retrying the stale revision (or
  // preserving stale permissions and overwriting a concurrent admin).
  const currentDialogRole = roleDialog?.role
    ? payload.roles.find((role) => role.id === roleDialog.role?.id)
    : null;
  function isProtectedTarget(membership: MembershipOut): boolean {
    if (isOwner) return false;
    const role = roles.find((candidate) => candidate.id === membership.role_id);
    return role ? !roleWithinCeiling(role, can, isOwner) : false;
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title={t("team.title")}
        description={t("team.headerDescription")}
        actions={isOwner && user ? <>
          <AccountDialog name={user.name} email={user.email} passwordOnly />
          <OwnershipTransferDialog memberships={payload.memberships} isOwner={isOwner} blocked={authority.blocked} canStart={authority.canStart} />
        </> : undefined}
      />

      {/* Deliberately NOT the shared StaleDataNotice: stale team data is not
          just informational — authority checks freeze every action until a
          fresh snapshot lands, so this banner is an assertive alert that
          blocks work rather than an informational status. Keep the two
          contracts separate. */}
      {query.isError && (
        <div className="space-y-3" role="alert">
          <p className="text-sm text-destructive">
            {t("team.staleBanner")}
          </p>
          <Button
            type="button"
            variant="outline"
            disabled={query.isFetching}
            onClick={() => void query.refetch()}
          >
            {t("team.retryRefresh")}
          </Button>
        </div>
      )}

      {authority.blocked && !query.isError && (
        <p className="text-sm text-muted-foreground" role="status">
          {t("team.waitingForData")}
        </p>
      )}

      {isOwner &&
        (payload.role_changes ?? [])
          .filter(
            (notice) =>
              notice.kind === PLAN_AND_MONEY_NOTICE &&
              noticeVariant(notice.missing_permissions) !== null,
          )
          .map((notice) => {
            const role = roles.find((candidate) => candidate.id === notice.role_id);
            return role ? (
              <RoleChangeNotice
                key={notice.notice_id}
                notice={notice}
                role={role}
                authority={authority}
              />
            ) : null;
          })}

      <DataTableCard
        title={t("team.workers.title")}
        description={
          isOwner
            ? t("team.workers.descriptionOwner")
            : t("team.workers.descriptionManager")
        }
        actions={
          // POST /api/team/workers is owner-only, so offering the dialog to a
          // delegated team.manage holder can only ever end in a 403.
          isOwner ? (
            <Button
              disabled={authority.blocked}
              onClick={() => {
                if (!authority.canStart()) return;
                setWorkerOpen(true);
              }}
            >
              {t("team.workerForm.title")}
            </Button>
          ) : undefined
        }
      >
        {!capabilities.sms && (
          <p className="mb-3 text-sm text-muted-foreground" data-testid="team-sms-not-available">
            {t("team.sms.notAvailable")}
          </p>
        )}
        {payload.memberships.length === 0 ? (
          <EmptyState
            icon={Users}
            title={t("team.workers.emptyTitle")}
            description={t("team.workers.emptyDescription")}
          >
            {isOwner && (
              <Button
                variant="outline"
                size="sm"
                disabled={authority.blocked}
                onClick={() => {
                  if (!authority.canStart()) return;
                  setWorkerOpen(true);
                }}
              >
                {t("team.workerForm.title")}
              </Button>
            )}
          </EmptyState>
        ) : (
          <>
          {/* Below md the 5-column workers table becomes a card per worker
           * (same controls, ≥44px actions). */}
          <div className="space-y-2 md:hidden">
            {payload.memberships.map((m) => (
              <WorkerCard
                key={m.id}
                m={m}
                roles={payload.roles}
                can={can}
                isSelf={m.email === user?.email}
                isOwner={isOwner}
                protectedTarget={isProtectedTarget(m)}
                authority={authority}
                idPrefix="card"
                onReset={(membership, release, mode) => {
                  resetTargetRef.current?.release();
                  const target = { membership, release, mode };
                  resetTargetRef.current = target;
                  setResetTarget(target);
                }}
                onNotifications={openNotifications}
              />
            ))}
          </div>
          <div className="hidden md:block">
          <Table className="min-w-[760px]">
            <TableHeader>
              <TableRow>
                <TableHead>{t("team.table.name")}</TableHead>
                <TableHead>{t("team.table.email")}</TableHead>
                <TableHead>{t("team.table.role")}</TableHead>
                <TableHead>{t("team.table.status")}</TableHead>
                <TableHead><span className="sr-only">{t("team.table.actions")}</span></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {payload.memberships.map((m) => (
                <WorkerRow
                  key={m.id}
                  m={m}
                  roles={payload.roles}
                  can={can}
                  isSelf={m.email === user?.email}
                  isOwner={isOwner}
                  protectedTarget={isProtectedTarget(m)}
                  authority={authority}
                  idPrefix="row"
                  onReset={(membership, release, mode) => {
                    resetTargetRef.current?.release();
                    const target = { membership, release, mode };
                    resetTargetRef.current = target;
                    setResetTarget(target);
                  }}
                  onNotifications={openNotifications}
                />
              ))}
            </TableBody>
          </Table>
          </div>
          </>
        )}
      </DataTableCard>

      <DataTableCard
        title={t("team.roles.title")}
        description={t("team.roles.description")}
        actions={
          <Button
            variant="outline"
            disabled={authority.blocked}
            onClick={() => {
              if (authority.canStart()) setRoleDialog({ role: null });
            }}
          >
            {t("team.roles.new")}
          </Button>
        }
      >
        {payload.roles.length === 0 ? (
          <EmptyState
            icon={ShieldCheck}
            title={t("team.roles.emptyTitle")}
            description={t("team.roles.emptyDescription")}
          >
            <Button
              variant="outline"
              size="sm"
              disabled={authority.blocked}
              onClick={() => {
                if (authority.canStart()) setRoleDialog({ role: null });
              }}
            >
              {t("team.roles.emptyCta")}
            </Button>
          </EmptyState>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {payload.roles.map((r) => (
              <RoleCard
                key={r.id}
                role={r}
                team={payload}
                canManageRole={roleWithinCeiling(r, can, isOwner)}
                onEdit={(role) => setRoleDialog({ role })}
                authority={authority}
              />
            ))}
          </div>
        )}
      </DataTableCard>

      {/* security-02: the shared tablets set up for this farm, with revoke. */}
      <TabletsCard />

      {isOwner && (
        <AddWorkerDialog
          open={workerOpen}
          onOpenChange={setWorkerOpen}
          roles={assignableRoles}
          authority={authority}
          pinRule={pinRule}
        />
      )}
      {resetTarget && (
        <ResetPasswordDialog
          key={`${resetTarget.membership.id}-${resetTarget.mode}`}
          credentialMode={resetTarget.mode}
          membership={resetTarget.membership}
          authority={authority}
          pinRule={pinRule}
          onClose={() => {
            const closingTarget = resetTarget;
            if (resetTargetRef.current === closingTarget) {
              closingTarget.release();
              resetTargetRef.current = null;
            }
            setResetTarget((current) =>
              current === closingTarget ? null : current,
            );
          }}
        />
      )}
      {notificationsTarget && capabilities.sms && (
        <NotificationPrefsDialog
          key={notificationsTarget.id}
          membership={notificationsTarget}
          isOwner={isOwner}
          authority={authority}
          screeningAlerts={capabilities.screening}
          onClose={() => setNotificationsTarget(null)}
        />
      )}
      {roleDialog && (roleDialog.role === null || currentDialogRole) && (
        <RoleDialog
          key={
            currentDialogRole
              ? `${currentDialogRole.id}:${currentDialogRole.revision}`
              : "new"
          }
          role={currentDialogRole ?? null}
          team={payload}
          can={can}
          isOwner={isOwner}
          onClose={() => setRoleDialog(null)}
          authority={authority}
        />
      )}
    </div>
  );
}

export default function TeamPage() {
  const perms = usePermissions();
  const t = useT();
  return (
    <PermissionGate
      perms={perms}
      perm="team.manage"
      label={t("team.title")}
      description={t("team.headerDescription")}
      cards={2}
      announce
    >
      <TeamPageContent perms={perms} />
    </PermissionGate>
  );
}
