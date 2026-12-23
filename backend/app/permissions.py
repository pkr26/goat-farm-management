"""Permission catalog and role presets for the RBAC system.

Permissions are code-defined strings ("module.action"). A Role bundles any set
of them; the farm owner implicitly holds ALL_PERMISSIONS. Role presets are
seeded per farm (see seed.seed_default_roles) and can be edited or extended
with custom roles by the owner.

Keep this module free of SQLAlchemy imports so routers, services and tests can
use it anywhere.
"""

from collections.abc import Iterable
from typing import TypedDict

# (code, label) — ordered for the role editor's permission matrix, grouped by
# module in PERMISSION_GROUPS below.
PERMISSIONS: list[tuple[str, str]] = [
    ("dashboard.view", "View dashboard"),
    ("animals.view", "View animals"),
    ("animals.create", "Add animals"),
    ("animals.move", "Move animals between buckets"),
    ("animals.weight", "Record weights"),
    ("animals.status", "Mark sold / dead / culled"),
    ("buckets.view", "View bucket board"),
    ("breeding.view", "View breeding records"),
    ("breeding.manage", "Add breedings / record ultrasounds"),
    ("kidding.view", "View kidding records"),
    ("kidding.manage", "Record kiddings"),
    ("health.view", "View health events & vaccine schedule"),
    ("health.manage", "Record health events"),
    ("purchases.view", "View purchase batches & quarantine"),
    ("purchases.manage", "Create purchase batches"),
    ("feeding.view", "View feeding plan, recipes, inventory"),
    ("feeding.manage", "Record dispensing, mix batches, receive stock"),
    # Split off feeding.manage (ui-bug-03, UI-019): a pen's fixed daily ration
    # changes what every adult in it is fed, so it is the manager's decision,
    # not a crew right. Putting a price on received stock books an expense and
    # needs finance.manage (api/feeding.py add_stock, UI-063). It also sets or
    # clears each ingredient's feed-stock alert level (feeding-05, PATCH
    # /api/feeding/inventory/{item_id}), which drives the Farm Manager's Buy
    # feed duty and the feed-reorder SMS. Together with feeding.manage ("Record
    # dispensing", which the void route itself requires) it lets its holder
    # cancel or correct any feeding entry, any day (ui-bug-04, POST
    # /api/feeding/records/{id}/void); the crew only undoes its own entry on
    # the day it is dated. The label says so (feed-reorder-fu-01).
    (
        "feeding.rations",
        "Set pen daily rations and feed-stock alert levels; with Record dispensing, "
        "correct any feeding entry",
    ),
    ("tasks.view", "View assigned duties"),
    # duties-03 (UI-003): the Farm Manager's supervisory view of every duty
    # assigned to a role or a worker (services.tasks.task_scope and its twin
    # api._shared.visible_to). Its own right, never derived from tasks.verify
    # (the Cleaner Manager reviews cleaning, he does not watch the feeders) or
    # tasks.create. The tablet board (GET /api/tasks?view=worker) and the
    # morning SMS digest keep the holder's own duties.
    ("tasks.view_all", "See the whole team's duties"),
    ("tasks.create", "Create & assign duties"),
    ("tasks.complete", "Complete duties"),
    ("tasks.verify", "Verify completed duties"),
    ("finance.view", "View transactions & P&L"),
    ("finance.manage", "Record transactions"),
    ("simulation.view", "View & run simulations"),
    ("simulation.manage", "Save & manage scenarios"),
    ("reports.view", "View reports"),
    ("team.manage", "Manage team, roles & passwords"),
]

ALL_PERMISSIONS: set[str] = {code for code, _ in PERMISSIONS}

# The supervisory duty view (duties-03); the one code task_scope and
# visible_to widen on.
TASKS_VIEW_ALL = "tasks.view_all"

# An action permission is not usable unless its module can also be viewed.
# The frontend mirrors this mapping for immediate editor feedback, while the
# API remains authoritative for direct and older clients.
PERMISSION_DEPENDENCIES: dict[str, str] = {
    "animals.create": "animals.view",
    "animals.move": "animals.view",
    "animals.weight": "animals.view",
    "animals.status": "animals.view",
    "breeding.manage": "breeding.view",
    "kidding.manage": "kidding.view",
    "health.manage": "health.view",
    "purchases.manage": "purchases.view",
    "feeding.manage": "feeding.view",
    "feeding.rations": "feeding.view",
    "tasks.view_all": "tasks.view",
    "tasks.create": "tasks.view",
    "tasks.complete": "tasks.view",
    "tasks.verify": "tasks.view",
    "finance.manage": "finance.view",
    "simulation.manage": "simulation.view",
}

# (group label, [permission codes]) — drives the role editor matrix.
PERMISSION_GROUPS: list[tuple[str, list[str]]] = [
    ("Dashboard", ["dashboard.view"]),
    (
        "Animals",
        ["animals.view", "animals.create", "animals.move", "animals.weight", "animals.status"],
    ),
    ("Buckets", ["buckets.view"]),
    ("Breeding", ["breeding.view", "breeding.manage"]),
    ("Kidding", ["kidding.view", "kidding.manage"]),
    ("Health", ["health.view", "health.manage"]),
    ("Purchases", ["purchases.view", "purchases.manage"]),
    ("Feeding", ["feeding.view", "feeding.manage", "feeding.rations"]),
    (
        "Tasks / duties",
        ["tasks.view", "tasks.view_all", "tasks.create", "tasks.complete", "tasks.verify"],
    ),
    ("Finance", ["finance.view", "finance.manage"]),
    ("Simulation", ["simulation.view", "simulation.manage"]),
    ("Reports", ["reports.view"]),
    ("Team", ["team.manage"]),
]


class _RolePresetFields(TypedDict):
    code: str
    name: str
    description: str
    permissions: list[str]


class RolePreset(_RolePresetFields):
    pass


# Role presets seeded for every farm. `code` is the stable key used to map
# auto-generated tasks to a default role (TASK_CATEGORY_ROLE_MAP) and must not
# be changed once seeded; the display name/description/permissions stay
# editable by the owner. Presets cannot be deleted (startup seeding would
# re-create them), so every entry must earn its place on the team page.
ROLE_PRESETS: list[RolePreset] = [
    {
        "code": "MANAGER",
        "name": "Farm Manager",
        "description": (
            "Runs day-to-day operations: herd, breeding, health, feeding, purchases and "
            "duties, and sees the whole team's duties. No money, planning or team admin."
        ),
        # Least privilege and segregation of duties (UI decisions 2 and 3;
        # NIST SP 800-53 AC-5/AC-6, ISO/IEC 27001:2022 A.5.3/A.5.15/A.5.18):
        # no simulation.view (Plan: Planner, Simulation, Ops Simulation hold
        # the owner's business plans and no daily operation needs them) and no
        # finance.view (Money: the ledger and P&L). Read-only Money cannot pay
        # a bill, purchase prices stay visible through purchases.view
        # (api._shared.animal_out), and the role that records purchases and
        # sales should not also review the books by default. Existing farms'
        # unedited Farm Manager roles lost both through data migration
        # b5d7f9a1c3e6 (ui-bug-01), and the farm owner can give them back with
        # the Team page notice's Give back (MANAGER_GIVE_BACK_PERMISSIONS
        # below). The description is manager_description() of this bundle and
        # is pinned to it by tests/test_role_preset_descriptions.py.
        "permissions": [
            "dashboard.view",
            "animals.view",
            "animals.create",
            "animals.move",
            "animals.weight",
            "animals.status",
            "buckets.view",
            "breeding.view",
            "breeding.manage",
            "kidding.view",
            "kidding.manage",
            "health.view",
            "health.manage",
            "purchases.view",
            "purchases.manage",
            "feeding.view",
            "feeding.manage",
            # Existing farms got it through migration 424858f3be22.
            "feeding.rations",
            "tasks.view",
            # Existing farms got it through migration e4b6d8f0a2c5 (duties-03).
            "tasks.view_all",
            "tasks.create",
            "tasks.complete",
            "tasks.verify",
            "reports.view",
        ],
    },
    {
        "code": "MOVER",
        "name": "Animal Mover",
        "description": (
            "Moves animals between buckets; completes bucket-move duties and records "
            "weights on weigh days."
        ),
        # The monthly WEIGHING round routes here (TASK_CATEGORY_ROLE_MAP):
        # the stock crew handles the animals anyway, and the Feeder must not
        # set the weights his rations are sized from. Existing farms got
        # animals.weight through migration 7c3a5e9b1d24, and this description,
        # over the one seeded before it, through d7f9b1c3e5a8 (duties-fu-02).
        "permissions": [
            "dashboard.view",
            "animals.view",
            "animals.move",
            "animals.weight",
            "buckets.view",
            "tasks.view",
            "tasks.complete",
        ],
    },
    {
        "code": "VET",
        "name": "Veterinarian",
        "description": (
            "Examines animals, records health events, ultrasounds, vaccinations and "
            "kiddings, and runs the quarantine health protocol for purchase batches."
        ),
        # Kidding is part of the job, not an extra: the vet attends the
        # difficult deliveries and KIDDING_DUE duties are auto-assigned here
        # (TASK_CATEGORY_ROLE_MAP). Those duties refuse the bare complete
        # button, so without kidding.view/kidding.manage the assignee could
        # neither open the kidding form nor record the kidding. Likewise the
        # 45-day QUARANTINE protocol routes here, and its duties belong to a
        # purchase batch the vet must be able to open (purchases.view; read
        # only, creating batches stays procurement's job). purchases.view also
        # shows procurement facts (purchase price, supplier, purchase date;
        # api._shared.animal_out). Existing farms got purchases.view through
        # migration 7c3a5e9b1d24, and this description, over the ones seeded
        # before it, through d7f9b1c3e5a8 (duties-fu-02).
        "permissions": [
            "dashboard.view",
            "animals.view",
            "animals.weight",
            "buckets.view",
            "breeding.view",
            "breeding.manage",
            "kidding.view",
            "kidding.manage",
            "health.view",
            "health.manage",
            "purchases.view",
            "tasks.view",
            "tasks.complete",
        ],
    },
    {
        "code": "BUYER",
        "name": "Procurement Officer",
        "description": (
            "Buys new stock, creates purchase batches and runs the 45-day "
            "quarantine intake with the vet."
        ),
        "permissions": [
            "dashboard.view",
            "animals.view",
            "animals.create",
            "buckets.view",
            "health.view",
            "purchases.view",
            "purchases.manage",
            "tasks.view",
            "tasks.complete",
        ],
    },
    {
        "code": "FEEDER",
        "name": "Feeder",
        "description": "Runs the 3-shift feeding plan, records dispensing and feed mixing.",
        # Never feeding.rations (pen rations are the manager's decision) and
        # never finance.manage (a feed price books an expense): the crew
        # receives stock, the owner or accountant prices the bill (ui-bug-03).
        "permissions": [
            "dashboard.view",
            "feeding.view",
            "feeding.manage",
            "buckets.view",
            "tasks.view",
            "tasks.complete",
        ],
    },
    {
        "code": "CLEANER",
        "name": "Cleaner",
        "description": "Performs cleaning duties and marks them done.",
        "permissions": ["dashboard.view", "tasks.view", "tasks.complete"],
    },
    {
        "code": "CLEANER_MANAGER",
        "name": "Cleaner Manager",
        "description": "Verifies cleaning duties done by cleaners; rejects sloppy work.",
        "permissions": [
            "dashboard.view",
            "tasks.view",
            "tasks.complete",
            "tasks.verify",
        ],
    },
    {
        "code": "ACCOUNTANT",
        "name": "Accountant",
        "description": "Records income and expenses and watches the P&L; no herd duties.",
        # Office duties only: INSURANCE (policy renewals) routes here via
        # TASK_CATEGORY_ROLE_MAP, and a duty-facing role must be able to open
        # and close its duties.
        "permissions": [
            "dashboard.view",
            "animals.view",
            "tasks.view",
            "tasks.complete",
            "finance.view",
            "finance.manage",
            "reports.view",
        ],
    },
    {
        "code": "VIEWER",
        "name": "Auditor (read-only)",
        "description": ("Read-only access across the farm for investors, consultants and lenders."),
        "permissions": [
            "dashboard.view",
            "animals.view",
            "buckets.view",
            "breeding.view",
            "kidding.view",
            "health.view",
            "purchases.view",
            "feeding.view",
            "tasks.view",
            "finance.view",
            "simulation.view",
            "reports.view",
        ],
    },
]

# The Farm Manager's texts (ui-bug-01). Every Farm Manager text the app
# writes (the preset above, the Team page notice's Give back, a save of the
# role whose text is one of the app's own, and the frozen copy in data
# migration b5d7f9a1c3e6) comes from manager_description(), so a role card
# never denies what the role holds nor claims what it lacks.
_MANAGER_AREAS = "Runs day-to-day operations: herd, breeding, health, feeding, purchases and duties"
_TEAM_DUTIES_CLAUSE = ", and sees the whole team's duties"
_DENY_CLAUSE = " No money, planning or team admin."
_GIVE_BACK_CLAUSE = " Also sees money and planning; no team admin."
# Money (finance.*) and Plan (simulation.*): the catalog codes the deny
# clause speaks of, with team admin.
_MONEY_AND_PLAN_CODES = frozenset(
    code for code, _label in PERMISSIONS if code.startswith(("finance.", "simulation."))
)
_TEAM_ADMIN = "team.manage"


def manager_description(permissions: Iterable[str]) -> str:
    """The Farm Manager text that is true of ``permissions``.

    The daily-operations areas, then ", and sees the whole team's duties"
    only with tasks.view_all, then one clause: "No money, planning or team
    admin." when no finance.*, simulation.* or team.manage code is held;
    "Also sees money and planning; no team admin." when finance.view and
    simulation.view are held without team.manage; otherwise none (any other
    mix has no short sentence that is true of it). Codes outside the catalog
    (the retired milk.* codes) authorise nothing and are ignored.
    """
    held = {code for code in permissions if code in ALL_PERMISSIONS}
    text = _MANAGER_AREAS
    if TASKS_VIEW_ALL in held:
        text += _TEAM_DUTIES_CLAUSE
    text += "."
    if not held & _MONEY_AND_PLAN_CODES and _TEAM_ADMIN not in held:
        return text + _DENY_CLAUSE
    if {"finance.view", "simulation.view"} <= held and _TEAM_ADMIN not in held:
        return text + _GIVE_BACK_CLAUSE
    return text


# What the owner's Give back on the Team page re-adds to a Farm Manager role
# that migration b5d7f9a1c3e6 trimmed (Plan and Money), and the text the
# preset bundle carries with them.
MANAGER_GIVE_BACK_PERMISSIONS: tuple[str, ...] = ("finance.view", "simulation.view")
_MANAGER_PRESET_PERMISSIONS: tuple[str, ...] = tuple(
    next(preset["permissions"] for preset in ROLE_PRESETS if preset["code"] == "MANAGER")
)
MANAGER_GIVE_BACK_DESCRIPTION = manager_description(
    (*_MANAGER_PRESET_PERMISSIONS, *MANAGER_GIVE_BACK_PERMISSIONS)
)
# The six texts manager_description() can produce.
MANAGER_PRESET_TEXTS: frozenset[str] = frozenset(
    manager_description(codes)
    for view_all in ((), (TASKS_VIEW_ALL,))
    for codes in (
        ("tasks.view", *view_all),
        ("tasks.view", *view_all, *MANAGER_GIVE_BACK_PERMISSIONS),
        ("tasks.view", *view_all, _TEAM_ADMIN),
    )
)
# The Farm Manager texts earlier releases seeded, byte-exact from git: the
# goat-era text (896a6201), the milk-era text seeded from 1 to 8 Sep 2026
# (c25894d4, b85a879f) and the duties-03 text (32b21e41). Recognised, so a
# save or a Give back replaces them with the true text; never written.
LEGACY_MANAGER_TEXTS: frozenset[str] = frozenset(
    {
        "Runs day-to-day operations end to end: herd, breeding, health, feeding, "
        "purchases and duties. No payroll, simulations or team admin.",
        "Runs day-to-day operations end to end: herd, breeding, health, feeding, "
        "milking, purchases and duties. No payroll, simulations or team admin.",
        "Runs day-to-day operations end to end: herd, breeding, health, feeding, "
        "purchases and duties, and sees the whole team's duties. No payroll, "
        "simulations or team admin.",
    }
)
# Every Farm Manager text the app has ever written.
MANAGER_APP_TEXTS: frozenset[str] = MANAGER_PRESET_TEXTS | LEGACY_MANAGER_TEXTS


def normalise_manager_description(
    description: str | None, permissions: Iterable[str]
) -> str | None:
    """The text to store on a Farm Manager role saved with ``permissions``.

    One of the app's own Farm Manager texts becomes the one that is true of
    the saved permissions; words the owner or a team admin typed, and no
    text at all, are kept as they are (UI-036 decides about those).
    """
    if description is not None and description in MANAGER_APP_TEXTS:
        return manager_description(permissions)
    return description


# The finite database vocabulary for Role.code. Custom roles always use NULL;
# this identity is server-owned and never accepted from an API payload.
ROLE_PRESET_CODES: frozenset[str] = frozenset(preset["code"] for preset in ROLE_PRESETS)


# Auto-generated tasks default to the farm role with this code (if seeded).
TASK_CATEGORY_ROLE_MAP: dict[str, str] = {
    "ULTRASOUND": "VET",
    "VACCINE": "VET",
    "DEWORMING": "VET",
    "QUARANTINE": "VET",
    "KIDDING_DUE": "VET",
    "BUCKET_MOVE": "MOVER",
    "WEANING": "MOVER",
    "FEED": "FEEDER",
    "CLEANING": "CLEANER",
    # Husbandry-standards categories. INSURANCE is the one office duty:
    # policy renewals are the accountant's paperwork, not the crew's.
    "KIDDING_WATCH": "CLEANER",
    "BIRTHING_KIT": "MANAGER",
    "HEALTH_CHECK": "VET",
    "HEAT_WATCH": "CLEANER",
    "HOOF_TRIMMING": "VET",
    "SPRAYING": "VET",
    "DISINFECTION": "CLEANER",
    "WEIGHING": "MOVER",
    "REBREED": "MANAGER",
    "BUCK_ROTATION": "MANAGER",
    "INSURANCE": "ACCOUNTANT",
    # The daily trough round is the feed crew's work, like the feed routine.
    "WATER": "FEEDER",
    # Monthly anemia scoring is a clinical eye on every animal.
    "FAMACHA": "VET",
    # feeding-05: the one grouped "buy feed" reminder is a purchasing call.
    # The Farm Manager holds feeding.view/feeding.manage (open Stock, receive
    # the delivery) and purchases.manage. Never the FEEDER, whose board it
    # used to flood; not the BUYER either, who holds no feeding.view and so
    # could neither open Stock nor restock (UI decisions 4 and 5).
    "FEED_REORDER": "MANAGER",
}


def preset_codes() -> set[str]:
    """Preset codes every farm is seeded with."""
    return {preset["code"] for preset in ROLE_PRESETS}


# Every preset code a generated duty can route to.
TASK_ROLE_CODES: frozenset[str] = frozenset(TASK_CATEGORY_ROLE_MAP.values())


def task_role_codes(category: str) -> tuple[str, ...]:
    """Ordered candidate preset codes for a generated duty."""
    base = TASK_CATEGORY_ROLE_MAP.get(category)
    return (base,) if base is not None else ()


# Function-level authorization rules for generated duties (OWASP ASVS 5.0
# 8.1.1 / 8.2.1): the two maps below are the documented contract between a
# duty category and the role it routes to. Every TaskCategory value is listed
# in BOTH maps, routed or not (OTHER is the manual catch-all), so a new
# category cannot ship without declaring its needs; the invariant tests in
# tests/test_tasks_extended.py hold every candidate role in
# task_role_codes(category) to the union of both, on top of the
# tasks.view / tasks.complete every duty-facing preset role holds (the
# read-only VIEWER receives no duties by design; the ACCOUNTANT receives only
# office duties — INSURANCE — and holds the pair for them). Module view
# permissions are implied through PERMISSION_DEPENDENCIES and are not
# repeated here.
#
# TASK_CATEGORY_ACTION_PERMISSIONS: what an assignee must be able to DO.
#
# A form-linked duty (api._shared.task_requires_form, TaskOut.requires_form)
# refuses the bare complete button: completing it means recording data, so it
# can only be closed by submitting the form it points at, and the tablet offers
# it no Done (duties-05). Its assignee therefore needs the permission guarding
# that form's endpoint —
#
#   ULTRASOUND  -> POST /api/breeding/{id}/ultrasound  (breeding.manage)
#   VACCINE     -> POST /api/health/events             (health.manage)
#   DEWORMING   -> POST /api/health/events             (health.manage)
#   KIDDING_DUE -> POST /api/kidding                   (kidding.manage)
#
# — otherwise the duty lands on a role that structurally cannot close it.
# A generic-completed duty whose title asks the assignee to record data needs
# that record's permission too, even though the complete button does not
# enforce it:
#
#   WEIGHING    -> POST /api/animals/{id}/weight       (animals.weight)
#
# ("Monthly weighing round — record weights"; without it the round was ticked
# done with no weight saved. The complete endpoint still checks no weight
# permission, but since duties-fu-01 it refuses the herd round (generated or,
# since duties-fu-03, manual) until the farm has a weight dated for it:
# api/tasks.py WEIGHING_NEEDS_WEIGHTS_DETAIL.) The remaining categories are closed by the
# generic complete endpoint; their side effects (quarantine release, bucket
# moves, weaning) run server-side under tasks.complete alone. Each
# husbandry-standards category grows its action permission when the domain
# form that records it lands (the invariant tests then hold the map and the
# form in lockstep).
#
# medicine-register: the duties whose work may treat a goat link the health
# record form ("Record a treatment", TaskOut.treatment_record_url), so the
# treatment is recorded with its product and the server fills the goat's
# do-not-sell date:
#
#   FAMACHA      -> POST /api/health/events (a drench)  (health.manage)
#   SPRAYING     -> POST /api/health/events (a treatment) (health.manage)
#   HEALTH_CHECK -> POST /api/health/events (the litter checks) (health.manage)
#   QUARANTINE   -> POST /api/health/events (the liver tonic and AD3E) (health.manage)
TASK_CATEGORY_ACTION_PERMISSIONS: dict[str, frozenset[str]] = {
    "ULTRASOUND": frozenset({"breeding.manage"}),
    "VACCINE": frozenset({"health.manage"}),
    "DEWORMING": frozenset({"health.manage"}),
    "QUARANTINE": frozenset({"health.manage"}),
    "KIDDING_DUE": frozenset({"kidding.manage"}),
    "BUCKET_MOVE": frozenset(),
    "WEANING": frozenset(),
    "FEED": frozenset(),
    "CLEANING": frozenset(),
    "OTHER": frozenset(),
    "KIDDING_WATCH": frozenset(),
    "BIRTHING_KIT": frozenset(),
    "HEALTH_CHECK": frozenset({"health.manage"}),
    "HEAT_WATCH": frozenset(),
    "HOOF_TRIMMING": frozenset(),
    "SPRAYING": frozenset({"health.manage"}),
    "DISINFECTION": frozenset(),
    "WEIGHING": frozenset({"animals.weight"}),
    "REBREED": frozenset(),
    "BUCK_ROTATION": frozenset(),
    "INSURANCE": frozenset(),
    "WATER": frozenset(),
    "FAMACHA": frozenset({"health.manage"}),
    # Closing the reminder truthfully means receiving stock
    # (POST /api/feeding/inventory/{item_id}/add, feeding.manage).
    "FEED_REORDER": frozenset({"feeding.manage"}),
}

# TASK_CATEGORY_CONTEXT_PERMISSIONS: what an assignee must be able to OPEN to
# understand the duty — the record it belongs to, when that record lives
# behind a module the duty's own form does not cover.
#
#   QUARANTINE   -> GET /api/purchases/{batch_id}       (purchases.view)
#   FEED_REORDER -> GET /api/feeding/inventory          (feeding.view)
#
# The 45-day protocol's inspections are batch-scoped (Task.purchase_batch_id);
# the vet running them must be able to open the batch, its animals and its
# protocol schedule. The grouped feed reminder names only a count; its
# "Open stock" link shows which ingredients are low.
TASK_CATEGORY_CONTEXT_PERMISSIONS: dict[str, frozenset[str]] = {
    "ULTRASOUND": frozenset(),
    "VACCINE": frozenset(),
    "DEWORMING": frozenset(),
    "QUARANTINE": frozenset({"purchases.view"}),
    "KIDDING_DUE": frozenset(),
    "BUCKET_MOVE": frozenset(),
    "WEANING": frozenset(),
    "FEED": frozenset(),
    "CLEANING": frozenset(),
    "OTHER": frozenset(),
    # Routed to the CLEANER, who holds no kidding view: the observation-duty
    # redesign (UI-055) decides what a kidding watcher sees and records, so this
    # stays empty until then rather than granting the Cleaner kidding.view.
    "KIDDING_WATCH": frozenset(),
    "BIRTHING_KIT": frozenset(),
    "HEALTH_CHECK": frozenset(),
    # Routed to the CLEANER, who holds no breeding view: the observation-duty
    # redesign (UI-055) decides what a heat watcher sees and records, so this
    # stays empty until then rather than granting the Cleaner breeding.view.
    "HEAT_WATCH": frozenset(),
    "HOOF_TRIMMING": frozenset(),
    "SPRAYING": frozenset(),
    "DISINFECTION": frozenset(),
    "WEIGHING": frozenset(),
    "REBREED": frozenset(),
    "BUCK_ROTATION": frozenset(),
    "INSURANCE": frozenset(),
    "WATER": frozenset(),
    "FAMACHA": frozenset(),
    "FEED_REORDER": frozenset({"feeding.view"}),
}
