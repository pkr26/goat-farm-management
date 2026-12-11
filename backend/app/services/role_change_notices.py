"""The farm owner's notices about a role a preset data migration changed (ui-bug-01).

Data migration b5d7f9a1c3e6 took Plan (simulation.view) and Money
(finance.view) off every unedited Farm Manager role and recorded each change
in role_preset_changes, opening a notice for the farm owner. The Team page
shows the notice until the owner answers it:

- Keep as is (POST /api/team/role-changes/{notice_id}/dismiss): ``keep``;
- Give back, an ordinary PUT /api/team/roles/{role_id} that re-adds the
  removed codes, or any other save of the role by the owner:
  ``settle_after_owner_role_update``.

Everything here reads the record and the role, never the security_events
ledger: a notice is open while its status is open, its role is live and the
role lacks at least one removed code (``is_open``). Only the farm owner
answers it, through ``_settle``, the single writer of the settled status
(the trigger trg_role_preset_changes_settle_once enforces open -> settled,
once). A delegated team admin's save never settles it. Keep also raises the
role's revision, so every role form or Give back built before it is refused
as stale. Nothing here commits; the caller does.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import security_event
from ..models import Farm, Role, RolePresetChange, User
from ..models.core import ROLE_CHANGE_NOTICE_KINDS
from ..permissions import PERMISSION_GROUPS, normalise_manager_description
from ..schemas.common import MAX_INT32_ID
from ..utils import utcnow

NOTICE_OPEN = "open"
KEPT = "kept"
GIVEN_BACK = "given_back"
OWNER_EDITED = "owner_edited"
SETTLED_EVENT = "team.role.change_notice_settled"
# The data revision whose notices the owner answers.
MIGRATION = "b5d7f9a1c3e6"

_CATALOG_ORDER: tuple[str, ...] = tuple(
    code for _group, codes in PERMISSION_GROUPS for code in codes
)


@dataclass(frozen=True)
class OpenNotice:
    notice_id: int
    role_id: int
    kind: str
    removed_permissions: tuple[str, ...]
    missing_permissions: tuple[str, ...]
    give_back_description: str | None


class KeepOutcome(Enum):
    NOT_FOUND = "not_found"
    ALREADY_KEPT = "already_kept"
    SETTLED_OTHERWISE = "settled_otherwise"
    KEPT = "kept"


def _catalog(codes: Iterable[str]) -> tuple[str, ...]:
    """Catalog codes among ``codes``, in PERMISSION_GROUPS order."""
    wanted = set(codes)
    return tuple(code for code in _CATALOG_ORDER if code in wanted)


def removed_codes(change: RolePresetChange) -> tuple[str, ...]:
    """What the migration took away, catalog codes only, in catalog order."""
    raw = change.removed_permissions
    return _catalog(code for code in raw if isinstance(code, str)) if isinstance(raw, list) else ()


def missing_codes(change: RolePresetChange, role: Role) -> tuple[str, ...]:
    """The removed codes the role still lacks."""
    held = role.permission_set()
    return tuple(code for code in removed_codes(change) if code not in held)


def is_open(change: RolePresetChange, role: Role) -> bool:
    """The one open rule: open status, live role, and something left to give back."""
    return (
        change.notice_status == NOTICE_OPEN
        and change.notice_kind in ROLE_CHANGE_NOTICE_KINDS
        and role.id == change.role_id
        and role.farm_id == change.farm_id
        and role.deleted_at is None
        and bool(missing_codes(change, role))
    )


def give_back_description(role: Role, change: RolePresetChange) -> str | None:
    """The text a Give back saves: true of the role once the removed codes are back.

    One of the app's own Farm Manager texts becomes the composed text of the
    restored set; the owner's own words, and no text, stay as they are.
    """
    restored = _catalog(role.permission_set() | set(removed_codes(change)))
    return normalise_manager_description(role.description, restored)


async def open_notices(db: AsyncSession, farm_id: int, roles: Sequence[Role]) -> list[OpenNotice]:
    """The farm's open notices on the given live roles, by role id.

    One SELECT on role_preset_changes for this farm; a missing table is a
    deploy-order error and is never swallowed.
    """
    live = {role.id: role for role in roles if role.deleted_at is None}
    changes = (
        (
            await db.execute(
                select(RolePresetChange)
                .where(
                    RolePresetChange.farm_id == farm_id,
                    RolePresetChange.notice_status == NOTICE_OPEN,
                    RolePresetChange.notice_kind.in_(ROLE_CHANGE_NOTICE_KINDS),
                )
                .order_by(RolePresetChange.role_id, RolePresetChange.id)
            )
        )
        .scalars()
        .all()
    )
    notices: list[OpenNotice] = []
    for change in changes:
        role = live.get(change.role_id)
        kind = change.notice_kind
        if role is None or kind is None or not is_open(change, role):
            continue
        notices.append(
            OpenNotice(
                notice_id=change.id,
                role_id=role.id,
                kind=kind,
                removed_permissions=removed_codes(change),
                missing_permissions=missing_codes(change, role),
                give_back_description=give_back_description(role, change),
            )
        )
    return notices


async def _settle(
    db: AsyncSession,
    *,
    farm: Farm,
    user: User,
    change: RolePresetChange,
    role: Role,
    outcome: str,
) -> bool:
    """Settle one open notice with the farm owner's answer; the single writer.

    The UPDATE is conditional on the notice still being open, so a second
    answer settles nothing. One team.role.change_notice_settled event per
    settled notice, naming the role's revision after the request.
    """
    if user.id != farm.owner_id:
        raise RuntimeError("only the farm owner answers a role-change notice")
    settled = (
        await db.execute(
            update(RolePresetChange)
            .where(
                RolePresetChange.id == change.id,
                RolePresetChange.farm_id == farm.id,
                RolePresetChange.notice_status == NOTICE_OPEN,
            )
            .values(notice_status=outcome, settled_at=utcnow())
            .returning(RolePresetChange.id)
            .execution_options(synchronize_session=False)
        )
    ).scalar_one_or_none()
    if settled is None:
        return False
    security_event(
        SETTLED_EVENT,
        "farm owner answered a role-change notice",
        session=db,
        farm_id=farm.id,
        actor_id=user.id,
        role_id=role.id,
        notice_id=change.id,
        kind=change.notice_kind,
        outcome=outcome,
        migration=change.migration,
        revision=role.revision,
    )
    return True


async def settle_after_owner_role_update(
    db: AsyncSession, *, farm: Farm, user: User, role: Role
) -> None:
    """The owner saved the role (Give back or any other edit): answer its open notices.

    given_back when the saved role holds every removed code, owner_edited
    otherwise. The caller holds the role row locked FOR UPDATE; the records
    are locked after it, in the same order as ``keep``.
    """
    if user.id != farm.owner_id:
        return
    changes = (
        (
            await db.execute(
                select(RolePresetChange)
                .where(
                    RolePresetChange.farm_id == farm.id,
                    RolePresetChange.role_id == role.id,
                    RolePresetChange.notice_status == NOTICE_OPEN,
                )
                .order_by(RolePresetChange.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    held = role.permission_set()
    for change in changes:
        outcome = GIVEN_BACK if set(removed_codes(change)) <= held else OWNER_EDITED
        await _settle(db, farm=farm, user=user, change=change, role=role, outcome=outcome)


async def keep(db: AsyncSession, *, farm: Farm, user: User, notice_id: int) -> KeepOutcome:
    """The owner's Keep as is: settle the notice as kept and make older role forms stale."""
    if not 1 <= notice_id <= MAX_INT32_ID:
        return KeepOutcome.NOT_FOUND
    found = (
        await db.execute(
            select(RolePresetChange).where(
                RolePresetChange.id == notice_id,
                RolePresetChange.farm_id == farm.id,
                RolePresetChange.notice_kind.is_not(None),
            )
        )
    ).scalar_one_or_none()
    if found is None:
        return KeepOutcome.NOT_FOUND
    # The role first, then the record: update_role takes them in this order.
    role = (
        await db.execute(
            select(Role)
            .where(
                Role.id == found.role_id,
                Role.farm_id == farm.id,
                Role.deleted_at.is_(None),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if role is None:
        return KeepOutcome.NOT_FOUND
    change = (
        await db.execute(
            select(RolePresetChange)
            .where(RolePresetChange.id == notice_id, RolePresetChange.farm_id == farm.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if change.notice_status == KEPT:
        return KeepOutcome.ALREADY_KEPT
    if change.notice_status != NOTICE_OPEN or not missing_codes(change, role):
        return KeepOutcome.SETTLED_OTHERWISE
    # Keep is a change to the role for editing purposes: a role form or a
    # Give back built before it gets the stale-state refusal.
    role.revision += 1
    await _settle(db, farm=farm, user=user, change=change, role=role, outcome=KEPT)
    return KeepOutcome.KEPT
