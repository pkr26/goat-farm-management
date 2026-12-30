"use client";

/**
 * Repair 7 (R58, R59, R61): the goats of this batch in the shed (its kids born
 * there and any herd goat isolated beside them included) that somebody left out of
 * a treatment, while that word stands. A duty whose every goat was left out closes
 * at once, so this is where a wrong one is put right: the goat is asked for again
 * from a day, today included. Mange and tick fever stay the owner's to say, as the
 * leave-out was.
 */

import { useState } from "react";

import { useLeaveOutRouteApiQuarantineStepsTaskIdLeaveOutPost } from "@/api/generated/endpoints";
import type { StandingLeaveOutOut } from "@/api/generated/models";
import { Button } from "@/components/ui/button";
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
import { ApiError } from "@/lib/api-client";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { useT } from "@/lib/i18n";
import type { MessageKey } from "@/lib/i18n/en";
import { mapServerError } from "@/lib/server-error-phrases";
import { toast } from "@/lib/toast";

import { AGAIN_WITHIN_DAYS, OWNER_LEAVE_OUT_KEYS } from "./leave-out-dialog";

function treatmentKey(titleKey: string): MessageKey {
  if (titleKey.startsWith("quarantine_mange")) return "quarantine.leftOutList.mange";
  if (titleKey.startsWith("quarantine_tick_fever")) return "quarantine.leftOutList.tickFever";
  return "quarantine.leftOutList.skin";
}

export function LeftOutList({
  rows,
  canManage,
  isOwner,
  onSaved,
}: {
  rows: readonly StandingLeaveOutOut[];
  canManage: boolean;
  isOwner: boolean;
  onSaved: () => void;
}) {
  const t = useT();
  const [takingBack, setTakingBack] = useState<StandingLeaveOutOut | null>(null);
  if (rows.length === 0) return null;
  return (
    <div className="mt-4 space-y-1" data-testid="quarantine-left-out">
      <p className="text-sm font-medium">{t("quarantine.leftOutList.title")}</p>
      <ul className="space-y-1">
        {rows.map((row) => (
          <li
            key={`${row.task_id}-${row.animal_id}`}
            className="flex flex-wrap items-center gap-2 text-sm"
            data-testid={`left-out-${row.task_id}-${row.animal_id}`}
          >
            <span>
              {t("quarantine.leftOutList.row", {
                tag: row.tag,
                treatment: t(treatmentKey(row.title_key)),
                date: formatDate(row.on),
                reason: row.reason,
              })}
              {row.asked_on != null ? (
                <span className="text-muted-foreground">
                  {" "}
                  {t("quarantine.leftOutList.askedOn", { date: formatDate(row.asked_on) })}
                </span>
              ) : null}
            </span>
            {canManage && (isOwner || !OWNER_LEAVE_OUT_KEYS.has(row.title_key)) ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setTakingBack(row)}
                data-testid={`take-back-${row.task_id}-${row.animal_id}`}
              >
                {t("quarantine.takeBack.open")}
              </Button>
            ) : null}
          </li>
        ))}
      </ul>
      {takingBack !== null ? (
        <TakeBackDialog
          key={`${takingBack.task_id}-${takingBack.animal_id}`}
          row={takingBack}
          onClose={() => setTakingBack(null)}
          onSaved={() => {
            setTakingBack(null);
            onSaved();
          }}
        />
      ) : null}
    </div>
  );
}

function TakeBackDialog({
  row,
  onClose,
  onSaved,
}: {
  row: StandingLeaveOutOut;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useT();
  const [from, setFrom] = useState(farmToday());
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const save = useLeaveOutRouteApiQuarantineStepsTaskIdLeaveOutPost();
  const ready = from !== "" && reason.trim() !== "";

  async function submit() {
    if (!ready) return;
    setError(null);
    try {
      const response = await save.mutateAsync({
        taskId: row.task_id,
        data: { animal_ids: [row.animal_id], reason: reason.trim(), again_on: from },
      });
      if (response.status !== 200) return;
      toast.success(t("quarantine.takeBack.saved", { tag: row.tag, date: formatDate(from) }));
      onSaved();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? mapServerError(t, err.detail, err.status, err.code, err)
          : t("common.somethingWentWrong"),
      );
    }
  }

  return (
    <Dialog open onOpenChange={(next) => (next ? null : onClose())}>
      <DialogContent data-testid="take-back-dialog">
        <DialogHeader>
          <DialogTitle>
            {t("quarantine.takeBack.title", { tag: row.tag, treatment: t(treatmentKey(row.title_key)) })}
          </DialogTitle>
          <DialogDescription>
            {t("quarantine.takeBack.why", { date: formatDate(row.on), reason: row.reason })}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1">
            <Label htmlFor="take-back-day">{t("quarantine.takeBack.day")}</Label>
            <Input
              id="take-back-day"
              type="date"
              min={farmToday()}
              max={addDays(farmToday(), AGAIN_WITHIN_DAYS)}
              value={from}
              onChange={(event) => setFrom(event.target.value)}
              data-testid="take-back-day"
            />
            <p className="text-xs text-muted-foreground">{t("quarantine.takeBack.hint")}</p>
          </div>
          <div className="space-y-1">
            <Label htmlFor="take-back-reason">{t("quarantine.takeBack.reason")}</Label>
            <Input
              id="take-back-reason"
              value={reason}
              maxLength={255}
              onChange={(event) => setReason(event.target.value)}
              data-testid="take-back-reason"
            />
          </div>
          {error ? (
            <p className="text-sm text-destructive" role="alert" data-testid="take-back-error">
              {error}
            </p>
          ) : null}
        </div>
        <DialogFooter>
          <Button type="button" variant="outline" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button
            type="button"
            disabled={!ready || save.isPending}
            onClick={() => void submit()}
            data-testid="take-back-confirm"
          >
            {t("quarantine.takeBack.save")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
