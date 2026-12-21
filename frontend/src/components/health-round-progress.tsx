"use client";

import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "@/lib/toast";
import {
  useHealthRoundProgressApiHealthRoundsTaskIdGet,
  useStartHealthRoundApiHealthRoundsTaskIdStartPost,
  useAddHealthRoundTargetsApiHealthRoundsTaskIdTargetsPost,
  useExcludeHealthRoundTargetsApiHealthRoundsTaskIdExclusionsPost,
} from "@/api/generated/endpoints";
import { ErrorState } from "@/components/error-state";
import { HealthAnimalPicker, type HealthAnimalChoice } from "@/components/health-target-pickers";
import { PaginationControls } from "@/components/pagination-controls";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { WET_SEASON_WORM_CHECK_KEYS, WORM_CHECK_ROUND_KEYS } from "@/components/worm-check-guide";
import { useLanguage, type TFn, type Language } from "@/lib/i18n";
import type { MessageKey } from "@/lib/i18n/en";
import type {
  HealthRoundOut, HealthRoundTargetOut, PregnancyNoteOut, RoundAskOut,
} from "@/api/generated/models";
import { useEnumLabel } from "@/lib/enum-labels";
import { formatDate } from "@/lib/format";
import { ApiError } from "@/lib/api-client";
import { captureFarmScope } from "@/lib/farm-scope-guard";
import { mapServerError, QUARANTINE_ROUND_ADDITION_DETAIL } from "@/lib/server-error-phrases";
import { invalidateFarmData } from "@/lib/query-invalidation";
import { programmeLabel, resolveTaskTitle } from "@/lib/task-title";

/** The arrival picker's "none" choice: the only way to withdraw a chosen
 *  arrival, so a pending edit can always be cleared. */
const NO_ARRIVAL = "__none__";

/** Which batch-quarantine note a round shows (hfu-02). A whole-herd round
 *  takes the batch on release: while it is open the release lists them, or
 *  catches them up if it closes before the release ("open"); once DONE or
 *  VERIFIED, the release catches up a CCPP/HS dose it gave ("closed"). A
 *  SKIPPED round (the herd sat it out too, hfu-13), a young-stock or
 *  catch-up round leaves them to a later round ("later"), as does a server
 *  that does not say (an older one never joined them). */
type QuarantineNoteKind = "open" | "closed" | "later";

function quarantineNoteKind(round: HealthRoundOut): QuarantineNoteKind {
  if (round.quarantine_joins_on_release !== true) return "later";
  if (round.task_status === "PENDING") return "open";
  return round.task_status === "DONE" || round.task_status === "VERIFIED" ? "closed" : "later";
}

/** [plural, singular] message keys of each note. */
const QUARANTINE_NOTE_KEYS: Readonly<Record<QuarantineNoteKind, readonly [MessageKey, MessageKey]>> = {
  open: ["health.round.quarantineNote", "health.round.quarantineNoteOne"],
  closed: ["health.round.quarantineNoteClosed", "health.round.quarantineNoteClosedOne"],
  later: ["health.round.quarantineNoteLater", "health.round.quarantineNoteLaterOne"],
};

/** health-08-worm-checks: an open worm check's own batch note. Its release
 *  joins the batch, but a worm check credits no earlier deworming; from June
 *  to October (WET_SEASON_WORM_CHECK_KEYS) the check is also the batch's
 *  eyelid and Five Point Check, worked in the quarantine pen last, with that
 *  pen's own boots and tools (the batch's arrival duty), never with the herd.
 *  Every other round keeps its hfu-02 note. */
type RoundQuarantineNoteKind = QuarantineNoteKind | "worm-check" | "wet-check";

function quarantineNote(
  round: HealthRoundOut, roundKey: string | null | undefined,
): { kind: RoundQuarantineNoteKind; keys: readonly [MessageKey, MessageKey] } {
  const kind = quarantineNoteKind(round);
  if (kind === "open" && roundKey && WORM_CHECK_ROUND_KEYS.has(roundKey)) {
    return WET_SEASON_WORM_CHECK_KEYS.has(roundKey)
      ? { kind: "wet-check", keys: ["health.round.quarantineNoteWetCheck", "health.round.quarantineNoteWetCheckOne"] }
      : { kind: "worm-check", keys: ["health.round.quarantineNoteWormCheck", "health.round.quarantineNoteWormCheckOne"] };
  }
  return { kind, keys: QUARANTINE_NOTE_KEYS[kind] };
}

/** The young-stock note (health-03, hfu-04). A round gated by a course
 *  programme's age whose other components the kids' rounds do not give (HS
 *  in the ET + HS round) says what the kids it leaves out miss until next
 *  year; every other round keeps the general note. */
function youngStockNote(
  round: HealthRoundOut, t: TFn, language: Language, roundKey: string | null | undefined,
): { kind: "gap" | "course" | "wet-check"; text: string } {
  const count = round.young_stock_animals ?? 0;
  const gap = round.young_stock_gap_components ?? [];
  const age = round.young_stock_min_age_months;
  if (gap.length > 0 && age != null) {
    const label = (items: string[]) => items.map((item) => programmeLabel(item, language)).join(", ");
    const course = round.required_components.filter((item) => !gap.includes(item));
    if (course.length === 0) {
      // health-07: a round with no course programme gated by its own age
      // (deworming from 2 months): the kids it leaves out are too young for it.
      // health-08-worm-checks: from June to October a worm check is also their
      // eyelid scoring from 1 month, so it never calls them too young. A kid
      // born in quarantine belongs to no batch and is counted here, so the
      // note keeps the quarantine pen's rule (last, its own boots and tools).
      if (roundKey && WET_SEASON_WORM_CHECK_KEYS.has(roundKey)) {
        return { kind: "wet-check", text: t(count === 1 ? "health.round.youngStockNoteWetCheckOne" : "health.round.youngStockNoteWetCheck",
          { count, age }) };
      }
      return { kind: "gap", text: t(count === 1 ? "health.round.youngStockNoteTooYoungOne" : "health.round.youngStockNoteTooYoung",
        { count, age }) };
    }
    return { kind: "gap", text: t(count === 1 ? "health.round.youngStockNoteGapOne" : "health.round.youngStockNoteGap",
      { count, age, course: label(course), gap: label(gap) }) };
  }
  return { kind: "course", text: t(count === 1 ? "health.round.youngStockNoteOne" : "health.round.youngStockNote",
    { count }) };
}

/** "Also on <round> for <component>" (hfu-04): another open round still asks
 *  the animal for the same vaccine until one of them records it. A "batch"
 *  ask (hfu-17) is a quarantine animal's own batch protocol duty: a dose
 *  recorded through this round leaves it out of that duty, except the
 *  ET + Tetanus duty (combined), whose tetanus the vet weighs first. An ask
 *  without a kind (an older server) is another round. */
export function alsoAskedByText(ask: RoundAskOut, t: TFn, language: Language): string {
  const component = programmeLabel(ask.component, language);
  if (ask.kind === "batch") {
    return t(ask.combined === true ? "health.round.alsoAskedByBatchCombined" : "health.round.alsoAskedByBatch", {
      duty: resolveTaskTitle(ask, language),
      date: formatDate(ask.due_date, language),
      component,
    });
  }
  return t("health.round.alsoAskedBy", { round: resolveTaskTitle(ask, language), component });
}

/** health-fu-03: a pregnant doe's mark on a dosing list (the batch duty
 *  review, this panel and a herd round's pen review): no albendazole below
 *  gestation day 45, ask the vet before a live vaccine, or one ET dose with
 *  her pending pre-kidding ET + TT. health-07: the no-albendazole mark names
 *  fenbendazole with the farm's second dewormer, and also marks a female
 *  in the breeding pen with no pregnancy recorded (no gestation day: she may
 *  be in kid). An unknown kind (a newer server) renders nothing rather than
 *  a wrong instruction. */
export function pregnancyNoteText(note: PregnancyNoteOut, t: TFn, language: Language): string | null {
  switch (note.kind) {
    case "NO_BENZIMIDAZOLE":
      return note.gestation_day == null
        ? t("health.review.breedingNoAlbendazole")
        : t("health.review.pregnantNoBenzimidazole", { day: note.gestation_day });
    case "LIVE_VACCINE":
      return note.gestation_day == null
        ? null
        : t("health.review.pregnantLiveVaccine", { day: note.gestation_day });
    case "PRE_KIDDING_ET":
      return note.due_date
        ? t("health.review.preKiddingEtOverlap", { date: formatDate(note.due_date, language) })
        : null;
    default:
      return null;
  }
}

/** The programmes a purchase batch's quarantine protocol gives (backend
 *  health_rounds.QUARANTINE_PROTOCOL_PROGRAMMES: day-4 deworming, day-10 PPR,
 *  day-20 ET + Tetanus, which gives ET and Tetanus (TT) (hfu-09), day-30
 *  Goat Pox, day-40 FMD). */
const QUARANTINE_PROTOCOL_PROGRAMMES: ReadonlySet<string> = new Set([
  "Deworming", "PPR", "Enterotoxaemia (ET)", "Tetanus (TT)", "Goat Pox", "FMD",
]);

/** A ticked target as the panel last saw it: its tag and the components
 *  already recorded for it (health-fu-05). Kept for a selection made on
 *  another page of the target list. */
type SelectedTarget = { tag: string; covered: readonly string[] };

/** health-fu-05: an exclusion is per round and animal, not per component
 *  (the server drops every component of the round for an excluded target),
 *  so excluding an animal that still lacks two or more of the round's
 *  components stops the round asking for each of them, not only the one the
 *  operator meant (a seller's unproven PPR in the 3-month kids' round would
 *  silently cost the grower his FMD and Goat Pox). One entry per such
 *  selected animal, its missing components in the round's order. A target
 *  on the current page is read fresh; one ticked on another page as it was
 *  when ticked. */
export function excludeAlsoStops(
  required: readonly string[],
  selected: readonly number[],
  onPage: readonly HealthRoundTargetOut[],
  seen: Readonly<Record<number, SelectedTarget>>,
): { animalId: number; tag: string; components: string[] }[] {
  return selected.flatMap((animalId) => {
    const row = onPage.find((target) => target.animal_id === animalId);
    const target = row ? { tag: row.animal_tag, covered: row.covered_components } : seen[animalId];
    if (target === undefined) return [];
    const missing = required.filter((component) => !target.covered.includes(component));
    return missing.length > 1 ? [{ animalId, tag: target.tag, components: missing }] : [];
  });
}

/** A ticked target, a chosen arrival or a reason is a cohort change the
 *  operator has started but not saved. Whitespace cannot change the cohort. */
function cohortEditPending(selected: number[], arrival: string, reason: string): boolean {
  return selected.length > 0 || arrival !== "" || reason.trim() !== "";
}

/** hfu-12: the ticks a fresh copy of the round still leaves open. A target
 *  the page shows excluded (by another device) can no longer be excluded:
 *  ticked, it would hold the record button with a change nobody can save,
 *  and Exclude would get a 409. A page that starts the list and holds fewer
 *  rows than its limit is the whole list: a tick it does not show is no
 *  longer a target. A tick on another page of a longer list is kept: this
 *  page cannot tell (the panel offers to clear it). */
function openSelection(selected: readonly number[], round: HealthRoundOut): number[] {
  const wholeList = round.offset === 0 && round.targets.length < round.limit;
  return selected.filter((animalId) => {
    const row = round.targets.find((target) => target.animal_id === animalId);
    return row === undefined ? !wholeList : !row.exclusion_reason;
  });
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
  taskId, component, roundKey, onComponentChange, onCohortChange, onPendingChange, disabled = false,
}: {
  taskId: number;
  component: string;
  /** health-08-worm-checks: the linked duty's title_key, so a worm check's
   *  notes speak of its own rules (absent: every round's general notes). */
  roundKey?: string | null;
  /** The component picked (or, hfu-09, a combined vial's target) and the
   *  programme its record is linked to. */
  onComponentChange: (value: string, templateName: string) => void;
  onCohortChange: () => void;
  onPendingChange?: (pending: boolean) => void;
  disabled?: boolean;
}) {
  const { t, language } = useLanguage();
  const enumLabel = useEnumLabel();
  /** health-08-worm-checks round 3: the linked duty is a worm check. */
  const wormCheck = Boolean(roundKey && WORM_CHECK_ROUND_KEYS.has(roundKey));
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const queryClient = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<number[]>([]);
  /** The ticked targets as last seen (health-fu-05's also-stops warning). */
  const [selectedSeen, setSelectedSeen] = useState<Record<number, SelectedTarget>>({});
  const [arrival, setArrival] = useState("");
  /** The picked animal, when the picker knows it (hfu-04). */
  const [arrivalChoice, setArrivalChoice] = useState<HealthAnimalChoice | null>(null);
  /** The server refused the addition as a batch-quarantine animal (409). */
  const [quarantineRefused, setQuarantineRefused] = useState(false);
  const [quarantineAck, setQuarantineAck] = useState(false);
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
  /* eslint-disable react-hooks/set-state-in-effect, react-hooks/exhaustive-deps -- hfu-12: a
     fresh copy of the round (a refetch, another page) settles the edits it made moot, and the
     record button's hold with the parent; only the server's answer can make a tick moot (an
     excluded or closed round's box cannot be ticked), so it runs on that answer alone. */
  useEffect(() => {
    if (round === undefined) return;
    if (round.task_status !== "PENDING") {
      // A closed round hides Add and Exclude: an edit left behind could
      // never be saved or cleared, and would hold the record for good.
      if (selected.length === 0 && arrival === "" && reason === "") return;
      setSelected([]);
      setSelectedSeen({});
      setArrival("");
      setArrivalChoice(null);
      setQuarantineRefused(false);
      setQuarantineAck(false);
      setReason("");
      reportEdit({ selected: [], arrival: "", reason: "" });
      return;
    }
    const open = openSelection(selected, round);
    if (open.length === selected.length) return;
    setSelected(open);
    setSelectedSeen((seen) => Object.fromEntries(
      Object.entries(seen).filter(([animalId]) => open.includes(Number(animalId)))));
    reportEdit({ selected: open });
  }, [round]);
  /* eslint-enable react-hooks/set-state-in-effect, react-hooks/exhaustive-deps */
  /** hfu-12: withdraw every tick, including those on other pages. */
  function clearSelection() {
    setSelected([]);
    setSelectedSeen({});
    reportEdit({ selected: [] });
  }
  // A purchase-batch animal in quarantine gets its doses from its batch
  // schedule: adding it needs the vet's order, ticked (hfu-04).
  const pickedInQuarantine = arrivalChoice !== null && arrivalChoice.value === arrival && arrivalChoice.inBatchQuarantine;
  const quarantineAdd = Boolean(arrival) && (pickedInQuarantine || quarantineRefused);
  /** An animal and a reason are in place: the user is preparing an addition,
   *  whether or not it still waits for the vet's box. */
  const addPrepared = Boolean(arrival) && Boolean(reason.trim());
  const canAdd = addPrepared && (!quarantineAdd || quarantineAck);
  const canExclude = selected.length > 0 && Boolean(reason.trim());
  /** hfu-17 R1: the add warning describes the vet's box, and Add while it
   *  waits for the box. */
  const quarantineWarningId = `round-quarantine-add-warning-${taskId}`;
  const quarantineOverlapId = `round-quarantine-add-overlap-${taskId}`;
  async function change(kind: "start" | "add" | "exclude") {
    if (busy) return;
    const stillOwnsFarm = captureFarmScope();
    setError(null);
    try {
      if (kind === "start") await start.mutateAsync({ taskId });
      else {
        const data = {
          animal_ids: kind === "add" ? [Number(arrival)] : selected,
          reason: reason.trim(),
          ...(kind === "add" && quarantineAdd && quarantineAck ? { quarantine_acknowledged: true } : {}),
        };
        if (kind === "add") await add.mutateAsync({ taskId, data });
        else await exclude.mutateAsync({ taskId, data });
      }
      if (!stillOwnsFarm()) return;
      invalidateFarmData(queryClient);
      if (!mounted.current) return;
      setSelected([]);
      setSelectedSeen({});
      setArrival("");
      setArrivalChoice(null);
      setQuarantineRefused(false);
      setQuarantineAck(false);
      setReason("");
      reportEdit({ selected: [], arrival: "", reason: "" });
      onCohortChange();
      await query.refetch();
      if (!mounted.current || !stillOwnsFarm()) return;
      toast.success(t("health.round.changed"));
    } catch (err) {
      if (!stillOwnsFarm() || !mounted.current) return;
      // The picked animal and the reason stay: tick the box and add again.
      if (kind === "add" && err instanceof ApiError && err.status === 409
        && err.detail === QUARANTINE_ROUND_ADDITION_DETAIL) {
        setQuarantineRefused(true);
        setQuarantineAck(false);
      }
      setError(err instanceof ApiError
        ? mapServerError(t, err.detail, err.status, err.code, err)
        : t("common.somethingWentWrong"));
      // hfu-12: a conflict means this copy of the round is stale (a target
      // excluded elsewhere, the round closed): read it again, so the ticks
      // it made moot drop and the rows say why.
      if (err instanceof ApiError && err.status === 409) void query.refetch();
    }
  }
  const nothingToStart = round !== undefined && round.task_status === "PENDING" && round.available_additions === 0;
  /** hfu-09: the combined vials this round takes as one record (ET + TT on a
   *  round asking both: in practice a void's catch-up round). */
  const combinedTargets = round?.combined_targets ?? [];
  /** hfu-17: this round's vaccines the picked quarantine animal's batch
   *  schedule also gives, in the round's order. */
  const protocolOverlap = quarantineAdd && round !== undefined
    ? round.required_components.filter((item) => QUARANTINE_PROTOCOL_PROGRAMMES.has(item))
    : [];
  const quarantineDescribedBy = protocolOverlap.length > 0
    ? `${quarantineWarningId} ${quarantineOverlapId}` : quarantineWarningId;
  /** health-fu-03 R1: an exclusion has no component (HealthRoundExclusion is
   *  keyed on the round and the animal), so in a round of two or more doses
   *  it leaves the selected animals out of all of them. Said before Exclude,
   *  for a doe the vet keeps off a second ET in the ET + HS round: her HS is
   *  recorded first. */
  const excludeAllDosesShown = selected.length > 0 && round !== undefined
    && round.required_components.length > 1;
  const excludeAllDosesId = `round-exclude-all-doses-${taskId}`;
  /** health-08-worm-checks round 4: said before Exclude on a worm check. A
   *  pen's drench is decided by its egg count, which comes back from the lab
   *  after the check day (register CAL-DEWORMING), while an exclusion is final
   *  and the check closes once nothing is left: a goat excluded before its
   *  pen's count is back could never get the pen's drench. */
  const excludeWormCheckShown = wormCheck && selected.length > 0 && round !== undefined;
  const excludeWormCheckId = `round-exclude-worm-check-${taskId}`;
  const alsoStops = round === undefined
    ? [] : excludeAlsoStops(round.required_components, selected, round.targets, selectedSeen);
  const excludeAlsoStopsId = `round-exclude-also-stops-${taskId}`;
  const excludeDescribedBy = [
    ...(excludeWormCheckShown ? [excludeWormCheckId] : []),
    ...(excludeAllDosesShown ? [excludeAllDosesId] : []),
    ...(alsoStops.length > 0 ? [excludeAlsoStopsId] : []),
  ].join(" ");
  /** hfu-12: an unsaved cohort change holds the record button; the panel
   *  says so beside its own actions (the button's hint is in the dialog's
   *  footer, far below). */
  const editPending = cohortEditPending(selected, arrival, reason);
  /** hfu-12: some ticks are on another page of the list: say how many, and
   *  let them be cleared from here. */
  const offPageSelection = round !== undefined
    && selected.some((animalId) => !round.targets.some((target) => target.animal_id === animalId));
  /** Enter in the shared reason field runs the one action it can mean, and
   *  nothing when both or neither are being prepared. It is decided by what is
   *  prepared, not by what is ready: an addition still waiting for the vet's
   *  box blocks Enter rather than letting it fall through to an exclusion with
   *  the reason typed for the addition (hfu-04). It never falls through to a
   *  form submit: the record write is immutable. */
  function onReasonKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key !== "Enter") return;
    // The Enter that commits an input-method composition (Telugu keyboards)
    // only finishes the word; Safari reports it as keyCode 229.
    if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
    event.preventDefault();
    if (event.repeat || busy || addPrepared === canExclude) return;
    if (addPrepared) {
      if (canAdd) void change("add");
      return;
    }
    void change("exclude");
  }
  return (
    <section aria-label={t("health.round.title")} className="space-y-3 rounded-lg border p-3 text-sm">
      <h3 className="font-medium">{t("health.round.title")}</h3>
      {/* health-08-worm-checks round 3: a worm check's own explainer. The
          general one ("record each required component for every listed
          animal") is a whole-pen drench, and a pen's record writes a deworming
          for every goat its review lists, so the goats checked and not
          dewormed are excluded first (Q8: only the goats the rules pick).
          Round 4: only once the pen's egg count is back from the lab, and a
          goat dewormed on the check day is recorded on the goat itself. */}
      <p data-testid="round-explainer" data-note={wormCheck ? "worm-check" : "general"}
        className="text-muted-foreground">
        {t(wormCheck ? "health.round.explainerWormCheck" : "health.round.explainer")}</p>
      {query.isPending ? <p role="status">{t("common.loading")}</p> : query.isError ? (
        <ErrorState variant="inline" title={t("common.somethingWentWrong")}
          onRetry={() => void query.refetch()} retryDisabled={disabled} />
      ) : round ? <>
        <p>{t("health.round.progress", { covered: round.covered_targets, total: round.total_targets,
          excluded: round.excluded_targets, remaining: round.remaining_units })}</p>
        {(round.quarantine_animals ?? 0) > 0 ? (() => {
          const note = quarantineNote(round, roundKey);
          return <p data-testid="round-quarantine-note" data-note={note.kind}
            className="text-muted-foreground">
            {t(note.keys[round.quarantine_animals === 1 ? 1 : 0],
              { count: round.quarantine_animals ?? 0 })}</p>;
        })() : null}
        {(round.young_stock_animals ?? 0) > 0 ? (() => {
          const note = youngStockNote(round, t, language, roundKey);
          return <p data-testid="round-young-stock-note" data-note={note.kind}
            className="text-muted-foreground">{note.text}</p>;
        })() : null}
        {!round.initialized ? <>
          <Button type="button" disabled={busy || round.task_status !== "PENDING" || round.available_additions === 0}
            aria-describedby={nothingToStart ? `round-nothing-to-start-${taskId}` : undefined}
            onClick={() => void change("start")}>{t("health.round.start")}</Button>
          {nothingToStart ? (
            <p id={`round-nothing-to-start-${taskId}`} data-testid="round-nothing-to-start"
              className="text-muted-foreground">{t("health.round.nothingToStart")}</p>
          ) : null}
        </> : <>
          <p className="text-xs text-muted-foreground">{t("health.round.snapshot", { date: formatDate(round.snapshot_at) })}</p>
          <Label htmlFor={`round-component-${taskId}`}>{t("health.round.component")}</Label>
          <select id={`round-component-${taskId}`}
            value={round.required_components.includes(component)
              || combinedTargets.some((item) => item.target === component) ? component : ""}
            disabled={busy} onChange={(event) => {
              const value = event.target.value;
              // hfu-09: a combined vial (ET + TT) is recorded once, linked to
              // its first component, and covers both.
              const combined = combinedTargets.find((item) => item.target === value);
              onComponentChange(value, combined ? combined.template : value);
            }}
            className="h-10 w-full rounded-md border bg-background px-3">
            <option value="">{t("health.round.pickComponent")}</option>
            {round.required_components.map((item) => <option key={item} value={item}>{programmeLabel(item, language)}</option>)}
            {combinedTargets.map((item) => (
              <option key={item.target} value={item.target}>{programmeLabel(item.target, language)}</option>
            ))}
          </select>
          {combinedTargets.length > 0 && (
            <p className="text-xs text-muted-foreground" data-testid="round-combined-hint">
              {t("health.round.combinedHint", { label: programmeLabel(combinedTargets[0].target, language) })}
            </p>
          )}
          <ul className="max-h-52 space-y-2 overflow-y-auto">
            {round.targets.map((target) => <li key={target.animal_id} className="rounded border p-2">
              <label className="flex items-center gap-2">
                <input type="checkbox" aria-label={t("health.round.selectTarget", { tag: target.animal_tag })}
                  aria-describedby={target.animal_status !== "ACTIVE"
                    ? `round-target-left-${taskId}-${target.animal_id}` : undefined}
                  data-testid={`round-target-${target.animal_id}`}
                  // hfu-12: a ticked box can always be unticked, even once
                  // its target is excluded or the round has closed.
                  disabled={busy || (!selected.includes(target.animal_id)
                    && (Boolean(target.exclusion_reason) || round.task_status !== "PENDING"))}
                  checked={selected.includes(target.animal_id)} onChange={(event) => {
                    const next = event.target.checked
                      ? [...selected, target.animal_id]
                      : selected.filter((id) => id !== target.animal_id);
                    setSelected(next);
                    const checked = event.target.checked;
                    setSelectedSeen((seen) => {
                      const nextSeen = { ...seen };
                      if (checked) {
                        nextSeen[target.animal_id] = { tag: target.animal_tag, covered: target.covered_components };
                      } else {
                        delete nextSeen[target.animal_id];
                      }
                      return nextSeen;
                    });
                    reportEdit({ selected: next });
                  }} />
                <span className="font-medium">{target.animal_tag}</span>
                <span data-testid={`round-target-bucket-${target.animal_id}`} className="text-muted-foreground">
                  {t("health.round.bucket", { bucket: enumLabel("bucket", target.current_bucket) })}</span>
              </label>
              {target.animal_status !== "ACTIVE" ? (
                // hfu-07: a dead, sold or culled animal is in no pen to dose.
                // hfu-17 R2: it describes the row's checkbox too.
                <p id={`round-target-left-${taskId}-${target.animal_id}`}
                  data-testid={`round-target-left-${target.animal_id}`} data-status={target.animal_status}
                  className="font-medium">
                  {t("health.round.targetLeft", { status: enumLabel("status", target.animal_status) })}</p>
              ) : null}
              <p>{t("health.round.coverage")}: {target.covered_components
                .map((item) => programmeLabel(item, language)).join(", ") || "—"}</p>
              {target.earlier_dose_components?.length ? (
                <p data-testid={`round-target-earlier-${target.animal_id}`} className="text-muted-foreground">
                  {t("health.round.coveredEarlier", { components: target.earlier_dose_components
                    .map((item) => programmeLabel(item, language)).join(", ") })}</p>
              ) : null}
              {target.pregnancy_notes?.map((note) => {
                // health-fu-03: a pregnant doe on a deworming round: no
                // albendazole below day 45 (the vet decides; exclude her with
                // a reason to leave her out).
                const text = pregnancyNoteText(note, t, language);
                return text === null ? null : (
                  <p key={note.kind} data-testid={`round-target-pregnancy-${target.animal_id}-${note.kind}`}
                    data-tone="warning" role="note"
                    className="rounded border border-warning/50 bg-warning-tint px-2 py-1 font-medium text-warning-tint-foreground dark:border-warning/40">
                    {text}</p>
                );
              })}
              {target.also_asked_by?.length ? (
                <div data-testid={`round-target-also-asked-${target.animal_id}`} data-tone="warning"
                  className="space-y-1 font-medium text-warning-tint-foreground">
                  {target.also_asked_by.map((ask) => (
                    <p key={`${ask.task_id}-${ask.component}`}>{alsoAskedByText(ask, t, language)}</p>
                  ))}
                </div>
              ) : null}
              {target.exclusion_reason ? <p>{t("health.round.exclusion")}: {target.exclusion_reason}</p> : null}
            </li>)}
          </ul>
          <PaginationControls total={round.total_targets} limit={round.limit} offset={round.offset}
            onOffsetChange={setOffset} label={t("health.form.reviewedListLabel")} disabled={disabled} />
          {offPageSelection ? (
            <div data-testid="round-selection-summary" className="flex flex-wrap items-center gap-2">
              <p className="font-medium">
                {t(selected.length === 1 ? "health.round.tickedCountOne" : "health.round.tickedCount",
                  { count: selected.length })}</p>
              <Button type="button" size="sm" variant="outline" data-testid="round-clear-selection"
                disabled={busy} onClick={clearSelection}>{t("health.round.clearSelection")}</Button>
            </div>
          ) : null}
          {round.task_status === "PENDING" ? <>
            <Label htmlFor={`round-arrival-${taskId}`}>{t("health.round.addAnimal")}</Label>
            <HealthAnimalPicker id={`round-arrival-${taskId}`} value={arrival} disabled={busy}
              staticOptions={[{ value: NO_ARRIVAL, label: t("common.none") }]}
              onAnimalChange={(choice) => {
                // A new pick is judged afresh: its own warning, an unticked box.
                setArrivalChoice(choice);
                setQuarantineRefused(false);
                setQuarantineAck(false);
              }}
              onValueChange={(value) => {
                const next = value === NO_ARRIVAL ? "" : value;
                setArrival(next);
                if (next === "") setArrivalChoice(null);
                reportEdit({ arrival: next });
              }} />
            {quarantineAdd ? (
              <div data-testid="round-quarantine-add" data-tone="warning"
                className="space-y-2 rounded-md border border-warning/50 bg-warning-tint p-2 text-warning-tint-foreground dark:border-warning/40">
                <p id={quarantineWarningId} data-testid="round-quarantine-add-warning">
                  {t(round.quarantine_joins_on_release === true
                    ? "health.round.quarantineAddWarning" : "health.round.quarantineAddWarningLater",
                  { tag: arrivalChoice?.value === arrival ? arrivalChoice.tagNumber : `#${arrival}` })}</p>
                {protocolOverlap.length > 0 ? (
                  // hfu-17: which of this round's vaccines the batch's own
                  // duties give again.
                  <p id={quarantineOverlapId} data-testid="round-quarantine-add-overlap" className="font-medium">
                    {t("health.round.quarantineAddOverlap", { components: protocolOverlap
                      .map((item) => programmeLabel(item, language)).join(", ") })}</p>
                ) : null}
                <label className="flex items-center gap-2 font-medium">
                  <input type="checkbox" data-testid="round-quarantine-add-confirm" checked={quarantineAck}
                    aria-describedby={quarantineDescribedBy}
                    disabled={busy} onChange={(event) => setQuarantineAck(event.target.checked)} />
                  {t("health.round.quarantineAddConfirm")}
                </label>
              </div>
            ) : null}
            <Label htmlFor={`round-reason-${taskId}`}>{t("health.round.reason")}</Label>
            {/* hfu-12: read-only, not disabled, while the panel's own change
                runs: a browser moves focus off a disabled box, and the
                operator who pressed Enter here lost their place. The record
                write still disables it. */}
            <Input id={`round-reason-${taskId}`} data-testid="round-reason" value={reason} maxLength={2000}
              disabled={disabled} readOnly={busy} onKeyDown={onReasonKeyDown}
              onChange={(event) => { setReason(event.target.value); reportEdit({ reason: event.target.value }); }} />
            {excludeWormCheckShown ? (
              <p id={excludeWormCheckId} data-testid="round-exclude-worm-check" data-tone="warning" role="note"
                className="rounded border border-warning/50 bg-warning-tint px-2 py-1 font-medium text-warning-tint-foreground dark:border-warning/40">
                {t("health.round.excludeWormCheck")}</p>
            ) : null}
            {excludeAllDosesShown ? (
              <p id={excludeAllDosesId} data-testid="round-exclude-all-doses" data-tone="warning" role="note"
                className="rounded border border-warning/50 bg-warning-tint px-2 py-1 font-medium text-warning-tint-foreground dark:border-warning/40">
                {t("health.round.excludeAllDoses", { components: round.required_components
                  .map((item) => programmeLabel(item, language)).join(", ") })}</p>
            ) : null}
            {alsoStops.length > 0 ? (
              // health-fu-05: said before Exclude, per animal, naming every
              // component the exclusion stops this round asking it for.
              <div id={excludeAlsoStopsId} data-testid="round-exclude-also-stops" data-tone="warning" role="note"
                className="space-y-1 rounded border border-warning/50 bg-warning-tint px-2 py-1 font-medium text-warning-tint-foreground dark:border-warning/40">
                {alsoStops.map((entry) => (
                  <p key={entry.animalId} data-testid={`round-exclude-also-stops-${entry.animalId}`}>
                    {t("health.round.excludeAlsoStops", { tag: entry.tag, components: entry.components
                      .map((item) => programmeLabel(item, language)).join(", ") })}</p>
                ))}
              </div>
            ) : null}
            <div className="flex flex-wrap gap-2">
              <Button type="button" variant="outline" data-testid="round-add" disabled={busy || !canAdd}
                aria-describedby={quarantineAdd && !quarantineAck ? quarantineDescribedBy : undefined}
                onClick={() => void change("add")}>{t("health.round.add")}</Button>
              <Button type="button" variant="outline" data-testid="round-exclude" disabled={busy || !canExclude}
                aria-describedby={excludeDescribedBy || undefined}
                onClick={() => void change("exclude")}>{t("health.round.exclude")}</Button>
              {editPending ? (
                // hfu-12: the record button's hint, beside the actions that
                // finish the change. The footer's copy is the announced one.
                <p data-testid="round-pending-note" className="basis-full text-muted-foreground">
                  {t("health.round.finishPendingChange")}</p>
              ) : null}
            </div>
          </> : null}
        </>}
      </> : null}
      {error ? <p role="alert" className="text-destructive">{error}</p> : null}
    </section>
  );
}
