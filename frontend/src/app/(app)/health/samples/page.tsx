"use client";

/**
 * quarantine-v2 round B: a sample duty's samples and results
 * (/health/samples?task_id=, with returnTo from the boards). There is no
 * navigation entry: the page is reached from its duty (a SAMPLES_FORM
 * quarantine step, the herd's herd_test_sample duty or the home herd's
 * brucellosis test), also when the duty is finished. Without a task_id it is
 * "Waiting for the lab": every sample of the farm whose result is not in,
 * whatever became of its duty, its goat or its batch (repair 5, R1).
 *
 * The first card lists what the duty still asks for, one row per goat (the
 * day-1 pooled dung sample picks its goats): the tests, the pot number, a
 * frozen box for a Johne's sample with no lab yet, and 'No sample today' with
 * the reason (the server books a catch-up the next day). A pregnancy scan's
 * result is entered with it. The day-30 vet visit also answers whether the
 * males were still penned apart. Saving posts every included row; a row that
 * conflicts with the goat's records is saved with its note (and a duty).
 *
 * The second card lists the recorded samples with their results; a test
 * still waiting for the lab takes its result here. A wrong result is
 * corrected by voiding it (the owner, or whoever entered it the same day) and
 * entering the right one on the same sample. health.view reads the page;
 * recording needs health.manage. The transport adds the Idempotency-Key
 * (lib/idempotent-request.ts).
 *
 * Repair 3 (R4, R16 (2)): the batch's pooled dung sample is its liver fluke
 * baseline only with the sedimentation's Fasciola count. Ticking
 * sedimentation on a pooled count asks for that count (0 when none were
 * seen); a pooled count saved without sedimentation says that it tells
 * nothing about liver fluke (the server then gives the drenched batch the
 * fluke drench, to be safe).
 *
 * Repair 5: the asks follow the sampling day (?on=): a goat that left since
 * may still be entered for that day, starts un-ticked and never holds Save, and
 * a goat whose day has not come shows it. What is typed is kept by goat and
 * kind through every reload; when the server answers that the list changed, the
 * page says who left it and who joined it. The page stays open while a sample
 * just saved waits for its result. A pool taken on the drench day says whether
 * it was before the drench; a gestation day much earlier than her record asks
 * "is it right?"; the day-30 form takes each goat's eyelid colour and body
 * score; the owner may pool 2 to 5 goats' dung for one Johne's test; a voided
 * day-30 answer is put right alone, for the visit's own day. A duty the app
 * closed because its goat died or left still takes a sample taken before
 * (late_until); "Waiting for the lab" lists those duties.
 */

import { keepPreviousData, useQueryClient } from "@tanstack/react-query";
import { FlaskConical, Hourglass } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState, type ReactNode } from "react";

import {
  useHealthPurchaseBatchOptionsApiHealthPurchaseBatchesGet,
  useRecordResultsRouteApiHealthTestResultsSamplesSampleIdResultsPost,
  useRecordSamplesRouteApiHealthTestResultsSamplesPost,
  useTestResultsPageApiHealthTestResultsGet,
  useVoidResultRouteApiHealthTestResultsResultsResultIdVoidPost,
  useVoidSampleRouteApiHealthTestResultsSamplesSampleIdVoidPost,
} from "@/api/generated/endpoints";
import type {
  ConfirmGestationOut,
  GoatScoreIn,
  LabResultIn,
  LabResultOut,
  LabSampleOut,
  LateSampleDutyOut,
  SampleAskOut,
  SampleRowIn,
} from "@/api/generated/models";
import { BackLink } from "@/components/back-link";
import { EmptyState } from "@/components/empty-state";
import { ErrorState } from "@/components/error-state";
import { ListChangeNotice, type ListChange } from "@/components/list-change-notice";
import { NeedsConnection } from "@/components/needs-connection";
import { PageHeader } from "@/components/page-header";
import { PermissionGate } from "@/components/permission-gate";
import { PageSkeleton } from "@/components/skeletons";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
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
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api-client";
import { useBackLinkLabel } from "@/lib/back-link";
import { addDays, farmToday, formatDate } from "@/lib/format";
import { useLanguage, useT, type TFn } from "@/lib/i18n";
import {
  FEC_METHOD_CODES,
  METHOD_KEYS,
  ORGANISM_CODES,
  ORGANISM_KEYS,
  RESULT_KEYS,
  ROUTE_KEYS,
  SAMPLE_KIND_KEYS,
  SCAN_ROUTE_CODES,
  TEST_KEYS,
  codeLabel,
  codeList,
  countInvalid,
  parseCount,
  resultsFor,
} from "@/lib/lab-tests";
import { permittedAppPath, withReturnTo } from "@/lib/permission-navigation";
import { invalidateFarmData } from "@/lib/query-invalidation";
import { mapServerError } from "@/lib/server-error-phrases";
import { resolveTaskTitle } from "@/lib/task-title";
import { toast } from "@/lib/toast";
import { usePermissions, type PermissionsState } from "@/lib/use-permissions";

/** OD-19 part 2: the owner's Johne's pool takes the dung of 2 to 5 goats. */
const JOHNES_POOL_MAX = 5;

function positiveId(raw: string | null): number | null {
  if (raw === null || !/^\d+$/.test(raw)) return null;
  const value = Number(raw);
  return Number.isSafeInteger(value) && value > 0 ? value : null;
}

function failure(t: TFn, err: unknown): string {
  return err instanceof ApiError
    ? mapServerError(t, err.detail, err.status, err.code, err)
    : t("common.somethingWentWrong");
}

interface AskState {
  include: boolean;
  noSample: boolean;
  reason: string;
  pot: string;
  tests: string[];
  frozen: boolean;
  pool: number[];
  scanResult: string;
  scanRoute: string;
  gestation: string;
  kids: string;
  /** "Is this gestation day right?" answered yes. */
  gestationRight: boolean;
  /** A pool of the drench day: taken before the drench (null: not answered). */
  beforeDrench: boolean | null;
}

/** Repair 6 (R43): the alternatives of an ask (iELISA or CFT), one of which the
 * sample needs, also beside tests asked anyway. */
function needsChoice(ask: SampleAskOut, tests: readonly string[]): boolean {
  const choices = ask.choices ?? [];
  return choices.length > 0 && !choices.some((test) => tests.includes(test));
}

function initialState(ask: SampleAskOut): AskState {
  const tests = [...(ask.tests ?? [])];
  if (needsChoice(ask, tests)) tests.push(ask.choices![0]);
  const here = (ask.pool_candidates ?? []).filter((goat) => !(ask.pool_left ?? []).includes(goat));
  return {
    // A goat that left since the sampling day is entered only on purpose.
    include: ask.left !== true,
    noSample: false,
    reason: "",
    pot: "",
    tests,
    frozen: false,
    pool: here.slice(0, ask.pool_size ?? 0),
    scanResult: "",
    scanRoute: "",
    gestation: "",
    kids: "",
    gestationRight: false,
    beforeDrench: null,
  };
}

/** Repair 5 (IR40): a gestation day this much earlier than her record, the
 * arrival check or another scan is asked about. */
function needsConfirming(raw: string, below: number | null | undefined): boolean {
  const day = parseCount(raw);
  return below != null && day.kind === "ok" && day.value < below;
}

/** The row's request body, or null when it is not ready (a scan's result
 * missing, a pool not filled or not answered 'before the drench?', neither
 * iELISA nor CFT ticked where one is needed, no reason for 'no sample'). */
function rowBody(ask: SampleAskOut, state: AskState, day: string): SampleRowIn | null {
  const kind = ask.kind as SampleRowIn["kind"];
  if (state.noSample) {
    if (state.reason.trim() === "") return null;
    return { animal_id: ask.animal_id ?? null, kind, no_sample_reason: state.reason.trim() };
  }
  if (needsChoice(ask, state.tests)) return null;
  const row: SampleRowIn = {
    animal_id: ask.animal_id ?? null,
    kind,
    tests: state.tests as SampleRowIn["tests"],
    ...(state.pot.trim() ? { pot_number: state.pot.trim() } : {}),
    ...(state.frozen ? { stored_frozen: true } : {}),
  };
  if (ask.animal_id == null) {
    if (state.pool.length !== (ask.pool_size ?? 0)) return null;
    row.pool_animal_ids = state.pool;
    if (onDrenchDay(ask, day)) {
      if (state.beforeDrench === null) return null;
      row.taken_before_drench = state.beforeDrench;
    }
  }
  if (ask.kind === "PREGNANCY_SCAN") {
    if (state.scanResult === "") return null;
    if (state.scanResult !== "NOT_SURE" && state.scanRoute === "") return null;
    const result: LabResultIn = {
      test: "PREGNANCY_SCAN",
      result: state.scanResult as LabResultIn["result"],
      ...(state.scanRoute ? { scan_route: state.scanRoute as LabResultIn["scan_route"] } : {}),
    };
    if (state.scanResult === "PREGNANT") {
      const gestation = parseCount(state.gestation);
      const kids = parseCount(state.kids);
      if (gestation.kind !== "ok" || kids.kind === "invalid") return null;
      result.gestation_day = gestation.value;
      if (kids.kind === "ok") result.kid_count = kids.value;
      if (needsConfirming(state.gestation, ask.confirm_below_day) && state.gestationRight) {
        result.gestation_confirmed = true;
      }
    }
    row.results = [result];
  }
  return row;
}


/** IR5: an ask not yet due on the chosen day (its first day comes later). */
function notYetDue(ask: SampleAskOut, day: string): boolean {
  return ask.not_before != null && day < ask.not_before;
}

/** Repair 5 (R4 'before any drench'): dung taken on the drench day itself says
 * whether it was taken before the drench; the server never guesses it. */
function onDrenchDay(ask: SampleAskOut, day: string): boolean {
  return ask.animal_id == null && ask.drench_on != null && day >= ask.drench_on && !pastWindow(ask, day);
}

/** IR20: the pooled baseline past its window (taken after the first drench):
 * only 'no sample today' is accepted. The drench day itself is asked about. */
function pastWindow(ask: SampleAskOut, day: string): boolean {
  if (ask.animal_id != null || ask.not_after == null) return false;
  const last = ask.drench_on != null ? addDays(ask.not_after, 1) : ask.not_after;
  return day > last;
}

/** The samples of these that still wait for a result. */
function waitingForResults(samples: readonly LabSampleOut[]): LabSampleOut[] {
  return samples.filter((sample) => sample.no_sample_reason == null && missingTests(sample).length > 0);
}

function missingTests(sample: LabSampleOut): string[] {
  const done = new Set(
    (sample.results ?? []).filter((result) => result.voided_at == null).map((result) => result.test),
  );
  return (sample.tests_requested ?? []).filter((test) => !done.has(test));
}

interface ScoreState {
  famacha: string;
  bcs: string;
}

/** A typed eyelid colour or body score the server would refuse. */
function scoreInvalid(field: keyof ScoreState, raw: string): boolean {
  const text = raw.trim();
  if (text === "") return false;
  return field === "famacha" ? !/^[1-5]$/.test(text) : !(/^[1-5](\.\d)?$/.test(text) && Number(text) <= 5);
}

function scoreRows(scores: Record<number, ScoreState>): GoatScoreIn[] {
  return Object.entries(scores)
    .filter(([, row]) => row.famacha.trim() !== "" || row.bcs.trim() !== "")
    .map(([animalId, row]) => ({
      animal_id: Number(animalId),
      ...(row.famacha.trim() !== "" ? { famacha: Number(row.famacha) } : {}),
      ...(row.bcs.trim() !== "" ? { bcs: row.bcs.trim() } : {}),
    }));
}

function AskRow({
  index,
  ask,
  state,
  onChange,
  canFreeze,
  day,
  inPool = false,
  score,
  onScore,
}: {
  index: number;
  ask: SampleAskOut;
  state: AskState;
  onChange: (next: AskState) => void;
  canFreeze: boolean;
  day: string;
  /** Her dung goes into the owner's Johne's pool, so this row is not sent. */
  inPool?: boolean;
  /** The day-30 visit: her eyelid colour and body score, on her first row. */
  score?: ScoreState;
  onScore?: (next: ScoreState) => void;
}) {
  const t = useT();
  const choices = [...(ask.choices ?? []), ...(ask.optional ?? [])];
  const pooled = ask.animal_id == null;
  // R5 (6): keeping a Johne's sample frozen (no lab yet) is the owner's call.
  const frozenAllowed = canFreeze && (ask.kind === "JOHNES_FAECES" || ask.kind === "SERUM");
  const early = notYetDue(ask, day);
  const late = pastWindow(ask, day);
  return (
    <li className="space-y-3 rounded-md border p-3" data-testid={`ask-${index}`} data-due={!early}>
      <div className="flex flex-wrap items-center gap-3">
        <Checkbox
          id={`ask-include-${index}`}
          checked={state.include && !early && !inPool}
          disabled={early || inPool}
          onCheckedChange={(value) => onChange({ ...state, include: value === true })}
          data-testid={`ask-include-${index}`}
        />
        <Label htmlFor={`ask-include-${index}`} className="font-medium">
          {pooled ? t("labTest.page.pooled") : ask.tag} · {codeLabel(t, SAMPLE_KIND_KEYS, ask.kind)}
        </Label>
        <span className="text-sm text-muted-foreground">{codeList(t, TEST_KEYS, state.tests)}</span>
        {ask.left ? (
          <span className="text-sm text-muted-foreground" data-testid={`ask-left-${index}`}>
            {t("labTest.page.leftSince")}
          </span>
        ) : null}
        {inPool ? (
          <span className="text-sm text-muted-foreground" data-testid={`ask-in-pool-${index}`}>
            {t("labTest.page.inJohnesPool")}
          </span>
        ) : null}
      </div>
      {early && ask.not_before ? (
        <p className="text-sm text-muted-foreground" data-testid={`ask-not-before-${index}`}>
          {t("labTest.page.notBefore", { date: formatDate(ask.not_before) })}
        </p>
      ) : null}
      {late && ask.not_after ? (
        <p className="text-sm text-muted-foreground" data-testid={`ask-not-after-${index}`}>
          {t("labTest.page.notAfter", { date: formatDate(ask.not_after) })}
        </p>
      ) : null}
      {score !== undefined && onScore !== undefined && !early ? (
        <ScoreFields index={index} score={score} onChange={onScore} />
      ) : null}
      {state.include && !early && !inPool ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="flex items-center gap-2 sm:col-span-2">
            <Checkbox
              id={`ask-nosample-${index}`}
              checked={state.noSample || late}
              disabled={late}
              onCheckedChange={(value) => onChange({ ...state, noSample: value === true })}
              data-testid={`ask-nosample-${index}`}
            />
            <Label htmlFor={`ask-nosample-${index}`}>{t("labTest.page.noSample")}</Label>
          </div>
          {state.noSample || late ? (
            <div className="space-y-1 sm:col-span-2">
              <Label htmlFor={`ask-reason-${index}`}>{t("labTest.page.noSampleReason")}</Label>
              <Input
                id={`ask-reason-${index}`}
                value={state.reason}
                maxLength={500}
                onChange={(event) => onChange({ ...state, reason: event.target.value })}
                data-testid={`ask-reason-${index}`}
              />
            </div>
          ) : (
            <>
              {choices.length > 0 ? (
                <fieldset className="space-y-1 sm:col-span-2">
                  <legend className="text-sm font-medium">{t("labTest.page.tests")}</legend>
                  <div className="flex flex-wrap gap-3">
                    {choices.map((test) => (
                      <label key={test} className="flex items-center gap-2 text-sm">
                        <Checkbox
                          checked={state.tests.includes(test)}
                          onCheckedChange={(value) =>
                            onChange({
                              ...state,
                              tests:
                                value === true
                                  ? [...state.tests, test]
                                  : state.tests.filter((item) => item !== test),
                            })
                          }
                          data-testid={`ask-test-${index}-${test}`}
                        />
                        {codeLabel(t, TEST_KEYS, test)}
                      </label>
                    ))}
                  </div>
                  {needsChoice(ask, state.tests) ? (
                    <p className="text-xs text-destructive" data-testid={`ask-choice-needed-${index}`}>
                      {t("labTest.page.chooseConfirmation")}
                    </p>
                  ) : null}
                </fieldset>
              ) : null}
              <div className="space-y-1">
                <Label htmlFor={`ask-pot-${index}`}>{t("labTest.page.pot")}</Label>
                <Input
                  id={`ask-pot-${index}`}
                  value={state.pot}
                  maxLength={40}
                  onChange={(event) => onChange({ ...state, pot: event.target.value })}
                  data-testid={`ask-pot-${index}`}
                />
              </div>
              {frozenAllowed ? (
                <label className="flex items-center gap-2 text-sm">
                  <Checkbox
                    checked={state.frozen}
                    onCheckedChange={(value) => onChange({ ...state, frozen: value === true })}
                    data-testid={`ask-frozen-${index}`}
                  />
                  {t("labTest.page.frozen")}
                </label>
              ) : null}
              {pooled ? (
                <fieldset className="space-y-1 sm:col-span-2" data-testid={`ask-pool-${index}`}>
                  <legend className="text-sm">
                    {t("labTest.page.poolPick", { count: ask.pool_size ?? 0 })}
                  </legend>
                  <div className="flex flex-wrap gap-3">
                    {(ask.pool_candidates ?? []).map((animalId, position) => (
                      <label key={animalId} className="flex items-center gap-2 text-sm">
                        <Checkbox
                          checked={state.pool.includes(animalId)}
                          onCheckedChange={(value) =>
                            onChange({
                              ...state,
                              pool:
                                value === true
                                  ? [...state.pool, animalId]
                                  : state.pool.filter((item) => item !== animalId),
                            })
                          }
                          data-testid={`ask-pool-${index}-${animalId}`}
                        />
                        {(ask.pool_tags ?? [])[position] ?? `#${animalId}`}
                        {(ask.pool_left ?? []).includes(animalId) ? (
                          <span className="text-muted-foreground">{t("labTest.page.leftSince")}</span>
                        ) : null}
                      </label>
                    ))}
                  </div>
                </fieldset>
              ) : null}
              {onDrenchDay(ask, day) ? (
                <fieldset className="space-y-2 sm:col-span-2" data-testid={`ask-before-drench-${index}`}>
                  <legend className="text-sm font-medium">{t("labTest.page.beforeDrench")}</legend>
                  <div className="flex gap-2">
                    {([true, false] as const).map((answer) => (
                      <Button
                        key={String(answer)}
                        type="button"
                        size="sm"
                        variant={state.beforeDrench === answer ? "default" : "outline"}
                        aria-pressed={state.beforeDrench === answer}
                        onClick={() => onChange({ ...state, beforeDrench: answer })}
                        data-testid={`ask-before-drench-${index}-${answer ? "yes" : "no"}`}
                      >
                        {t(answer ? "common.yes" : "common.no")}
                      </Button>
                    ))}
                  </div>
                  <p className="text-xs text-muted-foreground">{t("labTest.page.beforeDrenchHint")}</p>
                </fieldset>
              ) : null}
              {ask.kind === "PREGNANCY_SCAN" ? (
                <ScanFields index={index} ask={ask} state={state} onChange={onChange} />
              ) : null}
            </>
          )}
        </div>
      ) : null}
    </li>
  );
}

/** The day-30 visit's eyelid colour (FAMACHA) and body score of one goat. */
function ScoreFields({
  index,
  score,
  onChange,
}: {
  index: number;
  score: ScoreState;
  onChange: (next: ScoreState) => void;
}) {
  const t = useT();
  return (
    <div className="grid gap-3 sm:grid-cols-2" data-testid={`ask-scores-${index}`}>
      {(["famacha", "bcs"] as const).map((field) => (
        <div key={field} className="space-y-1">
          <Label htmlFor={`ask-${field}-${index}`}>
            {t(field === "famacha" ? "labTest.page.eyelid" : "labTest.page.bodyScore")}
          </Label>
          <Input
            id={`ask-${field}-${index}`}
            inputMode="decimal"
            className="tabular-nums"
            value={score[field]}
            aria-invalid={scoreInvalid(field, score[field])}
            onChange={(event) => onChange({ ...score, [field]: event.target.value })}
            data-testid={`ask-${field}-${index}`}
          />
          {scoreInvalid(field, score[field]) ? (
            <p className="text-xs text-destructive" data-testid={`ask-${field}-${index}-invalid`}>
              {t(field === "famacha" ? "labTest.page.eyelidInvalid" : "labTest.page.bodyScoreInvalid")}
            </p>
          ) : null}
        </div>
      ))}
    </div>
  );
}

/** "Is 35 right?": the day puts her much earlier in pregnancy than her record,
 * the arrival check or another scan. Saved without the tick, it dates nothing
 * and the vet is asked to look at her records. */
function GestationQuestion({
  id,
  typed,
  below,
  checked,
  onChange,
}: {
  id: string;
  typed: string;
  below: number | null | undefined;
  checked: boolean;
  onChange: (value: boolean) => void;
}) {
  const t = useT();
  if (!needsConfirming(typed, below)) return null;
  const days = typed.trim();
  return (
    <div
      className="space-y-2 rounded-md border border-warning/50 bg-warning-tint p-2 text-sm text-warning-tint-foreground sm:col-span-2 dark:border-warning/40"
      data-testid={id}
    >
      <p>{t("labTest.page.gestationQuestion", { days })}</p>
      <label className="flex items-center gap-2">
        <Checkbox
          checked={checked}
          onCheckedChange={(value) => onChange(value === true)}
          data-testid={`${id}-yes`}
        />
        {t("labTest.page.gestationRight", { days })}
      </label>
    </div>
  );
}

function ScanFields({
  index,
  ask,
  state,
  onChange,
}: {
  index: number;
  ask: SampleAskOut;
  state: AskState;
  onChange: (next: AskState) => void;
}) {
  const t = useT();
  return (
    <>
      <div className="space-y-1">
        <Label>{t("labTest.page.result")}</Label>
        <Select value={state.scanResult} onValueChange={(value) => onChange({ ...state, scanResult: value })}>
          <SelectTrigger data-testid={`ask-scan-result-${index}`}>
            <SelectValue placeholder={t("labTest.page.result")} />
          </SelectTrigger>
          <SelectContent>
            {resultsFor("PREGNANCY_SCAN").map((code) => (
              <SelectItem key={code} value={code}>
                {codeLabel(t, RESULT_KEYS, code)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="space-y-1">
        <Label>{t("labTest.page.route")}</Label>
        <Select value={state.scanRoute} onValueChange={(value) => onChange({ ...state, scanRoute: value })}>
          <SelectTrigger data-testid={`ask-scan-route-${index}`}>
            <SelectValue placeholder={t("labTest.page.route")} />
          </SelectTrigger>
          <SelectContent>
            {SCAN_ROUTE_CODES.map((code) => (
              <SelectItem key={code} value={code}>
                {codeLabel(t, ROUTE_KEYS, code)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      {state.scanResult === "PREGNANT" ? (
        <>
          <NumberField
            id={`ask-gestation-${index}`}
            label={t("labTest.page.gestationDay")}
            value={state.gestation}
            onChange={(gestation) => onChange({ ...state, gestation })}
          />
          <NumberField
            id={`ask-kids-${index}`}
            label={t("labTest.page.kidCount")}
            value={state.kids}
            onChange={(kids) => onChange({ ...state, kids })}
          />
          <GestationQuestion
            id={`ask-gestation-question-${index}`}
            typed={state.gestation}
            below={ask.confirm_below_day}
            checked={state.gestationRight}
            onChange={(gestationRight) => onChange({ ...state, gestationRight })}
          />
        </>
      ) : null}
    </>
  );
}

interface ResultState {
  test: string;
  spoiled: boolean;
  result: string;
  method: string;
  factor: string;
  eggs: string;
  strongyle: string;
  nematodirus: string;
  trichuris: string;
  moniezia: string;
  sedimentation: boolean;
  fasciola: string;
  amphistome: string;
  opg: string;
  route: string;
  gestation: string;
  kids: string;
  organism: string;
  labReference: string;
  note: string;
  resultedOn: string;
  gestationRight: boolean;
}

function blankResult(test: string): ResultState {
  return {
    test,
    spoiled: false,
    result: "",
    method: "",
    factor: "",
    eggs: "",
    strongyle: "",
    nematodirus: "",
    trichuris: "",
    moniezia: "",
    sedimentation: false,
    fasciola: "",
    amphistome: "",
    opg: "",
    route: "",
    gestation: "",
    kids: "",
    organism: "",
    labReference: "",
    note: "",
    resultedOn: "",
    gestationRight: false,
  };
}

/** R4, R16 (2), repair 3: the batch's pooled dung sample is its liver fluke
 *  baseline only when the sedimentation counted the Fasciola eggs (0 when
 *  none were seen). With sedimentation ticked on a pooled sample the count
 *  is asked for; without it the result is still saved, and the server gives
 *  the drenched batch the fluke drench to be safe. */
function fasciolaMissing(state: ResultState, pooled: boolean): boolean {
  return pooled && state.sedimentation && state.fasciola.trim() === "";
}

/** The result's body, or null when it is not ready (``below``: a gestation day
 * under it is asked about, needsConfirming). */
function resultBody(
  state: ResultState,
  pooled = false,
  below: number | null | undefined = null,
): LabResultIn | null {
  const base: LabResultIn = {
    test: state.test as LabResultIn["test"],
    result: "NEGATIVE",
    ...(state.resultedOn ? { resulted_on: state.resultedOn } : {}),
    ...(state.labReference.trim() ? { lab_reference: state.labReference.trim() } : {}),
    ...(state.note.trim() ? { note: state.note.trim() } : {}),
  };
  if (state.test === "FEC") {
    if (state.spoiled) return { ...base, result: "SAMPLE_FAILED" };
    const strongyle = parseCount(state.strongyle);
    const factor = parseCount(state.factor);
    const eggs = parseCount(state.eggs);
    if (state.method === "" || strongyle.kind !== "ok" || factor.kind !== "ok" || eggs.kind !== "ok") {
      return null;
    }
    // IR14: a filled optional count that cannot be read blocks Save; it is
    // never dropped from the request.
    const optionalFields = [state.nematodirus, state.trichuris, state.moniezia, state.opg];
    if (state.sedimentation) optionalFields.push(state.fasciola, state.amphistome);
    if (optionalFields.some((raw) => countInvalid(raw))) return null;
    if (fasciolaMissing(state, pooled)) return null;
    const optional = (raw: string) => {
      const parsed = parseCount(raw);
      return parsed.kind === "ok" ? parsed.value : undefined;
    };
    return {
      ...base,
      result: strongyle.value > 0 ? "POSITIVE" : "NEGATIVE",
      fec_method: state.method as LabResultIn["fec_method"],
      multiplication_factor: factor.value,
      eggs_counted: eggs.value,
      strongyle_epg: strongyle.value,
      nematodirus_epg: optional(state.nematodirus),
      trichuris_epg: optional(state.trichuris),
      moniezia_epg: optional(state.moniezia),
      opg: optional(state.opg),
      sedimentation_done: state.sedimentation,
      ...(state.sedimentation
        ? { fasciola_epg: optional(state.fasciola), amphistome_epg: optional(state.amphistome) }
        : {}),
    };
  }
  if (state.result === "") return null;
  const body: LabResultIn = { ...base, result: state.result as LabResultIn["result"] };
  if (state.test === "PREGNANCY_SCAN") {
    if (state.result !== "NOT_SURE" && state.route === "") return null;
    if (state.route) body.scan_route = state.route as LabResultIn["scan_route"];
    if (state.result === "PREGNANT") {
      const day = parseCount(state.gestation);
      const kids = parseCount(state.kids);
      if (day.kind !== "ok" || kids.kind === "invalid") return null;
      body.gestation_day = day.value;
      if (kids.kind === "ok") body.kid_count = kids.value;
      if (needsConfirming(state.gestation, below) && state.gestationRight) {
        body.gestation_confirmed = true;
      }
    }
  }
  if (state.test === "BLOOD_SMEAR" && state.result === "POSITIVE" && state.organism !== "") {
    body.smear_organism = state.organism as LabResultIn["smear_organism"];
  }
  return body;
}

function NumberField({
  id,
  label,
  value,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const t = useT();
  const invalid = countInvalid(value);
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        inputMode="numeric"
        className="tabular-nums"
        value={value}
        aria-invalid={invalid}
        onChange={(event) => onChange(event.target.value)}
        data-testid={id}
      />
      {invalid ? (
        <p className="text-xs text-destructive" data-testid={`${id}-invalid`}>
          {t("labTest.page.countInvalid")}
        </p>
      ) : null}
    </div>
  );
}

function ResultForm({
  sample,
  missing,
  onSaved,
}: {
  sample: LabSampleOut;
  missing: string[];
  onSaved: (unconfirmed: ConfirmGestationOut[]) => void;
}) {
  const t = useT();
  const [state, setState] = useState<ResultState>(() => blankResult(missing[0] ?? ""));
  const [error, setError] = useState<string | null>(null);
  const save = useRecordResultsRouteApiHealthTestResultsSamplesSampleIdResultsPost();
  const pooled = sample.kind === "FEC_POOLED";
  const body = resultBody(state, pooled, sample.confirm_below_day);
  const id = (name: string) => `result-${sample.id}-${name}`;
  const set = (patch: Partial<ResultState>) => setState((current) => ({ ...current, ...patch }));

  async function submit() {
    if (body === null) return;
    setError(null);
    try {
      const response = await save.mutateAsync({ sampleId: sample.id, data: { results: [body] } });
      if (response.status !== 200) return;
      toast.success(t("labTest.page.resultSaved"));
      setState(blankResult(missing.find((test) => test !== state.test) ?? ""));
      onSaved(response.data.confirm_gestation ?? []);
    } catch (err) {
      const message = failure(t, err);
      setError(message);
      toast.error(message);
    }
  }

  return (
    <div className="space-y-3 rounded-md border border-dashed p-3" data-testid={`result-form-${sample.id}`}>
      <div className="grid gap-3 sm:grid-cols-2">
        {missing.length > 1 ? (
          <div className="space-y-1">
            <Label>{t("labTest.page.tests")}</Label>
            <Select value={state.test} onValueChange={(value) => setState(blankResult(value))}>
              <SelectTrigger data-testid={id("test")}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {missing.map((test) => (
                  <SelectItem key={test} value={test}>
                    {codeLabel(t, TEST_KEYS, test)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        ) : null}
        {state.test === "FEC" ? (
          <>
            <label className="flex items-center gap-2 text-sm sm:col-span-2">
              <Checkbox
                checked={state.spoiled}
                onCheckedChange={(value) => set({ spoiled: value === true })}
                data-testid={id("spoiled")}
              />
              {t("labTest.result.SAMPLE_FAILED")}
            </label>
            {!state.spoiled ? (
              <>
                <div className="space-y-1">
                  <Label>{t("labTest.page.method")}</Label>
                  <Select value={state.method} onValueChange={(value) => set({ method: value })}>
                    <SelectTrigger data-testid={id("method")}>
                      <SelectValue placeholder={t("labTest.page.method")} />
                    </SelectTrigger>
                    <SelectContent>
                      {FEC_METHOD_CODES.map((code) => (
                        <SelectItem key={code} value={code}>
                          {codeLabel(t, METHOD_KEYS, code)}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <NumberField id={id("factor")} label={t("labTest.page.factor")} value={state.factor} onChange={(factor) => set({ factor })} />
                <NumberField id={id("eggs")} label={t("labTest.page.eggsCounted")} value={state.eggs} onChange={(eggs) => set({ eggs })} />
                <NumberField id={id("strongyle")} label={t("labTest.page.strongyle")} value={state.strongyle} onChange={(strongyle) => set({ strongyle })} />
                <NumberField id={id("nematodirus")} label={t("labTest.page.nematodirus")} value={state.nematodirus} onChange={(nematodirus) => set({ nematodirus })} />
                <NumberField id={id("trichuris")} label={t("labTest.page.trichuris")} value={state.trichuris} onChange={(trichuris) => set({ trichuris })} />
                <NumberField id={id("moniezia")} label={t("labTest.page.moniezia")} value={state.moniezia} onChange={(moniezia) => set({ moniezia })} />
                <NumberField id={id("opg")} label={t("labTest.page.opg")} value={state.opg} onChange={(opg) => set({ opg })} />
                <label className="flex items-center gap-2 text-sm sm:col-span-2">
                  <Checkbox
                    checked={state.sedimentation}
                    onCheckedChange={(value) => set({ sedimentation: value === true })}
                    data-testid={id("sedimentation")}
                  />
                  {t("labTest.page.sedimentation")}
                </label>
                {state.sedimentation ? (
                  <>
                    <NumberField id={id("fasciola")} label={t("labTest.page.fasciola")} value={state.fasciola} onChange={(fasciola) => set({ fasciola })} />
                    <NumberField id={id("amphistome")} label={t("labTest.page.amphistome")} value={state.amphistome} onChange={(amphistome) => set({ amphistome })} />
                  </>
                ) : null}
                {fasciolaMissing(state, pooled) ? (
                  <p className="text-xs text-destructive sm:col-span-2" data-testid={id("fasciola-required")}>
                    {t("labTest.page.fasciolaRequired")}
                  </p>
                ) : null}
                {pooled && !state.sedimentation ? (
                  <p className="rounded bg-warning-tint px-2 py-1 text-sm text-warning-tint-foreground sm:col-span-2" data-testid={id("no-fluke-count")}>
                    {t("labTest.page.poolNoFlukeCount")}
                  </p>
                ) : null}
              </>
            ) : null}
          </>
        ) : (
          <div className="space-y-1">
            <Label>{t("labTest.page.result")}</Label>
            <Select value={state.result} onValueChange={(value) => set({ result: value })}>
              <SelectTrigger data-testid={id("result")}>
                <SelectValue placeholder={t("labTest.page.result")} />
              </SelectTrigger>
              <SelectContent>
                {resultsFor(state.test).map((code) => (
                  <SelectItem key={code} value={code}>
                    {codeLabel(t, RESULT_KEYS, code)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        )}
        {state.test === "BLOOD_SMEAR" && state.result === "POSITIVE" ? (
          <div className="space-y-1">
            <Label>{t("labTest.page.smearOrganism")}</Label>
            <Select
              value={state.organism === "" ? "NONE" : state.organism}
              onValueChange={(value) => set({ organism: value === "NONE" ? "" : value })}
            >
              <SelectTrigger data-testid={id("organism")}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="NONE">{t("labTest.organism.NONE")}</SelectItem>
                {ORGANISM_CODES.map((code) => (
                  <SelectItem key={code} value={code}>
                    {codeLabel(t, ORGANISM_KEYS, code)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        ) : null}
        {state.test === "PREGNANCY_SCAN" ? (
          <>
            <div className="space-y-1">
              <Label>{t("labTest.page.route")}</Label>
              <Select value={state.route} onValueChange={(value) => set({ route: value })}>
                <SelectTrigger data-testid={id("route")}>
                  <SelectValue placeholder={t("labTest.page.route")} />
                </SelectTrigger>
                <SelectContent>
                  {SCAN_ROUTE_CODES.map((code) => (
                    <SelectItem key={code} value={code}>
                      {codeLabel(t, ROUTE_KEYS, code)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            {state.result === "PREGNANT" ? (
              <>
                <NumberField id={id("gestation")} label={t("labTest.page.gestationDay")} value={state.gestation} onChange={(gestation) => set({ gestation })} />
                <NumberField id={id("kids")} label={t("labTest.page.kidCount")} value={state.kids} onChange={(kids) => set({ kids })} />
                <GestationQuestion
                  id={id("gestation-question")}
                  typed={state.gestation}
                  below={sample.confirm_below_day}
                  checked={state.gestationRight}
                  onChange={(gestationRight) => set({ gestationRight })}
                />
              </>
            ) : null}
          </>
        ) : null}
        <div className="space-y-1">
          <Label htmlFor={id("on")}>{t("labTest.page.resultedOn")}</Label>
          <Input id={id("on")} type="date" value={state.resultedOn} onChange={(event) => set({ resultedOn: event.target.value })} data-testid={id("on")} />
        </div>
        <div className="space-y-1">
          <Label htmlFor={id("ref")}>{t("labTest.page.labReference")}</Label>
          <Input id={id("ref")} value={state.labReference} maxLength={255} onChange={(event) => set({ labReference: event.target.value })} data-testid={id("ref")} />
        </div>
        <div className="space-y-1 sm:col-span-2">
          <Label htmlFor={id("note")}>{t("labTest.page.note")}</Label>
          <Textarea id={id("note")} value={state.note} maxLength={500} onChange={(event) => set({ note: event.target.value })} data-testid={id("note")} />
        </div>
      </div>
      {error ? (
        <p className="text-sm text-destructive" role="alert" data-testid={id("error")}>
          {error}
        </p>
      ) : null}
      <Button type="button" size="sm" disabled={body === null || save.isPending} onClick={() => void submit()} data-testid={id("save")}>
        {t("labTest.page.saveResult")}
      </Button>
    </div>
  );
}

function resultLine(t: TFn, result: LabResultOut): string {
  const parts = [codeLabel(t, TEST_KEYS, result.test), codeLabel(t, RESULT_KEYS, result.result)];
  if (result.test === "FEC" && result.strongyle_epg != null) parts.push(`${t("labTest.page.strongyle")}: ${result.strongyle_epg}`);
  if (result.fasciola_epg != null) parts.push(`${t("labTest.page.fasciola")}: ${result.fasciola_epg}`);
  if (result.amphistome_epg != null) parts.push(`${t("labTest.page.amphistome")}: ${result.amphistome_epg}`);
  if (result.opg != null) parts.push(`${t("labTest.page.opg")}: ${result.opg}`);
  if (result.scan_route) parts.push(codeLabel(t, ROUTE_KEYS, result.scan_route));
  if (result.gestation_day != null) parts.push(`${t("labTest.page.gestationDay")}: ${result.gestation_day}`);
  if (result.smear_organism) parts.push(codeLabel(t, ORGANISM_KEYS, result.smear_organism));
  return parts.join(" · ");
}

function SampleCard({
  sample,
  canManage,
  onChanged,
  onVoid,
  onVoidSample,
}: {
  sample: LabSampleOut;
  canManage: boolean;
  onChanged: (unconfirmed: ConfirmGestationOut[]) => void;
  /** Absent on "Waiting for the lab": a wrong entry is voided on its duty. */
  onVoid?: (result: LabResultOut) => void;
  onVoidSample?: (sample: LabSampleOut) => void;
}) {
  const t = useT();
  const live = (sample.results ?? []).filter((result) => result.voided_at == null);
  const missing = missingTests(sample);
  const opgFound = live.some((result) => (result.opg ?? 0) > 0);
  return (
    <li className="space-y-2 rounded-md border p-3" data-testid={`sample-${sample.id}`}>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-medium">
          {sample.animal_tag ?? t("labTest.page.pooled")} · {codeLabel(t, SAMPLE_KIND_KEYS, sample.kind)}
        </span>
        <span className="text-muted-foreground">{formatDate(sample.sampled_on)}</span>
        {sample.pot_number ? <span className="text-muted-foreground">{sample.pot_number}</span> : null}
        {sample.stored_frozen ? <span className="text-muted-foreground">{t("labTest.page.frozen")}</span> : null}
        {canManage && sample.can_void && onVoidSample !== undefined ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => onVoidSample(sample)}
            data-testid={`sample-void-${sample.id}`}
          >
            {t("labTest.page.voidSample")}
          </Button>
        ) : null}
      </div>
      {sample.no_sample_reason ? (
        <p className="text-sm text-muted-foreground">
          {t("labTest.page.noSample")}: {sample.no_sample_reason}
        </p>
      ) : null}
      {sample.outcome_note ? (
        <p className="rounded bg-warning-tint px-2 py-1 text-sm text-warning-tint-foreground" data-testid={`sample-note-${sample.id}`}>
          {t("labTest.page.outcomeNote", { note: sample.outcome_note })}
        </p>
      ) : null}
      <ul className="space-y-1">
        {(sample.results ?? []).map((result) => (
          <li key={result.id} className="flex flex-wrap items-center gap-2 text-sm" data-testid={`result-${result.id}`} data-voided={result.voided_at != null}>
            <span className={result.voided_at != null ? "text-muted-foreground line-through" : undefined}>{resultLine(t, result)}</span>
            {result.voided_at != null && result.void_reason ? (
              <span className="text-xs text-muted-foreground">{t("labTest.page.voided", { reason: result.void_reason })}</span>
            ) : null}
            {canManage && result.can_void && onVoid !== undefined ? (
              <Button type="button" variant="outline" size="sm" onClick={() => onVoid(result)} data-testid={`result-void-${result.id}`}>
                {t("labTest.page.void")}
              </Button>
            ) : null}
          </li>
        ))}
      </ul>
      {opgFound ? <p className="text-sm text-muted-foreground">{t("labTest.page.opgRule")}</p> : null}
      {missing.length > 0 && sample.no_sample_reason == null ? (
        canManage ? (
          <ResultForm sample={sample} missing={missing} onSaved={onChanged} />
        ) : (
          <p className="text-sm text-muted-foreground">{t("labTest.page.waiting")}</p>
        )
      ) : null}
    </li>
  );
}

/** Repair 5 (R1): every sample of the farm still at the laboratory. A result
 * can always be entered, whatever became of its duty, its goat or its batch. */
function WaitingForTheLab({ header, canManage }: { header: ReactNode; canManage: boolean }) {
  const t = useT();
  const queryClient = useQueryClient();
  const query = useTestResultsPageApiHealthTestResultsGet({ waiting: true }, { query: { retry: false } });
  const samples = query.data?.status === 200 ? (query.data.data.samples ?? []) : undefined;
  const late = query.data?.status === 200 ? (query.data.data.late_duties ?? []) : [];
  const [unconfirmed, setUnconfirmed] = useState<ConfirmGestationOut[]>([]);
  return (
    <div className="space-y-6" data-testid="lab-waiting-page">
      {header}
      <NeedsConnection />
      <UnconfirmedGestations rows={unconfirmed} />
      {query.isError ? (
        <ErrorState title={t("common.somethingWentWrong")} onRetry={() => void query.refetch()} />
      ) : samples === undefined ? (
        <PageSkeleton cards={2} />
      ) : samples.length === 0 ? (
        <EmptyState
          icon={Hourglass}
          title={t("labTest.page.waitingNone")}
          description={t("labTest.page.waitingNoneHint")}
        />
      ) : (
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Hourglass className="size-4 text-primary" aria-hidden="true" />
              {t("labTest.page.waitingCount", { count: samples.length })}
            </CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="space-y-3">
              {samples.map((sample) => (
                <SampleCard
                  key={sample.id}
                  sample={sample}
                  canManage={canManage}
                  onChanged={(rows) => {
                    setUnconfirmed(rows);
                    invalidateFarmData(queryClient);
                    void query.refetch();
                  }}
                />
              ))}
            </ul>
          </CardContent>
        </Card>
      )}
      {canManage && late.length > 0 ? <LateDuties duties={late} /> : null}
      {canManage ? <QuarantineBatches /> : null}
    </div>
  );
}

/** The duties the app closed because their goat died or left: a sample taken
 * before that day still has its form (IR35). */
function LateDuties({ duties }: { duties: readonly LateSampleDutyOut[] }) {
  const t = useT();
  const { language } = useLanguage();
  return (
    <Card data-testid="lab-late-duties">
      <CardHeader>
        <CardTitle>{t("labTest.page.lateTitle")}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <p className="text-sm text-muted-foreground">{t("labTest.page.lateHint")}</p>
        <ul className="space-y-2">
          {duties.map((duty) => (
            <li key={duty.task_id} className="flex flex-wrap items-center gap-2 text-sm">
              <span>
                {resolveTaskTitle(
                  {
                    title: duty.title,
                    title_key: duty.title_key ?? null,
                    title_args: (duty.title_args ?? {}) as Record<string, unknown>,
                  },
                  language,
                )}
              </span>
              <span className="text-muted-foreground tabular-nums">
                {t("labTest.page.lateBy", { date: formatDate(duty.until) })}
              </span>
              <Link
                href={withReturnTo(`/health/samples?task_id=${duty.task_id}`, "/health/samples")}
                className={buttonVariants({ variant: "outline", size: "sm" })}
                data-testid={`lab-late-${duty.task_id}`}
              >
                {t("labTest.page.lateOpen")}
              </Link>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

/** The way from Health to each batch now in quarantine: its goats' findings,
 * samples and steps, also on a day with no duty open for it. */
function QuarantineBatches() {
  const t = useT();
  const query = useHealthPurchaseBatchOptionsApiHealthPurchaseBatchesGet({}, { query: { retry: false } });
  const batches = query.data?.status === 200 ? query.data.data.batches : [];
  if (batches.length === 0) return null;
  return (
    <Card data-testid="lab-quarantine-batches">
      <CardHeader>
        <CardTitle>{t("labTest.page.quarantineBatches")}</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-wrap gap-2">
        {batches.map((batch) => (
          <Link
            key={batch.id}
            href={withReturnTo(`/health/quarantine/${batch.id}`, "/health/samples")}
            className={buttonVariants({ variant: "outline", size: "sm" })}
            data-testid={`lab-quarantine-batch-${batch.id}`}
          >
            {t("picker.batch.optionLabel", { id: batch.id, count: batch.active_quarantine_animal_count })}
          </Link>
        ))}
      </CardContent>
    </Card>
  );
}

/** Scans just saved whose gestation day nobody confirmed: they date nothing. */
function UnconfirmedGestations({ rows }: { rows: readonly ConfirmGestationOut[] }) {
  const t = useT();
  if (rows.length === 0) return null;
  return (
    <div
      role="status"
      data-testid="lab-unconfirmed"
      className="space-y-1 rounded-md border border-warning/50 bg-warning-tint p-3 text-sm text-warning-tint-foreground dark:border-warning/40"
    >
      {rows.map((row) => (
        <p key={row.result_id}>
          {t("labTest.page.gestationUnconfirmed", { tag: row.animal_tag, days: row.gestation_day })}
        </p>
      ))}
    </div>
  );
}

function changeOf(before: readonly SampleAskOut[], after: readonly SampleAskOut[]): ListChange {
  const tags = (asks: readonly SampleAskOut[]) =>
    new Map(asks.filter((ask) => ask.animal_id != null && !ask.left).map((ask) => [ask.animal_id, ask.tag ?? ""]));
  const [was, now] = [tags(before), tags(after)];
  return {
    left: [...was].filter(([goat]) => !now.has(goat)).map(([, tag]) => tag),
    joined: [...now].filter(([goat]) => !was.has(goat)).map(([, tag]) => tag),
  };
}

function TestResultsContent({ perms }: { perms: PermissionsState }) {
  const t = useT();
  const searchParams = useSearchParams();
  const router = useRouter();
  const queryClient = useQueryClient();
  const rawTaskId = searchParams.get("task_id");
  const taskId = positiveId(rawTaskId);
  const returnTo = permittedAppPath(searchParams.get("returnTo"), perms.can);
  const backLabel = useBackLinkLabel(returnTo);
  const [sampledOn, setSampledOn] = useState("");
  const query = useTestResultsPageApiHealthTestResultsGet(
    { task_id: taskId ?? 0, ...(sampledOn ? { on: sampledOn } : {}) },
    // The asks follow the sampling day; what was typed stays while they load.
    { query: { enabled: taskId !== null, retry: false, placeholderData: keepPreviousData } },
  );
  const page = query.data?.status === 200 ? query.data.data : undefined;
  const saveSamples = useRecordSamplesRouteApiHealthTestResultsSamplesPost();
  const voidResult = useVoidResultRouteApiHealthTestResultsResultsResultIdVoidPost();
  const voidSample = useVoidSampleRouteApiHealthTestResultsSamplesSampleIdVoidPost();
  const canManage = perms.can("health.manage");
  const asks = useMemo(() => page?.open_asks ?? [], [page]);
  const [states, setStates] = useState<Record<string, AskState>>({});
  const [scores, setScores] = useState<Record<number, ScoreState>>({});
  const [johnesPool, setJohnesPool] = useState<number[]>([]);
  const [sexesApart, setSexesApart] = useState<boolean | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [change, setChange] = useState<ListChange | null>(null);
  const [unconfirmed, setUnconfirmed] = useState<ConfirmGestationOut[]>([]);
  const [savedWaiting, setSavedWaiting] = useState(false);
  const [voiding, setVoiding] = useState<LabResultOut | null>(null);
  const [voidReason, setVoidReason] = useState("");
  const [voidingSample, setVoidingSample] = useState<LabSampleOut | null>(null);
  const [sampleVoidReason, setSampleVoidReason] = useState("");

  const waitingList = rawTaskId === null;
  const header = (
    <>
      {returnTo !== null && backLabel !== null ? <BackLink href={returnTo} label={backLabel} /> : null}
      <PageHeader
        title={t(waitingList ? "labTest.page.waitingTitle" : "labTest.page.title")}
        description={t(waitingList ? "labTest.page.waitingDescription" : "labTest.page.description")}
      />
    </>
  );
  if (waitingList) return <WaitingForTheLab header={header} canManage={canManage} />;
  if (taskId === null || query.isError || (query.data !== undefined && query.data.status !== 200)) {
    return (
      <div className="space-y-6">
        {header}
        <ErrorState
          title={t("common.somethingWentWrong")}
          description={
            query.error instanceof ApiError && query.error.status !== 404
              ? mapServerError(t, query.error.detail, query.error.status, query.error.code, query.error)
              : t("labTest.page.notFound")
          }
          onRetry={taskId === null ? undefined : () => void query.refetch()}
        />
      </div>
    );
  }
  if (page === undefined) {
    return (
      <div className="space-y-6" role="status" aria-live="polite">
        {header}
        <PageSkeleton cards={2} />
      </div>
    );
  }

  const keyOf = (ask: SampleAskOut) => `${ask.animal_id ?? "pool"}:${ask.kind}`;
  // The app closed this duty because its goat left: a sample taken by then may
  // still be entered, and is dated that day unless another is chosen (IR35).
  const late = page.task_status === "PENDING" ? null : (page.late_until ?? null);
  const takenOn = sampledOn || late || "";
  // The day the form's samples are taken: the date chosen, else the farm's today.
  const day = takenOn || farmToday();
  const stateOf = (ask: SampleAskOut) => {
    const found = states[keyOf(ask)] ?? initialState(ask);
    // IR20: past the pool's window only 'no sample today' is sent.
    return pastWindow(ask, day) ? { ...found, noSample: true } : found;
  };
  // Repair 5 (OD-19 part 2): the owner may pool 2 to 5 goats' dung of the
  // day-1 duty for one Johne's test; each of them is then tested by the pool.
  const poolable =
    perms.isOwner && page.title_key === "quarantine_dung_sample"
      ? asks.filter((ask) => ask.kind === "JOHNES_FAECES" && ask.animal_id != null && !notYetDue(ask, day))
      : [];
  const pooledGoats = johnesPool.filter((goat) => poolable.some((ask) => ask.animal_id === goat));
  const inPool = (ask: SampleAskOut) =>
    ask.kind === "JOHNES_FAECES" && ask.animal_id != null && pooledGoats.includes(ask.animal_id);
  // IR5: an ask not due on the chosen day is not sent (its inputs wait).
  const included = asks.filter((ask) => stateOf(ask).include && !notYetDue(ask, day) && !inPool(ask));
  const bodies = included.map((ask) => rowBody(ask, stateOf(ask), day));
  const poolBody: SampleRowIn[] =
    pooledGoats.length >= 2
      ? [{ animal_id: null, kind: "JOHNES_FAECES", tests: ["JOHNES_PCR"], pool_animal_ids: pooledGoats }]
      : [];
  // The day-30 visit also takes each goat's eyelid colour and body score, on
  // the first of her rows.
  const scored = new Map<number, string>();
  if (page.title_key === "quarantine_vet_visit") {
    for (const ask of asks) {
      if (ask.animal_id != null && !ask.left && !scored.has(ask.animal_id)) scored.set(ask.animal_id, keyOf(ask));
    }
  }
  const typedScores = Object.fromEntries(Object.entries(scores).filter(([goat]) => scored.has(Number(goat))));
  const scoresOk = Object.values(typedScores).every(
    (row) => !scoreInvalid("famacha", row.famacha) && !scoreInvalid("bcs", row.bcs),
  );
  const sexesNeeded = page.needs_sexes_apart === true;
  // Repair 5 (V14): a voided day-30 answer is put right alone: its samples
  // stand, and it is entered for that visit's own day.
  const visitOn = page.visit_on ?? null;
  const rowsReady = included.length + poolBody.length > 0 && bodies.every((body) => body !== null);
  const answerAlone = visitOn !== null && included.length === 0 && poolBody.length === 0;
  const ready =
    (rowsReady || answerAlone) &&
    pooledGoats.length !== 1 &&
    scoresOk &&
    !query.isPlaceholderData &&
    (!sexesNeeded || sexesApart !== null);
  const open = page.task_status === "PENDING" || late !== null;
  const notDue = page.not_due ?? [];

  function refresh(rows: ConfirmGestationOut[] = []) {
    setUnconfirmed(rows);
    invalidateFarmData(queryClient);
    void query.refetch();
  }

  async function submit() {
    if (taskId === null || !ready) return;
    setError(null);
    setChange(null);
    setSavedWaiting(false);
    try {
      const sent = scoreRows(typedScores);
      const response = await saveSamples.mutateAsync({
        data: {
          task_id: taskId,
          ...(takenOn ? { sampled_on: takenOn } : {}),
          rows: [...bodies, ...poolBody].filter((body): body is SampleRowIn => body !== null),
          ...(sexesNeeded && sexesApart !== null ? { sexes_apart: sexesApart } : {}),
          ...(sent.length > 0 ? { scores: sent } : {}),
        },
      });
      if (response.status !== 200) return;
      toast.success(t("labTest.page.saved"));
      setStates({});
      setScores({});
      setJohnesPool([]);
      const unread = response.data.confirm_gestation ?? [];
      refresh(unread);
      // The laboratory answers later, on these samples: stay while one of them
      // waits, or a gestation day was not confirmed (repair 5, R1).
      const waits = waitingForResults(response.data.samples ?? []).length > 0;
      setSavedWaiting(waits);
      if (response.data.task_status === "DONE" && returnTo !== null && !waits && unread.length === 0) {
        router.push(returnTo);
      }
    } catch (err) {
      const message = failure(t, err);
      setError(message);
      toast.error(message);
      if (err instanceof ApiError && err.status === 409) {
        // The list changed under the form: read it again, keep what was typed,
        // and say who left it and who joined it.
        const again = await query.refetch();
        if (again.data?.status === 200) setChange(changeOf(asks, again.data.data.open_asks ?? []));
      }
    }
  }

  async function confirmVoidSample() {
    if (voidingSample === null || sampleVoidReason.trim() === "") return;
    try {
      const response = await voidSample.mutateAsync({
        sampleId: voidingSample.id,
        data: { reason: sampleVoidReason.trim() },
      });
      if (response.status !== 200) return;
      toast.success(t("labTest.page.sampleVoidedToast"));
      setVoidingSample(null);
      setSampleVoidReason("");
      refresh();
    } catch (err) {
      toast.error(failure(t, err));
    }
  }

  async function confirmVoid() {
    if (voiding === null || voidReason.trim() === "") return;
    try {
      const response = await voidResult.mutateAsync({ resultId: voiding.id, data: { reason: voidReason.trim() } });
      if (response.status !== 200) return;
      toast.success(t("labTest.page.voidedToast"));
      setVoiding(null);
      setVoidReason("");
      refresh();
    } catch (err) {
      toast.error(failure(t, err));
    }
  }

  return (
    <div className="space-y-6" data-testid="lab-results-page">
      {header}
      <NeedsConnection />
      {savedWaiting ? (
        <p role="status" className="rounded-md border p-3 text-sm" data-testid="lab-saved-waiting">
          {t("labTest.page.savedWaiting")}
        </p>
      ) : null}
      <UnconfirmedGestations rows={unconfirmed} />
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <FlaskConical className="size-4 text-primary" aria-hidden="true" />
            {t("labTest.page.asks")}
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          {!open ? (
            <p className="text-sm text-muted-foreground" data-testid="lab-results-closed">
              {t("labTest.page.closed")}
            </p>
          ) : asks.length === 0 && visitOn === null ? (
            <p className="text-sm text-muted-foreground" data-testid="lab-results-no-asks">
              {page.first_day != null && page.first_day > day
                ? t("labTest.page.firstDay", { date: formatDate(page.first_day) })
                : t("labTest.page.noAsks")}
            </p>
          ) : canManage ? (
            <>
              {late !== null ? (
                <p className="text-sm" data-testid="lab-late-until">
                  {t("labTest.page.lateUntil", { date: formatDate(late) })}
                </p>
              ) : null}
              {visitOn !== null ? (
                <p className="text-sm" data-testid="lab-visit-on">
                  {t("labTest.page.visitOn", { date: formatDate(visitOn) })}
                </p>
              ) : null}
              <ul className="space-y-3">
                {asks.map((ask, index) => (
                  <AskRow
                    key={keyOf(ask)}
                    index={index}
                    ask={ask}
                    state={stateOf(ask)}
                    canFreeze={perms.isOwner}
                    day={day}
                    inPool={inPool(ask)}
                    onChange={(next) => setStates((current) => ({ ...current, [keyOf(ask)]: next }))}
                    {...(ask.animal_id != null && scored.get(ask.animal_id) === keyOf(ask)
                      ? {
                          score: scores[ask.animal_id] ?? { famacha: "", bcs: "" },
                          onScore: (next: ScoreState) =>
                            setScores((current) => ({ ...current, [ask.animal_id as number]: next })),
                        }
                      : {})}
                  />
                ))}
              </ul>
              {poolable.length >= 2 ? (
                <fieldset className="space-y-2 rounded-md border p-3" data-testid="lab-johnes-pool">
                  <legend className="px-1 text-sm font-medium">{t("labTest.page.johnesPool")}</legend>
                  <p className="text-sm text-muted-foreground">{t("labTest.page.johnesPoolHint")}</p>
                  <div className="flex flex-wrap gap-3">
                    {poolable.map((ask) => (
                      <label key={ask.animal_id} className="flex items-center gap-2 text-sm">
                        <Checkbox
                          checked={pooledGoats.includes(ask.animal_id as number)}
                          disabled={
                            pooledGoats.length >= JOHNES_POOL_MAX &&
                            !pooledGoats.includes(ask.animal_id as number)
                          }
                          onCheckedChange={(value) =>
                            setJohnesPool(
                              value === true
                                ? [...pooledGoats, ask.animal_id as number]
                                : pooledGoats.filter((goat) => goat !== ask.animal_id),
                            )
                          }
                          data-testid={`lab-johnes-pool-${ask.animal_id}`}
                        />
                        {ask.tag}
                      </label>
                    ))}
                  </div>
                  {pooledGoats.length === 1 ? (
                    <p className="text-xs text-destructive" data-testid="lab-johnes-pool-one">
                      {t("labTest.page.johnesPoolTwo")}
                    </p>
                  ) : null}
                </fieldset>
              ) : null}
              <div className="grid gap-3 sm:grid-cols-2">
                <div className="space-y-1">
                  <Label htmlFor="lab-sampled-on">{t("labTest.page.sampledOn")}</Label>
                  <Input id="lab-sampled-on" type="date" value={takenOn} max={late ?? undefined} onChange={(event) => setSampledOn(event.target.value)} data-testid="lab-sampled-on" />
                </div>
                {sexesNeeded ? (
                  <fieldset className="space-y-2" data-testid="lab-sexes-apart">
                    <legend className="text-sm font-medium">{t("labTest.page.sexesApart")}</legend>
                    <div className="flex gap-2">
                      <Button type="button" size="sm" variant={sexesApart === true ? "default" : "outline"} aria-pressed={sexesApart === true} onClick={() => setSexesApart(true)} data-testid="lab-sexes-apart-yes">
                        {t("common.yes")}
                      </Button>
                      <Button type="button" size="sm" variant={sexesApart === false ? "default" : "outline"} aria-pressed={sexesApart === false} onClick={() => setSexesApart(false)} data-testid="lab-sexes-apart-no">
                        {t("common.no")}
                      </Button>
                    </div>
                    {sexesApart === null ? (
                      <p className="text-xs text-muted-foreground">{t("labTest.page.sexesApartRequired")}</p>
                    ) : null}
                  </fieldset>
                ) : null}
              </div>
              {error ? (
                <p className="text-sm text-destructive" role="alert" data-testid="lab-results-error">
                  {error}
                </p>
              ) : null}
              {change !== null && change.left.length + change.joined.length > 0 ? (
                <ListChangeNotice change={change} />
              ) : null}
              <Button type="button" disabled={!ready || saveSamples.isPending} onClick={() => void submit()} data-testid="lab-results-save">
                {t("labTest.page.save")}
              </Button>
            </>
          ) : null}
          {open && notDue.length > 0 ? (
            <ul className="space-y-1 text-sm text-muted-foreground" data-testid="lab-not-due">
              {notDue.map((ask) => (
                <li key={keyOf(ask)}>
                  {ask.tag} · {codeLabel(t, SAMPLE_KIND_KEYS, ask.kind)}
                  {ask.not_before != null ? ` · ${t("labTest.page.notBefore", { date: formatDate(ask.not_before) })}` : ""}
                </li>
              ))}
            </ul>
          ) : null}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>{t("labTest.page.recorded")}</CardTitle>
        </CardHeader>
        <CardContent>
          {(page.samples ?? []).length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("labTest.page.noneRecorded")}</p>
          ) : (
            <ul className="space-y-3">
              {(page.samples ?? []).map((sample) => (
                <SampleCard
                  key={sample.id}
                  sample={sample}
                  canManage={canManage}
                  onChanged={refresh}
                  onVoid={setVoiding}
                  onVoidSample={setVoidingSample}
                />
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
      <Dialog
        open={voidingSample !== null}
        onOpenChange={(next) => (next ? null : setVoidingSample(null))}
      >
        <DialogContent data-testid="sample-void-dialog">
          <DialogHeader>
            <DialogTitle>{t("labTest.page.voidSample")}</DialogTitle>
            <DialogDescription>
              {voidingSample
                ? `${voidingSample.animal_tag ?? t("labTest.page.pooled")} · ${codeLabel(t, SAMPLE_KIND_KEYS, voidingSample.kind)}`
                : ""}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-1">
            <Label htmlFor="sample-void-reason">{t("labTest.page.voidSampleReason")}</Label>
            <Input
              id="sample-void-reason"
              value={sampleVoidReason}
              maxLength={255}
              onChange={(event) => setSampleVoidReason(event.target.value)}
              data-testid="sample-void-reason"
            />
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setVoidingSample(null)}>
              {t("common.cancel")}
            </Button>
            <Button
              type="button"
              disabled={sampleVoidReason.trim() === "" || voidSample.isPending}
              onClick={() => void confirmVoidSample()}
              data-testid="sample-void-confirm"
            >
              {t("labTest.page.voidSampleConfirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog open={voiding !== null} onOpenChange={(next) => (next ? null : setVoiding(null))}>
        <DialogContent data-testid="result-void-dialog">
          <DialogHeader>
            <DialogTitle>{t("labTest.page.void")}</DialogTitle>
            <DialogDescription>{voiding ? resultLine(t, voiding) : ""}</DialogDescription>
          </DialogHeader>
          <div className="space-y-1">
            <Label htmlFor="result-void-reason">{t("labTest.page.voidReason")}</Label>
            <Input id="result-void-reason" value={voidReason} maxLength={255} onChange={(event) => setVoidReason(event.target.value)} data-testid="result-void-reason" />
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setVoiding(null)}>
              {t("common.cancel")}
            </Button>
            <Button type="button" disabled={voidReason.trim() === "" || voidResult.isPending} onClick={() => void confirmVoid()} data-testid="result-void-confirm">
              {t("labTest.page.voidConfirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function TestResultsFallback() {
  const t = useT();
  return (
    <div className="space-y-6" role="status" aria-live="polite">
      <PageHeader title={t("labTest.page.title")} description={t("labTest.page.description")} />
      <PageSkeleton cards={2} />
    </div>
  );
}

export default function TestResultsPage() {
  const perms = usePermissions();
  const t = useT();
  return (
    <Suspense fallback={<TestResultsFallback />}>
      <PermissionGate perms={perms} perm="health.view" label={t("labTest.page.title")} description={t("labTest.page.description")} cards={2}>
        <TestResultsContent perms={perms} />
      </PermissionGate>
    </Suspense>
  );
}
