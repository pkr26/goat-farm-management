"use client";

/**
 * The farm's enrolled worker tablets (security-02).
 *
 * A manager enrols a shared tablet inside "Set up this tablet" on
 * /worker/login. Each enrolled tablet keeps a sign-in allowance of its own on
 * the server, so heavy or hostile traffic from elsewhere cannot stop its name
 * list loading. This card lists the farm's live tablets (who set each up,
 * when it was last used, which one is this device) and revokes one no longer
 * in use. Revoking does not stop PIN sign-in on that tablet; the confirm says
 * so, and what to do about a lost tablet.
 *
 * GET /api/team/tablets and DELETE /api/team/tablets/{id} need team.manage
 * (the page's own gate) and a password session.
 */

import { useQueryClient } from "@tanstack/react-query";
import { Tablet } from "lucide-react";
import { useState } from "react";

import {
  getListTabletsApiTeamTabletsGetQueryKey,
  revokeTabletApiTeamTabletsTabletIdDelete,
  useListTabletsApiTeamTabletsGet,
} from "@/api/generated/endpoints";
import type { TabletDeviceOut } from "@/api/generated/models";
import { DataTableCard } from "@/components/data-table-card";
import { EmptyState } from "@/components/empty-state";
import { ErrorState } from "@/components/error-state";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { formatFarmDateTime } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { useMutationError } from "@/lib/mutations";
import { toast } from "@/lib/toast";

export function TabletsCard() {
  const t = useT();
  const queryClient = useQueryClient();
  const mutationError = useMutationError();
  const query = useListTabletsApiTeamTabletsGet();
  const tablets = query.data?.status === 200 ? query.data.data.items : undefined;
  const [target, setTarget] = useState<TabletDeviceOut | null>(null);
  const [revoking, setRevoking] = useState(false);

  async function revoke(device: TabletDeviceOut) {
    if (revoking) return;
    setRevoking(true);
    try {
      await revokeTabletApiTeamTabletsTabletIdDelete(device.id);
      toast.success(t("team.tablets.revoked"));
      setTarget(null);
      await queryClient.invalidateQueries({ queryKey: getListTabletsApiTeamTabletsGetQueryKey() });
    } catch (error) {
      toast.error(mutationError(error));
    } finally {
      setRevoking(false);
    }
  }

  return (
    <div data-testid="team-tablets">
      <DataTableCard
        title={t("team.tablets.title")}
        description={t("team.tablets.description")}
        ariaBusy={query.isFetching}
      >
        {query.isPending ? (
          <p role="status" aria-live="polite" className="text-sm text-muted-foreground">
            {t("common.loading")}
          </p>
        ) : tablets === undefined ? (
          <ErrorState
            variant="inline"
            title={t("team.tablets.loadFailed")}
            onRetry={() => void query.refetch()}
            retryDisabled={query.isFetching}
          />
        ) : tablets.length === 0 ? (
          <EmptyState icon={Tablet} title={t("team.tablets.empty")} />
        ) : (
          <ul className="divide-y">
            {tablets.map((device) => (
              <li
                key={device.id}
                data-testid={`team-tablet-${device.id}`}
                className="flex flex-wrap items-center justify-between gap-3 py-3"
              >
                <div className="min-w-0 space-y-1">
                  <p className="flex flex-wrap items-center gap-2 font-medium">
                    <Tablet aria-hidden className="size-4 shrink-0 text-muted-foreground" />
                    <span className="break-words">
                      {device.label ?? t("team.tablets.name", { id: device.id })}
                    </span>
                    {device.this_device && (
                      <Badge variant="secondary">{t("team.tablets.thisDevice")}</Badge>
                    )}
                  </p>
                  <p className="text-sm text-muted-foreground">
                    {t("team.tablets.setUpBy", {
                      name: device.created_by_name ?? "—",
                      date: formatFarmDateTime(device.created_at),
                    })}
                  </p>
                  <p className="text-sm text-muted-foreground">
                    {device.last_seen_at
                      ? t("team.tablets.lastUsed", { date: formatFarmDateTime(device.last_seen_at) })
                      : t("team.tablets.notUsedYet")}
                  </p>
                </div>
                <Button
                  variant="outline"
                  className="h-11"
                  disabled={revoking}
                  onClick={() => setTarget(device)}
                >
                  {t("team.tablets.revoke")}
                </Button>
              </li>
            ))}
          </ul>
        )}
      </DataTableCard>
      <Dialog
        open={target !== null}
        onOpenChange={(open) => {
          if (!open && !revoking) setTarget(null);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("team.tablets.revokeTitle")}</DialogTitle>
            <DialogDescription>{t("team.tablets.revokeBody")}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              className="h-11"
              disabled={revoking}
              onClick={() => setTarget(null)}
            >
              {t("common.cancel")}
            </Button>
            <Button
              variant="destructive"
              className="h-11"
              disabled={revoking || target === null}
              data-testid="team-tablet-revoke-confirm"
              onClick={() => {
                if (target !== null) void revoke(target);
              }}
            >
              {t("team.tablets.revokeConfirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
