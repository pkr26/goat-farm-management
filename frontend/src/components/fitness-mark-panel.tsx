"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import {
  useListFitnessMarksApiHealthFitnessMarksGet,
  useRecordFitnessMarksApiHealthFitnessMarksPost,
  useVoidFitnessMarkRouteApiHealthFitnessMarksMarkIdVoidPost,
} from "@/api/generated/endpoints";
import type { FitnessMarkOut, FitnessMarkInSignsItem, FitnessMarkSummaryOut } from "@/api/generated/models";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError } from "@/lib/api-client";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { farmToday, formatDate } from "@/lib/format";
import { useLanguage } from "@/lib/i18n";
import type { MessageKey } from "@/lib/i18n/en";
import { invalidateFarmData } from "@/lib/query-invalidation";
import { mapServerError } from "@/lib/server-error-phrases";
import { toast } from "@/lib/toast";
import { FEVER_THRESHOLD_C, FITNESS_SIGN_LABEL, FITNESS_SIGNS, type FitnessSignCode } from "@/lib/vaccine-deferrals";

export interface FitnessGoat {
  id: number;
  tag: string;
}

/** GET /api/health/fitness-marks reads 1 to 250 unique goats. */
const MAX_LISTED_GOATS = 250;

/** The temperatures the mark route takes (FitnessMarkIn: 30.0-45.0 °C, one
 *  decimal at most). */
const TEMPERATURE_MIN_C = 30.0;
const TEMPERATURE_MAX_C = 45.0;
const ONE_DECIMAL = /^\d+(\.\d)?$/;

/** Why the mark cannot be sent as it stands (RI13: the panel posts only
 *  what the route accepts), or null. */
export function fitnessMarkHint(signs: readonly FitnessSignCode[], temperature: string): MessageKey | null {
  const typed = temperature.trim();
  const value = typed === "" ? null : Number(typed);
  if (value !== null && (!Number.isFinite(value) || !ONE_DECIMAL.test(typed)
    || value < TEMPERATURE_MIN_C || value > TEMPERATURE_MAX_C)) {
    return "health.fitness.temperatureRange";
  }
  const fever = signs.includes("FEVER");
  if (fever && (value === null || value < FEVER_THRESHOLD_C)) return "serverErrors.fitnessFeverTemperature";
  if (!fever && value !== null && value >= FEVER_THRESHOLD_C) return "serverErrors.fitnessTemperatureIsFever";
  return null;
}

/** herd-round-deferrals-and-spacing (R8, Q17 decision 6): 'Not fit today'
 *  for the goats the crew looked at and found unfit, from any vaccine
 *  surface: a herd round's panel, a batch duty's review, a goat's own duty,
 *  an unlinked pen or batch review (``taskId`` null) and the one-animal
 *  form (one goat, no ticks). The signs and the temperature taken go to
 *  POST /api/health/fitness-marks; the server stores the mark, leaves her
 *  off the vaccines those signs stop and asks the vet at a second failure.
 *  The hint is 'Before you vaccinate' step 3 word for word. Writes no dose.
 *  It opens from one 'Not fit today' button, so a list shows its goats once
 *  until the crew needs the marks (and closes again after a mark).
 *
 *  Repair 1: the panel posts only what the route accepts (RI13): a fever
 *  needs a temperature of 40.0 °C or more and 40.0 or more needs the fever
 *  sign, a temperature is 30.0-45.0 with one decimal at most, and the duty
 *  is sent only once it is due (``taskDueDate`` on or before the farm's
 *  today; otherwise a task-less mark, which every list reads). It lists its
 *  goats' open marks of the last 14 days (GET /api/health/fitness-marks),
 *  each with Void only where the server says the viewer may (can_void, RI6).
 *
 *  Verification round 5 (R29's reach): a review lists the goats a mark left
 *  out apart from the goats to dose, so their open marks are listed here
 *  too (``leftOutForMarks``, first, within the read's 250 goats): a mark made
 *  on the wrong goat is voided from the list that left her out, even when
 *  nobody is left to mark there. */
export function FitnessMarkPanel({
  taskId,
  taskDueDate,
  goats,
  leftOutForMarks = [],
  onMarked,
  onVoided,
  disabled = false,
  testId = "fitness-mark-panel",
}: {
  taskId: number | null;
  /** The linked duty's due date (absent: the caller does not know it). */
  taskDueDate?: string | null;
  goats: readonly FitnessGoat[];
  /** Goats this list already leaves out for a 'Not fit today' mark (a
   *  review's FITNESS lines): their open marks are listed, for a Void, but
   *  they are not offered for marking again. */
  leftOutForMarks?: readonly number[];
  onMarked?: (result: FitnessMarkOut) => void;
  /** A mark was voided: the parent's list reads again. */
  onVoided?: (mark: FitnessMarkSummaryOut) => void;
  disabled?: boolean;
  testId?: string;
}) {
  const { t, language } = useLanguage();
  const queryClient = useQueryClient();
  const mark = useRecordFitnessMarksApiHealthFitnessMarksPost();
  const voidMark = useVoidFitnessMarkRouteApiHealthFitnessMarksMarkIdVoidPost();
  const single = goats.length === 1;
  const [picked, setPicked] = useState<number[]>([]);
  const [signs, setSigns] = useState<FitnessSignCode[]>([]);
  const [temperature, setTemperature] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [voiding, setVoiding] = useState<{ markId: number; reason: string } | null>(null);
  const goatIds = goats.map((goat) => goat.id);
  const listedIds = [...new Set([...leftOutForMarks, ...goatIds])].slice(0, MAX_LISTED_GOATS);
  const openMarks = useListFitnessMarksApiHealthFitnessMarksGet(
    { animal_id: listedIds },
    { query: { enabled: listedIds.length > 0 } },
  );
  const marks = openMarks.data?.status === 200 ? openMarks.data.data.marks ?? [] : [];
  const chosen = single ? goatIds : picked.filter((id) => goatIds.includes(id));
  const temperatureValue = temperature.trim() === "" ? null : Number(temperature);
  const busy = disabled || mark.isPending || voidMark.isPending;
  const hint = signs.length > 0 ? fitnessMarkHint(signs, temperature) : null;
  const canMark = chosen.length > 0 && signs.length > 0 && hint === null;
  /** The duty is sent only once it is due: a mark on a duty due later is
   *  refused by the route, so it is a task-less mark every list reads. */
  const linkedTaskId = taskId !== null && (taskDueDate == null || taskDueDate <= farmToday()) ? taskId : null;
  async function submit() {
    if (!canMark || busy) return;
    const stillOwnsFarm = captureFarmScope();
    setError(null);
    try {
      const response = await mark.mutateAsync({
        data: {
          ...(linkedTaskId !== null ? { task_id: linkedTaskId } : {}),
          animal_ids: chosen,
          signs: signs as FitnessMarkInSignsItem[],
          temperature_c: temperatureValue,
        },
      });
      if (!stillOwnsFarm() || response.status !== 200) return;
      const result = response.data;
      invalidateFarmData(queryClient);
      void openMarks.refetch();
      toast.success(t(result.killed_vaccines_wait ? "health.fitness.done" : "health.fitness.doneKilledOnly"));
      if ((result.vet_review_task_ids ?? []).length > 0) toast.info(t("health.fitness.vetReview"));
      if (signs.includes("FEVER")) toast.warning(t("health.fitness.feverWithSigns"));
      setPicked([]);
      setSigns([]);
      setTemperature("");
      setOpen(false);
      onMarked?.(result);
    } catch (err) {
      if (!stillOwnsFarm()) return;
      setError(err instanceof ApiError
        ? mapServerError(t, err.detail, err.status, err.code, err)
        : t("common.somethingWentWrong"));
    }
  }
  async function confirmVoid(target: FitnessMarkSummaryOut) {
    if (voiding === null || voiding.markId !== target.id || !voiding.reason.trim() || busy) return;
    const stillOwnsFarm = captureFarmScope();
    setError(null);
    try {
      await voidMark.mutateAsync({ markId: target.id, data: { reason: voiding.reason.trim() } });
      if (!stillOwnsFarm()) return;
      invalidateFarmData(queryClient);
      setVoiding(null);
      await openMarks.refetch();
      toast.success(t("health.fitness.voided"));
      onVoided?.(target);
    } catch (err) {
      if (!stillOwnsFarm()) return;
      setError(err instanceof ApiError
        ? mapServerError(t, err.detail, err.status, err.code, err)
        : t("common.somethingWentWrong"));
    }
  }
  const feverTicked = signs.includes("FEVER");
  const openMarksList = marks.length > 0 ? (
    <div data-testid={`${testId}-open-marks`} className="space-y-1">
      <p className="text-muted-foreground">{t("health.fitness.openMarks")}</p>
      <ul className="space-y-1">
        {marks.map((item) => (
          <li key={item.id} data-testid={`${testId}-open-mark-${item.id}`}
            data-can-void={item.can_void ? "true" : "false"} className="space-y-1">
            <p>{t("health.fitness.openMark", {
              tag: item.animal_tag || `#${item.animal_id}`,
              date: formatDate(item.marked_on, language),
              signs: item.signs
                .filter((sign): sign is FitnessSignCode => (FITNESS_SIGNS as readonly string[]).includes(sign))
                .map((sign) => t(FITNESS_SIGN_LABEL[sign]))
                .join(", "),
            })}</p>
            {item.can_void ? (
              voiding?.markId === item.id ? (
                <div className="flex flex-wrap items-center gap-2">
                  <Input aria-label={t("health.fitness.voidReason")} value={voiding.reason}
                    data-testid={`${testId}-void-reason-${item.id}`} maxLength={255} disabled={busy}
                    onChange={(event) => setVoiding({ markId: item.id, reason: event.target.value })} />
                  <Button type="button" size="sm" variant="outline" disabled={busy || !voiding.reason.trim()}
                    data-testid={`${testId}-void-confirm-${item.id}`}
                    onClick={() => void confirmVoid(item)}>{t("health.fitness.void")}</Button>
                </div>
              ) : (
                <Button type="button" size="sm" variant="outline" disabled={busy}
                  data-testid={`${testId}-void-${item.id}`}
                  onClick={() => setVoiding({ markId: item.id, reason: "" })}>{t("health.fitness.void")}</Button>
              )
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  ) : null;
  if (!open || goats.length === 0) {
    // With nobody left to mark here (every goat of the review left out),
    // the panel only lists the open marks, for their Void.
    return (
      <div data-testid={testId} className="space-y-2 text-sm">
        {goats.length > 0 ? (
          <Button type="button" variant="outline" size="sm" data-testid={`${testId}-open`}
            disabled={disabled} aria-expanded={false} onClick={() => setOpen(true)}>
            {t("health.fitness.mark")}
          </Button>
        ) : null}
        {openMarksList}
        {error ? <p role="alert" className="text-destructive">{error}</p> : null}
      </div>
    );
  }
  return (
    <fieldset data-testid={testId} className="space-y-2 rounded-md border p-2 text-sm">
      <legend className="px-1 font-medium">{t("health.fitness.legend")}</legend>
      <p data-testid={`${testId}-hint`} className="text-muted-foreground">{t("health.vaxGuide.step3")}</p>
      {!single ? (
        <div className="space-y-1">
          <p className="text-muted-foreground">{t("health.fitness.pickGoats")}</p>
          <ul className="max-h-40 space-y-1 overflow-y-auto">
            {goats.map((goat) => (
              <li key={goat.id}>
                <label className="flex items-center gap-2">
                  <input type="checkbox" data-testid={`${testId}-goat-${goat.id}`} disabled={busy}
                    aria-label={t("health.fitness.goat", { tag: goat.tag })}
                    checked={picked.includes(goat.id)}
                    onChange={(event) => setPicked(event.target.checked
                      ? [...picked, goat.id] : picked.filter((id) => id !== goat.id))} />
                  {goat.tag}
                </label>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <div className="flex flex-wrap gap-3">
        {FITNESS_SIGNS.map((sign) => (
          <label key={sign} className="flex items-center gap-2">
            <input type="checkbox" data-testid={`${testId}-sign-${sign}`} disabled={busy}
              checked={signs.includes(sign)}
              onChange={(event) => setSigns(event.target.checked
                ? [...signs, sign] : signs.filter((item) => item !== sign))} />
            {t(FITNESS_SIGN_LABEL[sign])}
          </label>
        ))}
      </div>
      <div className="space-y-1">
        <Label htmlFor={`${testId}-temperature`}>{t("health.fitness.temperature")}</Label>
        <Input id={`${testId}-temperature`} data-testid={`${testId}-temperature`} type="number"
          inputMode="decimal" step="0.1" min={TEMPERATURE_MIN_C} max={TEMPERATURE_MAX_C} value={temperature}
          disabled={busy}
          aria-describedby={hint ? `${testId}-temperature-hint` : undefined}
          placeholder={feverTicked ? FEVER_THRESHOLD_C.toFixed(1) : undefined}
          onChange={(event) => setTemperature(event.target.value)} />
        {hint ? (
          <p id={`${testId}-temperature-hint`} data-testid={`${testId}-temperature-hint`}
            data-hint={hint} className="text-muted-foreground">{t(hint)}</p>
        ) : null}
      </div>
      <Button type="button" variant="outline" data-testid={`${testId}-submit`} disabled={busy || !canMark}
        onClick={() => void submit()}>
        {single
          ? t("health.fitness.mark")
          : t(chosen.length === 1 ? "health.fitness.markCountOne" : "health.fitness.markCount", { count: chosen.length })}
      </Button>
      {openMarksList}
      {error ? <p role="alert" className="text-destructive">{error}</p> : null}
    </fieldset>
  );
}
