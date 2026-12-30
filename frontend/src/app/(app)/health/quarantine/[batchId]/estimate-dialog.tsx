"use client";

/**
 * Repair 5 (VR9, IR39): the vet's word on a pregnancy recorded from an
 * estimate (the seller's word, a scan): how far on she is, which re-dates her
 * kidding day and the duties that follow it, or that she is not pregnant, which
 * closes the estimate and records no loss.
 */

import { useState } from "react";

import { useCorrectEstimatedPregnancyApiBreedingRecordIdCorrectEstimatePost } from "@/api/generated/endpoints";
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
import { farmToday } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { parseCount } from "@/lib/lab-tests";
import { mapServerError } from "@/lib/server-error-phrases";
import { toast } from "@/lib/toast";

const LONGEST_GESTATION = 160;

export interface EstimateTarget {
  recordId: number;
  tag: string;
  /** Today's gestation day by the record. */
  day: number | null;
  answer: "stage" | "not-pregnant";
}

export function EstimateDialog({
  target,
  onClose,
  onSaved,
}: {
  target: EstimateTarget;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useT();
  const [days, setDays] = useState("");
  const [seenOn, setSeenOn] = useState(farmToday());
  const [vet, setVet] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const save = useCorrectEstimatedPregnancyApiBreedingRecordIdCorrectEstimatePost();
  const stage = target.answer === "stage";
  const typed = parseCount(days);
  const dayOk = typed.kind === "ok" && typed.value >= 1 && typed.value <= LONGEST_GESTATION;
  const ready = (!stage || dayOk) && seenOn !== "" && vet.trim() !== "" && reason.trim() !== "";

  async function submit() {
    if (!ready) return;
    setError(null);
    try {
      const response = await save.mutateAsync({
        recordId: target.recordId,
        data: {
          ...(stage && typed.kind === "ok" ? { gestation_day: typed.value } : { not_pregnant: true }),
          seen_on: seenOn,
          vet_name: vet.trim(),
          reason: reason.trim(),
        },
      });
      if (response.status !== 200) return;
      toast.success(t("quarantine.estimate.saved"));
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
      <DialogContent data-testid="estimate-dialog">
        <DialogHeader>
          <DialogTitle>
            {t(stage ? "quarantine.estimate.stageTitle" : "quarantine.estimate.wrongTitle", { tag: target.tag })}
          </DialogTitle>
          <DialogDescription>
            {t(stage ? "quarantine.estimate.stageHint" : "quarantine.estimate.wrongHint")}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          {stage ? (
            <div className="space-y-1">
              <Label htmlFor="estimate-days">{t("quarantine.estimate.days")}</Label>
              <Input
                id="estimate-days"
                inputMode="numeric"
                className="tabular-nums"
                value={days}
                aria-invalid={days.trim() !== "" && !dayOk}
                onChange={(event) => setDays(event.target.value)}
                data-testid="estimate-days"
              />
              {target.day != null ? (
                <p className="text-xs text-muted-foreground">
                  {t("quarantine.estimate.recordSays", { days: target.day })}
                </p>
              ) : null}
            </div>
          ) : null}
          <div className="space-y-1">
            <Label htmlFor="estimate-seen">{t("quarantine.estimate.seenOn")}</Label>
            <Input
              id="estimate-seen"
              type="date"
              max={farmToday()}
              value={seenOn}
              onChange={(event) => setSeenOn(event.target.value)}
              data-testid="estimate-seen"
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="estimate-vet">{t("quarantine.batch.vetName")}</Label>
            <Input
              id="estimate-vet"
              value={vet}
              maxLength={120}
              onChange={(event) => setVet(event.target.value)}
              data-testid="estimate-vet"
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="estimate-reason">{t("quarantine.estimate.reason")}</Label>
            <Input
              id="estimate-reason"
              value={reason}
              maxLength={500}
              onChange={(event) => setReason(event.target.value)}
              data-testid="estimate-reason"
            />
          </div>
          {error ? (
            <p className="text-sm text-destructive" role="alert" data-testid="estimate-error">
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
            data-testid="estimate-confirm"
          >
            {t("quarantine.estimate.save")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
