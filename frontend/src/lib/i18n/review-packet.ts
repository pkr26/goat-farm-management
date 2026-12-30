/**
 * The Telugu native-review packet (te-fu-01).
 *
 * No native Telugu speaker wrote this catalog. frontend-01 asked for a native
 * Telangana Telugu speaker to review every generated duty title, but a
 * sign-off list of the keys each cluster changed never shows the reviewer the
 * strings nobody touched (the birthing kit's scissors, buck rotation, the
 * ectoparasite round). This module gathers every string a worker acts on in a
 * duty, a herd round, a refusal or the kidding history, with its English
 * source and the suspects flagged, and renders
 * docs/i18n/telugu-review-packet.md for frontend-03's native-speaker session
 * (UI decision 8).
 *
 * The committed packet is generated: scripts/build-telugu-review-packet.mjs
 * writes it, and review-packet.test.ts fails when it differs from a fresh
 * build, so a new or changed key cannot skip the review. A later cluster whose
 * new strings fall outside the sections below appends them to
 * NATIVE_REVIEW_EXTRA_KEYS, and flags what the reviewer must look at in
 * NATIVE_REVIEW_FLAGS.
 */

import { enumCodes, enumLabel, teluguEnumLabel, type EnumKind } from "@/lib/enum-labels";
import { interpolate } from "@/lib/i18n";

import en, { type MessageKey } from "./en";
import te from "./te";
import { TE_CORE_TERMS, TE_PEN } from "./te-glossary";

const EN = en as Readonly<Record<MessageKey, string>>;
const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const CATALOG_KEYS = Object.keys(en) as MessageKey[];

/** The packet's path from the repository root. */
export const REVIEW_PACKET_PATH = "docs/i18n/telugu-review-packet.md";

// ---- quarantine-v2 round B, repair 7: the key lists ----
/** quarantine-v2 round B, repair 7: its new strings outside the duty titles
 *  (the extra keys list them before te-fu-03's block). */
export const QV2B_R7_EXTRA_KEYS: readonly MessageKey[] = [
  "quarantine.leftOutList.title",
  "quarantine.leftOutList.row",
  "quarantine.leftOutList.askedOn",
  "quarantine.leftOutList.skin",
  "quarantine.leftOutList.mange",
  "quarantine.leftOutList.tickFever",
  "quarantine.takeBack.open",
  "quarantine.takeBack.title",
  "quarantine.takeBack.why",
  "quarantine.takeBack.day",
  "quarantine.takeBack.hint",
  "quarantine.takeBack.reason",
  "quarantine.takeBack.save",
  "quarantine.takeBack.saved",
  "quarantine.leaveOut.formNote",
];

/** quarantine-v2 round B, repair 7: every new string, flagged together. */
export const QV2B_R7_NEW_KEYS: readonly MessageKey[] = [
  ...QV2B_R7_EXTRA_KEYS,
  "taskGen.quarantine_skin_retreat",
  "taskGen.quarantine_some_skin_retreat",
  "taskGen.quarantine_one_skin_retreat",
  "taskGen.quarantine_tick_drug",
  "taskGen.quarantine_recorded",
];

export const NEW_QV2B_R7 =
  "New in quarantine-v2 round B's seventh repair (the shed's skin treatment asked again when a tick " +
  "recheck finds the ticks alive, a treatment duty whose goats are all recorded, and the goats left " +
  "out of a treatment on the batch page); no native speaker has read it.";
const QV2B_R7_WORDS =
  "Check 'గోమార్లు చావలేదు' (the ticks did not die) with 'ఈసారి' (this time, the other drug) stops a " +
  "worker from using the first drug again, that 'ముందు 5 నుంచి 10 మేకలను ముంచండి' reads as today and 'మర్నాడు' " +
  "as tomorrow, and that 'మళ్లీ చేర్చండి' means to put the goat back into the treatment.";
// ---- end of repair 7 ----

// ---- quarantine-v2 round B, repair 6: the key lists ----
/** quarantine-v2 round B, repair 6: its new strings outside the duty titles
 *  and the refusals (the extra keys list them before te-fu-03's block). */
export const QV2B_R6_EXTRA_KEYS: readonly MessageKey[] = [
  "quarantine.leaveOut.repeatHint",
  "quarantine.leaveOut.before",
  "health.review.leftOutBefore",
  "health.deferral.quarantineDrenchOverdue",
  "labTest.page.chooseConfirmation",
];

/** quarantine-v2 round B, repair 6: its new refusal, saying what to do. */
export const QV2B_R6_REFUSAL_KEYS: readonly MessageKey[] = [
  "serverErrors.treatmentRecordRequiredLeftOutBefore",
];

/** quarantine-v2 round B, repair 6: every new string, flagged together. */
export const QV2B_R6_NEW_KEYS: readonly MessageKey[] = [
  ...QV2B_R6_EXTRA_KEYS,
  ...QV2B_R6_REFUSAL_KEYS,
  "taskGen.quarantine_leave_out",
  "taskGen.quarantine_ask_first",
];

/** quarantine-v2 round B, repair 6: the strings it changed, each flagged with
 *  a watch on its new words. */
export const QV2B_R6_CHANGED_KEYS: readonly MessageKey[] = [
  "quarantine.leaveOut.againOn",
  "quarantine.leaveOut.neverHint",
];

export const NEW_QV2B_R6 =
  "New in quarantine-v2 round B's sixth repair (a goat left out of the shed's first skin treatment " +
  "is asked about again at its repeat, a drench whose day has passed still holds her vaccines, and " +
  "the second blood test of a swollen testicle); no native speaker has read it.";
export const CHANGED_QV2B_R6 =
  "Changed in quarantine-v2 round B's sixth repair; no native speaker has read it.";
const QV2B_R6_WORDS =
  "Check 'వదిలేయండి' and 'వదిలేశారు' (leave a goat out, was left out) read as this one treatment, never " +
  "as letting the goat go, and that 'వేయొచ్చు అంటేనే' (only if she may have it now) stops a worker who " +
  "would treat every goat.";
// ---- end of repair 6 ----

// ---- quarantine-v2 round B, repair 5: the key lists ----
/** quarantine-v2 round B, repair 5: its new strings outside the duty titles
 *  and the refusals (the extra keys list them before te-fu-03's block). */
export const QV2B_R5_EXTRA_KEYS: readonly MessageKey[] = [
  "quarantine.askReason.NOT_SURE",
  "quarantine.askReason.MISSED",
  "quarantine.askReason.UNREADABLE",
  "quarantine.askReason.VOIDED",
  "quarantine.askReason.ELISA_POSITIVE",
  "quarantine.askReason.ELISA_POSITIVE_PCR_NEGATIVE",
  "quarantine.askReason.POOL_POSITIVE",
  "quarantine.askReason.POOL_UNREADABLE",
  "quarantine.askReason.POOL_VOIDED",
  "quarantine.askReason.SUSPECT_SIX_MONTHS",
  "quarantine.askReason.COHORT_RETEST",
  "quarantine.askReason.KEPT_FOR_BREEDING",
  "quarantine.askReason.BEFORE_BREEDING",
  "quarantine.askReason.AFTER_KIDDING",
  "quarantine.askReason.AFTER_A_MATING",
  "tasks.results",
  "tasks.skip.skinTreatmentHint",
  "tasks.recordTreatmentHintSkinRepeat",
  "tasks.recordOpensOn",
  "tasks.openGoat",
  "tasks.openGoatHint",
  "tasks.recordPregnancy",
  "tasks.recordPregnancyHint",
  "common.needsConnection",
  "quarantine.list.left",
  "quarantine.list.joined",
  "quarantine.list.typedKept",
  "labTest.page.waitingTitle",
  "labTest.page.waitingDescription",
  "labTest.page.waitingNone",
  "labTest.page.waitingNoneHint",
  "labTest.page.waitingCount",
  "labTest.page.quarantineBatches",
  "labTest.page.savedWaiting",
  "labTest.page.leftSince",
  "labTest.page.lateTitle",
  "labTest.page.lateHint",
  "labTest.page.lateBy",
  "labTest.page.lateOpen",
  "labTest.page.lateUntil",
  "labTest.page.firstDay",
  "labTest.page.visitOn",
  "labTest.page.beforeDrench",
  "labTest.page.beforeDrenchHint",
  "labTest.page.gestationQuestion",
  "labTest.page.gestationRight",
  "labTest.page.gestationUnconfirmed",
  "labTest.page.eyelid",
  "labTest.page.eyelidInvalid",
  "labTest.page.bodyScore",
  "labTest.page.bodyScoreInvalid",
  "labTest.page.johnesPool",
  "labTest.page.johnesPoolHint",
  "labTest.page.johnesPoolTwo",
  "labTest.page.inJohnesPool",
  "quarantine.finding.LATE_PREGNANT",
  "quarantine.batch.lookStands",
  "quarantine.batch.clearLook",
  "quarantine.batch.clearLookHint",
  "quarantine.batch.leftOn",
  "quarantine.batch.johnesSuspect",
  "quarantine.batch.pregnantDay",
  "quarantine.batch.pregnant",
  "quarantine.batch.howFarOn",
  "quarantine.batch.estimateWrong",
  "quarantine.batch.visitScores",
  "quarantine.batch.enterResult",
  "quarantine.batch.pooledSamples",
  "quarantine.batch.recordCorrected",
  "quarantine.batch.voidArrivalHint",
  "quarantine.inspection.voidVisitHint",
  "quarantine.leaveOut.open",
  "quarantine.leaveOut.title",
  "quarantine.leaveOut.goats",
  "quarantine.leaveOut.reason",
  "quarantine.leaveOut.againOn",
  "quarantine.leaveOut.againHint",
  "quarantine.leaveOut.neverHint",
  "quarantine.leaveOut.save",
  "quarantine.leaveOut.saved",
  "quarantine.leaveOut.out",
  "quarantine.leaveOut.putOff",
  "quarantine.estimate.stageTitle",
  "quarantine.estimate.stageHint",
  "quarantine.estimate.wrongTitle",
  "quarantine.estimate.wrongHint",
  "quarantine.estimate.days",
  "quarantine.estimate.recordSays",
  "quarantine.estimate.seenOn",
  "quarantine.estimate.reason",
  "quarantine.estimate.save",
  "quarantine.estimate.saved",
  "quarantine.arrival.fromVoided",
  "quarantine.arrival.leftSince",
  "quarantine.arrival.leftSinceHint",
  "quarantine.arrival.footbathDuty",
  "quarantine.arrival.sexesApartDuty",
  "health.review.notListedFirstDrenchRecent",
  "health.review.notListedBakridHold",
  "health.review.treatedToday",
  "health.form.earlyRepeatTitle",
  "health.form.earlyRepeatRow",
  "quarantine.void.askAgain",
  "quarantine.void.askAgainHint",
  "quarantine.void.asks",
  "quarantine.void.ask",
  "quarantine.void.askNamed",
  "breeding.pregnancy.confirmedByLabel",
  "breeding.pregnancy.confirmedBy.SELLER_WORD",
  "breeding.pregnancy.confirmedBy.VET",
  "breeding.pregnancy.confirmedBy.SCAN",
  "breeding.pregnancy.confirmedByHint",
  "breeding.pregnancy.validation.confirmedBy",
  "breeding.form.alreadyHappened",
  "breeding.form.alreadyHappenedHint",
  "quarantine.bar.BRUCELLOSIS_PENDING",
  "quarantine.bar.GROUP_BRUCELLOSIS",
  "quarantine.bar.JOHNES_PENDING",
  "quarantine.arrival.batchNote",
  "quarantine.batch.arrivalNote",
  "quarantine.batch.clearedOnDay",
  "animals.create.forBreeding",
  "animals.create.forBreedingHint",
  "purchases.detail.quarantinePage",
  "animalDetail.johnesSuspect",
];

/** quarantine-v2 round B, repair 5: its new refusals, each saying what to do
 *  instead. */
export const QV2B_R5_REFUSAL_KEYS: readonly MessageKey[] = [
  "serverErrors.cullRefused",
  "serverErrors.cullRefused.BRUCELLOSIS_PENDING",
  "serverErrors.cullRefused.GROUP_BRUCELLOSIS",
  "serverErrors.cullRefused.JOHNES_PENDING",
  "serverErrors.cullRefused.PREGNANT",
  "serverErrors.cullRefused.KID_UNDER_3_MONTHS",
  "serverErrors.cullRefused.OWN_AGE_UNDER_3_MONTHS",
  "serverErrors.cullRefused.AGE_UNKNOWN",
  "serverErrors.cullRefused.POSSIBLY_PREGNANT",
  "serverErrors.recentTreatment",
  "serverErrors.sampleListChanged",
  "serverErrors.poolBeforeDrenchRequired",
  "serverErrors.quarantineListChanged",
  "serverErrors.skipNever.TEST",
  "serverErrors.skipNever.CLEARANCE",
  "serverErrors.skipNever.REPORT",
  "serverErrors.skipOwnerOnly",
  "serverErrors.cullNotPriced",
];

/** quarantine-v2 round B, repair 5: every new string, flagged together. */
export const QV2B_R5_NEW_KEYS: readonly MessageKey[] = [
  ...QV2B_R5_EXTRA_KEYS,
  ...QV2B_R5_REFUSAL_KEYS,
  "taskGen.quarantine_footbath",
  "taskGen.quarantine_some_skin_treatment",
  "taskGen.quarantine_some_skin_repeat",
  "taskGen.quarantine_one_skin_treatment",
  "taskGen.quarantine_one_skin_repeat",
  "taskGen.quarantine_tick_fever_treatment_anaplasma",
  "taskGen.quarantine_dung_counts_moved",
  "taskGen.quarantine_rescan_missed",
  "taskGen.quarantine_resample_first_dung",
  "taskGen.quarantine_kid_scours_vet",
  "taskGen.quarantine_kid_scours_vet_pen",
  "taskGen.quarantine_kid_scours_vet_age_unknown",
  "taskGen.quarantine_scan_review_much_earlier",
  "taskGen.herd_test_sample_why",
  "taskGen.leave_pregnancy_pen",
];

/** quarantine-v2 round B, repair 5: the strings it changed, each flagged with
 *  a watch on its new words. */
export const QV2B_R5_CHANGED_KEYS: readonly MessageKey[] = [
  "quarantine.bar.SIRE_RBPT_REQUIRED",
  "serverErrors.slaughterOnly.BRUCELLOSIS_PENDING",
  "health.medicine.cautionProcedure.step2",
  "health.medicine.choice.ownFirst",
  "taskGen.quarantine_scan_review_looks_pregnant",
];

export const NEW_QV2B_R5 =
  "New in quarantine-v2 round B's fifth repair (results that come days after the samples, a " +
  "corrected arrival check, goats left out or put off, how far on a doe is, who may leave or be " +
  "bred, and which duties are never skipped); no native speaker has read it.";
export const CHANGED_QV2B_R5 =
  "Changed in quarantine-v2 round B's fifth repair; no native speaker has read it.";
const QV2B_R5_WORDS =
  "Check 'పాద స్నానం' (the footbath), 'నిండు చూడి' (late in pregnancy), 'వదిలేయండి' (leave a goat " +
  "out of a treatment, or skip a duty), 'వాయిదా' (put off to a day), 'కలిపిన పేడ నమూనా' (a pooled dung " +
  "sample), 'జోన్స్ అనుమానం' (a Johne's suspect) and 'రెఫరెన్స్' (the vet's or the slaughterhouse's " +
  "reference) are words the crew, the vet and the lab use.";
// ---- end of repair 5 ----

/** The serverErrors sentences of the health and duty refusals: what a worker
 * reads when the server refuses a health record, a herd-round change or a
 * duty action (lib/server-error-phrases.ts maps the backend's wording here),
 * and the tablet's own sentence for a refusal it answers differently
 * (duties-fu-03: worker.weighingNeedsWeights, beside the web board's). */
export const NATIVE_REVIEW_REFUSAL_KEYS: readonly MessageKey[] = [
  // Health records and herd rounds.
  "serverErrors.quarantineRoundAddition",
  "serverErrors.nothingLeftToRecord",
  "serverErrors.sameDayRepeat",
  "serverErrors.recentDose",
  "serverErrors.nextDueShortGap",
  "serverErrors.healthBeforePurchase",
  "serverErrors.healthBeforePurchaseOther",
  // health-fu-04: the seller's box refused for a farm-born animal or a farm dose.
  "serverErrors.beforePurchaseNotBought",
  // quarantine-v2: the seller's card, the drench-later ticks, the quarantine
  // pen's vaccines and a quarantine goat's round addition near her drench.
  "serverErrors.sellerCardScope",
  "serverErrors.drenchLaterScope",
  "serverErrors.drenchLaterNotListed",
  "serverErrors.quarantinePenVaccine",
  "serverErrors.quarantineAdditionNearDrench",
  // health-fu-03: a second ET dose within 14 days, saved only on the vet's tick.
  "serverErrors.etRepeat",
  "serverErrors.etRepeatMany",
  // health-06: a combined ET + Tetanus duty's dose whose disease target names
  // neither vaccine in a way the server reads, without both vaccines ticked.
  "serverErrors.combinedTargetUnreadable",
  // quarantine-v2 (H06-PARTIAL), repair 3: a one-vaccine ET + TT record with a
  // product that gives the other vaccine too (the combined vial).
  "serverErrors.oneVaccineProduct",
  // quarantine-v2 round B: a treatment step's Done before the treatment of
  // every goat it lists; a barred goat named for breeding; a slaughter-only
  // goat's refused exit.
  "serverErrors.treatmentRecordRequired",
  "serverErrors.breedingBarred",
  "serverErrors.slaughterOnly.LIVE_SALE",
  "serverErrors.slaughterOnly.DESTINATION_REQUIRED",
  "serverErrors.slaughterOnly.PREGNANT",
  "serverErrors.slaughterOnly.KID_UNDER_3_MONTHS",
  "serverErrors.slaughterOnly.PUT_DOWN_PREGNANT",
  "serverErrors.slaughterOnly.PUT_DOWN_KID_UNDER_3_MONTHS",
  // quarantine-v2 round B, repair 1: a sample before its floor or after the
  // pooled window, a weight to confirm or past belief, each goat's need on a
  // treatment step, and the lawful-slaughter unknowns.
  "serverErrors.sampleNotDue",
  "serverErrors.sampleNotDueNoDate",
  "serverErrors.sampleTooLate",
  "serverErrors.weightConfirmRequired",
  "serverErrors.weightNotCredible",
  "serverErrors.treatmentRecordRequiredItem",
  "serverErrors.treatmentRecordRequiredClass",
  "serverErrors.treatmentRecordRequiredInjection",
  "serverErrors.treatmentRecordRequiredRouteUnknown",
  "serverErrors.treatmentRecordRequiredRepeat",
  "serverErrors.treatmentRecordRequiredOrganism",
  "serverErrors.slaughterOnly.OWN_AGE_UNDER_3_MONTHS",
  "serverErrors.slaughterOnly.AGE_UNKNOWN",
  "serverErrors.slaughterOnly.POSSIBLY_PREGNANT",
  "serverErrors.slaughterOnly.PUT_DOWN_OWN_AGE_UNDER_3_MONTHS",
  "serverErrors.slaughterOnly.PUT_DOWN_AGE_UNKNOWN",
  "serverErrors.slaughterOnly.PUT_DOWN_POSSIBLY_PREGNANT",
  // quarantine-v2 round B, repair 2: a goat whose brucellosis tests are not
  // finished is never sold live; a meat sale out of quarantine waits for hers
  // and her group's.
  "serverErrors.slaughterOnly.INVESTIGATION_OPEN",
  "serverErrors.slaughterOnly.BRUCELLOSIS_PENDING",
  // quarantine-v2 round B, repair 4: no sale while a Johne's result is at the
  // lab or a Johne's retest is due.
  "serverErrors.slaughterOnly.JOHNES_PENDING",
  // quarantine-v2 round B, repair 6: a goat left out of the first treatment,
  // asked about again at its repeat.
  ...QV2B_R6_REFUSAL_KEYS,
  // quarantine-v2 round B, repair 5: what may leave or be bred, a list that
  // changed under a form, a treatment too soon, and the duties never skipped.
  ...QV2B_R5_REFUSAL_KEYS,
  // Duties.
  "serverErrors.notAssigned",
  "serverErrors.taskNotPending",
  "serverErrors.useLinkedForm",
  "serverErrors.notDueYet",
  "serverErrors.weighingNeedsWeights",
  // duties-fu-03: the tablet's answer to the same refusal (no animal pages
  // there: the weigh sheet goes to the manager).
  "worker.weighingNeedsWeights",
  "serverErrors.alreadyTerminal",
  // frontend-02: the herd, feed and account refusals the server names with a
  // reason code and its parameters.
  "serverErrors.withdrawal",
  "serverErrors.movementRestricted",
  "serverErrors.inQuarantine",
  "serverErrors.inQuarantinePen",
  "serverErrors.notPregnant",
  "serverErrors.illegalMove",
  "serverErrors.illegalMoveNoneAllowed",
  "serverErrors.feedShortage",
  "serverErrors.ownerDeleteBlocked",
  // hfu-09: a refused health-record void.
  "serverErrors.withdrawalVoidAck",
  "serverErrors.healthAlreadyVoided",
  "serverErrors.healthVoidOwnerOnly",
  // medicine-register: the medicine refusals (a banned drug, a hold below the
  // rule, an unanswered mark, an unticked ingredient, free-text alternatives)
  // and the product list's and the record route's detail sentences.
  "serverErrors.prohibitedMedicine",
  "serverErrors.withdrawalBelowRule",
  "serverErrors.medicineCaution",
  "serverErrors.medicineContentsMismatch",
  "serverErrors.medicineAlternatives",
  "serverErrors.medicineDuplicate",
  "serverErrors.dosedOnRange",
  "serverErrors.omission",
  "serverErrors.prohibitedFlag",
  // medicine-register repair (round 1): a programme record's medicines, the
  // omissions it allows and what a vaccination counts for.
  "serverErrors.omissionVaccine",
  "serverErrors.omissionProgramme",
  "serverErrors.programmeDewormer",
  "serverErrors.programmeSellerDose",
  "serverErrors.programmeCoccidiostat",
  "serverErrors.noMedicineProgramme",
  "serverErrors.noMedicine",
  "serverErrors.vaccineTreatmentProgramme",
  "serverErrors.vaccineProgrammeMismatch",
  // medicine-register repair (round 4): a strength the label's own figure
  // contradicts (a percentage typed as mg per ml).
  "serverErrors.strengthMismatch",
  // medicine-register repair (round 5): a strength typed for a bolus,
  // tablet, capsule, powder, granules or paste.
  "serverErrors.solidStrength",
  // medicine-fu-01: the record's paperwork (the vet's prescription, a reserve
  // antibiotic's justification, a culture result), the tick question, the
  // counted goats, the recheck window and a failure's confirmation.
  "serverErrors.prescriptionRequired",
  "serverErrors.justificationRequired",
  "serverErrors.cultureRequired",
  "serverErrors.tickCheckRequired",
  "serverErrors.tickCheckGoats.NOT_ON_RECORD",
  "serverErrors.tickCheckGoats.LATE_PREGNANT",
  "serverErrors.tickCheckGoats.RECENTLY_TREATED",
  "serverErrors.tickCheckGoats.TOO_FEW",
  "serverErrors.tickCheckGoats.NOT_MARKED",
  "serverErrors.tickCheckGoats.MISSING",
  "serverErrors.tickCheckGoats.DEPARTED",
  "serverErrors.tickRecheckWindow",
  "serverErrors.tickFailureConfirm",
  // herd-round-deferrals-and-spacing: a record that doses a left-out goat, the
  // 'Vaccinated anyway' tick, the 'Not fit today' mark and its void, and the
  // leave-out reasons of a herd round and an owed list.
  "serverErrors.vaccineDeferred",
  "serverErrors.vaccineDeferredMany",
  "serverErrors.vaccineDeferralGivenNotTarget",
  "serverErrors.fitnessFeverTemperature",
  "serverErrors.fitnessTemperatureIsFever",
  "serverErrors.exclusionNoDoseOwedOwner",
  "serverErrors.exclusionKindVaccineOnly",
  "serverErrors.owedRoundAddition",
  "serverErrors.fitnessMarkVoidForbidden",
  "serverErrors.fitnessMarkAlreadyVoided",
];

/** quarantine-v2 round B, repair 1: its new strings outside the duty titles
 *  and the refusals (the extra keys list them before te-fu-03's block). */
export const QV2B_R1_EXTRA_KEYS: readonly MessageKey[] = [
  "labTest.page.countInvalid",
  "labTest.page.notBefore",
  "labTest.page.notAfter",
  "labTest.page.voidSample",
  "labTest.page.voidSampleReason",
  "labTest.page.voidSampleConfirm",
  "labTest.page.sampleVoidedToast",
  "labTest.page.smearOrganism",
  "labTest.organism.THEILERIA",
  "labTest.organism.BABESIA",
  "labTest.organism.ANAPLASMA",
  "labTest.organism.OTHER",
  "labTest.organism.NONE",
  "quarantine.arrival.answerYesNo",
  "quarantine.arrival.fieldInvalid",
  "quarantine.arrival.weightConfirm",
  "quarantine.arrival.weightReference",
  "quarantine.arrival.referenceKind.EARLIER_WEIGHT",
  "quarantine.arrival.referenceKind.BATCH_AVERAGE",
  "quarantine.arrival.referenceKind.BREED_AGE",
  "quarantine.investigation.reactor",
  "quarantine.batch.awaitingClearance",
  "quarantine.inspection.visitRecorded",
  "quarantine.inspection.voidVisit",
  "quarantine.inspection.voidVisitConfirm",
  "quarantine.inspection.voidedToast",
  "health.doseWeight.withSource",
  "health.doseWeight.source.ARRIVAL_CHECK",
  "health.doseWeight.source.WEIGHED",
  "health.doseWeight.source.BATCH_ESTIMATE",
  "health.doseWeight.source.ENTRY",
  "animalDetail.weight.confirmTick",
  "animalDetail.statusDialog.vetCertificate",
];

/** quarantine-v2 round B, repair 1: every new string (the extra keys above,
 *  the new duty-title variants and the new refusals), flagged together. */
export const QV2B_R1_NEW_KEYS: readonly MessageKey[] = [
  ...QV2B_R1_EXTRA_KEYS,
  "taskGen.quarantine_redrench_oxyclozanide",
  "taskGen.quarantine_drench_catch_up_redrench",
  "taskGen.quarantine_drench_catch_up_fluke",
  "taskGen.quarantine_fluke_drench_baseline_missed",
  "taskGen.quarantine_brucellosis_rbpt_confirm",
  "taskGen.quarantine_scan_review_arrival",
  "serverErrors.sampleNotDue",
  "serverErrors.sampleNotDueNoDate",
  "serverErrors.sampleTooLate",
  "serverErrors.weightConfirmRequired",
  "serverErrors.weightNotCredible",
  "serverErrors.treatmentRecordRequiredItem",
  "serverErrors.treatmentRecordRequiredClass",
  "serverErrors.treatmentRecordRequiredInjection",
  "serverErrors.treatmentRecordRequiredRouteUnknown",
  "serverErrors.treatmentRecordRequiredRepeat",
  "serverErrors.treatmentRecordRequiredOrganism",
  "serverErrors.slaughterOnly.OWN_AGE_UNDER_3_MONTHS",
  "serverErrors.slaughterOnly.AGE_UNKNOWN",
  "serverErrors.slaughterOnly.POSSIBLY_PREGNANT",
  "serverErrors.slaughterOnly.PUT_DOWN_OWN_AGE_UNDER_3_MONTHS",
  "serverErrors.slaughterOnly.PUT_DOWN_AGE_UNKNOWN",
  "serverErrors.slaughterOnly.PUT_DOWN_POSSIBLY_PREGNANT",
];

/** quarantine-v2 round B, repair 2: its new string outside the refusals
 *  (the extra keys list it before te-fu-03's block). */
export const QV2B_R2_EXTRA_KEYS: readonly MessageKey[] = ["quarantine.arrival.recheckHint"];

/** quarantine-v2 round B, repair 2: every new string, flagged together. */
export const QV2B_R2_NEW_KEYS: readonly MessageKey[] = [
  ...QV2B_R2_EXTRA_KEYS,
  "serverErrors.slaughterOnly.INVESTIGATION_OPEN",
  "serverErrors.slaughterOnly.BRUCELLOSIS_PENDING",
];

/** quarantine-v2 round B, repair 3: its new strings outside the refusals
 *  (the extra keys list them before te-fu-03's block). */
export const QV2B_R3_EXTRA_KEYS: readonly MessageKey[] = [
  "quarantine.arrival.famachaHint",
  "labTest.page.poolNoFlukeCount",
  "labTest.page.fasciolaRequired",
];

/** quarantine-v2 round B, repair 3: every new string, flagged together. */
export const QV2B_R3_NEW_KEYS: readonly MessageKey[] = [...QV2B_R3_EXTRA_KEYS];

/** quarantine-v2 round B, repair 3: the strings it changed, each flagged
 *  with a watch on its new words. */
export const QV2B_R3_CHANGED_KEYS: readonly MessageKey[] = [
  "taskGen.quarantine_fluke_drench_baseline_missed",
  "serverErrors.slaughterOnly.BRUCELLOSIS_PENDING",
];

/** quarantine-v2 round B, repair 4: its new strings outside the duty titles
 *  and the refusals (the extra keys list them before te-fu-03's block). */
export const QV2B_R4_EXTRA_KEYS: readonly MessageKey[] = [
  "health.deferral.pprLateLook",
  "health.medicine.caution.tickFeverLateLook",
];

/** quarantine-v2 round B, repair 4: every new string, flagged together. */
export const QV2B_R4_NEW_KEYS: readonly MessageKey[] = [
  ...QV2B_R4_EXTRA_KEYS,
  "taskGen.quarantine_scan_review_looks_pregnant",
  "serverErrors.slaughterOnly.JOHNES_PENDING",
];

/** quarantine-v2 round B, repair 4: the strings it changed, each flagged
 *  with a watch on its new words. */
export const QV2B_R4_CHANGED_KEYS: readonly MessageKey[] = [
  "taskGen.quarantine_drench_catch_up_redrench",
  "taskGen.quarantine_skin_repeat",
  "taskGen.quarantine_skin_repeat_late",
];

export const NEW_QV2B_R4 =
  "New in quarantine-v2 round B's fourth repair (a doe that looked late in pregnancy at the " +
  "arrival check with no pregnancy recorded; no sale while a Johne's test is open); no native " +
  "speaker has read it.";
export const CHANGED_QV2B_R4 =
  "Changed in quarantine-v2 round B's fourth repair; no native speaker has read it.";
const QV2B_R4_WORDS =
  "Check 'నిండు చూడిగా కనిపించింది' (she looked late in pregnancy), 'చూడితో కొన్న మేక' (a doe bought " +
  "in kid, the words on the breeding page) and 'మళ్లీ పరీక్ష చేయాల్సి ఉంది' (a retest is due) read plainly.";

export const NEW_QV2B_R3 =
  "New in quarantine-v2 round B's third repair (an arrival scored FAMACHA 4 or 5 gets the " +
  "blood smear; the day-1 pooled dung sample counts for liver fluke only with its " +
  "sedimentation's Fasciola count); no native speaker has read it.";
export const CHANGED_QV2B_R3 =
  "Changed in quarantine-v2 round B's third repair; no native speaker has read it.";
const QV2B_R3_WORDS =
  "Check 'కనురెప్పలు పాలిపోయి లేదా తెల్లగా' (pale or white eyelids: FAMACHA 4 and 5), " +
  "'అడుగుకు చేర్చే పరీక్ష' (the sedimentation test) and 'ఫాసియోలా గుడ్ల లెక్క' (the Fasciola " +
  "egg count) are words the crew and the lab use.";

export const NEW_QV2B_R2 =
  "New in quarantine-v2 round B's second repair (the arrival re-take only for a hot goat " +
  "breathing fast with no other sign; a goat whose brucellosis tests are not finished never " +
  "sold live; a meat sale out of quarantine waiting for her and her group's brucellosis tests); " +
  "no native speaker has read it.";
export const CHANGED_QV2B_R2 =
  "Changed in quarantine-v2 round B's second repair; no native speaker has read it.";
const QV2B_R2_WORDS =
  "Check 'వ్యాధి లేదని తేలేదాకా' (until it is settled she has no disease), 'బతికి ఉండగా అమ్మకూడదు' " +
  "(never sold live) and 'ఆమెతో కొన్న మేక' (a goat bought with her, the same day) read plainly.";

export const NEW_QV2B_R1 =
  "New in quarantine-v2 round B's repair (the count fields and sample floors, a sample's " +
  "void, the smear's organism, the arrival check's Yes/No answers and weight question, the " +
  "re-drench and fluke catch-ups, each goat's treatment need and the lawful-slaughter " +
  "unknowns); no native speaker has read it.";
export const CHANGED_QV2B_R1 =
  "Changed in quarantine-v2 round B's repair; no native speaker has read it.";
const QV2B_R1_WORDS =
  "Check 'మళ్లీ తూకం వేశాం' (weighed again), 'కలిపిన పేడ నమూనా' (the pooled dung sample), " +
  "'ఫ్లూక్ (కాలేయపు జలగ)' (liver fluke), 'ఆంఫిస్టోమ్' (amphistome, the rumen fluke) and " +
  "'ఆక్సిక్లోజనైడ్' (oxyclozanide) are words the crew and the vet use.";

/** Keys outside the sections below that still need the native review. A
 * cluster that adds or changes a Telugu string elsewhere appends it here. */
export const NATIVE_REVIEW_EXTRA_KEYS: readonly MessageKey[] = [
  // The batch label that tasks.batchDutyTitle shares with the batch screens.
  "health.log.batchTarget",
  "purchases.detail.title",
  "picker.batch.optionLabel",
  // The vet's own label on the health form (the vet word, below).
  "health.form.vetLabel",
  // health-05 and hfu-10: a pen treatment recorded in sets of 250.
  "health.toast.chunkRecorded",
  "health.form.alreadyRecordedLeftOut",
  "health.form.alreadyRecordedLeftOutOne",
  "health.form.alreadyRecordedLeftOutOpen",
  "health.form.includeSameDayRepeats",
  "health.validation.productForPenSets",
  "health.validation.repeatPenTooLarge",
  // hfu-16: a vet next-due date close to the dose, and a seller's dose.
  "health.form.nextDueShortWarning",
  "health.form.nextDueShortWarningOne",
  "health.form.nextDueShortWarningRepeat",
  "health.form.nextDueShortWarningRepeatOne",
  "health.form.nextDueShortConfirm",
  "health.form.givenBeforePurchase",
  "health.form.givenBeforePurchaseHint",
  "health.validation.beforePurchaseOnlyDose",
  // hfu-17: a batch duty whose animals already had the dose.
  "health.form.alreadyDosedLeftOut",
  "health.form.alreadyDosedMarked",
  "health.form.alreadyDosedAll",
  "health.form.closeDutyAlreadyDosed",
  "health.toast.dutyClosedAlreadyDosed",
  // quarantine-v2 round A, repair 1: the other empty closes and a drench
  // record that dosed nobody.
  "health.toast.dutyClosedNobodyDue",
  "health.toast.dutyClosedDeferred",
  "health.toast.drenchLaterOnly",
  // health-fu-02: a pen set continued another day or retyped under another
  // name, a pen with nothing left, and the exam's name box.
  "health.form.recentDoseWarning",
  "health.form.recentDoseWarningOne",
  "health.form.recentDoseRow",
  "health.form.useRecentDate",
  "health.form.useRecentDateHint",
  "health.form.recentDoseAck",
  "health.form.otherProductSameDay",
  "health.form.otherProductSameDayOne",
  "health.form.nothingLeft",
  "health.form.productOrCheck",
  // hfu-12: the next set of a herd round's pen refused because the round's
  // duty is closed. (health.form.chunkPenFinished is in the pen-sets section.)
  "health.form.roundAlreadyFinished",
  // te-fu-01: changed here.
  "purchases.dialog.createAnimalsHint",
  "pagination.records",
  "breeding.ultrasoundRedirect.description",
  "simulation.event.class.femaleWeaner",
  "simulation.event.class.maleWeaner",
  "simulation.token.weaner",
  "simulation.token.weaners",
  "simulation.token.weaning",
  "planner.stage.femaleWeaners",
  "planner.stage.maleWeaners",
  // te-fu-02: the navel-dip question, the owner's kidding watch (which
  // changes with the kidding_watch titles), and the strings changed here.
  "kidding.dialog.navelLabel",
  "owner.overview.watch",
  "owner.overview.description",
  "tasks.form.animalHelp",
  "health.page.description",
  "health.log.emptyDescription",
  "animalDetail.healthEvents.emptyDescription",
  "purchases.form.historyHint",
  "simulation.help.field.costs.vet_per_animal_per_year",
  "screening.check.description",
  "animals.validation.workflowBuckets",
  "finance.loading",
  "finance.loadFailed",
  "finance.retry",
  "simulation.help.field.sales.festival_hold_months",
  // breeding-02: a late-entered service by a buck sold, culled or dead since.
  "breeding.form.dateAsOfHint",
  "breeding.form.chooseMaleTitleOnDate",
  "breeding.form.departedBuckCleared",
  "picker.candidates.departedSuffix",
  "serverErrors.sireLeftHerd",
  // breeding-09: a breeding record with no herd buck (a legacy AI service, or
  // breeding-01's off-farm pregnancy).
  "breeding.sire.semenNotRecorded",
  "breeding.sire.notRecorded",
  "breeding.sire.offFarm",
  "breeding.sire.offFarmPhrase",
  "breeding.ultrasound.descriptionSemen",
  // breeding-01: a pregnancy from an off-farm or unrecorded service (a doe
  // bought already pregnant), its kidding window and the profile's link.
  // (breeding-fu-02 replaced its named off-farm sire, breeding.sire.offFarmNamed,
  // with breeding.sire.notInRecords, below.)
  "kidding.dialog.estimatedWindow",
  "animalDetail.breeding.recordPregnancy",
  "breeding.pregnancy.open",
  "breeding.pregnancy.title",
  "breeding.pregnancy.description",
  "breeding.pregnancy.doeLabel",
  "breeding.pregnancy.doeTitle",
  "breeding.pregnancy.prefillIneligible",
  "breeding.pregnancy.confirmedOnLabel",
  "breeding.pregnancy.confirmedOnHint",
  "breeding.pregnancy.modeLabel",
  "breeding.pregnancy.mode.serviceDate",
  "breeding.pregnancy.mode.serviceDateHint",
  "breeding.pregnancy.mode.monthsPregnant",
  "breeding.pregnancy.mode.monthsPregnantHint",
  "breeding.pregnancy.mode.expectedKidding",
  "breeding.pregnancy.mode.expectedKiddingHint",
  "breeding.pregnancy.mode.foetalAge",
  "breeding.pregnancy.mode.foetalAgeHint",
  "breeding.pregnancy.serviceDateLabel",
  "breeding.pregnancy.monthsLabel",
  "breeding.pregnancy.expectedKiddingLabel",
  "breeding.pregnancy.foetalAgeLabel",
  "breeding.pregnancy.preview.title",
  "breeding.pregnancy.preview.estimate",
  "breeding.pregnancy.preview.expectedKidding",
  "breeding.pregnancy.preview.gestationDay",
  "breeding.pregnancy.preview.staysInQuarantine",
  "breeding.pregnancy.preview.movesTo",
  "breeding.pregnancy.preview.duties",
  "breeding.pregnancy.kidCountLabel",
  "breeding.pregnancy.kidCountUnknown",
  "breeding.pregnancy.sireLabel",
  "breeding.pregnancy.sireOffFarm",
  "breeding.pregnancy.sireHerd",
  "breeding.pregnancy.sireNoteLabel",
  "breeding.pregnancy.sireNotePlaceholder",
  "breeding.pregnancy.sireBreedLabel",
  "breeding.pregnancy.buckLabel",
  "breeding.pregnancy.buckHint",
  "breeding.pregnancy.ownerOnly",
  "breeding.pregnancy.validation.selectDoe",
  "breeding.pregnancy.validation.dateRequired",
  "breeding.pregnancy.validation.months",
  "breeding.pregnancy.validation.foetalAge",
  "breeding.pregnancy.validation.afterConfirmation",
  "breeding.pregnancy.validation.tooSoonToConfirm",
  "breeding.pregnancy.validation.tooLongAgo",
  "breeding.pregnancy.validation.confirmedBeforePurchase",
  "breeding.pregnancy.validation.future",
  "breeding.pregnancy.validation.selectBuck",
  "breeding.pregnancy.submit",
  "breeding.pregnancy.retry",
  "breeding.pregnancy.toast",
  "breeding.pregnancy.estimatedBadge",
  "breeding.pregnancy.estimatedBadgeHint",
  // breeding-01 round 3: the kidding dialog's note says where the kids go (in
  // quarantine with a dam bought in kid until her batch's release) and links
  // the sire only when a herd buck is recorded.
  "kidding.dialog.outcomeNoteWithDam",
  "kidding.dialog.outcomeNotePens",
  "kidding.dialog.outcomeNoteQuarantine",
  "kidding.dialog.parentsDamSire",
  "kidding.dialog.parentsDamOnly",
  // animals-01: adding the goats already on the farm (three entry modes, no
  // quarantine for them), the owner's first welcome step, and the pen a
  // purchase batch goes to after quarantine (UI-057).
  "animals.create.sourcePurchased",
  "animals.create.sourceExistingPurchased",
  "animals.create.noGrantHint",
  "animals.create.chooseBucket",
  "animals.create.existingPurchasedNote",
  "animals.create.recentPurchaseHint",
  "animals.create.historicalExpenseHint",
  "animals.create.saveAndAddAnother",
  "animals.validation.chooseBucket",
  "animals.validation.existingNoQuarantine",
  "animals.validation.historicalPriceNeedsDate",
  "dashboard.welcome.step1Description",
  "dashboard.welcome.step1Cta",
  "dashboard.welcome.step1NewPurchaseDescription",
  "dashboard.welcome.step1NewPurchaseCta",
  "purchases.releasePen",
  // animals-fu-01: the batch detail says which sex goes where for a batch
  // with both, and lists by tag each goat the release places elsewhere.
  "purchases.releasePenMixed",
  "purchases.releasePenException",
  // ui-bug-05: a purchase batch takes the goats' ear tags, or numbers them
  // B12-01 …; a typed tag of that shape is refused everywhere.
  "purchases.form.createStubs",
  "purchases.earTags.label",
  "purchases.earTags.countMismatch",
  "purchases.earTags.pairing",
  "purchases.earTags.duplicate",
  "purchases.earTags.taken",
  "purchases.earTags.lineTooLong",
  "purchases.autoTags.label",
  "purchases.autoTags.batchNo",
  "serverErrors.tagReserved",
  // ui-bug-06: the Animals list's search box, and the hint that stands its
  // sort down while the list spans pages.
  "animals.filter.searchPlaceholder",
  "animals.list.sortNeedsOnePage",
  // duties-01: completing a recurring duty schedules the next one, a
  // supervisor's check of a cleaning no longer holds it back, and a duty sent
  // back for rework keeps the schedule.
  "tasks.recurConfirm.body",
  "tasks.recurConfirm.reworkBody",
  "tasks.recurConfirm.verifyNote",
  // Batch 4's late clusters, entered by feeding-fu-03 (te-fu-01 was already
  // running when they landed). Their two taskGen.feed_reorder_group titles
  // are in the duty titles section.
  // ui-bug-02: the worker board's load error.
  "worker.loadFailed.title",
  "worker.loadFailed.description",
  // ui-bug-03: only whoever records money prices a feed delivery.
  "serverErrors.feedPriceNeedsFinance",
  // ui-bug-04: undo or correct a feeding entry, and the over-plan check.
  "feeding.dispensedToast",
  "feeding.overPlan.confirm",
  "feeding.overPlan.yes",
  "feeding.overPlan.change",
  "feeding.entry.undo",
  "feeding.entry.correct",
  "feeding.entry.voided",
  "feeding.entry.summary",
  "feeding.log.col.actions",
  "feeding.void.title",
  "feeding.void.description",
  "feeding.void.reasonLabel",
  "feeding.void.defaultReason",
  "feeding.void.reasonRequired",
  "feeding.void.confirm",
  "feeding.void.cancelling",
  "feeding.void.keep",
  "feeding.void.toast",
  "feeding.correct.title",
  "feeding.correct.original",
  "feeding.correct.description",
  "feeding.correct.onlyCancel",
  "feeding.correct.submit",
  "serverErrors.feedingVoidNotAllowed",
  "serverErrors.feedingAlreadyCancelled",
  // The two buttons that share feeding.entry.undo / feeding.entry.correct's
  // plain imperative: the reviewer decides the four together.
  "common.cancel",
  "common.retry",
  // feeding-05: the feed-stock alert level and the Manager's Feed stock duty.
  "feedingInventory.col.reorderAt",
  "feedingInventory.cardMeta",
  "feedingInventory.cardMetaNoAlerts",
  "tasks.openStock",
  "feedingInventory.reorder.noAlerts",
  "feedingInventory.reorder.edit",
  "feedingInventory.reorder.editAria",
  "feedingInventory.reorder.title",
  "feedingInventory.reorder.hint",
  "feedingInventory.reorder.label",
  "feedingInventory.reorder.save",
  "feedingInventory.reorder.saving",
  "feedingInventory.reorder.savedToast",
  "feedingInventory.reorder.offToast",
  "feedingInventory.lowFilter.showing",
  "feedingInventory.lowFilter.showAll",
  "feedingInventory.lowFilter.empty",
  "feedingInventory.validation.levelRequired",
  "feedingInventory.validation.levelPositive",
  "feedingInventory.validation.levelMax",
  "feedingInventory.validation.levelGrams",
  // feeding-fu-02: the ration editor's status lines.
  "feeding.ration.statusAutomatic",
  "feeding.ration.idleDescription",
  // feeding-fu-03: Add stock is for feed arriving now; the crew's bill is
  // recorded under Finance (ui-bug-03's priceHint, changed here).
  "feedingInventory.addStockHint",
  "feedingInventory.priceHint",
  // duties-03: the New-duty dialog names who does the duty (the category
  // preselects its role), and the owner's own to-do reaches no tablet.
  "tasks.form.intro",
  "tasks.form.assignmentRequired",
  "tasks.form.ownerOnlyNote",
  "tasks.form.cannotComplete",
  "tasks.toast.createdFor",
  // ui-bug-07: the dashboard's Ultrasounds card follows breeding access, like
  // the Kiddings card beside it, and its empty-state line.
  "dashboard.ultrasounds.withheldTitle",
  "dashboard.ultrasounds.withheldDescription",
  "dashboard.ultrasounds.emptyDescription",
  // ui-bug-02-fu: the duty board the server refused to load, and the name a
  // screen reader gives the toaster.
  "worker.loadFailed.server",
  "common.notifications",
  // frontend-02: the board's sentence for a refusal it cannot explain, and
  // the dispense dialog's way to mix more after a ready-mix shortage.
  "worker.unknownError",
  "feeding.dispense.mixFeed",
  // breeding-04 (UI-024): the pregnancy check's three answers and its
  // recheck, and no pre-selected answer on a kidding or health record. The
  // recheck duty's title (taskGen.pregnancy_recheck) is in the duty titles.
  "breeding.scan.result.legend",
  "breeding.scan.result.pregnant",
  "breeding.scan.result.notPregnant",
  "breeding.scan.result.notSure",
  "breeding.scan.result.required",
  "breeding.scan.recheckOn",
  "breeding.scan.recheckHint",
  "breeding.scan.validation.recheckRequired",
  "breeding.scan.validation.recheckAfterScan",
  "breeding.scan.validation.recheckTooLate",
  "breeding.scan.validation.recheckClosed",
  "breeding.scan.validation.notSureTooEarly",
  "breeding.toast.recheckPlanned",
  "kidding.form.choose",
  "kidding.easeRequired",
  "kidding.kid.sexRequired",
  "kidding.kid.statusRequired",
  "health.form.typePlaceholder",
  "health.form.typeRequired",
  // breeding-05: a pregnancy check result or loss cannot be dated after the
  // service + 200 days (the longest goat gestation).
  "breeding.ultrasound.validation.afterCeiling",
  "breeding.ultrasound.ceilingHint",
  "breeding.loss.validation.afterCeiling",
  "breeding.loss.ceilingHint",
  // breeding-05 (r1): past day 200 a Pregnant answer stops at her expected
  // kidding day.
  "breeding.ultrasound.validation.pregnantAfterDue",
  "breeding.ultrasound.ceilingHintPregnant",
  // ui-bug-08 (UI-033): the Kidding page's header Record kidding picks any
  // confirmed pregnancy, and an overdue row records a loss.
  "kidding.header.record",
  "kidding.picker.title",
  "kidding.picker.empty",
  "kidding.picker.gestationDay",
  "kidding.row.recordLoss",
  // feed-reorder-fu-01: the Buy feed duty's closing note says why the app
  // closed it (nothing low any more, or an alert level changed or turned off).
  "tasks.feedStockAutoClosed",
  "tasks.feedStockAutoClosedLevel",
  // decision-7-extras (UI decision 7): the moved-in males' 14-day step-up line
  // on the feeding plan, and the kept-for-breeding flag (a male batch bought
  // as breeding bucks, and the profile's Keep / Stop action and badge).
  "feeding.plan.segmentStepUp",
  "feeding.rotationNoteStepUp",
  "animals.retainAsSire.badge",
  "animals.retainAsSire.keep",
  "animals.retainAsSire.stop",
  "animals.retainAsSire.keepBody",
  "animals.retainAsSire.stopBody",
  "purchases.dialog.purpose",
  "purchases.dialog.purposeFattening",
  "purchases.dialog.purposeSire",
  "purchases.detail.purposeSire",
  "serverErrors.retainAsSireMale",
  "serverErrors.sirePurposeMale",
  // feeding-fu-05: quarantined does nursing or late in pregnancy eat on a plan
  // line of their own at another pen's amount; the stover line warns about
  // late-pregnant arrivals; the quarantine pen's ration dialog says it does
  // not reach them. (The rest duty's clause, taskGen.quarantine_rest_late_
  // pregnant, is in the duty titles.)
  "feeding.plan.segmentClass.RECOVERY",
  "feeding.plan.segmentClass.RECOVERYOne",
  "feeding.plan.segmentClass.PREGNANCY_LATE",
  "feeding.plan.segmentClass.PREGNANCY_LATEOne",
  "feeding.plan.segmentClass.DELIVERY",
  "feeding.plan.segmentClass.DELIVERYOne",
  "feeding.plan.latePregnantRest",
  "feeding.plan.latePregnantRestOne",
  "feeding.ration.scopeAmountClass",
  // health-fu-03: a pregnant doe's marks on a dosing list (the batch duty
  // review, a herd round's panel and pen review), an animal with an ET dose
  // within 14 days, the vet's tick for another ET dose, and the close of a
  // batch duty every animal already had. (The pre-kidding duty's clauses,
  // taskGen.pre_kidding_vaccine_batch_et / _recent_et, are in the duty titles.)
  "health.review.pregnantNoBenzimidazole",
  "health.review.pregnantLiveVaccine",
  "health.review.preKiddingEtOverlap",
  "health.review.hadPreKiddingEt",
  "health.review.recentEt",
  "health.form.etRepeatAck",
  "health.form.etRepeatGiven",
  "health.form.closeSavesNothing",
  // breeding-fu-01: the owner names the herd sire of a pregnancy from an
  // unrecorded service from every male in the herd on its estimated date
  // (each row says whether he is still in the herd or when he left), a doe
  // very young on that date asks for a check, and the loss of such a
  // pregnancy counts from its confirmation.
  "breeding.pregnancy.herdSireTitle",
  "picker.candidates.sireInHerd",
  "picker.candidates.sireLeft",
  "serverErrors.sireNotInHerd",
  "breeding.pregnancy.youngDoeConfirm",
  "breeding.pregnancy.youngDoeChecked",
  "breeding.loss.estimatedWindow",
  // breeding-fu-02: the Add-breeding hint for a date past the candidates'
  // window, a sire the app has no record of, an estimated pregnancy whose
  // expected kidding has passed, its kidding window's refusal, and the
  // quarantine refusals of a dam waiting for her batch's release.
  // (breeding.form.chooseMaleTitleOnDate and breeding.pregnancy.sireOffFarm,
  // changed here, are listed above.)
  "breeding.form.dateAsOfOld",
  "breeding.sire.notInRecords",
  "breeding.pregnancy.preview.ekdPassed",
  "kidding.validation.dateAfterWindowEstimated",
  "serverErrors.awaitsQuarantineRelease",
  "serverErrors.quarantineNoRelease",
  // animals-fu-02: a batch of one goat's tag count, a pasted tag with a tab
  // or hidden character, a batch's tag won by a concurrent save, the Animals
  // list's search box (it finds a name too) and its list with no goat on the
  // farm now.
  "purchases.earTags.countMismatch_one",
  "purchases.earTags.lineInvalid",
  "serverErrors.earTagRace",
  "serverErrors.generatedTagRace",
  "animals.filter.searchAriaLabel",
  "animals.pageDescription",
  "animals.empty.noneActive",
  // hfu-09: the column of the health log and the animal's health list that
  // holds the Void record action.
  "health.table.actions",
  // ui-bug-01: the owner's Plan and Money notice on the Team page, its partial
  // forms and its refusals (before te-fu-03's block, whose test pins the tail).
  "team.roleChange.title",
  "team.roleChange.titlePlan",
  "team.roleChange.titleMoney",
  "team.roleChange.body",
  "team.roleChange.bodyPlan",
  "team.roleChange.bodyMoney",
  "team.roleChange.keep",
  "team.roleChange.giveBack",
  "team.roleChange.givenBack",
  "team.roleChange.kept",
  "serverErrors.roleChangeNoticeClosed",
  "serverErrors.roleChangeOwnerOnly",
  // feeding-fu-04: the over-plan question says how much of the shift's plan
  // is left (feeding.overPlan.confirm, changed, is listed under ui-bug-04) or
  // that the shift is recorded in full; the same question as a toast when the
  // dialog was gone, and a save cut off by a farm switch or sign-out; the
  // crew's fixed-ration warning beside the manager's (belowNeed, unchanged,
  // listed for the pair). feeding.ration.statusAutomatic, changed, is listed
  // under feeding-fu-02. Before te-fu-03's block, whose test pins the tail.
  "feeding.overPlan.confirmDone",
  "feeding.overPlan.notRecorded",
  "feeding.overPlan.notRecordedDone",
  "feeding.dispense.notRecordedFarmChanged",
  "feeding.plan.belowNeed",
  "feeding.plan.belowNeedCrew",
  // feeding-fu-04: a correction's own words (feeding/save-messages.ts). Each
  // says what the correction did, never "record it again".
  "feeding.correct.overPlanConfirm",
  "feeding.correct.overPlanConfirmDone",
  "feeding.correct.overPlanYes",
  "feeding.correct.notSavedOverPlan",
  "feeding.correct.notSavedOverPlanDone",
  "feeding.correct.notSavedFarmChanged",
  "feeding.correct.acidifierAck",
  "feeding.correct.acidifierAckRequired",
  "feeding.correct.notSavedRefused",
  "feeding.correct.notSavedRefusedInDialog",
  "feeding.correct.notSavedAcidifier",
  "feeding.correct.notSavedAcidifierInDialog",
  "feeding.correct.maybeNotSaved",
  "feeding.correct.maybeNotSavedInDialog",
  "feeding.correct.alreadyCancelled",
  // security-07: the PIN pad's line after an End shift the server has not
  // heard yet (no signal in the shed). Listed before te-fu-03's block, whose
  // place at the end of this list its own test pins.
  "worker.endShift.pendingRevocation",
  // security-04: with two-factor on, the owner's password change, account
  // deletion and farm transfer ask for the authenticator (or a recovery) code:
  // the three code fields' labels and the refusal when the code is missing.
  // Before te-fu-03's block, whose place at the end of this list its own test
  // pins.
  "account.password.codeLabel",
  "account.delete.codeLabel",
  "team.transfer.codeLabel",
  "serverErrors.stepUpCodeRequired",
  // security-01: the PIN dialog's help (a rotation reaches every device only
  // for an account this farm controls) and its two refusals. Before te-fu-03's
  // block, whose place at the end of this list its own test pins.
  "team.pin.resetHelp",
  "serverErrors.pinMembershipInactive",
  "serverErrors.pinFarmOwner",
  // security-05: the owner turned two-factor on or made new recovery codes
  // three times within the hour. Before te-fu-03's block, whose place at the
  // end of this list its own test pins.
  "serverErrors.totpActivationLimited",
  // ui-bug-09: what a server with Photo screening, SMS or tablet sign-in off
  // says instead, the tablet's empty name list, and the Team page's PIN
  // lines at the server's length. Before te-fu-03's block, whose place at
  // the end of this list its own test pins.
  "screening.notAvailable",
  "team.sms.notAvailable",
  "worker.roster.disabled",
  "worker.roster.empty",
  "team.pin.validation",
  "team.pin.validationExact",
  "team.pin.help",
  "team.pin.generate",
  // security-02: the tablet's roster failures, each in its own words (UI-047),
  // the manager link that alone moves the tablet to another farm (UI-046),
  // the setup's enrolment notice and the Team page's tablets card. Before
  // te-fu-03's block, whose place at the end of this list its own test pins.
  "worker.roster.rateLimited",
  "worker.roster.rateLimited_one",
  "worker.roster.offlineSaved",
  "worker.roster.offlineNone",
  "worker.manageTablet",
  "worker.manageTablet.description",
  "worker.manageTablet.refused",
  "worker.manageTablet.failed",
  "worker.setup.enrollFailed",
  "team.tablets.title",
  "team.tablets.description",
  "team.tablets.empty",
  "team.tablets.loadFailed",
  "team.tablets.name",
  "team.tablets.thisDevice",
  "team.tablets.setUpBy",
  "team.tablets.lastUsed",
  "team.tablets.notUsedYet",
  "team.tablets.revoke",
  "team.tablets.revokeTitle",
  "team.tablets.revokeBody",
  "team.tablets.revokeConfirm",
  "team.tablets.revoked",
  // platform-01: a save refused because one account saved too much on a farm
  // in a short time (the request did not run; wait the minutes it names).
  // Before te-fu-03's block, whose place at the end of this list its own test
  // pins.
  "serverErrors.tooManySaves",
  "serverErrors.tooManySaves_one",
  // planning-01: the Simulation editor's Bakrid festival months (the
  // embedded calendar shown read-only, the owner's own list, Customize and
  // Reset), the Planner's line naming the Bakrid months it priced, and the
  // narrative's festival sentences, which now name calendar months. Before
  // te-fu-03's block, whose place at the end of this list its own test pins.
  "simulation.festivalMonths.auto",
  "simulation.festivalMonths.autoMonths",
  "simulation.festivalMonths.autoHelp",
  "simulation.festivalMonths.customize",
  "simulation.festivalMonths.reset",
  "simulation.festivalMonths.calendar",
  "simulation.festivalMonths.pastHorizon",
  "simulation.festivalMonths.fromDates",
  "simulation.validation.festivalMonths",
  "simulation.help.field.meta.start_year_month",
  "simulation.help.field.sales.festival_sale_months",
  "simulation.narrative.festivalNoSales",
  "simulation.narrative.festivalSales",
  "simulation.narrative.festivalMonth",
  "simulation.narrative.festivalCustom",
  "planner.festivalMonths",
  "planner.festivalMonthsNone",
  // ui-bug-11: the Planner's confirm before a breed or system change replaces
  // the owner's herd numbers and calibrated values, and the "Use farm records"
  // summary with the heading over the calibration's warnings. Before te-fu-03's
  // block, whose place at the end of this list its own test pins.
  "planner.basis.replaceConfirm.title",
  "planner.basis.replaceConfirm.body",
  "planner.basis.replaceConfirm.replace",
  "planner.basis.replaceConfirm.keep",
  "planner.calibration.summary",
  "planner.calibration.warningsTitle",
  // planning-17: the Simulation editor's floor for the adult buck (the
  // highest yearling weight plus the young-male weight premium), the
  // calibration's evidence line when it lifts the buck to that floor, and the
  // premium's help, which now says the premium stops at 12 months. Before
  // te-fu-03's block, whose place at the end of this list its own test pins.
  "simulation.validation.adultMaleWeight",
  "simulation.evidence.method.adultMaleWeightFloor",
  "simulation.help.field.growth.young_male_weight_premium",
  // planning-02: the Bakrid premium only for animals of Qurbani age. The
  // dashboard's Bakrid advice (males of Qurbani age on the day, and the ones
  // finishing too young), the Simulation editor's two new festival fields with
  // their options, unit and label word, the rewritten help for the uplift and
  // the hold, the calibration's evidence lines, and the report's phrases for
  // who the premium is paid for and its two warnings. The report's festival
  // sentences themselves (festivalSales, festivalNoSales) stay in
  // planning-01's rows, flagged again below. Before te-fu-03's block, whose
  // place at the end of this list its own test pins.
  "dashboard.advisory.bakridHold",
  "dashboard.advisory.bakridHold_one",
  "dashboard.advisory.bakridTooYoung",
  "dashboard.advisory.bakridTooYoung_one",
  "simulation.help.field.sales.eid_price_uplift",
  "simulation.help.field.sales.festival_min_age_months",
  "simulation.help.field.sales.festival_uplift_scope",
  // simulation.help.field.sales.festival_hold_months, changed here too, is in
  // te-fu-02's rows above (flagged again below).
  "simulation.option.festivalScopeMales",
  "simulation.option.festivalScopeAll",
  "simulation.unit.monthsZeroAnyAge",
  "simulation.token.scope",
  "simulation.evidence.method.salePrice",
  "simulation.evidence.method.cullPrice",
  "simulation.narrative.eligibleMales",
  "simulation.narrative.eligibleAnimals",
  "simulation.narrative.eligibleMalesAnyAge",
  "simulation.narrative.eligibleAnimalsAnyAge",
  "simulation.narrative.festivalNoEligible",
  "simulation.narrative.festivalShortHold",
  // duties-05 (UI-012): on the tablet a vaccination, deworming, pregnancy-scan
  // or kidding duty has one large button that names the job (worker.openForm,
  // whose English changed to 'Record details', is the one for any other form
  // duty), the board's refusal to save a Done for such a duty, and the
  // sentence for one with no form link (the tablet and the duty board).
  // Before te-fu-03's block, whose place at the end of this list its own test
  // pins.
  "worker.recordVaccination",
  "worker.recordDeworming",
  "worker.recordScan",
  "worker.recordKidding",
  "worker.openForm",
  "worker.formRequired",
  "tasks.formNoLink",
  // security-10: End shift when the tablet could not read its saved duties
  // (the question's title and words), and the tablet's alert for that failed
  // read. Before te-fu-03's block, whose place at the end of this list its
  // own test pins.
  "worker.endShiftConfirm.title_unknown",
  "worker.endShiftConfirm.description_unknown",
  "worker.outboxUnreadable",
  // duties-07 and duties-09 (grp-duties-1, UI-053): on the tablet's duty card
  // and the offline page, the badge and the note of a duty the verifier sent
  // back; and on the card, whether its Done or Skip is saved on the tablet,
  // needs checking, or was just sent. Before te-fu-03's block, whose place
  // at the end of this list its own test pins.
  "worker.card.sentBack",
  "worker.card.sentBackNote",
  "worker.card.saved",
  "worker.card.needsReview",
  "worker.card.sent",
  // duties-06 (UI-030): the back link to the page a duty link or an
  // animal's tag link came from: the tablet's duty board, the pens, a
  // purchase batch, another animal, or a page the others do not name. Before
  // te-fu-03's block, whose place at the end of this list its own test pins.
  "nav.back.duties",
  "nav.back.pens",
  "nav.back.batch",
  "nav.back.animal",
  "nav.back.previous",
  // duties-10 (fe-worker-offline-8): the tablet's saved-duties panel lists
  // every saved duty still waiting to send or needing review, then the
  // accepted receipts, with a button that shows every accepted one. Before
  // te-fu-03's block, whose place at the end of this list its own test pins.
  "worker.receipts.needsAction",
  "worker.receipts.acceptedList",
  "worker.receipts.showAllAccepted",
  // duties-11 (fe-worker-offline-9): each saved Done or Skip in that panel
  // names its duty (Completed or Skipped with its title, the animal, the due
  // date, when it was recorded), a mark and a help line for one recorded on
  // the offline page, and the Dismiss question, which now shows the duty
  // above it. Before te-fu-03's block, whose place at the end of this list its
  // own test pins.
  "worker.receipts.completedLine",
  "worker.receipts.skippedLine",
  "worker.receipts.animal",
  "worker.receipts.due",
  "worker.receipts.recordedAt",
  "worker.receipts.recordedOffline",
  "worker.receipts.offlineHelp",
  "worker.receipts.dismissDescription",
  // security-11: signed in, but the farm list could not be read after the
  // sign-in or a reload: the farm picker's (and the tablet setup's) 'could
  // not load your farms', and the tablet's 'the farm did not load', each with
  // Retry. Before te-fu-03's block, whose place at the end of this list its
  // own test pins.
  "farmSelect.loadFailed.title",
  "farmSelect.loadFailed.description",
  "worker.farmUnavailable.title",
  "worker.farmUnavailable.description",
  // health-06: a combined ET + Tetanus duty's two vaccines, ticked on the
  // health form as given (the duty closes only with both), and the health
  // log's line for a disease target the server could not read (often typed in
  // Telugu), which the record keeps in its notes. Before te-fu-03's block,
  // whose place at the end of this list its own test pins.
  "health.form.componentsLabel",
  "health.form.componentsHint",
  "health.validation.componentsBoth",
  "health.log.targetAsEntered",
  // health-07: the schedule page's 'not needed' status, the tier line of a
  // conditional, triggered or advisory programme and the note under a dose
  // given too young; and the no-albendazole mark on a female in the breeding
  // pen (the pregnant doe's mark, rewritten, is in the health-fu-03 block).
  // The herd-round panel's too-young note (health.round.youngStockNoteTooYoung)
  // is in the herd-rounds section. Before te-fu-03's block, whose place at
  // the end of this list its own test pins.
  "health.schedule.statusNotApplicable",
  "health.schedule.tierConditional",
  "health.schedule.tierTriggered",
  "health.schedule.tierAdvisory",
  "health.schedule.belowMinAgeDose",
  "health.review.breedingNoAlbendazole",
  // health-08-worm-checks: the drench-vaccine spacing warning on a review and
  // a one-animal record (H08-GAP), and the worm-check guide beside a worm
  // check's round panel. Before te-fu-03's block.
  "health.review.drenchGapDrench",
  "health.review.drenchGapDrenchNoProduct",
  "health.review.drenchGapVaccine",
  "health.form.drenchGapVaccineWarning",
  "health.form.drenchGapVaccineWarningOne",
  "health.form.drenchGapDrenchWarning",
  "health.form.drenchGapDrenchWarningOne",
  "health.form.drenchGapAnimalDrench",
  "health.form.drenchGapAnimalDrenchNoProduct",
  "health.form.drenchGapAnimalVaccine",
  "health.wormCheck.title",
  "health.wormCheck.sample",
  "health.wormCheck.limits",
  "health.wormCheck.scores",
  "health.wormCheck.drugs",
  "health.wormCheck.close",
  "health.wormCheck.wetSeason",
  "health.wormCheck.youngKid",
  "health.wormCheck.nose",
  "health.wormCheck.bakridLot",
  "health.wormCheck.scours",
  // health-08-worm-checks round 3: a worm check's pen review and its scope
  // hint say that a pen's Record writes a deworming for every goat it lists.
  // The round panel's worm-check explainer (health.round.explainerWormCheck)
  // is in the herd-rounds section.
  "health.form.wormCheckReviewNote",
  "health.form.herdRoundScopeHintWormCheck",
  // kidding-litter-and-colostrum: a litter's coccidiosis confirmation, the
  // kidding dialog's colostrum hint and the health form's hint on a kid's
  // early ET dose. Its duty titles and kidding-history facts are in those
  // sections. Before te-fu-03's block.
  "kidding.coccidiosis.open",
  "kidding.coccidiosis.title",
  "kidding.coccidiosis.description",
  "kidding.coccidiosis.dateLabel",
  "kidding.coccidiosis.save",
  "kidding.coccidiosis.withdraw",
  "kidding.coccidiosis.withdrawHint",
  "kidding.coccidiosis.saved",
  "kidding.coccidiosis.withdrawn",
  "kidding.coccidiosis.validation.required",
  "kidding.coccidiosis.validation.beforeBirth",
  "kidding.coccidiosis.validation.future",
  "kidding.dialog.colostrumHint",
  "health.form.kidEarlyEtNextDueHint",
  // medicine-register: the medicine panel, its procedures (P2-P6), the
  // Medicines page (P1), the status dialog's sale notices (P7), the duty
  // links, the log lines and the changed pen-set date hint.
  "medicine.substance.fenbendazole",
  "medicine.substance.albendazole",
  "medicine.substance.triclabendazole",
  "medicine.substance.levamisole",
  "medicine.substance.tetramisole",
  "medicine.substance.ivermectin",
  "medicine.substance.moxidectin",
  "medicine.substance.doramectin",
  "medicine.substance.eprinomectin",
  "medicine.substance.abamectin",
  "medicine.substance.closantel",
  "medicine.substance.rafoxanide",
  "medicine.substance.oxyclozanide",
  "medicine.substance.niclosamide",
  "medicine.substance.toltrazuril",
  "medicine.substance.amprolium",
  "medicine.substance.cypermethrin",
  "medicine.substance.deltamethrin",
  "medicine.substance.flumethrin",
  "medicine.substance.amitraz",
  "medicine.substance.chlorpyrifos",
  "medicine.substance.coumaphos",
  "medicine.substance.diazinon",
  "medicine.substance.dichlorvos",
  "medicine.substance.malathion",
  "medicine.substance.phoxim",
  "medicine.substance.trichlorfon",
  "medicine.substance.fenthion",
  "medicine.substance.propetamphos",
  "medicine.substance.ethion",
  "medicine.substance.oxytetracycline",
  "medicine.substance.tylosin",
  "medicine.substance.enrofloxacin",
  "medicine.substance.ceftiofur",
  "medicine.substance.penicillin",
  "medicine.substance.meloxicam",
  "medicine.substance.flunixin",
  "medicine.substance.nitrofuran",
  "medicine.substance.nitroimidazole",
  "medicine.substance.glycopeptide",
  "medicine.substance.chloramphenicol",
  "medicine.substance.colistin",
  "medicine.substance.streptomycin",
  "medicine.substance.dihydrostreptomycin",
  "medicine.substance.sulphamethoxazole",
  "medicine.substance.carbadox",
  "medicine.class.BENZIMIDAZOLE",
  "medicine.class.IMIDAZOTHIAZOLE",
  "medicine.class.MACROCYCLIC_LACTONE",
  "medicine.class.SALICYLANILIDE",
  "medicine.class.COCCIDIOSTAT",
  "medicine.class.PYRETHROID",
  "medicine.class.ORGANOPHOSPHATE",
  "medicine.class.FORMAMIDINE",
  "medicine.class.ANTIBIOTIC",
  "medicine.class.NSAID",
  "medicine.class.PROHIBITED",
  "medicine.rule.LABEL",
  "medicine.rule.TABLE",
  "medicine.rule.OFF_LABEL",
  "medicine.rule.DEFAULT",
  "medicine.rule.UNREGISTERED",
  "medicine.rule.UNNAMED",
  "medicine.rule.PROHIBITED_GIVEN",
  "health.medicine.title",
  "health.medicine.loading",
  "health.medicine.failed",
  "health.medicine.failedReason",
  "health.medicine.holdUntil",
  "health.medicine.holdBasis",
  "health.medicine.noHold",
  "health.medicine.unregistered",
  "health.medicine.unnamed",
  "health.medicine.unnamedNoTick",
  "health.medicine.archivedMatch",
  "health.medicine.archivedMatchNoHold",
  "health.medicine.antiCoccidialUnknown",
  "health.medicine.noMedicine",
  "health.medicine.noMedicineHint",
  "health.medicine.courseDays",
  "health.medicine.courseDaysHint",
  "health.medicine.amproliumHint",
  "health.medicine.authority",
  "health.medicine.authorityHint",
  "health.medicine.doseDayTitle",
  "health.medicine.doseDayOn",
  "health.medicine.doseDayToday",
  "health.medicine.doseDayHint",
  "health.medicine.doseDayTooLate",
  "health.medicine.prohibitedTitle",
  "health.medicine.prohibitedGiven",
  "health.medicine.prohibitedMisread",
  "health.medicine.prohibitedOwnRecord",
  "health.medicine.alternativesTitle",
  "health.medicine.cautionsTitle",
  "health.medicine.everyGoat",
  "health.medicine.caution.salicylanilideRepeat",
  "health.medicine.caution.salicylanilideTwice",
  "health.medicine.caution.salicylanilideCourse",
  "health.medicine.caution.closantelYearlyLimit",
  "health.medicine.caution.albendazoleFemale",
  "health.medicine.caution.levamisoleLatePregnancy",
  "health.medicine.caution.levamisoleLateCourse",
  "health.medicine.caution.levamisoleLateBucket",
  "health.medicine.caution.levamisoleWithOrganophosphate",
  "health.medicine.caution.organophosphate",
  "health.medicine.caution.nonPyrethroid",
  "health.medicine.caution.bakridWithdrawal",
  "health.medicine.caution.bakridTypedHold",
  "health.medicine.caution.doubleDose",
  "health.medicine.caution.doubleDoseDay",
  "health.medicine.choice.omit",
  "health.medicine.choice.keepOnly",
  "health.medicine.choice.leaveOut",
  "health.medicine.choice.ownFirst",
  "health.medicine.choice.givenAnyway",
  "health.medicine.choice.keepDate",
  "health.medicine.choice.tickAll",
  "health.medicine.note.saleStockPair",
  "health.medicine.note.singleDrenchGroup",
  "health.medicine.dose.band",
  "health.medicine.dose.own",
  "health.medicine.dose.mgOnly",
  "health.medicine.dose.weighFirst",
  "health.medicine.dose.byLabel",
  "health.medicine.dose.fromList",
  "health.medicine.dose.noAlbendazole",
  "health.medicine.dose.doubleDose",
  "health.medicine.dose.givenEarlier",
  "health.medicine.dose.dilute",
  "health.medicine.dose.strength",
  "health.medicine.pairsTitle",
  "health.medicine.pair.saleStock",
  "health.medicine.pair.other",
  "health.medicine.scoursNote",
  "health.medicine.manure",
  "health.medicine.testDip",
  "health.medicine.fmd",
  "health.medicine.rowsTitle",
  "health.medicine.row",
  "health.medicine.rowNoHold",
  "health.medicine.leftOutNote",
  "health.medicine.leftOutPlainNote",
  "health.medicine.leftOutList",
  "health.medicine.putBack",
  "health.medicine.givenEditor",
  "health.medicine.givenEditorLeaveOut",
  "health.medicine.givenEditorLastProduct",
  "health.medicine.vaccineEveryGoat",
  "health.medicine.procedureTitle",
  "health.medicine.cautionProcedureTitle",
  "health.medicine.prohibitedProcedureTitle",
  "health.medicine.acaricideTitle",
  "health.medicine.manureTitle",
  "health.medicine.pickerLabel",
  "health.medicine.pickerHint",
  "health.medicine.pickerEmpty",
  "health.medicine.pickerAdd",
  "health.medicine.suggest",
  "health.medicine.headerLink",
  "health.medicine.procedure.step1",
  "health.medicine.procedure.step2",
  "health.medicine.procedure.step3",
  "health.medicine.procedure.step4",
  "health.medicine.procedure.step5",
  "health.medicine.procedure.step6",
  "health.medicine.procedure.step7",
  "health.medicine.procedure.step8",
  "health.medicine.procedure.step9",
  "health.medicine.procedure.step10",
  "health.medicine.cautionProcedure.step1",
  "health.medicine.cautionProcedure.step2",
  "health.medicine.cautionProcedure.step3",
  "health.medicine.cautionProcedure.step4",
  "health.medicine.prohibited.step1",
  "health.medicine.prohibited.step2",
  "health.medicine.prohibited.step3",
  "health.medicine.prohibited.step4",
  "health.medicine.acaricide.step1",
  "health.medicine.acaricide.step2",
  "health.medicine.acaricide.step3",
  "health.medicine.acaricide.step4",
  "health.medicine.acaricide.step5",
  "health.medicine.acaricide.step6",
  "health.medicine.acaricide.step7",
  "health.medicine.acaricide.step8",
  "health.medicine.manure.step1",
  "health.medicine.manure.step2",
  "health.medicine.manure.step3",
  "medicines.procedure.step1",
  "medicines.procedure.step2",
  "medicines.procedure.step3",
  "medicines.procedure.step4",
  "medicines.procedure.step5",
  "medicines.procedure.step6",
  "animalDetail.statusDialog.saleHolds.step1",
  "animalDetail.statusDialog.saleHolds.step2",
  "animalDetail.statusDialog.saleHolds.step3",
  "animalDetail.statusDialog.saleHolds.step4",
  "medicines.title",
  "medicines.description",
  "medicines.add",
  "medicines.showArchived",
  "medicines.archivedBadge",
  "medicines.archive",
  "medicines.archived",
  "medicines.saved",
  "medicines.empty",
  "medicines.emptyHint",
  "medicines.loadFailed",
  "medicines.readOnly",
  "medicines.column.name",
  "medicines.column.kind",
  "medicines.column.ingredients",
  "medicines.column.hold",
  "medicines.kind.MEDICINE",
  "medicines.kind.VACCINE",
  "medicines.holdDays",
  "medicines.noHold",
  "medicines.longNudge",
  "medicines.strengthPercent",
  "medicines.dialog.title",
  "medicines.dialog.name",
  "medicines.dialog.kind",
  "medicines.dialog.route",
  "medicines.dialog.composition",
  "medicines.dialog.ingredients",
  "medicines.dialog.strength",
  "medicines.dialog.strengthHint",
  "medicines.dialog.banned",
  "medicines.dialog.goatDays",
  "medicines.dialog.nil",
  "medicines.dialog.nilRequired",
  "medicines.dialog.longestDays",
  "medicines.dialog.programmes",
  "medicines.dialog.notes",
  "medicines.dialog.save",
  "medicines.reference.title",
  "medicines.reference.refused",
  "medicines.reference.withdrawal",
  "medicines.reference.dose",
  "medicines.reference.rules",
  "medicines.reference.pairs",
  "medicines.reference.youngKid",
  "medicines.procedureTitle",
  "animalDetail.statusDialog.withdrawalHold",
  "animalDetail.statusDialog.fmdBlemish",
  "animalDetail.statusDialog.saleHoldsTitle",
  "animalDetail.statusDialog.saleCheckLoading",
  "animalDetail.statusDialog.saleCheckFailed",
  "tasks.recordTreatment",
  "tasks.recordTreatmentHint",
  "worker.recordTreatment",
  "health.log.authority",
  "health.log.course",
  "health.log.dosedOn",
  "health.log.manure",
  "health.log.productsGiven",
  "health.log.productsLeftOut",
  "health.log.noMedicine",
  "health.log.marks",
  "health.log.markKind.SALICYLANILIDE_REPEAT",
  "health.log.markKind.CLOSANTEL_YEARLY_LIMIT",
  "health.log.markKind.ALBENDAZOLE_FEMALE",
  "health.log.markKind.LEVAMISOLE_LATE_PREGNANCY",
  "health.log.markKind.LEVAMISOLE_WITH_ORGANOPHOSPHATE",
  "health.log.markKind.ORGANOPHOSPHATE",
  "health.log.markKind.NON_PYRETHROID_ACARICIDE",
  "health.log.markKind.BAKRID_WITHDRAWAL",
  "health.log.markKind.DOUBLE_DOSE",
  "health.log.markKind.PROHIBITED_GIVEN",
  "doc.title.medicines",
  // medicine-fu-01: the new substances and classes, the prescription and
  // reserve blocks, the tick question and the farm's tick drug, the tick
  // fever note, the save toasts, the log's prescription and dose lines, the
  // Medicines page's prescriptions, floors and tick checks, the recheck page
  // and its procedure (P8), the boards' ticks hint and the tablet's link.
  "medicine.substance.fenvalerate",
  "medicine.substance.permethrin",
  "medicine.substance.fipronil",
  "medicine.substance.amoxicillin",
  "medicine.substance.ampicillin",
  "medicine.substance.cloxacillin",
  "medicine.substance.doxycycline",
  "medicine.substance.chlortetracycline",
  "medicine.substance.tetracycline",
  "medicine.substance.florfenicol",
  "medicine.substance.lincomycin",
  "medicine.substance.tilmicosin",
  "medicine.substance.tulathromycin",
  "medicine.substance.aminoglycoside",
  "medicine.substance.sulphonamide",
  "medicine.substance.quinolone",
  "medicine.substance.cephalosporin",
  "medicine.substance.cefalexin",
  "medicine.substance.clavulanate",
  "medicine.substance.sulbactam",
  "medicine.substance.tazobactam",
  "medicine.substance.buparvaquone",
  "medicine.substance.diminazene",
  "medicine.substance.imidocarb",
  "medicine.substance.ureidopenicillin",
  "medicine.substance.ceftaroline",
  "medicine.substance.carbapenem",
  "medicine.substance.monobactam",
  "medicine.substance.lipopeptide",
  "medicine.substance.oxazolidinone",
  "medicine.substance.fidaxomicin",
  "medicine.substance.plazomicin",
  "medicine.substance.glycylcycline",
  "medicine.substance.antiviral",
  "medicine.substance.nitazoxanide",
  "medicine.substance.diclofenac",
  "medicine.substance.aceclofenac",
  "medicine.substance.ketoprofen",
  "medicine.substance.nimesulide",
  "medicine.class.TICK_FEVER",
  "medicine.class.BETA_LACTAMASE_INHIBITOR",
  "medicine.class.PHENYLPYRAZOLE",
  "health.medicine.caution.bakridAntibiotic",
  "health.medicine.caution.bakridDrench",
  "health.medicine.caution.nonPyrethroidAmitraz",
  "health.medicine.caution.acaricideFailed",
  "health.medicine.caution.acaricideFailedPyrethroid",
  "health.medicine.caution.acaricideFailedVet",
  "health.medicine.caution.tickFailure",
  "health.medicine.caution.imidocarbSameDay",
  "health.medicine.caution.tickFeverPregnancy",
  "health.medicine.caution.goatFatal",
  "health.medicine.prescriptionTitle",
  "health.medicine.prescriptionRef",
  "health.medicine.prescriptionVet",
  "health.medicine.prescriptionProhibited",
  "health.medicine.reserveTitle",
  "health.medicine.justification.CULTURE",
  "health.medicine.justification.VET_REASON",
  "health.medicine.justificationText",
  "health.medicine.cultureOnly.CATEGORY_A",
  "health.medicine.cultureOnly.BAKRID_LOT",
  "health.medicine.prescriptionMissing",
  "health.medicine.prescriptionMissingHint",
  "health.medicine.tick.title",
  "health.medicine.tick.question",
  "health.medicine.tick.answer.COUNTED",
  "health.medicine.tick.answer.NOT_COUNTED",
  "health.medicine.tick.answer.NO_TICKS",
  "health.medicine.tick.answer.TEST_DIP",
  "health.medicine.tick.rows",
  "health.medicine.tick.goat",
  "health.medicine.tick.pickGoat",
  "health.medicine.tick.count",
  "health.medicine.tick.countHint",
  "health.medicine.tick.ineligible.LATE_PREGNANT",
  "health.medicine.tick.ineligible.RECENTLY_TREATED",
  "health.medicine.tick.recheck",
  "health.medicine.tick.late",
  "health.medicine.tick.sameTreatment",
  "health.medicine.tick.spotOnly",
  "health.medicine.tickDrug.PYRETHROID",
  "health.medicine.tickDrug.AMITRAZ",
  "health.medicine.tickDrug.VET",
  "health.medicine.tickFeverNote",
  "health.medicine.toast.sprayMark",
  "health.medicine.toast.sprayMarkMixed",
  "health.medicine.toast.tickRecheckDue",
  "health.log.markKind.ACARICIDE_FAILED",
  "health.log.markKind.IMIDOCARB_SAME_DAY",
  "health.log.markKind.TICK_FEVER_PREGNANCY",
  "health.log.markKind.GOAT_FATAL",
  "health.log.prescription",
  "health.log.justification.CULTURE",
  "health.log.justification.VET_REASON",
  "health.log.prescriptionMissing",
  "health.log.prescriptionSeller",
  "health.log.dose",
  "health.log.doseBand",
  "health.log.doseOwn",
  "health.log.doseAmount",
  "health.log.doseAmountMg",
  "health.log.doseDiluted",
  "medicines.reference.prescriptionTitle",
  "medicines.reference.category.A",
  "medicines.reference.category.B",
  "medicines.reference.category.C",
  "medicines.reference.category.D",
  "medicines.reference.floorsTitle",
  "medicines.reference.floor",
  "medicines.tickDrugTitle",
  "medicines.tickFailure",
  "medicines.tickChecks.title",
  "medicines.tickChecks.empty",
  "medicines.tickChecks.loadFailed",
  "medicines.tickChecks.column.pen",
  "medicines.tickChecks.column.treated",
  "medicines.tickChecks.column.drugs",
  "medicines.tickChecks.column.answer",
  "medicines.tickChecks.column.result",
  "medicines.tickChecks.open",
  "tasks.recordTreatmentHintTicks",
  "worker.recordTickCount",
  "tickCheck.procedure.step1",
  "tickCheck.procedure.step2",
  "tickCheck.procedure.step3",
  "tickCheck.procedure.step4",
  "tickCheck.procedure.step5",
  "tickCheck.title",
  "tickCheck.description",
  "tickCheck.summary",
  "tickCheck.batch",
  "tickCheck.window.NOT_YET",
  "tickCheck.window.OPEN",
  "tickCheck.window.CLOSED",
  "tickCheck.procedureTitle",
  "tickCheck.goatsTitle",
  "tickCheck.column.goat",
  "tickCheck.column.before",
  "tickCheck.column.now",
  "tickCheck.departed",
  "tickCheck.countFor",
  "tickCheck.countedOn",
  "tickCheck.pickTitle",
  "tickCheck.save",
  "tickCheck.saved",
  "tickCheck.confirmTitle",
  "tickCheck.confirmBody",
  "tickCheck.confirmGoat",
  "tickCheck.applicationQuestion",
  "tickCheck.applicationYes",
  "tickCheck.applicationNo",
  "tickCheck.confirmSave",
  "tickCheck.result.WORKED",
  "tickCheck.result.WORKED_NONE",
  "tickCheck.result.FAILED",
  "tickCheck.unclear.RETREATED",
  "tickCheck.unclear.GOAT_NOT_COUNTED",
  "tickCheck.unclear.NONE_LEFT",
  "tickCheck.unclear.NO_BEFORE_COUNT",
  "tickCheck.unclear.FEW_TICKS",
  "tickCheck.unclear.APPLICATION",
  "tickCheck.noRecheck",
  "tickCheck.voided",
  "tickCheck.skipped",
  "tickCheck.readOnly",
  "tickCheck.cannotRecheck",
  "tickCheck.correctTitle",
  "tickCheck.correctReason",
  "tickCheck.correctReplace",
  "tickCheck.correctSave",
  "tickCheck.corrected",
  "tickCheck.audit",
  "tickCheck.loadFailed",
  "tickCheck.back",
  "tickCheck.drug.PYRETHROID",
  "tickCheck.drug.AMITRAZ",
  "tickCheck.drug.VET",
  "tickCheck.pending",
  "tickCheck.voidedShort",
  "tickCheck.resultShort.WORKED",
  "tickCheck.resultShort.FAILED",
  "tickCheck.resultShort.UNCLEAR",
  "health.medicine.procedure.step11",
  "health.medicine.procedure.step12",
  "health.medicine.procedure.step13",
  "health.medicine.acaricide.step9",
  "health.medicine.acaricide.step10",
  "health.medicine.acaricide.step11",
  // herd-round-deferrals-and-spacing: the health page's 'Before you vaccinate'
  // steps, the reason and owed day beside each goat the one deferral rule
  // leaves out of a vaccine, the 'Not fit today' panel, and the review's
  // left-out list with its 'Vaccinated anyway' tick. The herd-round panel's
  // strings (health.round.*) and the owed-doses and vet duties (taskGen.*) are
  // in their own sections, its refusals in NATIVE_REVIEW_REFUSAL_KEYS; the
  // four drench-gap warnings it reworded are in health-08-worm-checks' rows
  // above, flagged again. Before te-fu-03's block, whose place at the end of
  // this list its own test pins.
  "health.vaxGuide.title",
  "health.vaxGuide.step1",
  "health.vaxGuide.reason.diseaseHold",
  "health.vaxGuide.reason.mayBeInKid",
  "health.vaxGuide.reason.nearKidding",
  "health.vaxGuide.reason.earlyPregnancy",
  "health.vaxGuide.reason.bakridLot",
  "health.vaxGuide.reason.spacing",
  "health.vaxGuide.reason.marketReady",
  "health.vaxGuide.reason.notFit",
  "health.vaxGuide.step2",
  "health.vaxGuide.step3",
  "health.vaxGuide.step4",
  "health.vaxGuide.step4Drench",
  "health.vaxGuide.step4Fever",
  "health.vaxGuide.step4Other",
  "health.vaxGuide.step5",
  "health.vaxGuide.step6",
  "health.deferral.diseaseHold",
  "health.deferral.diseaseHoldNoDetail",
  "health.deferral.inContact",
  "health.deferral.nearTerm",
  "health.deferral.kidded",
  "health.deferral.aborted",
  "health.deferral.kiddingPen",
  "health.deferral.bakridFmd",
  "health.deferral.bakridVaccine",
  "health.deferral.marketReady",
  "health.deferral.pprLate",
  "health.deferral.pprPossible",
  "health.deferral.livePossible",
  "health.deferral.livePossibleUnnamed",
  "health.deferral.pprDayUnknown",
  "health.deferral.early",
  "health.deferral.spacingDose",
  "health.deferral.spacingListed",
  "health.deferral.fitness",
  "health.deferral.unknown",
  "health.deferral.owedFrom",
  "health.deferral.owedFromEstimated",
  "health.deferral.owedWhenEnds",
  "health.deferral.line",
  "health.deferral.anyVaccine",
  "health.fitness.legend",
  "health.fitness.sign.FAMACHA_4_5",
  "health.fitness.sign.BOTTLE_JAW",
  "health.fitness.sign.BCS_UNDER_2",
  "health.fitness.sign.FEVER",
  "health.fitness.sign.ILL",
  "health.fitness.temperature",
  "health.fitness.mark",
  "health.fitness.markCount",
  "health.fitness.markCountOne",
  "health.fitness.done",
  "health.fitness.doneKilledOnly",
  "health.fitness.vetReview",
  "health.fitness.feverWithSigns",
  "health.fitness.pickGoats",
  "health.fitness.goat",
  "health.fitness.void",
  "health.fitness.voidReason",
  "health.fitness.voided",
  // herd-round-deferrals-and-spacing repair 1: the Not-fit panel's open
  // marks and its temperature check.
  "health.fitness.openMarks",
  "health.fitness.openMark",
  "health.fitness.temperatureRange",
  "health.form.deferredHeading",
  "health.form.vaccinatedAnyway",
  "health.form.vaccinatedAnywayHint",
  "health.form.vaccineDeferralWarning",
  "health.form.alreadyDosedOrDeferredAll",
  // herd-round-deferrals-and-spacing verification round 2: the duty board's
  // skip dialog says what skipping a vaccine list does to its left-out goats.
  "tasks.skip.vaccineRoundHint",
  "tasks.skip.owedRoundHint",
  // dated-repeats-and-young-stock-guards: the kids' second-dose season's
  // reason bullet and deferral line, and a kid's FMD moved to next month's
  // kids' round by an ET step (health.vaxGuide.reason.spacing, changed here,
  // keeps its row above). Its two duty titles are in the duty titles
  // section. Before te-fu-03's block, whose place its own test pins.
  "health.vaxGuide.reason.secondDoseSeason",
  "health.deferral.spacingMonthDose",
  "health.deferral.spacingMonthListed",
  "health.deferral.spacingMonthHold",
  "health.deferral.secondDoseSeason",
  // dated-repeats-and-young-stock-guards: the health form's farm-protocol ET
  // date hints, the first-vaccinations round's typed-date warning, the FMD
  // less than a week from an ET or tetanus record, and the log's labels for
  // the next-due authorities the server writes.
  "health.form.etProtocolNextDueHintFinisher",
  "health.form.etProtocolNextDueHintGrower",
  "health.form.etProtocolNextDueHintEarlyCourse",
  "health.form.etProtocolNextDuePenHint",
  "health.form.firstDoseRoundNextDueWarning",
  "health.form.fmdNearClostridialOne",
  "health.form.fmdNearClostridialPen",
  "health.form.fmdNearClostridialPenOne",
  "health.log.nextDueAuthority.finisherEt",
  "health.log.nextDueAuthority.growerEt",
  "health.log.nextDueAuthority.kidEarlyEt",
  // dated-repeats-and-young-stock-guards repair 1: a Bakrid sale male's FMD
  // first in the week before his 60 days without FMD (two deferral lines),
  // the FMD record's warning of a clostridial dose just after it, and the
  // split live-dose warning (PPR and goat pox in one handling or 4 weeks
  // apart). Before te-fu-03's block, whose place its own test pins.
  "health.deferral.spacingFmdFirstDose",
  "health.deferral.spacingFmdFirstDue",
  "health.form.clostridialAfterFmdOne",
  "health.form.clostridialAfterFmdPen",
  "health.form.clostridialAfterFmdPenOne",
  "health.form.liveDoseNearOne",
  "health.form.liveDoseNearPen",
  "health.form.liveDoseNearPenOne",
  // herd-vaccines-01-cadence (pa-23 part 1): 'Before you vaccinate' in the
  // order of work (step 5's seven handling bullets, the hour's watch while
  // recording, the owed lists and camps, the reminder under the title) and
  // every seeded programme's timing note. Before te-fu-03's block, whose
  // place its own test pins. Its titles are in the duty titles and its round
  // line (health.round.programmeNote) in the herd rounds.
  "health.vaxGuide.step5Cold",
  "health.vaxGuide.step5Live",
  "health.vaxGuide.step5Needle",
  "health.vaxGuide.step5Site",
  "health.vaxGuide.step5Dose",
  "health.vaxGuide.step5Sharps",
  "health.vaxGuide.step5NeedleStick",
  "health.vaxGuide.step7",
  "health.vaxGuide.step8",
  "health.vaxGuide.reminder",
  "tasks.skip.firstRoundHint",
  "health.programmeNote.fmd",
  "health.programmeNote.ppr",
  "health.programmeNote.enterotoxaemia_et",
  "health.programmeNote.haemorrhagic_septicaemia_hs",
  "health.programmeNote.goat_pox",
  "health.programmeNote.black_quarter",
  "health.programmeNote.johne_s_disease",
  "health.programmeNote.anthrax",
  "health.programmeNote.ccpp",
  "health.programmeNote.tetanus_tt",
  "health.programmeNote.et_tt_pre_kidding",
  "health.programmeNote.deworming",
  "health.programmeNote.anti_coccidial_drench",
  // quarantine-v2 (round A): a quarantine step's review (who its list leaves
  // out, an earlier drench kept and marked, a booster's dose from another
  // list, the 'not drinking' tick), the seller's card, a one-vaccine ET + TT
  // record, the two new deferral reasons and their guide bullets. Before
  // te-fu-03's block, whose place its own test pins.
  "health.review.notListedHeading",
  "health.review.notListedBelowAge",
  "health.review.notListedNotApplicable",
  "health.review.notListedBelowDrenchAge",
  "health.review.notListedFullDrench",
  "health.review.notListedBoosterNotDue",
  "health.review.notListedNoFirstDose",
  "health.review.notListedCourseComplete",
  "health.review.notListedOther",
  "health.review.drenchMarked",
  "health.review.drenchMarkedProduct",
  "health.review.boosterMarked",
  "health.review.drenchLater",
  "health.form.sellerCardSeen",
  "health.form.sellerHistoryOnly",
  "health.form.componentsPartialHint",
  "health.validation.componentsOne",
  "health.deferral.quarantineDrench",
  "health.deferral.quarantineDrenchDose",
  "health.deferral.quarantineDrenchListed",
  "health.deferral.quarantineDrenchOwed",
  "health.deferral.releasedToday",
  "health.vaxGuide.reason.quarantineDrench",
  "health.vaxGuide.reason.releasedToday",
  // quarantine-v2 round B: the arrival check, the samples and results page,
  // the batch page, the words for findings, signs, tests, results and bars,
  // and the duty's record links. Before te-fu-03's block, whose place its own
  // test pins.
  "quarantine.finding.ORF",
  "quarantine.finding.ABSCESS",
  "quarantine.finding.LAMENESS",
  "quarantine.finding.FOOT_ROT",
  "quarantine.finding.ITCHY_CRUSTED",
  "quarantine.finding.TICKS",
  "quarantine.finding.LICE",
  "quarantine.finding.PALE",
  "quarantine.finding.ORCHITIS",
  "quarantine.sign.COUGH",
  "quarantine.sign.FAST_BREATHING",
  "quarantine.sign.NASAL_DISCHARGE",
  "quarantine.sign.EYE_DISCHARGE",
  "quarantine.sign.MOUTH_SORES",
  "quarantine.sign.DIARRHOEA",
  "quarantine.sign.POX_LESIONS",
  "quarantine.sign.FOOT_BLISTERS",
  "quarantine.bar.BRUCELLOSIS_POSITIVE",
  "quarantine.bar.JOHNES_POSITIVE",
  "quarantine.bar.JOHNES_REACTOR",
  "quarantine.bar.CCPP_CARRIER",
  "quarantine.bar.EGGS_AFTER_REDRENCH",
  "quarantine.bar.MEAT_ONLY_LITTER",
  "quarantine.bar.INVESTIGATION_OPEN",
  "quarantine.bar.SIRE_RBPT_REQUIRED",
  "quarantine.clearance.VET_NOTE",
  "quarantine.clearance.LAB_RESULT",
  "quarantine.clearance.AHD_NOTE",
  "labTest.test.FEC",
  "labTest.test.RBPT",
  "labTest.test.IELISA",
  "labTest.test.CFT",
  "labTest.test.JOHNES_PCR",
  "labTest.test.JOHNES_ELISA",
  "labTest.test.BLOOD_SMEAR",
  "labTest.test.SKIN_SCRAPING",
  "labTest.test.PREGNANCY_SCAN",
  "labTest.kind.FEC_POOLED",
  "labTest.kind.FEC",
  "labTest.kind.SERUM",
  "labTest.kind.JOHNES_FAECES",
  "labTest.kind.BLOOD_SMEAR",
  "labTest.kind.SKIN_SCRAPING",
  "labTest.kind.PREGNANCY_SCAN",
  "labTest.result.POSITIVE",
  "labTest.result.NEGATIVE",
  "labTest.result.INCONCLUSIVE",
  "labTest.result.SAMPLE_FAILED",
  "labTest.result.PREGNANT",
  "labTest.result.OPEN",
  "labTest.result.NOT_SURE",
  "labTest.route.TRANSRECTAL",
  "labTest.route.TRANSABDOMINAL",
  "labTest.method.MCMASTER",
  "labTest.method.MINI_FLOTAC",
  "labTest.method.FLOTAC",
  "labTest.method.WISCONSIN",
  "labTest.page.title",
  "labTest.page.description",
  "labTest.page.notFound",
  "labTest.page.asks",
  "labTest.page.noAsks",
  "labTest.page.goat",
  "labTest.page.pooled",
  "labTest.page.poolPick",
  "labTest.page.kind",
  "labTest.page.tests",
  "labTest.page.pot",
  "labTest.page.noSample",
  "labTest.page.noSampleReason",
  "labTest.page.frozen",
  "labTest.page.sampledOn",
  "labTest.page.sexesApart",
  "labTest.page.sexesApartRequired",
  "labTest.page.save",
  "labTest.page.saved",
  "labTest.page.recorded",
  "labTest.page.noneRecorded",
  "labTest.page.enterResult",
  "labTest.page.result",
  "labTest.page.resultedOn",
  "labTest.page.method",
  "labTest.page.factor",
  "labTest.page.eggsCounted",
  "labTest.page.strongyle",
  "labTest.page.nematodirus",
  "labTest.page.trichuris",
  "labTest.page.moniezia",
  "labTest.page.sedimentation",
  "labTest.page.fasciola",
  "labTest.page.amphistome",
  "labTest.page.opg",
  "labTest.page.opgRule",
  "labTest.page.route",
  "labTest.page.gestationDay",
  "labTest.page.kidCount",
  "labTest.page.labReference",
  "labTest.page.note",
  "labTest.page.saveResult",
  "labTest.page.resultSaved",
  "labTest.page.void",
  "labTest.page.voidReason",
  "labTest.page.voidConfirm",
  "labTest.page.voidedToast",
  "labTest.page.voided",
  "labTest.page.waiting",
  "labTest.page.outcomeNote",
  "labTest.page.closed",
  "quarantine.arrival.title",
  "quarantine.arrival.description",
  "quarantine.arrival.oneBatch",
  "quarantine.arrival.notFound",
  "quarantine.arrival.noGoats",
  "quarantine.arrival.recorded",
  "quarantine.arrival.temperature",
  "quarantine.arrival.recheck",
  "quarantine.arrival.weight",
  "quarantine.arrival.famacha",
  "quarantine.arrival.bcs",
  "quarantine.arrival.age",
  "quarantine.arrival.nursing",
  "quarantine.arrival.latePregnant",
  "quarantine.arrival.signs",
  "quarantine.arrival.findings",
  "quarantine.arrival.footbath",
  "quarantine.arrival.sexesApart",
  "quarantine.arrival.inspectedOn",
  "quarantine.arrival.save",
  "quarantine.arrival.saved",
  "quarantine.arrival.required",
  "quarantine.batch.title",
  "quarantine.batch.description",
  "quarantine.batch.goats",
  "quarantine.batch.ageUnknown",
  "quarantine.batch.cohort",
  "quarantine.batch.findings",
  "quarantine.batch.clear",
  "quarantine.batch.cleared",
  "quarantine.batch.clearTitle",
  "quarantine.batch.clearKind",
  "quarantine.batch.clearReference",
  "quarantine.batch.vetName",
  "quarantine.batch.clearSave",
  "quarantine.batch.clearedToast",
  "quarantine.batch.bars",
  "quarantine.batch.investigation",
  "quarantine.batch.samples",
  "quarantine.batch.steps",
  "quarantine.batch.noSteps",
  "quarantine.batch.open",
  "quarantine.batch.arrival",
  "quarantine.batch.recordArrival",
  "quarantine.batch.voidArrival",
  "quarantine.batch.voidReason",
  "quarantine.batch.voidedToast",
  "tasks.recordSamples",
  "tasks.recordArrivalCheck",
  "tasks.recordSamplesHint",
  "tasks.recordArrivalHint",
  "tasks.recordTreatmentHintQuarantine",
  "worker.recordSamples",
  "worker.recordArrivalCheck",
  // quarantine-v2 round B: the status dialog's exit of a slaughter-only goat
  // (the licensed slaughterhouse, the reference, the put-down order).
  "animalDetail.statusDialog.licensedSlaughterhouse",
  "animalDetail.statusDialog.licensedSlaughterhouseHint",
  "animalDetail.statusDialog.removalReference",
  "animalDetail.statusDialog.putDownReference",
  "animalDetail.statusDialog.putDownReferenceHint",
  "animalDetail.validation.removalReferenceTooLong",
  // quarantine-v2 round B, repair 1: the count fields, a sample's floor and
  // void, the smear's organism, the arrival check's Yes/No answers and
  // weight question, the reactor label, a finding awaiting clearance, the
  // day-30 visit's void, the dose line's weight source and the animal page's
  // re-weighed tick. Before te-fu-03's block, whose place its own test pins.
  ...QV2B_R1_EXTRA_KEYS,
  // quarantine-v2 round B, repair 2: the rule under the arrival re-take.
  ...QV2B_R2_EXTRA_KEYS,
  // quarantine-v2 round B, repair 3: the hint under the arrival FAMACHA score,
  // and the pooled dung sample's Fasciola count on the results form.
  ...QV2B_R3_EXTRA_KEYS,
  // quarantine-v2 round B, repair 4: a doe that looked late in pregnancy at
  // the arrival check, on the PPR list and on a tick-fever medicine.
  ...QV2B_R4_EXTRA_KEYS,
  // quarantine-v2 round B, repair 7: the goats left out of a treatment, on the
  // batch page, and taking a wrong one back.
  ...QV2B_R7_EXTRA_KEYS,
  // quarantine-v2 round B, repair 6: the leave-out's own words at the first
  // treatment and at its repeat, an overdue drench, and the confirmation test.
  ...QV2B_R6_EXTRA_KEYS,
  // quarantine-v2 round B, repair 5: "Waiting for the lab", the samples and
  // arrival forms, the batch page's looks, leave-outs and estimates, the void's
  // quarantine duties, the service and pregnancy forms, a bought buck's purpose.
  ...QV2B_R5_EXTRA_KEYS,
  // te-fu-03: the SMS alert class for the kidding watch (a fourth name for
  // it), the range line under every paged list, the purchase review's finance
  // line, and the duty board's verify tab and button, whose word the cleaning
  // note's check must share.
  "team.notifications.class.kidding_watch",
  "pagination.showing",
  "purchases.review.financeEntry",
  "tasks.tab.awaiting",
  "tasks.verify",

];

/** Enum labels outside the duty-category and mortality-cause sections that a
 * cluster put to the reviewer: every code of a kind, or the codes listed. */
export const NATIVE_REVIEW_ENUM_ROWS: readonly { kind: EnumKind; codes?: readonly string[] }[] = [
  // te-fu-03: an animal's status, on the Animals list and its filter, the
  // animal's profile and a herd round's 'left the herd' line; ACTIVE and
  // INACTIVE are also the team register's membership chip.
  { kind: "status" },
  // te-fu-03: the health form's record type and the health log's badge for a
  // deworming, the glossary word the duty chip also says.
  { kind: "eventType", codes: ["DEWORMING"] },
];

/** One thing the reviewer must look at in one row. */
export interface ReviewFlag {
  /** A catalog key, or an enum code as `<kind>.<CODE>` (taskCategory.KIDDING_WATCH). */
  key: string;
  /** Telugu the flagged value still contains. review-packet.test.ts fails
   * once it is gone, so a fixed suspect cannot keep a stale flag. */
  watch?: string;
  /** What to check, in English, quoting the Telugu. */
  note: string;
}

const NEW_DATED_REPEATS =
  "New in dated-repeats-and-young-stock-guards (the booster round's dated repeats, the kids' " +
  "second PPR and goat pox dose at 7 months, and a kid's FMD a month after an ET step); no " +
  "native speaker has read it.";
const CHANGED_DATED_REPEATS =
  "Changed in dated-repeats-and-young-stock-guards; no native speaker has read it.";
const DATED_REPEATS_WORDS =
  "Check 'పిల్లల రౌండ్' (the kids' round) is the word the crew uses for the monthly kids' list, " +
  "and that 'తేదీ ప్రకారం మళ్లీ వేసే డోసు' (a dose given again on its date) is clear.";
const NEW_DATED_REPEATS_REPAIR =
  "New in dated-repeats-and-young-stock-guards repair 1 (a Bakrid sale male's FMD first in the " +
  "week before his 60 days without FMD, the FMD record's warning of an ET, tetanus or Black " +
  "Quarter dose just after it, and PPR and goat pox in one handling or 4 weeks apart); no " +
  "native speaker has read it.";
const CHANGED_DATED_REPEATS_REPAIR =
  "Changed in dated-repeats-and-young-stock-guards repair 1; no native speaker has read it.";
const DATED_REPEATS_REPAIR_WORDS =
  "Check 'బక్రీద్ అమ్మకం మేక' (the Bakrid sale male) matches the Bakrid deferral lines, " +
  "'జబ్బవాపు' (Black Quarter) the programme's name, and that 'ఒకేసారి పట్టుకుని' reads as " +
  "'in one handling' (both vaccines while the goat is held once).";

export const NEW_HV01 =
  "New in herd-vaccines-01-cadence (the 15 December PPR and goat pox rounds, the 1 May ET " +
  "round, a farm's first PPR and goat pox rounds, 'Before you vaccinate' in the order of work " +
  "and each vaccine's timing note); no native speaker has read it.";
export const CHANGED_HV01 = "Changed in herd-vaccines-01-cadence; no native speaker has read it.";
/** quarantine-v2 (round A): the protocol core's duties, lists and catch-ups. */
export const NEW_QV2 =
  "New in quarantine-v2 round A (the quarantine protocol v2: its day-1 to day-45 steps, the " +
  "goat lists and catch-ups, the drench spacing and the release day); no native speaker has read it.";
export const CHANGED_QV2 = "Changed in quarantine-v2 round A (the quarantine protocol v2); no native speaker has read it.";
/** quarantine-v2 round B: the results, the arrival check's findings, the
 *  brucellosis and Johne's chains and the breeding bars. */
export const NEW_QV2B =
  "New in quarantine-v2 round B (the arrival check and its findings, samples and results, the " +
  "skin, mange and tick-fever steps, the brucellosis and Johne's chains and the breeding bars); " +
  "no native speaker has read it.";
/** Round B's rows the packet flags (the duty titles, the refusals and the other keys). */
export const QV2B_KEYS: readonly MessageKey[] = [
  "taskGen.quarantine_skin_treatment",
  "taskGen.quarantine_skin_repeat",
  "taskGen.quarantine_skin_repeat_late",
  "taskGen.quarantine_skin_scraping",
  "taskGen.quarantine_mange_treatment",
  "taskGen.quarantine_mange_repeat",
  "taskGen.quarantine_blood_smear",
  "taskGen.quarantine_tick_fever_treatment",
  "taskGen.quarantine_redrench_counts",
  "taskGen.quarantine_count_catch_up",
  "taskGen.quarantine_resample",
  "taskGen.quarantine_rescan",
  "taskGen.quarantine_brucellosis_rbpt",
  "taskGen.quarantine_brucellosis_confirm",
  "taskGen.quarantine_brucellosis_reconfirm",
  "taskGen.quarantine_brucellosis_retest",
  "taskGen.quarantine_johnes_retest",
  "taskGen.quarantine_fever_vet",
  "taskGen.quarantine_fever_vet_signs",
  "taskGen.quarantine_finding_vet",
  "taskGen.brucellosis_isolate",
  "taskGen.brucellosis_dvo_report",
  "taskGen.brucellosis_home_herd_test",
  "taskGen.johnes_report",
  "taskGen.johnes_segregate",
  "taskGen.johnes_segregate_reactor",
  "taskGen.johnes_source_goats",
  "taskGen.herd_test_sample",
  "taskGen.quarantine_scan_review",
  "taskGen.quarantine_scan_review_open",
  "taskGen.quarantine_scan_review_conflict",
  "taskGen.quarantine_record_pregnancy_owner",
  "taskGen.quarantine_mange_vet_review",
  "taskGen.quarantine_separate_male",
  "serverErrors.treatmentRecordRequired",
  "serverErrors.breedingBarred",
  "serverErrors.slaughterOnly.LIVE_SALE",
  "serverErrors.slaughterOnly.DESTINATION_REQUIRED",
  "serverErrors.slaughterOnly.PREGNANT",
  "serverErrors.slaughterOnly.KID_UNDER_3_MONTHS",
  "serverErrors.slaughterOnly.PUT_DOWN_PREGNANT",
  "serverErrors.slaughterOnly.PUT_DOWN_KID_UNDER_3_MONTHS",
  "quarantine.finding.ORF",
  "quarantine.finding.ABSCESS",
  "quarantine.finding.LAMENESS",
  "quarantine.finding.FOOT_ROT",
  "quarantine.finding.ITCHY_CRUSTED",
  "quarantine.finding.TICKS",
  "quarantine.finding.LICE",
  "quarantine.finding.PALE",
  "quarantine.finding.ORCHITIS",
  "quarantine.sign.COUGH",
  "quarantine.sign.FAST_BREATHING",
  "quarantine.sign.NASAL_DISCHARGE",
  "quarantine.sign.EYE_DISCHARGE",
  "quarantine.sign.MOUTH_SORES",
  "quarantine.sign.DIARRHOEA",
  "quarantine.sign.POX_LESIONS",
  "quarantine.sign.FOOT_BLISTERS",
  "quarantine.bar.BRUCELLOSIS_POSITIVE",
  "quarantine.bar.JOHNES_POSITIVE",
  "quarantine.bar.JOHNES_REACTOR",
  "quarantine.bar.CCPP_CARRIER",
  "quarantine.bar.EGGS_AFTER_REDRENCH",
  "quarantine.bar.MEAT_ONLY_LITTER",
  "quarantine.bar.INVESTIGATION_OPEN",
  "quarantine.bar.SIRE_RBPT_REQUIRED",
  "quarantine.clearance.VET_NOTE",
  "quarantine.clearance.LAB_RESULT",
  "quarantine.clearance.AHD_NOTE",
  "labTest.test.FEC",
  "labTest.test.RBPT",
  "labTest.test.IELISA",
  "labTest.test.CFT",
  "labTest.test.JOHNES_PCR",
  "labTest.test.JOHNES_ELISA",
  "labTest.test.BLOOD_SMEAR",
  "labTest.test.SKIN_SCRAPING",
  "labTest.test.PREGNANCY_SCAN",
  "labTest.kind.FEC_POOLED",
  "labTest.kind.FEC",
  "labTest.kind.SERUM",
  "labTest.kind.JOHNES_FAECES",
  "labTest.kind.BLOOD_SMEAR",
  "labTest.kind.SKIN_SCRAPING",
  "labTest.kind.PREGNANCY_SCAN",
  "labTest.result.POSITIVE",
  "labTest.result.NEGATIVE",
  "labTest.result.INCONCLUSIVE",
  "labTest.result.SAMPLE_FAILED",
  "labTest.result.PREGNANT",
  "labTest.result.OPEN",
  "labTest.result.NOT_SURE",
  "labTest.route.TRANSRECTAL",
  "labTest.route.TRANSABDOMINAL",
  "labTest.method.MCMASTER",
  "labTest.method.MINI_FLOTAC",
  "labTest.method.FLOTAC",
  "labTest.method.WISCONSIN",
  "labTest.page.title",
  "labTest.page.description",
  "labTest.page.notFound",
  "labTest.page.asks",
  "labTest.page.noAsks",
  "labTest.page.goat",
  "labTest.page.pooled",
  "labTest.page.poolPick",
  "labTest.page.kind",
  "labTest.page.tests",
  "labTest.page.pot",
  "labTest.page.noSample",
  "labTest.page.noSampleReason",
  "labTest.page.frozen",
  "labTest.page.sampledOn",
  "labTest.page.sexesApart",
  "labTest.page.sexesApartRequired",
  "labTest.page.save",
  "labTest.page.saved",
  "labTest.page.recorded",
  "labTest.page.noneRecorded",
  "labTest.page.enterResult",
  "labTest.page.result",
  "labTest.page.resultedOn",
  "labTest.page.method",
  "labTest.page.factor",
  "labTest.page.eggsCounted",
  "labTest.page.strongyle",
  "labTest.page.nematodirus",
  "labTest.page.trichuris",
  "labTest.page.moniezia",
  "labTest.page.sedimentation",
  "labTest.page.fasciola",
  "labTest.page.amphistome",
  "labTest.page.opg",
  "labTest.page.opgRule",
  "labTest.page.route",
  "labTest.page.gestationDay",
  "labTest.page.kidCount",
  "labTest.page.labReference",
  "labTest.page.note",
  "labTest.page.saveResult",
  "labTest.page.resultSaved",
  "labTest.page.void",
  "labTest.page.voidReason",
  "labTest.page.voidConfirm",
  "labTest.page.voidedToast",
  "labTest.page.voided",
  "labTest.page.waiting",
  "labTest.page.outcomeNote",
  "labTest.page.closed",
  "quarantine.arrival.title",
  "quarantine.arrival.description",
  "quarantine.arrival.oneBatch",
  "quarantine.arrival.notFound",
  "quarantine.arrival.noGoats",
  "quarantine.arrival.recorded",
  "quarantine.arrival.temperature",
  "quarantine.arrival.recheck",
  "quarantine.arrival.weight",
  "quarantine.arrival.famacha",
  "quarantine.arrival.bcs",
  "quarantine.arrival.age",
  "quarantine.arrival.nursing",
  "quarantine.arrival.latePregnant",
  "quarantine.arrival.signs",
  "quarantine.arrival.findings",
  "quarantine.arrival.footbath",
  "quarantine.arrival.sexesApart",
  "quarantine.arrival.inspectedOn",
  "quarantine.arrival.save",
  "quarantine.arrival.saved",
  "quarantine.arrival.required",
  "quarantine.batch.title",
  "quarantine.batch.description",
  "quarantine.batch.goats",
  "quarantine.batch.ageUnknown",
  "quarantine.batch.cohort",
  "quarantine.batch.findings",
  "quarantine.batch.clear",
  "quarantine.batch.cleared",
  "quarantine.batch.clearTitle",
  "quarantine.batch.clearKind",
  "quarantine.batch.clearReference",
  "quarantine.batch.vetName",
  "quarantine.batch.clearSave",
  "quarantine.batch.clearedToast",
  "quarantine.batch.bars",
  "quarantine.batch.investigation",
  "quarantine.batch.samples",
  "quarantine.batch.steps",
  "quarantine.batch.noSteps",
  "quarantine.batch.open",
  "quarantine.batch.arrival",
  "quarantine.batch.recordArrival",
  "quarantine.batch.voidArrival",
  "quarantine.batch.voidReason",
  "quarantine.batch.voidedToast",
  "tasks.recordSamples",
  "tasks.recordArrivalCheck",
  "tasks.recordSamplesHint",
  "tasks.recordArrivalHint",
  "tasks.recordTreatmentHintQuarantine",
  "worker.recordSamples",
  "worker.recordArrivalCheck",
  "animalDetail.statusDialog.licensedSlaughterhouse",
  "animalDetail.statusDialog.licensedSlaughterhouseHint",
  "animalDetail.statusDialog.removalReference",
  "animalDetail.statusDialog.putDownReference",
  "animalDetail.statusDialog.putDownReferenceHint",
  "animalDetail.validation.removalReferenceTooLong",
];
const QV2B_WORDS =
  "Check 'బ్రూసెల్లోసిస్', 'జోన్స్ వ్యాధి', 'గోమారి జ్వరం' (tick fever), 'రక్తపు పూత' (a blood " +
  "smear), 'చర్మం గీరి పరీక్ష' (a skin scraping), 'క్వారంటైన్ షెడ్డు' (the quarantine shed) and " +
  "'కబేళా' (the slaughterhouse) are the words the vet and the crew use.";
/** quarantine-v2 round A, repair 1: the empty-close toasts and the levamisole
 *  rider of the four-drug drench titles. */
export const NEW_QV2_REPAIR =
  "New in quarantine-v2 round A's repair (a step's empty close, a drench nobody drank); no " +
  "native speaker has read it.";
/** quarantine-v2 round A, repair 3: a one-vaccine ET + TT record refused for
 *  a product that gives the other vaccine too. */
export const NEW_QV2_REPAIR3 =
  "New in quarantine-v2 round A's third repair (a one-vaccine ET + TT record with the " +
  "combined vial picked); no native speaker has read it.";
const LEVAMISOLE_RIDER =
  " The repair adds 'పొదుగు నిండుతున్న మేకకు లెవామిసోల్ వద్దు' (no levamisole for a doe whose " +
  "udder is filling, R7): check the crew's word for a filling udder.";
const HV01_WORDS =
  "Check 'సూది' (needle), 'సూదుల డబ్బా' (the sharps box), 'ద్రావణం' (the diluent), " +
  "'గడ్డకట్టు' (freeze), 'ఐస్ ప్యాకులు', 'అత్యవసర మందుల పెట్టె' (the vet's reaction kit), " +
  "'మనుషుల డాక్టరు' (a doctor for people), 'చూడి పోవు / ఈసుకుపోవు' (abort) and 'డెటాల్ లాంటి " +
  "శుభ్రం చేసే మందు' (a disinfectant) are the words the crew uses.";
const HV01_NOTE_WORDS =
  "A seeded programme's timing note, shown on the schedule page, in the health form's " +
  "programme list and under a vaccine round's panel; the English is the server's word for " +
  "word. Programme names follow taskGen.programme.*; check the doses, ages and months.";

const NEW_MEDICINE_REGISTER =
  "New in medicine-register (the farm's medicine list, server-filled sale holds, refused drugs, " +
  "dose lines and medicine marks); no native speaker has read it. Check the drug names are the " +
  "transliterations or brand names the crew uses, that 'మందు అవశేష కాలం' reads as the sale " +
  "hold, and that the steps keep the register's order.";
const CHANGED_MEDICINE_REGISTER =
  "Changed in medicine-register: the hint now says the form then asks when the doses were given, " +
  "so the withdrawal counts from that day; no native speaker has read the change.";
const NEW_MEDICINE_FU_01 =
  "New in medicine-fu-01 (antibiotic stewardship: the vet's prescription, reserve antibiotics, " +
  "India's animal-use bans, the tick count before a pen is treated and its recheck, tick fever " +
  "medicines); no native speaker has read it. Check that 'మందుల చీటీ (ప్రిస్క్రిప్షన్)', " +
  "'గోమార్లు' and 'మళ్లీ లెక్క' (the recheck count) read as the crew says them, and that the " +
  "quoted form labels match the form.";
const CHANGED_MEDICINE_FU_01 =
  "Changed in medicine-fu-01: renumbered or reworded for the vet's prescription, the tick count, " +
  "the farm's tick drug and the Bakrid wording by medicine (the external-parasite title now " +
  "spells పైరెథ్రాయిడ్); no native speaker has read the change.";

/** medicine-fu-01: the keys it added, and the existing keys whose text it
 *  changed (review-packet.medicine-fu-01.test.ts holds each to its row and
 *  flag; review-packet.medicine-register.test.ts leaves the added ones out). */
export const MEDICINE_FU_01_NEW_KEYS: readonly MessageKey[] = [
  "medicine.substance.fenvalerate",
  "medicine.substance.permethrin",
  "medicine.substance.fipronil",
  "medicine.substance.amoxicillin",
  "medicine.substance.ampicillin",
  "medicine.substance.cloxacillin",
  "medicine.substance.doxycycline",
  "medicine.substance.chlortetracycline",
  "medicine.substance.tetracycline",
  "medicine.substance.florfenicol",
  "medicine.substance.lincomycin",
  "medicine.substance.tilmicosin",
  "medicine.substance.tulathromycin",
  "medicine.substance.aminoglycoside",
  "medicine.substance.sulphonamide",
  "medicine.substance.quinolone",
  "medicine.substance.cephalosporin",
  "medicine.substance.cefalexin",
  "medicine.substance.clavulanate",
  "medicine.substance.sulbactam",
  "medicine.substance.tazobactam",
  "medicine.substance.buparvaquone",
  "medicine.substance.diminazene",
  "medicine.substance.imidocarb",
  "medicine.substance.ureidopenicillin",
  "medicine.substance.ceftaroline",
  "medicine.substance.carbapenem",
  "medicine.substance.monobactam",
  "medicine.substance.lipopeptide",
  "medicine.substance.oxazolidinone",
  "medicine.substance.fidaxomicin",
  "medicine.substance.plazomicin",
  "medicine.substance.glycylcycline",
  "medicine.substance.antiviral",
  "medicine.substance.nitazoxanide",
  "medicine.substance.diclofenac",
  "medicine.substance.aceclofenac",
  "medicine.substance.ketoprofen",
  "medicine.substance.nimesulide",
  "medicine.class.TICK_FEVER",
  "medicine.class.BETA_LACTAMASE_INHIBITOR",
  "medicine.class.PHENYLPYRAZOLE",
  "health.medicine.caution.bakridAntibiotic",
  "health.medicine.caution.bakridDrench",
  "health.medicine.caution.nonPyrethroidAmitraz",
  "health.medicine.caution.acaricideFailed",
  "health.medicine.caution.acaricideFailedPyrethroid",
  "health.medicine.caution.acaricideFailedVet",
  "health.medicine.caution.tickFailure",
  "health.medicine.caution.imidocarbSameDay",
  "health.medicine.caution.tickFeverPregnancy",
  "health.medicine.caution.goatFatal",
  "health.medicine.prescriptionTitle",
  "health.medicine.prescriptionRef",
  "health.medicine.prescriptionVet",
  "health.medicine.prescriptionProhibited",
  "health.medicine.reserveTitle",
  "health.medicine.justification.CULTURE",
  "health.medicine.justification.VET_REASON",
  "health.medicine.justificationText",
  "health.medicine.cultureOnly.CATEGORY_A",
  "health.medicine.cultureOnly.BAKRID_LOT",
  "health.medicine.prescriptionMissing",
  "health.medicine.prescriptionMissingHint",
  "health.medicine.tick.title",
  "health.medicine.tick.question",
  "health.medicine.tick.answer.COUNTED",
  "health.medicine.tick.answer.NOT_COUNTED",
  "health.medicine.tick.answer.NO_TICKS",
  "health.medicine.tick.answer.TEST_DIP",
  "health.medicine.tick.rows",
  "health.medicine.tick.goat",
  "health.medicine.tick.pickGoat",
  "health.medicine.tick.count",
  "health.medicine.tick.countHint",
  "health.medicine.tick.ineligible.LATE_PREGNANT",
  "health.medicine.tick.ineligible.RECENTLY_TREATED",
  "health.medicine.tick.recheck",
  "health.medicine.tick.late",
  "health.medicine.tick.sameTreatment",
  "health.medicine.tick.spotOnly",
  "health.medicine.tickDrug.PYRETHROID",
  "health.medicine.tickDrug.AMITRAZ",
  "health.medicine.tickDrug.VET",
  "health.medicine.tickFeverNote",
  "health.medicine.toast.sprayMark",
  "health.medicine.toast.sprayMarkMixed",
  "health.medicine.toast.tickRecheckDue",
  "health.log.markKind.ACARICIDE_FAILED",
  "health.log.markKind.IMIDOCARB_SAME_DAY",
  "health.log.markKind.TICK_FEVER_PREGNANCY",
  "health.log.markKind.GOAT_FATAL",
  "health.log.prescription",
  "health.log.justification.CULTURE",
  "health.log.justification.VET_REASON",
  "health.log.prescriptionMissing",
  "health.log.prescriptionSeller",
  "health.log.dose",
  "health.log.doseBand",
  "health.log.doseOwn",
  "health.log.doseAmount",
  "health.log.doseAmountMg",
  "health.log.doseDiluted",
  "health.void.tickChecksVoided",
  "health.void.tickDutiesClosed",
  "health.void.prescriptionReviewsClosed",
  "health.void.tickDrug",
  "medicines.reference.prescriptionTitle",
  "medicines.reference.category.A",
  "medicines.reference.category.B",
  "medicines.reference.category.C",
  "medicines.reference.category.D",
  "medicines.reference.floorsTitle",
  "medicines.reference.floor",
  "medicines.tickDrugTitle",
  "medicines.tickFailure",
  "medicines.tickChecks.title",
  "medicines.tickChecks.empty",
  "medicines.tickChecks.loadFailed",
  "medicines.tickChecks.column.pen",
  "medicines.tickChecks.column.treated",
  "medicines.tickChecks.column.drugs",
  "medicines.tickChecks.column.answer",
  "medicines.tickChecks.column.result",
  "medicines.tickChecks.open",
  "tasks.recordTreatmentHintTicks",
  "worker.recordTickCount",
  "taskGen.ectoparasite_check_round_amitraz",
  "taskGen.ectoparasite_check_round_vet",
  "taskGen.tick_recheck",
  "taskGen.tick_recheck_uncounted",
  "taskGen.tick_retreat",
  "taskGen.tick_next.PYRETHROID",
  "taskGen.tick_next.AMITRAZ",
  "taskGen.tick_next.VET",
  "taskGen.buy_tick_drug",
  "taskGen.prescription_review",
  "serverErrors.prescriptionRequired",
  "serverErrors.justificationRequired",
  "serverErrors.cultureRequired",
  "serverErrors.tickCheckRequired",
  "serverErrors.tickCheckGoats.NOT_ON_RECORD",
  "serverErrors.tickCheckGoats.LATE_PREGNANT",
  "serverErrors.tickCheckGoats.RECENTLY_TREATED",
  "serverErrors.tickCheckGoats.TOO_FEW",
  "serverErrors.tickCheckGoats.NOT_MARKED",
  "serverErrors.tickCheckGoats.MISSING",
  "serverErrors.tickCheckGoats.DEPARTED",
  "serverErrors.tickRecheckWindow",
  "serverErrors.tickFailureConfirm",
  "tickCheck.procedure.step1",
  "tickCheck.procedure.step2",
  "tickCheck.procedure.step3",
  "tickCheck.procedure.step4",
  "tickCheck.procedure.step5",
  "tickCheck.title",
  "tickCheck.description",
  "tickCheck.summary",
  "tickCheck.batch",
  "tickCheck.window.NOT_YET",
  "tickCheck.window.OPEN",
  "tickCheck.window.CLOSED",
  "tickCheck.procedureTitle",
  "tickCheck.goatsTitle",
  "tickCheck.column.goat",
  "tickCheck.column.before",
  "tickCheck.column.now",
  "tickCheck.departed",
  "tickCheck.countFor",
  "tickCheck.countedOn",
  "tickCheck.pickTitle",
  "tickCheck.save",
  "tickCheck.saved",
  "tickCheck.confirmTitle",
  "tickCheck.confirmBody",
  "tickCheck.confirmGoat",
  "tickCheck.applicationQuestion",
  "tickCheck.applicationYes",
  "tickCheck.applicationNo",
  "tickCheck.confirmSave",
  "tickCheck.result.WORKED",
  "tickCheck.result.WORKED_NONE",
  "tickCheck.result.FAILED",
  "tickCheck.unclear.RETREATED",
  "tickCheck.unclear.GOAT_NOT_COUNTED",
  "tickCheck.unclear.NONE_LEFT",
  "tickCheck.unclear.NO_BEFORE_COUNT",
  "tickCheck.unclear.FEW_TICKS",
  "tickCheck.unclear.APPLICATION",
  "tickCheck.noRecheck",
  "tickCheck.voided",
  "tickCheck.skipped",
  "tickCheck.readOnly",
  "tickCheck.cannotRecheck",
  "tickCheck.correctTitle",
  "tickCheck.correctReason",
  "tickCheck.correctReplace",
  "tickCheck.correctSave",
  "tickCheck.corrected",
  "tickCheck.audit",
  "tickCheck.loadFailed",
  "tickCheck.back",
  "tickCheck.drug.PYRETHROID",
  "tickCheck.drug.AMITRAZ",
  "tickCheck.drug.VET",
  "tickCheck.pending",
  "tickCheck.voidedShort",
  "tickCheck.resultShort.WORKED",
  "tickCheck.resultShort.FAILED",
  "tickCheck.resultShort.UNCLEAR",
  "health.medicine.procedure.step11",
  "health.medicine.procedure.step12",
  "health.medicine.procedure.step13",
  "health.medicine.acaricide.step9",
  "health.medicine.acaricide.step10",
  "health.medicine.acaricide.step11",
];
export const MEDICINE_FU_01_CHANGED_KEYS: readonly MessageKey[] = [
  "health.medicine.procedure.step2",
  "health.medicine.procedure.step3",
  "health.medicine.procedure.step4",
  "health.medicine.procedure.step5",
  "health.medicine.procedure.step6",
  "health.medicine.procedure.step7",
  "health.medicine.procedure.step8",
  "health.medicine.procedure.step9",
  "health.medicine.procedure.step10",
  "health.medicine.prohibited.step3",
  "health.medicine.prohibited.step4",
  "health.medicine.acaricide.step3",
  "health.medicine.acaricide.step4",
  "health.medicine.acaricide.step5",
  "health.medicine.acaricide.step6",
  "health.medicine.acaricide.step7",
  "health.medicine.acaricide.step8",
  "health.medicine.caution.organophosphate",
  "health.medicine.caution.nonPyrethroid",
  "health.medicine.caution.bakridWithdrawal",
  "taskGen.ectoparasite_check_round",
];
const NEW_HFU_02 = "New in hfu-02 (quarantine release joins open rounds); no native speaker has read it.";
const NEW_HFU_09 = "New in hfu-09 (voiding a wrong health record); no native speaker has read it.";
const NEW_HFU_04 = "New in hfu-04 (round cohort editor, double-dose marker); no native speaker has read it.";
const CHANGED_HFU_04 = "Rewritten in hfu-04; no native speaker has read it.";
const NEW_HFU_10 = "New in hfu-10 (pen treatments in sets); no native speaker has read it.";
const NEW_HFU_16 = "New in hfu-16 (vet next-due date, seller's dose); no native speaker has read it.";
const NEW_HFU_17 = "New in hfu-17 (batch duty already dosed); no native speaker has read it.";
const NEW_HFU_12 = "New in hfu-12 (herd-round dialog polish); no native speaker has read it.";
const NEW_HEALTH_FU_02 =
  "New in health-fu-02 (a pen treatment's set continued another day, or typed under another " +
  "name, lists animals already dosed); no native speaker has read it.";
const NEW_BREEDING_02 =
  "New in breeding-02 (late-entered services by a buck sold, culled or dead since); no native " +
  "speaker has read it. 'మంద నుండి వెళ్లిపోయింది' (left the herd) follows health.round.targetLeft.";
const NEW_BREEDING_09 =
  "New in breeding-09 (a breeding record with no herd buck: a legacy AI service or an " +
  "off-farm buck); no native speaker has read it.";
const NEW_ANIMALS_01 =
  "New in animals-01 (adding the goats already on the farm, and bought goats leaving " +
  "quarantine by sex); no native speaker has read it.";
const CHANGED_ANIMALS_01 = "Changed in animals-01; no native speaker has read it.";
const NEW_BREEDING_01_KIDDING_NOTE =
  "New in breeding-01 round 3 (the kidding note for a doe bought in kid); no native speaker " +
  "has read it.";
const NEW_UI_BUG_05 =
  "New in ui-bug-05 (a purchase batch takes the goats' ear tags, or numbers them B12-01, " +
  "B12-02 …); no native speaker has read it.";
const NEW_UI_BUG_06 =
  "New in ui-bug-06 (the Animals list shows the goats on the farm by default and sorts only a " +
  "list that fits on one page); no native speaker has read it.";
const NEW_DUTIES_01 =
  "New in duties-01 (a recurring cleaning keeps its daily schedule while it waits for the " +
  "supervisor's check); no native speaker has read it.";
const NEW_DUTIES_03 =
  "New in duties-03 (the New-duty dialog names who does the duty; the Farm Manager sees the " +
  "whole team's duties); no native speaker has read it.";
const CHANGED_UI_BUG_07 =
  "Changed in ui-bug-07 from 'tasks' to 'breeding' access: the dashboard's Ultrasounds card " +
  "now lists every pregnancy scan on the farm for whoever may see breeding records, like the " +
  "Kiddings card beside it (dashboard.kiddings.withheldTitle / withheldDescription, whose " +
  "wording these copy). No native speaker has read it.";
const REWRITTEN_HFU_13 = "Rewritten in hfu-13 (CCPP/HS catch-up for a released batch); no native speaker has read it.";
const CHANGED_HEALTH_FU_01 =
  "Changed in health-fu-01: the catch-up round after release lists only the goats old enough " +
  "for the round (a kid below its age gate is on none), so the note adds 'వయసు సరిపోయిన " +
  "వాటికి' / 'వయసు సరిపోతే' (for those old enough / if it is old enough), as the open-round " +
  "note already says 'వయసు సరిపోయిన మేకలు'. No native speaker has read it.";
const KIDDING_WATCH_SMS =
  "the team page's SMS alert class 'పిల్లల పుట్టుక నిఘా' (team.notifications.class.kidding_watch)";
const KIDDING_WATCH_HEADING =
  "Heading 'పిల్లల గమనింపు' (watching the kids) for 'Kidding watch', while the duty chip says " +
  "'పిల్లల కోసం గమనింపు' (taskCategory.KIDDING_WATCH), the owner's overview 'కిడ్డింగ్ వాచ్' " +
  `(owner.overview.watch) and ${KIDDING_WATCH_SMS}. Option: 'ఈత గమనింపు' for all of them. ` +
  "Change kidding_watch, kidding_watch_due, the chip, owner.overview.watch / " +
  "owner.overview.description, the SMS class and breeding.pregnancy.preview.duties (which " +
  "names this duty) together.";

const { deworm, dip: DIP } = TE_CORE_TERMS;
const CHANGED_DEWORM =
  "Changed in te-fu-02 from 'పురుగుల మందు', everyday Telugu for insecticide (the crew also " +
  `sprays Butox), to the glossary's deworming word ${deworm.word}.`;
const ALIGNED_DEWORM =
  `Changed in te-fu-02 from 'నులిపురుగు మందులు' to the glossary's one form, ${deworm.word}లు.`;
const NEW_HEALTH_08_WORM_CHECKS =
  "New in health-08-worm-checks (worm checks, FAMACHA by season, the external-parasite check " +
  "and the drench-vaccine spacing warning); no native speaker has read it.";
const NEW_KIDDING_LITTER =
  "New in kidding-litter-and-colostrum (the dam's ET status at kidding, a kid's ET at 7 days, " +
  "the coccidiosis problem window, the drying-off udder check, the doses a dam owes after " +
  "kidding); no native speaker has read it.";
const CHANGED_KIDDING_LITTER =
  "Changed in kidding-litter-and-colostrum: the research register's fixed rules replace 'as " +
  "the vet plan says'; no native speaker has read it.";
/** The quarantine-pen rule on the June-October worm check's strings
 *  (health-08-worm-checks round 2): after all the other pens, at the end, with
 *  the boots and tools kept for that pen. */
const QUARANTINE_PEN_LAST =
  "మిగతా దొడ్లు అన్నీ అయ్యాక చివర్లో, ఆ దొడ్డి కోసమే ఉంచిన వేరు బూట్లు, పనిముట్లతో";
const WORM_CHECK_WORD =
  "'పురుగుల పరీక్ష' for the worm check, as the weaning check says it: a check, never the " +
  `drench (${deworm.word}). Confirm the crew reads it as a worm test, not an insect check.`;
const DEWORM_ALTERNATIVE =
  `If the crew word test picks ${deworm.alternative}, change TE_CORE_TERMS.deworm and every ` +
  "deworming row together.";
const KIDDING_WATCH_OWNER =
  "'కిడ్డింగ్ వాచ్' transliterates 'Kidding watch' on the owner's overview, while the duty " +
  "titles say 'పిల్లల గమనింపు' (kidding_watch, kidding_watch_due), the chip 'పిల్లల కోసం " +
  `గమనింపు' (taskCategory.KIDDING_WATCH) and ${KIDDING_WATCH_SMS}. Change all of them ` +
  "together (te-fu-02, te-fu-03).";
const NAVEL_DIP =
  `The dip word ${DIP.word} (frontend-03 glossary), as in kidding.dialog.navelLabel (Other keys): ` +
  "confirm the crew says ముంచడం for dipping the navel cord in iodine.";
const FINANCE_WORD = "Changed in te-fu-02 from 'ఫైనాన్స్' to the page title's word, ఆర్థికం.";
const NEW_UI_BUG_02 = "New in ui-bug-02 (the worker board's load error); no native speaker has read it.";
const NEW_UI_BUG_02_FU =
  "New in ui-bug-02-fu (the duty board the server refused to load; the worker reads it under " +
  "'పనులు లోడ్ కాలేదు' and the server's own words); no native speaker has read it.";
const NEW_UI_BUG_03 =
  "New in ui-bug-03 (only whoever records money prices a feed delivery); no native speaker has " +
  "read it.";
const NEW_UI_BUG_04 =
  "New in ui-bug-04 (undo or correct a feeding entry, the over-plan check); no native speaker " +
  "has read it.";
const NEW_FEEDING_05 =
  "New in feeding-05 (the feed-stock alert level and the Farm Manager's Feed stock duty); no " +
  "native speaker has read it.";
const CHANGED_FEEDING_05 =
  "Changed in feeding-05 from the refill level 'తిరిగి నింపు స్థాయి' to the alert level " +
  "'హెచ్చరిక స్థాయి'; no native speaker has read it.";
const CHANGED_FEEDING_FU_02 = "Changed in feeding-fu-02 (the ration editor's copy); no native speaker has read it.";
const NEW_FRONTEND_02 =
  "New in frontend-02 (the server's real refusal reason, in place of 'refresh and try again'); " +
  "no native speaker has read it.";
const MIX_VERB =
  "The mixing verb: frontend-02's sentences say 'కలపండి' / 'కలిపి ఉంది' (mix), while Feed " +
  "stock says 'మిక్స్ చేయి' (feedingInventory.mixBatch, mixTitle, mixFirstBatch). Pick one " +
  "verb for the crew and change the others with it.";
const BUTTON_REGISTER =
  "Button register: te.ts's header asks for the respectful imperative on a button (సేవ్ " +
  "చేయండి), but feeding.entry.undo 'రద్దు చేయి', feeding.entry.correct 'సరిచేయి', " +
  "common.cancel 'రద్దు చేయి' and common.retry 'మళ్ళీ ప్రయత్నించు' use the plain form. " +
  "Decide the four together (for example రద్దు చేయండి, సరిచేయండి, మళ్ళీ ప్రయత్నించండి); " +
  "feeding-fu-03 left them unchanged. worker.loadFailed.description quotes the Retry button " +
  "('మళ్ళీ ప్రయత్నించు నొక్కండి'): change it with common.retry.";
const KILO_AGREEMENT =
  "Verb agreement: the plural 'కిలోలు' takes the singular verb here, while " +
  "feedingInventory.stockAddedToast says '{kg} కిలోలు ఉన్నాయి' in the plural. Decide " +
  "feeding.void.toast ('కిలోలు … చేరింది', or చేరాయి), feeding.void.description " +
  "('కిలోలు … చేరుతుంది', or చేరతాయి) and feeding.dispensedToast ('కిలోలు నమోదైంది', or " +
  "నమోదయ్యాయి) together.";

const NEW_BREEDING_04 =
  "New in breeding-04 (a pregnancy check answered Pregnant, Not pregnant or Not sure — check " +
  "again; nothing pre-selected on kidding and health records); no native speaker has read it.";
const NEW_BREEDING_05 =
  "New in breeding-05 (a pregnancy check or loss cannot be dated after day 200 from the " +
  "service, the longest a goat carries); no native speaker has read it.";
const BREEDING_05_AFTER_CEILING =
  `${NEW_BREEDING_05} It copies kidding.validation.dateAfterWindow ('గర్భకాలం {days} రోజులు ` +
  "మించింది'), so change them together.";

const NEW_UI_BUG_08 =
  "New in ui-bug-08 (Record kidding from the Kidding page's header for any confirmed " +
  "pregnancy, and Record loss on an overdue row); no native speaker has read it.";

const NEW_DECISION_7_EXTRAS =
  "New in decision-7-extras (UI decision 7: bought males' step-up into Male kids, and males " +
  "kept for breeding); no native speaker has read it.";
const NEW_FEEDING_FU_05 =
  "New in feeding-fu-05 (quarantined does nursing or late in pregnancy are fed their own " +
  "class's amount; a late-pregnant arrival is flagged on the dry-stover rest days); no " +
  "native speaker has read it.";
const FEEDING_FU_05_CLASS_LABEL =
  `${NEW_FEEDING_FU_05} The feeding plan's label for a line of quarantined does, inside the ` +
  "brackets after the mix's name; {pen} is the pen whose amount they eat (enum bucket.*). The " +
  "crew must take from it 'these does are still in quarantine, but they get that pen's " +
  "amount'. 'మోతాదు' (amount) follows feeding.ration.scope.";
const PREGNANCY_TOXAEMIA =
  "'చూడి విషరోగం' is a coined rendering of 'pregnancy toxaemia' (ketosis of a doe late in " +
  "pregnancy): check that the crew and the vet say it this way, or give the word they use " +
  "(for example 'చూడి మేకల కీటోసిస్'). '100వ రోజు దాటినవి' reads 'past day 100' while the " +
  "English says 'day 100 or more' (day 100 itself counts): an option is '100వ రోజు లేదా ఆ " +
  "తర్వాత'.";

const NEW_HEALTH_FU_03 =
  "New in health-fu-03 (a doe bought in kid on her batch's quarantine duties: no unmarked " +
  "albendazole in early pregnancy, live vaccines flagged for the vet, one ET dose where her " +
  "pre-kidding ET + TT meets the batch's day-20 ET + Tetanus); no native speaker has read it.";
const ET_SAME_WORD =
  "'ET' stays in Latin letters, as in taskGen.pre_kidding_vaccine and the herd-round ET + HS " +
  "titles; if the crew says it another way (ఎంటిరోటాక్సిమియా), change every ET row together.";

const NEW_HEALTH_FU_04 =
  "New in health-fu-04 (a seller's dose: only a bought animal's, dated before its purchase, " +
  "and it keeps the card's withdrawal date); no native speaker has read it.";
const CHANGED_HEALTH_FU_04 =
  "Rewritten in health-fu-04 (a seller's dose: only a bought animal's, dated before its " +
  "purchase, and it keeps the card's withdrawal date); no native speaker has read it.";

const NEW_HEALTH_FU_05 =
  "New in health-fu-05 (an exclusion leaves an animal out of every vaccine its round still " +
  "asks: the panel names them before Exclude); no native speaker has read it.";

const NEW_DUTIES_FU_03 =
  "New in duties-fu-03 (the tablet's answer to a weighing round refused because no weight is " +
  "recorded yet); no native speaker has read it.";

const NEW_BREEDING_FU_01 =
  "New in breeding-fu-01 (the owner names the real herd sire of a pregnancy recorded from an " +
  "estimated service date, and its loss can be recorded for as long as its kidding); no " +
  "native speaker has read it.";

const NEW_BREEDING_FU_02 =
  "New in breeding-fu-02 (the breeding and kidding pages say what their lists and windows " +
  "really do, and the quarantine refusals of a doe bought in kid read in Telugu); no native " +
  "speaker has read it.";
const CHANGED_BREEDING_FU_02 = "Changed in breeding-fu-02; no native speaker has read it.";

const NEW_ANIMALS_FU_01 =
  "New in animals-fu-01 (the day-45 release names where each goat really goes: a doe bought " +
  "in kid to her pregnancy or kidding pen, a dam that kidded in quarantine and her kids to " +
  "Recovery); no native speaker has read it.";

const NEW_ANIMALS_FU_02 =
  "New in animals-fu-02 (the purchase form's ear tags and the Animals list's search and empty " +
  "list); no native speaker has read it.";
const CHANGED_ANIMALS_FU_02 =
  "Changed in animals-fu-02: the Animals list's search box finds a goat by its tag or its name " +
  "(GET /api/animals matches both), so it no longer says 'by tag' alone. No native speaker has " +
  "read it.";
const NEW_FEEDING_FU_04 =
  "New in feeding-fu-04 (feeding page polish: the over-plan question, a save that did not go " +
  "through, the crew's ration warning); no native speaker has read it.";
const CHANGED_FEEDING_FU_04 = "Changed in feeding-fu-04; no native speaker has read it.";
/** The rule every correction message keeps (feeding-fu-04). */
const NEVER_RECORD_AGAIN =
  "Rule: never 'record it again' (a new entry beside the old one would count the feed twice); " +
  "the entry being corrected stays recorded until the correction saves.";

const NEW_SECURITY_07 =
  "New in security-07 (End shift with no signal is finished once the tablet is back online); " +
  "no native speaker has read it.";

const NEW_SECURITY_04 =
  "New in security-04 (with two-factor on, changing the password, deleting the account and " +
  "transferring the farm also ask for the authenticator code or a recovery code); no native " +
  "speaker has read it.";

const NEW_SECURITY_01 =
  "New in security-01 (a farm's tablet-PIN reset signs the worker out of this farm's tablets, " +
  "and out of every device only when this farm created the account and it has no other farm; " +
  "no PIN for an inactive member or the owner); no native speaker has read it.";

const NEW_SECURITY_05 =
  "New in security-05 (turning two-factor on and making new recovery codes are limited to three " +
  "times an hour); no native speaker has read it.";

const NEW_UI_BUG_09 =
  "New in ui-bug-09 (what this server has switched off is hidden, and tablet PINs are checked " +
  "at the server's length); no native speaker has read it.";
const CHANGED_UI_BUG_09 =
  "Changed in ui-bug-09 (tablet PINs at the server's length: 12 digits in production); no " +
  "native speaker has read it.";

const NEW_UI_BUG_01 =
  "New in ui-bug-01 (the owner's one-time Team-page notice after the Farm Manager lost Plan " +
  "(Planner, Simulation, Ops Simulation) and Money (Finance)); no native speaker has read it.";
const UI_BUG_01_NAME =
  "{name} is the role's stored name, often English ('Farm Manager'); check the sentence reads " +
  "well with an English name before 'పాత్రకు'.";
const UI_BUG_01_NAV =
  "The page names must match the menu's own words (nav.planner, nav.simulation, " +
  "nav.opsSimulation, nav.finance). 'మెనూ' is used here for the first time in the app: is it " +
  "the word the owner uses for the side menu?";

const NEW_PLANNING_01 =
  "New in planning-01 (the Bakrid price follows the plan's start month: the editor shows the " +
  "embedded Bakrid calendar as calendar months, the owner can copy it as their own list or hand " +
  "it back, and the Planner names the Bakrid months it priced); no native speaker has read it.";
const CHANGED_PLANNING_01 = "Changed in planning-01; no native speaker has read it.";
const PLANNING_01_HORIZON =
  "'కాల పరిమితి' (horizon) follows simulation.assumptions.horizonPresets, the buttons beside " +
  "this field; the older help strings say 'అంచనా గడువు' for the same thing. Pick one word.";

const NEW_PLATFORM_01 =
  "New in platform-01 (a save is refused only when one account saves more than 2,000 times on " +
  "a farm within an hour, or holds 50,000 recent saves there, which only a script does, and " +
  "the refusal names the wait); no native speaker has read it.";

const NEW_UI_BUG_11 =
  "New in ui-bug-11 (on the Planner, picking another breed or production system asks before it " +
  "replaces the owner's herd numbers and calibrated values, and 'Use farm records' shows what the " +
  "farm's records covered, with the calibration's warnings); no native speaker has read it.";
const UI_BUG_11_DEFAULTS =
  "'ప్రామాణిక విలువలు' (standard values) stands for the breed defaults here; " +
  "planner.basis.note.preset says 'ప్రీసెట్ డిఫాల్టులు' for the same thing. Pick one.";
const UI_BUG_11_IMPERATIVE =
  "The informal imperative, as the ui-bug-11 spec wrote it; most buttons in the app use the " +
  "polite '-ండి' form ('తొలగించండి', 'ప్లాన్ సేవ్ చేయండి'). Check it reads as a button, not a " +
  "curt order, and pick one form for both buttons of this confirm.";

const NEW_HEALTH_06 =
  "New in health-06 (a combined ET + Tetanus duty, the quarantine's day-20 dose or a " +
  "pre-kidding dose, is one dose of both vaccines: the health form ticks both, and the duty " +
  "closes only when both were given; a disease target the app cannot read, often typed in " +
  "Telugu, no longer counts as every vaccine of a duty); no native speaker has read it.";
const HEALTH_06_PROGRAMMES =
  "The two ticks show taskGen.programme.et and taskGen.programme.tt ('చిటుకు రోగం (ET)', " +
  "'ధనుర్వాతం (TT)'), the words the herd rounds use: keep them the same.";

const NEW_PLANNING_17 =
  "New in planning-17 (past 12 months a young male grows evenly from the yearling weight plus " +
  "the young-male weight premium to the adult buck weight and never passes it, so the adult " +
  "buck may not be lighter than that); no native speaker has read it.";
const CHANGED_PLANNING_17 = "Changed in planning-17; no native speaker has read it.";
const PLANNING_17_PREMIUM =
  "'మగ పిల్లల అదనపు బరువు వాటా' (the young-male weight premium) follows the premium's own help " +
  "(simulation.help.field.growth.young_male_weight_premium): change them together.";

const NEW_PLANNING_02 =
  "New in planning-02 (the Bakrid premium is paid only for animals a Qurbani buyer takes: at " +
  "least 12 months old, and males by default; the dashboard's Bakrid advice counts the males of " +
  "that age on the day and, apart, the ones that finish too young); no native speaker has read it.";
const CHANGED_PLANNING_02 = "Changed in planning-02; no native speaker has read it.";
const PLANNING_02_QURBANI =
  "'ఖుర్బానీ' (Qurbani) is used here for the first time in the app: check it is the word the " +
  "owner and the buyers at the Nizamabad market use, and that 'ఖుర్బానీకి కొనేవాళ్లు' reads as " +
  "'buyers for Qurbani'.";
const PLANNING_02_HOLD =
  "'ఆపి ఉంచడం' (hold) follows simulation.token.hold and the old Bakrid advice; keep one word " +
  "for holding males back for the festival.";
const PLANNING_02_ELIGIBLE =
  "One of the four phrases for who the Bakrid price applies to, filled into the report's " +
  "festival sentences and its warning after 'ఈ పెరుగుదల వచ్చేవి:' or in brackets: it must read " +
  "as a plain noun phrase there. {age} is a number of months ('12').";

const NEW_SECURITY_02 =
  "New in security-02 (a tablet set up by a manager keeps its own sign-in allowance; the tablet " +
  "shows the names it saved when the list cannot load; only the owner or a team manager moves " +
  "it to another farm); no native speaker has read it.";
const SECURITY_02_TEAM_MANAGER =
  "'బృందాన్ని చూసుకునే మేనేజర్' (the manager who looks after the team) names a holder of the " +
  "team permission; team.notifications.description says 'బాధ్యతలు అప్పగించిన మేనేజర్'. Pick one " +
  "phrase for both.";
const SECURITY_02_ALLOWANCE =
  "'సొంత సైన్-ఇన్ అనుమతి' (its own sign-in permission) stands for the tablet's own request " +
  "allowance on the server: busy traffic from elsewhere cannot use it up. The owner must take " +
  "from it 'this tablet keeps working when the server is busy', never 'this tablet may sign " +
  "workers in without a PIN'. If the owner knows the word 'కోటా', it may read better.";

const NEW_DUTIES_05 =
  "New in duties-05 (on the tablet a vaccination, deworming, pregnancy-scan or kidding duty " +
  "has no Done and no Skip, only one large button that names the job and opens its record " +
  "form); no native speaker has read it.";

const NEW_SECURITY_10 =
  "New in security-10 (End shift signs the worker out even when the tablet cannot read its " +
  "saved duties: it asks once, and the saved duties stay on the tablet); no native speaker " +
  "has read it.";

const NEW_GRP_DUTIES_1 =
  "New in duties-07 and duties-09 (grp-duties-1, UI-053: a tablet duty card shows the note of " +
  "a duty the verifier sent back, and whether its Done or Skip is saved on the tablet, needs " +
  "checking or was just sent); no native speaker has read it.";

const NEW_DUTIES_06 =
  "New in duties-06 (a pregnancy-scan or kidding duty opened from the tablet goes back to the " +
  "duty board once the form is saved or closed, and a link names the page a duty or an " +
  "animal's tag came from); no native speaker has read it.";

const NEW_DUTIES_10 =
  "New in duties-10 (the tablet's saved-duties panel lists every saved Done or Skip that " +
  "still waits to send or needs review, with its buttons, before the accepted receipts, of " +
  "which it shows the newest 20; it opens by itself when one comes to need review); no " +
  "native speaker has read it.";

const NEW_DUTIES_11 =
  "New in duties-11 (each saved Done or Skip in the tablet's saved-duties panel names its " +
  "duty: Completed or Skipped with the duty's title, the animal, the due date and when it was " +
  "recorded, and a mark on every action recorded on the offline page without sign-in, so a " +
  "worker checks an offline draft before confirming it); no native speaker has read it.";

const NEW_SECURITY_11 =
  "New in security-11 (a sign-in or a reload whose farm list cannot be read, for want of " +
  "signal or while the server restarts, keeps the person signed in and offers Retry, instead " +
  "of signing them out); no native speaker has read it.";

const NEW_HEALTH_07 =
  "New in health-07 (programme tiers: only a core vaccine is ever overdue on an animal's " +
  "schedule page; a dose given too young does not count); no native speaker has read it.";
const CHANGED_HEALTH_07 =
  "Rewritten in health-07 (the owner's research register: fenbendazole with the farm's second " +
  "dewormer in place of albendazole); no native speaker has read it.";

const NEW_HRDS =
  "New in herd-round-deferrals-and-spacing (one rule leaves a goat out of a vaccine while a " +
  "reason holds, shows the reason and the day her dose is owed, and lists her again on the " +
  "1st or 15th; 'Not fit today' marks a goat the crew finds unfit); no native speaker has read it.";
const CHANGED_HRDS =
  "Changed in herd-round-deferrals-and-spacing; no native speaker has read it.";
const HRDS_LEFT_OUT_OWED =
  "'వదిలేశారు' (left out) and 'బాకీ' (owed) are this change's two words for a dose the app " +
  "holds back: keep them the same on the round panel, the review, the refusals, the owed duty " +
  "and the guide.";
const HRDS_HOLD_WORD =
  "'కదలిక నిషేధం' (movement restriction) is the app's word for the suspected-disease hold; " +
  "here it must also read as 'no vaccine': check the crew does not take it to mean only 'do " +
  "not move her'.";
const HRDS_NOT_FIT =
  "'ఈరోజు టీకాకు తగదు' (not fit for a vaccine today) is the button's, the mark's and the " +
  "guide's one phrase: keep it word for word.";
const HRDS_LIVE_KILLED =
  "'లైవ్ టీకా' (a live vaccine: PPR, goat pox) and 'చంపిన (killed) టీకా' (FMD, ET, ET + TT): " +
  "check these are the words the AHD staff and the crew use.";
const HRDS_SESSION =
  "'1వ లేదా 15వ తేదీ' is the 1st or the 15th of the month, the days an owed list is issued.";
const HRDS_DATES =
  "Its dates ({since}, {on}, {due}, {ekd}, {festival}, {marked_on}, {date}) are dates the " +
  "phone formats.";
const HRDS_SERVED =
  "'దాటించి' / 'దాటించిన తేదీ' (served by the buck, the service date) is new here: the " +
  "breeding pages say 'సంతానోత్పత్తి'. Give the crew's word.";
const HRDS_NAMES =
  "'చిటుకు రోగం (ET)', 'ధనుర్వాతం (TT)' and 'గాలికుంటు (FMD)' follow taskGen.programme.*.";

const FEED_REORDER_FU_01 =
  "Shown under a Buy feed duty the app closed by itself, on the Farm Manager's Completed " +
  "tab. No native speaker has read it.";

/** How many Telugu catalog values contain a word (te-fu-03's insurance count). */
function valuesWith(word: string): number {
  return Object.values(TE).filter((value) => value?.includes(word)).length;
}

/** A catalog value with its placeholders filled, as the screen shows it. */
function shown(key: MessageKey, args: Record<string, string | number> = {}): string {
  return interpolate(TE[key] ?? EN[key], args);
}

const INSURANCE_SPELLING =
  `Insurance is spelled two ways: ${valuesWith("భీమా")} catalog values say భీమా ` +
  "(taskGen.insurance_renewal, the insurance register, the finance and dashboard strings), " +
  `as this chip does, and ${valuesWith("బీమా")} say బీమా (the simulation's cost strings and ` +
  "the animal's profit and loss). బీమా is the standard spelling, and frontend-06 changes all of " +
  "them together (fe-i18n-telugu-15).";

const TE_FU_03_PACKET = "Added to the packet in te-fu-03 (the Telugu is unchanged).";

/** The kidding history's record noun, and its range line as the screen shows it. */
const KIDDING_RECORDS = shown("kidding.history.paginationLabel", {
  parturition: shown("kidding.noun.parturition"),
});
const PAGINATION_EXAMPLE = shown("pagination.showing", {
  label: KIDDING_RECORDS,
  total: 120,
  first: 51,
  last: 100,
});

const ANIMAL_ACTIVE =
  `${TE_FU_03_PACKET} 'సక్రియం' is the bookish 'active' (an active account or process). On ` +
  "the Animals list, which shows these goats by default, its status filter and an animal's " +
  "profile it means 'on the farm now', as the list's own empty line says ('ఇప్పుడు ఫారంలో " +
  "మేకలు లేవు', animals.empty.noneActive). Proposal: 'ఫారంలో ఉన్నవి' (the ones on the farm); " +
  "for one goat's badge, 'ఫారంలో ఉంది'. The same label is the team register's membership " +
  "chip beside status.INACTIVE 'క్రియారహితం', where a person is not one of 'ఉన్నవి': a farm " +
  "word for the goats needs a label of its own for the team chip (a code change in " +
  "team/page.tsx, not only te.ts).";

const CULLED_WORD =
  "Confirm one word for 'culled' everywhere. The status label (status.CULLED) and the duty " +
  "refusal (serverErrors.alreadyTerminal) say 'తొలగించబడింది' (taken out), the planner " +
  "'తొలగించినవి' / 'తొలగింపులు' and the breeding picker's cull suffix 'తొలగించడానికి ఎంపిక' " +
  "(picker.candidates.cullSuffix), but the dashboard's cull banner and the breeding report " +
  "say 'కల్ అభ్యర్థి(లు)' (dashboard.cull.bannerPrefix, reports.breeding.cullCandidates) and " +
  "the plan 'కల్లింగ్' (simulation.token.cull). తొలగించు is also 'delete' on the account " +
  "screens (account.delete.*): check that the crew reads it as 'taken out of the herd'.";

const VERIFY_WORD =
  "The check word (te-fu-03): the cleaning note (tasks.recurConfirm.verifyNote) says తనిఖీ " +
  "('ఆ తనిఖీ వల్ల'), but the duty board's tab and button for the same check say ధృవీకరణ / " +
  "ధృవీకరించు (tasks.tab.awaiting 'ధృవీకరణ కోసం వేచివున్నవి', tasks.verify 'ధృవీకరించు'). " +
  "Either the note echoes that word ('సూపర్‌వైజర్ తర్వాత ధృవీకరిస్తారు; ఆ ధృవీకరణ వల్ల …'), " +
  "or all three switch to the plainer తనిఖీ ('తనిఖీ కోసం వేచివున్నవి', 'తనిఖీ చేయండి'). " +
  "Decide the three together.";

const NEXT_DUE_WORD =
  "The date's name (te-fu-03): this says 'తదుపరి తేదీ' (the next date), while the box it is " +
  `about is labelled '${TE["health.form.nextDueLabel"] ?? EN["health.form.nextDueLabel"]}' ` +
  "(health.form.nextDueLabel). Use the field label's words, so the worker finds the box the " +
  "warning means.";

const ROUND_STILL_OPEN =
  "The round's state (te-fu-03): 'ఇంకా తెరిచి ఉంటే' (if it is still open) can read as a gate " +
  "or a page left open; an alternative is 'ఇంకా పూర్తి కాకపోతే' (if it is not finished yet). " +
  "'ముందే ముగిస్తే' / 'ముగిసి ఉంటే' (if it closes first / has closed): an alternative is " +
  "'ముందే ముగిసిపోతే' (if it is over first). Decide health.round.quarantineAddWarning, " +
  "quarantineNote and quarantineNoteOne together.";

const HS_NAME =
  "HS goes bare here, while its programme label, which the herd-round panel shows, calls it " +
  `'${TE["taskGen.programme.hs"] ?? EN["taskGen.programme.hs"]}' (taskGen.programme.hs). ` +
  "Give it that Telugu name ('CCPP లేదా గొంతువాపు (HS)') in health.round.quarantineAddWarning " +
  "and the four health.round.quarantineNote rows that also say HS, together (te-fu-03).";

const BARE_ACRONYMS =
  "The bare acronyms ET+TT and FMD (te-fu-03): the round panel's quarantine warning names " +
  "them 'చిటుకు రోగం (ET) + ధనుర్వాతం' and 'గాలికుంటు (FMD)' (taskGen.programme.et, " +
  "taskGen.programme.fmd), while this hint says 'ET+TT' and 'FMD', and the day-20 and day-40 " +
  "duty titles 'ET + ధనుర్వాతం' and 'FMD టీకా'. Check whether the crew knows ET, TT and FMD as " +
  "letters, and name them one way in the hint, the duty titles and the round panel.";

/** The suspects, in the order the packet lists them. */
export const NATIVE_REVIEW_FLAGS: readonly ReviewFlag[] = [
  // ---- quarantine-v2 round B, repair 7: every new row. ----
  ...QV2B_R7_NEW_KEYS.map((key) => ({ key, note: `${NEW_QV2B_R7} ${QV2B_R7_WORDS}` })),
  // ---- quarantine-v2 round B, repair 6: every new row, and the two it changed. ----
  ...QV2B_R6_NEW_KEYS.map((key) => ({ key, note: `${NEW_QV2B_R6} ${QV2B_R6_WORDS}` })),
  {
    key: "quarantine.leaveOut.againOn",
    watch: "ఖాళీగా ఉంచవచ్చు",
    note:
      `${CHANGED_QV2B_R6} The date field no longer says that an empty one means 'never asked again': ` +
      "the hint under it says what an empty date does at that step.",
  },
  {
    key: "quarantine.leaveOut.neverHint",
    watch: "తేదీ ఇవ్వకపోతే",
    note:
      `${CHANGED_QV2B_R6} The hint now opens with 'no day given:'. Check it reads as the meaning of the ` +
      "empty date above it.",
  },
  // ---- end of repair 6 flags ----
  // ---- quarantine-v2 round B, repair 5: every new row, and the five it changed. ----
  ...QV2B_R5_NEW_KEYS.map((key) => ({ key, note: `${NEW_QV2B_R5} ${QV2B_R5_WORDS}` })),
  {
    key: "quarantine.bar.SIRE_RBPT_REQUIRED",
    watch: "ముందు రక్త నమూనా తీయండి",
    note:
      `${CHANGED_QV2B_R5} The refusal now names every bought goat, male or female, and says what to do: take ` +
      "the blood first (a male is asked it once he is kept for breeding), and enter a mating " +
      "that already happened afterwards with its real date. Check the steps read as " +
      "instructions.",
  },
  {
    key: "serverErrors.slaughterOnly.BRUCELLOSIS_PENDING",
    watch: "ఒకే క్వారంటైన్ షెడ్డులో ఉన్న",
    note:
      `${CHANGED_QV2B_R5} The refusal now speaks of the goats that shared the quarantine shed with her, ` +
      "whichever load they came with, and of any sale, not only for meat. Check it reads as " +
      "a wait, not a ban.",
  },
  {
    key: "health.medicine.cautionProcedure.step2",
    watch: "మందు వేసినట్టే లెక్క",
    note:
      `${CHANGED_QV2B_R5} The step now says that on a quarantine batch duty the goat is never left out: only ` +
      "the marked drug is, and she counts as drenched. Check that exception stands out.",
  },
  {
    key: "health.medicine.choice.ownFirst",
    watch: "మందు వేసినట్టే లెక్క",
    note:
      `${CHANGED_QV2B_R5} The hint beside a marked goat on a batch's duty: leave only the marked drug out, she ` +
      "counts as drenched. Check it cannot be read as 'give nothing'.",
  },
  {
    key: "taskGen.quarantine_scan_review_looks_pregnant",
    watch: "నిండు చూడిగా కనిపించింది",
    note:
      `${CHANGED_QV2B_R5} The vet's duty no longer says that no pregnancy is recorded (the seller's date may ` +
      "be): it asks how far on she is, or that she is not pregnant. Check the two answers " +
      "read as alternatives.",
  },
  // ---- end of repair 5 flags ----
  // quarantine-v2 round B, repair 4: every new row, and the three it changed.
  ...QV2B_R4_NEW_KEYS.map((key) => ({ key, note: `${NEW_QV2B_R4} ${QV2B_R4_WORDS}` })),
  {
    key: "taskGen.quarantine_drench_catch_up_redrench",
    watch: "పొదుగు నిండుతున్న మేకకు లెవామిసోల్ వద్దు",
    note:
      `${CHANGED_QV2B_R4} The re-drench catch-up now carries the same rule as the other drench ` +
      "duties: no levamisole for a doe whose udder is filling. Check it reads as a rule for that " +
      "doe only, not as a reason to leave the whole drench out.",
  },
  {
    key: "taskGen.quarantine_skin_repeat",
    watch: "నిండు చూడి మేకలకు అవి ఉన్న చోట మాత్రమే",
    note:
      `${CHANGED_QV2B_R4} The second skin treatment now carries the first one's rule: a doe late ` +
      "in pregnancy is treated only on the spots where the parasites are. Check 'అవి' (they) reads " +
      "as the ticks, lice or mites, not the goats.",
  },
  {
    key: "taskGen.quarantine_skin_repeat_late",
    watch: "నిండు చూడి మేకలకు అవి ఉన్న చోట మాత్రమే",
    note:
      `${CHANGED_QV2B_R4} The late goats' second skin treatment now carries the first one's rule: ` +
      "a doe late in pregnancy is treated only on the spots where the parasites are. Check 'అవి' " +
      "(they) reads as the ticks, lice or mites, not the goats.",
  },
  // quarantine-v2 round B, repair 3: every new row, and the two it changed.
  ...QV2B_R3_NEW_KEYS.map((key) => ({ key, note: `${NEW_QV2B_R3} ${QV2B_R3_WORDS}` })),
  {
    key: "taskGen.quarantine_fluke_drench_baseline_missed",
    watch: "కాలేయపు జలగ గుడ్ల లెక్క లేదు",
    note:
      `${CHANGED_QV2B_R3} The clause now says there is no liver fluke egg count from before the ` +
      "first drench (no dung sample, a spoiled one, or one without the sedimentation's Fasciola " +
      "count), not only that no sample was taken. Check it reads as the reason the fluke drench " +
      "is given anyway.",
  },
  {
    key: "serverErrors.slaughterOnly.BRUCELLOSIS_PENDING",
    watch: "వ్యాధి ఉందని తేలి",
    note:
      `${CHANGED_QV2B_R3} The refusal now also names a goat bought with her that was found to ` +
      "have brucellosis and is still in the quarantine pen. Check 'వ్యాధి ఉందని తేలి' (found to " +
      "have the disease) reads as a confirmed case, beside 'ఇంకా పరీక్షలు జరుగుతున్నాయి' (still " +
      "being tested).",
  },
  // quarantine-v2 round B, repair 2: every new row, and the hint it changed.
  ...QV2B_R2_NEW_KEYS.map((key) => ({ key, note: `${NEW_QV2B_R2} ${QV2B_R2_WORDS}` })),
  {
    key: "animalDetail.statusDialog.licensedSlaughterhouseHint",
    watch: "బ్రూసెల్లోసిస్ పరీక్షలు ఇంకా పూర్తి కాని మేక",
    note:
      `${CHANGED_QV2B_R2} The hint now also names a goat whose brucellosis tests are not ` +
      "finished: she leaves the same way, to a licensed slaughterhouse with the DVO's or the " +
      "slaughterhouse's reference. Check the added clause reads as one more kind of goat, not a condition.",
  },
  // quarantine-v2 round B, repair 1: every new row, and the four it changed.
  ...QV2B_R1_NEW_KEYS.map((key) => ({ key, note: `${NEW_QV2B_R1} ${QV2B_R1_WORDS}` })),
  {
    key: "labTest.page.opgRule",
    watch: "టోల్ట్రాజురిల్",
    note:
      `${CHANGED_QV2B_R1} The coccidiosis rule now names the drugs the register gives ` +
      "(toltrazuril 20 mg/kg once, else amprolium 50 mg/kg daily for 5 days), the fluids, the " +
      "same-day dung sample, the whole-pen rule and the 42-day marked heap, in place of 'what the " +
      "vet names'. Check the drug names as the crew buys them, and 'గుర్తు పెట్టిన గుట్ట' (the marked heap).",
  },
  {
    key: "quarantine.arrival.temperature",
    watch: "ఉష్ణోగ్రత",
    note: `${CHANGED_QV2B_R1} Now 'ఉష్ణోగ్రత (°C)' (temperature), the plain word for the thermometer reading.`,
  },
  {
    key: "quarantine.arrival.sexesApart",
    watch: "ఆడ మేకల నుండి వేరుగా",
    note:
      `${CHANGED_QV2B_R1} Now says the males are kept apart 'from' the females (నుండి వేరుగా). ` +
      "Check it reads as one fact: males of 4 months and more penned away from females of 3 months and more.",
  },
  {
    key: "taskGen.brucellosis_isolate",
    watch: "గర్భిణీ స్త్రీలు",
    note:
      `${CHANGED_QV2B_R1} Now says 'గర్భిణీ స్త్రీలు' (pregnant women) keep away from her (brucellosis ` +
      "passes to people), so the line is never read as being about pregnant goats.",
  },
  // quarantine-v2 round B: every new row, and the two new causes of death.
  ...QV2B_KEYS.map((key) => ({ key, note: `${NEW_QV2B} ${QV2B_WORDS}` })),
  { key: "mortalityCause.PUT_DOWN", note: NEW_QV2B },
  { key: "mortalityCause.CCPP_SUSPECTED", note: NEW_QV2B },
  {
    key: "health.review.pregnantNoBenzimidazole",
    watch: "ఒక్కటే ఎప్పుడూ ఇవ్వవద్దు",
    note:
      `${CHANGED_HEALTH_07} The mark beside a doe below gestation day 45 on the day-4 deworming ` +
      "and on herd deworming rounds, now in the register's words: no albendazole; " +
      "fenbendazole in its place, always together with the farm's second dewormer " +
      "(closantel or levamisole), never fenbendazole alone. 'దానితో పాటు' must read as 'given " +
      "as well, each by its own dose', never 'mixed in one drench' (the drugs are never mixed), " +
      "and 'ఒక్కటే' as 'on its own'. The drug names are transliterated: check the crew says " +
      "ఫెన్‌బెండజోల్ and లెవామిసోల్, or the brand names they buy. {day} is her gestation day " +
      "('{day}వ రోజు').",
  },
  {
    key: "health.review.breedingNoAlbendazole",
    watch: "చూడి అయి ఉండొచ్చు",
    note:
      `${NEW_HEALTH_07} The same mark beside a female of 6 months or more in the breeding pen ` +
      "with no pregnancy recorded: the bucks run with the does, so she may be in kid. " +
      "'సంతానోత్పత్తి దొడ్డి' is the breeding pen's name (status.BREEDING). It must read as " +
      "'she may be pregnant', not 'she is pregnant'.",
  },
  {
    key: "health.review.pregnantLiveVaccine",
    watch: "లైవ్ టీకా",
    note:
      `${NEW_HEALTH_FU_03} On the day-10 PPR and day-30 Goat Pox lists. 'లైవ్ టీకా' ` +
      "transliterates 'live vaccine', as the duty titles say 'లైవ్ వైరల్' " +
      "(taskGen.quarantine_ppr_vaccine): if the crew does not know the word, an option is " +
      "'బతికున్న వైరస్ టీకా'; change it with the duty titles.",
  },
  {
    key: "health.review.preKiddingEtOverlap",
    watch: "ఒక్క ET మోతాదే",
    note:
      `${NEW_HEALTH_FU_03} On the day-20 ET + Tetanus list, for a doe whose pre-kidding ` +
      "ET + TT falls within 14 days. It must read 'give her one ET dose, not two; record it " +
      `once; the vet says which'. ${ET_SAME_WORD}`,
  },
  { key: "health.review.hadPreKiddingEt", note: `${NEW_HEALTH_FU_03} ${ET_SAME_WORD}` },
  {
    key: "health.review.recentEt",
    watch: "మరో ET మోతాదు వేయవద్దు",
    note:
      `${NEW_HEALTH_FU_03} Not in the cluster's string list: the mark beside an animal that had ` +
      "an ET dose within 14 days, shown before anyone doses (a herd round's ET, the batch's " +
      `ET + Tetanus). 'పశువైద్యుడు చెప్పకపోతే' reads 'unless the vet says so'. ${ET_SAME_WORD}`,
  },
  {
    key: "health.form.etRepeatAck",
    watch: "మరో ET మోతాదు వేయమన్నారు",
    note:
      `${NEW_HEALTH_FU_03} The tick box that lets a second ET dose within 14 days be saved. ` +
      "It must read as the vet's order, not as 'I have checked' (as health.form.recentDoseAck).",
  },
  {
    key: "health.form.etRepeatGiven",
    watch: "పశువైద్యుడు చెప్పలేదు",
    note:
      `${NEW_HEALTH_FU_03} The other tick box under a second ET dose within 14 days (round 3): ` +
      "the dose was already given and no vet ordered it; the record is saved and the vet gets " +
      "a check duty (taskGen.et_repeat_vet_check). It must read as an honest 'we already gave " +
      "it', never as permission to give another dose. 'చూడమనండి' asks the vet to look at her.",
  },
  {
    key: "taskGen.et_repeat_vet_check",
    watch: "పశువైద్యుడు చూడాలి",
    note:
      `${NEW_HEALTH_FU_03} Round 3: the vet's duty after an ET dose was recorded as already ` +
      "given within 14 days of another, without the vet's order. {other_date} is the earlier " +
      `(or other) ET dose, {dose_date} the one just recorded. ${ET_SAME_WORD}`,
  },
  {
    key: "health.form.closeSavesNothing",
    watch: "సేవ్ కాదు",
    note:
      `${NEW_HEALTH_FU_03} Shown when a batch duty every animal already had is closed with no ` +
      "record. 'సేవ్' is the app's save word (health.form.save); 'మూసివేస్తుంది' (closes) " +
      "follows tasks.* where a duty is closed.",
  },
  {
    key: "serverErrors.etRepeat",
    watch: "నమోదు కాలేదు",
    note:
      `${NEW_HEALTH_FU_03} The refusal of a second ET dose within 14 days. '{tag}కు' attaches ` +
      "the case ending to a tag (or several tags joined by commas): check it reads naturally " +
      "after a tag like B12-03. Round 3 changed its last sentence: tick one of the two boxes " +
      "below (the vet ordered another, or it was already given).",
  },
  {
    key: "serverErrors.etRepeatMany",
    watch: "14 రోజుల లోపే",
    note:
      `${NEW_HEALTH_FU_03} Not in the cluster's string list: the same refusal when the animals ` +
      "had their ET doses on different days ({animals} lists each tag with its date).",
  },
  {
    key: "taskGen.pre_kidding_vaccine_batch_et",
    watch: "ఒక్క మోతాదే వేయండి",
    note:
      `${NEW_HEALTH_FU_03} Rendered after a pre-kidding ET + TT duty's title when her batch's ` +
      "ET + Tetanus falls within 14 days of it: 'give one dose' of the two, not both.",
  },
  {
    key: "taskGen.pre_kidding_vaccine_recent_et",
    watch: "ముందు పశువైద్యుడిని అడగండి",
    note:
      `${NEW_HEALTH_FU_03} Rendered after a pre-kidding ET + TT duty's title when she had an ` +
      "ET dose in the 14 days before it.",
  },
  { key: "feeding.plan.segmentClass.RECOVERY", watch: "పాలిచ్చే మేకలు", note: FEEDING_FU_05_CLASS_LABEL },
  { key: "feeding.plan.segmentClass.RECOVERYOne", watch: "పాలిచ్చే మేక", note: FEEDING_FU_05_CLASS_LABEL },
  {
    key: "feeding.plan.segmentClass.PREGNANCY_LATE",
    watch: "చివరి దశ చూడి",
    note: FEEDING_FU_05_CLASS_LABEL,
  },
  {
    key: "feeding.plan.segmentClass.PREGNANCY_LATEOne",
    watch: "చివరి దశ చూడి",
    note: FEEDING_FU_05_CLASS_LABEL,
  },
  {
    key: "feeding.plan.segmentClass.DELIVERY",
    watch: "ఈతకు దగ్గరైన",
    note:
      `${FEEDING_FU_05_CLASS_LABEL} 'ఈతకు దగ్గరైన' (near kidding): does from gestation day 135, ` +
      "the Delivery pen's amount.",
  },
  {
    key: "feeding.plan.segmentClass.DELIVERYOne",
    watch: "ఈతకు దగ్గరైన",
    note:
      `${FEEDING_FU_05_CLASS_LABEL} 'ఈతకు దగ్గరైన' (near kidding): does from gestation day 135, ` +
      "the Delivery pen's amount.",
  },
  {
    key: "feeding.plan.latePregnantRest",
    watch: "చూడి విషరోగం",
    note:
      `${NEW_FEEDING_FU_05} Shown under the quarantine dry-stover line on the arrival rest ` +
      "days. The crew must take from it 'watch these does for pregnancy toxaemia and ask the " +
      `vet about concentrate; do not change the feed on your own'. ${PREGNANCY_TOXAEMIA}`,
  },
  {
    key: "feeding.plan.latePregnantRestOne",
    watch: "చూడి విషరోగం",
    note: `${NEW_FEEDING_FU_05} The one-doe form of feeding.plan.latePregnantRest. ${PREGNANCY_TOXAEMIA}`,
  },
  {
    key: "feeding.ration.scopeAmountClass",
    watch: "ఇది మారదు",
    note:
      `${NEW_FEEDING_FU_05} In the quarantine pen's Daily ration dialog: the amount typed ` +
      "there does not reach its nursing or late-pregnant does, who get their own pen's amount " +
      "({pens}, the pen names), changed in that pen's Daily ration ('రోజువారీ మేత', " +
      "feeding.ration.open).",
  },
  {
    key: "taskGen.quarantine_rest_late_pregnant",
    watch: "చివరి దశ చూడి:",
    note:
      `${NEW_FEEDING_FU_05} Added after the arrival-rest duty's title (taskGen.quarantine_rest) ` +
      "when does recorded there are at gestation day 100 or more; {tags} are their ear tags. " +
      "The crew must take from it 'these does are late in pregnancy: ask the vet about " +
      "concentrate on the rest days'. It follows the title's own 'దాణా/ధాన్యం అస్సలు " +
      "పెట్టకండి', so it must not read as permission to feed concentrate.",
  },
  // ---- duty titles ----
  {
    key: "taskGen.move_to_pregnancy_late",
    watch: "దాణా పెంపు",
    note:
      "Changed in te-fu-01 from 'పశుగ్రాసం పెంపు' (more fodder): the day-100 step-up raises the " +
      "concentrate share from 25% to 40% (PREGNANCY_LATE feeds LACTATING_60_40).",
  },
  {
    key: "taskGen.birthing_kit_check",
    watch: "క్రిమిసంహారక మందుతో శుభ్రం చేసిన కత్తెర",
    note:
      "Changed in te-fu-01 from 'శుభ్రం చేసిన కత్తెర' (cleaned scissors): the Farm Manager packs " +
      "disinfected scissors for the navel cord.",
  },
  { key: "taskGen.kidding_watch", watch: "పిల్లల గమనింపు:", note: KIDDING_WATCH_HEADING },
  {
    key: "taskGen.kidding_watch",
    watch: "కండరాలు",
    note:
      "'కండరాలు (లిగమెంట్లు)': కండరాలు are muscles, not the tail-head ligaments that slacken " +
      "before kidding. Give the crew's word.",
  },
  { key: "taskGen.kidding_watch_due", watch: "పిల్లల గమనింపు:", note: KIDDING_WATCH_HEADING },
  {
    key: "taskGen.wean_kids",
    watch: "తల్లి మేక → {bucket}",
    note:
      "'తల్లి మేక → {bucket}' (doe → pen) is an arrow, not an instruction. Option: " +
      "'తల్లి మేకను {bucket} దొడ్డికి మార్చండి'.",
  },
  {
    key: "taskGen.kidding_stall_cleanout",
    watch: "గడ్డి పరుపు",
    note:
      "'గడ్డి పరుపు' for bedding (frontend-01's glossary word): confirm the crew says it, or " +
      "give their word (for example పక్క).",
  },
  {
    key: "taskGen.kidding_stall_cleanout",
    watch: "ప్రసూతి గది",
    note: "'ప్రసూతి గది' calls the kidding stall a room; the pens are దొడ్లు everywhere else.",
  },
  {
    key: "taskGen.young_stock_first_dose_round",
    watch: "తర్వాతి నెలల రౌండ్లలో",
    note:
      "Changed in te-fu-01 from 'తర్వాతి నెల రౌండ్‌లో' (next month's round): a kid too young " +
      "now may wait several months.",
  },
  { key: "taskGen.quarantine_release_catch_up_round", note: NEW_HFU_02 },
  {
    key: "taskGen.deworming_round",
    watch: deworm.word,
    note:
      `${CHANGED_DEWORM} Rewritten in health-08-worm-checks: the June, August and October worm ` +
      "check (no calendar drench); no native speaker has read it.",
  },
  { key: "taskGen.deworming_round", watch: "పురుగుల పరీక్ష", note: WORM_CHECK_WORD },
  {
    key: "taskGen.prekidding_worm_check",
    watch: "నిండు చూడి",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} 'నిండు చూడి' (heavily pregnant) for the late-pregnant pen, ` +
      "'పాలిచ్చే తల్లుల దొడ్లు' (nursing mothers' pens) for Recovery; an option is the pens' own " +
      "labels (గర్భం B, ప్రసూతి, కోలుకునే దశ).",
  },
  {
    key: "taskGen.kid_pen_worm_count",
    watch: "గుడ్ల లెక్క",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} 'నులిపురుగుల గుడ్ల లెక్క' (worm egg count) for the pooled ` +
      "count of the kid pens; '4 నెలల టీకాలు' is the kids' FMD, PPR and goat pox at 4 months.",
  },
  {
    key: "taskGen.famacha_round",
    watch: "ఐదు అంశాల పరీక్ష",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} 'ఐదు అంశాల పరీక్ష' for the Five Point Check (eye, jaw, ` +
      "body score, tail, nose); 'దవడ కింద వాపు' for bottle jaw, 'ఈతకు దగ్గరలో' for near " +
      "kidding, 'పోతు' for a buck. The 30-day round's text it replaced said 'treat scores 4-5'.",
  },
  {
    key: "taskGen.famacha_wet_season_round",
    watch: "1 నెల నిండిన",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} June to October: every goat from 1 month; a kid under 2 ` +
      "months is drenched only at 4-5 or bottle jaw, never for thinness alone.",
  },
  {
    key: "taskGen.famacha_doe_pens_round",
    watch: "పాలిచ్చే తల్లుల దొడ్లలో",
    note: `${NEW_HEALTH_08_WORM_CHECKS} November to May, between the all-pen rounds: the does' pens only.`,
  },
  {
    key: "taskGen.ectoparasite_check_round",
    watch: "గోమార్లు, పేలు, గజ్జి",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} Replaces the 182-day spray round (taskGen.` +
      "ectoparasite_spray_round, kept for old duties): a check of every goat, treating only the " +
      "infested ones and their pen-mates. 'పైరెథ్రాయిడ్ మందు' names the class (deltamethrin, " +
      "cypermethrin); 'ఉన్న చోట మాత్రమే రాయండి' is the spot treatment of a late-pregnant doe.",
  },
  { key: "taskGen.quarantine_deworm", watch: `క్వారంటైన్ ${deworm.word}`, note: CHANGED_DEWORM },
  {
    key: "taskGen.kid_weaning_parasite_check",
    watch: `ప్రతి పిల్లకు ${deworm.word}`,
    note: `${CHANGED_DEWORM} The worm check itself stays 'పురుగుల పరీక్ష'.`,
  },
  {
    key: "taskGen.programme.deworming",
    watch: deworm.word,
    note:
      "New in te-fu-02: the Deworming programme on the herd-round panel (its component option, " +
      `the coverage lines and the double-dose marker), which showed English. ${DEWORM_ALTERNATIVE}`,
  },
  {
    key: "taskGen.ectoparasite_spray_round",
    watch: "బాహ్య పరాన్నజీవి",
    note:
      "'బాహ్య పరాన్నజీవి' (ectoparasite) is textbook Telugu. Name what the crew sprays for " +
      "(ticks and lice: గోమార్లు, పేలు).",
  },
  {
    key: "taskGen.ectoparasite_spray_round",
    watch: "నీళ్లలో ముంచే",
    note:
      `'మందు నీళ్లలో ముంచే' (the dip) uses the glossary's dip word ${DIP.word}: confirm the crew ` +
      "says it for the acaricide bath (te-fu-02).",
  },
  {
    key: "taskGen.buck_rotation",
    watch: "అంతఃసంతాన నిర్వహణ",
    note:
      "'అంతఃసంతాన నిర్వహణ' (inbreeding management) is textbook Telugu. Give the crew's " +
      "phrasing (for example, so that a buck does not cover his own daughters).",
  },
  {
    key: "taskGen.quarantine_fmd_vaccine",
    watch: "చంపిన టీకా",
    note:
      "Changed in quarantine-v2 from 'నిష్క్రియ రకం' (bookish) to 'చంపిన టీకా', the killed-vaccine " +
      "word 'Before you vaccinate' uses (health.vaxGuide.step3); check what the vet and crew say.",
  },
  {
    key: "taskGen.quarantine_release",
    watch: "{bucket} దొడ్డికి",
    note:
      "Changed in animals-01-fu from '{bucket} కు', which left the case ending loose after the " +
      "pen's name ('ఫౌండేషన్ కు విడుదల', and 'మగ పిల్లలు కు' for a plural label), to the move " +
      "duties' '{bucket} దొడ్డికి'. It names Foundation for a batch of females; bought males " +
      "go to Male kids (quarantine_release_males, _mixed). animals-fu-01 changed only the " +
      "English, to 'release to the {bucket} pen' like the other two release texts; {bucket} " +
      "can now also be the one pen a batch nobody leaves by sex goes to (గర్భం B for a single " +
      "doe bought in kid, కోలుకునే దశ for a dam and her kids): check '{bucket} దొడ్డికి విడుదల' " +
      "reads right after those labels too.",
  },
  {
    key: "taskGen.quarantine_release_males",
    watch: "మగ పిల్లల దొడ్డికి",
    note:
      `${NEW_ANIMALS_01} A batch of bought males leaves quarantine for the Male kids pen, never ` +
      "the doelings' Foundation pen. It writes the pen out as 'మగ పిల్లల దొడ్డికి' (of the male " +
      "kids), while _mixed fills the pen's label, 'మగ పిల్లలు దొడ్డికి': pick one form for both.",
  },
  {
    key: "taskGen.quarantine_release_mixed",
    watch: "ఆడ మేకలు {female_bucket} దొడ్డికి, మగ మేకలు {male_bucket} దొడ్డికి",
    note:
      `${NEW_ANIMALS_01} A batch with both sexes: the crew pens the females and the males ` +
      "apart, as it says. {female_bucket} and {male_bucket} are the pen labels (ఫౌండేషన్, మగ " +
      "పిల్లలు), so the ending must read right after any label (frontend-03's pen word): " +
      "'మగ మేకలు మగ పిల్లలు దొడ్డికి' repeats మగ; check it reads naturally.",
  },
  {
    key: "taskGen.quarantine_release_exceptions",
    watch: "ఇవి తప్ప",
    note:
      `${NEW_ANIMALS_FU_01} Follows the release text when some goats go elsewhere: {list} is ` +
      "'B12-02 → ప్రసూతి, K-7 → కోలుకునే దశ' (ear tag → pen label), every such goat however " +
      "long the list. The crew must take from it " +
      "'release the batch as it says, but these goats go to these pens', not 'leave these goats " +
      "in quarantine'. If 'ఇవి తప్ప' (except these) reads loosely after the pen, an option is " +
      "'; వీటిని మాత్రం వేరే దొడ్డికి: {list}'.",
  },
  {
    key: "tasks.batchDutyTitle",
    watch: "[బ్యాచ్ #{batch_id}]",
    note:
      "The batch label in front of every quarantine duty. If 'బ్యాచ్' changes, change " +
      "health.log.batchTarget, purchases.detail.title and picker.batch.optionLabel with it " +
      "(Other keys).",
  },
  // ---- herd rounds ----
  { key: "health.round.explainer", note: CHANGED_HFU_04 },
  { key: "health.round.add", note: CHANGED_HFU_04 },
  { key: "health.round.addAnimal", note: CHANGED_HFU_04 },
  { key: "health.round.youngStockNoteOne", note: NEW_HFU_04 },
  { key: "health.round.youngStockNoteGap", note: NEW_HFU_04 },
  { key: "health.round.youngStockNoteGapOne", note: NEW_HFU_04 },
  { key: "health.round.quarantineNote", note: REWRITTEN_HFU_13 },
  { key: "health.round.quarantineNoteOne", note: REWRITTEN_HFU_13 },
  { key: "health.round.quarantineNoteClosed", note: NEW_HFU_02 },
  { key: "health.round.quarantineNoteClosedOne", note: NEW_HFU_02 },
  { key: "health.round.quarantineNoteClosed", watch: "వయసు సరిపోయిన వాటికి", note: CHANGED_HEALTH_FU_01 },
  { key: "health.round.quarantineNoteClosedOne", watch: "వయసు సరిపోతే", note: CHANGED_HEALTH_FU_01 },
  { key: "health.round.quarantineNoteLater", note: NEW_HFU_02 },
  { key: "health.round.quarantineNoteLaterOne", note: NEW_HFU_02 },
  {
    key: "health.round.finishPendingChange",
    watch: "నమోదు చేసే ముందు",
    note: "Changed in te-fu-01 from 'రికార్డ్ చేసే ముందు': recording is నమోదు everywhere else.",
  },
  { key: "health.round.alsoAskedBy", note: NEW_HFU_04 },
  { key: "health.round.alsoAskedByBatch", note: NEW_HFU_17 },
  { key: "health.round.alsoAskedByBatchCombined", note: NEW_HFU_17 },
  { key: "health.round.quarantineAddWarning", note: REWRITTEN_HFU_13 },
  { key: "health.round.quarantineAddWarningLater", note: NEW_HFU_04 },
  ...(["health.round.quarantineAddWarning", "health.round.quarantineAddWarningLater"] as const).map(
    (key) => ({
      key,
      watch: "గాలికుంటు (FMD)",
      note:
        `Changed in te-fu-02: the schedule's list names the deworming (${deworm.word}, was ` +
        "'పురుగుల మందు'), ET and FMD as the duty titles do: 'చిటుకు రోగం (ET) + ధనుర్వాతం', " +
        "'గాలికుంటు (FMD)'.",
    }),
  ),
  { key: "health.round.quarantineAddOverlap", note: NEW_HFU_17 },
  {
    key: "health.round.excludeAllDoses",
    watch: "ఆ తర్వాతే మినహాయించండి",
    note:
      `${NEW_HEALTH_FU_03} Added in its review round: shown above Exclude when animals are ` +
      "selected on a round of two or more doses (the ET + HS round). It must read 'excluding " +
      "her leaves her out of every dose of this round: record the doses the vet still wants " +
      "first, then exclude her', so a doe the vet keeps off a second ET still gets her HS. " +
      "'వర్తిస్తుంది' (applies to) is written Telugu: if the crew does not say it, an option " +
      "is 'మినహాయిస్తే ఈ రౌండ్‌లోని ఏ మోతాదూ ఆ మేకలకు నమోదు కాదు'.",
  },
  {
    key: "health.round.excludeAlsoStops",
    watch: "మినహాయిస్తే",
    note:
      `${NEW_HEALTH_FU_05} Shown above Exclude, one line per selected animal that still lacks ` +
      "two or more of the round's vaccines, which {components} lists (a grower in the 3-month " +
      "kids' round: FMD, PPR and Goat Pox). It must read 'if you exclude G-101 from this " +
      "round, this round stops asking for FMD, PPR and Goat Pox too', so a seller's unproven " +
      "PPR does not cost him his FMD and Goat Pox. The spec's draft said 'తీసేస్తే' (remove); " +
      "'మినహాయిస్తే' matches the Exclude button ('మినహాయించండి'). Check the ending after " +
      "{tag} ('{tag}ను').",
  },
  {
    key: "health.round.quarantineAddConfirm",
    watch: "పశువైద్యుడు",
    note: `${NEW_HFU_04} The vet is 'పశువైద్యుడు' here and 'వెట్' in the duty titles: see health.form.vetLabel.`,
  },
  {
    key: "health.round.targetLeft",
    watch: "వెళ్లిపోయింది",
    note:
      "New in hfu-07. 'మంద నుండి వెళ్లిపోయింది' (left the herd) is a soft euphemism for a dead " +
      "animal; confirm the crew reads it as dead, sold or culled ({status} is మరణించింది, " +
      "అమ్మబడింది or తొలగించబడింది).",
  },
  {
    key: "health.round.tickedCount",
    watch: "అన్ని పేజీల్లో కలిపి",
    note:
      `${NEW_HFU_12} Shown under the round's list when goats ticked for exclusion are on other ` +
      "pages of it, beside the Clear selection button. The spec's draft was '{count} " +
      "ఎంచుకున్నారు'; this says where they are. పేజీ (page) is the spoken word; the catalog's " +
      "pager label says పుట (pagination.ariaLabel): pick one.",
  },
  {
    key: "health.round.tickedCountOne",
    watch: "వేరే పేజీలో",
    note: `${NEW_HFU_12} The one-goat form of health.round.tickedCount (the tick is on another page).`,
  },
  {
    key: "health.round.clearSelection",
    watch: "ఎంపిక తీసేయండి",
    note:
      `${NEW_HFU_12} The button that unticks every goat ticked for exclusion, on every page. ` +
      "The spec's wording; 'టిక్ తీసేయండి' (untick) matches serverErrors.beforePurchaseNotBought.",
  },
  {
    key: "health.round.finishPendingChange",
    note:
      "hfu-12: now also shown inside the round panel beside Add and Exclude, not only above the " +
      "record button: check it reads right in both places.",
  },
  {
    key: "health.round.targetLeft",
    watch: "నుండి",
    note:
      "'నుండి' is the written form; Telangana speech says 'నుంచి', and te.ts writes both. Pick " +
      "one for the catalog (te-fu-02).",
  },
  // ---- health form sets ----
  { key: "health.form.penSetProgress", note: NEW_HFU_10 },
  { key: "health.form.penSetProgressOpen", note: NEW_HFU_10 },
  { key: "health.form.penSetRecordedNote", note: NEW_HFU_10 },
  {
    key: "health.form.chunkProgress",
    watch: "{component}",
    note:
      "Changed in hfu-12: {component} is now the vaccine's Telugu name (చిటుకు రోగం (ET), " +
      "గాలికుంటు (FMD), నులిపురుగుల మందు), no longer the English programme name. Check the " +
      "sentence still reads with a Telugu word there.",
  },
  {
    key: "health.form.chunkProgressOpen",
    watch: "{component}",
    note: "Changed in hfu-12: {component} is the vaccine's Telugu name, as in health.form.chunkProgress.",
  },
  {
    key: "health.form.chunkRecordedNote",
    watch: "{component}",
    note: "Changed in hfu-12: {component} is the vaccine's Telugu name, as in health.form.chunkProgress.",
  },
  {
    key: "health.form.chunkPenFinished",
    watch: "ఈ దొడ్డికి అది పూర్తయింది",
    note:
      `${NEW_HFU_12} Shown in place of the 'review the next set' note when the next set of a ` +
      "herd round's pen finds nobody: every goat on the round's list in that pen already has " +
      "{component} recorded, or is excluded. It must read 'no goat here still needs " +
      "{component}: this pen is done for it', never 'the whole round is done': in the ET + HS " +
      "round the same pen can still need HS.",
  },
  {
    key: "health.form.roundAlreadyFinished",
    watch: "పూర్తయింది",
    note:
      `${NEW_HFU_12} Shown when the next set is refused because the round's duty is closed ` +
      "(done elsewhere, or skipped). The spec's wording. If 'ఈ దొడ్డి రౌండ్' (this pen's " +
      "round) reads as 'a round of this pen only', an option is 'ఈ రౌండ్ ఇప్పటికే పూర్తయింది'.",
  },
  // ---- refusals ----
  { key: "serverErrors.quarantineRoundAddition", note: NEW_HFU_04 },
  { key: "serverErrors.nothingLeftToRecord", note: NEW_HFU_17 },
  { key: "serverErrors.sameDayRepeat", note: NEW_HFU_10 },
  {
    key: "serverErrors.recentDose",
    watch: "పెట్టెను టిక్ చేయండి",
    note:
      `${NEW_HEALTH_FU_02} The save was refused: some animals had this medicine in the last 7 ` +
      "days. The crew must take from it 'check the date first; tick the box only if the vet " +
      "said to give it again', never 'tick the box and save'.",
  },
  { key: "serverErrors.nextDueShortGap", note: NEW_HFU_16 },
  {
    key: "serverErrors.healthBeforePurchase",
    watch: "ముందు తేదీ సరిచూడండి",
    note:
      `${CHANGED_HEALTH_FU_04} A date before the purchase was refused. The crew must take from ` +
      "it 'check the date first; tick the box only for a dose the seller gave', never 'tick " +
      "the box and save': a farm dose saved as the seller's keeps the wrong date.",
  },
  {
    key: "serverErrors.healthBeforePurchaseOther",
    watch: "{tag}ను",
    note:
      `${CHANGED_HEALTH_FU_04} Shown where the seller's box is not offered (a pen, a batch, a ` +
      "treatment, a farm-born animal). '{tag}ను' attaches the case ending to an ear tag (G-17ను): " +
      "check it reads well, as '{tag}కు' in serverErrors.etRepeat.",
  },
  {
    key: "serverErrors.beforePurchaseNotBought",
    watch: "పెట్టవచ్చు",
    note:
      `${NEW_HEALTH_FU_04} 'పెట్టవచ్చు' (may be put) for 'can be marked': an option is ` +
      "'టిక్ చేయవచ్చు', as the box's other sentences say.",
  },
  // ---- kidding history ----
  {
    key: "kidding.history.colostrumYes",
    watch: "2 గంటల్లో",
    note:
      "Changed in te-fu-01: the fact is colostrum within 2 h of birth (colostrum_within_2h). " +
      "తాగింది / తాగలేదు says whether the kid drank it; do not change it to 'జున్ను పాలు " +
      "ఇవ్వలేదు' (frontend-06, fe-i18n-telugu-15).",
  },
  {
    key: "kidding.history.colostrumNo",
    watch: "2 గంటల్లో",
    note: "Changed in te-fu-01, with colostrumYes: a kid fed colostrum after 2 h is a 'no'.",
  },
  { key: "kidding.history.navelYes", watch: DIP.word, note: NAVEL_DIP },
  { key: "kidding.history.navelNo", watch: DIP.word, note: NAVEL_DIP },
  // ---- duty categories ----
  {
    key: "taskCategory.KIDDING_WATCH",
    watch: "పిల్లల కోసం గమనింపు",
    note:
      "Pairs with the kidding_watch headings 'పిల్లల గమనింపు', the owner's overview " +
      `'కిడ్డింగ్ వాచ్' (owner.overview.watch) and ${KIDDING_WATCH_SMS}. Option: 'ఈత గమనింపు' ` +
      "for all; change them together.",
  },
  {
    key: "taskCategory.KIDDING_DUE",
    watch: "పిల్లల పుట్టుక",
    note:
      "'పిల్లల పుట్టుక' (the kids' birth) for 'Birth due', while the nav (nav.kidding), the " +
      "kidding page and the kidding_due title say ప్రసవం. Pick one word and change them together " +
      "(te-fu-02).",
  },
  {
    key: "taskCategory.DEWORMING",
    watch: deworm.word,
    note:
      `${CHANGED_DEWORM} The health form's event type (eventType.DEWORMING) says the same. ` +
      DEWORM_ALTERNATIVE,
  },
  {
    key: "taskCategory.SPRAYING",
    watch: "పిచికలు",
    note: "పిచికలు are sparrows; spraying is పిచికారీ (fe-i18n-telugu-13, frontend-06).",
  },
  {
    key: "taskCategory.DISINFECTION",
    watch: "వ్యాధి నివారణ శుభ్రం",
    note: "The duty titles say క్రిమిసంహారం for disinfect; this chip says 'disease-prevention cleaning' (frontend-06).",
  },
  {
    key: "taskCategory.REBREED",
    watch: "తిరిగి సంతానం",
    note: "'Again offspring', not 'breed again' (fe-i18n-telugu-13, frontend-06).",
  },
  { key: "taskCategory.INSURANCE", watch: "భీమా", note: INSURANCE_SPELLING },
  // ---- mortality causes ----
  {
    key: "mortalityCause.ENTEROTOXAEMIA",
    watch: "ఎంటరోటాక్సీమియా",
    note: "The vaccine programme calls it చిటుకు రోగం (ET).",
  },
  {
    key: "mortalityCause.GOAT_POX_SUSPECTED",
    watch: "మేక మచ్చలు",
    note: "'Goat spots': the duty titles say మేకల మశూచి (fe-i18n-telugu-13, frontend-06).",
  },
  {
    key: "mortalityCause.COCCIDIOSIS",
    watch: "కొక్సిడియోసిస్",
    note: "Spelled కాక్సిడియోసిస్ in the kids' coccidiosis duty.",
  },
  {
    key: "mortalityCause.PREDATION",
    watch: "సంహారం",
    note: "Reads as slaughter; the cause is an attack by dogs or wild animals (fe-i18n-telugu-13, frontend-06).",
  },
  {
    key: "mortalityCause.DYSTOCIA",
    watch: "కష్టపడిన ప్రసవం",
    note: "Awkward; fe-i18n-telugu-13 proposes 'కష్ట ప్రసవం' (frontend-06).",
  },
  // ---- other keys ----
  {
    key: "health.form.vetLabel",
    watch: "వెట్",
    note:
      "The vet is 'వెట్' here and in the duty titles, 'పశువైద్యుడు' in the herd-round and " +
      "health-form warnings (hfu-04, hfu-16, hfu-17). Pick one word.",
  },
  { key: "health.form.alreadyRecordedLeftOut", note: NEW_HFU_10 },
  { key: "health.form.alreadyRecordedLeftOutOne", note: NEW_HFU_10 },
  { key: "health.form.alreadyRecordedLeftOutOpen", note: NEW_HFU_10 },
  { key: "health.form.includeSameDayRepeats", note: NEW_HFU_10 },
  { key: "health.validation.productForPenSets", note: NEW_HFU_10 },
  { key: "health.validation.repeatPenTooLarge", note: NEW_HFU_10 },
  { key: "health.form.nextDueShortWarning", note: NEW_HFU_16 },
  { key: "health.form.nextDueShortWarningOne", note: NEW_HFU_16 },
  { key: "health.form.nextDueShortWarningRepeat", note: NEW_HFU_16 },
  { key: "health.form.nextDueShortWarningRepeatOne", note: NEW_HFU_16 },
  { key: "health.form.nextDueShortConfirm", note: NEW_HFU_16 },
  {
    key: "health.form.givenBeforePurchase",
    watch: "రికార్డు",
    note:
      `${NEW_HFU_16} 'అమ్మకందారు రికార్డు' (the seller's record): a record is నమోదు ` +
      "elsewhere, but this is the seller's own card, so రికార్డు may be right.",
  },
  {
    key: "health.form.givenBeforePurchaseHint",
    note:
      `${CHANGED_HEALTH_FU_04} The second sentence replaces 'the rounds will not ask for it ` +
      "again': a round still asks when the dose was given too young or is no longer recent.",
  },
  {
    key: "health.form.givenBeforePurchaseHint",
    watch: "చరిత్రగా మాత్రమే",
    note:
      `${CHANGED_QV2} The second sentence now says a seller's vaccine counts only with its ` +
      "certificate number or the card seen (else history only), and never for a quarantine duty.",
  },
  {
    key: "health.validation.beforePurchaseOnlyDose",
    watch: "టిక్ తీసేయండి",
    note:
      `${CHANGED_HEALTH_FU_04} The old sentence told the crew to clear the withdrawal date; ` +
      "this one must only say to untick the box when the farm gave the dose, and never to " +
      "delete a withdrawal date.",
  },
  { key: "health.form.alreadyDosedLeftOut", note: NEW_HFU_17 },
  { key: "health.form.alreadyDosedMarked", note: NEW_HFU_17 },
  { key: "health.form.alreadyDosedAll", note: NEW_HFU_17 },
  { key: "health.form.closeDutyAlreadyDosed", note: NEW_HFU_17 },
  { key: "health.toast.dutyClosedAlreadyDosed", note: NEW_HFU_17 },
  {
    key: "health.toast.dutyClosedNobodyDue",
    watch: "ఏ మేకకూ",
    note:
      `${NEW_QV2_REPAIR} After a quarantine step closed with no dose because nobody on its list ` +
      "needed it today (too young, not due its booster, already given the full drench).",
  },
  {
    key: "health.toast.dutyClosedDeferred",
    watch: "వదిలేసిన మేకలకు తర్వాత",
    note:
      `${NEW_QV2_REPAIR} After a quarantine step closed with no dose because every goat on it ` +
      "waits for later (a fever, a pregnancy, the drench spacing): they get it on their catch-up " +
      "day or after release. 'మిగిలిన టీకా రోజున' reuses the catch-ups' word.",
  },
  {
    key: "health.toast.drenchLaterOnly",
    watch: "నీళ్లు తాగడం లేదు",
    note:
      `${NEW_QV2_REPAIR} A drench record that dosed nobody: the goats ticked 'not drinking' ` +
      "({tags}) are on tomorrow's drench catch-up.",
  },
  {
    key: "serverErrors.oneVaccineProduct",
    watch: "ఆ టీకా ఒక్కటే ఉన్న సీసాను",
    note:
      `${NEW_QV2_REPAIR3} Shown when a quarantine ET + TT duty is saved with one vaccine ticked ` +
      "but the combined ET + TT vial chosen: the crew must take from it 'if you gave that vial, " +
      "tick both; if you gave only one vaccine, pick the vial of that vaccine alone'. 'సీసా' is " +
      "the vial, as in the vaccination guide.",
  },
  {
    key: "health.form.recentDoseWarning",
    watch: "వేయమంటేనే",
    note:
      `${NEW_HEALTH_FU_02} Shown above the pen's list when animals in it already had this ` +
      "medicine within a few days of the date in the box. One sentence: every such goat, and " +
      "the latest of their dates (each goat's row shows its own). The crew must take from " +
      "it: 'these were dosed on that date; if you are finishing that job, change the date " +
      "to it; dose them again only if the vet said so'. 'వేయమంటేనే' (only if he tells you to " +
      "give) follows the vet word 'పశువైద్యుడు' of the other health warnings.",
  },
  { key: "health.form.recentDoseWarningOne", note: NEW_HEALTH_FU_02 },
  {
    key: "health.form.recentDoseRow",
    watch: "వేశారు",
    note:
      `${NEW_HEALTH_FU_02} The mark beside one goat's tag in the list: it was already given ` +
      "this medicine on that date. Same verb as health.form.alreadyDosedLeftOut ('వేశారు').",
  },
  {
    key: "health.form.useRecentDate",
    watch: "వాడండి",
    note:
      `${NEW_HEALTH_FU_02} A button: it puts that date in the date box so the treatment is ` +
      "finished on its own date. If 'తేదీ వాడండి' reads oddly, an option is '{date} తేదీ పెట్టండి'.",
  },
  {
    key: "health.form.useRecentDateHint",
    watch: "మందు అవశేష కాలం",
    note:
      `${NEW_HEALTH_FU_02} Under the button: the set is then saved under the earlier date, so ` +
      "the withdrawal end date must still be counted from the day the goats are dosed. The " +
      "withdrawal word follows the glossary (TE_CORE_TERMS.withdrawal).",
  },
  {
    key: "health.form.recentDoseAck",
    watch: "మళ్లీ వేయమన్నారు",
    note:
      `${NEW_HEALTH_FU_02} The tick box that lets the set be saved. It must read as the vet's ` +
      "order (a repeat, or the next dose of a course), not as 'I have checked'.",
  },
  {
    key: "health.form.otherProductSameDay",
    watch: "తప్పుకుంటాయి",
    note:
      `${NEW_HEALTH_FU_02} Information only (no tick): the same goats have another medicine ` +
      "name recorded that day. 'తప్పుకుంటాయి' (drop out of the list): if it reads oddly, an " +
      "option is 'అప్పుడు అవి లిస్టులో ఉండవు'.",
  },
  { key: "health.form.otherProductSameDayOne", note: NEW_HEALTH_FU_02 },
  { key: "health.form.nothingLeft", note: NEW_HEALTH_FU_02 },
  {
    key: "health.form.productOrCheck",
    watch: "పరీక్ష",
    note:
      `${NEW_HEALTH_FU_02} The name box's label for a clinical exam or a dung check: పరీక్ష ` +
      "follows the exam labels (eventType.EXAM, eventType.FECAL_EXAM).",
  },
  {
    key: "purchases.dialog.createAnimalsHint",
    watch: "మేకల మశూచి",
    note: "Changed in te-fu-01 from 'మేక మచ్చలు' (goat spots) to the duty titles' మేకల మశూచి.",
  },
  { key: "purchases.dialog.createAnimalsHint", watch: `నాలుగు ${deworm.word}లు`, note: CHANGED_DEWORM },
  {
    key: "pagination.records",
    watch: "నమోదులు",
    note: "Changed in te-fu-01 from 'రికార్డ్‌లు'.",
  },
  {
    key: "breeding.ultrasoundRedirect.description",
    watch: "సంతానోత్పత్తి నమోదు",
    note: "Changed in te-fu-01 from 'బ్రీడింగ్ రికార్డ్'.",
  },
  ...(
    [
      "simulation.event.class.femaleWeaner",
      "simulation.event.class.maleWeaner",
      "simulation.token.weaner",
      "simulation.token.weaners",
      "planner.stage.femaleWeaners",
      "planner.stage.maleWeaners",
    ] as const
  ).map((key) => ({
    key,
    watch: "పాలు మానిన",
    note: "Changed in te-fu-01 from 'పాలవిడిచిన మేక(లు)': a weaner is a weaned kid, పాలు మానిన పిల్ల.",
  })),
  {
    key: "simulation.token.weaning",
    watch: "పాలు మాన్పించడం",
    note: "Changed in te-fu-01 from 'పాల విడిచడం', to the weaning duty's word.",
  },
  // ---- te-fu-02 ----
  {
    key: "kidding.dialog.navelLabel",
    watch: "ముంచారా?",
    note:
      "Changed in te-fu-02 from 'ముంచారు' (they dipped it), which read as a statement that the " +
      "dip was done, to the question 'ముంచారా?' over the yes / no / not-recorded choice. Dip is " +
      `the glossary's ${DIP.word}, as in kidding.history.navelYes and navelNo.`,
  },
  { key: "owner.overview.watch", watch: "కిడ్డింగ్ వాచ్", note: KIDDING_WATCH_OWNER },
  { key: "owner.overview.description", watch: "కిడ్డింగ్ వాచ్", note: KIDDING_WATCH_OWNER },
  { key: "tasks.form.animalHelp", watch: deworm.word, note: CHANGED_DEWORM },
  { key: "health.page.description", watch: `${deworm.word}లు`, note: ALIGNED_DEWORM },
  { key: "health.log.emptyDescription", watch: `${deworm.word}లు`, note: ALIGNED_DEWORM },
  {
    key: "animalDetail.healthEvents.emptyDescription",
    watch: `${deworm.word}లు`,
    note: ALIGNED_DEWORM,
  },
  { key: "purchases.form.historyHint", watch: `${deworm.word}లు`, note: CHANGED_DEWORM },
  {
    key: "simulation.help.field.costs.vet_per_animal_per_year",
    watch: `${deworm.word}ల`,
    note:
      "Changed in te-fu-02 from 'పురుగుమందుల' (pesticides) to the glossary's deworming word: the " +
      "English says dewormers.",
  },
  {
    key: "screening.check.description",
    watch: `ఒక్కో ${TE_PEN.one} దగ్గరికి వెళ్లండి`,
    note:
      "Changed in te-fu-02 from 'ఒక్కో దొడ్డికి వెళ్లండి', which can be heard as 'go to the " +
      "toilet'. The crew word test reads it aloud (gate step 1).",
  },
  {
    key: "animals.validation.workflowBuckets",
    watch: "కోలుకునే దశ",
    note:
      "Changed in te-fu-02 from 'రికవరీ' to the RECOVERY pen's own label, కోలుకునే దశ. " +
      "'వర్క్‌ఫ్లో రికార్డులు' is still English.",
  },
  { key: "breeding.form.dateAsOfHint", note: NEW_BREEDING_02 },
  {
    key: "breeding.form.chooseMaleTitleOnDate",
    watch: "జతకు",
    note:
      `${CHANGED_BREEDING_FU_02} It said '{date}న మందలో ఉన్న {noun}ను ఎంచుకోండి' (the buck ` +
      "who was in the herd on {date}), but the list's pens are judged on today: it is now " +
      "'choose a buck for the service (జత) on {date}'. 'జత' (the service, bred) follows " +
      "breeding.ultrasound.ceilingHint.",
  },
  { key: "breeding.form.departedBuckCleared", note: NEW_BREEDING_02 },
  { key: "picker.candidates.departedSuffix", note: NEW_BREEDING_02 },
  { key: "serverErrors.sireLeftHerd", note: NEW_BREEDING_02 },
  {
    key: "breeding.sire.semenNotRecorded",
    watch: "వీర్యం ఇచ్చిన",
    note:
      `${NEW_BREEDING_09} 'వీర్యం ఇచ్చిన మగ మేక' (the buck that gave the semen) names the ` +
      "sire of an AI straw; the form's label breeding.form.semenSireLabel says 'వీర్యం మగ మేక'.",
  },
  { key: "breeding.sire.notRecorded", note: NEW_BREEDING_09 },
  {
    key: "breeding.sire.offFarm",
    watch: "బయటి",
    note:
      `${NEW_BREEDING_09} 'బయటి మగ మేక' (an outside buck): a seller's or a neighbour's buck, ` +
      "not one of the farm's own. Give the crew's word if they say it differently.",
  },
  {
    key: "breeding.sire.offFarmPhrase",
    note:
      `${NEW_BREEDING_09} It fills {buck} in breeding.ultrasound.description, so the ` +
      "sentence reads '{date} న బయటి మగ మేకతో సంభోగం'.",
  },
  {
    key: "breeding.ultrasound.descriptionSemen",
    watch: "{method}",
    note:
      `${NEW_BREEDING_09} {method} is the method label (enum method), which stays 'AI' / ` +
      "'AI (సెక్స్డ్)' in English letters: confirm the crew reads AI, or give their word for " +
      "artificial insemination.",
  },
  { key: "finance.loading", watch: "ఆర్థికం", note: FINANCE_WORD },
  { key: "finance.loadFailed", watch: "ఆర్థికం", note: FINANCE_WORD },
  { key: "finance.retry", watch: "ఆర్థికం", note: FINANCE_WORD },
  {
    key: "simulation.help.field.sales.festival_hold_months",
    watch: "బక్రీద్",
    note:
      "Changed in te-fu-02: adds what the English says and the Telugu dropped, the festival " +
      "price (పండుగ ధరకు) and that Telangana herds are readied for Bakrid.",
  },
  // ---- animals-01: the goats already on the farm ----
  {
    key: "animals.create.sourcePurchased",
    watch: "కొత్తగా కొన్నది",
    note:
      `${CHANGED_ANIMALS_01} The first entry mode (was 'కొనుగోలు చేయబడింది'): a goat bought now, ` +
      "which starts its 45-day quarantine.",
  },
  {
    key: "animals.create.sourceExistingPurchased",
    watch: "ముందే కొన్నది",
    note:
      `${NEW_ANIMALS_01} The owner-only entry mode for a goat bought before the farm used the ` +
      "app: no quarantine. It sits beside 'చారిత్రక ఫారం-జన్మ దిగుమతి' (sourceBorn, unchanged), " +
      "which the owner may want to read 'ఇప్పటికే ఫారంలో ఉంది – ఇక్కడే పుట్టింది' to match.",
  },
  { key: "animals.create.noGrantHint", note: CHANGED_ANIMALS_01 },
  { key: "animals.create.chooseBucket", note: NEW_ANIMALS_01 },
  { key: "animals.create.existingPurchasedNote", note: NEW_ANIMALS_01 },
  { key: "animals.create.recentPurchaseHint", note: NEW_ANIMALS_01 },
  { key: "animals.create.historicalExpenseHint", note: NEW_ANIMALS_01 },
  { key: "animals.create.saveAndAddAnother", note: NEW_ANIMALS_01 },
  { key: "animals.validation.chooseBucket", note: NEW_ANIMALS_01 },
  { key: "animals.validation.existingNoQuarantine", note: NEW_ANIMALS_01 },
  { key: "animals.validation.historicalPriceNeedsDate", note: NEW_ANIMALS_01 },
  { key: "dashboard.welcome.step1Description", note: CHANGED_ANIMALS_01 },
  { key: "dashboard.welcome.step1Cta", note: CHANGED_ANIMALS_01 },
  { key: "dashboard.welcome.step1NewPurchaseDescription", note: NEW_ANIMALS_01 },
  { key: "dashboard.welcome.step1NewPurchaseCta", note: NEW_ANIMALS_01 },
  {
    key: "purchases.releasePen",
    watch: "క్వారంటైన్ తర్వాత",
    note: `${NEW_ANIMALS_01} {pen} is the pen label (మగ పిల్లలు for a batch of males, ఫౌండేషన్ otherwise).`,
  },
  {
    key: "purchases.releasePenMixed",
    watch: "ఆడవి {female}, మగవి {male}",
    note:
      `${NEW_ANIMALS_FU_01} The batch page of an older batch holding both sexes: {female} and ` +
      "{male} are the pen labels (ఫౌండేషన్, మగ పిల్లలు). 'ఆడవి'/'మగవి' (the females/the " +
      "males) must read as the goats of this batch; 'మగవి మగ పిల్లలు' repeats మగ, so an option " +
      "is 'ఆడ మేకలు {female} దొడ్డికి, మగ మేకలు {male} దొడ్డికి' as in " +
      "taskGen.quarantine_release_mixed.",
  },
  {
    key: "purchases.releasePenException",
    note:
      `${NEW_ANIMALS_FU_01} One line under that sentence per goat placed elsewhere: {tag} is ` +
      "her ear tag and {pen} the pen label ('B12-02: ప్రసూతి'). No Telugu words of its own; " +
      "check the colon reads as 'goes to'.",
  },
  // ---- ui-bug-05: a purchase batch's ear tags ----
  {
    key: "purchases.form.createStubs",
    watch: "క్వారంటైన్‌లో మేక స్టబ్‌లను సృష్టించండి",
    note:
      "Changed in ui-bug-05: drops the bracketed 'ఆటో ట్యాగ్‌లు B…-001…', which promised the " +
      "old generated tags. The ear-tags box above it now says how blank tags are numbered.",
  },
  {
    key: "purchases.earTags.label",
    watch: "ఒక్కో లైన్‌కు",
    note:
      `${NEW_UI_BUG_05} Writes లైన్‌కు, while the arrival-weights help beside it writes ` +
      "లైనుకు (purchases.form.weightsHelp_one): pick one spelling for both.",
  },
  {
    key: "purchases.earTags.countMismatch",
    note: `${NEW_UI_BUG_05} Shown when the number of tags is not the number of goats.`,
  },
  {
    key: "purchases.earTags.pairing",
    watch: "మొదటి బరువు మొదటి ట్యాగ్ ఉన్న మేకది",
    note:
      `${NEW_UI_BUG_05} The crew must read it as 'write the tags in the same order as the ` +
      "weights: the first weight is the goat with the first tag'; a weight on the wrong goat " +
      "skews its growth record.",
  },
  { key: "purchases.earTags.duplicate", note: NEW_UI_BUG_05 },
  { key: "purchases.earTags.taken", note: NEW_UI_BUG_05 },
  { key: "purchases.earTags.lineTooLong", note: NEW_UI_BUG_05 },
  {
    key: "purchases.autoTags.label",
    watch: "సంఖ్యలు ఇస్తుంది",
    note:
      `${NEW_UI_BUG_05} {batch} is filled with purchases.autoTags.batchNo (బ్యాచ్ నం. in angle ` +
      "brackets), since a batch's number is known only once it is created: read the two together.",
  },
  { key: "purchases.autoTags.batchNo", note: NEW_UI_BUG_05 },
  {
    key: "serverErrors.tagReserved",
    watch: "కొనుగోలు బ్యాచ్‌లకు మాత్రమే",
    note:
      `${NEW_UI_BUG_05} Shown when a typed tag (Add animal, a kid's tag at kidding, a batch's ` +
      "ear tags) has the B12-01 shape the batches number their goats with.",
  },
  // ---- ui-bug-06: the Animals list ----
  {
    key: "animals.filter.searchPlaceholder",
    watch: "ట్యాగ్ లేదా పేరు",
    note:
      "Changed in ui-bug-06 from 'ట్యాగ్‌తో వెతకండి…' (search by tag): the box also finds a goat " +
      "by name. The words are the animal picker's (picker.animal.searchPlaceholder); read both.",
  },
  {
    key: "animals.list.sortNeedsOnePage",
    watch: "క్రమంలో అమర్చడం",
    note:
      `${NEW_UI_BUG_06} Shown above the table when the list runs past one page and the Tag, ` +
      "Age and Weight headers stop sorting. 'క్రమంలో అమర్చడం' (arranging in order) stands for " +
      "sorting, and 'ఫిల్టర్ చేయండి' keeps the English 'filter' the page's selects already use " +
      "(animals.filter.byBucket); మగ/ఆడ are the sex filter's own labels. The crew must read it " +
      "as 'pick a pen or male/female first, then sort'.",
  },
  // ---- breeding-01 round 3: the kidding dialog's note ----
  {
    key: "kidding.dialog.outcomeNoteQuarantine",
    watch: "అంతకు ముందు వాటిని బయటకు తీయకండి",
    note:
      `${NEW_BREEDING_01_KIDDING_NOTE} Shown when the dam (bought in kid) is still in her ` +
      "purchase quarantine. The crew must read it as 'keep the kids with her in the quarantine " +
      "pen until the batch's release; do not take them out before it': taking them to the " +
      "recovery pen early breaks the quarantine.",
  },
  {
    key: "kidding.dialog.parentsDamOnly",
    watch: "మగ మేక నమోదు కాలేదు",
    note:
      `${NEW_BREEDING_01_KIDDING_NOTE} Fills {parents} in the three kidding notes when the ` +
      "service names no herd buck (an off-farm buck, or an AI straw): the kids get their dam, " +
      "and no sire, on record.",
  },
  // ---- duties-01: the recurring-duty confirmation ----
  {
    key: "tasks.recurConfirm.body",
    note:
      "Unchanged, and now true for cleaning too: completing a recurring duty schedules the next " +
      "one on {date}. Shown above tasks.recurConfirm.verifyNote for a cleaning duty; read the " +
      "two together.",
  },
  {
    key: "tasks.recurConfirm.reworkBody",
    watch: "తిరిగి పంపారు",
    note:
      `${NEW_DUTIES_01} Shown instead of tasks.recurConfirm.body when the supervisor sent the ` +
      "duty back. The crew must read it as 'do it again; the next days' duties stay as they " +
      "are', not that the schedule was cancelled.",
  },
  {
    key: "tasks.recurConfirm.verifyNote",
    watch: "సూపర్‌వైజర్",
    note:
      `${NEW_DUTIES_01} 'సూపర్‌వైజర్' is the loanword for whoever verifies (the Cleaner ` +
      "Manager or the owner); if the crew says మేనేజర్ for that person, use it. The crew must " +
      "read it as 'the check comes later and does not move the next cleaning'.",
  },
  { key: "tasks.recurConfirm.verifyNote", watch: "తనిఖీ", note: VERIFY_WORD },
  {
    key: "kidding.dialog.outcomeNoteWithDam",
    watch: "{parents}",
    note:
      "Changed in breeding-01 round 3: 'తల్లి/తండ్రి లింక్' became {parents}, filled by " +
      "kidding.dialog.parentsDamSire or kidding.dialog.parentsDamOnly; read the note with each.",
  },
  // ---- batch 4's late clusters (entered by feeding-fu-03) ----
  { key: "worker.loadFailed.title", note: NEW_UI_BUG_02 },
  {
    key: "worker.loadFailed.description",
    watch: "మళ్ళీ ప్రయత్నించు నొక్కండి",
    note:
      `${NEW_UI_BUG_02} It names the tablet's Retry button by its label, common.retry: if the ` +
      "button register question changes that label, change this sentence with it.",
  },
  { key: "serverErrors.feedPriceNeedsFinance", note: NEW_UI_BUG_03 },
  {
    key: "feeding.dispensedToast",
    note:
      "Changed in ui-bug-04 from 'మేత నమోదు అయింది.' (feeding recorded) to name the pen, shift, " +
      "ration and kg recorded; no native speaker has read it.",
  },
  ...(
    [
      "feeding.overPlan.confirm",
      "feeding.overPlan.yes",
      "feeding.overPlan.change",
      "feeding.entry.undo",
      "feeding.entry.correct",
      "feeding.entry.voided",
      "feeding.entry.summary",
      "feeding.log.col.actions",
      "feeding.void.title",
      "feeding.void.description",
      "feeding.void.reasonLabel",
      "feeding.void.defaultReason",
      "feeding.void.reasonRequired",
      "feeding.void.confirm",
      "feeding.void.cancelling",
      "feeding.void.keep",
      "feeding.void.toast",
      "feeding.correct.title",
      "feeding.correct.original",
      "feeding.correct.description",
      "feeding.correct.onlyCancel",
      "feeding.correct.submit",
      "serverErrors.feedingVoidNotAllowed",
      "serverErrors.feedingAlreadyCancelled",
    ] as const
  ).map((key) => ({ key, note: NEW_UI_BUG_04 })),
  {
    key: "feeding.entry.correct",
    watch: "సరిచేయి",
    note:
      `${BUTTON_REGISTER} Since feeding-fu-03 this button is also on every Dispensing history ` +
      "row the owner or the Farm Manager may correct, read out with the entry and its date.",
  },
  { key: "feeding.entry.undo", watch: "రద్దు చేయి", note: BUTTON_REGISTER },
  { key: "common.cancel", watch: "రద్దు చేయి", note: BUTTON_REGISTER },
  { key: "common.retry", watch: "మళ్ళీ ప్రయత్నించు", note: BUTTON_REGISTER },
  { key: "feeding.void.toast", watch: "చేరింది", note: KILO_AGREEMENT },
  { key: "feeding.void.description", watch: "చేరుతుంది", note: KILO_AGREEMENT },
  { key: "feeding.dispensedToast", watch: "నమోదైంది", note: KILO_AGREEMENT },
  ...(["feedingInventory.col.reorderAt", "feedingInventory.cardMeta"] as const).map((key) => ({
    key,
    watch: "హెచ్చరిక",
    note: CHANGED_FEEDING_05,
  })),
  ...(
    [
      "feedingInventory.cardMetaNoAlerts",
      "tasks.openStock",
      "feedingInventory.reorder.noAlerts",
      "feedingInventory.reorder.edit",
      "feedingInventory.reorder.editAria",
      "feedingInventory.reorder.title",
      "feedingInventory.reorder.hint",
      "feedingInventory.reorder.label",
      "feedingInventory.reorder.save",
      "feedingInventory.reorder.saving",
      "feedingInventory.reorder.savedToast",
      "feedingInventory.reorder.offToast",
      "feedingInventory.lowFilter.showing",
      "feedingInventory.lowFilter.showAll",
      "feedingInventory.lowFilter.empty",
      "feedingInventory.validation.levelRequired",
      "feedingInventory.validation.levelPositive",
      "feedingInventory.validation.levelMax",
      "feedingInventory.validation.levelGrams",
    ] as const
  ).map((key) => ({ key, note: NEW_FEEDING_05 })),
  ...(["feeding.ration.statusAutomatic", "feeding.ration.idleDescription"] as const).map((key) => ({
    key,
    note: CHANGED_FEEDING_FU_02,
  })),
  // ---- duties-03: who a new duty goes to ----
  {
    key: "tasks.form.intro",
    watch: "ముందే ఎంచుకోబడుతుంది",
    note:
      "Changed in duties-03; no native speaker has read it. Added: the category picks the role " +
      "that usually does it (Cleaning → Cleaner, Feeding → Feeder), and it can be changed. Check " +
      "'మామూలుగా చేసే పాత్ర' (the role that usually does it).",
  },
  {
    key: "tasks.form.assignmentRequired",
    note:
      `${NEW_DUTIES_03} Shown to the Farm Manager under Assignment until he picks a role or a ` +
      "worker; the server's refusal reads the same.",
  },
  {
    key: "tasks.form.ownerOnlyNote",
    note:
      `${NEW_DUTIES_03} Shown only to the owner, who left both pickers empty: the duty stays on ` +
      "the owner's own list and no worker's tablet gets it.",
  },
  {
    key: "tasks.form.cannotComplete",
    watch: "చేయలేదు",
    note:
      `${NEW_DUTIES_03} Beside a greyed-out role (the read-only Auditor) and its workers. ` +
      "'చేయలేదు' can also read as the past 'did not complete'; an option is 'ఈ పాత్రలోని వారు " +
      "పనులను పూర్తి చేయలేరు' (the people in this role cannot complete duties).",
  },
  {
    key: "tasks.toast.createdFor",
    note:
      `${NEW_DUTIES_03} {assignee} is a worker's name or a role name (Cleaner, Feeder) as the ` +
      "farm stored it, often in English.",
  },
  // ---- ui-bug-07: the dashboard's Ultrasounds card ----
  { key: "dashboard.ultrasounds.withheldTitle", note: CHANGED_UI_BUG_07 },
  { key: "dashboard.ultrasounds.withheldDescription", note: CHANGED_UI_BUG_07 },
  {
    key: "dashboard.ultrasounds.emptyDescription",
    watch: "వాయిదా వేయబడిన",
    note:
      "Unchanged; seen while reading ui-bug-07's card. 'వాయిదా వేయబడిన' means postponed, but " +
      "the English says scans scheduled in the next 7 days. An option is 'తర్వాతి 7 రోజుల్లో " +
      "చేయాల్సిన గర్భ పరీక్షలు ఇక్కడ కనిపిస్తాయి' (pregnancy checks to be done in the next 7 days).",
  },
  // ---- feeding-fu-03: the two Add stock hints ----
  {
    key: "feedingInventory.addStockHint",
    watch: "మళ్ళీ చేర్చకండి",
    note:
      "Changed in feeding-fu-03; no native speaker has read it. Shown to the owner (and whoever " +
      "records money) in Add stock. They must read it as 'this is for feed arriving now; if the " +
      "crew already added this delivery, do not add it again: record the bill on the ఆర్థికం " +
      "page (nav.finance) as a Feed (మేత) expense'. Adding it twice overstates the stock and can " +
      "keep the Feed stock duty closed. Check సరుకు for a delivery and సిబ్బంది for the crew: " +
      "both are new to the catalog, which says కార్మికులు for the workers elsewhere.",
  },
  {
    key: "feedingInventory.priceHint",
    watch: "ఆర్థికం",
    note:
      "Changed in feeding-fu-03 from 'ధరను వారే నమోదు చేస్తారు' (they enter the price), which " +
      "sent the owner to Add stock and so to adding the crew's delivery twice. Shown to the crew " +
      "in Add stock instead of the price: they must read it as 'give the bill to the owner or " +
      "accountant; they record it on the ఆర్థికం page'.",
  },
  // ---- ui-bug-02-fu: the board the server refused to load, the toaster's name ----
  {
    key: "worker.loadFailed.server",
    watch: "మళ్ళీ ప్రయత్నించు నొక్కండి",
    note:
      `${NEW_UI_BUG_02_FU} The worker must read it as 'the signal is fine, the server sent an ` +
      "error: tap Retry, and tell the manager if it keeps failing'. 'ఇలాగే జరిగితే' (if it " +
      "happens like this) carries 'keeps happening'; 'ఇలాగే జరుగుతూ ఉంటే' says it more " +
      "plainly. It names the Retry button by its label, common.retry: change it with that " +
      "label if the button register question changes it.",
  },
  {
    key: "common.notifications",
    note:
      "New in ui-bug-02-fu: read aloud by a screen reader as the name of the toast area, " +
      "followed by its shortcut (alt+T). The same word as team.notifications.action.",
  },
  // ---- frontend-02: the refusal's real reason ----
  {
    key: "serverErrors.withdrawal",
    watch: "{until} వరకు",
    note:
      `${NEW_FRONTEND_02} Shown when a sale or cull is refused. {until} is the LAST withdrawal ` +
      "day, and that day is still blocked (the sale can go the next day). Check that " +
      "'{until} వరకు' reads as 'up to and including'; if not, an option is '{until} తో సహా " +
      "(ఆ రోజు కూడా)'. The English 'until' has the same question for the owner.",
  },
  { key: "serverErrors.movementRestricted", note: NEW_FRONTEND_02 },
  {
    key: "serverErrors.inQuarantine",
    note:
      `${NEW_FRONTEND_02} {release_date} is the day the batch's day-45 release duty is due ` +
      "(బ్యాచ్ విడుదల పని).",
  },
  {
    key: "serverErrors.inQuarantinePen",
    note:
      `${NEW_FRONTEND_02} For a goat in the quarantine pen that belongs to no purchase batch (an ` +
      "old goat entered there): it is moved out by hand before it can be sold.",
  },
  { key: "serverErrors.notPregnant", note: NEW_FRONTEND_02 },
  {
    key: "serverErrors.illegalMove",
    watch: "{to}కి",
    note:
      `${NEW_FRONTEND_02} {from}, {to} and {allowed} are pen names (bucket labels: ` +
      "'ఫౌండేషన్', 'ప్రసూతి', 'గర్భం B'); {allowed} is a comma list. The case ending is glued to " +
      "the label: 'ప్రసూతికి', but 'గర్భం Bకి'. Check both read naturally.",
  },
  { key: "serverErrors.illegalMoveNoneAllowed", note: NEW_FRONTEND_02 },
  {
    key: "serverErrors.feedShortage",
    watch: "కలిపి ఉంది",
    note:
      `${NEW_FRONTEND_02} Shown in the dispense dialog: {mix} is the ration's name (often ` +
      `English, 'Maintenance 75:25'), {available} and {needed} are kg. ${MIX_VERB}`,
  },
  {
    key: "serverErrors.ownerDeleteBlocked",
    watch: "బృందం పేజీ",
    note:
      `${NEW_FRONTEND_02} Shown to a farm owner who tries to delete their account. 'బృందం పేజీ' ` +
      "names the Team page by its menu label (nav.team).",
  },
  {
    key: "worker.unknownError",
    watch: "నమోదు కాలేదు",
    note:
      `${NEW_FRONTEND_02} The tablet's toast when the server refuses a duty action it has no ` +
      "sentence for; {code} is 'E' and the error number (E409), left in Latin letters for the " +
      "manager. The worker must read it as 'it was not saved: tell the manager'.",
  },
  { key: "feeding.dispense.mixFeed", watch: "కలపండి", note: `${NEW_FRONTEND_02} ${MIX_VERB}` },
  // ---- breeding-04: the scan's three answers, no pre-filled kidding or health answers ----
  {
    key: "taskGen.pregnancy_recheck",
    watch: "మళ్లీ",
    note:
      `${NEW_BREEDING_04} The vet's duty after a scan that could not tell. It follows ` +
      "taskGen.pregnancy_check ('గర్భ పరీక్ష', 'జత' for bred); check 'మునుపటి స్కాన్‌లో " +
      "ఖచ్చితంగా తెలియలేదు' reads as 'the last scan was not sure'.",
  },
  {
    key: "breeding.scan.result.notSure",
    watch: "ఖచ్చితంగా తెలియదు",
    note:
      `${NEW_BREEDING_04} The third answer of the scan: the worker must read it as 'the scan ` +
      "could not tell; check her again', never as 'not pregnant'. The design draft (UI audit) " +
      "wrote 'తెలియదు, మళ్లీ చూడాలి' without ఖచ్చితంగా.",
  },
  { key: "breeding.scan.result.pregnant", note: NEW_BREEDING_04 },
  { key: "breeding.scan.result.notPregnant", note: NEW_BREEDING_04 },
  { key: "breeding.scan.result.required", note: NEW_BREEDING_04 },
  {
    key: "breeding.scan.recheckHint",
    watch: "జత తర్వాత",
    note:
      `${NEW_BREEDING_04} {days} is 14, {max} is 60 and {date} the last day a recheck may be ` +
      "planned. 'జత' (bred) follows taskGen.pregnancy_check.",
  },
  { key: "breeding.scan.validation.recheckClosed", note: NEW_BREEDING_04 },
  {
    key: "breeding.scan.validation.notSureTooEarly",
    watch: "చాలా ముందే",
    note:
      `${NEW_BREEDING_04} Shown when 'Not sure' is chosen for a scan before the planned ` +
      "pregnancy check ({date}, day {days} = 32 after the service): it must read as 'too early, " +
      "no scan can show a pregnancy before that check', not as 'not pregnant'. 'జత' (bred) and " +
      "'గర్భ పరీక్ష' follow taskGen.pregnancy_check.",
  },
  { key: "breeding.toast.recheckPlanned", note: NEW_BREEDING_04 },
  {
    key: "kidding.easeRequired",
    watch: "ఈత",
    note:
      `${NEW_BREEDING_04} It says ఈత (the farm word for an animal giving birth), while the ` +
      "field it sits under is 'ప్రసవ సుగమత' (kidding.form.ease) and the catalog's kidding noun " +
      "is ప్రసవం (kidding.noun.parturition). Pick one word for the crew and change the others " +
      "with it.",
  },
  {
    key: "kidding.kid.statusRequired",
    watch: "చనిపోయి పుట్టింది",
    note:
      `${NEW_BREEDING_04} It names the three choices in plain words, while the options read ` +
      "'బతికుంది', 'మృత జననం' and 'మరణించింది' (kidStatus enum labels). Check a worker matches " +
      "'చనిపోయి పుట్టింది' to 'మృత జననం' and 'తర్వాత చనిపోయింది' to 'మరణించింది', or align " +
      "the option labels with this sentence.",
  },
  { key: "kidding.kid.sexRequired", note: NEW_BREEDING_04 },
  { key: "health.form.typeRequired", note: NEW_BREEDING_04 },
  // ---- breeding-05: a pregnancy check or loss stops at day 200 ----
  { key: "breeding.ultrasound.validation.afterCeiling", note: BREEDING_05_AFTER_CEILING },
  { key: "breeding.loss.validation.afterCeiling", note: BREEDING_05_AFTER_CEILING },
  {
    key: "breeding.ultrasound.ceilingHint",
    watch: "అసలు రోజునే",
    note:
      `${NEW_BREEDING_05} Shown when a service waiting for its pregnancy check is more than ` +
      "200 days old: {date} is day 200 after the service. The worker must read it as 'enter " +
      "the real day she was checked, on or before {date}', not as 'enter {date}'. 'జత' (bred) " +
      "and 'గర్భ పరీక్ష' follow taskGen.pregnancy_check.",
  },
  {
    key: "breeding.loss.ceilingHint",
    watch: "దొంగ చూడి",
    note:
      `${NEW_BREEDING_05} 'దొంగ చూడి' for a false pregnancy (a doe that looks pregnant but ` +
      "never kids): confirm the crew says it, or give their word. 'అసలు చూడి కాకపోతే' must " +
      "read as 'if she was never really pregnant'. 'చూడి' (pregnant) follows " +
      "breeding.pregnancy.open and 'జత' (bred) taskGen.pregnancy_check.",
  },
  // ---- breeding-fu-02: lists, windows and quarantine refusals that say what they do ----
  {
    key: "breeding.form.dateAsOfOld",
    watch: "మేకపోతును",
    note:
      `${NEW_BREEDING_FU_02} Replaces breeding.form.dateAsOfHint under the breeding date ` +
      "when the date is more than {days} (200) days ago: the doe and buck lists then show " +
      "today's goats, and a buck sold, culled or dead since is not in them. It says " +
      "'లిస్టుల్లో' and 'మేకపోతు' where the hint it replaces says 'జాబితాలు' and the form's " +
      "labels 'మగ మేక' (breeding.noun.male): pick one word for each.",
  },
  {
    key: "breeding.sire.notInRecords",
    watch: "రికార్డుల్లో లేని",
    note:
      `${NEW_BREEDING_FU_02} The register's sire for a pregnancy recorded with no herd buck ` +
      "and a note: an off-farm buck, or the farm's own buck sold before the app was set up. " +
      "{note} is the owner's own words. It replaces 'బయటి {noun}: {note}' (an outside buck), " +
      "which was wrong for the farm's old buck; with no note the register still says " +
      "breeding.sire.offFarm ('బయటి మగ మేక').",
  },
  {
    key: "breeding.pregnancy.sireOffFarm",
    watch: "యాప్‌లో లేనిది",
    note:
      `${CHANGED_BREEDING_FU_02} The choice for a buck with no record in the app: the ` +
      "seller's or a neighbour's buck, or a farm buck sold before go-live. It said " +
      "'బయటి {noun} (అమ్మినవారిది లేదా పక్కవారిది)'.",
  },
  {
    key: "breeding.pregnancy.preview.ekdPassed",
    watch: "గడువు మీరినట్టు",
    note:
      `${NEW_BREEDING_FU_02} Shown under the expected kidding date when it has already ` +
      "passed (a doe bought late in pregnancy, or recorded late): her kidding duty (taskGen." +
      "kidding_due) is dated on it and is overdue at once. The crew must take from it 'watch " +
      "her closely, she can kid any day', not 'something is wrong with the record'. ఈత " +
      "(kidding) follows kidding.header.record; the rest of this preview says ప్రసవం.",
  },
  {
    key: "kidding.validation.dateAfterWindowEstimated",
    watch: "నిర్ధారించిన {days} రోజులు",
    note:
      `${NEW_BREEDING_FU_02} The kidding form's refusal for a doe bought in kid (an ` +
      "estimated service date) when the date is after {date}: {days} (200) days after her " +
      "pregnancy was confirmed, or today, whichever is sooner. 'గర్భం నిర్ధారించిన {days} " +
      "రోజులు' must read as '200 days after the pregnancy was confirmed'; if it does not, an " +
      "option is 'గర్భం నిర్ధారించిన రోజు నుండి {days} రోజులు'. It says ఈత where the " +
      "rest of the form says ప్రసవం (kidding.noun.parturition).",
  },
  {
    key: "serverErrors.awaitsQuarantineRelease",
    watch: "విడుదల పని",
    note:
      `${NEW_BREEDING_FU_02} Shown on the duty board, the tablet and the breeding page when ` +
      "a doe that kidded in her purchase quarantine is weaned, her weaning duty skipped, or a " +
      "new pregnancy recorded for her, before her batch's day-45 release. The crew must take " +
      "from it 'do the batch's release duty first', not 'wait'. 'విడుదల పని' (the release " +
      "duty) follows serverErrors.inQuarantine.",
  },
  {
    key: "serverErrors.quarantineNoRelease",
    watch: "మిగిలి లేదు",
    note:
      `${NEW_BREEDING_FU_02} Shown when a pregnancy or a kidding is recorded for a doe in ` +
      "the quarantine pen that no batch release will move (a home-bred doe isolated there): " +
      "{tag} is her tag. It must read 'she has to be moved out of the quarantine pen first', " +
      "and 'క్వారంటైన్ దొడ్డిలో' follows serverErrors.inQuarantinePen.",
  },
  // ---- breeding-fu-01: the herd sire of record; a loss as long as a kidding ----
  {
    key: "breeding.loss.estimatedWindow",
    watch: "నిర్ధారించిన రోజు నుండి",
    note:
      `${NEW_BREEDING_FU_01} Shown instead of breeding.loss.ceilingHint for a doe bought in ` +
      "kid (an estimated service date) once the farm's today is past {date}, 200 days after her " +
      "pregnancy was confirmed (the last day her kidding can be recorded too). The worker must " +
      "read it as 'enter the real day of the loss, on or before {date}', not as 'enter {date}'. " +
      "The draft's bracket read '(నిర్ధారించిన 200 రోజుల వరకు)': the day count is now {days} " +
      "and 'రోజు నుండి' (from the day) is added. The false-pregnancy sentence and 'దొంగ చూడి' " +
      "are breeding.loss.ceilingHint's.",
  },
  {
    key: "breeding.pregnancy.herdSireTitle",
    watch: "మేకపోతుల్లో",
    note:
      `${NEW_BREEDING_FU_01} The owner's picker title when naming which of the farm's bucks ` +
      "covered a doe whose service nobody recorded; {date} is the estimated service date. It " +
      "must read 'any male that was in our herd on {date}', not 'a buck ready to breed today'. " +
      "మేకపోతు follows purchases.dialog.purposeSire; 'మగ మేక' follows breeding.noun.male.",
  },
  {
    key: "picker.candidates.sireLeft",
    note:
      `${NEW_BREEDING_FU_01} Appended to a buck's row in that picker: {status} is the enum ` +
      "status label ('అమ్మబడింది', 'మరణించింది', 'తొలగించబడింది') and {date} the day he " +
      "left. Check '{date}న అమ్మబడింది' reads naturally for each of the three.",
  },
  {
    key: "serverErrors.sireNotInHerd",
    watch: "అంచనా సంభోగం తేదీన",
    note:
      `${NEW_BREEDING_FU_01} Shown when the named buck was sold, culled or dead by the ` +
      "estimated service date (or born after it). The draft said 'అంచనా వేసిన జత తేదీన'; " +
      "'సంభోగం' follows the rest of this dialog (breeding.pregnancy.buckHint). Pick one word " +
      "for the service across the dialog.",
  },
  {
    key: "breeding.pregnancy.youngDoeConfirm",
    watch: "నెలలే",
    note:
      `${NEW_BREEDING_FU_01} A soft check when the doe was under about 5 months old on the ` +
      "estimated service date; {months} is her age then in whole months. The owner must take " +
      "from it 'check that this is the right doe and the estimate is right', not 'she cannot " +
      "be recorded'. The tick beside it is breeding.pregnancy.youngDoeChecked.",
  },
  {
    key: "breeding.ultrasound.validation.pregnantAfterDue",
    watch: "ముందు ప్రసవం నమోదు కాదు",
    note:
      `${NEW_BREEDING_05} Shown when a worker answers 'గర్భం ఉంది' (Pregnant) for a service ` +
      "more than 200 days old with a date after {date}, her expected kidding day (day 150). " +
      "The worker must read it as 'a kidding cannot be recorded before the scan date, so give " +
      "the real day of the check', not as 'enter {date}'. 'అంచనా ప్రసవ తేదీ' follows " +
      "breeding.pregnancy.expectedKiddingLabel; 'జత' (bred) and 'గర్భ పరీక్ష' as in " +
      "breeding.ultrasound.ceilingHint.",
  },
  // ---- ui-bug-08: Record kidding from the header, Record loss on an overdue row ----
  {
    key: "kidding.header.record",
    watch: "ఈత",
    note:
      `${NEW_UI_BUG_08} The header button says ఈత, like kidding.easeRequired, while the ` +
      "queue rows' button on the same page reads 'ప్రసవం నమోదు చేయండి' (kidding.record with " +
      "kidding.noun.parturition). Both open the same kidding form: the header one first asks " +
      "which doe. Pick one word for the crew and change the others with it (see " +
      "kidding.easeRequired).",
  },
  {
    key: "kidding.picker.title",
    watch: "ఈనింది",
    note:
      `${NEW_UI_BUG_08} The picker's question, 'which doe gave birth?'. ఆడ మేక follows ` +
      "kidding.noun.female; ఈనింది is the verb of ఈత.",
  },
  {
    key: "kidding.picker.gestationDay",
    watch: "{day}వ రోజు",
    note:
      `${NEW_UI_BUG_08} Shown on each doe in the picker after 'అంచనా {date} ·' ` +
      "(kidding.table.expected): the day of her pregnancy counted from the service, for " +
      "example 'అంచనా 20 జన 2027 · 105వ రోజు'. Check the crew reads it as the pregnancy " +
      "day, not a calendar date.",
  },
  {
    key: "kidding.picker.empty",
    note: `${NEW_UI_BUG_08} Also shown when a search in the picker finds no doe.`,
  },
  {
    key: "kidding.row.recordLoss",
    watch: "గర్భ నష్టం",
    note:
      `${NEW_UI_BUG_08} The overdue row's button. It matches the form it opens ` +
      "(breeding.loss.title), while the Breeding register's own button for the same form " +
      "(breeding.actions.recordLoss) reads 'నష్టం నమోదు చేయండి'.",
  },
  {
    key: "breeding.ultrasound.ceilingHintPregnant",
    watch: "పాత గర్భ పరీక్ష నమోదు",
    note:
      `${NEW_BREEDING_05} Shown instead of breeding.ultrasound.ceilingHint once Pregnant is ` +
      "picked for a service more than 200 days old. 'మేక ఇప్పుడు చూడితో ఉండదు' must read as " +
      "'she cannot still be carrying now', and 'పాత గర్భ పరీక్ష నమోదు' as 'you are entering " +
      "an old check late'. {date} is her expected kidding day: the latest allowed, not the day " +
      "to enter. Wording follows breeding.ultrasound.validation.pregnantAfterDue.",
  },
  {
    key: "tasks.feedStockAutoClosed",
    watch: "ఏ రకమూ",
    note:
      "Changed in feed-reorder-fu-01 from 'నిల్వ హెచ్చరిక స్థాయి కంటే ఎక్కువ ఉంది' (stock is " +
      "above the alert level), which was wrong when an alert turned off at 0 kg closed the duty. " +
      `${FEED_REORDER_FU_01} It must read 'no item is below its alert level now', never 'the ` +
      "stock is fine'. రకం / రకాలు (item) follows the duty title taskGen.feed_reorder_group; " +
      "the wording follows feedingInventory.lowFilter.empty.",
  },
  {
    key: "tasks.feedStockAutoClosedLevel",
    watch: "ఆపినందుకు",
    note:
      `New in feed-reorder-fu-01. ${FEED_REORDER_FU_01} The manager must take from it: 'someone ` +
      "changed or turned off an alert level, so this reminder closed; look at the stock before " +
      "you stop buying'. 'ఆపినందుకు' (turned off) follows feedingInventory.reorder.offToast " +
      "('హెచ్చరికలు ఆపేశాం'); if 'హెచ్చరిక స్థాయిని … ఆపినందుకు' reads oddly, an option is " +
      "'హెచ్చరిక స్థాయిని మార్చినందుకు లేదా హెచ్చరికలు ఆపినందుకు'. 'నిల్వ చూడండి' is also the " +
      "Open stock link's label (tasks.openStock).",
  },
  {
    key: "feeding.plan.segmentStepUp",
    watch: "దాణా క్రమంగా పెంచాలి",
    note:
      `${NEW_DECISION_7_EXTRAS} The feeding plan's label for males just moved into the Male ` +
      "kids pen (bought males after quarantine): their first 14 days on the 60:40 mix, before " +
      "the 50:50 finisher. The crew must take from it 'these newcomers stay on the gentler mix " +
      "for two weeks; no finisher yet'. If 'దాణా క్రమంగా పెంచాలి' (raise the feed step by step) " +
      "reads as 'add a little every day', an option is 'మొదటి 14 రోజులు 60:40 దాణా, తర్వాతే " +
      "ఫ్యాటెనింగ్ దాణా'.",
  },
  {
    key: "animals.retainAsSire.badge",
    watch: "సంతానోత్పత్తికి",
    note:
      `${NEW_DECISION_7_EXTRAS} The badge on a buck the owner keeps as a future sire (the ` +
      "animals list and his profile), and the root of the Keep / Stop action and its " +
      "confirmations. సంతానోత్పత్తి is the Breeding pen's own label (enum bucket.BREEDING); if " +
      "the crew says it another way for a buck, an option is 'మేకపోతుగా ఉంచినది'.",
  },
  {
    key: "purchases.dialog.purposeFattening",
    watch: "మాంసానికి",
    note:
      `${NEW_DECISION_7_EXTRAS} The default answer to 'What are they for?' on a male batch. ` +
      "Bakrid buyers buy live goats; if 'మాంసానికి' (for meat) reads wrong for that market, an " +
      "option is 'పెంచి అమ్మడానికి' (to raise and sell).",
  },
  {
    key: "worker.weighingNeedsWeights",
    watch: "బరువుల కాగితాన్ని",
    note:
      `${NEW_DUTIES_FU_03} The Animal Mover reads it on the tablet after tapping Done on the ` +
      "weigh-day round. He must take from it: 'the weights are not in the app yet; give the " +
      "paper weigh sheet to the manager and tap ‘పూర్తయింది’ again once they are entered; if " +
      "nobody could weigh, tell the manager', never 'skip the round'. 'బరువుల కాగితం' (the weigh " +
      "sheet) is a coined phrase: if the crew says it another way (for example 'బరువుల షీట్'), " +
      "use their word. ‘పూర్తయింది’ is the Done button's label (worker.complete): change this " +
      "sentence with it. 'తూకం వేయలేకపోతే' (could not weigh) sits beside బరువు (weight): check " +
      "that both read naturally.",
  },
  // ---- animals-fu-02: the purchase form's ear tags, the Animals list ----
  {
    key: "purchases.earTags.countMismatch_one",
    watch: "రాయండి",
    note:
      `${NEW_ANIMALS_FU_02} Shown for a batch of one goat given more than one tag, in place of ` +
      "purchases.earTags.countMismatch ('1 చెవి ట్యాగ్‌లు'). It says 'రాయండి' (write) where " +
      "the plural sentence says 'ఇవ్వండి' (give): pick one verb for both.",
  },
  {
    key: "purchases.earTags.lineInvalid",
    watch: "కనిపించని అక్షరాన్ని",
    note:
      `${NEW_ANIMALS_FU_02} Shown when a tag line was pasted from a spreadsheet with its ` +
      "weight after a tab (OSM-1, a tab, then 21.5 on one line), or carries another hidden " +
      "character; {line} is the line number. The buyer must take from it 'put only the tag " +
      "on this line; the weights go in their own box'. It writes '{line}వ లైన్' where " +
      "purchases.earTags.lineTooLong writes 'లైను {line}': pick one form for both.",
  },
  {
    key: "serverErrors.earTagRace",
    watch: "మరో నమోదు",
    note:
      `${NEW_ANIMALS_FU_02} Shown when another save (an animal added, a kid's tag, another ` +
      "batch) took one of this batch's ear tags in the same moment; nothing was saved. " +
      "'మరో నమోదు' (another entry) stands for 'another save'. The buyer must take from it " +
      "'check the tags, then press Confirm again'; the server then names a tag already used.",
  },
  {
    key: "serverErrors.generatedTagRace",
    watch: "బ్యాచ్ ట్యాగ్‌లు",
    note:
      `${NEW_ANIMALS_FU_02} The same for a batch left to number its goats B12-01 …: nothing ` +
      "was saved, and pressing Confirm again gives the batch fresh numbers.",
  },
  {
    key: "animals.filter.searchAriaLabel",
    watch: "ట్యాగ్ లేదా పేరుతో",
    note:
      `${CHANGED_ANIMALS_FU_02} The search box's name for a screen reader; it said 'ట్యాగ్ ` +
      "ద్వారా మేకలను వెతకండి'. Read it with animals.filter.searchPlaceholder.",
  },
  {
    key: "animals.pageDescription",
    watch: "ట్యాగ్ లేదా పేరుతో",
    note: `${CHANGED_ANIMALS_FU_02} It ended 'లేదా ట్యాగ్‌తో వెతకండి'.`,
  },
  {
    key: "animals.empty.noneActive",
    watch: "ఇప్పుడు ఫారంలో",
    note:
      `${NEW_ANIMALS_FU_02} The Animals list's title when no goat is on the farm now (it said ` +
      "'ఇంకా మేకలు లేవు', no animals yet), above an 'అన్ని స్థితులు' button that lists the " +
      "goats sold, dead or culled. It must read 'none on the farm today', not 'the farm never " +
      "had any'.",
  },
  {
    key: "serverErrors.sirePurposeMale",
    watch: "మేకపోతులుగా",
    note:
      `${NEW_DECISION_7_EXTRAS} Shown only if a female batch is sent as breeding bucks (the ` +
      "form hides the choice for a female batch). మేకపోతు (buck) follows purchases.dialog." +
      "purposeSire and purchases.detail.purposeSire.",
  },
  // ---- te-fu-03: what the native-speaker session must see ----
  {
    key: "taskGen.insurance_renewal",
    watch: "భీమా",
    note:
      "Spelled భీమా, as the insurance register and the duty chip (taskCategory.INSURANCE) spell " +
      "it; the standard spelling is బీమా. frontend-06 changes every భీమా value together (te-fu-03).",
  },
  {
    key: "team.notifications.class.kidding_watch",
    watch: "పిల్లల పుట్టుక నిఘా",
    note:
      `${TE_FU_03_PACKET} The SMS alert class 'పిల్లల పుట్టుక నిఘా' ` +
      "(team.notifications.class.kidding_watch) is a fourth name for the kidding watch, beside " +
      "the duty titles' 'పిల్లల గమనింపు' (kidding_watch, kidding_watch_due), the chip's " +
      "'పిల్లల కోసం గమనింపు' and the owner's overview 'కిడ్డింగ్ వాచ్'; నిఘా is the word for " +
      "surveillance (police watch). Change it with the others.",
  },
  {
    key: "breeding.pregnancy.preview.duties",
    watch: "పిల్లల గమనింపు",
    note:
      "Changed in te-fu-03 from 'ప్రసవ గమనింపు' to the kidding-watch duty's own heading, " +
      "'పిల్లల గమనింపు' (taskGen.kidding_watch): the preview names the duties the doe will get. " +
      "It changes with the kidding-watch names.",
  },
  {
    key: "pagination.showing",
    watch: "మొత్తం {total}",
    note:
      "Changed in te-fu-03 from '{total} {label}లో {first}–{last} చూపుతున్నాం', which glued the " +
      "locative onto the list's plural noun ('120 నమోదులులో'). The noun now leads, with a " +
      "colon, so no case ending touches it. {label} is pagination.records or the list's own " +
      `plural noun; under the kidding history it reads '${PAGINATION_EXAMPLE}'.`,
  },
  {
    key: "kidding.history.paginationLabel",
    watch: "{parturition} నమోదులు",
    note:
      "The noun in front of the range line under the kidding history (pagination.showing, " +
      `changed in te-fu-03): '${PAGINATION_EXAMPLE}'. {parturition} is kidding.noun.parturition ` +
      `('${shown("kidding.noun.parturition")}'), so it reads '${KIDDING_RECORDS}'; check ` +
      "whether the compound form 'ప్రసవ నమోదులు' reads better.",
  },
  {
    key: "purchases.review.financeEntry",
    watch: "ఫైనాన్స్",
    note:
      `${TE_FU_03_PACKET} The purchase review's line for the expense it records says 'ఫైనాన్స్ ` +
      "ఎంట్రీ' (finance entry), while the Finance page is titled ఆర్థికం (finance.title, and " +
      "te-fu-02's finance.loading / loadFailed / retry). Use ఆర్థికం, for example 'ఆర్థిక నమోదు'.",
  },
  // Each watch holds the bare HS, so the flag goes stale once HS has its name.
  { key: "health.round.quarantineAddWarning", watch: "CCPP లేదా HS", note: HS_NAME },
  { key: "health.round.quarantineNote", watch: "CCPP లేదా HS", note: HS_NAME },
  { key: "health.round.quarantineNoteOne", watch: "CCPP లేదా HS", note: HS_NAME },
  { key: "health.round.quarantineNoteClosed", watch: "(CCPP, HS)", note: HS_NAME },
  { key: "health.round.quarantineNoteClosedOne", watch: "(CCPP, HS)", note: HS_NAME },
  ...(
    ["health.round.quarantineAddWarning", "health.round.quarantineNote", "health.round.quarantineNoteOne"] as const
  ).map((key) => ({ key, watch: "ఇంకా తెరిచి ఉంటే", note: ROUND_STILL_OPEN })),
  { key: "purchases.dialog.createAnimalsHint", watch: "ET + TT →", note: BARE_ACRONYMS },
  ...(
    [
      "health.form.nextDueShortWarning",
      "health.form.nextDueShortWarningOne",
      "health.form.nextDueShortWarningRepeat",
      "health.form.nextDueShortWarningRepeatOne",
      "serverErrors.nextDueShortGap",
    ] as const
  ).map((key) => ({ key, watch: "తదుపరి తేదీ", note: NEXT_DUE_WORD })),
  {
    key: "eventType.DEWORMING",
    watch: deworm.word,
    note:
      `${TE_FU_03_PACKET} The health form's record type and the health log's badge for a ` +
      "deworming: the glossary word, as the duty chip (taskCategory.DEWORMING) and the " +
      `Deworming programme (taskGen.programme.deworming) say. ${DEWORM_ALTERNATIVE}`,
  },
  { key: "tasks.tab.awaiting", watch: "ధృవీకరణ", note: `${TE_FU_03_PACKET} ${VERIFY_WORD}` },
  {
    key: "tasks.verify",
    watch: "ధృవీకరించు",
    note:
      `${TE_FU_03_PACKET} ${VERIFY_WORD} The button also uses the plain imperative, like the ` +
      "four under the button-register question (common.cancel and the rest).",
  },
  { key: "status.ACTIVE", watch: "సక్రియం", note: ANIMAL_ACTIVE },
  { key: "status.CULLED", watch: "తొలగించబడింది", note: `${TE_FU_03_PACKET} ${CULLED_WORD}` },
  {
    key: "serverErrors.alreadyTerminal",
    watch: "తొలగించబడింది",
    note:
      "Changed in te-fu-03 from 'తీసివేయబడింది' to the CULLED status label's word " +
      `(status.CULLED). ${CULLED_WORD}`,
  },
  // hfu-09: voiding a wrong health record, and the labels a void can name.
  ...(
    [
      "health.table.actions",
      "health.void.action",
      "health.void.title",
      "health.void.reasonLabel",
      "health.void.reasonRequired",
      "health.void.scopeLegend",
      "health.void.scopeEvent",
      "health.void.scopeEntry",
      "health.void.askAgain",
      "health.void.askAgainHint",
      "health.void.withdrawalConfirm",
      "health.void.withdrawalConfirmEntry",
      "health.void.restrictionStays",
      "health.void.voided",
      "health.void.toast",
      "health.void.toastOne",
      "health.void.unasked",
      "health.void.unaskedQuarantine",
      "health.void.unaskedAge",
      "health.void.vetCheckClosed",
      "health.void.catchUpLink",
      "health.void.ledgerUnchanged",
      "health.void.voiding",
      "health.void.keep",
      "health.void.previewLoading",
      "health.void.previewFailed",
      "health.round.combinedHint",
      "taskGen.programme.tt",
      "taskGen.programme.pre_kidding",
      "taskGen.programme.johnes",
      "serverErrors.withdrawalVoidAck",
      "serverErrors.healthAlreadyVoided",
      "serverErrors.healthVoidOwnerOnly",
    ] as const
  ).map((key) => ({ key, note: NEW_HFU_09 })),
  {
    key: "health.void.catchUpCreated",
    watch: "క్యాచ్-అప్ రౌండ్",
    note:
      `${NEW_HFU_09} This line calls the catch-up 'క్యాచ్-అప్ రౌండ్', while its duty title ` +
      "(taskGen.health_record_void_catch_up_round) and the quarantine catch-up's say " +
      "'మిగిలిన టీకా'. Choose one word for the crew and use it in both.",
  },
  {
    key: "taskGen.health_record_void_catch_up_round",
    watch: "మిగిలిన టీకా",
    note:
      `${NEW_HFU_09} The duty a void puts on the board for the vaccines its goats now owe; ` +
      "compare the dialog's 'క్యాచ్-అప్ రౌండ్' (health.void.catchUpCreated).",
  },
  {
    key: "taskGen.programme.black_quarter",
    watch: "జబ్బవాపు",
    note: `${NEW_HFU_09} Check that the crew knows Black Quarter as 'జబ్బవాపు'.`,
  },
  {
    key: "taskGen.programme.anthrax",
    watch: "దొమ్మ రోగం",
    note: `${NEW_HFU_09} Check that the crew knows Anthrax as 'దొమ్మ రోగం'.`,
  },
  {
    key: "taskGen.programme.anti_coccidial",
    watch: "కాక్సిడియోసిస్",
    note:
      `${NEW_HFU_09} The anti-coccidial drench (amprolium for kids of 1-3 months): is ` +
      "'కాక్సిడియోసిస్ నివారణ మందు' a word the crew uses, or do they name the drug?",
  },
  // ui-bug-01: the owner's Plan and Money notice on the Team page.
  {
    key: "team.roleChange.title",
    watch: "ప్లాన్, డబ్బు లెక్కలు",
    note:
      `${NEW_UI_BUG_01} 'ప్లాన్, డబ్బు లెక్కలు' stands for the app's Plan and Money pages; ` +
      `is it how the owner would say them? ${UI_BUG_01_NAME}`,
  },
  {
    key: "team.roleChange.titlePlan",
    watch: "ప్లాన్ పేజీలు",
    note:
      `${NEW_UI_BUG_01} Shown when a team admin already gave Money back and only Plan is ` +
      `missing. ${UI_BUG_01_NAME}`,
  },
  {
    key: "team.roleChange.titleMoney",
    watch: "డబ్బు లెక్కలు",
    note:
      `${NEW_UI_BUG_01} Shown when a team admin already gave Plan back and only Money is ` +
      `missing. ${UI_BUG_01_NAME}`,
  },
  ...(["team.roleChange.body", "team.roleChange.bodyPlan", "team.roleChange.bodyMoney"] as const).map(
    (key) => ({ key, watch: "మెనూలో", note: `${NEW_UI_BUG_01} ${UI_BUG_01_NAV}` }),
  ),
  {
    key: "team.roleChange.keep",
    watch: "ఇలాగే ఉంచండి",
    note: `${NEW_UI_BUG_01} The button that keeps the Farm Manager without Plan and Money.`,
  },
  {
    key: "team.roleChange.giveBack",
    note: `${NEW_UI_BUG_01} The button that gives Plan and Money back to the role.`,
  },
  {
    key: "team.roleChange.givenBack",
    watch: "మళ్లీ కనిపిస్తాయి",
    note: `${NEW_UI_BUG_01} The confirmation after Give back. ${UI_BUG_01_NAME}`,
  },
  {
    key: "team.roleChange.kept",
    watch: "ఉన్నట్టే",
    note: `${NEW_UI_BUG_01} The confirmation after Keep as is. ${UI_BUG_01_NAME}`,
  },
  {
    key: "serverErrors.roleChangeNoticeClosed",
    watch: "నిర్ణయం",
    note:
      `${NEW_UI_BUG_01} Shown when the notice was already answered in another tab. 'సూచన' ` +
      "was avoided for 'notice' because the app already uses it for a suggestion; the " +
      "sentence speaks of the decision (నిర్ణయం) instead.",
  },
  {
    key: "serverErrors.roleChangeOwnerOnly",
    note: `${NEW_UI_BUG_01} Shown to a team admin who is not the farm owner.`,
  },
  // ---- feeding-fu-04: feeding page polish ----
  {
    key: "feeding.overPlan.confirm",
    watch: "మాత్రమే మిగిలాయి",
    note:
      `${CHANGED_FEEDING_FU_04} It said 'ఇది ప్రణాళిక ({plan} కిలోలు) కంటే ఎక్కువ' (more than ` +
      "the plan), but {plan} is what the shift's plan still asks for after the entries already " +
      "recorded, not the whole shift. The feeder must take from it 'only this much of this " +
      "shift is left to feed; are you sure you gave more?'. 'మిగిలాయి' agrees with the plural " +
      "'కిలోలు'. 'షిఫ్ట్' is the feeding page's word for a feeding round, morning, afternoon or " +
      "night (feeding.log.col.shift). For a new entry only: the Correct dialog asks " +
      "feeding.correct.overPlanConfirm.",
  },
  {
    key: "feeding.overPlan.confirmDone",
    watch: "మొత్తం ఇప్పటికే నమోదైంది",
    note:
      `${NEW_FEEDING_FU_04} Shown in place of feeding.overPlan.confirm when nothing of the ` +
      "shift's plan is left: the whole shift is already recorded and {qty} kg would be extra. " +
      "The feeder must take from it 'this shift is already fed in full; record this much more " +
      "only if it was really given'. 'నమోదైంది' agrees with ప్రణాళిక (the plan), not with కిలోలు.",
  },
  {
    key: "feeding.overPlan.notRecorded",
    watch: "నమోదు కాలేదు",
    note:
      `${NEW_FEEDING_FU_04} A toast in place of feeding.overPlan.confirm when the feeder ` +
      "closed the dialog (or left the page) before the question was asked or answered: nothing " +
      "was recorded. The feeder must take from it 'this was NOT saved; if you really gave this " +
      "much, enter it again and press Yes', never 'it was saved'. 'నమోదు కాలేదు', 'నిజంగానే … " +
      "పెట్టి ఉంటే' and 'మళ్లీ నమోదు చేసి' follow serverErrors.acidifierForDoes; ‘అవును’ names " +
      "the question's Yes button (feeding.overPlan.yes). For a new entry only: a correction's " +
      "toast is feeding.correct.notSavedOverPlan.",
  },
  {
    key: "feeding.overPlan.notRecordedDone",
    watch: "మొత్తం ఇప్పటికే నమోదైంది",
    note:
      `${NEW_FEEDING_FU_04} The toast form of feeding.overPlan.confirmDone (the whole shift ` +
      "is already recorded), shown like feeding.overPlan.notRecorded. The feeder must take from " +
      "it 'this extra feed was NOT saved; enter it again and press Yes only if it was really " +
      "given'. Decide it with feeding.overPlan.confirmDone and feeding.overPlan.notRecorded.",
  },
  {
    key: "feeding.dispense.notRecordedFarmChanged",
    watch: "ఫారం మారింది",
    note:
      `${NEW_FEEDING_FU_04} A toast when the farm was switched (or the person signed out) ` +
      "in the few seconds a save spends checking today's plan: the entry was not sent to any " +
      "farm. {entry} is the entry as typed (feeding.entry.summary). The feeder must take from " +
      "it 'this feed was NOT saved; go back to that farm in the app and enter it there', never " +
      "'it was saved'. 'ఫారం మారింది' means the app's selected farm changed, as in " +
      "worker.dutyDiscarded; 'ఆ ఫారం మళ్లీ తెరిచి' means open that farm again in the app, not " +
      "walk back to the farm. 'సైన్ అవుట్' follows farmSelect.signOut.",
  },
  {
    key: "feeding.plan.belowNeed",
    watch: "మేత సరిచూడండి",
    note:
      "Unchanged; listed beside feeding.plan.belowNeedCrew (feeding-fu-04). Only those who can " +
      "change a pen's ration (the owner, the Farm Manager) read this one now; the feed crew " +
      "reads feeding.plan.belowNeedCrew. Read the two together.",
  },
  {
    key: "feeding.plan.belowNeedCrew",
    watch: "ఫారం మేనేజర్‌కు చెప్పండి",
    note:
      `${NEW_FEEDING_FU_04} The feed crew's form of feeding.plan.belowNeed, under a plan line ` +
      "whose amount the farm fixed below what the animals need: the crew cannot change the " +
      "ration, so the warning sends them to the farm manager. The feeder must take from it " +
      "'this pen's fixed amount is short; tell the farm manager', never 'give more on your " +
      "own'.",
  },
  {
    key: "feeding.ration.statusAutomatic",
    watch: "60 రోజులు నిండిన",
    note:
      `${CHANGED_FEEDING_FU_04} It said no weighed adult or weaned kid was here; the plan's ` +
      "mean weight counts only animals 60 days or older, so a kid weighed but moved into its " +
      "pen before day 60 does not count. '60 రోజులు నిండిన' (60 days complete) must read as 'at " +
      "least 60 days old', and 'ఏ మేకకూ … బరువు తూచలేదు' as 'none of them has been weighed yet'.",
  },
  // ---- feeding-fu-04: a correction's own words ----
  {
    key: "feeding.correct.overPlanConfirm",
    watch: "కిలోలుగా సరిచేయాలా",
    note:
      `${NEW_FEEDING_FU_04} The Correct entry dialog's over-plan question. {plan} leaves the ` +
      "entry being corrected out of the shift's total, as the check does ('లెక్కలోకి " +
      "తీసుకోకుండా'). The manager must take from it 'without this entry, only this much of the " +
      "shift is left; change this entry to {qty} kg?', not a new entry. " +
      `${NEVER_RECORD_AGAIN} 'సరిచేయాలా' follows feeding.correct.title.`,
  },
  {
    key: "feeding.correct.overPlanConfirmDone",
    watch: "లెక్కలోకి తీసుకోకుండానే",
    note:
      `${NEW_FEEDING_FU_04} The correction's form of feeding.overPlan.confirmDone, when the ` +
      "rest of the shift is already recorded by other entries. A correction replaces its " +
      "entry, so the question is about the corrected amount, never about kg MORE: it must not " +
      `say 'ఇంకా {qty} కిలోలు'. ${NEVER_RECORD_AGAIN}`,
  },
  {
    key: "feeding.correct.overPlanYes",
    watch: "కిలోలుగా సరిచేయండి",
    note:
      `${NEW_FEEDING_FU_04} The Yes button of the correction's over-plan question: it saves ` +
      `the correction (the entry is replaced), not a new entry. ${NEVER_RECORD_AGAIN}`,
  },
  {
    key: "feeding.correct.notSavedOverPlan",
    watch: "‘సరిచేయి’ నొక్కి ‘అవును’",
    note:
      `${NEW_FEEDING_FU_04} A toast when the Correct entry dialog was closed (or the page left) ` +
      "before its over-plan question was asked or answered. {entry} is the entry being " +
      "corrected; it stays recorded as it was. The reader must take from it 'the correction " +
      "was NOT saved; the old entry is still there; if this amount was really fed instead, " +
      `press Correct on that entry again and choose Yes'. ${NEVER_RECORD_AGAIN} ‘సరిచేయి’ ` +
      "names the entry's Correct button (feeding.entry.correct) and ‘అవును’ the question's Yes. " +
      "'దానికి బదులు' (instead of it) says the amount replaces the entry.",
  },
  {
    key: "feeding.correct.notSavedOverPlanDone",
    watch: "మొత్తం ఇప్పటికే నమోదైంది",
    note:
      `${NEW_FEEDING_FU_04} The toast form of feeding.correct.overPlanConfirmDone, shown like ` +
      "feeding.correct.notSavedOverPlan when the rest of the shift is already recorded by " +
      "other entries. The reader must take from it 'the correction was NOT saved; the old " +
      "entry is still there; correct it again only if this amount was really fed instead', " +
      `never kg MORE. ${NEVER_RECORD_AGAIN}`,
  },
  {
    key: "feeding.correct.notSavedFarmChanged",
    watch: "ఫారం మారింది",
    note:
      `${NEW_FEEDING_FU_04} The correction's form of feeding.dispense.notRecordedFarmChanged: ` +
      "{entry} is the entry being corrected, which stays recorded as it was. The reader must " +
      "take from it 'the correction was NOT saved; the old entry is still there; open that farm " +
      `again and correct it there'. ${NEVER_RECORD_AGAIN} 'సవరణ' follows feeding.correct.submit.`,
  },
  {
    key: "feeding.correct.acidifierAck",
    watch: "అయినా సవరణ సేవ్ చేయండి",
    note:
      `${NEW_FEEDING_FU_04} The ammonium-chloride tick box in the Correct entry dialog (the ` +
      "Record dialog keeps feeding.dispense.acidifierAck). The manager must take from it 'yes, " +
      `this pen really got it: save this correction anyway'. ${NEVER_RECORD_AGAIN}`,
  },
  {
    key: "feeding.correct.acidifierAckRequired",
    watch: "సవరణ సేవ్ చేయాలంటే",
    note:
      `${NEW_FEEDING_FU_04} The tick box's error in the Correct entry dialog (the Record ` +
      `dialog keeps feeding.dispense.acidifierAckRequired). ${NEVER_RECORD_AGAIN}`,
  },
  {
    key: "feeding.correct.notSavedRefused",
    watch: "సరిచేయాలంటే",
    note:
      `${NEW_FEEDING_FU_04} A toast when the server refused a correction after its dialog ` +
      "was closed (short ready mix, a permission): {entry} is the entry being corrected, still " +
      "recorded as it was, and {reason} is the server's sentence (serverErrors.feedShortage, " +
      "serverErrors.feedingVoidNotAllowed and the like; a sentence written for a new entry is " +
      "replaced by common.somethingWentWrong). The reader must take from it 'the correction " +
      "was NOT saved; the old entry is still there; to fix it, press Correct on that entry " +
      `again'. ${NEVER_RECORD_AGAIN} Read it with a {reason} in place.`,
  },
  {
    key: "feeding.correct.notSavedRefusedInDialog",
    watch: "ముందు ఉన్నట్టే నమోదై ఉంది",
    note:
      `${NEW_FEEDING_FU_04} The same refusal while the Correct entry dialog is still open ` +
      "(a toast, and for a short mix the box in the dialog with the Mix feed link): only the " +
      "reason follows, since the form is still there to change. The reader must take from it " +
      `'the correction was NOT saved; the old entry is still there'. ${NEVER_RECORD_AGAIN}`,
  },
  {
    key: "feeding.correct.notSavedAcidifier",
    watch: "‘సరిచేయి’ నొక్కి నిర్ధారణ",
    note:
      `${NEW_FEEDING_FU_04} A toast when a correction to an ammonium-chloride ration for a pen ` +
      "that can hold pregnant or nursing does was refused after its dialog was closed (the page " +
      "could not ask first). {bucket} is the pen. The reader must take from it 'the correction " +
      "was NOT saved; the old entry is still there; if that feed was really given, press Correct " +
      `on the entry again and tick the box'. ${NEVER_RECORD_AGAIN} 'కొత్త మేత' is the ration the ` +
      "correction would record.",
  },
  {
    key: "feeding.correct.notSavedAcidifierInDialog",
    watch: "కింద నిర్ధారణ పెట్టెను",
    note:
      `${NEW_FEEDING_FU_04} The same refusal with the Correct entry dialog still open: the ` +
      "warning and the tick box appear below it. The reader must take from it 'NOT saved; tick " +
      `the box below and press Save correction if it was really fed'. ${NEVER_RECORD_AGAIN} ` +
      "‘సవరణ సేవ్ చేయండి’ names the dialog's button (feeding.correct.submit).",
  },
  {
    key: "feeding.correct.maybeNotSaved",
    watch: "సేవ్ అయ్యిందో లేదో తెలియలేదు",
    note:
      `${NEW_FEEDING_FU_04} A toast when no clear answer came for a correction after its ` +
      "dialog was closed (no signal, a server fault): it may or may not have been saved. The " +
      "reader must take from it 'we do not know: check the feeding entries, and only if this " +
      "entry still shows as it was, press Correct on it again', never 'it was not saved'. " +
      `${NEVER_RECORD_AGAIN} 'ఇప్పటికీ' means 'still', not 'more'.`,
  },
  {
    key: "feeding.correct.maybeNotSavedInDialog",
    watch: "రెండోసారి సేవ్ కాదు",
    note:
      `${NEW_FEEDING_FU_04} The same unknown outcome with the Correct entry dialog still open. ` +
      "The reader must take from it 'we do not know; press Save correction again: it cannot be " +
      `saved twice'. ${NEVER_RECORD_AGAIN} 'రెండోసారి సేవ్ కాదు' must read as 'will not be ` +
      "saved a second time', a promise, not a refusal.",
  },
  {
    key: "feeding.correct.alreadyCancelled",
    watch: "ఈ సవరణతో ఏమీ మారలేదు",
    note:
      `${NEW_FEEDING_FU_04} Shown when the server says the entry was already cancelled. That ` +
      "may be the reader's own earlier correction, saved although its answer was lost, so it " +
      "must never read as 'not corrected' or 'the correction failed'. The reader must take " +
      "from it 'nothing changed now; maybe your own earlier correction did it; check the " +
      `feeding entries'. ${NEVER_RECORD_AGAIN} 'సేవ్ అయి ఉండొచ్చు' must read as 'may have been ` +
      "saved'.",
  },
  {
    key: "worker.endShift.pendingRevocation",
    watch: "సైన్ అవుట్ పూర్తవుతుంది",
    note:
      `${NEW_SECURITY_07} Shown on the PIN pad after a worker taps End shift (షిఫ్ట్ ముగించు, ` +
      "worker.endShift) where the tablet has no signal. The worker is already signed out on " +
      "the tablet; the server is told once the tablet is online again, with nothing for anyone " +
      "to do. The crew must take from it 'you are signed out; the rest happens by itself when " +
      "the net comes back', never 'you are still signed in' or 'wait before handing the tablet " +
      "over'. 'సైన్ అవుట్' follows farmSelect.signOut and 'ఆన్‌లైన్ అయినప్పుడు' follows " +
      "worker.queued; if the crew calls it ending the shift, 'షిఫ్ట్ ముగింపు' is an option.",
  },
  {
    key: "account.password.codeLabel",
    watch: "ఆథెంటికేటర్ కోడ్",
    note:
      `${NEW_SECURITY_04} The label of the code box under 'current password' when the owner ` +
      "changes the password; built like account.password.currentLabel ('for the password " +
      "change'). 'ఆథెంటికేటర్ కోడ్' is login.totpCodeLabel's word; the catalog also spells it " +
      "'ఆథంటికేటర్' (login.totpRecoveryHint, shown under this box): the reviewer picks one " +
      "spelling for both.",
  },
  {
    key: "account.delete.codeLabel",
    watch: "ఆథెంటికేటర్ కోడ్",
    note:
      `${NEW_SECURITY_04} The code box beside account.delete.passwordLabel, built the same way ` +
      "('for the account deletion'). Same spelling question as account.password.codeLabel.",
  },
  {
    key: "team.transfer.codeLabel",
    watch: "ఆథెంటికేటర్ కోడ్",
    note:
      `${NEW_SECURITY_04} The code box under team.transfer.password ('your current password') ` +
      "in the farm-transfer dialog; 'మీ' matches that label.",
  },
  {
    key: "serverErrors.stepUpCodeRequired",
    watch: "కనిపించే కోడ్‌ను నమోదు చేయండి",
    note:
      `${NEW_SECURITY_04} The refusal when the code box was left empty; worded after ` +
      "login.totpPrompt ('the code shown in your authenticator app'), without its '6 digits', " +
      "since a recovery code (XXXXX-XXXXX, login.totpRecoveryHint) is also accepted. It must " +
      "read as 'type the code', never as 'your password is wrong'.",
  },
  {
    key: "team.pin.resetHelp",
    watch: "అన్ని పరికరాల్లోనూ సైన్ అవుట్ అవుతారు",
    note:
      `${NEW_SECURITY_01} The owner reads it in the tablet-PIN dialog (team.pin.title). Its ` +
      "first sentence: the new PIN always signs the worker out of this farm's tablets. Its " +
      "second: only when this farm made the account and the worker has no other farm (owns none, " +
      "works on none) are they signed out everywhere. It must never read as 'always everywhere' " +
      "or 'never on other devices'. 'సైన్ అవుట్' follows account.password's 'అన్ని పరికరాలు " +
      "సైన్ అవుట్ అవుతాయి'; 'ఫారమే' stresses 'this farm itself'. The rest is unchanged.",
  },
  {
    key: "serverErrors.pinMembershipInactive",
    watch: "యాక్టివేట్ చేసి",
    note:
      `${NEW_SECURITY_01} Shown in the PIN dialog when the worker was deactivated meanwhile ` +
      "(another tab, or a manager). It sends the owner to the row's Activate button " +
      "(team.actions.activate, 'యాక్టివేట్ చేయండి'), then back to 'టాబ్లెట్ పిన్ పెట్టు' " +
      "(team.pin.set). It must not suggest the PIN was saved.",
  },
  {
    key: "serverErrors.pinFarmOwner",
    watch: "పాస్‌వర్డ్‌తోనే ప్రవేశిస్తారు",
    note:
      `${NEW_SECURITY_01} The owner tried to give their own membership a tablet PIN; the owner ` +
      "always signs in with the password. 'ప్రవేశిస్తారు' follows team.pin.credentialLabel's " +
      "'ప్రవేశ పద్ధతి' (sign-in method).",
  },
  {
    key: "serverErrors.totpActivationLimited",
    watch: "ఒక గంట తర్వాత",
    note:
      `${NEW_SECURITY_05} Shown in the Account dialog's two-factor box when the owner turns ` +
      "two-factor on, or makes new recovery codes, for the fourth time within an hour. The words " +
      "follow totp.enable ('రెండు-దశల ధృవీకరణ ప్రారంభించండి') and totp.recoveryRegenerate " +
      "('రికవరీ కోడ్‌లను తిరిగి సృష్టించండి'). It must read as 'wait an hour, then it works', " +
      "never as 'your code was wrong' or 'two-factor is broken'.",
  },
  {
    key: "screening.notAvailable",
    watch: "ఏర్పాటు చేయలేదు",
    note:
      `${NEW_UI_BUG_09} Shown in place of the Photo screening page (nav.screening, 'ఫోటో ` +
      "స్క్రీనింగ్') on a server where the feature is off. The owner must take from it 'this " +
      "server does not have it', never 'something failed, try again' or 'you must set it up " +
      "now'. 'సర్వర్' follows worker.loadFailed.server.",
  },
  {
    key: "team.sms.notAvailable",
    watch: "SMS హెచ్చరికలు ఆన్ చేయలేదు",
    note:
      `${NEW_UI_BUG_09} One line on the Team page in place of every worker's SMS settings ` +
      "(team.notifications.action, 'నోటిఫికేషన్లు') on a server that sends no SMS. " +
      "'హెచ్చరికలు' follows team.notifications.classesTitle and 'ఆన్' follows " +
      "team.notifications.classesHint. It must read as 'this server sends no SMS', never as " +
      "'the phone number is wrong'.",
  },
  {
    key: "worker.roster.disabled",
    watch: "టాబ్లెట్ సైన్-ఇన్ ఆఫ్‌లో ఉంది",
    note:
      `${NEW_UI_BUG_09} The shared tablet's first screen, and the tablet-setup screen ` +
      "(worker.setup.title), on a server with tablet sign-in off. The crew must take from it " +
      "'nothing to fix here, tell the manager', never 'check the net' or 'try again'. " +
      "'సైన్-ఇన్' is hyphenated as a noun, as in account.password.toastRevoked; the setup " +
      "screens use 'సైన్ ఇన్' as a verb (worker.setup.description): the reviewer picks one " +
      "spelling. 'మేనేజర్‌ను అడగండి' follows worker.moreDutiesAtLeast_one.",
  },
  {
    key: "worker.roster.empty",
    watch: "బృందం పేజీలో",
    note:
      `${NEW_UI_BUG_09} The tablet's name list when nobody on this farm has a tablet PIN yet; ` +
      "it used to say 'ఈ టాబ్లెట్‌లో ఫారం లేదు' (worker.needFarm.title). The page is named " +
      "with the menu's own word (nav.team, 'బృందం'), not the draft's 'టీమ్'. 'పిన్‌లు " +
      "పెట్టవచ్చు' follows team.pin.set ('టాబ్లెట్ పిన్ పెట్టు').",
  },
  {
    key: "team.pin.validation",
    watch: "{min}–{max} అంకెలు వాడండి",
    note:
      `${CHANGED_UI_BUG_09} Under the PIN field, and as its error, when this server takes a ` +
      "range of lengths ({min} and {max} are numbers, for example 4–12). 'వాడండి', the verb " +
      "the earlier team.pin.help used, replaces 'ఉపయోగించండి'.",
  },
  {
    key: "team.pin.validationExact",
    watch: "సరిగ్గా {n} అంకెలు ఉండాలి",
    note:
      `${NEW_UI_BUG_09} The same line when this server takes one length only (12 in ` +
      "production). It must read as 'exactly 12: not fewer, not more'.",
  },
  {
    key: "team.pin.help",
    watch: "సేవ్ చేసిన తర్వాత మళ్లీ చూపించబడదు",
    note:
      `${CHANGED_UI_BUG_09} Its two length sentences ('4–12 అంకెలను వాడండి…' and '…12 ` +
      "అంకెలుంటాయి') are gone: the field's own line (team.pin.validation, " +
      "team.pin.validationExact) now says the server's length. 'పిన్‌ను' now names what the " +
      "second sentence shares, since the removed sentence no longer comes before it; the rest " +
      "is unchanged.",
  },
  {
    key: "team.pin.generate",
    watch: "{n} అంకెల పిన్ సృష్టించు",
    note:
      `${CHANGED_UI_BUG_09} The button now says the server's length ({n}: 12 in production, ` +
      "fewer on a test server) instead of a fixed 12.",
  },
  {
    key: "worker.roster.rateLimited",
    watch: "నిమిషాలు ఆగండి",
    note:
      `${NEW_SECURITY_02} The tablet's first screen when the server has refused too many name ` +
      "list reads ({minutes} is a number, 5 by default). The saved names may show under it, and " +
      "they still open the PIN pad. 'చాలా ప్రయత్నాలు' follows serverErrors.tooManyAttempts. The " +
      "crew must take from it 'the list is busy for a few minutes', never 'your PIN is blocked'.",
  },
  {
    key: "worker.roster.rateLimited_one",
    watch: "1 నిమిషం ఆగండి",
    note:
      `${NEW_SECURITY_02} The same line when the wait is one minute (singular 'నిమిషం').`,
  },
  {
    key: "worker.roster.offlineSaved",
    watch: "సేవ్ చేసిన పేర్లు",
    note:
      `${NEW_SECURITY_02} Shown above the names when the list could not load (no signal, or ` +
      "the server failed) and the tablet shows the names it saved last time. Tapping a name " +
      "still works. 'సిగ్నల్ లేదు' is the spec's wording; the reviewer checks the crew says " +
      "'సిగ్నల్' for the mobile data signal. 'చూపిస్తున్నాం' (we are showing) speaks as the app.",
  },
  {
    key: "worker.roster.offlineNone",
    watch: "సిగ్నల్ వచ్చాక",
    note:
      `${NEW_SECURITY_02} The same failure when the tablet has no saved names yet, above a ` +
      "Retry button (worker.login.retry). It must read as 'wait for signal, or tap Retry', " +
      "never as 'nobody is on this farm' (worker.roster.empty says that).",
  },
  {
    key: "worker.manageTablet",
    watch: "మరో ఫారానికి",
    note:
      `${NEW_SECURITY_02} A small link at the bottom of the name list (UI-046), in place of the ` +
      "old one-tap 'ఫారం మార్చు', which read like 'change the form'. It opens the manager " +
      "sign-in. The spec gives this wording; check 'ఫారానికి' reads as 'to the farm'.",
  },
  {
    key: "worker.manageTablet.description",
    watch: "బృందాన్ని చూసుకునే మేనేజర్",
    note:
      `${NEW_SECURITY_02} Under 'ఈ టాబ్లెట్‌ను సెటప్ చేయండి' (worker.setup.title) when the ` +
      "manager link opened the sign-in. A worker must take from it 'this is for the manager', " +
      `and the manager 'signing in takes the tablet off this farm'. ${SECURITY_02_TEAM_MANAGER}`,
  },
  {
    key: "worker.manageTablet.refused",
    watch: "అదే ఫారంలో ఉంటుంది",
    note:
      `${NEW_SECURITY_02} Shown when the person who signed in may not move this tablet. It ` +
      "must read as 'nothing changed: the tablet is still on its farm'. " +
      SECURITY_02_TEAM_MANAGER,
  },
  {
    key: "worker.manageTablet.failed",
    watch: "తీయలేకపోయాం",
    note:
      `${NEW_SECURITY_02} Shown when the server could not be reached while moving the tablet. ` +
      "Like worker.manageTablet.refused, it must say the tablet is still on its farm.",
  },
  {
    key: "worker.setup.enrollFailed",
    watch: "సొంత సైన్-ఇన్ అనుమతి",
    note:
      `${NEW_SECURITY_02} A notice after 'Set up this tablet' when the farm was pinned but the ` +
      "tablet got no allowance of its own (the account was not the owner or a team manager, or " +
      `the server did not answer). ${SECURITY_02_ALLOWANCE} ${SECURITY_02_TEAM_MANAGER}`,
  },
  {
    key: "team.tablets.title",
    watch: "కార్మికుల టాబ్లెట్‌లు",
    note: `${NEW_SECURITY_02} The Team page card's title, beside 'బృందం' (nav.team).`,
  },
  {
    key: "team.tablets.description",
    watch: "సొంత సైన్-ఇన్ అనుమతి",
    note:
      `${NEW_SECURITY_02} Under the card's title. 'పేరు నొక్కి సైన్ ఇన్' follows ` +
      `worker.login.description ('మీ పేరు నొక్కండి'). ${SECURITY_02_ALLOWANCE}`,
  },
  {
    key: "team.tablets.empty",
    watch: "ఈ టాబ్లెట్‌ను సెటప్ చేయండి",
    note:
      `${NEW_SECURITY_02} The card with no tablet set up. It quotes the tablet's button ` +
      "(worker.setup.title); change both together.",
  },
  {
    key: "team.tablets.loadFailed",
    watch: "లోడ్ కాలేదు",
    note: `${NEW_SECURITY_02} The card's load error, above Retry; follows worker.login.loadFailed.`,
  },
  {
    key: "team.tablets.name",
    watch: "టాబ్లెట్ {id}",
    note: `${NEW_SECURITY_02} A tablet with no name, by its number ({id}).`,
  },
  {
    key: "team.tablets.thisDevice",
    watch: "ఈ పరికరం",
    note:
      `${NEW_SECURITY_02} A badge on the row of the tablet this page is open on; 'పరికరం' ` +
      "follows account.password's 'ఈ పరికరం మాత్రమే'.",
  },
  {
    key: "team.tablets.setUpBy",
    watch: "సెటప్ చేశారు",
    note:
      `${NEW_SECURITY_02} {name} is a person's name (or email), {date} a date and time. The ` +
      "word order puts the date first ('{date}న').",
  },
  {
    key: "team.tablets.lastUsed",
    watch: "చివరిగా వాడింది",
    note: `${NEW_SECURITY_02} {date} is when the tablet last loaded its name list (hourly).`,
  },
  {
    key: "team.tablets.notUsedYet",
    watch: "ఇంకా వాడలేదు",
    note: `${NEW_SECURITY_02} A tablet set up that has not loaded its name list since.`,
  },
  {
    key: "team.tablets.revoke",
    watch: "అనుమతి తీసేయండి",
    note:
      `${NEW_SECURITY_02} The row's button. 'రద్దు చేయి' is avoided on purpose: it is the ` +
      `Cancel button (common.cancel) of the confirm that follows. ${SECURITY_02_ALLOWANCE}`,
  },
  {
    key: "team.tablets.revokeTitle",
    watch: "అనుమతి తీసేయాలా",
    note: `${NEW_SECURITY_02} The confirm's title.`,
  },
  {
    key: "team.tablets.revokeBody",
    watch: "పిన్‌లు కూడా మార్చండి",
    note:
      `${NEW_SECURITY_02} The confirm's body. The owner must take from it both halves: the ` +
      "tablet loses its own allowance, and workers can still sign in on it with their PINs, so " +
      "a lost tablet also needs new PINs (team.pin.set).",
  },
  {
    key: "team.tablets.revokeConfirm",
    watch: "టాబ్లెట్ అనుమతి తీసేయండి",
    note:
      `${NEW_SECURITY_02} The confirm's destructive button: the row's words with 'టాబ్లెట్', ` +
      "as the glossary puts the tablet word wherever the English says 'tablet'.",
  },
  {
    key: "team.tablets.revoked",
    watch: "తీసేయబడింది",
    note: `${NEW_SECURITY_02} The toast after a revoke.`,
  },
  {
    key: "simulation.festivalMonths.auto",
    watch: "ఆటోమేటిక్ – బక్రీద్ క్యాలెండర్",
    note:
      `${NEW_PLANNING_01} The chip on the Simulation editor's festival months when they follow ` +
      "the embedded Bakrid calendar. 'ఆటోమేటిక్' follows feeding.ration.automaticTitle. The owner " +
      "must take from it 'the app works these months out; I do not type them'.",
  },
  {
    key: "simulation.festivalMonths.autoMonths",
    watch: "బక్రీద్ నెలలు",
    note: `${NEW_PLANNING_01} {months} is a list of calendar months ('మే 2027, మే 2028').`,
  },
  {
    key: "simulation.festivalMonths.autoHelp",
    watch: "తప్పు నెలల్లో పడదు",
    note:
      `${NEW_PLANNING_01} Under the chip. The owner must take from it 'changing the start month ` +
      "or the horizon is safe: the Bakrid price stays on the real Bakrid months'. " +
      PLANNING_01_HORIZON,
  },
  {
    key: "simulation.festivalMonths.customize",
    watch: "సొంత నెలలు పెట్టండి",
    note:
      `${NEW_PLANNING_01} The button that copies the calendar's months as the owner's own list ` +
      "(English 'Customize'). Check that 'పెట్టండి' (set/put) reads as 'enter my own months'.",
  },
  {
    key: "simulation.festivalMonths.reset",
    watch: "బక్రీద్ క్యాలెండర్‌కు మార్చండి",
    note:
      `${NEW_PLANNING_01} Hands the owner's list back to the calendar; it follows ` +
      "feeding.ration.reset ('ఆటోమేటిక్‌కు మార్చండి').",
  },
  {
    key: "simulation.festivalMonths.calendar",
    watch: "క్యాలెండర్ నెలలు",
    note: `${NEW_PLANNING_01} Under the owner's own list: the calendar months its numbers fall on.`,
  },
  {
    key: "simulation.festivalMonths.pastHorizon",
    watch: "లెక్కలోకి రావు",
    note:
      `${NEW_PLANNING_01} {months} are simulation-month numbers past the horizon. The owner ` +
      "must take from it 'these are kept but not used in this run', never 'these are wrong'. " +
      PLANNING_01_HORIZON,
  },
  {
    key: "simulation.festivalMonths.fromDates",
    watch: "తేదీల నుంచి లెక్కిస్తాం",
    note:
      `${NEW_PLANNING_01} In place of the month list while confirmed festival dates are typed ` +
      "(simulation.festival.title, the box below it).",
  },
  {
    key: "simulation.validation.festivalMonths",
    watch: "1 లేదా అంతకంటే ఎక్కువ",
    note:
      `${CHANGED_PLANNING_01} It no longer names the horizon: a month past the horizon is now ` +
      "left out of the run instead of refused (the 5-year preset no longer blocks Run).",
  },
  {
    key: "simulation.help.field.meta.start_year_month",
    watch: "అవే క్యాలెండర్ నెలలపై",
    note:
      `${CHANGED_PLANNING_01} Now says that moving the start month works the Bakrid calendar out ` +
      "again and moves the owner's own festival months with it.",
  },
  {
    key: "simulation.help.field.sales.festival_sale_months",
    watch: "సొంత నెలలు పెట్టండి",
    note:
      `${CHANGED_PLANNING_01} It quotes the Customize button ` +
      "(simulation.festivalMonths.customize): change them together. " +
      PLANNING_01_HORIZON,
  },
  {
    key: "simulation.narrative.festivalNoSales",
    watch: "ఈ నెలల్లో బక్రీద్ సందర్భంగా",
    note:
      `${CHANGED_PLANNING_01} {months} is now a list of calendar months, each with its ` +
      "simulation-month number (simulation.narrative.festivalMonth), so the list moved after a " +
      "colon.",
  },
  {
    key: "simulation.narrative.festivalSales",
    watch: "ఈ నెలల్లో బక్రీద్ సందర్భంగా",
    note: `${CHANGED_PLANNING_01} The same calendar-month list as festivalNoSales.`,
  },
  {
    key: "simulation.narrative.festivalMonth",
    watch: "వ నెల",
    note:
      `${NEW_PLANNING_01} One festival month in the report: {month} is the month name and year ` +
      "('మే 2027', from the phone's Telugu calendar), {index} the simulation-month number.",
  },
  {
    key: "simulation.narrative.festivalCustom",
    watch: "మళ్లీ సరిచూడండి",
    note:
      `${NEW_PLANNING_01} A report caveat for a festival list the owner typed: the months it ` +
      "falls on, and a reminder to check them after moving the start month.",
  },
  {
    key: "planner.festivalMonths",
    watch: "లెక్కించిన బక్రీద్ నెలలు",
    note:
      `${NEW_PLANNING_01} On the Planner's evaluation: the calendar months the plan priced at ` +
      "the Bakrid price, so the owner can check they are the real Bakrid months.",
  },
  {
    key: "planner.festivalMonthsNone",
    watch: "బక్రీద్ ధర వేయలేదు",
    note: `${NEW_PLANNING_01} The same line when no month carries the Bakrid price.`,
  },
  {
    key: "planner.basis.replaceConfirm.title",
    watch: "మార్చాలా",
    note:
      `${NEW_UI_BUG_11} The confirm's title when the owner picks another breed or system after ` +
      "'Use my herd', 'Use farm records', an opened plan or NLM edits. The owner must take from " +
      "it 'my numbers will be replaced if I go on', never 'my numbers will be saved'.",
  },
  {
    key: "planner.basis.replaceConfirm.body",
    watch: "ప్రామాణిక విలువలతో మారుస్తుంది",
    note:
      `${NEW_UI_BUG_11} {breed} is the breed as the select shows it, in English ('sirohi', ` +
      "'boer cross'); {system} the production system's label (planner.system.*: " +
      "'స్టాల్-ఫెడ్'). 'మంద సంఖ్యలు' (herd numbers) follows the glossary's మంద. " +
      UI_BUG_11_DEFAULTS,
  },
  {
    key: "planner.basis.replaceConfirm.replace",
    watch: "మార్చు",
    note:
      `${NEW_UI_BUG_11} The destructive button: the owner's values are replaced by the breed ` +
      `defaults. ${UI_BUG_11_IMPERATIVE}`,
  },
  {
    key: "planner.basis.replaceConfirm.keep",
    watch: "నా విలువలు ఉంచు",
    note:
      `${NEW_UI_BUG_11} The safe button (Escape does the same): nothing changes and the select ` +
      `goes back. ${UI_BUG_11_IMPERATIVE}`,
  },
  {
    key: "planner.calibration.summary",
    watch: "తక్కువ నమ్మకం ఉన్న విలువలు",
    note:
      `${NEW_UI_BUG_11} Under the Planner's basis after 'Use farm records': {areas} is how many ` +
      "areas of the plan (herd, growth, reproduction, mortality, sales, feed, costs) the farm's " +
      "records calibrated, {low} how many calibrated values rest on too few records. " +
      "'రికార్డుల నుండి లెక్కించినవి' must read as 'worked out from the farm's records'.",
  },
  {
    key: "planner.calibration.warningsTitle",
    watch: "రుణ నిర్ణయాలకు",
    note:
      `${NEW_UI_BUG_11} The heading over the calibration's warnings ` +
      "(simulation.evidence.warning.*). The owner must take from it 'check these before a loan " +
      "decision on this plan'; check that 'రుణ' is the word the owner uses for a bank loan.",
  },
  {
    key: "simulation.validation.adultMaleWeight",
    watch: "మగ పిల్ల బరువు కంటే తక్కువ ఉండకూడదు",
    note:
      `${NEW_PLANNING_17} On the Simulation editor, beside Run, when the adult buck weight is ` +
      "under that floor: {male} is the buck word (simulation.token.buck), {min} the lightest " +
      "buck weight the plan accepts, in kg ('29.15'). The owner must take from it 'raise the " +
      "buck's weight to at least this figure, or lower the premium', never 'the buck is " +
      `underweight on the farm'. ${PLANNING_17_PREMIUM}`,
  },
  {
    key: "simulation.evidence.method.adultMaleWeightFloor",
    watch: "కలిపినంతకు పెంచారు",
    note:
      `${NEW_PLANNING_17} An evidence line after 'Use farm records' when the farm's young stock ` +
      "outgrew the adult buck weight and the calibration raised it. 'పెద్ద మగ జంతువు' follows " +
      "simulation.evidence.method.adultWeightFloor's 'పెద్ద జంతు బరువు'. " +
      PLANNING_17_PREMIUM,
  },
  {
    key: "simulation.help.field.growth.young_male_weight_premium",
    watch: "ప్రతి నెలా సమానంగా పెరుగుతుంది",
    note:
      `${CHANGED_PLANNING_17} It now says the premium applies only up to 12 months, that a male ` +
      "then gains the same each month up to the adult {maleAdult} weight and never passes it, " +
      "and that the adult weight may not be lighter than the yearling weight plus the premium. " +
      "Check that 'ప్రతి నెలా సమానంగా పెరుగుతుంది' reads as 'puts on the same weight every " +
      "month'.",
  },
  {
    key: "dashboard.advisory.bakridHold",
    watch: "పండుగకు 1–3 వారాల ముందు అమ్మండి",
    note:
      `${CHANGED_PLANNING_02} The dashboard's Bakrid advice: {count} males will be at least ` +
      "{minAge} (12) months old on Bakrid ({date}, a date the phone formats). It used to say " +
      "'hold for the festival price' for males finishing in the two months before Bakrid, who " +
      "were only 9-11 months old on the day. The owner must take from it 'these are old enough " +
      "for Qurbani buyers: sell them in the 1-3 weeks before Bakrid'. " +
      PLANNING_02_QURBANI,
  },
  {
    key: "dashboard.advisory.bakridHold_one",
    watch: "1 మగ మేక బక్రీద్",
    note: `${NEW_PLANNING_02} The same advice for one male (singular verbs).`,
  },
  {
    key: "dashboard.advisory.bakridTooYoung",
    watch: "పండుగ కోసం ఆపి ఉంచకుండా",
    note:
      `${NEW_PLANNING_02} Shown with the advice above, or alone: {count} males reach the ` +
      "selling age before Bakrid but will be under {minAge} months old on the day. The owner " +
      "must take from it 'sell these when they are ready; do NOT hold them for Bakrid, the " +
      `Qurbani buyers will not take them', never 'hold them'. ${PLANNING_02_HOLD}`,
  },
  {
    key: "dashboard.advisory.bakridTooYoung_one",
    watch: "1 మగ మేక బక్రీద్",
    note: `${NEW_PLANNING_02} The same notice for one male (singular verbs, 'దాన్ని').`,
  },
  {
    key: "simulation.help.field.sales.eid_price_uplift",
    watch: "ఖుర్బానీకి కొనేవాళ్లు తీసుకునే జంతువులకే",
    note:
      `${CHANGED_PLANNING_02} It used to say the premium applies to young-stock sales and not ` +
      "culls; it now goes only to the animals Qurbani buyers take (at least the minimum age, " +
      "males by default, cull bucks included). 'తొలగించే మగ మేకలు' (cull bucks) follows " +
      "simulation.help.field.sales.cull_buck_price_per_kg's 'తొలగించే'.",
  },
  {
    key: "simulation.help.field.sales.festival_min_age_months",
    watch: "రెండు శాశ్వత పళ్లు",
    note:
      `${NEW_PLANNING_02} The youngest animal the Bakrid premium is paid for (12 months by ` +
      "default: a Qurbani goat must have completed a year; buyers check for two permanent " +
      "teeth). Check that 'రెండు శాశ్వత పళ్లు' is how the buyers say 'two permanent teeth'. " +
      PLANNING_02_QURBANI,
  },
  {
    key: "simulation.help.field.sales.festival_uplift_scope",
    watch: "ఖుర్బానీ వ్యాపారం ఇదే",
    note:
      `${NEW_PLANNING_02} Who the premium is paid for: males (young males of the minimum age, ` +
      "and cull bucks) or all animals (surplus does and cull does too). The two choices must " +
      "match simulation.option.festivalScopeMales and festivalScopeAll.",
  },
  {
    key: "simulation.help.field.sales.festival_hold_months",
    watch: "పండుగ నాటికి పండుగ కనీస వయస్సు నిండేవాటినే",
    note:
      `${CHANGED_PLANNING_02} The hold now keeps only males who reach the minimum age by the ` +
      "festival, and the default is 5 months (a 9-month finisher sells at 12-14 months). " +
      PLANNING_02_HOLD,
  },
  {
    key: "simulation.option.festivalScopeMales",
    watch: "తొలగించే మగ మేకలు కూడా",
    note: `${NEW_PLANNING_02} The select's first choice: males, cull bucks included.`,
  },
  {
    key: "simulation.option.festivalScopeAll",
    watch: "అన్ని మేకలు",
    note: `${NEW_PLANNING_02} The select's second choice: every animal of the minimum age.`,
  },
  {
    key: "simulation.unit.monthsZeroAnyAge",
    watch: "ఏ వయస్సైనా",
    note:
      `${NEW_PLANNING_02} The unit line under the minimum-age field: months, and 0 means the ` +
      "premium at any age. It follows simulation.unit.monthsZeroSellAtFinish's shape.",
  },
  {
    key: "simulation.token.scope",
    watch: "వర్తించే జంతువులు",
    note:
      `${NEW_PLANNING_02} A word in the Telugu field labels: 'festival uplift scope' reads ` +
      "'పండుగ పెరుగుదల వర్తించే జంతువులు'. Check the whole label reads naturally.",
  },
  {
    key: "simulation.evidence.method.salePrice",
    watch: "బక్రీద్ ధర వచ్చే జంతువుల",
    note:
      `${CHANGED_PLANNING_02} An evidence line after 'Use farm records': the Bakrid premium is ` +
      "taken off only the Bakrid-month sales of animals it applies to (a 9-month male sold " +
      "then keeps his price), and the line now mentions the seasonal curve the backend applies.",
  },
  {
    key: "simulation.evidence.method.cullPrice",
    watch: "బక్రీద్ ధర వచ్చే తొలగింపుల",
    note:
      `${CHANGED_PLANNING_02} The cull price's evidence line: a cull buck sold in a Bakrid ` +
      "month loses the premium the projection now adds back for cull bucks.",
  },
  {
    key: "simulation.narrative.eligibleMales",
    watch: "కనీసం {age} నెలల వయస్సు ఉన్న మగ మేకలు",
    note: `${NEW_PLANNING_02} ${PLANNING_02_ELIGIBLE}`,
  },
  {
    key: "simulation.narrative.eligibleAnimals",
    watch: "కనీసం {age} నెలల వయస్సు ఉన్న మేకలు",
    note: `${NEW_PLANNING_02} ${PLANNING_02_ELIGIBLE} 'మేకలు' here means all goats, does too.`,
  },
  {
    key: "simulation.narrative.eligibleMalesAnyAge",
    watch: "ఏ వయస్సు మగ మేకలైనా",
    note: `${NEW_PLANNING_02} ${PLANNING_02_ELIGIBLE}`,
  },
  {
    key: "simulation.narrative.eligibleAnimalsAnyAge",
    watch: "ఏ వయస్సు మేకలైనా",
    note: `${NEW_PLANNING_02} ${PLANNING_02_ELIGIBLE}`,
  },
  {
    key: "simulation.narrative.festivalNoEligible",
    watch: "పండుగ అదనపు ధర ఏమీ కలవదు",
    note:
      `${NEW_PLANNING_02} A report warning: Bakrid pricing is on, but no animal it applies to ` +
      "({eligible}, one of the four phrases above) sells in a festival month, so the plan " +
      "books no Bakrid premium.",
  },
  {
    key: "simulation.narrative.festivalShortHold",
    watch: "కనీసం {needed} నెలలు ఆపి ఉంచాలి",
    note:
      `${NEW_PLANNING_02} A report warning when the festival hold is too short to carry a ` +
      "finisher to the minimum age (every plan saved before this change stored a 2-month " +
      "hold): {hold}, {saleAge}, {needed} and {minAge} are numbers of months. " +
      PLANNING_02_HOLD,
  },
  {
    key: "simulation.narrative.festivalSales",
    watch: "ఈ పెరుగుదల వచ్చేవి",
    note:
      `${CHANGED_PLANNING_02} The festival sentence now names who the premium is paid for ` +
      "({eligible}) and counts only those head ({head}, 'అలాంటివి').",
  },
  {
    key: "simulation.narrative.festivalNoSales",
    watch: "అలాంటివి ఏవీ అమ్మడం లేదు",
    note:
      `${CHANGED_PLANNING_02} The same sentence when no such animal sells in the festival months.`,
  },
  {
    key: "serverErrors.tooManySaves",
    watch: "అందుకే ఇది సేవ్ కాలేదు",
    note:
      `${NEW_PLATFORM_01} Shown on the web pages (a weight, a sale, a feed or money entry) ` +
      "when the server refused a save because this account saved too often on this farm in a " +
      "short time. The reader must take from it 'this one was not saved; wait {minutes} " +
      "minutes, then save it again', never 'my earlier records were lost' or 'the farm is " +
      "full'. 'సేవ్' follows worker.queuedToast; 'ఖాతా' follows auth.signInSubtitle. It must " +
      "never say 'నమోదు చేయండి' (record it), which a feeding correction may not show.",
  },
  {
    key: "serverErrors.tooManySaves_one",
    watch: "1 నిమిషం ఆగి",
    note: `${NEW_PLATFORM_01} The same sentence when the wait is one minute (singular 'నిమిషం').`,
  },
  {
    key: "worker.recordVaccination",
    watch: "టీకా నమోదు చేయండి",
    note:
      `${NEW_DUTIES_05} The button on a vaccination duty's card: one goat's dose, a purchase ` +
      "batch's quarantine dose or a herd round. It must read as 'record the vaccination you " +
      "gave', so nobody taps it before vaccinating.",
  },
  {
    key: "worker.recordDeworming",
    watch: `${deworm.word} నమోదు చేయండి`,
    note:
      `${NEW_DUTIES_05} The spec's draft said 'నట్టల మందు నమోదు చేయండి', written before ` +
      `te-fu-02 chose the glossary's deworming word ${deworm.word}. ${DEWORM_ALTERNATIVE}`,
  },
  {
    key: "worker.recordScan",
    watch: "స్కాన్ ఫలితం",
    note:
      `${NEW_DUTIES_05} The pregnancy check's button. 'స్కాన్ ఫలితం' follows the scan form's ` +
      "own legend (breeding.scan.result.legend), while the form's title says 'అల్ట్రాసౌండ్ " +
      "ఫలితం' (breeding.ultrasound.title): check the vet and the crew say 'స్కాన్'.",
  },
  {
    key: "worker.recordKidding",
    watch: "ఈత నమోదు చేయండి",
    note:
      `${NEW_DUTIES_05} The same words as the Kidding page's header button ` +
      "(kidding.header.record): see that row's note on ఈత and ప్రసవం, and change them together.",
  },
  {
    key: "worker.openForm",
    watch: TE_CORE_TERMS.recordDetails.word,
    note:
      "Changed in duties-05: only the English, from 'Open form' to 'Record details', which is " +
      "what the Telugu already said (frontend-03's word for opening a form). The tablet now " +
      "shows it only on a form duty of a kind with no button of its own.",
  },
  {
    key: "worker.formRequired",
    watch: "నమోదు బటన్",
    note:
      `${NEW_DUTIES_05} Shown if the tablet is ever asked to save a Done for such a duty (its ` +
      "card offers none). 'నమోదు బటన్' (the Record button) names the buttons above by their " +
      "shared word నమోదు.",
  },
  {
    key: "tasks.formNoLink",
    watch: "లింక్ లేదు",
    note:
      `${NEW_DUTIES_05} On the tablet and the duty board, in place of the button, for a kidding ` +
      "or scan duty whose link to its breeding record is gone (damaged old data, rare). " +
      "'లింక్' as in health.form.loadingDuties.",
  },
  {
    key: "worker.endShiftConfirm.title_unknown",
    watch: "షిఫ్ట్ ముగించాలా?",
    note:
      `${NEW_SECURITY_10} The title of the question after a worker taps End shift ` +
      "('షిఫ్ట్ ముగించు', worker.endShift) on a tablet that could not read its saved duties. " +
      "It must read as a plain 'end the shift?', in the button's own words, and must not " +
      "suggest something went wrong with the shift. Its buttons are 'రద్దు చేయి' and " +
      "'పనులను ఉంచి షిఫ్ట్ ముగించు' (worker.endShiftConfirm.confirm).",
  },
  {
    key: "worker.endShiftConfirm.description_unknown",
    watch: "ఏవీ తొలగిపోవు",
    note:
      `${NEW_SECURITY_10} Under that title. The worker must take from it 'the tablet could not ` +
      "check my saved duties, and ending the shift deletes none of them', so he ends the shift " +
      "and hands the tablet over; never 'my duties were lost' or 'do not end the shift'. " +
      "'తనిఖీ' (check) is the plain check word (te-fu-03); 'చూడలేకపోయాం' (could not see) is " +
      "an option if the crew says that. 'తొలగిపోవు' (will not be removed) must not read as " +
      "'will not be sent'.",
  },
  {
    key: "worker.outboxUnreadable",
    watch: "తెరవలేకపోయాం",
    note:
      `${NEW_SECURITY_10} A red line above the duty board when the tablet's storage fails: it ` +
      "could not read the duties saved on it, so it cannot send them now. It replaced the " +
      "full-queue sentence (worker.queueFull, 'సేవ్ చేసిన పనులు చాలా ఉన్నాయి'), which said " +
      "the wrong thing here. 'తెరవలేకపోయాం' (could not open) was chosen over the literal " +
      "'చదవలేకపోయాం' (could not read): check the crew reads it as a tablet fault, never as " +
      "'too many duties' or 'your duties were deleted'. 'ఇలాగే జరిగితే మేనేజర్‌కు చెప్పండి' " +
      "follows worker.loadFailed.server.",
  },
  {
    key: "worker.card.sentBack",
    watch: "తిరిగి పంపారు",
    note:
      `${NEW_GRP_DUTIES_1} The badge on a duty the verifier (the Cleaner Manager or a ` +
      "supervisor) sent back to be done again. The crew must read it as 'they sent it back to " +
      "you to do again', never 'you sent it back'. The duty board says 'తిరిగి పంపబడింది' " +
      "(tasks.sentBack) for the same thing: pick one form for both.",
  },
  {
    key: "worker.card.sentBackNote",
    watch: "తిరిగి పంపారు:",
    note:
      `${NEW_GRP_DUTIES_1} The box above the duty's Done, with the verifier's reason. {note} ` +
      "is the verifier's own words as typed, often English: check the line reads well with " +
      "English or Telugu after the colon, and that the worker takes from it 'fix this, then " +
      "tap Done'.",
  },
  {
    key: "worker.card.saved",
    watch: "సేవ్ అయింది",
    note:
      `${NEW_GRP_DUTIES_1} The badge on a duty whose Done or Skip is saved on the tablet and ` +
      "waits for the signal to send it; its buttons are locked meanwhile. It must not read as " +
      "'done and sent'. 'సేవ్' follows the tablet's other saved-duty lines " +
      "(worker.queuedToast, worker.offlineDraftSaved).",
  },
  {
    key: "worker.card.needsReview",
    watch: "తనిఖీ అవసరం",
    note:
      `${NEW_GRP_DUTIES_1} The badge on a duty whose saved Done or Skip needs checking (the ` +
      "server refused it, an offline draft waits for the worker's confirmation, or it waited " +
      "too long to send); its buttons stay locked until the worker deals with it in the " +
      "saved-duties panel. The header and that panel call the same receipts 'సమీక్ష అవసరం' " +
      "(worker.receipts.review, worker.receipts.reviewCount); this badge uses te-fu-03's plain " +
      "check word తనిఖీ, as the spec drafted it. Pick one word for the badge, the header and " +
      "the panel.",
  },
  {
    key: "worker.card.sent",
    watch: "పంపబడింది",
    note:
      `${NEW_GRP_DUTIES_1} The badge on a duty the tablet has just sent, shown as done until ` +
      "the duty list reloads. It must read as 'sent', so the worker does not do it again. The " +
      "End shift question says 'ఇంకా పంపబడలేదు' (not sent yet) with the same verb.",
  },
  {
    key: "nav.back.duties",
    watch: "పనులకు తిరిగి",
    note:
      `${NEW_DUTIES_06} The link at the top of the scan and kidding pages a tablet duty opens, ` +
      "back to the duty board; the vet taps it when there is nothing to record. It says what " +
      "the manager board's link says (animalDetail.back.tasks, 'Back to tasks'). The tablet " +
      "redesign (design.md 5.6) drafts 'నా పనులకు తిరిగి' (back to my duties) for its record " +
      "pages: pick one for the tablet.",
  },
  {
    key: "nav.back.pens",
    watch: "దొడ్లకు",
    note:
      `${NEW_DUTIES_06} On an animal's page opened from the pens board (/buckets). దొడ్లకు is ` +
      "the glossary's 'to the pens' (TE_PEN.toMany); it changes with the pen word if the crew " +
      "word test changes it.",
  },
  {
    key: "nav.back.batch",
    watch: "బ్యాచ్",
    note:
      `${NEW_DUTIES_06} On an animal's page opened from a purchase batch; the link reopens ` +
      "the batch. {id} is the batch number, as 'బ్యాచ్ #{id}' in purchases.detail.title: " +
      "check that 'కు' reads well right after the number ('బ్యాచ్ #12కు తిరిగి').",
  },
  {
    key: "nav.back.animal",
    watch: "కు తిరిగి",
    note:
      `${NEW_DUTIES_06} On a page opened from another animal's page (its kid, its dam or ` +
      "sire, its breeding records). {tag} is that animal's ear tag, usually Latin letters and " +
      "digits ('D-101'), or its number ('#7') when its page was not opened on this device: " +
      "check 'D-101కు తిరిగి' and '#7కు తిరిగి' both read naturally.",
  },
  {
    key: "nav.back.previous",
    watch: "వెనక్కి",
    note:
      `${NEW_DUTIES_06} The back link to a page the four above do not name (a report, for ` +
      "one): it must read as 'go back to where you were', never 'go backwards in time' or " +
      "'undo'.",
  },
  {
    key: "worker.receipts.needsAction",
    watch: "సమీక్ష అవసరమైన",
    note:
      `${NEW_DUTIES_10} The label over the panel's first list: each Done or Skip saved on the ` +
      "tablet that still waits to send (it goes by itself), or needs the worker (an offline " +
      "draft to confirm or discard, a refusal to retry or dismiss). It repeats the words of the " +
      "Clear accepted question (worker.receipts.clearAcceptedDescription). The duty card calls " +
      "the same receipts 'తనిఖీ అవసరం' (worker.card.needsReview): pick one word for the card, " +
      "the header and this panel.",
  },
  {
    key: "worker.receipts.acceptedList",
    watch: "ఆమోదించిన రసీదులు",
    note:
      `${NEW_DUTIES_10} The label over the panel's second list: the receipts of duties the ` +
      "server took, newest first; each row says 'సర్వర్ ఆమోదించింది' (worker.receipts.sent). It " +
      "follows 'ఆమోదించిన రసీదులను తొలగించు' (worker.receipts.clearAccepted). It must read as " +
      "'taken by the app', never as a manager's approval: the verifier's check is ధృవీకరణ " +
      "(tasks.verify).",
  },
  {
    key: "worker.receipts.showAllAccepted",
    watch: "చూపించు",
    note:
      `${NEW_DUTIES_10} The button under the newest 20 accepted receipts. {count} is how many ` +
      "the tablet holds, always more than 20. 'మొత్తం ... చూపించు' follows the stock page's " +
      "'మొత్తం నిల్వ చూపించు' (feedingInventory.lowFilter.showAll).",
  },
  {
    key: "worker.receipts.completedLine",
    watch: "పూర్తయింది",
    note:
      `${NEW_DUTIES_11} The first line of a saved Done, in the panel and in the Dismiss ` +
      "question. 'పూర్తయింది' is the Done button's own word (worker.complete), so the worker " +
      "matches the line to the button that was tapped. {title} is the duty's title as the card " +
      "showed it, in the language of that moment (a Telugu title stays Telugu after a switch to " +
      "English), or 'పని {id}' (worker.receipts.task) for a duty saved before this update. It " +
      "must read as 'Done: <duty>', never as 'checked and closed by the manager'.",
  },
  {
    key: "worker.receipts.skippedLine",
    watch: "వదిలేశారు",
    note:
      `${NEW_DUTIES_11} The first line of a saved Skip. 'వదిలేశారు' (they left it) is the past ` +
      "of the Skip button 'వదిలేయి' (worker.skip); the Skip toast says 'వదిలినట్టు గుర్తించాం' " +
      "(worker.skippedToast) and the reason the tablet sends 'టాబ్లెట్‌లో దాటవేశారు' " +
      "(worker.skipReason). It must read as 'skipped, not done', so a worker never confirms " +
      "someone else's Skip as their own Done. Pick one verb for the button, the toast and this " +
      "line.",
  },
  {
    key: "worker.receipts.animal",
    watch: "మేక",
    note:
      `${NEW_DUTIES_11} Under the title, for a duty about one animal whose title does not name ` +
      "it. {tag} is the ear tag ('G-12'). 'మేక' follows the duty board's column " +
      "(tasks.col.animal).",
  },
  {
    key: "worker.receipts.due",
    watch: "గడువు",
    note:
      `${NEW_DUTIES_11} Under the title: the duty's due date ('1, డిసెం 2026'). 'గడువు' follows ` +
      "the duty board's column (tasks.col.due) and 'గడువు {date}' on the dashboard " +
      "(dashboard.kiddings.duePrefix); this one has a colon, like the time recorded beside it.",
  },
  {
    key: "worker.receipts.recordedAt",
    watch: "నమోదు",
    note:
      `${NEW_DUTIES_11} Beside the due date: when the Done or Skip was tapped on this tablet ` +
      "('14, డిసెం 2026 9:00 AM'). 'నమోదు' (entry) must read as 'recorded at', not as a " +
      "registration; 'నమోదు సమయం' (time recorded) is an alternative.",
  },
  {
    key: "worker.receipts.recordedOffline",
    watch: "లాగిన్ లేకుండా",
    note:
      `${NEW_DUTIES_11} A mark on every Done or Skip recorded on the offline page with no ` +
      "sign-in: anyone holding the tablet during the shift could have tapped it. It stays after " +
      "the worker confirms the draft and after it is sent. 'లాగిన్' follows the offline page's " +
      "link (worker.offlineShift.signIn); other screens say 'సైన్ ఇన్'.",
  },
  {
    key: "worker.receipts.offlineHelp",
    watch: "మీరే",
    note:
      `${NEW_DUTIES_11} Under an offline draft, above its Confirm and Discard buttons ` +
      "(worker.receipts.confirmOffline, worker.receipts.discardOffline): the worker confirms only " +
      "a Done or Skip they recorded themselves, and discards any other. 'నిర్ధారించండి' and " +
      "'తొలగించండి' are the buttons' own verbs. It must not read as 'confirm if the work was " +
      "done' (someone else may have done it).",
  },
  {
    key: "worker.receipts.dismissDescription",
    watch: "ఈ రసీదు",
    note:
      "Rewritten in duties-11: the Dismiss question used to name 'పని {id}', a number the " +
      "worker never sees on the board; the duty now shows above this sentence as in the panel, " +
      "so it says 'this receipt'. Shown under 'ఈ సమీక్ష రసీదును తీసివేయాలా?' " +
      "(worker.receipts.dismissTitle). No native speaker has read it.",
  },
  {
    key: "farmSelect.loadFailed.title",
    watch: "లోడ్ కాలేదు",
    note:
      `${NEW_SECURITY_11} The farm picker's message, and the tablet setup's farm choice, when ` +
      "the owner or manager is signed in but the farm list did not load. It must read as 'your " +
      "farms did not load', never 'you have no farms'. 'లోడ్ కాలేదు' follows the tablet's " +
      "worker.loadFailed.title ('పనులు లోడ్ కాలేదు').",
  },
  {
    key: "farmSelect.loadFailed.description",
    watch: "ఫారమ్‌లు లేవని కాదు",
    note:
      `${NEW_SECURITY_11} Under that title, above Retry ('మళ్ళీ ప్రయత్నించు', common.retry) and ` +
      "Sign out ('సైన్ అవుట్'). The owner must take from it 'I am still signed in and my farms " +
      "are not gone: check the connection and press Retry', so he never creates a second copy of " +
      "his farm. 'సైన్ ఇన్ అయ్యే ఉన్నారు' (still signed in) is new in the app: check it reads " +
      "naturally.",
  },
  {
    key: "worker.farmUnavailable.title",
    watch: "ఫారం లోడ్ కాలేదు",
    note:
      `${NEW_SECURITY_11} On the tablet's duty board, and on the PIN door after a reload, when ` +
      "the worker is still signed in but the farm did not load. The crew must read it as a " +
      "signal problem, never 'this tablet has no farm' (that is worker.needFarm.title, 'ఈ " +
      "టాబ్లెట్‌లో ఫారం లేదు').",
  },
  {
    key: "worker.farmUnavailable.description",
    watch: "షిఫ్ట్ ముగించు",
    note:
      `${NEW_SECURITY_11} Under that title, above the large Retry ('మళ్ళీ ప్రయత్నించు'). The ` +
      "worker must take from it 'I am still signed in: check the signal and press Retry; if " +
      "someone else needs the tablet, press End shift', in the buttons' own words " +
      "('షిఫ్ట్ ముగించు', worker.endShift). 'వేరేవాళ్లకు' (for someone else) is colloquial: " +
      "check it.",
  },
  {
    key: "health.form.componentsLabel",
    watch: "వేసిన టీకాలు",
    note:
      `${NEW_HEALTH_06} The heading over the two ticks on the health form when the linked duty ` +
      "is the day-20 ET + Tetanus or a pre-kidding ET + TT duty. It must read as 'the vaccines " +
      `given in this one dose', not 'the vaccines to give'. ${HEALTH_06_PROGRAMMES}`,
  },
  {
    key: "health.form.componentsHint",
    watch: "దాని టిక్ తీసేయండి",
    note:
      `${NEW_HEALTH_06} Under that heading; both ticks start on. The crew must take from it ` +
      "'one dose gives both; take a tick off only for a vaccine that was not given', never " +
      "'tick the ones you want'. 'టిక్ తీసేయండి' follows health.validation.beforePurchaseOnlyDose.",
  },
  {
    key: "health.validation.componentsBoth",
    watch: "సంబంధిత పని లేకుండా",
    note:
      `${NEW_HEALTH_06} Shown, and Save waits, when one tick is off. It must read 'this duty ` +
      "closes only when both were given; if only one was given, ask the vet first, then record " +
      "it without the linked duty, choosing the one given, Enterotoxaemia (ET) or Tetanus (TT), " +
      "in Schedule/template name'. 'సంబంధిత పని' is the form's Linked duty box " +
      "(health.form.linkedDutyLabel) and 'షెడ్యూల్/టెంప్లేట్ పేరు' its Schedule/template " +
      "name box (health.form.templateLabel, in the form's collapsed Advanced section). That " +
      "box lists the programmes by their English names, so the two names stay in English. " +
      "The health-06 repair added 'ask the vet first' and that choice: one vaccine of a " +
      "pre-kidding dose, recorded on its own, changes the doe's yearly rows (vet sign-off " +
      "Q4), and a record typed in Telugu without that choice may count for no vaccine. " +
      "Check 'ముందు పశువైద్యుడిని అడగండి', the case ending after the quoted label " +
      "('…పేరు’లో') and the 'choose, then record' order.",
  },
  {
    key: "health.log.targetAsEntered",
    watch: "నమోదు చేసిన లక్ష్య వ్యాధి",
    note:
      `${NEW_HEALTH_06} In the health log's notes, for a record linked to a duty whose disease ` +
      "target the app could not read (a dash, or the name typed in Telugu): the record carries " +
      "the duty's own vaccine name, and {text} is what was typed. 'లక్ష్య వ్యాధి' is the " +
      "form's own field label (health.form.diseaseTargetLabel).",
  },
  {
    key: "serverErrors.combinedTargetUnreadable",
    watch: "యాప్‌కు అర్థం కాలేదు",
    note:
      `${NEW_HEALTH_06} The refusal of a day-20 ET + Tetanus or pre-kidding ET + TT dose whose ` +
      "disease target names neither vaccine in a way the app reads, without both ticks (the " +
      "form sends the ticks, so the crew meets it rarely). It must not read as 'you typed the " +
      "wrong disease': the name may be right but in Telugu. The three ways out are 'write both " +
      "names', 'leave it empty' and 'tick both vaccines'. " +
      HEALTH_06_PROGRAMMES,
  },
  {
    key: "health.schedule.statusNotApplicable",
    watch: "అవసరం లేదు",
    note:
      `${NEW_HEALTH_07} The status chip on an animal's schedule page for a programme the farm ` +
      "does not give by age: a conditional one (HS, CCPP, anthrax), a triggered one (tetanus, " +
      "deworming, the coccidiosis drench) or an advisory one (black quarter, Johne's), and the " +
      "drench after 6 months. It sits beside 'పూర్తైంది' (done), 'రాబోయేది' (upcoming) and " +
      "'ఆలస్యం' (overdue). It must read as 'not needed for this goat now', never as 'never " +
      "needed': the line under the name says when it is given.",
  },
  {
    key: "health.schedule.tierConditional",
    watch: "షరతుతో",
    note:
      `${NEW_HEALTH_07} Under HS, CCPP and anthrax. 'ఫారం పరిస్థితులు' (the farm's ` +
      "conditions) points to the English note above it (cattle contact, the AHD's village " +
      "list, a lab result); check 'షరతుతో' reads naturally to the crew.",
  },
  {
    key: "health.schedule.tierTriggered",
    watch: "కోరినప్పుడే",
    note:
      `${NEW_HEALTH_07} Under tetanus, deworming and the coccidiosis drench: given after an ` +
      "eyelid or dung check, a wound or a sign, never because a date came round. It must not " +
      "read as 'never give it'.",
  },
  {
    key: "health.schedule.tierAdvisory",
    note: `${NEW_HEALTH_07} Under black quarter and Johne's disease.`,
  },
  {
    key: "health.schedule.belowMinAgeDose",
    watch: "లెక్కలోకి రాదు",
    note:
      `${NEW_HEALTH_07} Under a vaccine whose recorded dose was given before the kid was old ` +
      "enough (more than 14 days before the first-dose age, 7 for PPR and goat pox): the dose " +
      "does not count and the first dose is still asked for. It must not read as 'the record " +
      "is wrong, delete it'.",
  },
  {
    key: "health.round.youngStockNoteTooYoung",
    watch: "ఇంకా చిన్నవి",
    note:
      `${NEW_HEALTH_07} The herd-round panel's note on a round with no kids' vaccine, gated ` +
      "by its own age: a worm check lists goats from 2 months. {age} is that age. " +
      "It follows 'health.round.youngStockNoteGap''s wording ('{age} నెలల లోపు ఉన్న').",
  },
  {
    key: "health.round.youngStockNoteTooYoungOne",
    watch: "ఇంకా చిన్నది",
    note: `${NEW_HEALTH_07} The one-kid form of the note above.`,
  },
  {
    key: "health.form.drenchGapVaccineWarning",
    watch: "వారం లోపే",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} A soft warning on a vaccine review: some listed goats were ` +
      "drenched less than a week from the date. It must not read as 'do not vaccinate' (since " +
      "herd-round-deferrals-and-spacing its camp sentence names who still waits: flagged below).",
  },
  {
    key: "health.form.drenchGapDrenchWarning",
    watch: "వెంటనే మందు ఇవ్వండి",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} The drench review's form: a goat with eyelid score 4-5 or ` +
      "bottle jaw is drenched at once whatever the warning.",
  },
  {
    key: "health.review.drenchGapDrench",
    watch: "వారం కూడా దూరం లేదు",
    note: `${NEW_HEALTH_08_WORM_CHECKS} The mark on one listed goat; {product} as recorded.`,
  },
  {
    key: "health.form.drenchGapAnimalDrench",
    watch: "ఈ మేకకు",
    note: `${NEW_HEALTH_08_WORM_CHECKS} A one-goat record's note, shown before it is saved.`,
  },
  {
    key: "health.wormCheck.limits",
    watch: "పరిమితి",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} {pens200}, {pens400}, {pens500} and {sparedPens} are the ` +
      "pens' Telugu labels, joined by commas. 'ఆరోగ్యంగా ఉన్న పెద్ద ఆడ మేకలు' (healthy adult " +
      "does) are the ones a pen drench spares. 'ఈ రౌండ్ లిస్టులోని మేకలన్నిటికీ' (every goat " +
      "of that pen on this round's list) keeps a pen drench to the listed goats, 2 months and " +
      "older: confirm the crew reads it so in the nursing pen, where young kids stand with " +
      "their dams.",
  },
  {
    key: "health.wormCheck.sample",
    watch: "ఫ్లూక్",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} 'ఫ్లూక్ (కాలేయపు జలగ)' for liver fluke and 'కాక్సిడియా' ` +
      "for coccidia: give the crew's words if they differ.",
  },
  {
    key: "health.wormCheck.close",
    watch: "పరీక్షించాం — మందు అవసరం లేదు",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} The exclusion reason the crew types for a goat checked and ` +
      "not drenched.",
  },
  // health-08-worm-checks round-1 repair: the PPR nose rule, the young kid's
  // own rule and the June-October scoring from 1 month.
  ...(["taskGen.famacha_round", "taskGen.famacha_wet_season_round", "taskGen.famacha_doe_pens_round"] as const).map(
    (key) => ({
      key,
      watch: "ముక్కు కారుతూ జ్వరం ఉంటే: ఆ మేకను వెంటనే విడదీసి, యజమానికి చెప్పండి",
      note:
        `${NEW_HEALTH_08_WORM_CHECKS} The nose rule (suspected PPR, a scheduled disease): the English ` +
        "'isolate, report' is 'isolate it at once and tell the owner' for the crew; the owner reports it " +
        "to the vet the same day.",
    }),
  ),
  {
    key: "taskGen.deworming_round",
    watch: "1 నెల నిండిన ప్రతి మేకకు",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} June to October the check scores every goat from 1 month; the ` +
      "list (and a pen drench) is goats 2 months and older: '(లిస్టులో 2 నెలలు నిండినవే)'.",
  },
  {
    key: "taskGen.ectoparasite_check_round",
    watch: "చలి ఎక్కువ లేని",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} 'mild' is neither hot nor cold: it replaced 'పొడిగా చల్లగా', ` +
      "which could read as a cold morning, a day the register forbids.",
  },
  {
    key: "health.wormCheck.drugs",
    watch: "2 నెలలు నిండిన మేకలు:",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} The drug pairs are for goats 2 months and older only; a younger ` +
      "kid has its own line. 'మగ పిల్లలు': the owner still decides whether female kids get the " +
      "levamisole pair too.",
  },
  {
    key: "health.wormCheck.scores",
    watch: "2 నెలలు నిండిన మేకలకే",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} The eyelid rules below the pen limit are for goats 2 months and ` +
      "older only ('దొడ్డి పరిమితి' is the pen's egg limit); a kid under 2 months has its own line, " +
      "never dewormed for thinness or a score of 3.",
  },
  {
    key: "health.wormCheck.youngKid",
    watch: "ఒక్కదానికే",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} A kid under 2 months: alone, never with its pen, fenbendazole ` +
      "then levamisole by its own weighed weight, recorded on the kid.",
  },
  {
    key: "health.wormCheck.wetSeason",
    watch: "రెండు వారాల ఫామాచా",
    note: `${NEW_HEALTH_08_WORM_CHECKS} June to October only: the check is that fortnight's scoring.`,
  },
  {
    key: "health.wormCheck.nose",
    watch: "PPR కావచ్చు",
    note: `${NEW_HEALTH_08_WORM_CHECKS} Suspected PPR: isolate and tell the owner at once.`,
  },
  {
    key: "health.wormCheck.bakridLot",
    watch: "మామూలు స్కోరింగ్",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} 'మామూలు స్కోరింగ్' (routine scoring) for the Bakrid males' stop ` +
      "from 4 weeks before Bakrid to a week after it; an ill male is still treated.",
  },
  // health-08-worm-checks round-1 repair, continued: the Bakrid hold's end,
  // the pair an ill lot male gets, the doe pens' levamisole ban, the label
  // caution on the external-parasite check, the scouring kid, and the round
  // panel's worm-check notes (young kids and batch-quarantine goats scored
  // June to October).
  {
    key: "health.wormCheck.bakridLot",
    watch: "తర్వాత ఒక వారం వరకు",
    note: `${NEW_HEALTH_08_WORM_CHECKS} The hold ends a week after Bakrid, as the Bakrid guard's does.`,
  },
  {
    key: "health.wormCheck.bakridLot",
    watch: "యజమాని చెబితేనే క్లోసాంటెల్",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} An ill lot male gets fenbendazole then levamisole (the short ` +
      "withdrawal pair); closantel only on the owner's word, and then he misses Bakrid.",
  },
  {
    key: "taskGen.famacha_doe_pens_round",
    watch: "ఈతకు దగ్గరలో ఉన్న తల్లులకు లెవామిసోల్ వద్దు",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} 'near kidding' is the late-pregnant and kidding does (day 100 ` +
      "on): no levamisole for them; a nursing doe may have it.",
  },
  {
    key: "taskGen.ectoparasite_check_round",
    watch: "దాహంతో ఉన్న",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} The pyrethroid label's caution: never on a sick, weak or thirsty ` +
      "goat; between 9 and 11 in the morning.",
  },
  {
    key: "health.wormCheck.wetSeason",
    watch: "క్వారంటైన్‌లో ఉన్న మేకకు",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} Goats in purchase-batch quarantine are scored too, June to ` +
      "October; one at eyelid score 4-5 or with bottle jaw is reported to the owner at once.",
  },
  {
    key: "health.wormCheck.scours",
    watch: "కాక్సిడియోసిస్ మందు",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} A scouring kid from 3 weeks: the coccidiosis medicine and oral ` +
      "fluids (ORS) the same day, a dung sample, and the owner told.",
  },
  ...(["health.round.youngStockNoteWetCheck", "health.round.youngStockNoteWetCheckOne"] as const).map(
    (key) => ({
      key,
      watch: key.endsWith("One") ? "ఈ పరీక్షే దానికీ" : "ఈ పరీక్షే వాటికీ",
      note:
        `${NEW_HEALTH_08_WORM_CHECKS} June to October a worm check is also the young kids' eyelid ` +
        "scoring from 1 month; they are still never dewormed from the round or with their pen.",
    }),
  ),
  ...(["health.round.quarantineNoteWormCheck", "health.round.quarantineNoteWormCheckOne"] as const).map(
    (key) => ({
      key,
      watch: "లెక్కలోకి రాదు",
      note:
        `${NEW_HEALTH_08_WORM_CHECKS} A worm check credits no earlier deworming: a released goat ` +
        "joins it and is checked like the rest.",
    }),
  ),
  ...(["health.round.quarantineNoteWetCheck", "health.round.quarantineNoteWetCheckOne"] as const).map(
    (key) => ({
      key,
      watch: "వెంటనే యజమానికి చెప్పండి",
      note:
        `${NEW_HEALTH_08_WORM_CHECKS} June to October the batch's goats are scored at the check too; ` +
        "one at eyelid score 4-5 or with bottle jaw is reported to the owner, never dewormed from the round.",
    }),
  ),
  // health-08-worm-checks round-2 repair: wherever a June-October worm check
  // sends the crew to the quarantine pen (the batch's goats, a kid born
  // there), it keeps the batch's arrival-duty rule: that pen last, with its
  // own boots and tools, never with the herd.
  ...([
    "health.wormCheck.wetSeason",
    "health.round.quarantineNoteWetCheck",
    "health.round.quarantineNoteWetCheckOne",
    "health.round.youngStockNoteWetCheck",
    "health.round.youngStockNoteWetCheckOne",
  ] as const).map((key) => ({
    key,
    watch: QUARANTINE_PEN_LAST,
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} The quarantine pen is scored last, after all the other pens, ` +
      "with its own boots and tools, then hands washed with soap: the arrival duty's rule ('మిగతా " +
      "అన్ని మేకల తర్వాత చివర్లో … వేరు బూట్లు/పనిముట్లు'). Check that it never reads as scoring " +
      "them together with the herd.",
  })),
  // health-08-worm-checks round-3 repair: the order of the work. A pen's
  // record through a worm check writes a deworming for every goat its review
  // lists, so the goats checked and not dewormed come off the list first.
  {
    key: "health.wormCheck.close",
    watch: "ఆ తర్వాతే ఒక్కో దొడ్డి లిస్టును సమీక్షించి",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} Round 3: the order of the work once a pen's count is back. ` +
      "First every goat checked and not dewormed is taken off the list ('ముందుగా … " +
      "తీసివేయండి'), and only then is each pen recorded: a pen's record marks every goat it still " +
      "lists as dewormed. Check that it never reads as 'record the pen, then take the others " +
      "off'. 'ఒకే మేక' and 'సంబంధిత పని' are the form's own labels.",
  },
  {
    key: "health.round.explainerWormCheck",
    watch: "దొడ్డి నమోదు చేసే ముందు",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} Round 3: the round panel's first line on a worm check, in place ` +
      "of the general 'record every listed goat': deworm only the goats the rules pick, and take " +
      "the others off the list before the pen is recorded.",
  },
  {
    key: "health.form.wormCheckReviewNote",
    watch: "ఇంకా నమోదు చేయకండి",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} Round 3: on a worm check's pen review, above the Record ` +
      "button: recording now marks every listed goat as dewormed, so a goat checked and not " +
      "dewormed is taken off the list first. It must read as 'wait', not 'never record'.",
  },
  {
    key: "health.form.herdRoundScopeHintWormCheck",
    watch: "దొడ్డి వారీగా",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} Round 3: under 'Apply to' when a worm check is linked, in place ` +
      "of the general herd-round hint: the check is recorded pen by pen, after the goats checked " +
      "and not dewormed are taken off the list.",
  },
  // health-08-worm-checks round 4: a pen's goats are taken off the list only
  // once its egg count is back from the lab (the count decides the pen's
  // drench; a goat taken off cannot be put back, and the check closes once
  // nothing is left), and a goat dewormed on the check day is recorded on the
  // goat itself.
  ...([
    ["health.wormCheck.close", "గుడ్ల లెక్క ల్యాబ్ నుంచి వచ్చే వరకు"],
    ["health.round.explainerWormCheck", "గుడ్ల లెక్క ల్యాబ్ నుంచి వచ్చిన తర్వాతే"],
    ["health.form.wormCheckReviewNote", "గుడ్ల లెక్క ల్యాబ్ నుంచి వచ్చే వరకు"],
    ["health.form.herdRoundScopeHintWormCheck", "గుడ్ల లెక్క ల్యాబ్ నుంచి వచ్చిన తర్వాతే"],
  ] as const).map(([key, watch]) => ({
    key,
    watch,
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} Round 4: wait for the pen's egg count from the lab ` +
      "('పేడ నమూనాలో గుడ్ల లెక్క'), and only then take its goats off the list: a goat taken off " +
      "cannot be put back. A goat dewormed on the check day is recorded on the goat itself " +
      "('ఆ మేక మీదే నమోదు'), with Linked duty set to none ('— ఏదీ లేదు —'గా మార్చి). Check " +
      "that it never reads as 'take them off on the check day'.",
  })),
  {
    key: "health.round.excludeWormCheck",
    watch: "గుడ్ల లెక్క ల్యాబ్ నుంచి వచ్చిన తర్వాతే",
    note:
      `${NEW_HEALTH_08_WORM_CHECKS} Round 4: beside the Exclude button on a worm check: take a goat ` +
      "checked and not dewormed off the list only once its pen's egg count is back from the lab; " +
      "a goat taken off cannot be put back, and the check is complete once nothing is left. It " +
      "must read as 'wait', not 'never take a goat off'.",
  },
  // kidding-litter-and-colostrum.
  {
    key: "taskGen.kid_coccidiosis_check",
    watch: "నీళ్ల విరేచనాలు లేదా రక్త విరేచనాలు ఉన్న పిల్లకు ఈ రోజే కాక్సిడియోసిస్ మందు",
    note:
      `${CHANGED_KIDDING_LITTER} The drug goes the same day only to a kid with watery or bloody ` +
      "scours, with ORS; 'గ్రాముకు 5,000 లేదా ఎక్కువ' oocysts without scours means new bedding and " +
      "a recount in 7 days, no drug. It must never read as 'dose the whole litter'.",
  },
  {
    key: "taskGen.kid_coccidiosis_check_problem_window",
    watch: "కాక్సిడియోసిస్ సమస్య ఉన్న ప్రసవాల కాలం",
    note:
      `${NEW_KIDDING_LITTER} Shown in place of the 4-week check's usual text in a kidding season ` +
      "with a coccidiosis case in another litter, this year or last year ('కాక్సిడియోసిస్ సమస్య ఉన్న " +
      "ప్రసవాల కాలం', never 'confirmed this season'): toltrazuril (టోల్ట్రాజురిల్) 20 mg per kg once " +
      "('ఒక్కసారి'), only to each kid up to 6 weeks and 20 kg not yet given a coccidiosis drug " +
      "('ఇంకా కాక్సిడియోసిస్ మందు ఇవ్వని'); a scouring kid given no toltrazuril gets amprolium " +
      "(ఆంప్రోలియం, a new transliteration). It must never read as 'dose every kid today'.",
  },
  {
    key: "taskGen.kid_weaning_parasite_check",
    watch: "ఫామాచా స్కోరు 3 లేదా ఎక్కువ ఉన్న పిల్లలకే",
    note:
      `${CHANGED_KIDDING_LITTER} 400 eggs per gram or more in the pooled sample: deworm every kid; ` +
      "below it, only the kids at FAMACHA 3 or more.",
  },
  {
    key: "taskGen.kid_early_et",
    watch: "జున్ను పాలతో ET రక్షణ రాని పిల్లకు ముందస్తు ET టీకా",
    note:
      `${NEW_KIDDING_LITTER} A kid whose dam was not boosted before kidding, or that had no ` +
      "colostrum within 2 hours, gets ET at 7 days old; 'ముందస్తు' is 'early'. The record dates its " +
      "booster 28 days later ('బూస్టర్ తేదీ నమోదవుతుంది').",
  },
  { key: "taskGen.kid_early_et_booster", watch: "క్వారంటైన్‌లో ఉన్న పిల్లకు", note: NEW_KIDDING_LITTER },
  {
    key: "taskGen.post_kidding_et_tt",
    watch: "దీని ET టీకాల కోర్సు పూర్తి కాలేదు",
    note:
      `${NEW_KIDDING_LITTER} A dam whose ET course was not complete at kidding: one ET + TT dose at ` +
      "the first vaccination day (the 1st or the 15th) from 14 days after kidding.",
  },
  {
    key: "taskGen.post_kidding_tt",
    watch: "ET మాత్రమే పడింది",
    note:
      `${NEW_KIDDING_LITTER} She had ET without tetanus ('ET మాత్రమే పడింది'): her dose before ` +
      "kidding, or her answer to her ET + TT after kidding, was an ET-only vial. Tetanus toxoid " +
      "if the farm has it ('ధనుర్వాతం టాక్సాయిడ్ ఉంటే అది వేయండి'), otherwise she waits for her next " +
      "ET + TT.",
  },
  {
    key: "taskGen.dry_off_udder_check",
    watch: "పాలు ఆగే వరకు పొదుగు పరీక్ష",
    note:
      `${NEW_KIDDING_LITTER} A dam with no live kid, one duty a day for 14 days ('{days} రోజుల్లో ` +
      "{day}వ రోజు'): feel the udder for warmth, hardness or swelling and look for clots. 'పాలు ఆగే " +
      "వరకు' is meant as 'while she dries off'.",
  },
  { key: "kidding.history.damEtBoosted", watch: "ET బూస్టర్ పడింది", note: NEW_KIDDING_LITTER },
  { key: "kidding.history.damEtNotBoosted", watch: "ET బూస్టర్ పడలేదు", note: NEW_KIDDING_LITTER },
  { key: "kidding.history.etUnprotected", watch: "7 రోజులకు ET టీకా", note: NEW_KIDDING_LITTER },
  {
    key: "kidding.coccidiosis.description",
    watch: "మిగతా ఈతల పిల్లలకు",
    note:
      `${NEW_KIDDING_LITTER} Recorded only on a lab-confirmed case or a post-mortem. Every kid of ` +
      "3 weeks to 6 months in the litter's pen is treated now by the scours rule; the window's " +
      "other litters ('మిగతా ఈతల పిల్లలకు') and the same window next year get toltrazuril once at " +
      "their 4-week check, only for kids up to 6 weeks and 20 kg not yet given a coccidiosis " +
      "drug ('మందు ఇవ్వని'). The litter's own check keeps the sample rule unless its kids were " +
      "under 3 weeks old on the day it was confirmed ('3 వారాల కంటే చిన్నవైతే').",
  },
  { key: "kidding.dialog.colostrumHint", watch: "7 రోజుల వయసులో ET టీకా", note: NEW_KIDDING_LITTER },
  {
    key: "health.form.kidEarlyEtNextDueHint",
    watch: "28 రోజుల తర్వాత",
    note: `${NEW_KIDDING_LITTER} Leave the next-due date empty on a kid's early ET dose.`,
  },
  {
    key: "health.form.useRecentDateHint",
    watch: "మోతాదులు ఎప్పుడు ఇచ్చారో",
    note: CHANGED_MEDICINE_REGISTER,
  },
  { key: "serverErrors.prohibitedMedicine", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.withdrawalBelowRule", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.medicineCaution", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.medicineContentsMismatch", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.medicineAlternatives", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.medicineDuplicate", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.dosedOnRange", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.omission", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.prohibitedFlag", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.omissionVaccine", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.omissionProgramme", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.programmeDewormer", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.programmeSellerDose", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.programmeCoccidiostat", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.noMedicineProgramme", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.noMedicine", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.vaccineTreatmentProgramme", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.vaccineProgrammeMismatch", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.strengthMismatch", note: NEW_MEDICINE_REGISTER },
  { key: "serverErrors.solidStrength", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.fenbendazole", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.albendazole", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.triclabendazole", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.levamisole", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.tetramisole", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.ivermectin", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.moxidectin", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.doramectin", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.eprinomectin", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.abamectin", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.closantel", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.rafoxanide", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.oxyclozanide", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.niclosamide", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.toltrazuril", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.amprolium", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.cypermethrin", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.deltamethrin", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.flumethrin", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.amitraz", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.chlorpyrifos", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.coumaphos", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.diazinon", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.dichlorvos", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.malathion", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.phoxim", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.trichlorfon", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.fenthion", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.propetamphos", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.ethion", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.oxytetracycline", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.tylosin", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.enrofloxacin", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.ceftiofur", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.penicillin", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.meloxicam", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.flunixin", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.nitrofuran", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.nitroimidazole", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.glycopeptide", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.chloramphenicol", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.colistin", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.streptomycin", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.dihydrostreptomycin", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.sulphamethoxazole", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.substance.carbadox", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.class.BENZIMIDAZOLE", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.class.IMIDAZOTHIAZOLE", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.class.MACROCYCLIC_LACTONE", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.class.SALICYLANILIDE", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.class.COCCIDIOSTAT", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.class.PYRETHROID", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.class.ORGANOPHOSPHATE", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.class.FORMAMIDINE", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.class.ANTIBIOTIC", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.class.NSAID", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.class.PROHIBITED", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.rule.LABEL", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.rule.TABLE", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.rule.OFF_LABEL", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.rule.DEFAULT", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.rule.UNREGISTERED", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.rule.UNNAMED", note: NEW_MEDICINE_REGISTER },
  { key: "medicine.rule.PROHIBITED_GIVEN", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.title", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.loading", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.failed", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.failedReason", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.holdUntil", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.holdBasis", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.noHold", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.unregistered", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.unnamed", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.unnamedNoTick", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.archivedMatch", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.archivedMatchNoHold", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.antiCoccidialUnknown", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.noMedicine", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.noMedicineHint", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.courseDays", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.courseDaysHint", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.amproliumHint", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.authority", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.authorityHint", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.doseDayTitle", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.doseDayOn", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.doseDayToday", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.doseDayHint", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.doseDayTooLate", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.prohibitedTitle", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.prohibitedGiven", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.prohibitedMisread", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.prohibitedOwnRecord", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.alternativesTitle", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.cautionsTitle", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.everyGoat", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.caution.salicylanilideRepeat", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.caution.salicylanilideTwice", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.caution.salicylanilideCourse", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.caution.closantelYearlyLimit", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.caution.albendazoleFemale", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.caution.levamisoleLatePregnancy", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.caution.levamisoleLateCourse", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.caution.levamisoleLateBucket", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.caution.levamisoleWithOrganophosphate", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.caution.organophosphate", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.caution.nonPyrethroid", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.caution.bakridWithdrawal", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.caution.bakridTypedHold", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.caution.doubleDose", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.caution.doubleDoseDay", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.choice.omit", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.choice.keepOnly", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.choice.leaveOut", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.choice.ownFirst", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.choice.givenAnyway", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.choice.keepDate", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.choice.tickAll", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.note.saleStockPair", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.note.singleDrenchGroup", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.dose.band", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.dose.own", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.dose.mgOnly", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.dose.weighFirst", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.dose.byLabel", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.dose.fromList", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.dose.noAlbendazole", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.dose.doubleDose", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.dose.givenEarlier", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.dose.dilute", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.dose.strength", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.pairsTitle", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.pair.saleStock", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.pair.other", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.scoursNote", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.manure", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.testDip", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.fmd", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.rowsTitle", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.row", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.rowNoHold", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.leftOutNote", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.leftOutPlainNote", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.leftOutList", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.putBack", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.givenEditor", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.givenEditorLeaveOut", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.givenEditorLastProduct", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.vaccineEveryGoat", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.procedureTitle", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.cautionProcedureTitle", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.prohibitedProcedureTitle", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.acaricideTitle", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.manureTitle", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.pickerLabel", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.pickerHint", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.pickerEmpty", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.pickerAdd", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.suggest", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.headerLink", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.procedure.step1", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.procedure.step2", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.procedure.step3", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.procedure.step4", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.procedure.step5", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.procedure.step6", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.procedure.step7", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.procedure.step8", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.procedure.step9", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.procedure.step10", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.cautionProcedure.step1", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.cautionProcedure.step2", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.cautionProcedure.step3", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.cautionProcedure.step4", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.prohibited.step1", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.prohibited.step2", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.prohibited.step3", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.prohibited.step4", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.acaricide.step1", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.acaricide.step2", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.acaricide.step3", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.acaricide.step4", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.acaricide.step5", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.acaricide.step6", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.acaricide.step7", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.acaricide.step8", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.manure.step1", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.manure.step2", note: NEW_MEDICINE_REGISTER },
  { key: "health.medicine.manure.step3", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.procedure.step1", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.procedure.step2", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.procedure.step3", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.procedure.step4", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.procedure.step5", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.procedure.step6", note: NEW_MEDICINE_REGISTER },
  { key: "animalDetail.statusDialog.saleHolds.step1", note: NEW_MEDICINE_REGISTER },
  { key: "animalDetail.statusDialog.saleHolds.step2", note: NEW_MEDICINE_REGISTER },
  { key: "animalDetail.statusDialog.saleHolds.step3", note: NEW_MEDICINE_REGISTER },
  { key: "animalDetail.statusDialog.saleHolds.step4", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.title", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.description", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.add", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.showArchived", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.archivedBadge", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.archive", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.archived", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.saved", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.empty", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.emptyHint", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.loadFailed", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.readOnly", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.column.name", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.column.kind", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.column.ingredients", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.column.hold", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.kind.MEDICINE", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.kind.VACCINE", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.holdDays", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.noHold", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.longNudge", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.strengthPercent", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.dialog.title", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.dialog.name", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.dialog.kind", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.dialog.route", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.dialog.composition", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.dialog.ingredients", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.dialog.strength", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.dialog.strengthHint", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.dialog.banned", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.dialog.goatDays", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.dialog.nil", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.dialog.nilRequired", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.dialog.longestDays", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.dialog.programmes", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.dialog.notes", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.dialog.save", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.reference.title", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.reference.refused", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.reference.withdrawal", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.reference.dose", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.reference.rules", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.reference.pairs", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.reference.youngKid", note: NEW_MEDICINE_REGISTER },
  { key: "medicines.procedureTitle", note: NEW_MEDICINE_REGISTER },
  { key: "animalDetail.statusDialog.withdrawalHold", note: NEW_MEDICINE_REGISTER },
  { key: "animalDetail.statusDialog.fmdBlemish", note: NEW_MEDICINE_REGISTER },
  { key: "animalDetail.statusDialog.saleHoldsTitle", note: NEW_MEDICINE_REGISTER },
  { key: "animalDetail.statusDialog.saleCheckLoading", note: NEW_MEDICINE_REGISTER },
  { key: "animalDetail.statusDialog.saleCheckFailed", note: NEW_MEDICINE_REGISTER },
  { key: "tasks.recordTreatment", note: NEW_MEDICINE_REGISTER },
  { key: "tasks.recordTreatmentHint", note: NEW_MEDICINE_REGISTER },
  { key: "worker.recordTreatment", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.authority", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.course", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.dosedOn", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.manure", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.productsGiven", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.productsLeftOut", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.noMedicine", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.marks", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.markKind.SALICYLANILIDE_REPEAT", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.markKind.CLOSANTEL_YEARLY_LIMIT", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.markKind.ALBENDAZOLE_FEMALE", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.markKind.LEVAMISOLE_LATE_PREGNANCY", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.markKind.LEVAMISOLE_WITH_ORGANOPHOSPHATE", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.markKind.ORGANOPHOSPHATE", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.markKind.NON_PYRETHROID_ACARICIDE", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.markKind.BAKRID_WITHDRAWAL", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.markKind.DOUBLE_DOSE", note: NEW_MEDICINE_REGISTER },
  { key: "health.log.markKind.PROHIBITED_GIVEN", note: NEW_MEDICINE_REGISTER },
  { key: "doc.title.medicines", note: NEW_MEDICINE_REGISTER },
  // medicine-fu-01: every key it added, and every one whose text it changed.
  ...MEDICINE_FU_01_NEW_KEYS.map((key) => ({ key, note: NEW_MEDICINE_FU_01 })),
  ...MEDICINE_FU_01_CHANGED_KEYS.map((key) => ({ key, note: CHANGED_MEDICINE_FU_01 })),
  // herd-round-deferrals-and-spacing: every key it added, and the four drench-gap
  // warnings whose camp sentence it rewrote.
  {
    key: "health.vaxGuide.title",
    watch: "టీకా వేసే ముందు",
    note:
      `${NEW_HRDS} The title of the health page's 'Before you vaccinate' steps, shown above a vaccine record (docs/field-workflows.md, P1).`,
  },
  {
    key: "health.vaxGuide.step1",
    watch: "లిస్టును దాని పని నుంచే తెరవండి",
    note:
      `${NEW_HRDS} Step 1: open the list from its duty; the goats the app leaves out today are shown under it, each with the reason and the day her dose is owed. The reason bullets follow it. ${HRDS_LEFT_OUT_OWED}`,
  },
  {
    key: "health.vaxGuide.reason.diseaseHold",
    watch: "నిషేధం తీసేవరకు ఏ టీకా వద్దు",
    note: `${NEW_HRDS} A reason bullet of step 1. ${HRDS_HOLD_WORD}`,
  },
  {
    key: "health.vaxGuide.reason.mayBeInKid",
    watch: "చూడి అయ్యుండొచ్చనే",
    note:
      `${NEW_HRDS} A reason bullet: a doe that may be in kid gets no goat pox, and PPR only when the list shows her. Check that 'చూడి అయ్యుండొచ్చు' reads 'may be in kid', never 'is in kid'.`,
  },
  {
    key: "health.vaxGuide.reason.nearKidding",
    watch: "ఈతకు 2 వారాల ముందు నుంచి",
    note: `${NEW_HRDS} A reason bullet: no vaccine from 2 weeks before kidding to 2 weeks after.`,
  },
  {
    key: "health.vaxGuide.reason.earlyPregnancy",
    watch: "42 రోజులు నిండని",
    note: `${NEW_HRDS} A reason bullet: a doe served less than 42 days ago. ${HRDS_SERVED}`,
  },
  {
    key: "health.vaxGuide.reason.bakridLot",
    watch: "బక్రీద్ అమ్మకానికి ఉంచిన మగ మేకలు",
    note:
      `${NEW_HRDS} A reason bullet: the males kept for the Bakrid sale get no FMD in the 60 days before Bakrid and no vaccine in the last 28.`,
  },
  {
    key: "health.vaxGuide.reason.spacing",
    watch: "వారం లోపు గాలికుంటు",
    note: `${NEW_HRDS} A reason bullet: FMD waits a week after an ET or tetanus dose. ${HRDS_NAMES}`,
  },
  {
    key: "health.vaxGuide.reason.marketReady",
    watch: "అమ్మకానికి సిద్ధంగా ఉన్న మగ మేకలు",
    note: `${NEW_HRDS} A reason bullet: males ready for sale get no FMD.`,
  },
  {
    key: "health.vaxGuide.reason.notFit",
    watch: "గత 2 వారాల్లో",
    note:
      `${NEW_HRDS} A reason bullet: a goat marked not fit in the last 2 weeks (1 week for a fever on a quarantine dose). ${HRDS_NOT_FIT}`,
  },
  {
    key: "health.vaxGuide.step2",
    watch: "40.0 °C లేదా ఎక్కువ అంటే జ్వరం",
    note:
      `${NEW_HRDS} Step 2: pen the listed goats in the shade in the cool of the morning, vials on ice; look at each goat, and take the temperature of a dull, coughing or scouring one after she rests: 40.0 °C or more is a fever. 'ఫామాచా', 'దవడ కింద వాపు', 'శరీర స్థితి స్కోరు' and 'విరేచనాలు' follow the worm-check and FAMACHA strings.`,
  },
  {
    key: "health.vaxGuide.step3",
    watch: "లైవ్ టీకాలు",
    note:
      `${NEW_HRDS} Step 3: any of the signs stops the live vaccines; only a fever or a sick goat stops the killed ones. ${HRDS_LIVE_KILLED}`,
  },
  {
    key: "health.vaxGuide.step4",
    watch: "రెండోసారి కూడా తగకపోతే",
    note:
      `${NEW_HRDS} Step 4: mark each such goat 'Not fit today' before recording; she waits 2 weeks, is asked for again at the next 1st or 15th, and the vet is asked to examine her at a second failure. The three sub-steps follow it. ${HRDS_NOT_FIT}`,
  },
  {
    key: "health.vaxGuide.step4Drench",
    watch: "ఐదు అంశాల పరీక్ష ప్రకారం",
    note:
      `${NEW_HRDS} Step 4's first sub-step: a goat with eyelid 4-5, bottle jaw or very thin is drenched now on her own record; a goat in the quarantine pen is never drenched from the list (the owner is told).`,
  },
  {
    key: "health.vaxGuide.step4Fever",
    watch: "ఆమెను వేరుగా ఉంచండి",
    note:
      `${NEW_HRDS} Step 4's second sub-step: a fever with these signs may be PPR or goat pox: keep her apart, tell the owner at once, and her pen gets no vaccine today. It must read as urgent.`,
  },
  {
    key: "health.vaxGuide.step4Other",
    watch: "అదే రోజు యజమానికి",
    note: `${NEW_HRDS} Step 4's last sub-step.`,
  },
  {
    key: "health.vaxGuide.step5",
    watch: "జబ్బుగా ఉన్న మేకకు ఎప్పుడూ టీకా వేయవద్దు",
    note:
      `${NEW_HRDS} Step 5: never vaccinate a sick goat; while a disease hold is open her pen gets no vaccine, and other pens only if the government (AHD) vet agrees. ${HRDS_HOLD_WORD}`,
  },
  {
    key: "health.vaxGuide.step6",
    watch: "కారణంతో వదిలేయండి",
    note:
      `${NEW_HRDS} Step 6: before recording, leave out with the reason a listed goat that was not vaccinated; the app asks for her at the next 1st or 15th. ${HRDS_SESSION}`,
  },
  {
    key: "health.deferral.diseaseHold",
    watch: "{disease} అనుమానం",
    note:
      `${NEW_HRDS} The reason beside a left-out goat: a disease hold since {since}, with the suspected disease's name. ${HRDS_HOLD_WORD} ${HRDS_DATES}`,
  },
  {
    key: "health.deferral.diseaseHoldNoDetail",
    watch: "కదలిక నిషేధం: నిషేధం తీసేవరకు",
    note: `${NEW_HRDS} The same reason with no disease named.`,
  },
  {
    key: "health.deferral.inContact",
    watch: "మేకతో కలిసి ఉంది",
    note: `${NEW_HRDS} The reason for a goat penned with a goat under a disease hold.`,
  },
  {
    key: "health.deferral.nearTerm",
    watch: "సుమారు {ekd} న ఈనాలి",
    note:
      `${NEW_HRDS} The reason for a doe due to kid about {ekd} (her expected kidding date). ${HRDS_DATES}`,
  },
  {
    key: "health.deferral.kidded",
    watch: "{on} న ఈనింది",
    note: `${NEW_HRDS} The reason for a doe that kidded on {on}.`,
  },
  {
    key: "health.deferral.aborted",
    watch: "(గర్భస్రావం)",
    note:
      `${NEW_HRDS} The reason for a doe that lost her pregnancy on {on}: check that 'చూడి పోయింది (గర్భస్రావం)' is plain and gentle.`,
  },
  {
    key: "health.deferral.kiddingPen",
    watch: "ఈత దొడ్డిలో ఉంది",
    note:
      `${NEW_HRDS} The reason for a doe in the kidding pen who has not kidded yet: 'ఈత దొడ్డి' must be the name the crew uses for that pen.`,
  },
  {
    key: "health.deferral.bakridFmd",
    watch: "60 రోజుల్లో గాలికుంటు",
    note:
      `${NEW_HRDS} The reason for a male of the Bakrid lot: no FMD in the 60 days before Bakrid ({festival}). ${HRDS_DATES}`,
  },
  {
    key: "health.deferral.bakridVaccine",
    watch: "28 రోజుల్లో ఏ టీకా వద్దు",
    note: `${NEW_HRDS} The same lot: no vaccine at all in the 28 days before Bakrid.`,
  },
  {
    key: "health.deferral.marketReady",
    watch: "60 రోజుల్లో అమ్మే అవకాశం",
    note:
      `${NEW_HRDS} The reason for a male ready for sale: no FMD while his sale is expected within 60 days.`,
  },
  {
    key: "health.deferral.pprLate",
    watch: "90వ రోజు నుంచి PPR వద్దు",
    note: `${NEW_HRDS} The reason for a doe on day {day} of her pregnancy: no PPR from day 90.`,
  },
  {
    key: "health.deferral.pprPossible",
    watch: "ఈనిన తర్వాతే PPR",
    note:
      `${NEW_HRDS} The reason for a doe that may be in kid and already had an adult PPR dose: check that 'పెద్దయ్యాక ఇప్పటికే PPR పడింది' reads 'already had a PPR dose as an adult'.`,
  },
  {
    key: "health.deferral.livePossible",
    watch: "చూడి అనుమానం ఉన్నంత వరకు",
    note: `${NEW_HRDS} The reason for a doe that may be in kid: no live vaccine, {programme} names it (goat pox or anthrax; changed by repair 1). ${HRDS_LIVE_KILLED}`,
  },
  {
    key: "health.deferral.livePossibleUnnamed",
    watch: "పేరు లేని టీకా వద్దు",
    note:
      `${NEW_HRDS} The same for a vaccine recorded with no programme name (it may be a live one).`,
  },
  {
    key: "health.deferral.pprDayUnknown",
    watch: "చూడి రోజు తెలియదు",
    note:
      `${NEW_HRDS} The reason for a doe that may be in kid with no service on record, so her day is unknown. ${HRDS_SERVED}`,
  },
  {
    key: "health.deferral.early",
    watch: "చూడి 42వ రోజు వరకు",
    note:
      `${NEW_HRDS} The reason for a doe served {day} days ago: no vaccine before day 42 of her pregnancy. ${HRDS_SERVED}`,
  },
  {
    key: "health.deferral.spacingDose",
    watch: "7 రోజులు గాలికుంటు టీకా ఆగాలి",
    note:
      `${NEW_HRDS} The reason for FMD within 7 days of an ET or tetanus dose given on {on}. ${HRDS_NAMES}`,
  },
  {
    key: "health.deferral.spacingListed",
    watch: "అది పడిన 7 రోజుల తర్వాతే",
    note:
      `${NEW_HRDS} The same while the ET or tetanus dose is still due ({due}, the day its list is due).`,
  },
  {
    key: "health.deferral.fitness",
    watch: "మళ్లీ చూసే వరకు ఆగాలి",
    note:
      `${NEW_HRDS} The reason for a goat marked not fit on {marked_on}; {signs} lists the signs in Telugu. ${HRDS_NOT_FIT}`,
  },
  {
    key: "health.deferral.unknown",
    watch: "ఈరోజు ఈ టీకా నుంచి వదిలేశారు",
    note:
      `${NEW_HRDS} The fallback for a reason this screen does not know yet ({reason} is its code).`,
  },
  {
    key: "health.deferral.owedFrom",
    watch: "నుంచి బాకీ",
    note: `${NEW_HRDS} After a reason: the day her dose is owed from. ${HRDS_LEFT_OUT_OWED}`,
  },
  {
    key: "health.deferral.owedFromEstimated",
    watch: "సుమారు {date} నుంచి బాకీ",
    note: `${NEW_HRDS} The same from an estimated day (an expected kidding date).`,
  },
  {
    key: "health.deferral.owedWhenEnds",
    watch: "కారణం తీరాక బాకీ",
    note: `${NEW_HRDS} The same when the end of the reason is not known yet (a hold still open).`,
  },
  {
    key: "health.deferral.line",
    note:
      `${NEW_HRDS} One left-out goat in a list or a refusal: tag, vaccine, reason, then the owed day. It is only punctuation around the placeholders: check the order reads naturally in Telugu.`,
  },
  {
    key: "health.deferral.anyVaccine",
    watch: "ఏ టీకా అయినా",
    note: `${NEW_HRDS} Stands in for the vaccine's name when the reason stops every vaccine.`,
  },
  {
    key: "health.fitness.legend",
    watch: "ఈరోజు టీకాకు తగదు",
    note: `${NEW_HRDS} The 'Not fit today' panel's title on a vaccine list. ${HRDS_NOT_FIT}`,
  },
  {
    key: "health.fitness.sign.FAMACHA_4_5",
    watch: "కనురెప్ప రంగు 4 లేదా 5",
    note: `${NEW_HRDS} A sign on the panel.`,
  },
  {
    key: "health.fitness.sign.BOTTLE_JAW",
    watch: "దవడ కింద వాపు",
    note: `${NEW_HRDS} A sign on the panel; the worm-check word for bottle jaw.`,
  },
  {
    key: "health.fitness.sign.BCS_UNDER_2",
    watch: "శరీర స్థితి స్కోరు 2",
    note: `${NEW_HRDS} A sign on the panel.`,
  },
  {
    key: "health.fitness.sign.FEVER",
    watch: "జ్వరం (40.0 °C",
    note: `${NEW_HRDS} A sign on the panel: a fever is recorded only with the temperature taken.`,
  },
  {
    key: "health.fitness.sign.ILL",
    watch: "నీరసంగా లేదా జబ్బుగా",
    note: `${NEW_HRDS} A sign on the panel.`,
  },
  {
    key: "health.fitness.temperature",
    watch: "మలద్వారం వద్ద",
    note:
      `${NEW_HRDS} The temperature box: rectal, in °C. Give the crew's words for taking it if they differ.`,
  },
  {
    key: "health.fitness.mark",
    watch: "ఈరోజు టీకాకు తగదు",
    note: `${NEW_HRDS} The panel's button. ${HRDS_NOT_FIT}`,
  },
  {
    key: "health.fitness.markCount",
    watch: "మేకలకు 'ఈరోజు టీకాకు తగదు' అని గుర్తు పెట్టండి",
    note: `${NEW_HRDS} The button with the number of goats ticked.`,
  },
  {
    key: "health.fitness.markCountOne",
    watch: "మేకకు 'ఈరోజు టీకాకు తగదు' అని గుర్తు పెట్టండి",
    note: `${NEW_HRDS} The one-goat form.`,
  },
  {
    key: "health.fitness.done",
    watch: "ఆపే టీకాలు ఆమెకు ఆగుతాయి",
    note: `${NEW_HRDS} The toast after a mark whose signs stop a vaccine.`,
  },
  {
    key: "health.fitness.doneKilledOnly",
    watch: "ఈరోజూ వేయొచ్చు",
    note:
      `${NEW_HRDS} The toast after a mark whose signs stop only the live vaccines: the killed ones can still be given today. ${HRDS_LIVE_KILLED}`,
  },
  {
    key: "health.fitness.vetReview",
    watch: "పశువైద్యుడిని ఆమెను చూడమని",
    note: `${NEW_HRDS} The toast when a second failure asks the vet to examine her.`,
  },
  {
    key: "health.fitness.feverWithSigns",
    watch: "రోగ అనుమానంతో కదలిక నిషేధం యజమాని పెడతారు",
    note:
      `${NEW_HRDS} The warning beside a fever: keep her apart and tell the owner now; only the owner places the hold. ${HRDS_HOLD_WORD}`,
  },
  {
    key: "health.fitness.pickGoats",
    watch: "తగని మేకలకు టిక్ పెట్టి",
    note: `${NEW_HRDS} The panel's hint.`,
  },
  {
    key: "health.fitness.goat",
    watch: "{tag} టీకాకు తగదు",
    note: `${NEW_HRDS} One goat's tick on the panel.`,
  },
  {
    key: "health.fitness.void",
    watch: "ఈ గుర్తు రద్దు చేయండి",
    note: `${NEW_HRDS} The button that voids a wrong mark; 'రద్దు' follows health.void.*.`,
  },
  {
    key: "health.fitness.voidReason",
    watch: "ఈ గుర్తు ఎందుకు తప్పు",
    note: `${NEW_HRDS} The void's reason box.`,
  },
  {
    key: "health.fitness.voided",
    watch: "గుర్తు రద్దయింది",
    note: `${NEW_HRDS} The toast after a void. ${HRDS_SESSION}`,
  },
  {
    key: "health.fitness.openMarks",
    watch: "గత 2 వారాల్లో",
    note: `${NEW_HRDS} Repair 1: the heading of the Not-fit panel's open marks of the last 2 weeks (each can be voided by whoever may).`,
  },
  {
    key: "health.fitness.openMark",
    watch: "{date}న {signs}",
    note: `${NEW_HRDS} Repair 1: one open mark: the goat's tag, the day and the signs marked.`,
  },
  {
    key: "health.fitness.temperatureRange",
    watch: "ఒక దశాంశ అంకె వరకు",
    note: `${NEW_HRDS} Repair 1: a temperature typed outside 30.0-45.0 °C or with more than one decimal.`,
  },
  {
    key: "health.round.progressDeferred",
    watch: "ప్రస్తుతానికి ఒక టీకా నుంచి వదిలేశారు",
    note:
      `${NEW_HRDS} The herd-round panel's count of goats left out of a vaccine for now. ${HRDS_LEFT_OUT_OWED}`,
  },
  {
    key: "health.round.progressDeferredOne",
    watch: "మేకను ప్రస్తుతానికి",
    note: `${NEW_HRDS} The one-goat form.`,
  },
  {
    key: "health.round.exclusionKind",
    watch: "ఎందుకు వదిలేశారు",
    note: `${NEW_HRDS} The label of the leave-out reason's choice.`,
  },
  {
    key: "health.round.exclusionKind.OTHER",
    watch: "తర్వాతి 1వ లేదా 15వ తేదీన మళ్లీ అడుగుతుంది",
    note: `${NEW_HRDS} The first choice: her dose stays owed. ${HRDS_SESSION}`,
  },
  {
    key: "health.round.exclusionKind.NOT_ELIGIBLE",
    watch: "అర్హత లేదు",
    note: `${NEW_HRDS} The choice that ends the dose here (the vet's decision, or too young).`,
  },
  {
    key: "health.round.exclusionKind.NO_DOSE_OWED",
    watch: "టీకా బాకీ లేదు",
    note: `${NEW_HRDS} The owner's choice: no dose is owed.`,
  },
  {
    key: "health.round.exclusionKind.LEFT_THE_HERD",
    watch: "మంద నుంచి వెళ్లిపోయింది",
    note:
      `${NEW_HRDS} The reason the app writes when a listed goat dies or is sold: it follows serverErrors.sireLeftHerd's 'మంద నుండి వెళ్లిపోయింది' (నుంచి here): keep one spelling.`,
  },
  {
    key: "health.round.exclusionKindSickHint",
    watch: "దాని బదులు",
    note:
      `${NEW_HRDS} The hint under the choice: a sick goat is marked 'Not fit today' instead. ${HRDS_NOT_FIT}`,
  },
  {
    key: "health.round.owedExcludeHint",
    watch: "బాకీగానే ఉంటుంది",
    note: `${NEW_HRDS} The hint on an owed list.`,
  },
  {
    key: "health.round.owedNoAdd",
    watch: "ఎవరినీ కలపలేరు",
    note: `${NEW_HRDS} Shown in place of 'Add' on an owed list.`,
  },
  {
    key: "health.round.endedElsewhere",
    watch: "వేయవద్దు",
    note:
      `${NEW_HRDS} Verification round 3: a goat left out of a vaccine on another list as 'Not eligible' or 'No dose owed' gets no dose of it on this list either. {round} is that list's title, {kind} the kind's label (health.round.exclusionKind.*), {reason} the typed reason. 'వేయవద్దు' is the crew's instruction (do not give): check it reads as one, and that 'వదిలేశారు' matches the left-out word of the deferral lines.`,
  },
  {
    key: "health.round.openHolds",
    watch: "వాటి దొడ్డికి",
    note:
      `${NEW_HRDS} The banner on a vaccine round while goats are under a disease hold; {tags} are their tags. ${HRDS_HOLD_WORD}`,
  },
  {
    key: "health.round.openHoldsOne",
    watch: "ఆమె దొడ్డికి",
    note: `${NEW_HRDS} The one-goat form.`,
  },
  {
    key: "health.form.deferredHeading",
    watch: "ఈరోజు వదిలేసినవి",
    note: `${NEW_HRDS} The heading over the left-out goats in a vaccine review.`,
  },
  {
    key: "health.form.vaccinatedAnyway",
    watch: "అయినా టీకా వేశారు",
    note:
      `${NEW_HRDS} The tick beside a left-out goat already given the dose. It must be the same words as the refusals' and the guide's, and must never read as leave to vaccinate her.`,
  },
  {
    key: "health.form.vaccinatedAnywayHint",
    watch: "ఏ కారణాలు దాటి వేశారో",
    note: `${NEW_HRDS} The hint beside the tick.`,
  },
  {
    key: "health.form.vaccineDeferralWarning",
    watch: "యాప్ ఈ మేకను వదిలేసింది",
    note: `${NEW_HRDS} The warning on a one-goat vaccine record; {text} is the reason.`,
  },
  {
    key: "health.form.alreadyDosedOrDeferredAll",
    watch: "కొత్త టీకా లేకుండానే పని పూర్తవుతుంది",
    note: `${NEW_HRDS} A batch duty whose every goat is already dosed or left out today.`,
  },
  {
    key: "taskGen.owed_vaccine_dose_session",
    watch: "బాకీ {components} టీకాలు",
    note:
      `${NEW_HRDS} The owed-doses duty, issued on the 1st or 15th: {components} are the vaccines' names, {session} the session's date. ${HRDS_LEFT_OUT_OWED}`,
  },
  {
    key: "taskGen.owed_vaccine_dose_session_part",
    watch: "భాగం {part}",
    note:
      `${NEW_HRDS} The same duty when a session has more than one list ({part} is 2, 3 and so on).`,
  },
  {
    key: "taskGen.vaccine_fitness_vet_review",
    watch: "టీకా ముందు పరీక్షలో {count} సార్లు తగలేదు",
    note:
      `${NEW_HRDS} The vet's duty after a second failed fitness check; {programmes} are the vaccines' names.`,
  },
  {
    key: "serverErrors.vaccineDeferred",
    watch: "'అయినా టీకా వేశారు' టిక్ పెట్టండి",
    note:
      `${NEW_HRDS} The refusal when a record doses a left-out goat; {reason} is the reason bullet. ${HRDS_LEFT_OUT_OWED}`,
  },
  {
    key: "serverErrors.vaccineDeferredMany",
    watch: "మళ్లీ సమీక్షించండి",
    note: `${NEW_HRDS} The same refusal for several goats.`,
  },
  {
    key: "serverErrors.vaccineDeferralGivenNotTarget",
    watch: "ఈ నమోదులో లేని మేకకు",
    note: `${NEW_HRDS} The tick names a goat the record does not dose.`,
  },
  {
    key: "serverErrors.fitnessFeverTemperature",
    watch: "ఉష్ణోగ్రత రాయండి",
    note: `${NEW_HRDS} A fever ticked without a temperature of 40.0 °C or more.`,
  },
  {
    key: "serverErrors.fitnessTemperatureIsFever",
    watch: "జ్వరానికి టిక్ పెట్టండి",
    note: `${NEW_HRDS} A temperature of 40.0 °C or more without the fever tick.`,
  },
  {
    key: "serverErrors.exclusionNoDoseOwedOwner",
    watch: "ఫారం యజమాని మాత్రమే",
    note: `${NEW_HRDS} Only the owner leaves a goat out as 'No dose owed'.`,
  },
  {
    key: "serverErrors.exclusionKindVaccineOnly",
    watch: "పురుగుల పరీక్ష నుంచి",
    note: `${NEW_HRDS} 'పురుగుల పరీక్ష' (worm check) follows taskGen.deworming_round.`,
  },
  {
    key: "serverErrors.owedRoundAddition",
    watch: "బాకీ టీకాల లిస్టులో",
    note: `${NEW_HRDS} Nobody can be added to an owed list.`,
  },
  {
    key: "tasks.skip.vaccineRoundHint",
    watch: "తెరిచే ఉంచండి",
    note:
      `${NEW_HRDS} Verification round 2: the skip dialog of a herd vaccine round. Skipping it means the herd does not get that dose and the goats it left out are not asked again; to put it off, leave it open. 'వదిలివేయి' is the Skip button's word and 'వదిలేసిన' the left-out goats': check the two do not read as one. ${HRDS_LEFT_OUT_OWED}`,
  },
  {
    key: "tasks.skip.owedRoundHint",
    watch: "బాకీగానే ఉంటాయి",
    note:
      `${NEW_HRDS} Verification round 2: the skip dialog of an owed-doses list. Skipping it keeps its goats owed: they are listed again at the next 1st or 15th. ${HRDS_LEFT_OUT_OWED}`,
  },
  {
    key: "serverErrors.fitnessMarkVoidForbidden",
    watch: "అదే రోజు ఈ గుర్తు పెట్టినవారు",
    note: `${NEW_HRDS} Who may void a mark.`,
  },
  {
    key: "serverErrors.fitnessMarkAlreadyVoided",
    watch: "ఇప్పటికే రద్దయింది",
    note: `${NEW_HRDS} A second void of the same mark.`,
  },
  {
    key: "health.form.drenchGapVaccineWarning",
    watch: "ఆగకుండా టీకా వేయండి",
    note:
      `${CHANGED_HRDS} The camp sentence now reads: at a government camp the goats the app lists are vaccinated without waiting; never a sick goat, nor her pen while a disease hold is open; other pens only if the AHD vet agrees. It used to say 'always vaccinate at a government camp or in an outbreak'. ${HRDS_HOLD_WORD}`,
  },
  {
    key: "health.form.drenchGapVaccineWarningOne",
    watch: "ఆగకుండా టీకా వేయండి",
    note: `${CHANGED_HRDS} The one-goat form, with the same camp sentence.`,
  },
  {
    key: "health.form.drenchGapAnimalDrench",
    watch: "ఆగకుండా టీకా వేయండి",
    note: `${CHANGED_HRDS} A one-goat record's note, with the same camp sentence.`,
  },
  {
    key: "health.form.drenchGapAnimalDrenchNoProduct",
    watch: "ఆగకుండా టీకా వేయండి",
    note: `${CHANGED_HRDS} The same note with no product named.`,
  },
  // dated-repeats-and-young-stock-guards.
  {
    key: "taskGen.young_stock_booster_round",
    watch: "మళ్లీ వేసే",
    note:
      `${CHANGED_DATED_REPEATS} The booster round also lists the dated repeats: an FMD or ET dose the vet dated, and the farm protocol's ET repeats (meat males 3 months after the course, then every 4; young females every 4). Its title was 'Booster round' ('బూస్టర్ టీకా రౌండ్'). Check 'మళ్లీ వేసే' reads as 'given again on its date', not 'a second course'. ${DATED_REPEATS_WORDS}`,
  },
  {
    key: "taskGen.young_stock_second_dose_round",
    watch: "రెండో డోసు",
    note:
      `${NEW_DATED_REPEATS} The kids' second PPR and goat pox dose at {age_months} months (7), for a kid first dosed under 6 months; never June to September. A kid missing one of the two gets its first dose of it on the same list. Check 'మేకల మశూచి' matches the goat pox round's title.`,
  },
  {
    key: "health.vaxGuide.reason.spacing",
    watch: "వచ్చే నెల పిల్లల రౌండ్‌లో",
    note:
      `${CHANGED_DATED_REPEATS} The bullet adds the kids' rule: a kid given ET, or listed for it, this month gets its FMD in next month's kids' round. Repair 1 adds Black Quarter to the ET and tetanus vaccines, and the Bakrid sale male's turn-round: in the week before his 60 days without FMD his FMD goes first and his ET a week later. ${DATED_REPEATS_WORDS} ${DATED_REPEATS_REPAIR_WORDS}`,
  },
  {
    key: "health.vaxGuide.reason.secondDoseSeason",
    watch: "10 అక్టోబర్ నుంచి",
    note:
      `${NEW_DATED_REPEATS} A reason bullet of 'Before you vaccinate': a second PPR or goat pox dose after a first one under 6 months waits out June to September and is given from 10 October (repair 1: any goat whose first dose was under 6 months, on every list but a round a person declares, no longer a kid's owed dose only).`,
  },
  {
    key: "health.deferral.spacingMonthDose",
    watch: "వచ్చే నెల పిల్లల రౌండ్‌లో",
    note:
      `${NEW_DATED_REPEATS} Beside a kid on a kids' or booster list: ET or tetanus given on {on} this month, so its FMD waits for next month's kids' round. ${DATED_REPEATS_WORDS}`,
  },
  {
    key: "health.deferral.spacingMonthListed",
    watch: "వచ్చే నెల పిల్లల రౌండ్‌లో",
    note: `${NEW_DATED_REPEATS} The same while the ET or tetanus dose is still due ({due}).`,
  },
  {
    key: "health.deferral.spacingMonthHold",
    watch: "పడిన తర్వాత",
    note:
      `${NEW_DATED_REPEATS} On any list before that kids' round ({until}, the day the kid's FMD is owed from): no FMD until then.`,
  },
  {
    key: "health.deferral.secondDoseSeason",
    watch: "ఎప్పుడూ వేయరు",
    note:
      `${NEW_DATED_REPEATS} Beside a goat on a kids', booster, owed-doses, herd or one-goat list from June to September (repair 1: judged by the dose, every list but a round a person declares): her second {programme} dose (PPR or goat pox) after a first one under 6 months waits; the owed day shown beside it is 10 October. When a camp or outbreak team already gave it, the crew ticks 'Vaccinated anyway' ('అయినా టీకా వేశారు', the form's label).`,
  },
  {
    key: "health.form.nextDueShortWarning",
    watch: "8వ తారీఖు తర్వాత",
    note:
      `${CHANGED_DATED_REPEATS} Its second sentence is now the one timing sentence the field guide gives for a dated dose (it said the booster round lists the animal 'from a week before that date'): the booster and repeat round of the date's month lists the goat, the next month's when the date is after the 8th, never within two weeks of the dose. The round's name must match its duty title ('బూస్టర్, మళ్లీ వేసే టీకాల రౌండ్'). ${DATED_REPEATS_WORDS}`,
  },
  {
    key: "health.form.nextDueShortWarningOne",
    watch: "8వ తారీఖు తర్వాత",
    note: `${CHANGED_DATED_REPEATS} The same, for a date 1 day after the dose.`,
  },
  {
    key: "health.form.etProtocolNextDueHintFinisher",
    watch: "మాంసం కోసం పెంచే మగ మేకలకు",
    note:
      `${NEW_DATED_REPEATS} Under the health form's next due date for a meat male's ET dose: leave it empty unless the vet wrote a date, and the app dates his next ET dose {date}, the 1st of the month {months} months after this dose. Check 'నెలలు నిండే నెలలోని 1వ తారీఖు' reads as 'the 1st of the month in which {months} months are up', not 'the 1st of the next month after {months} months'.`,
  },
  {
    key: "health.form.etProtocolNextDueHintGrower",
    watch: "ఎదిగే ఆడ మేకలకు",
    note: `${NEW_DATED_REPEATS} The same for a young female in the kid or foundation pen (every 4 months).`,
  },
  {
    key: "health.form.etProtocolNextDueHintEarlyCourse",
    watch: "తల్లి నుంచి వచ్చిన రక్షణ",
    note:
      `${NEW_DATED_REPEATS} The same for a kid of an unprotected dam after its day-7 and day-35 doses: its next ET dose comes in the month it turns {age_months} months, because doses in its first weeks may not take while its mother's antibodies last.`,
  },
  {
    key: "health.form.etProtocolNextDuePenHint",
    watch: "ఒక నెల 1వ తారీఖుకు",
    note:
      `${NEW_DATED_REPEATS} Under the next due date of a pen's ET record: leave it empty unless the vet wrote a date for every animal on the list (a typed date becomes every listed animal's).`,
  },
  {
    key: "health.form.firstDoseRoundNextDueWarning",
    watch: "మొదటి టీకాల రౌండ్‌లో",
    note:
      `${NEW_DATED_REPEATS} A warning when a date is typed on a kids' first-vaccinations round: it becomes every recorded kid's next due date. 'మొదటి టీకాల రౌండ్' must match the round's duty title ('మేక పిల్లలకు ... మొదటి టీకాలు').`,
  },
  {
    key: "health.form.fmdNearClostridialOne",
    watch: "ఏ వరుసలో అయినా",
    note:
      `${NEW_DATED_REPEATS} A warning on one goat's ET, tetanus or Black Quarter record (repair 1 added Black Quarter): she had an FMD dose on {date}, less than a week away. Check 'ఏ వరుసలో అయినా' reads as 'whichever comes first'.`,
  },
  {
    key: "health.form.fmdNearClostridialPen",
    watch: "ఏ వరుసలో అయినా",
    note: `${NEW_DATED_REPEATS} The same on a pen review, naming the {count} goats ({tags}); repair 1 added Black Quarter.`,
  },
  {
    key: "health.form.fmdNearClostridialPenOne",
    watch: "ఏ వరుసలో అయినా",
    note: `${NEW_DATED_REPEATS} The same for one listed goat ({tags}); repair 1 added Black Quarter.`,
  },
  {
    key: "health.log.nextDueAuthority.finisherEt",
    watch: "ఫారం నియమం",
    note:
      `${NEW_DATED_REPEATS} In the health log beside a next due date the app wrote for a meat male's ET dose (the English is the server's own text, 'Farm protocol: finisher ET').`,
  },
  {
    key: "health.log.nextDueAuthority.growerEt",
    watch: "ఎదిగే ఆడ మేకకు",
    note: `${NEW_DATED_REPEATS} The same for a young female's ET dose ('Farm protocol: grower ET').`,
  },
  {
    key: "health.log.nextDueAuthority.kidEarlyEt",
    watch: "జున్ను పాలతో రక్షణ రాని పిల్ల",
    note:
      `${NEW_DATED_REPEATS} The same for the booster date of an unprotected kid's day-7 ET dose ('Farm protocol: dam not protected'); the words match health.form.kidEarlyEtNextDueHint.`,
  },
  {
    key: "health.vaxGuide.step3",
    watch: "లైవ్ టీకాలు",
    note:
      `${CHANGED_DATED_REPEATS} Step 3 of 'Before you vaccinate' added the register's live-vaccine handling (Q17); since herd-vaccines-01-cadence that handling (the 1-hour vial, a new needle for every goat) is in step 5's bullets (health.vaxGuide.step5Live, step5Needle), and step 3 keeps the live and killed vaccines' signs.`,
  },
  // dated-repeats-and-young-stock-guards repair 1.
  {
    key: "health.deferral.spacingFmdFirstDose",
    watch: "ముందుగా గాలికుంటు",
    note:
      `${NEW_DATED_REPEATS_REPAIR} Beside a Bakrid sale male in the week before his 60 days without FMD: his FMD was given first, on {fmd_on}, so his ET, tetanus or Black Quarter vaccine waits 7 days after it. ${DATED_REPEATS_REPAIR_WORDS}`,
  },
  {
    key: "health.deferral.spacingFmdFirstDue",
    watch: "బక్రీద్ అమ్మకం మేక",
    note:
      `${NEW_DATED_REPEATS_REPAIR} The same while his FMD is still to be given (from {fmd_due}, by {fmd_by}, his last FMD day): his ET waits until 7 days after it. ${DATED_REPEATS_REPAIR_WORDS}`,
  },
  {
    key: "health.form.clostridialAfterFmdOne",
    watch: "జబ్బవాపు",
    note:
      `${NEW_DATED_REPEATS_REPAIR} A warning on one goat's FMD record: she has a {programme} dose (ET, tetanus or Black Quarter) recorded on {date}, less than a week after it. It matches health.form.fmdNearClostridialOne, the other order. ${DATED_REPEATS_REPAIR_WORDS}`,
  },
  {
    key: "health.form.clostridialAfterFmdPen",
    watch: "ఏ వరుసలో అయినా",
    note: `${NEW_DATED_REPEATS_REPAIR} The same on a pen review, naming the {count} goats ({tags}).`,
  },
  {
    key: "health.form.clostridialAfterFmdPenOne",
    watch: "ఏ వరుసలో అయినా",
    note: `${NEW_DATED_REPEATS_REPAIR} The same for one listed goat ({tags}).`,
  },
  {
    key: "health.form.liveDoseNearOne",
    watch: "ఒకేసారి పట్టుకుని",
    note:
      `${NEW_DATED_REPEATS_REPAIR} A warning on one goat's PPR or goat pox record: she had another live dose ({programme}) on {date}, less than 4 weeks away. Both are given in one handling, or at least 4 weeks apart. ${DATED_REPEATS_REPAIR_WORDS}`,
  },
  {
    key: "health.form.liveDoseNearPen",
    watch: "ఒకేసారి పట్టుకుని",
    note: `${NEW_DATED_REPEATS_REPAIR} The same on a pen review, naming the {count} goats ({tags}).`,
  },
  {
    key: "health.form.liveDoseNearPenOne",
    watch: "ఒకేసారి పట్టుకుని",
    note: `${NEW_DATED_REPEATS_REPAIR} The same for one listed goat ({tags}).`,
  },
  {
    key: "health.round.youngStockNote",
    watch: "బూస్టర్, మళ్లీ వేసే టీకాల రౌండ",
    note:
      `${CHANGED_DATED_REPEATS_REPAIR} The booster rounds are now named as their duty title names them, the booster and repeat rounds ('బూస్టర్, మళ్లీ వేసే టీకాల రౌండ్').`,
  },
  {
    key: "health.round.youngStockNoteOne",
    watch: "బూస్టర్, మళ్లీ వేసే టీకాల రౌండ",
    note: `${CHANGED_DATED_REPEATS_REPAIR} The same, for one animal.`,
  },  // herd-vaccines-01-cadence: every key it added, and every one whose text it
  // changed (the guide's steps 2, 3, 5 and 6, the May, PPR and goat pox
  // titles).
  {
    key: "health.vaxGuide.step2",
    watch: "చల్లని పెట్టెలో",
    note: `${CHANGED_HV01} Step 2 now keeps the vaccines in the cold box (step 5's cold-chain rule) instead of 'vials on ice'.`,
  },
  {
    key: "health.vaxGuide.step3",
    watch: "లైవ్ టీకాలు",
    note: `${CHANGED_HV01} Step 3 keeps only the live and killed vaccines' signs: the vial and needle rules moved to step 5's bullets, so each rule has one wording.`,
  },
  {
    key: "health.vaxGuide.step5",
    watch: "లిస్టులోని మిగతా మేకలకు టీకా వేయండి",
    note: `${CHANGED_HV01} Step 5 is now the vaccinate step (new meaning): never a sick goat or a pen under a disease hold, then vaccinate the other listed goats by the seven bullets under it. The leave-outs moved to step 6.`,
  },
  {
    key: "health.vaxGuide.step6",
    watch: "టీకా పడకముందే పారిపోయింది",
    note: `${CHANGED_HV01} Step 6 is now the leave-outs after vaccinating (new meaning): every listed goat not vaccinated (not found, tag unreadable, ran off before her dose) is left out with the reason before recording. The owed lists and camps moved to step 8.`,
  },
  {
    key: "health.vaxGuide.step5Cold",
    watch: "గడ్డకట్టనివ్వవద్దు",
    note: `${NEW_HV01} Step 5's cold-chain bullet: expiry, kept cold, a dried vial must pull its diluent in, FMD and ET + TT never frozen. ${HV01_WORDS}`,
  },
  {
    key: "health.vaxGuide.step5Live",
    watch: "1 గంట లోపు వాడండి",
    note: `${NEW_HV01} Step 5's live-vial bullet: chill the diluent first, mix only once the goats are in the pen, on ice in the shade, within 1 hour (never after 2 hours), no spirit or disinfectant. 'కలపండి' (mix, reconstitute) must be the word the crew uses for making up a vial.`,
  },
  {
    key: "health.vaxGuide.step5Needle",
    watch: "ప్రతి మేకకు కొత్త సూది",
    note: `${NEW_HV01} Step 5's needle bullet: one person holds; a new needle for every goat; a new or boiled syringe per vaccine; never two vaccines in one syringe; never back into a bottle or recapped by hand.`,
  },
  {
    key: "health.vaxGuide.step5Site",
    watch: "మెడకు చెరో వైపు",
    note: `${NEW_HV01} Step 5's site bullet: neck only; FMD deep in the neck muscle a hand's width from any other injection; PPR and goat pox in one handling on opposite sides of the neck only for a goat on both lists. ${DATED_REPEATS_REPAIR_WORDS}`,
  },
  {
    key: "health.vaxGuide.step5Dose",
    watch: "రెండో ఇంజక్షన్ ఎప్పుడూ వద్దు",
    note: `${NEW_HV01} Step 5's dose bullet: the label's dose once; a spilled FMD or ET + TT dose given again in full; a live vaccine given again only if none went in, never a second injection once any went under the skin. It must read as a firm rule.`,
  },
  {
    key: "health.vaxGuide.step5Sharps",
    watch: "సూదుల డబ్బాలో",
    note: `${NEW_HV01} Step 5's sharps bullet: the sharps box, a closed bag for vials and leftovers, both to the vet hospital.`,
  },
  {
    key: "health.vaxGuide.step5NeedleStick",
    watch: "మనుషుల డాక్టరు",
    note: `${NEW_HV01} Step 5's needle-prick bullet: wash at once; after an oil vaccine stop work and see a doctor at once with the label; go back after 12 hours of pain. It must read as urgent.`,
  },
  {
    key: "health.vaxGuide.step7",
    watch: "అత్యవసర మందుల పెట్టెను",
    note: `${NEW_HV01} Step 7: record while watching the goats for 1 hour after the last injection; the vet's reaction kit at once for a goat that collapses, gasps or swells, then phone the vet; what to tell the owner in the days after. ${HV01_WORDS}`,
  },
  {
    key: "health.vaxGuide.step8",
    watch: "'బాకీ టీకాలు' లిస్టులో",
    note: `${CHANGED_HV01} Step 8 is the earlier step 6 (moved): the owed lists, the government camp (now: hand the team the farm's own new needles, one for every goat, and watch those goats for 1 hour too) and the 'Vaccinated anyway' tick, whose words must match health.form.vaccinatedAnyway's 'అయినా టీకా వేశారు'. ${HRDS_SESSION}`,
  },
  {
    key: "health.vaxGuide.reminder",
    watch: "చివరి ఇంజక్షన్ తర్వాత 1 గంట",
    note: `${NEW_HV01} The reminder under the guide's title, shown open or closed.`,
  },
  {
    key: "tasks.skip.firstRoundHint",
    watch: "వాయిదా పడుతుంది",
    note: `${NEW_HV01} The skip dialog's line on a farm's first PPR or goat pox round: a skip puts it off, and the next 1st or 15th lists its goats again, a goat added by hand too (never 'not asked again', as for other rounds), except a goat left out as 'Not eligible' or 'No dose owed', whom the first rounds leave to the 15 December round or a list she is added to (verification round 1 repair). To dose her sooner the line names only what the app has: an open first round she is added to by hand, or the vet's dose on her own record (verification round 2 repair; never a 'later list', which may not come). The two quoted words must match health.round.exclusionKind.NOT_ELIGIBLE ('అర్హత లేదు') and NO_DOSE_OWED ('టీకా బాకీ లేదు'); 'చేతితో చేర్చిన' and 'మీరే చేర్చండి' follow health.round.addAnimal's 'చేర్చాల్సిన'; 'తెరిచి ఉన్న' follows health.round.quarantineNote's 'ఇంకా తెరిచి ఉంటే', and 'ఆమె సొంత నమోదులో' follows health.vaxGuide.step4Drench.`,
  },
  {
    key: "health.round.exclusionKindNotEligibleHint",
    watch: "పుట్టిన తేదీని సరిచేయండి",
    note: `${NEW_HV01} Shown under the 'Why left out' choice when 'Not eligible' is chosen (verification round 1 repair): the decision holds until a later list asks her (on a farm's first PPR or goat pox round, the 15 December round), a doe that may be in kid gets her pregnancy recorded instead, and a goat too young gets her birth date corrected. 'చూడి అయ్యుండొచ్చు' follows health.deferral.livePossible; 'అంచనా సంభోగం తేదీ' follows breeding.pregnancy.description.`,
  },
  {
    key: "health.programmeNote.fmd",
    watch: "మెడ కండరంలో లోతుగా",
    note: `${NEW_HV01} ${HV01_NOTE_WORDS}`,
  },
  {
    key: "health.programmeNote.ppr",
    watch: "చల్లబరిచిన దాని సొంత ద్రావణంతో",
    note: `${NEW_HV01} ${HV01_NOTE_WORDS}`,
  },
  {
    key: "health.programmeNote.enterotoxaemia_et",
    watch: "ET + TT సీసా నుంచి",
    note: `${NEW_HV01} ${HV01_NOTE_WORDS}`,
  },
  {
    key: "health.programmeNote.haemorrhagic_septicaemia_hs",
    watch: "ఆన్ చేస్తేనే",
    note: `${NEW_HV01} ${HV01_NOTE_WORDS}`,
  },
  {
    key: "health.programmeNote.goat_pox",
    watch: "చూడి అయ్యుండొచ్చనే",
    note: `${NEW_HV01} ${HV01_NOTE_WORDS}`,
  },
  {
    key: "health.programmeNote.black_quarter",
    watch: "ఈ ఫారంలో వేయరు",
    note: `${NEW_HV01} ${HV01_NOTE_WORDS}`,
  },
  {
    key: "health.programmeNote.johne_s_disease",
    watch: "టీకా వేయరు",
    note: `${NEW_HV01} ${HV01_NOTE_WORDS}`,
  },
  {
    key: "health.programmeNote.anthrax",
    watch: "తోక చర్మం కింద",
    note: `${NEW_HV01} ${HV01_NOTE_WORDS}`,
  },
  {
    key: "health.programmeNote.ccpp",
    watch: "లైసెన్సు ఉన్న CCPP టీకా లేదు",
    note: `${NEW_HV01} ${HV01_NOTE_WORDS}`,
  },
  {
    key: "health.programmeNote.tetanus_tt",
    watch: "అవసరమైనప్పుడే",
    note: `${NEW_HV01} ${HV01_NOTE_WORDS}`,
  },
  {
    key: "health.programmeNote.et_tt_pre_kidding",
    watch: "ప్రతి చూడికీ",
    note: `${NEW_HV01} ${HV01_NOTE_WORDS}`,
  },
  {
    key: "health.programmeNote.deworming",
    watch: "పరీక్ష ప్రకారమే",
    note: `${NEW_HV01} ${HV01_NOTE_WORDS}`,
  },
  {
    key: "health.programmeNote.anti_coccidial_drench",
    watch: "తేదీ ప్రకారం ఇచ్చే మందు కాదు",
    note: `${NEW_HV01} ${HV01_NOTE_WORDS}`,
  },
  {
    key: "health.round.programmeNote",
    watch: "ఎలా వేయాలి",
    note: `${NEW_HV01} Under a vaccine round's panel, once a vaccine is picked: its timing note ({note}, a health.programmeNote.* value) after its name.`,
  },
  {
    key: "taskGen.et_hs_premonsoon_round",
    watch: "మే 31 లోపు",
    note: `${CHANGED_HV01} The 1 May round now asks ET only (no HS), from 2 months; young kids get it in the kids' rounds; finish by 31 May. 'చిటుకు రోగం (ET)' follows taskGen.programme.et.`,
  },
  {
    key: "taskGen.ppr_vaccination_round",
    watch: "PPR టీకా రౌండ్",
    note: `${CHANGED_HV01} The PPR round now comes once a year on 15 December ({month} is December), with the goat pox round; there is no anniversary round.`,
  },
  {
    key: "taskGen.goat_pox_round",
    watch: "టీకా రౌండ్",
    note: `${CHANGED_HV01} The goat pox round moved from 1 November to 15 December ({month} is December), with the PPR round, and lists animals only.`,
  },
  {
    key: "taskGen.ppr_first_round",
    watch: "మొదటి PPR",
    note: `${NEW_HV01} A farm's first PPR round, at a 1st or 15th until its first 15 December round ({session} is the day's date). Check 'తర్వాత: డిసెంబర్ 15 రౌండ్' reads as 'the next round is 15 December'.`,
  },
  {
    key: "taskGen.goat_pox_first_round",
    watch: "మొదటి మేకల మశూచి",
    note: `${NEW_HV01} A farm's first goat pox round, the same as the first PPR round.`,
  },

  // quarantine-v2 (round A): every new or changed Telugu string.
  {
    key: "taskGen.quarantine_arrival_inspection",
    watch: "పళ్లను బట్టి వయసు",
    note:
      `${CHANGED_QV2} The day-1 check of every goat once rested: 'పళ్లను బట్టి వయసు' is the age ` +
      "by her teeth, 'గోమార్లను చేతి తొడుగులతో తీయండి' pulls ticks with gloves, and the " +
      "handled-last line is kept word for word.",
  },
  {
    key: "taskGen.quarantine_arrival_long_hot_journey",
    watch: "ఎండలో దూర ప్రయాణం",
    note: `${NEW_QV2} After the arrival check's title, after a journey of over 6 hours in April to June: the vet checks the batch on days 4 and 11.`,
  },
  {
    key: "taskGen.quarantine_dung_sample",
    watch: "పేడ కలిపి ఒక నమూనా",
    note: `${NEW_QV2} Day 1, before any drench: one pooled dung sample of 10 goats; 'వేరే కుప్పలో' puts quarantine dung on its own heap.`,
  },
  {
    key: "taskGen.quarantine_rest",
    watch: "మేత ప్రణాళికలో",
    note:
      `${CHANGED_QV2} The rest days no longer say 'no grain': the duty points to the feeding plan ` +
      "(మేత ప్రణాళిక) and never contradicts it. 'ఎండు మేత (చొప్ప)' is stover to appetite: check " +
      "the crew's word for it.",
  },
  {
    key: "taskGen.quarantine_deworm",
    watch: "మేత ఆపవద్దు",
    note:
      `${CHANGED_QV2} The four drugs by mouth, one after another, by each goat's own weight; 'no ` +
      "fasting' is 'మేత ఆపవద్దు' (do not stop her feed). The last clause leaves out a drug the " +
      "app marks for a goat." +
      LEVAMISOLE_RIDER,
  },
  {
    key: "taskGen.quarantine_et_dose1",
    watch: "అదే సారి",
    note: `${NEW_QV2} ET + TT dose 1 on day 4, in the same handling as the drench ('అదే సారి').`,
  },
  {
    key: "taskGen.quarantine_ppr_vaccine",
    watch: "పర్యవేక్షణలోనే",
    note: `${CHANGED_QV2} Day 11 now (was day 10): the fitness check first, and the vet supervises a live vaccine.`,
  },
  {
    key: "taskGen.quarantine_goat_pox_vaccine",
    watch: "మెడకు అవతలి వైపు",
    note: `${CHANGED_QV2} Day 11 now (was day 30), on the other side of the neck from PPR, for males and females under 3 months.`,
  },
  { key: "taskGen.quarantine_fmd_vaccine", note: `${CHANGED_QV2} Day 11 now (was day 40), deep in the neck muscle.` },
  {
    key: "taskGen.quarantine_dung_counts",
    watch: "సొంత నంబరు వేసిన డబ్బాలో",
    note: `${NEW_QV2} Day 18: each drenched goat's own dung sample, in her own numbered pot, for the lab's worm egg count.`,
  },
  { key: "taskGen.quarantine_hs_vaccine", watch: "గొంతువాపు (HS)", note: NEW_QV2 },
  { key: "taskGen.quarantine_hs_booster", watch: "రెండో మోతాదు", note: NEW_QV2 },
  { key: "taskGen.quarantine_et_booster", watch: "14 లేదా ఎక్కువ రోజులైంది", note: NEW_QV2 },
  { key: "taskGen.quarantine_fmd_booster", watch: "21 లేదా ఎక్కువ రోజులైంది", note: NEW_QV2 },
  {
    key: "taskGen.quarantine_vet_visit",
    watch: "బ్రూసెల్లోసిస్ రక్త పరీక్ష",
    note: `${NEW_QV2} Day 30. 'బ్రూసెల్లోసిస్' and 'స్కాన్' are transliterations: check the vet's own words.`,
  },
  { key: "taskGen.quarantine_fluke_drench", watch: "ఫ్లూక్ (కాలేయపు జలగ)", note: NEW_QV2 },
  {
    key: "taskGen.quarantine_redrench",
    watch: "మోక్సిడెక్టిన్",
    note: NEW_QV2 + LEVAMISOLE_RIDER,
  },
  ...(
    [
      "taskGen.quarantine_drench_catch_up",
      "taskGen.quarantine_catch_up_ppr",
      "taskGen.quarantine_catch_up_goat_pox",
      "taskGen.quarantine_catch_up_fmd",
      "taskGen.quarantine_catch_up_fmd_booster",
      "taskGen.quarantine_catch_up_et",
      "taskGen.quarantine_catch_up_et_booster",
      "taskGen.quarantine_catch_up_hs",
    ] as const
  ).map((key) => ({
    key,
    watch: "క్వారంటైన్‌లో మిగిలిన",
    note:
      `${NEW_QV2} A catch-up list of the goats a quarantine dose left out ({tags}). 'మిగిలిన' ` +
      "(left over) is the release catch-up round's word too (taskGen.quarantine_release_catch_up_round)." +
      (key === "taskGen.quarantine_drench_catch_up" ? LEVAMISOLE_RIDER : ""),
  })),
  { key: "taskGen.quarantine_tt_follow_up", watch: "ధనుర్వాతం (TT) టీకా మళ్లీ", note: NEW_QV2 },
  { key: "taskGen.quarantine_et_follow_up", watch: "చిటుకు రోగం (ET) టీకా మళ్లీ", note: NEW_QV2 },
  {
    key: "taskGen.quarantine_not_drinking_vet",
    watch: "జబ్బు మేకల దొడ్డిలో",
    note: `${NEW_QV2} The vet's look at a goat not drinking on two drench days, a hospital-pen case.`,
  },
  {
    key: "taskGen.quarantine_unplanned_dose_vet",
    watch: "మేకలను పట్టే ఏ రోజునా",
    note: `${NEW_QV2} 'A handling day' is 'a day the goats are caught' (మేకలను పట్టే రోజు) here and in the guide.`,
  },
  { key: "taskGen.programme.et_booster", watch: "బూస్టర్", note: NEW_QV2 },
  { key: "taskGen.programme.fmd_booster", watch: "బూస్టర్", note: NEW_QV2 },
  {
    key: "purchases.dialog.createAnimalsHint",
    watch: "11వ రోజు PPR",
    note: `${CHANGED_QV2} The protocol v2 in order: PPR, goat pox and FMD on day 11; boosters on days 25 and 39.`,
  },
  ...(
    [
      "health.review.notListedHeading",
      "health.review.notListedBelowAge",
      "health.review.notListedNotApplicable",
      "health.review.notListedBelowDrenchAge",
      "health.review.notListedFullDrench",
      "health.review.notListedBoosterNotDue",
      "health.review.notListedNoFirstDose",
      "health.review.notListedCourseComplete",
      "health.review.notListedOther",
      "health.review.drenchMarked",
      "health.review.drenchMarkedProduct",
      "health.review.boosterMarked",
      "health.form.componentsPartialHint",
      "health.validation.componentsOne",
      "health.deferral.quarantineDrench",
      "health.deferral.quarantineDrenchDose",
      "health.deferral.quarantineDrenchListed",
      "health.deferral.quarantineDrenchOwed",
      "health.deferral.releasedToday",
      "health.vaxGuide.reason.quarantineDrench",
      "health.vaxGuide.reason.releasedToday",
      "serverErrors.sellerCardScope",
      "serverErrors.drenchLaterScope",
      "serverErrors.drenchLaterNotListed",
      "serverErrors.quarantinePenVaccine",
      "serverErrors.quarantineAdditionNearDrench",
    ] as const
  ).map((key) => ({ key, note: NEW_QV2 })),
  {
    key: "health.review.drenchLater",
    watch: "నీళ్లు తాగడం లేదు",
    note: `${NEW_QV2} The tick beside a goat on a quarantine drench list that is not drinking today: she is drenched tomorrow.`,
  },
  {
    key: "health.form.sellerCardSeen",
    watch: "అమ్మకందారు టీకా కార్డు",
    note: `${NEW_QV2} 'అమ్మకందారు' is the seller, as in health.form.givenBeforePurchase.`,
  },
  {
    key: "health.form.sellerHistoryOnly",
    watch: "చరిత్రగా మాత్రమే",
    note: `${NEW_QV2} 'చరిత్రగా మాత్రమే' (as history only): the dose is kept but counts for nothing.`,
  },
  ...(
    [
      "health.vaxGuide.reason.notFit",
      "health.vaxGuide.step4",
      "health.vaxGuide.step5Live",
      "health.vaxGuide.step6",
      "health.vaxGuide.step8",
      "serverErrors.beforePurchaseNotBought",
    ] as const
  ).map((key) => ({
    key,
    note:
      `${CHANGED_QV2} Added the quarantine case (a catch-up list on a handling day, the live ` +
      "vaccines under the registered vet, the seller's dose on the purchase day).",
  })),
];

/** One row of the packet. */
export interface ReviewRow {
  key: string;
  en: string;
  /** Undefined when the key has no Telugu and the English shows. */
  te: string | undefined;
  flags: readonly string[];
}

interface Section {
  title: string;
  about: string;
  rows: ReviewRow[];
}

function flagsFor(key: string, te: string | undefined): string[] {
  const notes = NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === key).map((flag) => flag.note);
  return te === undefined ? ["No Telugu yet: the English shows.", ...notes] : notes;
}

function catalogRow(key: MessageKey): ReviewRow {
  const value = TE[key];
  return { key, en: EN[key], te: value, flags: flagsFor(key, value) };
}

function enumRows(kind: EnumKind, codes: readonly string[] = enumCodes(kind)): ReviewRow[] {
  return codes.map((code) => {
    const key = `${kind}.${code}`;
    const value = teluguEnumLabel(kind, code);
    return { key, en: enumLabel(kind, code, "en"), te: value, flags: flagsFor(key, value) };
  });
}

function withPrefix(...prefixes: readonly string[]): MessageKey[] {
  return CATALOG_KEYS.filter((key) => prefixes.some((prefix) => key.startsWith(prefix)));
}

/** The packet's sections, in order, with their rows. */
export function reviewSections(): readonly Section[] {
  return [
    {
      title: "Duty titles",
      about:
        "The title of every duty the app generates (taskGen.*), on the duty board and the worker " +
        "tablet, and the batch label in front of each quarantine duty (tasks.batchDutyTitle).",
      rows: [...withPrefix("taskGen."), "tasks.batchDutyTitle" as const].map(catalogRow),
    },
    {
      title: "Herd rounds",
      about: "The herd-round panel on the health page (health.round.*): who a round lists, and why.",
      rows: withPrefix("health.round.").map(catalogRow),
    },
    {
      title: "Pen treatments in sets",
      about: "A pen treatment of more than 250 animals is reviewed and recorded in sets (health.form.chunk*, health.form.penSet*).",
      rows: withPrefix("health.form.chunk", "health.form.penSet").map(catalogRow),
    },
    {
      title: "Voiding a health record",
      about: "Voiding a wrong health record (health.void.*).",
      rows: withPrefix("health.void.").map(catalogRow),
    },
    {
      title: "Health and duty refusals",
      about:
        "What the worker reads when the server refuses a health record, a herd-round change or a " +
        "duty action (serverErrors.*), and the tablet's own sentence for a weighing round with " +
        "no weights yet (worker.weighingNeedsWeights).",
      rows: NATIVE_REVIEW_REFUSAL_KEYS.map(catalogRow),
    },
    {
      title: "Kidding history",
      about: "The recent-kiddings table and its facts (kidding.history.*).",
      rows: withPrefix("kidding.history.").map(catalogRow),
    },
    {
      title: "Duty categories",
      about: "The category chip on every duty and the duty filter (enum-labels.ts, taskCategory).",
      rows: enumRows("taskCategory"),
    },
    {
      title: "Mortality causes",
      about: "The coded cause of death a manager picks when an animal dies (enum-labels.ts, mortalityCause).",
      rows: enumRows("mortalityCause"),
    },
    {
      title: "Animal status and record types",
      about:
        "An animal's status (the Animals list and its filter, the animal's profile, a herd " +
        "round's 'left the herd' line; ACTIVE and INACTIVE are also the team register's " +
        "membership chip) and the health form's record type for a deworming (enum-labels.ts, " +
        "status and eventType; NATIVE_REVIEW_ENUM_ROWS in frontend/src/lib/i18n/review-packet.ts).",
      rows: NATIVE_REVIEW_ENUM_ROWS.flatMap(({ kind, codes }) => enumRows(kind, codes)),
    },
    {
      title: "Other keys",
      about:
        "Strings outside the sections above that a cluster added or changed (NATIVE_REVIEW_EXTRA_KEYS " +
        "in frontend/src/lib/i18n/review-packet.ts).",
      rows: NATIVE_REVIEW_EXTRA_KEYS.map(catalogRow),
    },
  ];
}

/** A catalog or enum value as one Markdown table cell: the table's separator
 * and the characters that would start markup are escaped. An underscore inside
 * a placeholder ({age_months}) cannot start emphasis, so it stays readable. */
export function markdownCell(text: string): string {
  return text
    .replace(/\\/g, "\\\\")
    .replace(/([|<*`])/g, "\\$1")
    .replace(/\s*\r?\n\s*/g, " ");
}

/** A flag note as a cell: notes are written for the packet, so only the
 * table's own separator is escaped. */
function noteCell(notes: readonly string[]): string {
  return notes.map((note) => note.replace(/\|/g, "\\|")).join(" · ");
}

function penLabel(code: string): string {
  return enumLabel("bucket", code, "te");
}

/** A few titles as the tablet shows them, with real values in the placeholders. */
function examples(): string[] {
  const rendered = (key: MessageKey, args: Record<string, string | number>) =>
    interpolate(TE[key] ?? EN[key], args);
  const releaseTitle = rendered("taskGen.quarantine_release", { bucket: penLabel("FOUNDATION") });
  return [
    rendered("taskGen.move_to_pregnancy_late", { tag: "G-101", bucket: penLabel("PREGNANCY_LATE") }),
    rendered("taskGen.wean_kids", { tag: "G-101", bucket: penLabel("RESTING") }),
    rendered("tasks.batchDutyTitle", { batch_id: 12, title: releaseTitle }),
    rendered("tasks.batchDutyTitle", {
      batch_id: 13,
      title: rendered("taskGen.quarantine_release_mixed", {
        female_bucket: penLabel("FOUNDATION"),
        male_bucket: penLabel("MALE_KIDS"),
      }),
    }),
    // health-07 (register H07-VALUES): the kids' first FMD, PPR and Goat Pox
    // doses are one round at 4 months.
    rendered("taskGen.young_stock_first_dose_round", {
      age_months: 4,
      month: TE["taskGen.month.12"] ?? EN["taskGen.month.12"],
      year: 2026,
      components: [
        "taskGen.programme.fmd",
        "taskGen.programme.ppr",
        "taskGen.programme.goat_pox",
      ]
        .map((key) => TE[key as MessageKey] ?? EN[key as MessageKey])
        .join(", "),
    }),
  ];
}

function header(sections: readonly Section[]): string[] {
  const rows = sections.flatMap((section) => section.rows);
  const flagged = rows.filter((row) => row.flags.length > 0).length;
  const { herd, heat, withdrawal, duty, dip, farm, recordDetails } = TE_CORE_TERMS;
  /** The screening walkthrough's opening words, before its colon. */
  const walkthrough = (TE["screening.check.description"] ?? EN["screening.check.description"])
    .split(":")[0];
  return [
    "# Telugu native-review packet",
    "",
    "Every Telugu string a worker acts on in a duty, a herd round, a refusal or the kidding",
    "history, with its English source. No native Telugu speaker wrote these strings: the",
    "agents that did used the glossary below. This packet is for frontend-03's native-speaker",
    "session (UI decision 8), which reviews every row, not only the flagged ones.",
    "",
    "**Generated: do not edit.** `frontend/scripts/build-telugu-review-packet.mjs` builds this",
    "file from `frontend/src/lib/i18n/en.ts`, `te.ts` and `frontend/src/lib/enum-labels.ts`,",
    "and `frontend/src/lib/i18n/review-packet.test.ts` fails when it differs from a fresh",
    "build, so a new or changed string cannot skip the review. After a catalog change, run",
    "`node scripts/build-telugu-review-packet.mjs` from `frontend/`. Corrections go into",
    "`te.ts` (a glossary word into `te-glossary.ts`), then rebuild.",
    "",
    "## The gate before release to workers (UI decision 8)",
    "",
    "1. **Crew word test.** Fifteen minutes in the shed with 5 crew members. A word passes",
    "   when 4 of 5 name it or pick it unaided. Test the pen word first: " +
      `${TE_PEN.one} / ${TE_PEN.many}.`,
    "   If it fails, or reads as 'toilet', switch to కొట్టం / కొట్టాలు (te-glossary.ts lists",
    "   every form to replace). Read out the screening walkthrough's opening,",
    `   '${walkthrough}' (screening.check.description), and check that nobody hears`,
    `   'go to the toilet'. Then test the deworming word: ${deworm.word}, never`,
    `   పురుగుల మందు (insecticide). If the crew says ${deworm.alternative}, switch to it`,
    "   (te-glossary.ts, TE_CORE_TERMS.deworm).",
    "2. **Second reviser.** A second native Telangana Telugu speaker, not the first reviewer,",
    "   revises every row (ISO 17100 5.3.3).",
    "3. **360 px tablet screenshots.** Both reviewers sign off the Telugu screens at 360 px",
    "   width: the worker board, the duty list, the herd-round panel and the kidding history.",
    "4. **Manual IME check** on a real Android phone (Gboard Telugu) and on an iPad. On the",
    "   health page, open a herd round's panel, type a Telugu reason, commit each word with",
    "   Enter, and confirm that nothing posts until the final Enter",
    "   (`health-round-progress.tsx`, `onReasonKeyDown`).",
    "",
    "Record the results in the sign-off notes, not in this file: both reviewers' names and",
    "dates, the word-test tally, the IME check on each device, the screenshots, and every",
    "correction.",
    "",
    "## The glossary in force",
    "",
    `- Pen: ${TE_PEN.one} / ${TE_PEN.many}, provisional until the crew word test.`,
    `- Herd: ${herd.word}. Heat: ${heat.word}. Medicine withdrawal: ${withdrawal.word}.`,
    `- Duty: ${duty.word} / ${duty.many}. Dip: ${dip.word}డం. Farm: ${farm.word} (never a form).`,
    `- Deworming: ${deworm.word} (plural ${deworm.word}లు), provisional until the crew word test.`,
    `- Opening a form: ${recordDetails.word}.`,
    "- The husbandry words (udder, colostrum, weaning, disinfect, Goat Pox and the rest) are",
    "  pinned by `TERM_RULES` in `frontend/src/lib/i18n/glossary.test.ts`.",
    "",
    "## How to read a row",
    "",
    "- **Key**: the catalog key, or the enum code. **English**: the source. **Telugu**: what",
    "  the worker sees. **Flag**: why to look twice; a blank flag still needs the review.",
    "- Braces are filled in at run time: `{tag}` an ear tag (G-101), `{bucket}` a pen's name",
    "  (గర్భం B, ప్రసూతి), `{date}` and `{kidding_date}` a date, `{month} {year}` the round's",
    "  month, `{components}` vaccine names, `{count}` a number. Check the case ending after a",
    "  brace, and that a `One` or `_one` key reads in the singular.",
    "- Some titles as the tablet shows them:",
    ...examples().map((line) => `  - ${markdownCell(line)}`),
    "",
    `${rows.length} rows, ${flagged} flagged.`,
  ];
}

function sectionLines(section: Section, index: number): string[] {
  const lines = [`## ${index + 1}. ${section.title}`, "", section.about, ""];
  if (section.rows.length === 0) {
    return [...lines, "No keys yet. They join this section when a change adds them."];
  }
  return [
    ...lines,
    "| Key | English | Telugu | Flag |",
    "| --- | --- | --- | --- |",
    ...section.rows.map(
      (row) =>
        `| \`${row.key}\` | ${markdownCell(row.en)} | ${row.te === undefined ? "—" : markdownCell(row.te)} | ${noteCell(row.flags)} |`,
    ),
  ];
}

/** The whole packet, as docs/i18n/telugu-review-packet.md holds it. */
export function buildTeluguReviewPacket(): string {
  const sections = reviewSections();
  const body = sections.flatMap((section, index) => ["", ...sectionLines(section, index)]);
  return `${[...header(sections), ...body].join("\n")}\n`;
}
