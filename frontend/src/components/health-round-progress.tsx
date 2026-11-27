"use client";

import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  useHealthRoundProgressApiHealthRoundsTaskIdGet,
  useStartHealthRoundApiHealthRoundsTaskIdStartPost,
  useAddHealthRoundTargetsApiHealthRoundsTaskIdTargetsPost,
  useExcludeHealthRoundTargetsApiHealthRoundsTaskIdExclusionsPost,
} from "@/api/generated/endpoints";
import { HealthAnimalPicker } from "@/components/health-target-pickers";
import { PaginationControls } from "@/components/pagination-controls";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useT } from "@/lib/i18n";
import type { MessageKey } from "@/lib/i18n/en";
import type { HealthRoundOut } from "@/api/generated/models";
import { useEnumLabel } from "@/lib/enum-labels";
import { formatDate } from "@/lib/format";
import { ApiError } from "@/lib/api-client";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { mapServerError } from "@/lib/server-error-phrases";
import { invalidateFarmData } from "@/lib/query-invalidation";

/** The arrival picker's "none" choice: the only way to withdraw a chosen
 *  arrival, so a pending edit can always be cleared. */
const NO_ARRIVAL = "__none__";

/** Which batch-quarantine note a round shows (hfu-02). A whole-herd round
 *  takes the batch on release: while it is open the release lists them
 *  ("open"); once closed, the release catches up a CCPP/HS dose it gave
 *  ("closed"). A young-stock or catch-up round leaves them to a later round
 *  ("later"), as does a server that does not say (an older one never joined
 *  them). */
type QuarantineNoteKind = "open" | "closed" | "later";

function quarantineNoteKind(round: HealthRoundOut): QuarantineNoteKind {
  if (round.quarantine_joins_on_release !== true) return "later";
  return round.task_status === "PENDING" ? "open" : "closed";
}

/** [plural, singular] message keys of each note. */
const QUARANTINE_NOTE_KEYS: Readonly<Record<QuarantineNoteKind, readonly [MessageKey, MessageKey]>> = {
  open: ["health.round.quarantineNote", "health.round.quarantineNoteOne"],
  closed: ["health.round.quarantineNoteClosed", "health.round.quarantineNoteClosedOne"],
  later: ["health.round.quarantineNoteLater", "health.round.quarantineNoteLaterOne"],
};

/** A ticked target, a chosen arrival or a reason is a cohort change the
 *  operator has started but not saved. Whitespace cannot change the cohort. */
function cohortEditPending(selected: number[], arrival: string, reason: string): boolean {
  return selected.length > 0 || arrival !== "" || reason.trim() !== "";
}

/** The round certifies the declared cohort, with every component visible.
 *
 *  Render it OUTSIDE the health-event <form>: Enter in its reason field must
 *  never submit an immutable record write (fe-health-screening-1).
 *  `onPendingChange` reports every cohort edit with whether one is still
 *  unsaved (and `false` on save or unmount), so the record write can drop a
 *  reviewed snapshot and wait for it. `disabled` freezes the panel while that
 *  write is in flight. */
export function HealthRoundProgress({
  taskId, component, onComponentChange, onCohortChange, onPendingChange, disabled = false,
}: {
  taskId: number;
  component: string;
  onComponentChange: (value: string) => void;
  onCohortChange: () => void;
  onPendingChange?: (pending: boolean) => void;
  disabled?: boolean;
}) {
  const t = useT();
  const enumLabel = useEnumLabel();
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const queryClient = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<number[]>([]);
  const [arrival, setArrival] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  /** Whether the last report told the parent an edit is pending; an unmount
   *  with one outstanding must withdraw it. */
  const pendingReported = useRef(false);
  const onPendingChangeRef = useRef(onPendingChange);
  useEffect(() => { onPendingChangeRef.current = onPendingChange; });
  useEffect(() => () => {
    if (pendingReported.current) onPendingChangeRef.current?.(false);
  }, []);
  function reportEdit(next: { selected?: number[]; arrival?: string; reason?: string }) {
    const pending = cohortEditPending(next.selected ?? selected, next.arrival ?? arrival,
      next.reason ?? reason);
    pendingReported.current = pending;
    onPendingChangeRef.current?.(pending);
  }
  const query = useHealthRoundProgressApiHealthRoundsTaskIdGet(taskId, { limit: 50, offset });
  const round = query.data?.status === 200 ? query.data.data : undefined;
  const start = useStartHealthRoundApiHealthRoundsTaskIdStartPost();
  const add = useAddHealthRoundTargetsApiHealthRoundsTaskIdTargetsPost();
  const exclude = useExcludeHealthRoundTargetsApiHealthRoundsTaskIdExclusionsPost();
  const busy = disabled || start.isPending || add.isPending || exclude.isPending;
  const canAdd = Boolean(arrival) && Boolean(reason.trim());
  const canExclude = selected.length > 0 && Boolean(reason.trim());
  async function change(kind: "start" | "add" | "exclude") {
    if (busy) return;
    const stillOwnsFarm = captureFarmScope();
    setError(null);
    try {
      if (kind === "start") await start.mutateAsync({ taskId });
      else {
        const data = { animal_ids: kind === "add" ? [Number(arrival)] : selected, reason: reason.trim() };
        if (kind === "add") await add.mutateAsync({ taskId, data });
        else await exclude.mutateAsync({ taskId, data });
      }
      if (!stillOwnsFarm()) return;
      invalidateFarmData(queryClient);
      if (!mounted.current) return;
      setSelected([]);
      setArrival("");
      setReason("");
      reportEdit({ selected: [], arrival: "", reason: "" });
      onCohortChange();
      await query.refetch();
      if (!mounted.current || !stillOwnsFarm()) return;
      toast.success(t("health.round.changed"));
    } catch (err) {
      if (stillOwnsFarm() && mounted.current) setError(err instanceof ApiError
        ? mapServerError(t, err.detail, err.status, err.code)
        : t("common.somethingWentWrong"));
    }
  }
  /** Enter in the shared reason field runs the one action it can mean, and
   *  nothing when both or neither are ready. It never falls through to a form
   *  submit: the record write is immutable. */
  function onReasonKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key !== "Enter") return;
    // The Enter that commits an input-method composition (Telugu keyboards)
    // only finishes the word; Safari reports it as keyCode 229.
    if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
    event.preventDefault();
    if (event.repeat || busy || canAdd === canExclude) return;
    void change(canAdd ? "add" : "exclude");
  }
  return (
    <section aria-label={t("health.round.title")} className="space-y-3 rounded-lg border p-3 text-sm">
      <h3 className="font-medium">{t("health.round.title")}</h3>
      <p className="text-muted-foreground">{t("health.round.explainer")}</p>
      {query.isPending ? <p role="status">{t("common.loading")}</p> : query.isError ? (
        <div role="alert"><p>{t("common.somethingWentWrong")}</p>
          <Button type="button" variant="outline" disabled={disabled}
            onClick={() => void query.refetch()}>{t("common.retry")}</Button>
        </div>
      ) : round ? <>
        <p>{t("health.round.progress", { covered: round.covered_targets, total: round.total_targets,
          excluded: round.excluded_targets, remaining: round.remaining_units })}</p>
        {(round.quarantine_animals ?? 0) > 0 ? (
          <p data-testid="round-quarantine-note" data-note={quarantineNoteKind(round)}
            className="text-muted-foreground">
            {t(QUARANTINE_NOTE_KEYS[quarantineNoteKind(round)][round.quarantine_animals === 1 ? 1 : 0],
              { count: round.quarantine_animals ?? 0 })}</p>
        ) : null}
        {(round.young_stock_animals ?? 0) > 0 ? (
          <p data-testid="round-young-stock-note" className="text-muted-foreground">
            {t("health.round.youngStockNote", { count: round.young_stock_animals ?? 0 })}</p>
        ) : null}
        {!round.initialized ? <>
          <Button type="button" disabled={busy || round.task_status !== "PENDING" || round.available_additions === 0}
            onClick={() => void change("start")}>{t("health.round.start")}</Button>
          {round.task_status === "PENDING" && round.available_additions === 0 ? (
            <p data-testid="round-nothing-to-start" className="text-muted-foreground">{t("health.round.nothingToStart")}</p>
          ) : null}
        </> : <>
          <p className="text-xs text-muted-foreground">{t("health.round.snapshot", { date: formatDate(round.snapshot_at) })}</p>
          <Label htmlFor={`round-component-${taskId}`}>{t("health.round.component")}</Label>
          <select id={`round-component-${taskId}`} value={round.required_components.includes(component) ? component : ""}
            disabled={busy} onChange={(event) => onComponentChange(event.target.value)}
            className="h-10 w-full rounded-md border bg-background px-3">
            <option value="">{t("health.round.pickComponent")}</option>
            {round.required_components.map((item) => <option key={item} value={item}>{item}</option>)}
          </select>
          <ul className="max-h-52 space-y-2 overflow-y-auto">
            {round.targets.map((target) => <li key={target.animal_id} className="rounded border p-2">
              <label className="flex items-center gap-2">
                <input type="checkbox" aria-label={t("health.round.selectTarget", { tag: target.animal_tag })}
                  data-testid={`round-target-${target.animal_id}`}
                  disabled={busy || Boolean(target.exclusion_reason) || round.task_status !== "PENDING"}
                  checked={selected.includes(target.animal_id)} onChange={(event) => {
                    const next = event.target.checked
                      ? [...selected, target.animal_id]
                      : selected.filter((id) => id !== target.animal_id);
                    setSelected(next);
                    reportEdit({ selected: next });
                  }} />
                <span className="font-medium">{target.animal_tag}</span>
                <span data-testid={`round-target-bucket-${target.animal_id}`} className="text-muted-foreground">
                  {t("health.round.bucket", { bucket: enumLabel("bucket", target.current_bucket) })}</span>
              </label>
              <p>{t("health.round.coverage")}: {target.covered_components.join(", ") || "—"}</p>
              {target.earlier_dose_components?.length ? (
                <p data-testid={`round-target-earlier-${target.animal_id}`} className="text-muted-foreground">
                  {t("health.round.coveredEarlier", { components: target.earlier_dose_components.join(", ") })}</p>
              ) : null}
              {target.exclusion_reason ? <p>{t("health.round.exclusion")}: {target.exclusion_reason}</p> : null}
            </li>)}
          </ul>
          <PaginationControls total={round.total_targets} limit={round.limit} offset={round.offset}
            onOffsetChange={setOffset} label={t("health.form.reviewedListLabel")} disabled={disabled} />
          {round.task_status === "PENDING" ? <>
            <Label htmlFor={`round-arrival-${taskId}`}>{t("health.round.addAnimal")}</Label>
            <HealthAnimalPicker id={`round-arrival-${taskId}`} value={arrival} disabled={busy}
              staticOptions={[{ value: NO_ARRIVAL, label: t("common.none") }]}
              onValueChange={(value) => {
                const next = value === NO_ARRIVAL ? "" : value;
                setArrival(next);
                reportEdit({ arrival: next });
              }} />
            <Label htmlFor={`round-reason-${taskId}`}>{t("health.round.reason")}</Label>
            <Input id={`round-reason-${taskId}`} data-testid="round-reason" value={reason} maxLength={2000}
              disabled={busy} onKeyDown={onReasonKeyDown}
              onChange={(event) => { setReason(event.target.value); reportEdit({ reason: event.target.value }); }} />
            <div className="flex flex-wrap gap-2">
              <Button type="button" variant="outline" data-testid="round-add" disabled={busy || !canAdd}
                onClick={() => void change("add")}>{t("health.round.add")}</Button>
              <Button type="button" variant="outline" data-testid="round-exclude" disabled={busy || !canExclude}
                onClick={() => void change("exclude")}>{t("health.round.exclude")}</Button>
            </div>
          </> : null}
        </>}
      </> : null}
      {error ? <p role="alert" className="text-destructive">{error}</p> : null}
    </section>
  );
}
