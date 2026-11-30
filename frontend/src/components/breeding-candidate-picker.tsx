"use client";

import { breedingCandidatesApiBreedingCandidatesGet } from "@/api/generated/endpoints";
import type {
  BreedingCandidateOut,
  BreedingCandidatesApiBreedingCandidatesGetKind,
} from "@/api/generated/models";
import {
  RemotePicker,
  type RemotePickerLoadArgs,
  type RemotePickerOption,
  type RemotePickerPage,
} from "@/components/remote-picker";
import { farmVocabulary } from "@/lib/farm-vocabulary";
import { formatDate } from "@/lib/format";
import { useLanguage } from "@/lib/i18n";

/** A picked candidate. `departedOn` is set only for a buck listed for a
 *  backdated service who has since left the herd (sold, culled or died):
 *  only services dated before that day can be recorded for him. A doe picked
 *  for a pregnancy from an off-farm or unrecorded service (breeding-01,
 *  kind "pregnancy_record") carries her purchase date and pen. */
export type BreedingCandidateOption = RemotePickerOption & {
  departedOn?: string;
  purchaseDate?: string | null;
  currentBucket?: string | null;
};

/** The departure date a picked option carries, or null for an animal still in
 *  the herd. The option travels through RemotePicker as a plain
 *  RemotePickerOption, so the field is read back by shape. */
export function departedOnOf(option: RemotePickerOption | null | undefined): string | null {
  if (!option || !("departedOn" in option)) return null;
  return typeof option.departedOn === "string" ? option.departedOn : null;
}

/** The purchase date and pen a pregnancy-record option carries (breeding-01),
 *  read back by shape like departedOnOf; nulls when the option has none. */
export function pregnancyFactsOf(option: RemotePickerOption | null | undefined): {
  purchaseDate: string | null;
  currentBucket: string | null;
} {
  const purchaseDate =
    option && "purchaseDate" in option && typeof option.purchaseDate === "string"
      ? option.purchaseDate
      : null;
  const currentBucket =
    option && "currentBucket" in option && typeof option.currentBucket === "string"
      ? option.currentBucket
      : null;
  return { purchaseDate, currentBucket };
}

interface BreedingCandidatePickerProps {
  id: string;
  kind: BreedingCandidatesApiBreedingCandidatesGetKind;
  /** The service date the candidates are judged on (GET ?as_of). Omitted:
   *  the farm's today. Age and weight are checked on it, and for a buck his
   *  herd status too, so a buck sold or dead since can be picked for an
   *  earlier service. */
  asOf?: string;
  value: string;
  onValueChange: (value: string) => void;
  /** Lifted so the chosen label survives this component unmounting — the
   *  enclosing dialog keeps the form value but destroys picker state. */
  onOptionChange?: (option: RemotePickerOption) => void;
  selectedOption?: RemotePickerOption | null;
  placeholder: string;
  dialogTitle: string;
  disabled?: boolean;
  "aria-invalid"?: boolean;
  "aria-describedby"?: string;
}

function candidateOption(
  candidate: BreedingCandidateOut,
  kind: BreedingCandidatesApiBreedingCandidatesGetKind,
  cullSuffix: string,
  departedSuffix: (date: string) => string,
): BreedingCandidateOption {
  const name = candidate.name ? ` · ${candidate.name}` : "";
  const age = candidate.age_months !== null ? ` — ${candidate.age_months} mo` : "";
  const weight =
    kind === "doe" && candidate.latest_weight_kg !== null
      ? `${age ? ", " : " — "}${candidate.latest_weight_kg.toFixed(1)} kg`
      : "";
  // Cull-flagged does are servable by the owner only — the flag must be visible at pick
  // time so a non-owner manager skips her instead of filling the form into a guaranteed
  // 409. The suffix resolves through the i18n catalog so the "owner only" warning is
  // not English-only for Telugu managers.
  const cull = kind === "doe" && candidate.cull_candidate ? cullSuffix : "";
  // A buck listed for a backdated service who has left the herd since: the
  // label says so (it stays on the closed trigger too), and the option keeps
  // the date so the form can drop him if the service date moves past it.
  if (kind === "pregnancy_record") {
    // breeding-01: the dialog needs her purchase date (who may record it)
    // and her pen (a doe in quarantine stays there until her batch's release).
    return {
      value: String(candidate.id),
      label: `${candidate.tag_number}${name}${age}`,
      purchaseDate: candidate.purchase_date ?? null,
      currentBucket: candidate.current_bucket ?? null,
    };
  }
  const departedOn = candidate.departed_on ?? null;
  if (departedOn) {
    return {
      value: String(candidate.id),
      label: `${candidate.tag_number}${name}${age}${weight}${cull}${departedSuffix(departedOn)}`,
      departedOn,
    };
  }
  return {
    value: String(candidate.id),
    label: `${candidate.tag_number}${name}${age}${weight}${cull}`,
  };
}

/** Least-privilege selector backed by breeding.manage-scoped candidates. */
export function BreedingCandidatePicker({
  id,
  kind,
  asOf,
  value,
  onValueChange,
  onOptionChange,
  selectedOption,
  placeholder,
  dialogTitle,
  disabled,
  "aria-invalid": ariaInvalid,
  "aria-describedby": ariaDescribedBy,
}: BreedingCandidatePickerProps) {
  // One language for the catalog text and the date inside it.
  const { t, language } = useLanguage();
  // Species nouns keep the goat vocabulary in one place.
  const vocabulary = farmVocabulary;
  const kindNoun =
    kind === "buck" ? `${vocabulary.maleAdult}s` : vocabulary.femaleAdultPlural;
  async function loadPage({
    query,
    offset,
    limit,
    signal,
  }: RemotePickerLoadArgs): Promise<RemotePickerPage> {
    const response = await breedingCandidatesApiBreedingCandidatesGet(
      { kind, q: query || undefined, limit, offset, ...(asOf ? { as_of: asOf } : {}) },
      { signal },
    );
    if (response.status !== 200) throw new Error("Could not load breeding candidates.");
    return {
      options: response.data.candidates.map((candidate) =>
        candidateOption(candidate, kind, t("picker.candidates.cullSuffix"), (date) =>
          t("picker.candidates.departedSuffix", { date: formatDate(date, language) }),
        ),
      ),
      total: response.data.total,
      nextOffset: offset + response.data.candidates.length,
    };
  }

  return (
    <RemotePicker
      id={id}
      value={value}
      onValueChange={onValueChange}
      onOptionChange={onOptionChange}
      selectedOption={selectedOption}
      placeholder={placeholder}
      dialogTitle={dialogTitle}
      dialogDescription={t("picker.candidates.description")}
      searchLabel={t("picker.candidates.searchLabel")}
      searchPlaceholder={t("picker.candidates.searchPlaceholder")}
      searchMaxLength={60}
      emptyMessage={t("picker.candidates.emptyMessage", { kind: kindNoun })}
      noEligibleYetMessage={t("picker.candidates.noEligibleYet")}
      sourcePath="/api/breeding/candidates"
      // Each service date is its own candidate set.
      cacheKey={asOf ? ["breeding-candidate-picker", kind, asOf] : ["breeding-candidate-picker", kind]}
      loadPage={loadPage}
      disabled={disabled}
      aria-invalid={ariaInvalid}
      aria-describedby={ariaDescribedBy}
    />
  );
}
