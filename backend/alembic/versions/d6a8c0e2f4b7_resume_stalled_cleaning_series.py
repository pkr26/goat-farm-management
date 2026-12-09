"""resume recurring cleaning series stalled while awaiting verification

Revision ID: d6a8c0e2f4b7
Revises: c2e4a6b8d0f1
Create Date: 2026-12-05 00:00:00.000000+00:00

duties-01 (be-tasks-1, fe-operations-2). A recurring CLEANING duty used to
get its next occurrence only when a supervisor verified the previous one, and
that occurrence was dated from the verification day. While an occurrence
waited for review its series had no PENDING row at all: the cleaner's board
was empty, nothing went overdue and no SMS was sent. From this release the
next occurrence is created when an occurrence is first completed or skipped
(services/tasks.py spawn_next_occurrence), so verification no longer holds
the schedule back. This revision resumes the series that are stalled today.

Upgrade (data only; no schema change): for every recurring series whose
latest occurrence (greatest due_date) is

  * DONE in a verification-required category (CLEANING), i.e. awaiting
    verification, with no later row (it is the latest), and
  * linked to no animal, or to an ACTIVE one (a departed animal's series has
    ended; its pending duties were swept),

insert ONE PENDING successor copying the series' title, title key and args,
category, animal / batch / breeding links, auto_generated, assignment,
recur_days, recurring_series_id and creator. A pre-D9 personal row with no
role takes the assignee's retained membership role (as
resolve_personal_task_role_fallback does); a series with neither is skipped,
because ck_tasks_user_assignment_has_role refuses such a PENDING row.

The successor is due recur_days after the day the work was done,
max(due_date, the farm-local date of completed_at), but never before the
farm's today: a backfilled row never starts out overdue, so the rollout sends
no burst of overdue SMS. The farm's timezone is farms.timezone when PostgreSQL
knows it (pg_timezone_names), otherwise Asia/Kolkata, the fallback
utils.today uses. A successor that would fall after 9999-12-31 (absurd legacy
data that Python dates cannot hold) is not inserted. ON CONFLICT on
uq_task_recurring_series_due leaves any existing row alone, and a re-run
inserts nothing (the latest row is then the PENDING successor).

Cleanings already missed are not recreated. A series that drifted under the
old rule returns to its cadence from its next completion.

Downgrade: a deliberate no-op. The inserted successors are ordinary PENDING
occurrences that the previous release handles correctly (its verification
reuses any PENDING row of the series as the live successor, so no second
date appears), and they cannot be told apart from successors the new release
created at completion. Deleting them would stall those series again.

Rehearse before the rollout with the count in docs/deployment.md ("Recurring
cleaning duties waiting on verification") on a restored copy.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d6a8c0e2f4b7"
down_revision: str | Sequence[str] | None = "c2e4a6b8d0f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

# Frozen literals: a migration never imports application constants
# (models.constants.VERIFICATION_REQUIRED_CATEGORIES, MAX_RECUR_DAYS,
# utils.DEFAULT_BUSINESS_TIMEZONE).
VERIFICATION_REQUIRED = "'CLEANING'"
MAX_RECUR_DAYS = 3650
FALLBACK_TIMEZONE = "Asia/Kolkata"

# The stalled series and the successor each one gets. Shared by the upgrade
# and the rehearsal count in docs/deployment.md.
STALLED_SERIES = f"""
WITH farm_zone AS (
    SELECT f.id AS farm_id,
           COALESCE(
               (SELECT z.name FROM pg_timezone_names z WHERE z.name = f.timezone LIMIT 1),
               '{FALLBACK_TIMEZONE}'
           ) AS tz
    FROM farms f
),
latest AS (
    SELECT DISTINCT ON (t.farm_id, t.recurring_series_id) t.*
    FROM tasks t
    WHERE t.recurring_series_id IS NOT NULL
    ORDER BY t.farm_id, t.recurring_series_id, t.due_date DESC, t.id DESC
),
stalled AS (
    SELECT l.*,
           COALESCE(l.assigned_role_id, m.role_id) AS successor_role_id,
           GREATEST(
               l.due_date,
               ((l.completed_at AT TIME ZONE 'UTC') AT TIME ZONE z.tz)::date
           ) AS work_day,
           (now() AT TIME ZONE z.tz)::date AS farm_today
    FROM latest l
    JOIN farm_zone z ON z.farm_id = l.farm_id
    LEFT JOIN farm_memberships m
        ON m.farm_id = l.farm_id AND m.user_id = l.assigned_user_id
    WHERE l.status = 'DONE'
      AND l.category IN ({VERIFICATION_REQUIRED})
      AND l.completed_at IS NOT NULL
      AND l.recur_days BETWEEN 1 AND {MAX_RECUR_DAYS}
      AND (
          l.animal_id IS NULL
          OR EXISTS (
              SELECT 1 FROM animals a
              WHERE a.id = l.animal_id AND a.farm_id = l.farm_id AND a.status = 'ACTIVE'
          )
      )
)
"""

RESUMABLE = """
    (s.assigned_user_id IS NULL OR s.successor_role_id IS NOT NULL)
    AND s.work_day <= DATE '9999-12-31' - s.recur_days
"""

UPGRADE_SQL = (
    STALLED_SERIES
    + """
INSERT INTO tasks (
    farm_id, title, title_key, title_args, due_date, status, category,
    animal_id, purchase_batch_id, breeding_record_id, auto_generated,
    assigned_role_id, assigned_user_id, recur_days, recurring_series_id,
    created_by_id
)
SELECT s.farm_id, s.title, s.title_key, s.title_args,
       GREATEST(s.work_day + s.recur_days, s.farm_today),
       'PENDING', s.category,
       s.animal_id, s.purchase_batch_id, s.breeding_record_id, s.auto_generated,
       s.successor_role_id, s.assigned_user_id, s.recur_days, s.recurring_series_id,
       s.created_by_id
FROM stalled s
WHERE"""
    + RESUMABLE
    + """
ON CONFLICT ON CONSTRAINT uq_task_recurring_series_due DO NOTHING
"""
)

# The rehearsal: how many series the upgrade resumes.
COUNT_SQL = STALLED_SERIES + "SELECT count(*) FROM stalled s WHERE" + RESUMABLE


def upgrade() -> None:
    if op.get_context().as_sql:
        op.execute(UPGRADE_SQL)
        return
    result = op.get_bind().execute(sa.text(UPGRADE_SQL))
    logger.info("duties-01: resumed %d stalled recurring cleaning series", result.rowcount)


def downgrade() -> None:
    # Deliberate no-op: see the module docstring. The successors stay valid
    # PENDING occurrences under the previous release.
    pass
