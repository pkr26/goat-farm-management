#!/usr/bin/env bash
# Nightly PostgreSQL backup for Goat Farm Management.
#
# Usage: ./backend/scripts/backup.sh /var/backups/goatfarm
#
# A backup is published only after pg_dump completes, pg_restore can parse the
# archive, optional authenticated encryption succeeds, and its exact checksum
# sidecar has been written. A kernel advisory lock on a persistent destination
# inode serializes every producer using the same destination.
#
# Exit status: 0 a complete set; 2 a configuration error (nothing dumped);
# 3 another backup holds the lock; 4 (ops-04) the database WAS dumped and
# published, but as a database-only set (-dbonly, no .recovery.json) because
# the whole-system recovery inventory was missing, stale or invalid; any other
# non-zero status is a failed run that published nothing new.

set -euo pipefail
umask 077

DEST_DIR="${1:-./backups}"
KEEP="${GOATFARM_BACKUP_KEEP:-30}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
PYTHON_BIN="python3"
if [[ -x "${SCRIPT_DIR}/../.venv/bin/python" ]]; then
    PYTHON_BIN="${SCRIPT_DIR}/../.venv/bin/python"
fi

# Settings resolution and validation live in backup_env.sh, shared verbatim
# with restore.sh so the two scripts cannot drift apart on the safety gates.
source "${SCRIPT_DIR}/backup_env.sh"
load_app_safety_settings
S3_URI="${GOATFARM_BACKUP_S3_URI:-}"
GPG_RECIPIENT="${GOATFARM_BACKUP_GPG_RECIPIENT:-}"
GPG_SIGNER="${GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT:-}"
RECOVERY_INVENTORY_SOURCE="${GOATFARM_RECOVERY_INVENTORY_FILE:-}"
RECOVERY_INVENTORY_MAX_AGE_HOURS="${GOATFARM_RECOVERY_INVENTORY_MAX_AGE_HOURS:-26}"

WORK_DIR=""
FLOCK_PATH="${DEST_DIR}/.goatfarm-backup.flock"
LEGACY_LOCK_DIR="${DEST_DIR}/.goatfarm-backup.lock"
LEGACY_LOCK_HELD=0
LEGACY_OWNER_TOKEN="$$-${RANDOM}-${RANDOM}"
LEGACY_CLAIM_DIR=""
LEGACY_CLAIM_SNAPSHOT=""
LEGACY_PUBLISHED_SNAPSHOT=""
FINAL_ARCHIVE=""
FINAL_CHECKSUM=""
FINAL_RECOVERY_INVENTORY=""
PUBLISH_STARTED=0
LOCAL_PUBLISHED=0
REMOTE_ARCHIVE=""
REMOTE_CHECKSUM=""
REMOTE_RECOVERY_INVENTORY=""
REMOTE_ARCHIVE_UPLOADED=0
REMOTE_CHECKSUM_UPLOADED=0
REMOTE_RECOVERY_INVENTORY_UPLOADED=0
REMOTE_COMPLETE=0
# ops-04: the first reason this run cannot publish a complete whole-system set.
INVENTORY_PROBLEM=""
DATABASE_ONLY_PUBLISHED=0

cleanup() {
    local status=$?
    trap - EXIT

    # Exit status 4 means exactly one thing: a database-only set was published
    # (locally and, when configured, off-site). A child that happened to fail
    # with status 4 (aws, gpg, ...) must not read as that, so remap it.
    if (( status == 4 && DATABASE_ONLY_PUBLISHED == 0 )); then
        status=1
    fi
    if (( status != 0 && REMOTE_COMPLETE == 0 )); then
        # Best-effort removal must not be silent: a failed cleanup leaves an
        # orphaned remote object with no sidecar forever, so name the keys the
        # operator has to remove (or cover with an S3 lifecycle rule).  The
        # original failure status stays authoritative; cleanup failures only log.
        if (( REMOTE_RECOVERY_INVENTORY_UPLOADED == 1 )); then
            if ! aws s3 rm "${REMOTE_RECOVERY_INVENTORY}" >/dev/null 2>&1; then
                echo "WARNING: failed to remove partially published remote object ${REMOTE_RECOVERY_INVENTORY}; remove it manually" >&2
            fi
        fi
        if (( REMOTE_CHECKSUM_UPLOADED == 1 )); then
            if ! aws s3 rm "${REMOTE_CHECKSUM}" >/dev/null 2>&1; then
                echo "WARNING: failed to remove partially published remote object ${REMOTE_CHECKSUM}; remove it manually" >&2
            fi
        fi
        if (( REMOTE_ARCHIVE_UPLOADED == 1 )); then
            if ! aws s3 rm "${REMOTE_ARCHIVE}" >/dev/null 2>&1; then
                echo "WARNING: failed to remove partially published remote object ${REMOTE_ARCHIVE}; remove it manually" >&2
            fi
        fi
    fi
    if (( status != 0 && PUBLISH_STARTED == 1 && LOCAL_PUBLISHED == 0 )); then
        [[ -z "${FINAL_ARCHIVE}" ]] || rm -f -- "${FINAL_ARCHIVE}"
        [[ -z "${FINAL_CHECKSUM}" ]] || rm -f -- "${FINAL_CHECKSUM}"
        [[ -z "${FINAL_RECOVERY_INVENTORY}" ]] || rm -f -- "${FINAL_RECOVERY_INVENTORY}"
    fi
    if [[ -n "${WORK_DIR}" ]]; then
        case "${WORK_DIR}" in
            "${DEST_DIR}"/.goatfarm-backup.*) rm -rf -- "${WORK_DIR}" ;;
            *) echo "Refusing to clean unexpected work directory: ${WORK_DIR}" >&2 ;;
        esac
    fi
    if (( LEGACY_LOCK_HELD == 1 )); then
        legacy_release_dir="${DEST_DIR}/.goatfarm-backup.legacy-release.$$-${RANDOM}"
        if ! "${PYTHON_BIN}" "${SCRIPT_DIR}/backup_legacy_lock.py" \
            release-verified "${LEGACY_LOCK_DIR}" "${legacy_release_dir}" \
            "${LEGACY_PUBLISHED_SNAPSHOT}"; then
            echo "Refusing to clean a legacy lock not owned by this run" >&2
        fi
    fi
    if [[ -n "${LEGACY_CLAIM_DIR}" ]]; then
        if [[ -n "${LEGACY_CLAIM_SNAPSHOT}" ]]; then
            if ! "${PYTHON_BIN}" "${SCRIPT_DIR}/backup_legacy_lock.py" \
                delete-verified "${LEGACY_CLAIM_DIR}" "${LEGACY_CLAIM_SNAPSHOT}"; then
                echo "Refusing to clean a private legacy claim whose identity changed" >&2
            fi
        else
            echo "Preserving incomplete private legacy claim after initialization failure" >&2
        fi
    fi
    # A quarantined stale legacy lock is this run's private work product; a
    # death between its quarantine move and its inline deletion must not
    # litter the destination with lock-shaped directories forever.
    if [[ -n "${legacy_stale_dir:-}" && -n "${legacy_stale_snapshot:-}" ]] \
        && [[ -e "${legacy_stale_dir}" || -L "${legacy_stale_dir}" ]]; then
        if ! "${PYTHON_BIN}" "${SCRIPT_DIR}/backup_legacy_lock.py" \
            delete-verified "${legacy_stale_dir}" "${legacy_stale_snapshot}"; then
            echo "Refusing to clean a quarantined legacy lock whose identity changed" >&2
        fi
    fi
    exit "${status}"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ -z "${GOATFARM_DATABASE_URL:-}" ]]; then
    echo "GOATFARM_DATABASE_URL is required" >&2
    exit 2
fi
if [[ ! "${KEEP}" =~ ^[1-9][0-9]*$ ]]; then
    echo "GOATFARM_BACKUP_KEEP must be a positive integer" >&2
    exit 2
fi
validate_app_settings
if [[ "${ENVIRONMENT}" == "production" && "${DB_SSLMODE}" != "verify-full" ]]; then
    echo "Production backups require GOATFARM_DB_SSLMODE=verify-full" >&2
    exit 2
fi
if [[ -n "${S3_URI}" && ! "${S3_URI}" =~ ^s3://[^/]+(/.*)?$ ]]; then
    echo "GOATFARM_BACKUP_S3_URI must be an s3:// URI" >&2
    exit 2
fi
if [[ "${S3_URI}" == *$'\n'* || "${S3_URI}" == *$'\r'* ]]; then
    echo "GOATFARM_BACKUP_S3_URI contains a control character" >&2
    exit 2
fi
if [[ -n "${GPG_RECIPIENT}" && -z "${GPG_SIGNER}" \
    || -z "${GPG_RECIPIENT}" && -n "${GPG_SIGNER}" ]]; then
    echo "GPG backups require both recipient and signer fingerprint" >&2
    exit 2
fi
if [[ "${ENVIRONMENT}" == "production" || -n "${S3_URI}" ]]; then
    if [[ -z "${GPG_RECIPIENT}" || -z "${GPG_SIGNER}" ]]; then
        echo "Production and off-site backups require authenticated GPG encryption" >&2
        exit 2
    fi
    if [[ ! "${GPG_RECIPIENT}" =~ ^[0-9A-Fa-f]{40}([0-9A-Fa-f]{24})?$ ]]; then
        echo "Production and off-site GPG recipients must use a complete fingerprint" >&2
        exit 2
    fi
fi
if [[ -n "${GPG_SIGNER}" \
    && ! "${GPG_SIGNER}" =~ ^[0-9A-Fa-f]{40}([0-9A-Fa-f]{24})?$ ]]; then
    echo "GOATFARM_BACKUP_GPG_SIGNER_FINGERPRINT must be a 40- or 64-hex fingerprint" >&2
    exit 2
fi
if [[ "${GPG_RECIPIENT}" == *$'\n'* || "${GPG_RECIPIENT}" == *$'\r'* ]]; then
    echo "GOATFARM_BACKUP_GPG_RECIPIENT contains a control character" >&2
    exit 2
fi
if [[ ! "${RECOVERY_INVENTORY_MAX_AGE_HOURS}" =~ ^[1-9][0-9]*$ ]]; then
    echo "GOATFARM_RECOVERY_INVENTORY_MAX_AGE_HOURS must be a positive integer" >&2
    exit 2
fi
if [[ -n "${RECOVERY_INVENTORY_SOURCE}" && -z "${GPG_SIGNER}" ]]; then
    # Reachable only outside production: production requires the signer above.
    echo "Whole-system recovery inventories require a pinned GPG signing fingerprint" >&2
    exit 2
fi

# ops-04: a missing, stale or invalid recovery inventory never stops the
# database dump. Nothing used to refresh the inventory, so from the second
# night production exited here and made no database copy at all. A problem is
# now recorded (the first one wins) and the run still dumps, encrypts and
# signs the database, publishes it as a database-only set (-dbonly in the
# name, no .recovery.json) locally and off-site, and exits 4 naming the
# problem, so the unit alert fires while a fresh database copy exists.
record_inventory_problem() {
    local problem="$1"
    problem="${problem//$'\r'/}"
    problem="${problem//$'\n'/; }"
    if [[ -z "${INVENTORY_PROBLEM}" ]]; then
        INVENTORY_PROBLEM="${problem}"
    fi
    echo "Recovery inventory problem (the database is still backed up, as a database-only set): ${problem}" >&2
}
if [[ "${ENVIRONMENT}" == "production" && -z "${RECOVERY_INVENTORY_SOURCE}" ]]; then
    record_inventory_problem "GOATFARM_RECOVERY_INVENTORY_FILE is not set"
fi

# Keep the application URL out of every child process environment.  The helper
# reads it over stdin, removes the password from the libpq URL, and creates a
# mode-0600 PGPASSFILE inside this run's private work directory.
RAW_DB_URL="${GOATFARM_DATABASE_URL}"
unset GOATFARM_DATABASE_URL GOATFARM_MIGRATION_DATABASE_URL
unset PGPASSWORD PGSERVICE PGSERVICEFILE PGSSLROOTCERT

install -d -m 0700 "${DEST_DIR}"
# FD 9 remains open in this shell and every database/encryption child. ``<>``
# is deliberately non-truncating read/write rather than append-only: if the
# named path is raced from a regular file to a FIFO after the check, opening a
# FIFO read/write returns immediately and backup_flock.py rejects its type.
# A write-only ``>>`` open would block forever waiting for a FIFO reader before
# the helper ever had a chance to validate it. flock
# ownership therefore survives the tiny helper's exit and is released by the
# kernel only after the complete producer process tree exits, including after
# a kill or host crash. Never unlink or rename this persistent inode.
if [[ -L "${FLOCK_PATH}" || -e "${FLOCK_PATH}" && ! -f "${FLOCK_PATH}" ]]; then
    echo "Backup lock path is not a regular file: ${FLOCK_PATH}" >&2
    exit 2
fi
if ! exec 9<> "${FLOCK_PATH}"; then
    echo "Cannot open backup lock: ${FLOCK_PATH}" >&2
    exit 2
fi
if "${PYTHON_BIN}" "${SCRIPT_DIR}/backup_flock.py" 9 "${FLOCK_PATH}"; then
    :
else
    lock_status=$?
    if (( lock_status == 3 )); then
        echo "Backup already running (lock held: ${FLOCK_PATH})" >&2
        exit 3
    fi
    exit "${lock_status}"
fi

# One-release compatibility with the old mkdir lock. Inspect it only after the
# kernel lock is held, then atomically publish and hold a complete compatible
# claim for this run too. A dead old-format PID is not safe to steal: its shell
# may have died while a pg_dump child (which never inherited our new flock) is
# still running. Only a complete new-format claim proves all descendants were
# flock participants and can be reclaimed once FD 9 has been acquired.
legacy_stale_dir=""
legacy_stale_snapshot=""
legacy_lock_present=0
if [[ -e "${LEGACY_LOCK_DIR}" || -L "${LEGACY_LOCK_DIR}" ]]; then
    legacy_lock_present=1
    if legacy_snapshot_output="$(
        "${PYTHON_BIN}" "${SCRIPT_DIR}/backup_legacy_lock.py" \
            snapshot "${LEGACY_LOCK_DIR}"
    )"; then
        :
    elif [[ ! -e "${LEGACY_LOCK_DIR}" && ! -L "${LEGACY_LOCK_DIR}" ]]; then
        # A still-deployed old-version producer finished and removed its lock
        # between the existence test above and the snapshot. Nothing remains
        # to reclaim; do not tell the operator to delete a lock that no
        # longer exists.
        echo "Legacy backup lock was released while being inspected; continuing" >&2
        legacy_lock_present=0
    else
        echo "Legacy backup lock is malformed or has untrusted identity: ${LEGACY_LOCK_DIR}" >&2
        echo "Verify its PID and all old backup children are stopped, then remove it manually" >&2
        exit 3
    fi
fi
if (( legacy_lock_present == 1 )); then
    IFS=' ' read -r legacy_pid legacy_format legacy_snapshot legacy_extra \
        <<< "${legacy_snapshot_output}"
    unset legacy_snapshot_output
    if [[ ! "${legacy_pid}" =~ ^[1-9][0-9]*$ \
        || -z "${legacy_format}" || -z "${legacy_snapshot}" \
        || -n "${legacy_extra}" ]]; then
        echo "Legacy lock identity helper returned invalid metadata" >&2
        exit 3
    fi
    if [[ "${legacy_format}" == "new" ]]; then
        # A complete new-format claim was published by a flock participant,
        # and FD 9 is held here: the kernel guarantees the entire producer
        # tree that created it has exited. Its recorded PID may since have
        # been recycled by an unrelated live process (near-certain after a
        # reboot), so PID liveness must NOT be consulted — treating a
        # recycled PID as a live producer wedged every subsequent backup
        # behind a lock nothing owned until an operator deleted it by hand.
        echo "Reclaiming complete new-format legacy backup lock for exited PID ${legacy_pid}" >&2
    else
        if legacy_pid_status="$(
            "${PYTHON_BIN}" "${SCRIPT_DIR}/backup_legacy_lock.py" \
                pid-status "${legacy_pid}"
        )"; then
            :
        else
            echo "Cannot safely determine legacy backup lock liveness" >&2
            exit 3
        fi
        if [[ "${legacy_pid_status}" == "live" ]]; then
            echo "Backup already running (live legacy lock: ${LEGACY_LOCK_DIR})" >&2
            exit 3
        fi
        if [[ "${legacy_pid_status}" != "dead" ]]; then
            echo "Legacy lock liveness helper returned invalid metadata" >&2
            exit 3
        fi
        # A dead old-format PID is not safe to steal: its shell may have died
        # while a pg_dump child (which never held our flock) is still running.
        echo "Dead old-format legacy backup lock requires manual verification: ${LEGACY_LOCK_DIR}" >&2
        echo "Verify PID ${legacy_pid} and all old backup children are stopped, then remove it manually" >&2
        exit 3
    fi
    legacy_stale_dir="${DEST_DIR}/.goatfarm-backup.legacy-stale.$$-${RANDOM}"
    if [[ -e "${legacy_stale_dir}" || -L "${legacy_stale_dir}" ]]; then
        echo "Cannot reserve a private stale-lock path: ${legacy_stale_dir}" >&2
        exit 3
    fi
    if ! "${PYTHON_BIN}" "${SCRIPT_DIR}/backup_legacy_lock.py" \
        move-verified "${LEGACY_LOCK_DIR}" "${legacy_stale_dir}" \
        "${legacy_snapshot}"; then
        echo "Legacy backup lock identity changed during verified quarantine" >&2
        exit 3
    fi
    legacy_stale_snapshot="${legacy_snapshot}"
fi

# Prepare every claim file privately on the destination filesystem before the
# canonical name becomes visible. The exclusive rename is the cross-version
# atomic claim: old mkdir either wins and this run fails, or sees our already
# complete directory and fails. A kill or I/O failure during preparation can
# leave only a non-canonical private directory, never a permanent partial lock.
LEGACY_CLAIM_DIR="$(mktemp -d "${DEST_DIR}/.goatfarm-backup.legacy-claim.XXXXXX")"
chmod 0700 "${LEGACY_CLAIM_DIR}"
printf '%s\n' "$$" > "${LEGACY_CLAIM_DIR}/pid"
printf '%s\n' "${LEGACY_OWNER_TOKEN}" > "${LEGACY_CLAIM_DIR}/.flock-owner"
chmod 0600 "${LEGACY_CLAIM_DIR}/pid" "${LEGACY_CLAIM_DIR}/.flock-owner"
if claim_snapshot_output="$(
    "${PYTHON_BIN}" "${SCRIPT_DIR}/backup_legacy_lock.py" \
        snapshot "${LEGACY_CLAIM_DIR}"
)"; then
    :
else
    echo "Cannot verify prepared legacy backup claim" >&2
    exit 3
fi
IFS=' ' read -r claim_pid claim_format LEGACY_CLAIM_SNAPSHOT claim_extra \
    <<< "${claim_snapshot_output}"
unset claim_snapshot_output
if [[ "${claim_pid}" != "$$" || "${claim_format}" != "new" \
    || -z "${LEGACY_CLAIM_SNAPSHOT}" || -n "${claim_extra}" ]]; then
    echo "Prepared legacy claim helper returned invalid metadata" >&2
    exit 3
fi
LEGACY_PUBLISHED_SNAPSHOT="${LEGACY_CLAIM_SNAPSHOT}"
if ! "${PYTHON_BIN}" "${SCRIPT_DIR}/backup_legacy_lock.py" \
    move-verified "${LEGACY_CLAIM_DIR}" "${LEGACY_LOCK_DIR}" \
    "${LEGACY_CLAIM_SNAPSHOT}"; then
    if [[ -n "${legacy_stale_dir}" ]]; then
        # Losing the claim race stays the authoritative exit; a failed
        # quarantine cleanup must still name the leftover so an operator
        # can remove it (it is never silently swallowed).
        if ! "${PYTHON_BIN}" "${SCRIPT_DIR}/backup_legacy_lock.py" \
            delete-verified "${legacy_stale_dir}" "${legacy_stale_snapshot}"; then
            echo "WARNING: failed to clean stale legacy lock ${legacy_stale_dir}; remove it manually" >&2
        fi
    fi
    echo "Backup already running (legacy lock claim was won concurrently)" >&2
    exit 3
fi
LEGACY_LOCK_HELD=1
LEGACY_CLAIM_DIR=""
if [[ -n "${legacy_stale_dir}" ]]; then
    if ! "${PYTHON_BIN}" "${SCRIPT_DIR}/backup_legacy_lock.py" \
        delete-verified "${legacy_stale_dir}" "${legacy_stale_snapshot}"; then
        echo "Refusing to delete a quarantined legacy lock whose identity changed" >&2
        exit 3
    fi
    legacy_stale_dir=""
    legacy_stale_snapshot=""
fi

WORK_DIR="$(mktemp -d "${DEST_DIR}/.goatfarm-backup.XXXXXXXXXXXX")"
chmod 0700 "${WORK_DIR}"
WORK_NAME="${WORK_DIR##*/}"
RUN_SUFFIX="${WORK_NAME#.goatfarm-backup.}"
if [[ ! "${RUN_SUFFIX}" =~ ^[A-Za-z0-9]{12,}$ ]]; then
    echo "mktemp returned an unsafe backup run suffix" >&2
    exit 1
fi
PGPASSFILE="${WORK_DIR}/pgpass"
DB_METADATA="$(printf '%s' "${RAW_DB_URL}" | "${PYTHON_BIN}" "${SCRIPT_DIR}/libpq_url.py" "${PGPASSFILE}")"
unset RAW_DB_URL
PG_URL="${DB_METADATA%%$'\n'*}"
DB_NAME="${DB_METADATA#*$'\n'}"
if [[ -z "${PG_URL}" || -z "${DB_NAME}" || "${DB_NAME}" == *$'\n'* ]]; then
    echo "Database URL helper returned invalid metadata" >&2
    exit 2
fi
unset DB_METADATA DB_NAME
export PGPASSFILE PGSSLMODE="${DB_SSLMODE}"
if [[ -n "${DB_SSLROOTCERT_PATH:-}" ]]; then
    export PGSSLROOTCERT="${DB_SSLROOTCERT_PATH}"
fi

TIMESTAMP="$(date -u +%Y-%m-%dT%H-%M-%SZ)"
if [[ ! "${TIMESTAMP}" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}-[0-9]{2}-[0-9]{2}Z$ ]]; then
    echo "date returned an unsafe backup timestamp" >&2
    exit 1
fi
# A local flock serializes producers sharing one DEST_DIR, but independent
# hosts/volumes can legitimately publish to the same S3 prefix.  Timestamp
# only (second precision) let those independent runs choose one remote object
# key, so a list-then-upload race could overwrite either archive or checksum.
# ``mktemp`` already gave this run a private, unpredictable suffix; retain it
# in the published name so every producer has a distinct archive/sidecar pair.
ARCHIVE_EXTENSION=".dump"
if [[ -n "${GPG_RECIPIENT}" ]]; then
    ARCHIVE_EXTENSION=".dump.gpg"
fi
# The final name is chosen after binding: a complete set, or (ops-04) a
# database-only set when this run has no valid whole-system inventory.
COMPLETE_NAME="goatfarm-${TIMESTAMP}-${RUN_SUFFIX}${ARCHIVE_EXTENSION}"
DATABASE_ONLY_NAME="goatfarm-${TIMESTAMP}-${RUN_SUFFIX}-dbonly${ARCHIVE_EXTENSION}"
for candidate_name in "${COMPLETE_NAME}" "${DATABASE_ONLY_NAME}"; do
    if [[ -e "${DEST_DIR}/${candidate_name}" || -e "${DEST_DIR}/${candidate_name}.sha256" \
        || -e "${DEST_DIR}/${candidate_name}.recovery.json" ]]; then
        echo "Refusing to overwrite existing backup artifact: ${candidate_name}" >&2
        exit 2
    fi
done

# Validate a private, descriptor-pinned snapshot of the inventory and bind
# exactly that snapshot after the dump: a file replaced mid-run can never
# swap in an inventory this run did not check.
RECOVERY_INVENTORY_WORK=""
SCREENING_OBJECTS_MODE=""
if [[ -z "${INVENTORY_PROBLEM}" && -n "${RECOVERY_INVENTORY_SOURCE}" ]]; then
    INVENTORY_ERRORS="${WORK_DIR}/inventory.err"
    if [[ ! -e "${RECOVERY_INVENTORY_SOURCE}" && ! -L "${RECOVERY_INVENTORY_SOURCE}" ]]; then
        record_inventory_problem "no recovery inventory at ${RECOVERY_INVENTORY_SOURCE}: the capture before this run failed or did not run (its error is in this unit's journal)"
    elif [[ ! -f "${RECOVERY_INVENTORY_SOURCE}" || -L "${RECOVERY_INVENTORY_SOURCE}" ]]; then
        record_inventory_problem "GOATFARM_RECOVERY_INVENTORY_FILE does not name a regular, non-symlink file: ${RECOVERY_INVENTORY_SOURCE}"
    elif ! "${PYTHON_BIN}" "${SCRIPT_DIR}/pinned_copy.py" \
        "${RECOVERY_INVENTORY_SOURCE}" "${WORK_DIR}/recovery-unbound.json" \
        2> "${INVENTORY_ERRORS}"; then
        record_inventory_problem "cannot read ${RECOVERY_INVENTORY_SOURCE}: $(< "${INVENTORY_ERRORS}")"
    elif ! SCREENING_OBJECTS_MODE="$(
        "${PYTHON_BIN}" "${SCRIPT_DIR}/recovery_inventory.py" validate \
            --inventory "${WORK_DIR}/recovery-unbound.json" \
            --max-age-hours "${RECOVERY_INVENTORY_MAX_AGE_HOURS}" \
            --binding unbound --print-screening-mode 2> "${INVENTORY_ERRORS}"
    )"; then
        record_inventory_problem "${RECOVERY_INVENTORY_SOURCE}: $(< "${INVENTORY_ERRORS}")"
    elif [[ "${SCREENING_OBJECTS_MODE}" != "configured" \
        && "${SCREENING_OBJECTS_MODE}" != "not_configured" ]]; then
        record_inventory_problem "the inventory validator reported an unknown screening mode"
    else
        RECOVERY_INVENTORY_WORK="${WORK_DIR}/recovery-unbound.json"
    fi
fi

# A not-configured inventory says the farm keeps no screening photos. It may
# never describe a database that holds some (their objects would be missing
# from the recovery point), so check the database before the dump and again
# after it, while the passfile still exists.
check_no_screening_images() {
    local answer="" status=0
    answer="$(
        psql --no-psqlrc --no-password --set=ON_ERROR_STOP=1 \
            --tuples-only --no-align --dbname="${PG_URL}" \
            --command "SELECT EXISTS (SELECT 1 FROM public.screening_images)" \
            2> "${WORK_DIR}/screening-check.err"
    )" || status=$?
    if (( status != 0 )); then
        record_inventory_problem "the inventory says photo screening is not configured, and the screening_images check failed: $(< "${WORK_DIR}/screening-check.err")"
        return 0
    fi
    answer="${answer//[[:space:]]/}"
    if [[ "${answer}" == "t" ]]; then
        record_inventory_problem "the inventory says photo screening is not configured, but the database holds screening photos (screening_images has rows): configure the screening bucket in the capture config"
    elif [[ "${answer}" != "f" ]]; then
        record_inventory_problem "the screening_images check returned an unexpected answer"
    fi
}
if [[ -z "${INVENTORY_PROBLEM}" && "${SCREENING_OBJECTS_MODE}" == "not_configured" ]]; then
    check_no_screening_images
fi

DATABASE_RECOVERED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
PLAIN_TMP="${WORK_DIR}/backup.dump"
echo "[$(date -Iseconds)] creating validated backup goatfarm-${TIMESTAMP}-${RUN_SUFFIX}"
pg_dump --format=custom --no-owner --no-password \
    --dbname="${PG_URL}" --file="${PLAIN_TMP}"
if [[ -z "${INVENTORY_PROBLEM}" && "${SCREENING_OBJECTS_MODE}" == "not_configured" ]]; then
    check_no_screening_images
fi
rm -f -- "${PGPASSFILE}"
unset PGPASSFILE
if [[ ! -s "${PLAIN_TMP}" ]]; then
    echo "pg_dump produced an empty archive" >&2
    exit 1
fi
chmod 0600 "${PLAIN_TMP}"

# A successful pg_dump exit is insufficient: reject truncated or malformed
# custom archives before encryption or publication.
pg_restore --list "${PLAIN_TMP}" >/dev/null

ARTIFACT_TMP="${PLAIN_TMP}"
if [[ -n "${GPG_RECIPIENT}" ]]; then
    ARTIFACT_TMP="${WORK_DIR}/backup.dump.gpg"
    gpg --batch --yes --local-user "${GPG_SIGNER}" \
        --recipient "${GPG_RECIPIENT}" --sign --encrypt \
        --output "${ARTIFACT_TMP}" "${PLAIN_TMP}"
    if [[ ! -s "${ARTIFACT_TMP}" ]]; then
        echo "GPG produced an empty backup" >&2
        exit 1
    fi
    chmod 0600 "${ARTIFACT_TMP}"
    rm -f -- "${PLAIN_TMP}"
fi

if command -v sha256sum >/dev/null 2>&1; then
    checksum_output="$(sha256sum "${ARTIFACT_TMP}")"
else
    checksum_output="$(shasum -a 256 "${ARTIFACT_TMP}")"
fi
checksum="${checksum_output%%[[:space:]]*}"
unset checksum_output
if [[ ! "${checksum}" =~ ^[0-9A-Fa-f]{64}$ ]]; then
    echo "Checksum utility returned an invalid SHA-256 digest" >&2
    exit 1
fi
checksum="$(printf '%s' "${checksum}" | tr 'A-F' 'a-f')"

RECOVERY_INVENTORY_TMP=""
if [[ -z "${INVENTORY_PROBLEM}" && -n "${RECOVERY_INVENTORY_WORK}" ]]; then
    bind_arguments=(
        --inventory "${RECOVERY_INVENTORY_WORK}"
        --output "${WORK_DIR}/backup.recovery.json"
        --archive-name "${COMPLETE_NAME}"
        --archive-sha256 "${checksum}"
        --database-recovered-at "${DATABASE_RECOVERED_AT}"
        --signer "${GPG_SIGNER}"
        --max-age-hours "${RECOVERY_INVENTORY_MAX_AGE_HOURS}"
    )
    if [[ "${SCREENING_OBJECTS_MODE}" == "not_configured" ]]; then
        # Both checks above found no screening photos in this database.
        bind_arguments+=(--confirm-no-screening-images)
    fi
    if "${PYTHON_BIN}" "${SCRIPT_DIR}/recovery_inventory.py" bind "${bind_arguments[@]}" \
        2> "${WORK_DIR}/inventory.err"; then
        RECOVERY_INVENTORY_TMP="${WORK_DIR}/backup.recovery.json"
    else
        # The dump already exists: publish it as database-only, never drop it.
        rm -f -- "${WORK_DIR}/backup.recovery.json"
        record_inventory_problem "binding the recovery inventory failed: $(< "${WORK_DIR}/inventory.err")"
    fi
fi

BASE_NAME="${COMPLETE_NAME}"
if [[ -n "${INVENTORY_PROBLEM}" ]]; then
    BASE_NAME="${DATABASE_ONLY_NAME}"
fi
FINAL_ARCHIVE="${DEST_DIR}/${BASE_NAME}"
FINAL_CHECKSUM="${FINAL_ARCHIVE}.sha256"
FINAL_RECOVERY_INVENTORY=""
if [[ -n "${RECOVERY_INVENTORY_TMP}" ]]; then
    FINAL_RECOVERY_INVENTORY="${FINAL_ARCHIVE}.recovery.json"
fi
CHECKSUM_TMP="${WORK_DIR}/backup.sha256"
printf '%s  %s\n' "${checksum}" "${BASE_NAME}" > "${CHECKSUM_TMP}"
chmod 0600 "${CHECKSUM_TMP}"

# Publish the sidecar first.  Until the archive rename, restore sees no
# candidate; if the second rename fails the EXIT trap removes the sidecar.
PUBLISH_STARTED=1
mv "${CHECKSUM_TMP}" "${FINAL_CHECKSUM}"
if [[ -n "${RECOVERY_INVENTORY_TMP}" ]]; then
    mv "${RECOVERY_INVENTORY_TMP}" "${FINAL_RECOVERY_INVENTORY}"
fi
mv "${ARTIFACT_TMP}" "${FINAL_ARCHIVE}"
LOCAL_PUBLISHED=1

if [[ -n "${S3_URI}" ]]; then
    REMOTE_ARCHIVE="${S3_URI%/}/${BASE_NAME}"
    REMOTE_CHECKSUM="${REMOTE_ARCHIVE}.sha256"
    REMOTE_RECOVERY_INVENTORY="${REMOTE_ARCHIVE}.recovery.json"
    s3_location="${S3_URI#s3://}"
    s3_bucket="${s3_location%%/*}"
    if [[ "${s3_location}" == */* ]]; then
        s3_prefix="${s3_location#*/}"
        s3_prefix="${s3_prefix%/}"
    else
        s3_prefix=""
    fi
    remote_key="${BASE_NAME}"
    if [[ -n "${s3_prefix}" ]]; then
        remote_key="${s3_prefix}/${BASE_NAME}"
    fi
    # Never overwrite (or later clean up) an object from another producer.
    # Listing the exact archive-key prefix also catches a pre-existing
    # sidecar. An AWS/auth/network failure exits under `set -e`, fail closed.
    remote_collision="$(
        aws s3api list-objects-v2 --bucket "${s3_bucket}" --prefix "${remote_key}" \
            --max-keys 1 --query 'Contents[].Key' --output text
    )"
    if [[ -n "${remote_collision}" && "${remote_collision}" != "None" ]]; then
        echo "Refusing to overwrite existing remote backup key: ${remote_key}" >&2
        exit 2
    fi
    echo "[$(date -Iseconds)] uploading authenticated backup to ${S3_URI%/}/"
    # Publish the archive last, matching the local rename protocol. A remote
    # lister must never observe a candidate archive before every sidecar needed
    # to authenticate and recover it is durable.
    aws s3 cp --sse AES256 "${FINAL_CHECKSUM}" "${REMOTE_CHECKSUM}"
    REMOTE_CHECKSUM_UPLOADED=1
    if [[ -n "${FINAL_RECOVERY_INVENTORY}" ]]; then
        aws s3 cp --sse AES256 \
            "${FINAL_RECOVERY_INVENTORY}" "${REMOTE_RECOVERY_INVENTORY}"
        REMOTE_RECOVERY_INVENTORY_UPLOADED=1
    fi
    aws s3 cp --sse AES256 "${FINAL_ARCHIVE}" "${REMOTE_ARCHIVE}"
    REMOTE_ARCHIVE_UPLOADED=1
    REMOTE_COMPLETE=1
fi

echo "[$(date -Iseconds)] pruning to newest ${KEEP} dumps"
shopt -s nullglob
backup_files=("${DEST_DIR}"/goatfarm-*.dump "${DEST_DIR}"/goatfarm-*.dump.gpg)
if (( ${#backup_files[@]} > KEEP )); then
    # Generated timestamps are lexically sortable.  Sort the quoted array in
    # Bash so even a hostile newline-bearing filename can never become a
    # second deletion target through line-oriented `ls` parsing.
    for ((i = 0; i < ${#backup_files[@]}; i++)); do
        for ((j = i + 1; j < ${#backup_files[@]}; j++)); do
            if [[ "${backup_files[j]}" > "${backup_files[i]}" ]]; then
                swap="${backup_files[i]}"
                backup_files[i]="${backup_files[j]}"
                backup_files[j]="${swap}"
            fi
        done
    done
    # ops-04: database-only sets count towards KEEP, but a run of them must
    # never prune away the newest complete whole-system set (an archive with
    # its .recovery.json); the next complete set replaces it as usual.
    newest_complete=""
    for ((i = 0; i < ${#backup_files[@]}; i++)); do
        case "${backup_files[i]}" in
            *-dbonly.dump | *-dbonly.dump.gpg) continue ;;
        esac
        if [[ -f "${backup_files[i]}.recovery.json" && ! -L "${backup_files[i]}.recovery.json" ]]; then
            newest_complete="${backup_files[i]}"
            break
        fi
    done
    for ((i = KEEP; i < ${#backup_files[@]}; i++)); do
        if [[ "${backup_files[i]}" == "${newest_complete}" ]]; then
            continue
        fi
        rm -f -- "${backup_files[i]}" "${backup_files[i]}.sha256" \
            "${backup_files[i]}.recovery.json"
    done
fi

if [[ -n "${INVENTORY_PROBLEM}" ]]; then
    echo "[$(date -Iseconds)] database-only backup published: ${FINAL_ARCHIVE}"
    echo "DATABASE-ONLY BACKUP: ${BASE_NAME} holds the database alone, with no whole-system recovery inventory: ${INVENTORY_PROBLEM}" >&2
    echo "Fix the recovery inventory (docs/backup-recovery.md, 'Database-only backups'); the next run then publishes a complete set" >&2
    DATABASE_ONLY_PUBLISHED=1
    exit 4
fi
echo "[$(date -Iseconds)] backup complete: ${FINAL_ARCHIVE}"
