"use client";

/**
 * quarantine-v2 round B: the day-1 arrival check of a purchase batch
 * (/health/quarantine/{batch}/arrival?task_id=, linked from the arrival duty).
 *
 * One row per goat of the batch in quarantine (every one, R2): temperature
 * after rest in shade with water (a hot goat breathing fast with no other
 * sign is taken again once cool: repair 2 offers that re-take only for her,
 * and sends it only for her), weight, eyelid (FAMACHA), body score, her
 * own age by teeth, kids at foot, visible late pregnancy, the signs that may
 * be a scheduled disease and what was found (ticks, lice, itchy crusted skin,
 * pallor, orf, an abscess, lameness, foot rot, a swollen testicle). The batch
 * answers the footbath (R3) and whether the sexes are penned apart, each a
 * Yes or No the recorder gives (repair 1: never a default No). The server
 * books what the findings set going (the ward's skin treatment, a scraping,
 * a smear, the vet's looks, a brucellosis investigation) and closes the
 * arrival duty. health.manage records it.
 *
 * Repair 3 (R61): a FAMACHA score of 4 or 5 (pale or white eyelids, the
 * card's anaemic scores) books her blood smear for tick fever, as the pale
 * finding does; the hint under the field says so.
 *
 * Repair 1 (IR14, R4-MF1): an unreadable number is named under its field,
 * never silently dropped; a weight over the species' credible maximum is
 * refused here; a weight the server finds 3 times or a third of her
 * reference comes back with that reference and a 're-weighed' tick, and the
 * form is sent again with weight_confirmed for her.
 *
 * Repair 5: after a void the form starts from the voided check, its values,
 * findings, answers and date, so a correction changes only what was wrong; a
 * goat that left since that day may still be entered, never must be; when the
 * list changed under the form, what was typed stays and the page says who left
 * and who joined; a 'No' says which duty it makes.
 */

import { useQueryClient } from "@tanstack/react-query";
import { ClipboardCheck } from "lucide-react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState } from "react";

import {
  useArrivalInspectionApiQuarantineBatchesBatchIdArrivalInspectionPost,
  useQuarantineBatchApiQuarantineBatchesBatchIdGet,
} from "@/api/generated/endpoints";
import type { GoatArrivalIn, QuarantineBatchOut, QuarantineGoatOut } from "@/api/generated/models";
import { BackLink } from "@/components/back-link";
import { ErrorState } from "@/components/error-state";
import { ListChangeNotice, type ListChange } from "@/components/list-change-notice";
import { NeedsConnection } from "@/components/needs-connection";
import { PageHeader } from "@/components/page-header";
import { PermissionGate } from "@/components/permission-gate";
import { PageSkeleton } from "@/components/skeletons";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api-client";
import { useBackLinkLabel } from "@/lib/back-link";
import { farmVocabulary } from "@/lib/farm-vocabulary";
import { farmToday, formatDate, formatNumber } from "@/lib/format";
import { useT, type TFn } from "@/lib/i18n";
import { FINDING_CODES, FINDING_KEYS, SIGN_CODES, SIGN_KEYS, codeLabel } from "@/lib/lab-tests";
import { permittedAppPath } from "@/lib/permission-navigation";
import { invalidateFarmData } from "@/lib/query-invalidation";
import { mapServerError, weightReferenceKind } from "@/lib/server-error-phrases";
import { toast } from "@/lib/toast";
import { usePermissions, type PermissionsState } from "@/lib/use-permissions";

function positiveId(raw: string | string[] | null | undefined): number | null {
  if (typeof raw !== "string" || !/^\d+$/.test(raw)) return null;
  const value = Number(raw);
  return Number.isSafeInteger(value) && value > 0 ? value : null;
}

function failure(t: TFn, err: unknown): string {
  return err instanceof ApiError
    ? mapServerError(t, err.detail, err.status, err.code, err)
    : t("common.somethingWentWrong");
}

interface GoatState {
  temperature: string;
  recheck: string;
  weight: string;
  famacha: string;
  bcs: string;
  age: string;
  nursing: string;
  latePregnant: boolean;
  signs: string[];
  findings: string[];
  note: string;
  /** Re-weighed after the server's question, and the weight is right. */
  weightConfirmed: boolean;
}

const BLANK: GoatState = {
  temperature: "",
  recheck: "",
  weight: "",
  famacha: "",
  bcs: "",
  age: "",
  nursing: "",
  latePregnant: false,
  signs: [],
  findings: [],
  note: "",
  weightConfirmed: false,
};

/** A number of the voided check as the form types it ("24.5", never "24.50"). */
function typed(value: string | number | null | undefined): string {
  return value == null || value === "" ? "" : String(Number(value));
}

/** Repair 5 (V7): each goat's row of the check that was voided, when no
 * corrected one is recorded yet. */
function voidedRows(batch: QuarantineBatchOut | undefined): Map<number, GoatState> {
  const check = batch?.voided_arrival;
  const rows = new Map<number, GoatState>();
  if (check == null) return rows;
  for (const row of check.checks ?? []) {
    rows.set(row.animal_id, {
      temperature: typed(row.temperature_c),
      recheck: typed(row.recheck_temperature_c),
      weight: typed(row.weight_kg),
      famacha: typed(row.famacha),
      bcs: typed(row.bcs),
      age: typed(row.age_months),
      nursing: typed(row.nursing_count),
      latePregnant: row.visibly_late_pregnant === true,
      signs: [...(row.hold_signs ?? [])],
      findings: (batch?.voided_findings ?? [])
        .filter((finding) => finding.animal_id === row.animal_id && FINDING_CODES.includes(finding.kind))
        .map((finding) => finding.kind),
      note: row.note ?? "",
      weightConfirmed: row.weight_confirmed === true,
    });
  }
  return rows;
}

function tagList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((tag): tag is string => typeof tag === "string") : [];
}

/** The server's question about a far-off weight (WEIGHT_CONFIRM_REQUIRED):
 *  the weight it was asked about, her reference and its kind. */
interface WeightQuestion {
  weight: number;
  reference: number;
  kind: string;
}

const DECIMAL = /^\d+(\.\d+)?$/;
const NOTE_MAX = 500;
const MAX_WEIGHT_KG = farmVocabulary.facts.maxWeightKg;
/** R2 (1): a reading of 40.0 °C or more is a fever. */
const FEVER_C = 40;

/** R2 (1), P2 (3): the re-take once cool is the heat-stress exception of a
 *  hot goat breathing fast with no other sign (repair 2); any other feverish
 *  goat's first reading stands, so she is offered no re-take. */
function mayRetake(state: GoatState): boolean {
  const raw = state.temperature.trim();
  return (
    DECIMAL.test(raw) &&
    Number(raw) >= FEVER_C &&
    state.signs.length === 1 &&
    state.signs[0] === "FAST_BREATHING"
  );
}

type FieldName = "temperature" | "recheck" | "weight" | "famacha" | "bcs" | "age" | "nursing";

/** The fields a reader cannot use: each one's problem ("invalid" for a value
 *  that is not a number, "weightMax" for a weight over the species' credible
 *  maximum). A blank optional field is no problem. */
function fieldProblems(state: GoatState): Partial<Record<FieldName, "invalid" | "weightMax">> {
  const problems: Partial<Record<FieldName, "invalid" | "weightMax">> = {};
  const decimal = (name: FieldName, value: string) => {
    const raw = value.trim();
    if (raw !== "" && !DECIMAL.test(raw)) problems[name] = "invalid";
  };
  decimal("temperature", state.temperature);
  // A re-take she may not have is neither shown nor sent: never a hidden hold.
  if (mayRetake(state)) decimal("recheck", state.recheck);
  decimal("weight", state.weight);
  decimal("bcs", state.bcs);
  decimal("age", state.age);
  if (state.famacha.trim() !== "" && !/^[1-5]$/.test(state.famacha.trim())) problems.famacha = "invalid";
  if (state.nursing.trim() !== "" && !/^\d$/.test(state.nursing.trim())) problems.nursing = "invalid";
  if (problems.weight === undefined && state.weight.trim() !== "" && Number(state.weight.trim()) > MAX_WEIGHT_KG) {
    problems.weight = "weightMax";
  }
  return problems;
}

/** Whether the server's question is about the weight typed now. */
function asksAbout(question: WeightQuestion | undefined, state: GoatState): question is WeightQuestion {
  return question !== undefined && DECIMAL.test(state.weight.trim()) && Number(state.weight.trim()) === question.weight;
}

/** The goat's row, or null when a required value is missing or not a number. */
function goatBody(
  animalId: number,
  state: GoatState,
  question: WeightQuestion | undefined,
  before: GoatState | undefined,
): GoatArrivalIn | null {
  if (Object.keys(fieldProblems(state)).length > 0) return null;
  const required = [state.temperature, state.weight, state.famacha, state.bcs];
  if (!required.every((value) => DECIMAL.test(value.trim()))) return null;
  if (!/^[1-5]$/.test(state.famacha.trim())) return null;
  const body: GoatArrivalIn = {
    animal_id: animalId,
    temperature_c: state.temperature.trim(),
    weight_kg: state.weight.trim(),
    famacha: Number(state.famacha.trim()),
    bcs: state.bcs.trim(),
    visibly_late_pregnant: state.latePregnant,
    hold_signs: state.signs as GoatArrivalIn["hold_signs"],
    findings: state.findings as GoatArrivalIn["findings"],
  };
  if (mayRetake(state) && state.recheck.trim() !== "") body.recheck_temperature_c = state.recheck.trim();
  if (state.age.trim() !== "") body.age_months = state.age.trim();
  if (state.nursing.trim() !== "") body.nursing_count = Number(state.nursing.trim());
  if (state.note.trim() !== "") body.note = state.note.trim();
  // A weight the voided check had already confirmed is not asked about again.
  const stillConfirmed = before?.weightConfirmed === true && before.weight === state.weight.trim();
  if (state.weightConfirmed && (asksAbout(question, state) || stillConfirmed)) body.weight_confirmed = true;
  return body;
}

function Field({
  id,
  label,
  value,
  onChange,
  problem,
  hint,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  /** The message under the field when its value cannot be used. */
  problem?: string | null;
  /** Who the field is for, under it. */
  hint?: string;
}) {
  const messageId = `${id}-invalid`;
  const hintId = `${id}-hint`;
  const describedBy = [hint ? hintId : null, problem ? messageId : null].filter(Boolean).join(" ");
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        inputMode="decimal"
        className="tabular-nums"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        aria-invalid={problem ? true : undefined}
        aria-describedby={describedBy || undefined}
        data-testid={id}
      />
      {hint ? (
        <p id={hintId} className="text-xs text-muted-foreground" data-testid={hintId}>
          {hint}
        </p>
      ) : null}
      {problem ? (
        <p id={messageId} className="text-xs text-destructive" data-testid={messageId}>
          {problem}
        </p>
      ) : null}
    </div>
  );
}

/** A batch question answered Yes or No by the recorder (never a default). */
function YesNo({
  id,
  label,
  value,
  onChange,
}: {
  id: string;
  label: string;
  value: boolean | null;
  onChange: (value: boolean) => void;
}) {
  const t = useT();
  return (
    <fieldset className="space-y-2" data-testid={id}>
      <legend className="text-sm">{label}</legend>
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          size="sm"
          variant={value === true ? "default" : "outline"}
          aria-pressed={value === true}
          onClick={() => onChange(true)}
          data-testid={`${id}-yes`}
        >
          {t("common.yes")}
        </Button>
        <Button
          type="button"
          size="sm"
          variant={value === false ? "default" : "outline"}
          aria-pressed={value === false}
          onClick={() => onChange(false)}
          data-testid={`${id}-no`}
        >
          {t("common.no")}
        </Button>
      </div>
    </fieldset>
  );
}

function CodeBoxes({
  idPrefix,
  legend,
  codes,
  keys,
  value,
  onChange,
}: {
  idPrefix: string;
  legend: string;
  codes: readonly string[];
  keys: Parameters<typeof codeLabel>[1];
  value: string[];
  onChange: (next: string[]) => void;
}) {
  const t = useT();
  return (
    <fieldset className="space-y-1 sm:col-span-3">
      <legend className="text-sm font-medium">{legend}</legend>
      <div className="flex flex-wrap gap-3">
        {codes.map((code) => (
          <label key={code} className="flex items-center gap-2 text-sm">
            <Checkbox
              checked={value.includes(code)}
              onCheckedChange={(checked) =>
                onChange(checked === true ? [...value, code] : value.filter((item) => item !== code))
              }
              data-testid={`${idPrefix}-${code}`}
            />
            {codeLabel(t, keys, code)}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function ArrivalContent({ perms }: { perms: PermissionsState }) {
  const t = useT();
  const params = useParams<{ batchId: string }>();
  const searchParams = useSearchParams();
  const router = useRouter();
  const queryClient = useQueryClient();
  const batchId = positiveId(params.batchId);
  const taskId = positiveId(searchParams.get("task_id"));
  const returnTo = permittedAppPath(searchParams.get("returnTo"), perms.can);
  const backLabel = useBackLinkLabel(returnTo);
  const query = useQuarantineBatchApiQuarantineBatchesBatchIdGet(batchId ?? 0, {
    query: { enabled: batchId !== null, retry: false },
  });
  const batch = query.data?.status === 200 ? query.data.data : undefined;
  const save = useArrivalInspectionApiQuarantineBatchesBatchIdArrivalInspectionPost();
  const [goats, setGoats] = useState<Record<number, GoatState>>({});
  const [typedFootbath, setFootbath] = useState<boolean | null>(null);
  const [typedSexesApart, setSexesApart] = useState<boolean | null>(null);
  const [questions, setQuestions] = useState<Record<number, WeightQuestion>>({});
  const [typedOn, setInspectedOn] = useState<string | null>(null);
  const [typedNote, setNote] = useState<string | null>(null);
  // Goats that left since the day of the check: entered only when ticked.
  const [entered, setEntered] = useState<number[]>([]);
  const [change, setChange] = useState<ListChange | null>(null);
  const [error, setError] = useState<string | null>(null);
  const before = useMemo(() => voidedRows(batch), [batch]);

  const header = (
    <>
      {returnTo !== null && backLabel !== null ? <BackLink href={returnTo} label={backLabel} /> : null}
      <PageHeader title={t("quarantine.arrival.title")} description={t("quarantine.arrival.description")} />
    </>
  );
  if (batchId === null || query.isError || (query.data !== undefined && query.data.status !== 200)) {
    return (
      <div className="space-y-6">
        {header}
        <ErrorState
          title={t("common.somethingWentWrong")}
          description={
            query.error instanceof ApiError && query.error.status !== 404
              ? mapServerError(t, query.error.detail, query.error.status, query.error.code, query.error)
              : t("quarantine.arrival.notFound")
          }
          onRetry={batchId === null ? undefined : () => void query.refetch()}
        />
      </div>
    );
  }
  if (batch === undefined) {
    return (
      <div className="space-y-6" role="status" aria-live="polite">
        {header}
        <PageSkeleton cards={2} />
      </div>
    );
  }
  const recorded = (batch.inspections ?? []).some((inspection) => inspection.kind === "ARRIVAL");
  const voided = recorded ? null : (batch.voided_arrival ?? null);
  const inspectedOn = typedOn ?? voided?.inspected_on ?? "";
  const note = typedNote ?? voided?.note ?? "";
  const footbath = typedFootbath ?? voided?.footbath_done ?? null;
  const sexesApart = typedSexesApart ?? voided?.sexes_apart ?? null;
  const day = inspectedOn || farmToday();
  const inWard = (batch.goats ?? []).filter(
    (goat) => goat.status === "ACTIVE" && goat.current_bucket === "QUARANTINE",
  );
  // She was in the shed on the day of the check and left since.
  const leftSince = (batch.goats ?? []).filter(
    (goat) => !inWard.includes(goat) && goat.left_on != null && goat.left_on >= day,
  );
  const listed: QuarantineGoatOut[] = [
    ...inWard,
    ...leftSince.filter((goat) => entered.includes(goat.animal_id)),
  ];
  const stateOf = (animalId: number) => goats[animalId] ?? before.get(animalId) ?? BLANK;
  const set = (animalId: number, patch: Partial<GoatState>) =>
    setGoats((current) => ({
      ...current,
      [animalId]: { ...(current[animalId] ?? before.get(animalId) ?? BLANK), ...patch },
    }));
  const bodies = listed.map((goat) =>
    goatBody(
      goat.animal_id,
      stateOf(goat.animal_id),
      questions[goat.animal_id],
      before.get(goat.animal_id),
    ),
  );
  const answered = footbath !== null && sexesApart !== null;
  const ready = inWard.length > 0 && answered && bodies.every((body) => body !== null);
  const problemText = (problem: "invalid" | "weightMax" | undefined) =>
    problem === "weightMax"
      ? t("animals.validation.weightMax", { max: MAX_WEIGHT_KG })
      : problem === "invalid"
        ? t("quarantine.arrival.fieldInvalid")
        : null;

  async function submit() {
    if (batchId === null || !ready || footbath === null || sexesApart === null) return;
    setError(null);
    setChange(null);
    try {
      const response = await save.mutateAsync({
        batchId,
        data: {
          ...(taskId !== null ? { task_id: taskId } : {}),
          ...(inspectedOn ? { inspected_on: inspectedOn } : {}),
          footbath_done: footbath,
          sexes_apart: sexesApart,
          ...(note.trim() ? { note: note.trim() } : {}),
          goats: bodies.filter((body): body is GoatArrivalIn => body !== null),
        },
      });
      if (response.status !== 200) return;
      toast.success(t("quarantine.arrival.saved"));
      invalidateFarmData(queryClient);
      router.push(returnTo ?? `/health/quarantine/${batchId}`);
    } catch (err) {
      // R4-MF1: the server asks for her weight to be confirmed; the question
      // shows on her row with the 're-weighed' tick.
      if (err instanceof ApiError && err.reason === "WEIGHT_CONFIRM_REQUIRED") {
        const params = err.params ?? {};
        const goat = listed.find((item) => item.tag === params.tag);
        const weight = params.weight;
        const reference = params.reference;
        if (goat !== undefined && typeof weight === "number" && typeof reference === "number") {
          setQuestions((current) => ({
            ...current,
            [goat.animal_id]: { weight, reference, kind: typeof params.reference_kind === "string" ? params.reference_kind : "" },
          }));
          set(goat.animal_id, { weightConfirmed: false });
        }
      }
      if (err instanceof ApiError && err.reason === "QUARANTINE_LIST_CHANGED") {
        // F8, S7: read the shed again; every typed row stays.
        setChange({ left: tagList(err.params?.left), joined: tagList(err.params?.joined) });
        await query.refetch();
      }
      const message = failure(t, err);
      setError(message);
      toast.error(message);
    }
  }

  return (
    <div className="space-y-6" data-testid="quarantine-arrival-page">
      {header}
      <NeedsConnection />
      <p className="rounded bg-info-tint px-3 py-2 text-sm text-info-tint-foreground" data-testid="quarantine-arrival-one-batch">
        {t("quarantine.arrival.oneBatch")}
      </p>
      {recorded ? (
        <p className="text-sm text-muted-foreground" data-testid="quarantine-arrival-done">
          {t("quarantine.arrival.recorded")}
        </p>
      ) : inWard.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t("quarantine.arrival.noGoats")}</p>
      ) : perms.can("health.manage") ? (
        <>
          {voided !== null ? (
            <p className="rounded-md border p-3 text-sm" data-testid="arrival-from-voided">
              {t("quarantine.arrival.fromVoided", { date: formatDate(voided.inspected_on) })}
            </p>
          ) : null}
          {change !== null && change.left.length + change.joined.length > 0 ? (
            <ListChangeNotice change={change} />
          ) : null}
          {leftSince.length > 0 ? (
            <fieldset className="space-y-2 rounded-md border p-3" data-testid="arrival-left-since">
              <legend className="px-1 text-sm font-medium">{t("quarantine.arrival.leftSince")}</legend>
              <p className="text-sm text-muted-foreground">{t("quarantine.arrival.leftSinceHint")}</p>
              <div className="flex flex-wrap gap-3">
                {leftSince.map((goat) => (
                  <label key={goat.animal_id} className="flex items-center gap-2 text-sm">
                    <Checkbox
                      checked={entered.includes(goat.animal_id)}
                      onCheckedChange={(checked) =>
                        setEntered((current) =>
                          checked === true
                            ? [...current, goat.animal_id]
                            : current.filter((item) => item !== goat.animal_id),
                        )
                      }
                      data-testid={`arrival-enter-left-${goat.animal_id}`}
                    />
                    {goat.tag}
                  </label>
                ))}
              </div>
            </fieldset>
          ) : null}
          <ul className="space-y-3">
            {listed.map((goat) => {
              const state = stateOf(goat.animal_id);
              const id = (name: string) => `arrival-${goat.animal_id}-${name}`;
              const problems = fieldProblems(state);
              const question = questions[goat.animal_id];
              const asked = asksAbout(question, state);
              return (
                <li key={goat.animal_id}>
                  <Card data-testid={`arrival-goat-${goat.animal_id}`}>
                    <CardHeader>
                      <CardTitle className="flex items-center gap-2 text-base">
                        <ClipboardCheck className="size-4 text-primary" aria-hidden="true" />
                        {goat.tag}
                      </CardTitle>
                    </CardHeader>
                    <CardContent className="grid gap-3 sm:grid-cols-3">
                      <Field id={id("temperature")} label={t("quarantine.arrival.temperature")} value={state.temperature} onChange={(temperature) => set(goat.animal_id, { temperature })} problem={problemText(problems.temperature)} />
                      {mayRetake(state) ? (
                        <Field id={id("recheck")} label={t("quarantine.arrival.recheck")} value={state.recheck} onChange={(recheck) => set(goat.animal_id, { recheck })} problem={problemText(problems.recheck)} hint={t("quarantine.arrival.recheckHint")} />
                      ) : null}
                      <div className="space-y-2">
                        <Field id={id("weight")} label={t("quarantine.arrival.weight")} value={state.weight} onChange={(weight) => set(goat.animal_id, { weight, weightConfirmed: false })} problem={problemText(problems.weight)} />
                        {asked ? (
                          <div className="space-y-1 rounded bg-warning-tint px-2 py-1 text-xs text-warning-tint-foreground" data-testid={id("weight-question")}>
                            <p>
                              {t("quarantine.arrival.weightReference", {
                                tag: goat.tag,
                                weight: formatNumber(question.weight, { maximumFractionDigits: 2 }),
                                reference: formatNumber(question.reference, { maximumFractionDigits: 2 }),
                                kind: weightReferenceKind(t, question.kind) ?? "—",
                              })}
                            </p>
                            <label className="flex items-center gap-2">
                              <Checkbox
                                checked={state.weightConfirmed}
                                onCheckedChange={(checked) => set(goat.animal_id, { weightConfirmed: checked === true })}
                                data-testid={id("weight-confirm")}
                              />
                              {t("quarantine.arrival.weightConfirm")}
                            </label>
                          </div>
                        ) : null}
                      </div>
                      <Field id={id("famacha")} label={t("quarantine.arrival.famacha")} value={state.famacha} onChange={(famacha) => set(goat.animal_id, { famacha })} problem={problemText(problems.famacha)} hint={t("quarantine.arrival.famachaHint")} />
                      <Field id={id("bcs")} label={t("quarantine.arrival.bcs")} value={state.bcs} onChange={(bcs) => set(goat.animal_id, { bcs })} problem={problemText(problems.bcs)} />
                      <Field id={id("age")} label={t("quarantine.arrival.age")} value={state.age} onChange={(age) => set(goat.animal_id, { age })} problem={problemText(problems.age)} />
                      <Field id={id("nursing")} label={t("quarantine.arrival.nursing")} value={state.nursing} onChange={(nursing) => set(goat.animal_id, { nursing })} problem={problemText(problems.nursing)} />
                      <label className="flex items-center gap-2 text-sm">
                        <Checkbox checked={state.latePregnant} onCheckedChange={(checked) => set(goat.animal_id, { latePregnant: checked === true })} data-testid={id("late-pregnant")} />
                        {t("quarantine.arrival.latePregnant")}
                      </label>
                      <CodeBoxes idPrefix={id("sign")} legend={t("quarantine.arrival.signs")} codes={SIGN_CODES} keys={SIGN_KEYS} value={state.signs} onChange={(signs) => set(goat.animal_id, { signs })} />
                      <CodeBoxes idPrefix={id("finding")} legend={t("quarantine.arrival.findings")} codes={FINDING_CODES} keys={FINDING_KEYS} value={state.findings} onChange={(findings) => set(goat.animal_id, { findings })} />
                      <div className="space-y-1 sm:col-span-3">
                        <Label htmlFor={id("note")}>{t("common.note")}</Label>
                        <Input id={id("note")} value={state.note} maxLength={NOTE_MAX} onChange={(event) => set(goat.animal_id, { note: event.target.value })} data-testid={id("note")} />
                      </div>
                    </CardContent>
                  </Card>
                </li>
              );
            })}
          </ul>
          <Card>
            <CardContent className="space-y-3 pt-6">
              <YesNo id="arrival-footbath" label={t("quarantine.arrival.footbath")} value={footbath} onChange={setFootbath} />
              {footbath === false ? (
                <p className="text-xs text-muted-foreground" data-testid="arrival-footbath-duty">
                  {t("quarantine.arrival.footbathDuty")}
                </p>
              ) : null}
              <YesNo id="arrival-sexes-apart" label={t("quarantine.arrival.sexesApart")} value={sexesApart} onChange={setSexesApart} />
              {sexesApart === false ? (
                <p className="text-xs text-muted-foreground" data-testid="arrival-sexes-duty">
                  {t("quarantine.arrival.sexesApartDuty")}
                </p>
              ) : null}
              {!answered ? (
                <p className="text-xs text-muted-foreground" data-testid="arrival-answer-yes-no">
                  {t("quarantine.arrival.answerYesNo")}
                </p>
              ) : null}
              <div className="max-w-xs space-y-1">
                <Label htmlFor="arrival-on">{t("quarantine.arrival.inspectedOn")}</Label>
                <Input id="arrival-on" type="date" value={inspectedOn} onChange={(event) => setInspectedOn(event.target.value)} data-testid="arrival-on" />
              </div>
              <div className="space-y-1">
                <Label htmlFor="arrival-note">{t("quarantine.arrival.batchNote")}</Label>
                <Textarea id="arrival-note" value={note} maxLength={NOTE_MAX} onChange={(event) => setNote(event.target.value)} data-testid="arrival-note" />
              </div>
              {!ready ? <p className="text-xs text-muted-foreground">{t("quarantine.arrival.required")}</p> : null}
              {error ? (
                <p className="text-sm text-destructive" role="alert" data-testid="arrival-error">
                  {error}
                </p>
              ) : null}
              <Button type="button" disabled={!ready || save.isPending} onClick={() => void submit()} data-testid="arrival-save">
                {t("quarantine.arrival.save")}
              </Button>
            </CardContent>
          </Card>
        </>
      ) : null}
    </div>
  );
}

function ArrivalFallback() {
  const t = useT();
  return (
    <div className="space-y-6" role="status" aria-live="polite">
      <PageHeader title={t("quarantine.arrival.title")} description={t("quarantine.arrival.description")} />
      <PageSkeleton cards={2} />
    </div>
  );
}

export default function QuarantineArrivalPage() {
  const perms = usePermissions();
  const t = useT();
  return (
    <Suspense fallback={<ArrivalFallback />}>
      <PermissionGate perms={perms} perm="health.view" label={t("quarantine.arrival.title")} description={t("quarantine.arrival.description")} cards={2}>
        <ArrivalContent perms={perms} />
      </PermissionGate>
    </Suspense>
  );
}
