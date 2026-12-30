"""The legal bucket-transition graph (pure: no ORM imports).

Single source of truth for which lifecycle moves exist and which workflow
contexts may cause them. ``services.animals`` consumes it for its factual
guards; ``app.simulation.daily_ops`` consumes it to validate every simulated
move, so the operational state machine and the daily simulation can never
disagree about what a legal transition is.
"""

from __future__ import annotations

from typing import Literal

from .enums import Bucket

TransitionContext = Literal[
    "manual",
    "history_override",
    "breeding",
    "ultrasound",
    # breeding-01: a pregnancy recorded from an off-farm or unrecorded service
    # places the doe by gestation day (services.breeding
    # .record_unrecorded_service_pregnancy). Workflow-only.
    "pregnancy_record",
    # quarantine-v2 round B, repair 5: a doe in a pregnancy pen whose pregnancy
    # never was (its scan corrected, the estimate wrong) leaves it.
    "pregnancy_corrected",
    "quarantine_release",
    "delivery",
    "kidding",
    "abortion",
    "postpartum",
    "weaning",
    "orphan_weaning",
]
TransitionFacts = tuple[float | None, bool]

# Each edge is intentional.  Workflow-only edges cannot be forged through
# POST /animals/{id}/move: the corresponding domain record/task must cause
# them.  ``history_override`` is handled separately after the factual guards.
LEGAL_BUCKET_TRANSITIONS: dict[tuple[str, str], frozenset[str]] = {
    # A batch animal is still released only by the guarded day-45 duty —
    # move_bucket refuses the manual form for anything carrying a
    # purchase_batch_id. "manual" exists for an animal entered straight into
    # QUARANTINE (a historical mid-quarantine import owns no batch, so no
    # protocol series and no release duty were ever generated for it) which
    # would otherwise be stuck in the bucket for good.
    (Bucket.QUARANTINE.value, Bucket.FOUNDATION.value): frozenset({"manual", "quarantine_release"}),
    # breeding-01: the batch release places each animal where it belongs. A
    # doe bought in kid goes to the pregnancy bucket of her gestation day, a
    # dam that kidded in quarantine to RECOVERY with the kids born there, and
    # a kid born there whose dam is gone to its kid pen. Release-only: a kid
    # born in quarantine cannot be moved out by hand, and a batch animal
    # leaves only through the guarded day-45 duty.
    (Bucket.QUARANTINE.value, Bucket.PREGNANCY_EARLY.value): frozenset({"quarantine_release"}),
    (Bucket.QUARANTINE.value, Bucket.PREGNANCY_LATE.value): frozenset({"quarantine_release"}),
    (Bucket.QUARANTINE.value, Bucket.DELIVERY.value): frozenset({"quarantine_release"}),
    (Bucket.QUARANTINE.value, Bucket.RECOVERY.value): frozenset({"quarantine_release"}),
    # animals-01 / UI decision 7: the release sends every bought male (sex
    # 'M') to MALE_KIDS, never into FOUNDATION's 6-7-month doelings. "manual"
    # serves only an animal with no purchase batch (move_bucket fences every
    # non-override manual exit from QUARANTINE for a batch animal, and for a
    # kid born there that waits for its dam's release): a historical import
    # stranded in QUARANTINE by the old create dialog's default moves to its
    # kid pen by hand. The bucket's sex guard runs first, so a female is
    # never admitted to MALE_KIDS nor a male to FEMALE_KIDS.
    (Bucket.QUARANTINE.value, Bucket.MALE_KIDS.value): frozenset({"manual", "quarantine_release"}),
    (Bucket.QUARANTINE.value, Bucket.FEMALE_KIDS.value): frozenset(
        {"manual", "quarantine_release"}
    ),
    (Bucket.FOUNDATION.value, Bucket.BREEDING.value): frozenset({"manual", "breeding"}),
    # animals-01 / UI decision 7: a bought male released into FOUNDATION
    # before release-by-sex moves to the fattening pen by hand (a planned
    # breeding buck goes on to BREEDING from MALE_KIDS). Only males: the
    # MALE_KIDS sex guard refuses a female.
    (Bucket.FOUNDATION.value, Bucket.MALE_KIDS.value): frozenset({"manual"}),
    (Bucket.FEMALE_KIDS.value, Bucket.FOUNDATION.value): frozenset({"manual"}),
    (Bucket.FEMALE_KIDS.value, Bucket.BREEDING.value): frozenset({"manual", "breeding"}),
    (Bucket.MALE_KIDS.value, Bucket.BREEDING.value): frozenset({"manual"}),
    (Bucket.RESTING.value, Bucket.BREEDING.value): frozenset({"manual", "breeding"}),
    (Bucket.BREEDING.value, Bucket.PREGNANCY_EARLY.value): frozenset(
        {"ultrasound", "pregnancy_record"}
    ),
    # breeding-01: a pregnancy from an off-farm or unrecorded service places a
    # doe outside the reproductive workflow by gestation day. Workflow-only;
    # no manual edge, so the manual move matrix is unchanged.
    (Bucket.BREEDING.value, Bucket.PREGNANCY_LATE.value): frozenset({"pregnancy_record"}),
    (Bucket.BREEDING.value, Bucket.DELIVERY.value): frozenset({"pregnancy_record"}),
    (Bucket.FOUNDATION.value, Bucket.PREGNANCY_EARLY.value): frozenset({"pregnancy_record"}),
    (Bucket.FOUNDATION.value, Bucket.PREGNANCY_LATE.value): frozenset({"pregnancy_record"}),
    (Bucket.FOUNDATION.value, Bucket.DELIVERY.value): frozenset({"pregnancy_record"}),
    (Bucket.FEMALE_KIDS.value, Bucket.PREGNANCY_EARLY.value): frozenset({"pregnancy_record"}),
    (Bucket.FEMALE_KIDS.value, Bucket.PREGNANCY_LATE.value): frozenset({"pregnancy_record"}),
    (Bucket.FEMALE_KIDS.value, Bucket.DELIVERY.value): frozenset({"pregnancy_record"}),
    (Bucket.RESTING.value, Bucket.PREGNANCY_EARLY.value): frozenset({"pregnancy_record"}),
    (Bucket.RESTING.value, Bucket.PREGNANCY_LATE.value): frozenset({"pregnancy_record"}),
    (Bucket.RESTING.value, Bucket.DELIVERY.value): frozenset({"pregnancy_record"}),
    (Bucket.PREGNANCY_EARLY.value, Bucket.PREGNANCY_LATE.value): frozenset({"manual"}),
    (Bucket.PREGNANCY_EARLY.value, Bucket.DELIVERY.value): frozenset({"delivery"}),
    (Bucket.PREGNANCY_LATE.value, Bucket.DELIVERY.value): frozenset({"manual", "delivery"}),
    # quarantine-v2 round B, repair 5: no open pregnancy is left (its scan was
    # corrected, or the vet found the estimate wrong). The move route and the
    # duty use this context only for such a doe: FOUNDATION, or RESTING after a
    # kidding or a loss.
    (Bucket.PREGNANCY_EARLY.value, Bucket.FOUNDATION.value): frozenset({"pregnancy_corrected"}),
    (Bucket.PREGNANCY_LATE.value, Bucket.FOUNDATION.value): frozenset({"pregnancy_corrected"}),
    (Bucket.DELIVERY.value, Bucket.FOUNDATION.value): frozenset({"pregnancy_corrected"}),
    (Bucket.PREGNANCY_EARLY.value, Bucket.RESTING.value): frozenset(
        {"abortion", "pregnancy_corrected"}
    ),
    (Bucket.PREGNANCY_LATE.value, Bucket.RESTING.value): frozenset(
        {"abortion", "pregnancy_corrected"}
    ),
    # A doe history-overridden from PREGNANCY_* back to BREEDING still carries
    # her confirmed pregnancy; recording its loss must remain possible.
    (Bucket.BREEDING.value, Bucket.RESTING.value): frozenset({"manual", "abortion"}),
    (Bucket.DELIVERY.value, Bucket.RESTING.value): frozenset(
        {"abortion", "weaning", "pregnancy_corrected"}
    ),
    # The override guard lets an owner park a pregnant doe in BREEDING; her kidding must still be
    # recordable from there, or the only exits are a second override or a fabricated abortion. Like
    # the other "kidding" edges this is workflow-only — POST /animals/{id}/move never sends the
    # "kidding" context.
    (Bucket.BREEDING.value, Bucket.RECOVERY.value): frozenset({"kidding"}),
    (Bucket.PREGNANCY_EARLY.value, Bucket.RECOVERY.value): frozenset({"kidding"}),
    (Bucket.PREGNANCY_LATE.value, Bucket.RECOVERY.value): frozenset({"kidding"}),
    (Bucket.DELIVERY.value, Bucket.RECOVERY.value): frozenset({"kidding"}),
    (Bucket.RECOVERY.value, Bucket.RESTING.value): frozenset({"postpartum", "weaning"}),
    (Bucket.RECOVERY.value, Bucket.MALE_KIDS.value): frozenset({"weaning", "orphan_weaning"}),
    (Bucket.RECOVERY.value, Bucket.FEMALE_KIDS.value): frozenset({"weaning", "orphan_weaning"}),
}
