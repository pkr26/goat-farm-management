"use client";

/**
 * Repair 5 (R58): the goats a treatment step leaves out, with one reason (a
 * kid under the label's minimum age, the vet's word), posted together. With a
 * day, they are only put off and are asked again on it, on a duty of their
 * own. With none, a goat left out of the shed's first skin treatment is asked
 * about again at its repeat, with the reason (repair 6): the dialog says so, and
 * there it starts with the reason of last time. Mange and tick fever are the
 * owner's to leave out; so is leaving nobody to treat (the server refuses it
 * for anyone else).
 */

import { useState } from "react";

import { useLeaveOutRouteApiQuarantineStepsTaskIdLeaveOutPost } from "@/api/generated/endpoints";
import type { QuarantineStepOut } from "@/api/generated/models";
import { Button } from "@/components/ui/button";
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
import { ApiError } from "@/lib/api-client";
import { addDays, farmToday } from "@/lib/format";
import { useT } from "@/lib/i18n";
import { mapServerError } from "@/lib/server-error-phrases";
import { toast } from "@/lib/toast";

/** The furthest day a goat can be put off to (the server's own bound). */
export const AGAIN_WITHIN_DAYS = 60;

/** The treatments only the owner may leave a goat out of, or take her back into
 * (the server's rule). */
export const OWNER_LEAVE_OUT_KEYS: ReadonlySet<string> = new Set([
  "quarantine_mange_treatment",
  "quarantine_mange_repeat",
  "quarantine_tick_fever_treatment",
]);

export interface StepGoat {
  animalId: number;
  tag: string;
}

/** The goats a step still treats: those it names, less those left out for
 * good (one put off to a day is asked on it, and may be put off again) and those
 * already treated on it (repair 7: title_args.treated_ids). */
export function treatedGoats(step: QuarantineStepOut): StepGoat[] {
  const args = (step.title_args ?? {}) as Record<string, unknown>;
  const ids = Array.isArray(args.animal_ids) ? args.animal_ids : (step.animal_ids ?? []);
  const tags = Array.isArray(args.tags) ? args.tags : [];
  const out = new Set<unknown>([
    ...leftOut(step)
      .filter((entry) => entry.againOn === null)
      .map((entry) => entry.animalId),
    ...(Array.isArray(args.treated_ids) ? args.treated_ids : []),
  ]);
  return ids.flatMap((id, index) =>
    typeof id === "number" && !out.has(id)
      ? [{ animalId: id, tag: typeof tags[index] === "string" ? tags[index] : `#${id}` }]
      : [],
  );
}

export interface LeftOutGoat extends StepGoat {
  reason: string;
  againOn: string | null;
  /** The day somebody left her out. */
  on: string | null;
}

/** The goats somebody left out of a step (title_args.left_out). */
export function leftOut(step: QuarantineStepOut): LeftOutGoat[] {
  return leftOutRows((step.title_args as Record<string, unknown> | undefined)?.left_out);
}

/** The goats a step asks about although somebody left them out of the treatment
 * before it (title_args.left_out_before). */
export function leftOutBefore(step: QuarantineStepOut): LeftOutGoat[] {
  return leftOutRows((step.title_args as Record<string, unknown> | undefined)?.left_out_before);
}

function leftOutRows(raw: unknown): LeftOutGoat[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((entry) => {
    const row = entry as Record<string, unknown> | null;
    if (row === null || typeof row !== "object" || typeof row.animal_id !== "number") return [];
    return [
      {
        animalId: row.animal_id,
        tag: typeof row.tag === "string" ? row.tag : `#${row.animal_id}`,
        reason: typeof row.reason === "string" ? row.reason : "",
        againOn: typeof row.again_on === "string" ? row.again_on : null,
        on: typeof row.on === "string" ? row.on : null,
      },
    ];
  });
}

export function LeaveOutDialog({
  step,
  title,
  onClose,
  onSaved,
}: {
  step: QuarantineStepOut;
  title: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useT();
  const [picked, setPicked] = useState<number[]>([]);
  const [reason, setReason] = useState("");
  const [againOn, setAgainOn] = useState("");
  const [error, setError] = useState<string | null>(null);
  const save = useLeaveOutRouteApiQuarantineStepsTaskIdLeaveOutPost();
  const goats = treatedGoats(step);
  const before = new Map(leftOutBefore(step).map((entry) => [entry.animalId, entry.reason]));
  const ready = picked.length > 0 && reason.trim() !== "";
  const noDayHint =
    step.title_key === "quarantine_skin_treatment"
      ? "quarantine.leaveOut.repeatHint"
      : "quarantine.leaveOut.neverHint";

  function pick(animalId: number, on: boolean) {
    setPicked((current) =>
      on ? [...current, animalId] : current.filter((item) => item !== animalId),
    );
    // The reason of last time, unless another is typed already.
    const earlier = before.get(animalId);
    if (on && earlier) setReason((typed) => (typed.trim() === "" ? earlier : typed));
  }

  async function submit() {
    if (!ready) return;
    setError(null);
    try {
      const response = await save.mutateAsync({
        taskId: step.id,
        data: {
          animal_ids: picked,
          reason: reason.trim(),
          ...(againOn ? { again_on: againOn } : {}),
        },
      });
      if (response.status !== 200) return;
      toast.success(t("quarantine.leaveOut.saved"));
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
      <DialogContent data-testid="leave-out-dialog">
        <DialogHeader>
          <DialogTitle>{t("quarantine.leaveOut.title")}</DialogTitle>
          <DialogDescription>{title}</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <fieldset className="space-y-2">
            <legend className="text-sm font-medium">{t("quarantine.leaveOut.goats")}</legend>
            <div className="flex flex-wrap gap-3">
              {goats.map((goat) => (
                <label key={goat.animalId} className="flex items-center gap-2 text-sm">
                  <Checkbox
                    checked={picked.includes(goat.animalId)}
                    onCheckedChange={(value) => pick(goat.animalId, value === true)}
                    data-testid={`leave-out-goat-${goat.animalId}`}
                  />
                  {goat.tag}
                </label>
              ))}
            </div>
          </fieldset>
          <div className="space-y-1">
            <Label htmlFor="leave-out-reason">{t("quarantine.leaveOut.reason")}</Label>
            <Input
              id="leave-out-reason"
              value={reason}
              maxLength={255}
              onChange={(event) => setReason(event.target.value)}
              data-testid="leave-out-reason"
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="leave-out-again">{t("quarantine.leaveOut.againOn")}</Label>
            <Input
              id="leave-out-again"
              type="date"
              min={addDays(farmToday(), 1)}
              max={addDays(farmToday(), AGAIN_WITHIN_DAYS)}
              value={againOn}
              onChange={(event) => setAgainOn(event.target.value)}
              data-testid="leave-out-again"
            />
            <p className="text-xs text-muted-foreground" data-testid="leave-out-hint">
              {t(againOn ? "quarantine.leaveOut.againHint" : noDayHint)}
            </p>
          </div>
          {error ? (
            <p className="text-sm text-destructive" role="alert" data-testid="leave-out-error">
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
            data-testid="leave-out-confirm"
          >
            {t("quarantine.leaveOut.save")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
