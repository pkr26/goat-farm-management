/**
 * English message catalog — the source of truth for every key the wired
 * surfaces use. `te.ts` is typed against this map (Partial), so a Telugu
 * translation can lag without ever breaking rendering: missing keys fall
 * back to English at lookup time. Keys are dot-namespaced by surface
 * ("tasks.title", "nav.dashboard", "common.cancel").
 */

const en = {
  // ---------- shared, cross-page words ----------
  "common.cancel": "Cancel",
  "common.save": "Save",
  "common.saveChanges": "Save changes",
  "common.retry": "Retry",
  "common.loading": "Loading…",
  "common.noAccess": "You don't have access to this page.",
  "common.noData": "No data",
  "permissionsError.loadFailed": "Could not load your permissions — refresh the page to try again.",
  "permissionsError.retry": "Retry permissions",
  "staleNotice.message": "Could not refresh — showing the last loaded data.",
  "theme.toggle": "Toggle theme",
  "theme.toLight": "Switch to light theme",
  "theme.toDark": "Switch to dark theme",
  "common.close": "Close",
  // The toaster's landmark name, read before its hotkey (sonner's region).
  "common.notifications": "Notifications",
  "common.yes": "Yes",
  "common.no": "No",
  "common.areYouSure": "Are you sure?",
  "common.login": "Login",
  "common.logout": "Logout",
  "common.search": "Search",
  "common.filter": "Filter",
  "common.clear": "Clear",
  "common.note": "Note",
  "common.none": "— none —",
  "common.language": "Language",
  "common.somethingWentWrong": "Something went wrong",
  // Weight unit token: every "N kg" suffix resolves through here so the unit localizes
  // with the rest of the sentence.
  "common.kg": "{value} kg",
  // Farm-type chip on the farm cards and the switcher.
  "common.farmType": "Goat farm",

  // ---------- route-state boundaries (error / 404 / loading) ----------
  "error.boundary.title": "Something went wrong loading this page.",
  "error.boundary.retry": "Try again",
  "error.notFound.title": "Page not found",
  "error.notFound.description": "The page you're looking for doesn't exist.",
  "error.notFound.back": "Back to an available page",
  "error.loading": "Loading page",

  // ---------- shared pagination controls ----------
  "pagination.previous": "Previous",
  "pagination.next": "Next",
  "pagination.ariaLabel": "{label} pagination",
  "pagination.records": "records",
  "pagination.showing": "Showing {first}–{last} of {total} {label}",
  "nav.farmSwitcherLabel": "Switch farm — current: {farm}",

  // ---------- app shell sidebar ----------
  "nav.group.overview": "Overview",
  "nav.group.herd": "Herd",
  "nav.group.healthFeed": "Health & Feed",
  "nav.group.operations": "Operations",
  "nav.group.business": "Business",
  "nav.dashboard": "Dashboard",
  "nav.owner": "All farms",
  "nav.animals": "Animals",
  "nav.buckets": "Buckets",
  "nav.breeding": "Breeding",
  "nav.kidding": "Kidding",
  "nav.health": "Health",
  "nav.screening": "Photo screening",
  "nav.feeding": "Feeding",
  "nav.purchases": "Purchases",
  "nav.tasks": "Tasks",
  "nav.finance": "Finance",
  "nav.planner": "Planner",
  "nav.simulation": "Simulation",
  "nav.opsSimulation": "Ops Simulation",
  "nav.reports": "Reports",
  "nav.team": "Team",

  // ---------- back links (duties-06, UI-030) ----------
  // The link back to the page a duty link or a herd tag link came from
  // (?returnTo=, lib/back-link.ts). The dashboard, tasks, health and the
  // Animals list keep their animalDetail.back.* words. {tag} is an animal's
  // tag, or '#7' when the page has not loaded that animal.
  "nav.back.duties": "Back to duties",
  "nav.back.pens": "Back to pens",
  "nav.back.batch": "Back to batch #{id}",
  "nav.back.animal": "Back to {tag}",
  // A page the links above do not name.
  "nav.back.previous": "Back",

  // ---------- tasks board ----------
  "tasks.title": "Tasks",
  "tasks.description":
    "Duties and auto-generated protocol tasks, grouped by when they're due.",
  "tasks.tab.today": "Today",
  "tasks.tab.overdue": "Overdue",
  "tasks.tab.upcoming": "Upcoming",
  "tasks.tab.awaiting": "Awaiting verification",
  "tasks.tab.completed": "Completed",
  "tasks.pagination.today": "today tasks",
  "tasks.pagination.overdue": "overdue tasks",
  "tasks.pagination.upcoming": "upcoming tasks",
  "tasks.pagination.awaiting": "awaiting verification tasks",
  "tasks.pagination.completed": "completed tasks",

  "tasks.empty.today": "No tasks for today.",
  "tasks.empty.overdue": "No overdue tasks.",
  "tasks.empty.upcoming": "No upcoming tasks.",
  "tasks.empty.awaiting": "No tasks awaiting verification.",
  "tasks.empty.completed": "No completed tasks.",
  "tasks.empty.fallbackTitle": "No tasks yet.",
  "tasks.empty.fallbackGuidance":
    "New duties and auto-generated protocol tasks will show up here.",
  "tasks.guidance.today": "Nothing is due today. Late work shows on the Overdue tab.",
  "tasks.guidance.overdue": "Nothing is overdue. Today's duties show on the Today tab.",
  "tasks.guidance.upcoming":
    "No duties scheduled ahead. Overdue and today's work appear on their own tabs as duties are spawned.",
  "tasks.guidance.awaiting":
    "Nothing awaits verification. Duties land here for review once they are completed.",
  "tasks.guidance.completed":
    "No completed or skipped duties yet. Work you finish will land here.",

  "tasks.updatingBoard": "Updating the duty board…",
  "tasks.loadingTasks": "Loading tasks…",
  "tasks.loadFailed": "Could not load tasks.",
  "tasks.retryTasks": "Retry tasks",
  "tasks.noAccess": "You don't have access to this page.",

  "tasks.col.due": "Due",
  "tasks.col.task": "Task",
  "tasks.col.category": "Category",
  "tasks.col.assignedTo": "Assigned to",
  "tasks.col.animal": "Animal",
  "tasks.col.status": "Status",
  "tasks.col.finished": "Finished",
  "tasks.everyDays": "every {days}d",
  "tasks.daysLate": "({days}d late)",
  "tasks.sentBack": "Sent back: {note}",
  "tasks.skipReasonLabel": "Reason: {reason}",
  // feeding-05: the grouped feed reminder closes itself once nothing is low.
  // feed-reorder-fu-01: nothing low is not stock being fine (an alert turned
  // off at 0 kg also empties the low set), so the note never says the stock
  // is above its level; a closure after an alert-level change says so.
  "tasks.feedStockAutoClosed": "Closed by the app: nothing is below its alert level now",
  "tasks.feedStockAutoClosedLevel":
    "Closed by the app after an alert level was changed or turned off — check the stock before you stop buying",
  "tasks.viaRole": "via {role}",
  "tasks.awaitingMarker": "awaiting",
  "tasks.by": "by {name}",

  "tasks.openForm": "Open form",
  // feeding-05: a Feed stock duty links to the low items on the stock page.
  "tasks.openStock": "Open stock",
  "tasks.notDueForm": "Not due yet — the linked form opens on the due date.",
  "tasks.formUnavailable": "Linked form unavailable with your permissions.",
  // duties-05: a duty that closes only through its record form
  // (requires_form) but whose link is gone or unusable: no Complete for it.
  "tasks.formNoLink": "No form is linked to this duty.",
  "tasks.notDueActions": "Not due yet — actions open on the due date.",
  "tasks.complete": "Complete",
  "tasks.retryComplete": "Retry complete",
  "tasks.skip": "Skip",
  "tasks.verify": "Verify",
  "tasks.retryVerify": "Retry verify",
  "tasks.reject": "Reject…",
  "tasks.retryReject": "Retry reject",
  "tasks.actionErrorSuffix": "Review the duty, then try again.",

  "tasks.skip.title": "Skip this task?",
  "tasks.skip.body":
    "Skipping moves this duty to its audit history. Add a reason so the team can understand why it was not completed.",
  "tasks.skip.reason": "Reason *",
  "tasks.skip.confirm": "Skip task",
  "tasks.skip.inFlight": "Skipping…",
  "tasks.skip.retry": "Retry skip",
  "tasks.skip.errorSuffix": "Check the reason, then try again.",
  // herd-round-deferrals-and-spacing (verification round 2, P2 step 4): what a
  // person's skip of a vaccine list does to the goats it left out.
  "tasks.skip.vaccineRoundHint":
    "Skipping a vaccine round means the herd does not get this dose this time: the goats it left out are not asked again for it. To put it off (no vaccine in stock, a disease on the farm), leave it open instead.",
  "tasks.skip.owedRoundHint":
    "Skipping an owed-doses list keeps its goats owed: they are listed again at the next 1st or 15th.",
  // herd-vaccines-01-cadence: a farm's first PPR or goat pox round, skipped,
  // is put off (the next session's first round lists its goats again);
  // verification round 1: never a goat a person's decision holds
  // (services/health_rounds.first_round_hold_clause); verification round 2:
  // only remedies the app has (an open first round, or the vet's dose on her
  // own record), never a 'later list' that may not come.
  "tasks.skip.firstRoundHint":
    "Skipping a farm's first PPR or goat pox round puts it off: the next 1st or 15th lists its goats again, a goat added by hand too (the 15th in February, June, August and October; from 17 November, the 15 December round). A goat left out as 'Not eligible' or 'No dose owed' stays off the first rounds, and the 15 December round asks her again. To dose her sooner, add her by hand to an open first round, or have the vet give the dose on her own record.",

  "tasks.reject.title": "Reject duty",
  "tasks.reject.body":
    "Send this completed duty back to the worker. A reason is required so they know what to fix.",
  "tasks.reject.reason": "Reason *",
  "tasks.reject.reasonMissing": "Reason is required.",
  "tasks.reject.confirm": "Reject duty",
  "tasks.reject.inFlight": "Rejecting…",

  "tasks.recurConfirm.title": "Complete recurring duty?",
  "tasks.recurConfirm.body":
    "This duty repeats every {days} days. Completing it now schedules the next occurrence for {date}.",
  "tasks.recurConfirm.confirm": "Complete duty",
  "tasks.recurConfirm.invalid":
    "Recurring details are unavailable. Refresh the board before completing this duty.",
  "tasks.recurConfirm.reworkBody":
    "This duty was sent back for rework. Completing it again keeps the existing schedule.",
  "tasks.recurConfirm.verifyNote":
    "A supervisor still checks this cleaning. The check does not change the next date.",

  "tasks.toast.completed": "Task completed.",
  "tasks.toast.skipped": "Task skipped.",
  "tasks.toast.verified": "Task verified.",
  "tasks.toast.sentBack": "Task sent back.",
  "tasks.toast.created": "Duty created.",
  "tasks.toast.createdFor": "Duty created for {assignee}.",
  "tasks.newDuty": "New duty",

  // New-duty dialog (labels, help text and inline validation).
  "tasks.form.intro":
    "Assign to a role (everyone with that role sees it) or to one specific worker; the category picks its usual role, and you can change it. Set \"repeats every\" for recurring duties like daily cleaning — completing one schedules the next.",
  "tasks.form.titleLabel": "Title *",
  "tasks.form.titlePlaceholder": "e.g. Clean water troughs in BREEDING pen",
  "tasks.form.titleRequired": "Title is required",
  "tasks.form.dueDateLabel": "Due date *",
  "tasks.form.dueRequired": "Due date is required",
  "tasks.form.dueInvalid": "Pick a valid due date",
  "tasks.form.yearBand": "Year must be between 2000 and 2100",
  "tasks.form.categoryLabel": "Category",
  "tasks.form.recurLabel": "Repeats every (days)",
  "tasks.form.recurPlaceholder": "blank = one-off",
  "tasks.form.recurInvalid": "Must be a whole number of days (1–{max})",
  "tasks.form.recurTooLate":
    "Recurring due date is too late to schedule its next occurrence",
  "tasks.form.animalLabel": "Animal (optional)",
  "tasks.form.animalPlaceholder": "No animal",
  "tasks.form.animalDialogTitle": "Choose an animal for this duty",
  "tasks.form.animalHelp":
    "Link vaccine or deworming duties to an animal to open the matching health form. Unlinked duties remain ordinary checklists.",
  "tasks.form.noAnimalAccess":
    "You don't have animal access, so this duty will be created without an animal link.",
  "tasks.form.assignment": "Assignment",
  "tasks.form.loadingAssignments": "Loading assignment options…",
  "tasks.form.assignmentsFailed": "Could not load assignment options.",
  "tasks.form.retryAssignments": "Retry assignments",
  "tasks.form.assignToRole": "Assign to role",
  "tasks.form.assignToWorker": "or assign to worker",
  // duties-03 (UI-070): anyone but the owner names who does the duty; the
  // owner's unassigned duty is their own to-do.
  "tasks.form.assignmentRequired": "Choose a role or a worker for this duty.",
  "tasks.form.ownerOnlyNote": "Only you will see this duty. It will not reach any tablet.",
  "tasks.form.cannotComplete": "This role cannot complete duties.",
  "tasks.form.createErrorSuffix": "Check the duty details, then try again.",
  "tasks.form.creating": "Creating…",
  "tasks.form.retryCreate": "Retry create",
  "tasks.form.create": "Create duty",

  // ---------- feeding plan (common buttons/toasts) ----------
  "feeding.nav.today": "Today's plan",
  "feeding.nav.recipes": "Recipes",
  "feeding.nav.inventory": "Inventory",
  "feeding.nav.aria": "Feeding sections",
  "feeding.recordDispensing": "Record dispensing",
  "feeding.record": "Record",
  "feeding.recording": "Recording…",
  // The toast names the entry: kg, ration, pen and shift (ui-bug-04).
  "feeding.dispensedToast": "Recorded {qty} kg {mix} → {pen}, {shift}",
  "feeding.save": "Save",
  "feeding.saving": "Saving…",
  "feeding.dailyRation": "Daily ration — {bucket}",
  "feeding.kgPerHead": "kg per head per day *",
  // ---------- bucket ration dialog (feeding-02) ----------
  "feeding.ration.open": "Daily ration",
  "feeding.ration.scope": "Fixes one daily amount for every animal in {bucket}.",
  "feeding.ration.scopeCreep":
    "Kids still with their mothers are not included: their creep feed keeps following the age ramp.",
  "feeding.ration.scopeBuck":
    "Bucks get this amount plus their {kg} kg breeding-season supplement.",
  // feeding-fu-05: the quarantine pen's dialog, when nursing or late-pregnant
  // does there eat another pen's amount ({pens}).
  "feeding.ration.scopeAmountClass":
    "Nursing and late-pregnant does here are not changed by it: they get their own pen's amount ({pens}), which is set on that pen's Daily ration.",
  // feeding-fu-04: a line's mean weight counts only animals 60 days or older
  // (GOAT_PROFILE.weaning_days), so a weighed kid moved early does not count.
  "feeding.ration.statusAutomatic":
    "Now automatic: the standard amount for this bucket, on a dry-matter basis. No animal 60 days or older has been weighed here yet.",
  "feeding.ration.statusAutomaticWeighed":
    "Now automatic, on a dry-matter basis: lines with weighed animals follow their mean body weight; any other line gets the standard amount for this bucket.",
  "feeding.ration.statusFixed": "Now fixed by the farm at {kg} kg/head since {date}.",
  "feeding.ration.automaticTitle": "Automatic amount",
  "feeding.ration.automaticLine": "{label}: {kg} kg/head (approx. {dm} kg dry matter)",
  "feeding.ration.automaticLineWeighed":
    "{label}: {kg} kg/head (approx. {dm} kg dry matter for a {weight} kg mean weight)",
  "feeding.ration.archived":
    "Before this update the farm had {kg} kg/head fixed here. It was saved through the old per-row Edit, so it may be a kid creep or buck amount — check it before using it again.",
  "feeding.ration.useArchived": "Use {kg} kg again",
  "feeding.ration.previewTitle": "If you save",
  "feeding.ration.previewFixes":
    "Saving fixes this bucket's ration at the amount you typed: these lines stop following the automatic ration until you reset it.",
  "feeding.ration.previewSameKg":
    "Every line below gets the same kg as fed, whichever mix it eats.",
  "feeding.ration.previewLine": "{label}: {heads} head × {from} → {to} kg",
  "feeding.ration.previewLineUnchanged": "{label}: {heads} head × {from} kg — no change",
  "feeding.ration.previewNoAnimals":
    "No animals in {bucket} today: the amount applies to the animals that arrive.",
  "feeding.ration.previewTotal": "{bucket} total: {delta} kg/day",
  "feeding.ration.unchangedAutomatic":
    "Type a new amount to fix this bucket's ration. Until then it stays automatic.",
  "feeding.ration.unchangedFixed":
    "Type a new amount to change the fixed ration, or reset it to automatic.",
  "feeding.ration.belowNeedMark": "below the dry-matter need",
  "feeding.ration.reset": "Reset to automatic",
  "feeding.ration.resetting": "Resetting…",
  "feeding.ration.savedToast": "Saved: {bucket} is fixed at {kg} kg/head ({count} head).",
  "feeding.ration.savedToastEmpty": "Saved: {bucket} is fixed at {kg} kg/head.",
  "feeding.ration.toastBucks":
    "Bucks ({count}) get {kg} kg/head with their breeding-season supplement.",
  "feeding.ration.resetToast": "{bucket} is back on the automatic ration ({count} head).",
  "feeding.ration.resetToastEmpty": "{bucket} is back on the automatic ration.",
  "feeding.ration.alreadyAutomatic": "{bucket} was already on the automatic ration.",
  "feeding.ration.idleTitle": "Rations set for buckets with no animals today",
  "feeding.ration.idleDescription":
    "These buckets are not on today's plan. A fixed ration here applies to the animals that arrive; an archived one applies only if you restore it. Check, reset or restore it here.",
  "feeding.ration.idleFixed": "Fixed at {kg} kg/head",
  "feeding.ration.idleArchived": "Archived {kg} kg/head (not applied)",
  // ---------- dispensing: ammonium-chloride finisher vs does ----------
  "feeding.dispense.acidifierTag": "contains ammonium chloride, not for does",
  "feeding.dispense.acidifierWarning":
    "{recipe} contains ammonium chloride, a urine acidifier meant for male kids. {bucket} can hold pregnant or nursing does, and they must not eat it. Give this bucket its planned ration.",
  "feeding.dispense.acidifierAck":
    "It was really fed to {bucket}: record it anyway.",
  "feeding.dispense.acidifierAckRequired": "Tick the confirmation to record this feed.",
  // ---------- dispensing: over-plan check, undo and correct (ui-bug-04) ----------
  // feeding-fu-04: {plan} is what the shift's plan still asks for (its plan
  // less what is already recorded), not the whole shift's plan. New entries
  // only (a correction's question is feeding.correct.overPlanConfirm).
  "feeding.overPlan.confirm": "Only {plan} kg of this shift's plan is left. Record {qty} kg?",
  // feeding-fu-04, new entries only: the shift's plan is recorded in full
  // (what is left is at most MIN_PERSISTED_KG).
  "feeding.overPlan.confirmDone":
    "This shift's plan is already recorded in full. Record {qty} kg more?",
  // feeding-fu-04, new entries only: the same question as a toast, when the
  // dialog was closed (or the page left) before it could be asked or before
  // it was answered. Nothing was saved.
  "feeding.overPlan.notRecorded":
    "Not recorded: only {plan} kg of this shift's plan is left. If {qty} kg was really fed, record it again and choose Yes.",
  "feeding.overPlan.notRecordedDone":
    "Not recorded: this shift's plan is already recorded in full. If {qty} kg more was really fed, record it again and choose Yes.",
  // feeding-fu-04, new entries only: the farm changed (or the session ended)
  // while the save was still checking today's plan, so nothing was sent.
  "feeding.dispense.notRecordedFarmChanged":
    "Not recorded: {entry}. The farm changed (or you signed out) before it was saved. Open that farm again and record it there.",
  "feeding.overPlan.yes": "Yes, record {qty} kg",
  "feeding.overPlan.change": "Change the amount",
  "feeding.entry.undo": "Undo",
  "feeding.entry.correct": "Correct",
  "feeding.entry.voided": "Cancelled: {reason}",
  "feeding.entry.summary": "{qty} kg {mix} → {pen}, {shift}",
  "feeding.log.col.actions": "Actions",
  "feeding.void.title": "Cancel this entry?",
  "feeding.void.description":
    "It stops counting toward the feeding plan and its {qty} kg goes back to stock. The history keeps it, marked cancelled.",
  "feeding.void.reasonLabel": "Why?",
  "feeding.void.defaultReason": "Entered by mistake",
  "feeding.void.reasonRequired": "Say why the entry is cancelled",
  "feeding.void.confirm": "Cancel entry",
  "feeding.void.cancelling": "Cancelling…",
  "feeding.void.keep": "Keep it",
  "feeding.void.toast": "Entry cancelled; {qty} kg returned to stock.",
  "feeding.correct.title": "Correct entry",
  "feeding.correct.original": "Recorded now: {entry}",
  "feeding.correct.description":
    "This entry is cancelled and its feed goes back to stock; what you enter below is recorded instead, for the same date.",
  "feeding.correct.onlyCancel": "Nothing else was fed — only cancel it",
  "feeding.correct.submit": "Save correction",
  // ---------- correcting an entry: what the save says (feeding-fu-04) ----------
  // Correction only (built by feeding/save-messages.ts): never sends the
  // reader to record a new entry (that would count the feed twice). The
  // corrected entry stays recorded until the correction saves; {entry} names
  // it (feeding.entry.summary, with its date when it is not today's), and
  // {plan} leaves it out, as the over-plan check does.
  "feeding.correct.overPlanConfirm":
    "Leaving this entry out, only {plan} kg of this shift's plan is left. Correct it to {qty} kg?",
  "feeding.correct.overPlanConfirmDone":
    "Leaving this entry out, this shift's plan is already recorded in full. Correct it to {qty} kg?",
  "feeding.correct.overPlanYes": "Yes, correct it to {qty} kg",
  "feeding.correct.notSavedOverPlan":
    "Not corrected: {entry} is still recorded as it was. Leaving it out, only {plan} kg of this shift's plan is left. If {qty} kg was really fed instead, press Correct on that entry again and choose Yes.",
  "feeding.correct.notSavedOverPlanDone":
    "Not corrected: {entry} is still recorded as it was. Leaving it out, this shift's plan is already recorded in full. If {qty} kg was really fed instead, press Correct on that entry again and choose Yes.",
  "feeding.correct.notSavedFarmChanged":
    "Not corrected: {entry} is still recorded as it was. The farm changed (or you signed out) before the correction was saved. Open that farm again and correct it there.",
  "feeding.correct.acidifierAck": "It was really fed to {bucket}: save the correction anyway.",
  "feeding.correct.acidifierAckRequired": "Tick the confirmation to save this correction.",
  // The API refused the correction; {reason} is its sentence (never one that
  // tells the reader to record: save-messages.ts reasonSlot).
  "feeding.correct.notSavedRefused":
    "Not corrected: {entry} is still recorded as it was. {reason} To correct it, press Correct on that entry again.",
  "feeding.correct.notSavedRefusedInDialog":
    "Not corrected: {entry} is still recorded as it was. {reason}",
  "feeding.correct.notSavedAcidifier":
    "Not corrected: {entry} is still recorded as it was. The new ration contains ammonium chloride, and {bucket} can hold pregnant or nursing does. If it was really fed, press Correct on that entry again and tick the confirmation.",
  "feeding.correct.notSavedAcidifierInDialog":
    "Not corrected: {entry} is still recorded as it was. The new ration contains ammonium chloride, and {bucket} can hold pregnant or nursing does. If it was really fed, tick the confirmation below and press Save correction.",
  // No definite answer came (offline, a server fault): it may have saved.
  "feeding.correct.maybeNotSaved":
    "The correction may not have been saved: {entry}. Check the feeding entries: if it still shows as it was, press Correct on it again.",
  "feeding.correct.maybeNotSavedInDialog":
    "The correction may not have been saved: {entry}. Press Save correction again: if it was saved, it is not saved twice.",
  // Never says the correction failed: the reader's own earlier correction
  // may be what cancelled the entry.
  "feeding.correct.alreadyCancelled":
    "This correction changed nothing: {entry} was already cancelled, perhaps by an earlier correction of yours that was saved. Check the feeding entries to see what is recorded now.",

  // ---------- login ----------
  "login.totpPrompt":
    "This account uses two-factor authentication. Enter the current 6-digit code from your authenticator app.",
  "login.totpRecoveryHint":
    "Lost your authenticator? Enter one of your recovery codes instead.",
  "login.totpCodeLabel": "Authenticator code",
  "login.totpCodeInvalid": "That code is not valid right now.",
  "login.totpBack": "Back",
  "login.verifyCode": "Verify code",

  // ---------- account dialog: two-factor (TOTP) ----------
  "totp.title": "Two-factor authentication",
  "totp.activeDescr":
    "On: login also asks for a 6-digit code from your authenticator app. Recommended for farm owners.",
  "totp.offDescr":
    "Off. Add a second factor (a 6-digit code from an authenticator app) so a stolen password alone cannot sign in. Recommended for farm owners.",
  "totp.enable": "Enable two-factor…",
  "totp.enableIntro":
    "A second factor protects your account even if someone learns your password. Confirm your current password to start.",
  "totp.currentPassword": "Current password",
  "totp.startEnrollment": "Start enrollment",
  "totp.starting": "Starting…",
  "totp.enrollLinkHint":
    "Add this secret to your authenticator app (Google Authenticator, Authy, …). On a phone, tapping the link opens the app directly. Then enter the current code to activate.",
  "totp.activate": "Activate",
  "totp.activating": "Activating…",
  "totp.disable": "Disable two-factor…",
  "totp.disableConfirm": "Disable two-factor",
  "totp.disabling": "Disabling…",
  "totp.networkError": "Network error — try again.",
  "totp.enabledToast": "Two-factor authentication is on",
  "totp.disabledToast": "Two-factor authentication is off",
  "totp.recoveryTitle": "Recovery codes",
  "totp.recoveryShownOnce":
    "Shown only once — copy or print them now. Each code unlocks your account a single time if your authenticator is lost, and there is no email reset.",
  "totp.recoveryCopy": "Copy codes",
  "totp.recoveryCopied": "Recovery codes copied",
  "totp.recoveryPrint": "Print codes",
  "totp.recoveryRegenerate": "Regenerate recovery codes…",
  "totp.regenIntro":
    "Re-mints all recovery codes and revokes every old one. Requires your password and a current authenticator code.",
  "totp.regenConfirm": "Regenerate codes",
  "totp.regenBusy": "Regenerating…",

  "login.invalidCredentials": "Invalid email or password.",
  "login.networkError":
    "Network is weak — please check your connection and try again.",
  "login.forgotPassword": "Forgot password?",
  "login.forgotTitle": "Forgot password?",
  "login.forgotBody":
    "Worker passwords are reset by the farm owner from the farm's Team page. If you are the farm owner, contact your farm operator or support — there is no self-service email recovery yet.",

  // ---------- register ----------
  "register.networkError":
    "Network is weak — please check your connection and try again.",

  // ---------- generated duty titles (taskGen) ----------
  // The backend attaches `title_key`/`title_args` to auto-generated tasks so
  // the worker's language, not the server, renders the title. The 40 keys
  // below are the final contract (audit_reports/2026-09-14/
  // task_title_keys.md — breeding/kidding/cadence/quarantine/finance
  // services); a missing or unknown key falls back to the payload's own
  // English `title`. `{month}` args arrive as English month names and resolve
  // through the taskGen.month.* keys; `*_date` args are ISO and render
  // through the locale-aware formatDate. `{bucket}` is a pen code that renders
  // through enumLabel (frontend-01: no raw pen codes in titles); the duties
  // that name a fixed destination pen get it from the renderer when the
  // payload carries none (lib/task-title.ts DESTINATION_BUCKETS).
  "taskGen.pregnancy_check": "Pregnancy check: {tag} (bred {breeding_date})",
  // breeding-04: the next check after a scan that could not tell.
  "taskGen.pregnancy_recheck":
    "Pregnancy check again: {tag} (bred {breeding_date}; last scan not sure)",
  "taskGen.return_to_heat_watch":
    "Return-to-heat watch: {tag} — days 18–21 post-service; a standing heat means the service failed; record the observation early",
  "taskGen.pre_kidding_vaccine": "Pre-kidding ET+TT vaccine: {tag}",
  "taskGen.pre_kidding_vaccine_booster": "Pre-kidding ET+TT vaccine booster: {tag}",
  // health-fu-03: rendered after a pre-kidding ET + TT duty's title when a
  // batch ET + TT step that will dose her falls within 14 days of it, or when
  // the doe had an ET dose in the 14 days before it.
  "taskGen.pre_kidding_vaccine_batch_et": " (her batch's ET + Tetanus is due {date}: give one dose)",
  "taskGen.pre_kidding_vaccine_recent_et": " (had ET on {date}: ask the vet first)",
  // health-fu-03: the vet's check of an ET dose recorded as already given
  // within 14 days of another ET dose, without the vet's order.
  "taskGen.et_repeat_vet_check":
    "Vet check: {tag} had an ET dose on {dose_date} not ordered by the vet, within 14 days of the ET dose on {other_date}",
  "taskGen.move_to_delivery": "Move {tag} to {bucket} (kidding in ~2 weeks)",
  "taskGen.move_to_pregnancy_late":
    "Move {tag} to {bucket} (gestation day 100 — ration step-up)",
  "taskGen.birthing_kit_check":
    "Birthing kit check: {tag} due {kidding_date} — 7% iodine+cup, towels, disinfected scissors, lubricant, gloves, lamp, thermometer, tube+syringe, colostrum+electrolytes, weigh sling, ear tags+applicator",
  "taskGen.kidding_watch":
    "Kidding watch: {tag} (due {kidding_date}) — check udder fill, tail-head ligaments, vulva discharge",
  "taskGen.kidding_watch_due":
    "Kidding watch: {tag} (due {kidding_date}) — labor watch through the night; assist after 30 min straining w/o progress; call vet if 15–20 min unresolved",
  "taskGen.kidding_due": "Kidding due: {tag}",
  "taskGen.wean_kids": "Wean kids of {tag}; doe → {bucket}",
  "taskGen.move_to_resting": "Move {tag} to {bucket} after postpartum recovery",
  "taskGen.post_kidding_dam_check":
    "Post-kidding dam check: {tag} — placenta passed? udder/mastitis check, warm water, light feed, clean hindquarters",
  "taskGen.kidding_stall_cleanout":
    "Clean & disinfect kidding stall: {tag} — remove soiled bedding, disinfect, re-bed dry",
  "taskGen.kid_support": "Kid support: bottle-feed / colostrum replacer for {tag}'s litter",
  // kidding-litter-and-colostrum (register LITTER-CHECKS): the two litter
  // checks state the decided rules. A litter in the window of another
  // litter's confirmed coccidiosis, this year or last, and still young enough
  // for toltrazuril (title_args.toltrazuril) renders the _problem_window
  // variant: toltrazuril 20 mg/kg once at day 28 for each kid up to 6 weeks
  // and 20 kg not yet treated; amprolium for a scouring kid given none.
  "taskGen.kid_coccidiosis_check":
    "Kid coccidiosis check: {tag}'s litter at 4 weeks — pooled kid dung for oocysts; watery/bloody scours: coccidiosis drug + fluids today; 5,000+/g, no scours: new bedding, recount in 7 days",
  "taskGen.kid_coccidiosis_check_problem_window":
    "Kid coccidiosis check: {tag}'s litter at 4 weeks — problem window: toltrazuril 20 mg/kg once, kids to 6 weeks/20 kg not yet treated; pooled dung; scours: fluids, amprolium if no toltrazuril",
  "taskGen.kid_weaning_parasite_check":
    "Weaning parasite check: {tag}'s kids — FAMACHA every kid, pooled dung sample for worm eggs and coccidia; 400+ eggs/g: deworm every kid, else only FAMACHA 3+; coccidia as at 4 weeks",
  // kidding-litter-and-colostrum (register Q6): a kid without colostral ET
  // protection gets ET at 7 days old ({tag} is the kid, {dam_tag} its dam),
  // and, while still in quarantine on the booster's date, its booster as a
  // duty of its own.
  "taskGen.kid_early_et":
    "Early ET for a kid without colostral protection: {tag} ({dam_tag}'s litter), 7 days old — 2 ml under the skin; booster dated 28 days later",
  "taskGen.kid_early_et_booster":
    "Early ET booster for a kid in quarantine: {tag} ({dam_tag}'s litter), first dose {dose_date} — 2 ml under the skin",
  // kidding-litter-and-colostrum (register Q4, H06-PARTIAL): the dose a dam
  // owes after kidding, at the first 1st/15th session from kidding + 14; her
  // tetanus when her pre-kidding dose, or her answer to her ET + TT after
  // kidding, gave ET without it.
  "taskGen.post_kidding_et_tt":
    "ET + TT after kidding: {tag} — her ET course is not complete: one ET + TT dose, 2 ml under the skin",
  "taskGen.post_kidding_tt":
    "Tetanus (TT) after kidding: {tag} — she had ET without tetanus: tetanus toxoid if in stock, else her next ET + TT",
  // kidding-litter-and-colostrum (register Q14): a dam left with no live kid,
  // one duty a day for 14 days.
  "taskGen.dry_off_udder_check":
    "Drying-off udder check: {tag}, day {day} of {days} — no kid suckles her: feel both halves for warmth, hardness or swelling, look for clots; any of these: tell the vet today",
  "taskGen.rebreed": "Re-breed {tag} (resting complete — flush window done)",
  // The whole-herd vaccination rounds leave young kids to the kids' rounds
  // (health-03), so their titles say to dose the listed animals only.
  "taskGen.fmd_vaccination_round":
    "FMD vaccination round ({month} {year}) — listed animals only (young kids get it in the kids' rounds); close via a bucket/batch vaccine health event",
  // herd-vaccines-01-cadence (register Q17, CAL-GOAT-POX, CAL-ET-HS): PPR and
  // Goat Pox on 15 December; the 1 May round asks ET only (key kept); a
  // farm's first PPR and Goat Pox rounds at its 1st and 15th sessions until
  // its first 15 December round. Each equals the backend's English title.
  "taskGen.ppr_vaccination_round":
    "PPR round ({month} {year}) — listed animals only (young kids get it in the kids' rounds)",
  "taskGen.et_hs_premonsoon_round":
    "ET pre-monsoon round ({year}) — listed animals only (young kids get it in the kids' rounds); finish by 31 May",
  "taskGen.goat_pox_round":
    "Goat Pox round ({month} {year}) — listed animals only (young kids get it in the kids' rounds)",
  "taskGen.ppr_first_round":
    "First PPR round ({session}) — listed animals only (young kids get it in the kids' rounds); next: 15 December",
  "taskGen.goat_pox_first_round":
    "First Goat Pox round ({session}) — listed animals only (young kids get it in the kids' rounds); next: 15 December",
  "taskGen.ccpp_round": "CCPP round ({year})",
  // The kids' and booster rounds of one month share the kids' pens (a kid
  // dosed by the kids' round has "had one" dose the next day), so they also
  // name who to dose.
  "taskGen.young_stock_first_dose_round":
    "Kids' first vaccinations at {age_months} months ({month} {year}): {components} — listed kids only (younger kids get theirs in a later month's round)",
  // dated-repeats-and-young-stock-guards: the booster round also lists the
  // dated repeats (its key kept), and the kids' second PPR and goat pox dose.
  "taskGen.young_stock_booster_round":
    "Booster and repeat round ({month} {year}): {components} — listed animals only (their second dose or a dated repeat is due; animals first dosed in the last few weeks are not due yet)",
  "taskGen.young_stock_second_dose_round":
    "Kids' second PPR and goat pox at {age_months} months ({month} {year}): {components} — listed kids only (first dosed young; a kid missing one of them gets its first dose)",
  // hfu-02: issued by a purchase batch's release for the vaccines the herd
  // had while the batch was in quarantine (CCPP, HS); lists that batch only.
  "taskGen.quarantine_release_catch_up_round":
    "Catch-up after quarantine (batch #{batch_id}): {components} — the herd had this vaccine while the batch was in quarantine; listed animals only",
  // hfu-09: issued by a voided health record for the vaccines its animals
  // now owe; lists those animals only.
  "taskGen.health_record_void_catch_up_round":
    "Catch-up after a voided record: {components} — listed animals only",
  // health-08-worm-checks: worm checks, not calendar drenches (1 June,
  // 1 August, 1 October every pen; 1 February the pre-kidding pens), and the
  // kid-pen count on the 15th before the kids' 4-month vaccines.
  "taskGen.deworming_round":
    "Worm check ({month} {year}) — FAMACHA and Five Point Check, every goat from 1 month (list: 2 months+); one pooled dung sample per pen; deworm only by the rules: kid pens by the 3rd, all by the 5th",
  "taskGen.prekidding_worm_check":
    "Pre-kidding worm check ({month} {year}) — late-pregnant, kidding, nursing and kid pens: FAMACHA, one pooled dung sample per pen; deworm at 200 eggs/g (kid pens 400): kid pens by the 3rd, all by the 5th",
  "taskGen.kid_pen_worm_count":
    "Kid-pen worm count ({month} {year}) — FAMACHA and one pooled dung sample per kid pen; deworm a pen at 400 eggs/g or more, at least 7 days before next month's 4-month vaccines",
  "taskGen.hoof_trimming_round": "Hoof trimming round (6-monthly) — trim all ages, heel to toe",
  "taskGen.ectoparasite_spray_round":
    "Ectoparasite spray/dip round (Butox/deltamethrin) — never heavily pregnant does",
  // health-08-worm-checks: 1 February and 1 October, in place of the 182-day spray round.
  "taskGen.ectoparasite_check_round":
    "External parasite check ({month} {year}) — check every goat for ticks, lice and mange; pyrethroid only on infested goats + pen-mates, dry mild 9-11 am, not sick/thirsty; late-pregnant does: spot only",
  // medicine-fu-01: the check in the farm's tick state, the recheck and its follow-ups, and the vet's prescription review.
  "taskGen.ectoparasite_check_round_amitraz": "External parasite check ({month} {year}) — check every goat for ticks, lice and mange; amitraz only on infested goats + pen-mates, dry mild 9-11 am, not sick/thirsty; late-pregnant does: spot only",
  "taskGen.ectoparasite_check_round_vet": "External parasite check ({month} {year}) — check every goat for ticks, lice and mange; vet's drug only on infested goats + pen-mates, dry mild 9-11 am, not sick/thirsty; late-pregnant does: spot only",
  "taskGen.tick_recheck": "Tick recheck ({pen}): count the live adult ticks again on {tags}, between {from_date} and {to_date}",
  "taskGen.tick_recheck_uncounted": "Tick recheck ({pen}): count the live adult ticks on the 5 goats with the most ticks, between {from_date} and {to_date}",
  "taskGen.tick_retreat": "Re-treat {pen} for ticks now: ticks survived {failed} on {date}; use {next} by its label, test-dip 5 to 10 goats first and count before you treat",
  "taskGen.tick_next.PYRETHROID": "a pyrethroid from the farm's list",
  "taskGen.tick_next.AMITRAZ": "amitraz",
  "taskGen.tick_next.VET": "the drug the vet names",
  "taskGen.buy_tick_drug": "Buy amitraz and add it on the Medicines page: ticks survived {failed} on this farm on {date}",
  "taskGen.prescription_review": "Prescription review: {drugs} given on {dose_date} to {tags} with no vet's prescription recorded",
  "taskGen.shed_disinfection_round":
    "Shed disinfection round — disinfect + lime; extra attention to kidding pens",
  "taskGen.monthly_weighing_round": "Monthly weighing round — record weights; grow-out buckets first",
  // health-08-worm-checks: every 14 days; every goat from 1 month in June to
  // October, from 2 months in November to May (every 28 days, and the does'
  // pens every 14).
  "taskGen.famacha_round":
    "FAMACHA and Five Point Check, from 2 months: deworm 4-5, bottle jaw or body score under 2; 3 only if under 18 months, a buck, near kidding/nursing, thin, scouring; runny nose + fever: isolate, report",
  "taskGen.famacha_wet_season_round":
    "FAMACHA and Five Point Check, from 1 month: deworm 4-5, bottle jaw; 2 months+: body score under 2, 3 if under 18 months, buck, near kidding/nursing, thin, scouring; runny nose + fever: isolate, report",
  "taskGen.famacha_doe_pens_round":
    "FAMACHA and Five Point Check, late-pregnant, kidding and nursing pens, 2 months+: deworm 3-5, bottle jaw or body score under 2, no levamisole near kidding; runny nose + fever: isolate, report",
  "taskGen.morning_feed_routine":
    "Morning routine: sweep bunks before the 6:30 AM feeding",
  "taskGen.daily_water_check": "Water check: check and refill all water troughs",
  "taskGen.feed_reorder": "Reorder {ingredient}: {qty_on_hand} kg on hand (reorder level {reorder_level} kg)",
  // feeding-05: the one grouped reminder (Farm Manager); _one when count is 1.
  "taskGen.feed_reorder_group": "Buy feed: {count} items below their alert level",
  "taskGen.feed_reorder_group_one": "Buy feed: {count} item below its alert level",
  "taskGen.buck_rotation":
    "Rotate/replace buck {tag} — {age_months} months old (inbreeding management)",
  "taskGen.insurance_renewal": "Insurance renewal due: policy {policy_number}",
  // quarantine-v2: a purchase batch's protocol steps (backend models/helpers
  // QUARANTINE_STEPS). Every batch gets the same scheduled steps, so each
  // renders behind its batch label (lib/task-title.ts BATCH_DUTY_KEYS): the
  // batch is what tells one group's day from another's. Same prefix as the
  // backend's English title. A goat-list step names its goats ({tags}).
  "tasks.batchDutyTitle": "[Batch #{batch_id}] {title}",
  "taskGen.quarantine_arrival_inspection":
    "Day 1: once they have drunk and rested in shade — every goat's temperature, weight, eyelid (FAMACHA), body score and age by teeth; skin, ears, legs, udder or scrotum (pull ticks with gloves), lips, lumps, testicles and feet; then the 10% zinc sulfate footbath (5-10 minutes, then 1 hour on a dry floor); handle quarantine animals LAST (their own boots and tools)",
  // After the arrival check's text: a journey over 6 hours in April-June.
  "taskGen.quarantine_arrival_long_hot_journey": " — a long hot journey: the vet checks the batch on days 4 and 11",
  "taskGen.quarantine_dung_sample":
    "Day 1: before any drench, one pooled dung sample from 10 goats (every goat if fewer; note the tags) for worm, fluke and coccidia eggs; quarantine dung goes to its own heap",
  "taskGen.quarantine_rest":
    "Days 1–3: rest — stover to appetite, electrolyte or jaggery water; feed what the feeding plan shows",
  // feeding-fu-05: after the rest duty's title, the does recorded there late
  // in pregnancy ({tags}, the duty's title_args.late_pregnant_tags).
  "taskGen.quarantine_rest_late_pregnant": " — late pregnant: {tags}; ask the vet about concentrate",
  "taskGen.quarantine_deworm":
    "Day 4: quarantine drench by each goat's own weight, by mouth, one drug after another, never mixed, no fasting: fenbendazole, levamisole, ivermectin, closantel (leave out a drug the app marks for a goat; no levamisole for a doe whose udder is filling)",
  "taskGen.quarantine_et_dose1":
    "Day 4: ET + TT dose 1, 2 ml under the skin of the neck, in the same handling as the drench",
  "taskGen.quarantine_liver_tonic": "Days 5–9: liver tonic in water + Vitamin AD3E injection",
  "taskGen.quarantine_ppr_vaccine":
    "Day 11: PPR vaccine (live), 1 ml under the skin, for the goats listed — fitness check first; the vet supervises",
  "taskGen.quarantine_goat_pox_vaccine":
    "Day 11: Goat Pox vaccine (live), 1 ml under the skin on the other side of the neck, for the goats listed: males and females under 3 months",
  "taskGen.quarantine_fmd_vaccine":
    "Day 11: FMD dose 1 (killed), 1 ml deep in the neck muscle, for the goats listed — only a fever or a sick goat waits",
  "taskGen.quarantine_dung_counts":
    "Day 18: a dung sample from each goat drenched 14 or more days ago, in her own numbered pot, to the lab for a worm egg count",
  "taskGen.quarantine_hs_vaccine": "Day 18: HS dose 1 (killed), 1 ml under the skin, for the goats listed",
  "taskGen.quarantine_et_booster":
    "Day 25: ET + TT booster, 2 ml under the skin, for the goats listed (their first dose is 14 or more days old)",
  "taskGen.quarantine_vet_visit":
    "Day 30: vet visit — brucellosis blood test of every female 6 months+ and breeding male; scan every female 3 months+; eyelid and body score; check the males are still penned apart",
  "taskGen.quarantine_fmd_booster":
    "Day 39: FMD booster, 1 ml deep in the neck muscle, for the goats listed (their first dose is 21 or more days old)",
  "taskGen.quarantine_hs_booster": "Day 39: HS dose 2 (killed), 1 ml under the skin, for the goats listed",
  // Created by a result: the fluke drench and the re-drench.
  "taskGen.quarantine_fluke_drench":
    "Fluke drench: triclabendazole by mouth, by each goat's own weight, for the goats listed — no vaccine today",
  "taskGen.quarantine_redrench":
    "Re-drench after a failed worm count: the four drugs again by each goat's own weight, one after another (oral moxidectin for ivermectin if you have it; no levamisole for a doe whose udder is filling)",
  // Goat lists: the catch-ups the plan books, the drench of a goat that could
  // not drink, and the follow-up of a one-vaccine ET + TT record.
  "taskGen.quarantine_drench_catch_up":
    "Quarantine drench catch-up (the four drugs by each goat's weight, by mouth; no levamisole for a doe whose udder is filling): {tags}",
  "taskGen.quarantine_catch_up_ppr": "PPR catch-up in quarantine (live, 1 ml under the skin): {tags}",
  "taskGen.quarantine_catch_up_goat_pox":
    "Goat Pox catch-up in quarantine (live, 1 ml under the skin, other side of the neck): {tags}",
  "taskGen.quarantine_catch_up_fmd": "FMD dose 1 catch-up in quarantine (1 ml deep in the neck muscle): {tags}",
  "taskGen.quarantine_catch_up_fmd_booster":
    "FMD booster catch-up in quarantine (1 ml deep in the neck muscle): {tags}",
  "taskGen.quarantine_catch_up_et": "ET + TT dose 1 catch-up in quarantine (2 ml under the skin): {tags}",
  "taskGen.quarantine_catch_up_et_booster":
    "ET + TT booster catch-up in quarantine (2 ml under the skin): {tags}",
  "taskGen.quarantine_catch_up_hs": "HS catch-up in quarantine (1 ml under the skin): {tags}",
  "taskGen.quarantine_tt_follow_up":
    "Tetanus (TT) follow-up in quarantine (her last dose had no tetanus): {tags}",
  "taskGen.quarantine_et_follow_up": "ET follow-up in quarantine (her last dose had no ET): {tags}",
  // The vet's looks: a goat not drinking on two drench days, and a dose no
  // handling day in quarantine can give.
  "taskGen.quarantine_not_drinking_vet":
    "Vet: {tag} in quarantine has not drunk on two drench days — a hospital-pen case: see her today; she is drenched once she drinks",
  "taskGen.quarantine_unplanned_dose_vet":
    "Vet: {tag} in quarantine owes {programmes} and no handling day by {last_date} can give it — decide her doses",
  "taskGen.quarantine_release": "Day 45: 10% zinc sulfate footbath → release to the {bucket} pen",
  // animals-01 / UI decision 7: bought males leave quarantine for Male kids,
  // never the doelings' Foundation pen. The _males key is a male batch's
  // release; _mixed renders a batch with both sexes in quarantine (from the
  // duty's destinations, lib/task-title.ts).
  "taskGen.quarantine_release_males": "Day 45: 10% zinc sulfate footbath → release to the Male kids pen",
  "taskGen.quarantine_release_mixed":
    "Day 45: 10% zinc sulfate footbath → females to the {female_bucket} pen, males to the {male_bucket} pen",
  // animals-fu-01: after the pens, the goats the release places elsewhere (a
  // doe bought in kid by gestation day, a dam that kidded in quarantine and
  // her kids in Recovery). {list} is "B12-02 → Delivery, K-7 → Recovery":
  // every goat placed elsewhere, so the crew pens each one where it says.
  "taskGen.quarantine_release_exceptions": "; except: {list}",
  // Localized month names for calendar-round titles ({month} args 1–12).
  "taskGen.month.1": "January",
  "taskGen.month.2": "February",
  "taskGen.month.3": "March",
  "taskGen.month.4": "April",
  "taskGen.month.5": "May",
  "taskGen.month.6": "June",
  "taskGen.month.7": "July",
  "taskGen.month.8": "August",
  "taskGen.month.9": "September",
  "taskGen.month.10": "October",
  "taskGen.month.11": "November",
  "taskGen.month.12": "December",
  // Programme names in a duty's {components} list (young-stock rounds) and
  // on the herd-round panel, keyed by the seeded vaccine template.
  "taskGen.programme.fmd": "FMD",
  "taskGen.programme.ppr": "PPR",
  "taskGen.programme.goat_pox": "Goat Pox",
  "taskGen.programme.et": "Enterotoxaemia (ET)",
  "taskGen.programme.hs": "Haemorrhagic Septicaemia (HS)",
  "taskGen.programme.ccpp": "CCPP",
  "taskGen.programme.deworming": "Deworming",
  // hfu-09: every seeded programme has a label (a void can name any of them).
  "taskGen.programme.tt": "Tetanus (TT)",
  "taskGen.programme.pre_kidding": "ET + TT pre-kidding",
  "taskGen.programme.black_quarter": "Black Quarter",
  "taskGen.programme.johnes": "Johne's Disease",
  "taskGen.programme.anthrax": "Anthrax",
  "taskGen.programme.anti_coccidial": "Anti-coccidial drench",
  // quarantine-v2: a quarantine goat's owed course boosters (the vet duty's
  // {programmes}, services/quarantine_plan PLAN_ORDER).
  "taskGen.programme.et_booster": "ET booster",
  "taskGen.programme.fmd_booster": "FMD booster",

  // ---------- auth (login / register / brand panel) ----------
  "auth.welcomeBack": "Welcome back",
  "auth.signInSubtitle": "Sign in to your account",
  "auth.email": "Email",
  "auth.password": "Password",
  "auth.signIn": "Sign in",
  "auth.signingIn": "Signing in…",
  "auth.noAccount": "No account?",
  "auth.registerLink": "Register",
  "auth.emailInvalid": "Enter a valid email address",
  "auth.emailTooLong": "Email must be at most 254 characters",
  "auth.passwordRequired": "Password is required",
  "auth.passwordTooLong": "Password must be at most 128 characters",
  "auth.passwordTooShort": "Password must be at least 12 characters",
  "auth.passwordHint": "At least 12 characters.",
  "auth.createTitle": "Create your account",
  "auth.createSubtitle": "Start managing your herd in minutes",
  "auth.nameOptional": "Name (optional)",
  "auth.creatingAccount": "Creating account…",
  "auth.createAccount": "Create account",
  "auth.haveAccount": "Already have an account?",
  "auth.brandTitleLine1": "Herd management,",
  "auth.brandTitleLine2": "simplified.",
  "auth.brandTagline":
    "Run a healthier, more profitable farm — from the first tag to the final sale.",
  "auth.featureRecordsTitle": "Complete herd records",
  "auth.featureRecordsDesc": "Track every animal, tag and lineage in one place.",
  "auth.featureHealthTitle": "Proactive health care",
  "auth.featureHealthDesc": "Stay ahead of vaccinations, treatments and checkups.",
  "auth.featureInsightsTitle": "Insights that pay off",
  "auth.featureInsightsDesc": "Breeding, kidding and finance reports at a glance.",
  "auth.brandFoot": "For Osmanabadi goat herds across Telangana.",

  // ---------- app shell ----------
  "shell.skipToContent": "Skip to content",
  "shell.tagline": "Goat farm management",
  // Brand-link fallback: with no permitted module (or while permissions are unknown)
  // the link still goes somewhere safe, but its accessible label must not promise a
  // page.
  "shell.brandLinkFallback": "access status",
  "shell.passwordChangeNotice":
    "This password was set by the farm owner — change it (Account → Change password) before continuing. Farm pages and actions stay blocked until you do.",

  // ---------- browser tab titles (app shell) ----------
  "doc.title.app": "Livestock farm management",
  "doc.title.login": "Sign in",
  "doc.title.register": "Create account",
  "doc.title.farmSelect": "Choose farm",
  "doc.title.worker": "Worker duties",
  "doc.title.workerLogin": "Worker sign in",
  "doc.title.workerOffline": "Offline shift",
  "doc.title.dashboard": "Dashboard",
  "doc.title.owner": "All farms",
  "doc.title.addAnimal": "Add animal",
  "doc.title.animal": "Animal",
  "doc.title.animals": "Animals",
  "doc.title.buckets": "Buckets",
  "doc.title.ultrasound": "Ultrasound",
  "doc.title.breeding": "Breeding",
  "doc.title.recordBirth": "Record birth",
  "doc.title.births": "Kidding",
  "doc.title.addHealthEvent": "Add health event",
  "doc.title.vaccinationSchedule": "Vaccination schedule",
  "doc.title.health": "Health",
  "doc.title.screening": "Photo screening",
  "doc.title.feedInventory": "Feed inventory",
  "doc.title.feedRecipes": "Feed recipes",
  "doc.title.feeding": "Feeding",
  "doc.title.purchases": "Purchases",
  "doc.title.tasks": "Tasks",
  "doc.title.finance": "Finance",
  "doc.title.insurance": "Insurance",
  "doc.title.planner": "Planner",
  "doc.title.simulation": "Simulation",
  "doc.title.opsSimulation": "Ops Simulation",
  "doc.title.reports": "Reports",
  "doc.title.team": "Team",
  "doc.title.noAccess": "No access",

  // ---------- health event log ----------
  // Meat-goat food safety: a drug withdrawal blocks slaughter/sale, not milk.
  "health.notForSaleUntil": "Not for sale until {date}",

  // ---------- health event record dialog ----------
  // The most worker-facing form in the app: every label, placeholder, helper
  // line, button state and client-side validation message lives here so the
  // dialog renders fully in Telugu.
  "health.form.title": "Add health event",
  "health.form.applyTo": "Apply to",
  "health.form.scopeAnimal": "Single animal",
  "health.form.scopeBucket": "Whole bucket",
  "health.form.scopeBatch": "Purchase batch",
  "health.form.herdRoundScopeHint":
    "Record each required component for the declared animals in this pen. The herd duty completes when all targets are covered or explicitly excluded.",
  // health-08-worm-checks round 3: a linked worm check's scope hint, in place
  // of the general one ("record ... for the declared animals in this pen").
  // Round 4: each pen only once its egg count is back from the lab; a goat
  // dewormed before then is recorded on the goat itself.
  "health.form.herdRoundScopeHintWormCheck":
    "A worm check is recorded pen by pen, each pen only once its egg count is back from the lab: a pen's record writes a deworming for every goat its review lists, so first exclude, in the Herd round progress panel above, each goat you checked and will not deworm (an exclusion cannot be undone). Before a pen's count is back, record a goat dewormed on the check day on the goat itself: set Linked duty to none, then pick Single animal. The check completes when every listed goat is dewormed or excluded.",
  "health.form.animalLabel": "Animal *",
  "health.form.animalPlaceholder": "Pick an animal",
  "health.form.animalPickerTitle": "Choose an animal for this health event",
  "health.form.bucketLabel": "Bucket *",
  "health.form.bucketPlaceholder": "Pick a bucket",
  "health.form.batchLabel": "Purchase batch *",
  "health.form.batchPlaceholder": "Pick a batch",
  "health.form.batchPickerTitle": "Choose a purchase batch for this health event",
  "health.form.reviewedSnapshotOne": "Reviewed target snapshot: {count} active animal",
  "health.form.reviewedSnapshotMany": "Reviewed target snapshot: {count} active animals",
  "health.form.reviewedExplainer":
    "Confirming records only the reviewed IDs. An animal that joins an unlinked scope afterward is not silently added; if a reviewed animal leaves the scope (or a linked batch no longer matches exactly), the server rejects the write and requires a fresh review.",
  "health.form.reviewedListLabel": "Reviewed target animals",
  // Age line in the bulk-review target list.
  "health.form.reviewedAgeMonths": "{count} mo",
  "health.form.reviewedEmptyTitle": "No active animals are in this reviewed target.",
  "health.form.reviewedEmptyDescription":
    "Pick a different target above — recording this one would save nothing.",
  "health.form.reviewIds": "Review exact animal IDs",
  "health.form.reviewIdsEmptyTitle": "No active animal IDs were returned.",
  "health.form.reviewIdsEmptyDescription":
    "The reviewed snapshot is empty — choose a different target above.",
  // A herd round's pen reviewed and recorded set by set (health-05): one
  // review carries at most 250 animals. {component} is the round component,
  // {bucket} the pen's label.
  "health.form.chunkProgress":
    "Reviewing {count} of the {total} animals on this round's list in {bucket} that still need {component}. Record this set, then review the next one.",
  "health.form.chunkProgressOpen":
    "Reviewing {count} of the animals on this round's list in {bucket} that still need {component}; more remain after this set. Record this set, then review the next one.",
  "health.form.chunkRecordedNote":
    "Saved for {count} animals. More animals on this round's list in {bucket} still need {component}: review the next set.",
  "health.form.chunkCostCleared":
    "The cost box is empty again: enter only the next set's cost, so the cost already saved is not booked twice.",
  // hfu-12: the next review of a herd round's pen found nobody left (the
  // server's 400): this pen is done for the component. {component} is the
  // round component, {bucket} the pen's label.
  "health.form.chunkPenFinished":
    "No animal on this round's list in {bucket} still needs {component}: this pen is done for it.",
  // hfu-12: the next review was refused because the round's duty is no
  // longer pending (409).
  "health.form.roundAlreadyFinished": "This pen's round is already finished.",
  // An unlinked pen treatment recorded in sets (hfu-10): tracked by its type,
  // date and product, so the animals already recorded with it that day drop
  // out of the next review. {product} is the product name as typed, {date}
  // the event date, {bucket} the pen's label.
  "health.form.penSetProgress":
    "Reviewing {count} of the {total} animals in {bucket} not yet recorded for {product} on {date}. Record this set, then review the next one.",
  "health.form.penSetProgressOpen":
    "Reviewing {count} of the animals in {bucket} not yet recorded for {product} on {date}; more remain after this set.",
  "health.form.penSetRecordedNote":
    "Saved for {count} animals. More animals in {bucket} are not yet recorded for {product}: review the next set.",
  "health.form.alreadyRecordedLeftOut":
    "{count} animals here already have {product} recorded for {date} and are left out.",
  "health.form.alreadyRecordedLeftOutOne":
    "{count} animal here already has {product} recorded for {date} and is left out.",
  "health.form.alreadyRecordedLeftOutOpen":
    "Animals here that already have {product} recorded for {date} are left out.",
  // health-fu-02: a pen-set review listing animals that already have the
  // product recorded within 7 days of its date (a set continued another
  // day), or another product the same day (set 2 typed another way).
  "health.form.recentDoseWarning":
    "{count} of these animals already have {product} recorded on {date}. If you are finishing that treatment, set the date to {date}. Dose them again only if the vet ordered a repeat.",
  "health.form.recentDoseWarningOne":
    "{count} of these animals already has {product} recorded on {date}. If you are finishing that treatment, set the date to {date}. Dose it again only if the vet ordered a repeat.",
  "health.form.recentDoseRow": "had {product} on {date}",
  "health.form.useRecentDate": "Use {date}",
  "health.form.useRecentDateHint":
    "This set is then saved under {date}. The form then asks when the doses were given, so the withdrawal counts from that day.",
  "health.form.recentDoseAck": "The vet ordered this repeat (or the next dose of a course)",
  "health.form.otherProductSameDay":
    "{count} of these animals have {other} recorded for {date}. If it is the same medicine, type that name so they drop out.",
  "health.form.otherProductSameDayOne":
    "{count} of these animals has {other} recorded for {date}. If it is the same medicine, type that name so it drops out.",
  "health.form.nothingLeft":
    "Nothing left to record: every animal here already has {product} recorded for {date}.",
  "health.form.alreadyDosedLeftOut": "{tag} already had {component} on {date}: left out of this record.",
  "health.form.alreadyDosedMarked":
    "{tag} already had {component} on {date}; this duty also gives Tetanus. Ask the vet before dosing it.",
  "health.form.alreadyDosedAll":
    "Every animal of this batch already had {component}. Confirming closes this duty without a new record; leave the cost empty.",
  "health.form.closeDutyAlreadyDosed": "Close this duty",
  // health-fu-03: closing a batch duty every animal already had writes no
  // record, so nothing typed below the review is kept.
  "health.form.closeSavesNothing": "Nothing typed below is saved: this only closes the duty.",
  // health-fu-03: a second ET-giving dose within 14 days of another (the
  // herd's ET, the quarantine's ET + TT steps, the pre-kidding ET + TT)
  // is saved only with this box ticked.
  "health.form.etRepeatAck": "The vet ordered another ET dose",
  // health-fu-03: the honest other answer: the dose was given already, and
  // no vet ordered it. The record is saved as given and the vet gets a
  // check duty (taskGen.et_repeat_vet_check).
  "health.form.etRepeatGiven": "Already given, not on the vet's order: save it and ask the vet to check",
  // health-fu-03: a pregnant doe's row on a dosing list (the batch duty
  // review, a herd round's panel and pen review). {day} is her gestation day
  // on the dose day, {date} her pending pre-kidding ET + TT duty's date or
  // the date of the dose she already had.
  // health-07 (register H07-VALUES): the farm's drug in its place, and the
  // same mark on a female in the breeding pen with no pregnancy recorded.
  "health.review.pregnantNoBenzimidazole":
    "Pregnant (day {day}): no albendazole for this doe. Give fenbendazole in its place, always with the farm's second dewormer (closantel or levamisole); never fenbendazole alone.",
  "health.review.breedingNoAlbendazole":
    "In the breeding pen, she may be in kid: no albendazole for this doe. Give fenbendazole in its place, always with the farm's second dewormer (closantel or levamisole); never fenbendazole alone.",
  "health.review.pregnantLiveVaccine": "Pregnant (day {day}): ask the vet before this live vaccine.",
  "health.review.preKiddingEtOverlap":
    "Pregnant: her pre-kidding ET + TT is due on {date}. Give one ET dose, record it once, and ask the vet which.",
  "health.review.hadPreKiddingEt": "Had pre-kidding ET + TT on {date}",
  // quarantine-v2 (I3, R8, R10): a quarantine step's review: the goats its
  // list leaves out and why, an earlier drench (kept and marked), a booster
  // step's dose from another list, and the 'not drinking' tick.
  "health.review.notListedHeading": "Not on this list today:",
  "health.review.notListedBelowAge":
    "{tag}: too young for {component} until {date}; the app lists her again once she is old enough",
  "health.review.notListedNotApplicable":
    "{tag}: not old enough for {component} before her quarantine ends ({date}); the herd rounds give it later",
  "health.review.notListedBelowDrenchAge":
    "{tag}: under 2 months, no quarantine drench today (2 months old on {date})",
  "health.review.notListedFullDrench":
    "{tag}: already had the full quarantine drench on {date}; not dosed again",
  "health.review.notListedBoosterNotDue": "{tag}: {component} booster not due until {date}",
  "health.review.notListedNoFirstDose": "{tag}: no first {component} dose yet, so no booster",
  "health.review.notListedCourseComplete": "{tag}: {component} course complete (booster given on {date})",
  "health.review.notListedOther": "{tag}: not on this list today",
  "health.review.drenchMarked":
    "{tag} was drenched on {date} since arrival; she stays on the list for the full quarantine drench",
  "health.review.drenchMarkedProduct":
    "{tag} had {product} on {date} since arrival; she stays on the list for the full quarantine drench",
  "health.review.boosterMarked": "{tag}'s {component} dose on {date} came from another list; this is her booster",
  "health.review.drenchLater": "Not drinking: drench later",
  // health-fu-03: a listed animal with an ET-giving dose within 14 days of
  // the record's date, before anyone doses ({date} is that dose's date).
  "health.review.recentEt": "Had an ET dose on {date}: no second ET dose unless the vet orders it.",
  // health-08-worm-checks (H08-GAP): a drench and a PPR, Goat Pox, FMD, HS or
  // CCPP dose of the same goat less than a week apart, either way round.
  // Only a warning: nothing is refused for it.
  "health.review.drenchGapDrench": "Dewormed on {date} ({product}): less than a week from this vaccine",
  "health.review.drenchGapDrenchNoProduct": "Dewormed on {date}: less than a week from this vaccine",
  "health.review.drenchGapVaccine": "{programme} vaccine on {date}: less than a week from this deworming",
  "health.form.drenchGapVaccineWarning":
    "{count} listed goats were dewormed less than a week from {date} (marked below). Keep at least a week between a deworming and a PPR, Goat Pox, FMD, HS or CCPP vaccine when you can. Only a warning: at a government camp, the goats the app lists are vaccinated without waiting. Never vaccinate a sick goat, or its pen while a disease hold is open; vaccinate other pens only if the AHD vet agrees.",
  "health.form.drenchGapVaccineWarningOne":
    "{count} listed goat was dewormed less than a week from {date} (marked below). Keep at least a week between a deworming and a PPR, Goat Pox, FMD, HS or CCPP vaccine when you can. Only a warning: at a government camp, the goats the app lists are vaccinated without waiting. Never vaccinate a sick goat, or its pen while a disease hold is open; vaccinate other pens only if the AHD vet agrees.",
  "health.form.drenchGapDrenchWarning":
    "{count} listed goats had a PPR, Goat Pox, FMD, HS or CCPP vaccine less than a week from {date} (marked below). Keep at least a week between those vaccines and a deworming when you can. Only a warning: a goat with eyelid score 4-5 or bottle jaw is dewormed at once.",
  "health.form.drenchGapDrenchWarningOne":
    "{count} listed goat had a PPR, Goat Pox, FMD, HS or CCPP vaccine less than a week from {date} (marked below). Keep at least a week between those vaccines and a deworming when you can. Only a warning: a goat with eyelid score 4-5 or bottle jaw is dewormed at once.",
  "health.form.drenchGapAnimalDrench":
    "This goat was dewormed on {date} ({product}). Keep at least a week between a deworming and a PPR, Goat Pox, FMD, HS or CCPP vaccine when you can. Only a warning: at a government camp, the goats the app lists are vaccinated without waiting. Never vaccinate a sick goat, or its pen while a disease hold is open; vaccinate other pens only if the AHD vet agrees.",
  "health.form.drenchGapAnimalDrenchNoProduct":
    "This goat was dewormed on {date}. Keep at least a week between a deworming and a PPR, Goat Pox, FMD, HS or CCPP vaccine when you can. Only a warning: at a government camp, the goats the app lists are vaccinated without waiting. Never vaccinate a sick goat, or its pen while a disease hold is open; vaccinate other pens only if the AHD vet agrees.",
  "health.form.drenchGapAnimalVaccine":
    "This goat had a {programme} vaccine on {date}. Keep at least a week between that vaccine and a deworming when you can. Only a warning: a goat with eyelid score 4-5 or bottle jaw is dewormed at once.",
  // herd-round-deferrals-and-spacing: the one deferral rule's lists, the
  // 'Before you vaccinate' procedure, 'Not fit today' marks and owed doses.
  "health.vaxGuide.title":
    "Before you vaccinate",
  "health.vaxGuide.step1":
    "Open the list from its duty. The goats the app leaves out today are shown under it, each with the reason and the day her dose is owed. Never give one of them a dose:",
  "health.vaxGuide.reason.diseaseHold":
    "a goat under a disease hold (no vaccine at all until it is cleared);",
  "health.vaxGuide.reason.mayBeInKid":
    "a doe that may be in kid (no goat pox, and PPR only when the list shows her);",
  "health.vaxGuide.reason.nearKidding":
    "any doe from 2 weeks before kidding to 2 weeks after (no vaccine at all);",
  "health.vaxGuide.reason.earlyPregnancy":
    "a doe served less than 42 days ago;",
  "health.vaxGuide.reason.bakridLot":
    "the Bakrid lot in the weeks before Bakrid;",
  "health.vaxGuide.reason.spacing":
    "FMD within a week of an ET, tetanus or Black Quarter dose (a kid given or listed for ET this month: FMD in next month's kids' round; a Bakrid sale male in the week before his 60 days without FMD: his FMD first, his ET a week later);",
  // quarantine-v2 (R11, R32): the quarantine drench spacing and the release day.
  "health.vaxGuide.reason.quarantineDrench":
    "in quarantine, PPR, goat pox, FMD, HS or CCPP within a week before or after a drench, or while her quarantine drench is still owed;",
  "health.vaxGuide.reason.releasedToday":
    "a goat leaving quarantine today (no vaccine on her release day);",
  "health.vaxGuide.reason.marketReady":
    "males ready for sale (no FMD);",
  // dated-repeats-and-young-stock-guards: the kids' second-dose season.
  "health.vaxGuide.reason.secondDoseSeason":
    "a second PPR or goat pox dose after a first one under 6 months, from June to September (given from 10 October);",
  "health.vaxGuide.reason.notFit":
    "a goat marked not fit in the last 2 weeks (in quarantine 1 week: after a fever or illness on a batch dose, or after an earlier failed check on a live one).",
  "health.vaxGuide.step2":
    "Pen the listed goats in the shade, in the cool of the morning (before 9-10 am in the hot months), with the vaccines in the cold box (step 5). Look at each one: eyelid colour 4 or 5 on the FAMACHA card (scored by the trained scorer), swelling under the jaw, very thin (body score under 2), dull or sick. Take the temperature of any goat that is dull, off feed, coughing, has a runny nose or eyes, or is scouring, after she has rested in the shade: 40.0 °C or more is a fever.",
  // herd-vaccines-01-cadence: the live vial and needle rules moved to step 5's
  // bullets (each handling rule has one wording).
  "health.vaxGuide.step3":
    "PPR and goat pox are live vaccines: any of these signs means no vaccine today. FMD, ET, ET + TT and other killed vaccines: only a fever or a sick goat waits.",
  "health.vaxGuide.step4":
    "Tick each such goat and tap 'Not fit today' with the signs you saw, before you record. The app keeps her off every vaccine those signs stop for 2 weeks, asks for her again at the first 1st or 15th after that, and asks the vet to examine her if she fails a second time. A goat in quarantine is asked for again on a catch-up list on a handling day instead (days 11 → 25 → 32 → 39). The same day:",
  "health.vaxGuide.step4Drench":
    "eyelid 4-5, bottle jaw or very thin: deworm her now on her own record, by the Five Point Check (a goat in the quarantine pen: tell the owner, and do not deworm her from the list);",
  "health.vaxGuide.step4Fever":
    "a fever with a runny nose, mouth sores, scours, a cough or pox spots may be PPR or goat pox: keep her apart, tell the owner at once, and give her pen no vaccine today;",
  "health.vaxGuide.step4Other":
    "any other sick goat: tell the owner or the vet the same day.",
  // herd-vaccines-01-cadence (pa-23 part 1): the order of work. Step 5 is now
  // the vaccinate step with its seven handling bullets; step 6 the leave-outs
  // after vaccinating; step 7 recording while the goats are watched for an
  // hour; step 8 the owed lists and camps (step 6 before).
  "health.vaxGuide.step5":
    "Never vaccinate a sick goat. While a disease hold is open, give her pen no vaccine (leave its list unrecorded until the hold is cleared), and vaccinate other pens only if the AHD vet agrees. Vaccinate the other listed goats:",
  "health.vaxGuide.step5Cold":
    "before you open a vial, check its expiry date and that it was kept cold; a dried PPR or goat pox vial must still pull its diluent in (if it does not, do not use it); keep FMD and ET + TT bottles cold but never frozen, with a cloth or card between them and the ice packs, and throw away a bottle that froze;",
  "health.vaxGuide.step5Live":
    "PPR and goat pox: chill the diluent in the ice box first; mix a vial with its own diluent only once the listed goats are in the pen, keep it on ice in the shade, use it within 1 hour (never after 2 hours) and throw away what is left; never put spirit or disinfectant in the syringe, on the needle or on the skin; in quarantine, give them only under the registered vet's supervision;",
  "health.vaxGuide.step5Needle":
    "one person holds the goat while the other injects; a new needle for every goat, and a new or boiled syringe for each vaccine (never two vaccines in one syringe); never push a used needle back into a bottle or put its cap back on by hand;",
  "health.vaxGuide.step5Site":
    "in the neck only, through clean dry skin: under the skin high on the side of the neck; FMD deep into the neck muscle in front of the shoulder, a hand's width from any other injection; a goat on both the PPR and the goat pox list gets both in one handling, on opposite sides of the neck, and a goat on one list gets only that vaccine (a doe in kid may be on the PPR list, never on the goat pox list); a vaccine only the AHD team or the vet gives (anthrax) goes where its label says;",
  "health.vaxGuide.step5Dose":
    "the label's dose once, never doubled: FMD or ET + TT that spilled or leaked out is given again in full; PPR or goat pox is given again only if none of it went in (it sprayed out before the needle was under the skin, or the goat pulled free before you pressed), and once any went under the skin never inject her a second time: record her once and tell the vet;",
  "health.vaxGuide.step5Sharps":
    "each used needle straight into the sharps box (a closed hard box), never onto the floor, into the straw or the bin; empty vials and leftover mixed vaccine go in a closed bag, never onto the ground; take the full box and the bag to the vet hospital;",
  "health.vaxGuide.step5NeedleStick":
    "a needle prick on yourself: wash it at once with soap and water; after an oil vaccine (the FMD oil vaccine, or any label that says oil) stop work and go to a doctor at once, even for a tiny prick, with the vaccine's label, and go back if the pain lasts more than 12 hours.",
  "health.vaxGuide.step6":
    "Before you record, leave out, with the reason, every listed goat you did not vaccinate (not found, tag unreadable, ran off before her dose): the app asks for her at the next 1st or 15th (a goat in quarantine: on a catch-up list on the batch's next handling day).",
  "health.vaxGuide.step7":
    "Record the list, with the vaccine you used (for ET, the ET + TT vaccine), its batch number and expiry date, while you watch the goats: keep the vaccinated goats in the shade, with water, where you can see them for 1 hour after the last injection. A goat that falls down, gasps for breath, swells at the face or froths at the mouth: use the vet's reaction kit at once, as the vet showed you, then phone the vet. In the days after, a mild fever after PPR is expected; tell the owner the same day about a hot or spreading swelling, a goat off her feed, or a doe that aborts within 30 days of a vaccine.",
  "health.vaxGuide.step8":
    "Goats left out come back on an 'Owed doses' list on the 1st or 15th once their reason has passed (in quarantine, on the batch's catch-up list on a handling day: 11, 18, 25, 30, 32, 39 or 53, then every 7 days): work it the same way. At a government camp, open the review for that vaccine and present only the goats it lists, give the team the farm's own new needles, one for every goat, and watch those goats for 1 hour too. If a goat the app left out was vaccinated anyway (by a camp team, on the vet's order, or before the app left her out), tick 'Vaccinated anyway' beside her name when you record, so her dose is saved.",
  // Shown under the guide's title, open or closed.
  "health.vaxGuide.reminder":
    "A new needle for every goat; watch the goats for 1 hour after the last injection.",
  // herd-vaccines-01-cadence: each seeded programme's timing note, byte for
  // byte the server's (backend seed.py VACCINE_TEMPLATES), so the schedule
  // page, the template picker and the round panel show it in the worker's
  // language (lib/programme-notes.ts; a note the server changed shows in its
  // English until the catalog follows).
  "health.programmeNote.fmd":
    "Kids at 4 months with PPR and Goat Pox, booster 4 weeks later; then every 6 months (1 March, 1 September). 1 ml deep into the neck muscle; goat vaccine kept at 2–8 °C, never frozen; a new needle for every goat.",
  "health.programmeNote.ppr":
    "Live vaccine. Kids at 4 months with Goat Pox (other side of the neck); again at 7 months if the first was under 6 months, never June-September. Adults every 3 years. 1 ml under the skin; mix with its chilled diluent on site, keep on ice, use within 1 hour; a new needle for every goat. Record every camp dose.",
  "health.programmeNote.enterotoxaemia_et":
    "Kids at 2 months, booster 4 weeks later (kids of a doe with no ET before kidding: first week, 4 weeks later, again at 2 months). Meat males 3 months on, then every 4; females in the kid and foundation pens every 4. Herd round in May. 2 ml under the skin of the neck, from the ET + TT vial; a new needle for every goat.",
  "health.programmeNote.haemorrhagic_septicaemia_hs":
    "Conditional, off unless enabled: cattle, buffalo or sheep-flock contact; the farm's village on the AHD's HS list, or the AHD vaccinating goats against HS there; HS (P. multocida type B or E) lab-confirmed in goats or sheep in Nizamabad, Nirmal, Jagtial, Kamareddy or Nanded, or found at a post-mortem on the farm. Then 4 months, booster 4 weeks, yearly in May; a new needle for every goat.",
  "health.programmeNote.goat_pox":
    "Live vaccine (Uttarkashi strain). Kids at 4 months with PPR (other side of neck); again at 7 months if first dosed under 6 months, never June-September. Adults every 3 years. 1 ml under the skin; mix with its chilled diluent on site, keep on ice, use within 1 hour; a new needle for every goat. Never to a doe that may be in kid.",
  "health.programmeNote.black_quarter":
    "Advisory only: a cattle and sheep disease, seldom of goats. Not given on this farm.",
  "health.programmeNote.johne_s_disease":
    "Advisory only: screened for and culled, not vaccinated.",
  "health.programmeNote.anthrax":
    "Conditional: only when the AHD vaccinates the village or mandal, or anthrax is confirmed within 5 km. AHD or vet only; 0.5 ml under the skin of the tail; never to a pregnant doe or within 3 weeks of slaughter; no antibiotics 7–10 days either side; a new needle for every goat.",
  "health.programmeNote.ccpp":
    "Conditional: only once a lab (PCR) confirms the CCPP germ nearby and a licensed vaccine matching it is sold. No CCPP vaccine is licensed in India.",
  "health.programmeNote.tetanus_tt":
    "Triggered: after a deep wound, surgery or a hard kidding, when the last tetanus dose (ET + TT counts) is over 6 months old. A new needle for every goat.",
  "health.programmeNote.et_tt_pre_kidding":
    "4–6 weeks before kidding; two doses 15 days apart; each pregnancy; a new needle for every goat",
  "health.programmeNote.deworming":
    "By test, not by calendar: drench only the goats an eyelid (FAMACHA) or dung check picks out, from 2 months of age. No albendazole for females 6 months or older: give fenbendazole with closantel or levamisole.",
  "health.programmeNote.anti_coccidial_drench":
    "Not a calendar dose: a kid 3 weeks–6 months with watery or bloody scours, or its pen once a case is confirmed. Toltrazuril 20 mg/kg once (up to 6 weeks and 20 kg), else amprolium 50 mg/kg daily for 5 days.",
  "health.deferral.diseaseHold":
    "Disease hold (suspected {disease}) since {since}: no vaccine until it is cleared",
  "health.deferral.diseaseHoldNoDetail":
    "Disease hold: no vaccine until it is cleared",
  "health.deferral.inContact":
    "In contact with a goat under a disease hold: no vaccine until it is cleared",
  "health.deferral.nearTerm":
    "Due to kid about {ekd}: no vaccine from 2 weeks before kidding to 2 weeks after",
  "health.deferral.kidded":
    "Kidded on {on}: no vaccine for 2 weeks after kidding",
  "health.deferral.aborted":
    "Lost her pregnancy on {on}: no vaccine for 2 weeks",
  "health.deferral.kiddingPen":
    "In the kidding pen and not kidded yet: no vaccine until 2 weeks after she kids",
  "health.deferral.bakridFmd":
    "Bakrid lot (Bakrid {festival}): no FMD in the 60 days before Bakrid",
  "health.deferral.bakridVaccine":
    "Bakrid lot (Bakrid {festival}): no vaccine in the 28 days before Bakrid",
  "health.deferral.marketReady":
    "Market-ready: sale expected within 60 days (no FMD)",
  "health.deferral.pprLate":
    "Day {day} of her pregnancy: no PPR from day 90",
  // quarantine-v2 round B, repair 4: the arrival check's late-pregnant tick
  // stands for day 90 or later until her records settle it.
  "health.deferral.pprLateLook":
    "Looked late-pregnant at the arrival check ({on}): no PPR until her pregnancy, scan or kidding is recorded",
  "health.deferral.pprPossible":
    "May be in kid and already had an adult PPR dose: no PPR until after kidding",
  "health.deferral.livePossible":
    "May be in kid: no {programme} (a live vaccine) while she may be in kid",
  "health.deferral.livePossibleUnnamed":
    "May be in kid: no unnamed vaccine (it may be a live one)",
  "health.deferral.pprDayUnknown":
    "May be in kid and no service is recorded (her day is unknown): no PPR until her service, scan or kidding is recorded",
  "health.deferral.early":
    "Served {day} days ago: no vaccine before day 42 of her pregnancy",
  "health.deferral.spacingDose":
    "ET or tetanus dose on {on}: FMD waits 7 days after it",
  "health.deferral.spacingListed":
    "An ET or tetanus dose is due for her ({due}): FMD waits 7 days after it",
  // dated-repeats-and-young-stock-guards (register Q6): a kid listed for ET
  // in a month gets its FMD in the next month's kids' round.
  "health.deferral.spacingMonthDose":
    "ET or tetanus dose on {on}: a kid's FMD waits for next month's kids' round",
  "health.deferral.spacingMonthListed":
    "An ET or tetanus dose is due for her ({due}): a kid's FMD waits for next month's kids' round",
  "health.deferral.spacingMonthHold":
    "After her ET or tetanus dose, a kid's FMD waits for the kids' round on {until}",
  // dated-repeats-and-young-stock-guards repair 1 (R37): a Bakrid sale male's
  // FMD goes first in the week before his 60 days without FMD.
  "health.deferral.spacingFmdFirstDose":
    "Bakrid sale male: his FMD on {fmd_on} went first; this vaccine waits 7 days after it",
  "health.deferral.spacingFmdFirstDue":
    "Bakrid sale male: his FMD goes first (due from {fmd_due}, by {fmd_by}); this vaccine waits 7 days after it",
  "health.deferral.secondDoseSeason":
    "A second {programme} dose after a first one under 6 months: never given from June to September (a camp or outbreak team's dose already given: tick 'Vaccinated anyway')",
  // quarantine-v2 (H08-GAP, R11): the quarantine drench spacing's variants;
  // (OD-18 3.3, R32) the release day.
  "health.deferral.quarantineDrench":
    "In quarantine: no PPR, goat pox, FMD, HS or CCPP within a week of her drench",
  "health.deferral.quarantineDrenchDose":
    "In quarantine, drenched on {on}: no PPR, goat pox, FMD, HS or CCPP for 7 days after a drench",
  "health.deferral.quarantineDrenchListed":
    "In quarantine, her drench is due ({due}): this vaccine waits until 7 days after it",
  "health.deferral.quarantineDrenchOwed":
    "In quarantine, her quarantine drench is owed (since {since}): this vaccine waits until 7 days after it",
  "health.deferral.releasedToday":
    "Left quarantine today ({on}): no vaccine on her release day",
  "health.deferral.fitness":
    "Marked not fit on {marked_on} ({signs}): waits for a re-check",
  "health.deferral.unknown":
    "Left out of this vaccine today ({reason})",
  "health.deferral.owedFrom":
    "owed from {date}",
  "health.deferral.owedFromEstimated":
    "owed from about {date}",
  "health.deferral.owedWhenEnds":
    "owed once the reason ends",
  "health.deferral.line":
    "{tag} ({programme}): {text}; {owed}",
  "health.deferral.anyVaccine":
    "any vaccine",
  "health.fitness.legend":
    "Not fit today",
  "health.fitness.sign.FAMACHA_4_5":
    "Eyelid colour 4 or 5 (FAMACHA)",
  "health.fitness.sign.BOTTLE_JAW":
    "Bottle jaw (swelling under the jaw)",
  "health.fitness.sign.BCS_UNDER_2":
    "Very thin (body score under 2)",
  "health.fitness.sign.FEVER":
    "Fever (40.0 °C or more)",
  "health.fitness.sign.ILL":
    "Dull or sick",
  "health.fitness.temperature":
    "Rectal temperature taken (°C)",
  "health.fitness.mark":
    "Not fit today",
  "health.fitness.markCount":
    "Mark {count} goats not fit today",
  "health.fitness.markCountOne":
    "Mark {count} goat not fit today",
  "health.fitness.done":
    "Marked: the vaccines these signs stop wait for her",
  "health.fitness.doneKilledOnly":
    "Marked. FMD, ET and other killed vaccines can still be given today: only a fever or a sick goat stops them",
  "health.fitness.vetReview":
    "She failed the check a second time: the vet is asked to examine her",
  "health.fitness.feverWithSigns":
    "A fever with a runny nose, mouth sores, scours, a cough or pox spots may be PPR or goat pox: keep her apart and tell the owner now; the owner places the suspected-disease hold",
  "health.fitness.pickGoats":
    "Tick the goats that are not fit, then the signs you saw",
  "health.fitness.goat":
    "{tag} is not fit",
  "health.fitness.void":
    "Void this mark",
  "health.fitness.voidReason":
    "Why is this mark wrong?",
  "health.fitness.openMarks":
    "'Not fit today' marks of the last 2 weeks",
  "health.fitness.openMark":
    "{tag}: {signs} on {date}",
  "health.fitness.temperatureRange":
    "Write the temperature between 30.0 and 45.0 °C, with one decimal at most",
  "health.fitness.voided":
    "Mark voided: she is judged again at the next 1st or 15th",
  "health.round.progressDeferred":
    "{count} goats are left out of a vaccine for now (owed later)",
  "health.round.progressDeferredOne":
    "{count} goat is left out of a vaccine for now (owed later)",
  "health.round.exclusionKind":
    "Why left out",
  "health.round.exclusionKind.OTHER":
    "Not found, tag unreadable or other (asked again at the next 1st or 15th)",
  "health.round.exclusionKind.NOT_ELIGIBLE":
    "Not eligible (the vet's decision, or too young)",
  "health.round.exclusionKind.NO_DOSE_OWED":
    "No dose owed (owner only)",
  "health.round.exclusionKind.LEFT_THE_HERD":
    "Left the herd",
  "health.round.exclusionKindSickHint":
    "A sick goat: use 'Not fit today' instead, so her dose is owed and the vet is asked if she fails again",
  // herd-vaccines-01-cadence verification round 1: shown when 'Not eligible'
  // is chosen. A decision ends her dose until a later list asks her (the
  // 15 December round after a farm's first rounds); a possible pregnancy or
  // a wrong age has its own record, which the one deferral rule reads.
  "health.round.exclusionKindNotEligibleHint":
    "'Not eligible' ends her dose of this list's vaccines until a later list asks her again; on a farm's first PPR or goat pox round, that is the 15 December round. A doe that may be in kid: have her pregnancy recorded instead (from an estimated service date), so the app leaves her out now and owes her doses after kidding. Too young: correct her birth date, so the kids' rounds ask her at the right age.",
  "health.round.owedExcludeHint":
    "On an owed list, leaving a goat out for any reason but 'Not eligible' or 'No dose owed' keeps her dose owed: she is listed again at the next 1st or 15th",
  "health.round.owedNoAdd":
    "This owed list holds only the goats it was issued for: nobody can be added",
  "health.round.endedElsewhere":
    "No {component} for her on this list: she was left out of “{round}” as “{kind}” ({reason}).",
  "health.round.openHolds":
    "Disease hold open on {count} goats ({tags}): never vaccinate them, or their pen while the hold is open; vaccinate other pens only if the AHD vet agrees",
  "health.round.openHoldsOne":
    "Disease hold open on {count} goat ({tags}): never vaccinate her, or her pen while the hold is open; vaccinate other pens only if the AHD vet agrees",
  "health.form.deferredHeading":
    "Left out today (do not dose)",
  "health.form.vaccinatedAnyway":
    "Vaccinated anyway (already given: never dose a goat the app leaves out)",
  "health.form.vaccinatedAnywayHint":
    "Tick only a dose already given (a camp team, the vet's order): her record keeps the reasons it overrode",
  "health.form.vaccineDeferralWarning":
    "The app leaves this goat out of this vaccine today: {text}",
  "health.form.alreadyDosedOrDeferredAll":
    "Every goat of this batch already had this dose or is left out today: recording closes the duty with no new dose",
  "taskGen.owed_vaccine_dose_session":
    "Owed {components} doses ({session}) — listed animals only: each was left out of an earlier vaccination and is due now; check each goat before dosing",
  "taskGen.owed_vaccine_dose_session_part":
    "Owed {components} doses ({session}, part {part}) — listed animals only: each was left out of an earlier vaccination and is due now; check each goat before dosing",
  "taskGen.vaccine_fitness_vet_review":
    "Vet: examine {tag} — failed the vaccination fitness check {count} times ({programmes}); record a deworming or treatment from this duty, or keep her waiting",
  "serverErrors.vaccineDeferred":
    "{tag} is left out of this vaccine today ({reason}). Leave her out, or tick 'Vaccinated anyway' if she was already given it.",
  "serverErrors.vaccineDeferredMany":
    "{count} goats are left out of this vaccine today. Review again: leave them out, or tick 'Vaccinated anyway' for each one already given it.",
  "serverErrors.vaccineDeferralGivenNotTarget":
    "'Vaccinated anyway' names a goat this record does not dose.",
  "serverErrors.fitnessFeverTemperature":
    "A fever is a rectal temperature of 40.0 °C or more: enter the temperature you took, or untick fever.",
  "serverErrors.fitnessTemperatureIsFever":
    "A temperature of 40.0 °C or more is a fever: tick fever.",
  "serverErrors.exclusionNoDoseOwedOwner":
    "Only the farm owner can leave a goat out as 'No dose owed'.",
  "serverErrors.exclusionKindVaccineOnly":
    "Only a vaccination round takes 'Not eligible' or 'No dose owed'; leave a goat out of a worm check with a reason.",
  "serverErrors.owedRoundAddition":
    "An owed-doses list holds only the goats it was issued for: nobody can be added.",
  "serverErrors.fitnessMarkVoidForbidden":
    "Only the farm owner, or whoever recorded this mark on the same day, can void it.",
  "serverErrors.fitnessMarkAlreadyVoided":
    "This mark is already voided.",
  // health-08-worm-checks: how to work a worm check (the herd round's guide).
  "health.wormCheck.title": "How to work this worm check",
  "health.wormCheck.sample":
    "Dung sample: fresh droppings from 10 goats of each pen (every goat if fewer; only the does in the Recovery pen) in one labelled bag, kept cool and never frozen, at the lab the same day. Kid pens: also tested for coccidia. February and October: also for fluke eggs.",
  // Round 2: the goats in the quarantine pen are scored there, last, with that
  // pen's own boots and tools (the batch's arrival duty: handle quarantine
  // animals LAST), never with the herd.
  "health.wormCheck.wetSeason":
    "June to October this check is also the fortnight's FAMACHA scoring: score every goat from 1 month, also those not on the list: kids under 2 months (deworm one only by the young-kid rule below) and goats in purchase-batch quarantine. Score the quarantine pen last, after all the other pens, with that pen's own boots and tools, then wash your hands with soap; tell the owner at once about a goat in quarantine at eyelid score 4-5 or with bottle jaw, and do not deworm it from this round.",
  "health.wormCheck.limits":
    "Pen limits, eggs per gram: 200 for {pens200}; 400 for {pens400}; 500 for {pens500}. A pen at or over its limit: deworm every goat of that pen on this round's list (2 months and older; a younger kid only at eyelid score 4-5 or with bottle jaw), except, in {sparedPens}, healthy adult does (18 months or older, eyelid score 1-2, body score 3 or more).",
  "health.wormCheck.scores":
    "Under the pen limit, deworm only the goats 2 months and older that the eyelid rules pick: score 4-5, bottle jaw or body score under 2; score 3 only if under 18 months, a buck, a doe near kidding or nursing, thin (body score 2.5 or less) or scouring.",
  "health.wormCheck.youngKid":
    "A kid under 2 months: deworm it only at eyelid score 4 or 5 or with bottle jaw, never for thinness or a score of 3. Treat it on its own, never with its pen, and record it on the kid, not on this round: fenbendazole, then levamisole, each by the kid's own weighed weight.",
  "health.wormCheck.scours":
    "A kid 3 weeks to 6 months old with watery or bloody scours: give it the coccidiosis medicine and oral fluids today, send its droppings to the lab the same day and tell the owner.",
  "health.wormCheck.drugs":
    "Goats 2 months and older: male kids and goats to be sold within 8 weeks, fenbendazole, then levamisole; every other goat, fenbendazole, then closantel. Give each by mouth by the goat's weight, one after the other, never mixed, and never starve goats before drenching. No albendazole for females 6 months or older; no levamisole for late-pregnant or kidding does.",
  "health.wormCheck.nose":
    "Runny nose: take the goat's temperature. With fever, mouth sores or scours it may be PPR: isolate it and tell the owner at once; the owner reports it to the vet the same day. Without them, note it and tell the owner.",
  "health.wormCheck.bakridLot":
    "Males in the Bakrid lot (the owner names them): from 4 weeks before Bakrid until a week after it, no routine scoring and no deworming with their pen; the owner excludes them from this round with the reason 'Bakrid lot: no routine check'. Still look at one that seems ill: at eyelid score 4-5, with bottle jaw or at body score under 2, deworm it on its own with fenbendazole, then levamisole (closantel only if the owner says so: it then misses Bakrid), record it on the goat and tell the owner; it is sold only after the withdrawal ends.",
  // Round 3: the exclusions come first. A pen's record through the round
  // writes a deworming for every goat its review lists (the review cannot
  // leave a listed goat out), so a goat checked and not dewormed must be off
  // the list before its pen is recorded (Q8: only the goats the rules pick).
  // Round 4: and only once the pen's egg count is back from the lab. Whether
  // a pen is dewormed, all but its spared healthy adult does, is decided by
  // that count (CAL-DEWORMING), which comes back after the check day; an
  // exclusion cannot be undone and the check closes once nothing is left, so
  // a goat excluded on the check day could never get its pen's drench. A goat
  // dewormed at once on the check day (the eyelid rules, CAL-FAMACHA) is
  // recorded on the goat itself, which counts for the open check.
  "health.wormCheck.close":
    "On the check day, deworm at once each listed goat the eyelid rules pick and record it on the goat itself (set Linked duty to none, then pick Single animal): it counts for this check. Wait for each pen's egg count from the lab before you exclude any of its goats: an exclusion cannot be undone, and the check closes once every listed goat is dewormed or excluded. When a pen's count is back, first exclude each of its listed goats you checked and will not deworm (under the limit, the goats the eyelid rules did not pick; at or over it, the healthy adult does the pen limits spare): in the Herd round progress panel above, tick it, type the reason 'Checked — no drench needed' and press 'Exclude selected targets'. Only then review each pen and record the deworming of the goats it still lists: a pen's record marks every goat its review lists as dewormed. 14 days after deworming a pen, send a second sample from the same 10 goats: it shows whether the dewormer worked. Keep at least a week between a deworming and a PPR, Goat Pox, FMD, HS or CCPP vaccine.",
  // Round 3: on a worm check's pen review, above the list its Record writes.
  // Round 4: no exclusion before the pen's egg count is back.
  "health.form.wormCheckReviewNote":
    "Worm check: recording this pen marks every goat listed below as dewormed. Wait for this pen's egg count from the lab before you exclude any of its goats: an exclusion cannot be undone, so record a goat dewormed before then on the goat itself (set Linked duty to none, then pick Single animal). If a listed goat was checked and will not be dewormed, do not record yet: first exclude it in the Herd round progress panel above, with the reason 'Checked — no drench needed', then review this pen again.",
  "health.form.includeSameDayRepeats": "Include them: this is a second dose the same day",
  "health.form.dateLabel": "Date (defaults to today)",
  "health.form.typeLabel": "Type",
  // breeding-04 (UI-024): no type is pre-selected; only a linked duty chooses one.
  "health.form.typePlaceholder": "Choose the type",
  "health.form.typeRequired": "Choose the type of record.",
  "health.form.productNameLabel": "Product name",
  // health-fu-02: an exam or dung check names the check it was (a pen's sets
  // are tracked by this name).
  "health.form.productOrCheck": "Product or check name",
  "health.form.productNamePlaceholder": "e.g. PPR vaccine",
  "health.form.diseaseTargetLabel": "Disease target",
  // health-06: a combined ET + Tetanus duty's vaccines, ticked as given.
  "health.form.componentsLabel": "Vaccines given in this dose",
  "health.form.componentsHint":
    "This duty's vaccine gives both in one dose. Untick one only if it was not given.",
  // quarantine-v2 (H06-PARTIAL, R24): a quarantine ET + TT step.
  "health.form.componentsPartialHint":
    "This duty's vaccine gives both in one dose. If only one was given, untick the other: the app lists these goats for it tomorrow.",
  "health.form.doseLabel": "Dose",
  "health.form.dosePlaceholder": "e.g. 1 ml",
  "health.form.routeLabel": "Route",
  "health.form.vetLabel": "Vet",
  "health.form.costLabel": "Total cost (₹, split evenly)",
  "health.form.nextDueLabel": "Next due date",
  // kidding-litter-and-colostrum (register Q6): a kid's early ET dose, shown
  // for the kid's duty, for one animal with a pending early-ET duty and for a
  // pen review that lists such a kid (the server dates it on every path).
  "health.form.kidEarlyEtNextDueHint":
    "Leave the next due date empty: the booster is dated 28 days after this dose (the farm protocol for a kid without colostral protection).",
  // dated-repeats-and-young-stock-guards (register KNOWN-GAP, CAL-ET-HS):
  // with the next due date empty, the server dates a meat male's or a young
  // female's next ET dose by the farm protocol, always on the 1st of a month
  // (GET /api/health/events/et-repeat-check protocol_next_due; a pen review's
  // protocol_next_dues). Shown while the date is empty; a typed date is the
  // vet's (docs/field-workflows.md, recording a kids' or repeat dose).
  "health.form.etProtocolNextDueHintFinisher":
    "Leave the next due date empty unless the vet wrote a date: the app then dates the next ET dose {date}, the 1st of the month {months} months after this dose (farm protocol for meat males).",
  "health.form.etProtocolNextDueHintGrower":
    "Leave the next due date empty unless the vet wrote a date: the app then dates the next ET dose {date}, the 1st of the month {months} months after this dose (farm protocol for young females).",
  "health.form.etProtocolNextDueHintEarlyCourse":
    "Leave the next due date empty unless the vet wrote a date: the app then dates this kid's next ET dose {date}, the month it turns {age_months} months old (farm protocol: ET doses in its first weeks may not take while its mother's antibodies last).",
  "health.form.etProtocolNextDuePenHint":
    "Leave the next due date empty unless the vet wrote a date for every animal on this list: the app then dates the next ET dose of each meat male and young female by the farm protocol, on the 1st of a month.",
  // dated-repeats-and-young-stock-guards: a date typed on a kids' first
  // vaccinations round becomes every recorded kid's next date for it.
  "health.form.firstDoseRoundNextDueWarning":
    "On a kids' first-vaccinations round this date becomes the next due date of every kid you record. Leave it empty unless the vet set it for all of them.",
  // dated-repeats-and-young-stock-guards (register CAL-FMD (3) read either
  // way round, research item R33): an ET, tetanus or Black Quarter record with
  // an FMD dose less than a week from its date. Only a warning: never blocks
  // the save.
  "health.form.fmdNearClostridialOne":
    "This goat had an FMD dose on {date}. Keep at least a week between FMD and an ET, tetanus or Black Quarter vaccine, either way round. Only a warning.",
  "health.form.fmdNearClostridialPen":
    "{count} listed goats had an FMD dose less than a week from this date ({tags}). Keep at least a week between FMD and an ET, tetanus or Black Quarter vaccine, either way round. Only a warning.",
  "health.form.fmdNearClostridialPenOne":
    "One listed goat ({tags}) had an FMD dose less than a week from this date. Keep at least a week between FMD and an ET, tetanus or Black Quarter vaccine, either way round. Only a warning.",
  // dated-repeats-and-young-stock-guards repair 1 (R40): an FMD record with a
  // clostridial dose recorded less than a week after its date; (R38) a PPR or
  // goat pox record with another live dose less than 4 weeks from it. Only
  // warnings: never block the save.
  "health.form.clostridialAfterFmdOne":
    "This goat has a {programme} dose recorded on {date}, less than a week after this FMD dose. Keep at least a week between FMD and an ET, tetanus or Black Quarter vaccine, either way round. Only a warning.",
  "health.form.clostridialAfterFmdPen":
    "{count} listed goats have an ET, tetanus or Black Quarter dose recorded less than a week after this FMD date ({tags}). Keep at least a week between FMD and an ET, tetanus or Black Quarter vaccine, either way round. Only a warning.",
  "health.form.clostridialAfterFmdPenOne":
    "One listed goat ({tags}) has an ET, tetanus or Black Quarter dose recorded less than a week after this FMD date. Keep at least a week between FMD and an ET, tetanus or Black Quarter vaccine, either way round. Only a warning.",
  "health.form.liveDoseNearOne":
    "This goat had a {programme} dose on {date}, less than 4 weeks from this one. Give PPR and goat pox in one handling, or at least 4 weeks apart. Only a warning.",
  "health.form.liveDoseNearPen":
    "{count} listed goats had a PPR or goat pox dose less than 4 weeks from this date ({tags}). Give PPR and goat pox in one handling, or at least 4 weeks apart. Only a warning.",
  "health.form.liveDoseNearPenOne":
    "One listed goat ({tags}) had a PPR or goat pox dose less than 4 weeks from this date. Give PPR and goat pox in one handling, or at least 4 weeks apart. Only a warning.",
  // hfu-16: a vaccine or deworming next-due date closer to the dose than the
  // programme's earliest booster ask (21 days as seeded since health-07; 14
  // days without a booster). The booster wording is for FMD and ET (a
  // young-stock booster round), the repeat wording for every other programme.
  // dated-repeats-and-young-stock-guards (REQ-21): the booster wording carries
  // the one timing sentence of docs/field-workflows.md word for word.
  "health.form.nextDueShortWarning":
    "The vet's next-due date is only {days} days after this dose. The booster and repeat round of that date's month lists the animal (the next month's round if the date is after the 8th), never sooner than two weeks after the dose. Check the date before saving.",
  "health.form.nextDueShortWarningOne":
    "The vet's next-due date is only 1 day after this dose. The booster and repeat round of that date's month lists the animal (the next month's round if the date is after the 8th), never sooner than two weeks after the dose. Check the date before saving.",
  "health.form.nextDueShortWarningRepeat":
    "The vet's next-due date is only {days} days after this dose. From that date the herd rounds ask for this dose again. Check the date before saving.",
  "health.form.nextDueShortWarningRepeatOne":
    "The vet's next-due date is only 1 day after this dose. From that date the herd rounds ask for this dose again. Check the date before saving.",
  "health.form.nextDueShortConfirm": "The vet set this date",
  // hfu-16: a dose the seller gave, dated before the animal's purchase date.
  // health-fu-04: offered only for a bought animal and a date before its
  // purchase. The hint says how the rounds count it.
  "health.form.givenBeforePurchase": "Given before this animal was bought (seller's record)",
  "health.form.givenBeforePurchaseHint":
    "Use this only for a dose the seller's card or the vet confirms, and write the source in the notes. A seller's vaccine counts for its course and the rounds, by each round's own rule, only with its certificate number or the card seen (otherwise it is kept as history only); a seller's dose never counts for a quarantine duty.",
  // quarantine-v2 (R9 (3)): a seller's vaccine counts only with its card or a
  // certificate number; without either it is history only.
  "health.form.sellerCardSeen": "I saw the seller's vaccination card for this dose",
  "health.form.sellerHistoryOnly":
    "Without a certificate number or the seller's card, this vaccine is kept as history only: it counts for no course, booster or round.",
  "health.form.loadingDuties": "Loading linked duties…",
  "health.form.dutiesLoadFailed": "Could not load linked duties.",
  "health.form.retryDuties": "Retry linked duties",
  "health.form.unresolvedDuty":
    "Could not link duty #{id} — it is unavailable or no longer a pending health duty. Record the event without it.",
  "health.form.dutyNotDue":
    "Duty #{id} is not due until {date} — the server rejects an event dated before then.",
  "health.form.linkedDutyLabel": "Linked duty",
  // Option label suffix for a duty that is not due yet (was hardcoded "(due …)" English
  // in the select and its closed trigger, shared tablet setup).
  "health.form.taskDueSuffix": "(due {date})",
  "health.form.advancedTitle": "Advanced traceability & compliance",
  "health.form.advancedIntro":
    "Record the product trail, authorised schedule, statutory notification and movement/withdrawal holds when they apply.",
  "health.form.templateLabel": "Schedule/template name",
  "health.form.templatePlaceholder": "Select a seeded programme",
  "health.form.loadingTemplates": "Loading programmes…",
  "health.form.nextDueAuthorityLabel": "Next-due authority",
  "health.form.nextDueAuthorityPlaceholder":
    "e.g. veterinarian prescription / official schedule",
  "health.form.lotLabel": "Product lot/batch",
  "health.form.administeredByLabel": "Administered by",
  "health.form.manufacturedLabel": "Product manufactured",
  "health.form.expiresLabel": "Product expires",
  "health.form.vaccineValidLabel": "Vaccine valid until",
  "health.form.withdrawalLabel": "Withdrawal until",
  "health.form.certificateLabel": "Certificate number",
  "health.form.officialTagLabel": "Official tag number",
  "health.form.suspectedDiseaseLabel":
    "Suspected scheduled/notifiable disease — apply movement restriction",
  "health.form.authorityNotifiedLabel": "Authority notified date",
  "health.form.isolationStartedLabel": "Isolation started date",
  "health.form.notesLabel": "Notes",
  "health.form.errorSuffix": "Check the event details, then try again.",
  "health.form.reviewing": "Reviewing targets…",
  "health.form.saving": "Saving…",
  "health.form.reviewTargets": "Review target animals",
  "health.form.confirmForOne": "Confirm for {count} animal",
  "health.form.confirmForMany": "Confirm for {count} animals",
  "health.form.retrySave": "Retry save",
  "health.form.save": "Save event",
  "health.toast.reviewFailed": "Could not review the bulk target set.",
  "health.toast.recorded": "Health event recorded.",
  "health.toast.recordedForOne": "Health event recorded for {count} animal.",
  "health.toast.recordedForMany": "Health event recorded for {count} animals.",
  "health.toast.dutyClosedAlreadyDosed": "Duty closed: every animal already had the dose.",
  // quarantine-v2 round A, repair 1 (INV2): an empty close of a quarantine
  // step whose list needed nobody today, or whose left-out goats are owed it
  // later; and a drench record that dosed nobody (every listed goat not
  // drinking today).
  "health.toast.dutyClosedNobodyDue": "Duty closed: no goat on its list needed this dose today.",
  "health.toast.dutyClosedDeferred":
    "Duty closed with no dose today: the goats left out get it later (on their catch-up day, or after release).",
  "health.toast.drenchLaterOnly":
    "Saved with no drench today: {tags} not drinking — on tomorrow's drench catch-up.",
  "health.toast.chunkRecorded":
    "Health event recorded for {count} animals. More listed animals in this pen still need it.",
  "health.toast.saveFailed": "Could not save the health event.",
  // Client-side (zod) validation messages — byte-identical to the strings the
  // schema-level tests pin; the money floor mirrors MIN_PERSISTED_MONEY_MESSAGE.
  "health.validation.costNonnegative": "Cost must be a number ≥ 0",
  "health.validation.moneyMin": "Amount must be ₹0 or at least ₹0.005",
  "health.validation.costTooLarge": "Cost cannot exceed ₹1,000,000,000",
  "health.validation.notesTooLong": "Notes cannot exceed {max} characters",
  "health.validation.pickAnimal": "Pick an animal",
  "health.validation.pickBucket": "Pick a bucket",
  "health.validation.pickBatch": "Pick a batch",
  "health.validation.pickDuty": "Pick a valid duty",
  "health.validation.componentsBoth":
    "This duty closes only when both were given. If only one was given, ask the vet first. Then record it without the linked duty, choosing the one given, ‘Enterotoxaemia (ET)’ or ‘Tetanus (TT)’, in ‘Schedule/template name’.",
  "health.validation.componentsOne": "Tick the vaccine given: ET, tetanus (TT), or both.",
  "health.validation.dateFuture": "Date cannot be in the future",
  "health.validation.nextDueAfterEvent": "Next due date must be after the event date",
  "health.validation.nameSchedule": "Name the schedule used for a next-due date",
  "health.validation.recordAuthority": "Record the authority for this next-due date",
  "health.validation.manufactureFuture": "Manufacture date cannot be in the future",
  "health.validation.manufactureAfterEvent": "Manufacture date cannot be after the event date",
  "health.validation.expiryBeforeManufacture": "Expiry cannot be before manufacture date",
  "health.validation.productExpired": "Product was expired on the event date",
  "health.validation.validityBeforeEvent": "Vaccine validity cannot be before the event date",
  "health.validation.validityBeyondExpiry":
    "Vaccine validity cannot extend beyond product expiry",
  "health.validation.withdrawalBeforeEvent":
    "Withdrawal date cannot be before the event date",
  "health.validation.withdrawalTooLong":
    "Withdrawal date cannot be more than {days} days after the event",
  "health.validation.nameDisease": "Name the suspected scheduled disease",
  // hfu-10: a pen review of more than 250 animals without a product name.
  "health.validation.productForPenSets":
    "Enter the product name: a pen of more than 250 animals is recorded in sets, and the product is how the sets are tracked.",
  // hfu-16: the seller's dose carries none of the farm's own records.
  // health-fu-04: it keeps the card's withdrawal date (never "clear it"); a
  // cost or a suspected disease is the farm's, so the box was ticked by
  // mistake.
  "health.validation.beforePurchaseOnlyDose":
    "A seller's dose is saved without a cost or a suspected-disease report. If the farm gave this dose, untick the box.",
  // hfu-10: a "second dose the same day" review of a pen above 250.
  "health.validation.repeatPenTooLarge":
    "A second dose the same day can be recorded for at most 250 animals of a pen at once, and this pen has more. Record the second dose one animal at a time (Single animal).",

  // ---------- health page chrome (headers, schedule card, event log) ----------
  "health.page.title": "Health",
  "health.page.description": "Vaccinations, deworming and treatments across the herd.",
  "health.page.loading": "Loading health events…",
  "health.addEvent": "Add event",
  "health.schedule.cardTitle": "Vaccination schedule per animal",
  "health.schedule.cardDescription":
    "Pick an animal to see due dates and boosters from the vaccination templates.",
  "health.schedule.viewFor": "View schedule for",
  "health.schedule.pickerTitle": "Choose an animal schedule",
  "health.schedule.view": "View",
  // ---------- per-animal vaccination schedule page (/health/schedule/[id]) ----------
  // this page rendered zero t() calls; every visible
  // string moved under health.schedule.* (the column labels double as the
  // below-md card captions).
  "health.schedule.pageTitle": "Vaccination schedule",
  "health.schedule.pageDescription":
    "Due dates and boosters from the vaccination templates that apply to this animal.",
  "health.schedule.loading": "Loading vaccination schedule…",
  "health.schedule.invalidId": "Invalid animal id.",
  "health.schedule.loadFailed": "Could not load the vaccination schedule.",
  "health.schedule.retry": "Retry schedule",
  "health.schedule.animalLabel": "Animal #{id}",
  "health.schedule.backToHealth": "Back to health log",
  "health.schedule.tableTitle": "Vaccines & boosters",
  "health.schedule.emptyTitle": "No vaccination templates apply to this animal.",
  "health.schedule.emptyDescription": "Templates are matched on the animal's bucket and age.",
  "health.schedule.recordEvent": "Record a health event",
  "health.schedule.statusDone": "Done",
  "health.schedule.statusUpcoming": "Upcoming",
  "health.schedule.statusOverdue": "Overdue",
  // health-07 (register H07-TIERS): a programme this farm does not give by
  // age for this animal (conditional, triggered or advisory with no dose, or
  // past its upper age, the coccidiosis drench after 6 months). Never a
  // warning: only a core vaccine is ever overdue.
  "health.schedule.statusNotApplicable": "Not needed",
  "health.schedule.tierConditional":
    "Conditional: given only when the farm's conditions call for it (see the note).",
  "health.schedule.tierTriggered":
    "Given only when a check, a wound or a sign calls for it, never by the calendar.",
  "health.schedule.tierAdvisory": "For information only: not given on this farm.",
  // health-07: a dose recorded below the vaccine's valid age (the first-dose
  // age less 14 days, 7 for a live vaccine) does not count.
  "health.schedule.belowMinAgeDose": "A dose given too young does not count for this vaccine.",
  "health.schedule.colVaccine": "Vaccine",
  "health.schedule.colFirstDue": "First dose due",
  "health.schedule.colBoosterDue": "Booster due",
  "health.schedule.colLastDone": "Last done",
  "health.schedule.colNextDue": "Next due",
  "health.schedule.colStatus": "Status",
  "health.log.title": "Event log",
  "health.log.description": "Every recorded health event, newest scope first.",
  "health.log.emptyTitle": "No health events recorded yet.",
  "health.log.emptyDescription":
    "Recorded vaccinations, deworming and treatments will appear here.",
  "health.log.updating": "Updating health events…",
  "health.pagination.label": "health events",
  "health.events.loadFailed": "Could not load health events.",
  "health.events.retry": "Retry health events",
  "health.log.lot": "Lot: {lot}",
  // Target column of the event log for batch-/bucket-scoped events.
  "health.log.batchTarget": "Batch #{id}",
  // health-06: the disease target the server could not read, kept in the notes.
  "health.log.targetAsEntered": "Disease target as entered: {text}",
  "health.log.bucketWide": "bucket-wide",
  "health.log.manufactured": "Manufactured: {date}",
  "health.log.expires": "Expires: {date}",
  "health.log.vaccineValidUntil": "Vaccine valid until: {date}",
  "health.log.certificate": "Certificate: {number}",
  "health.log.officialTag": "Official tag: {tag}",
  "health.log.administeredBy": "Administered by: {name}",
  "health.log.authorityNotified": "Authority notified: {date}",
  "health.log.isolationStarted": "Isolation started: {date}",
  "health.log.scheduledDiseaseSuspected": "Scheduled disease suspected",
  "health.log.noNextDue": "No next due date",
  // dated-repeats-and-young-stock-guards: the next-due authorities the server
  // writes, shown in the reader's language (lib/next-due-authority.ts); the
  // English equals the server's string.
  "health.log.nextDueAuthority.finisherEt": "Farm protocol: finisher ET",
  "health.log.nextDueAuthority.growerEt": "Farm protocol: grower ET",
  "health.log.nextDueAuthority.kidEarlyEt": "Farm protocol: dam not protected",
  "health.table.date": "Date",
  "health.table.type": "Type",
  "health.table.animal": "Animal",
  "health.table.product": "Product",
  "health.table.target": "Target",
  "health.table.dose": "Dose",
  "health.table.route": "Route",
  "health.table.cost": "Cost",
  "health.table.nextDue": "Next due",
  "health.table.notes": "Notes",
  "health.table.traceability": "Traceability & holds",
  // hfu-09: voiding a wrong health record (never edited or deleted).
  "health.table.actions": "Actions",
  "health.void.action": "Void record",
  "health.void.title": "Void this health record",
  "health.void.reasonLabel": "Why is this record wrong?",
  "health.void.reasonRequired": "Write why this record is wrong.",
  "health.void.scopeLegend": "What to void",
  "health.void.scopeEvent": "Only {tag}",
  "health.void.scopeEntry": "The whole entry ({count} animals)",
  "health.void.askAgain": "Ask for {component} again on the duty board",
  "health.void.askAgainHint":
    "Untick only if this goat never needed it (for example, the record was on the wrong goat).",
  "health.void.withdrawalConfirm":
    "This record holds a medicine withdrawal until {date}. Voiding it lets {tag} be sold before then. I confirm this medicine was not given to {tag}.",
  "health.void.withdrawalConfirmEntry":
    "This entry holds a medicine withdrawal until {date}. Voiding it lets its {count} animals be sold before then. I confirm this medicine was not given to them.",
  "health.void.restrictionStays":
    "The movement restriction this record placed stays until it is cleared.",
  "health.void.voided": "Voided: {reason}",
  "health.void.toast": "Record voided for {count} animals.",
  "health.void.toastOne": "Record voided for 1 animal.",
  "health.void.unasked":
    "No duty now asks for {component} for {tag}. Record the dose when it is given, or ask the vet.",
  "health.void.unaskedQuarantine":
    "Not asked while {tag} is in quarantine: {component} is not in the batch's quarantine schedule. Do not give it before the release unless the vet says so.",
  "health.void.unaskedAge":
    "No duty asks for {component} for {tag} yet: {tag} is too young for it. The vaccination schedule shows when it is due.",
  "health.void.vetCheckClosed":
    "The vet check about two close ET doses for {tag} is closed: one of those records was voided.",
  "health.void.catchUpCreated": "A catch-up round for {components} is on the duty board.",
  "health.void.catchUpLink": "Open the catch-up duty",
  "health.void.ledgerUnchanged": "The expense booked with this entry is unchanged.",
  // medicine-fu-01: a voided pen tick treatment's check and duties, the farm's tick drug, a prescription review.
  "health.void.tickChecksVoided": "Tick checks voided: {count}. Their recheck is no longer due.",
  "health.void.tickDutiesClosed": "Tick duties skipped: {count} (a recheck, a re-treatment or buying amitraz).",
  "health.void.prescriptionReviewsClosed": "The vet's prescription review is no longer needed and is skipped.",
  "health.void.tickDrug": "The farm's tick drug is again {after} (it was {before}).",
  "health.void.voiding": "Voiding…",
  "health.void.keep": "Keep record",
  "health.void.previewLoading": "Checking what this void changes…",
  "health.void.previewFailed": "Could not check what this void changes. Try again.",

  // ---------- planner ----------
  "planner.useMyHerd": "Use my herd",
  // NLM (National Livestock Mission) capital-subsidy toggle and the DPR
  // (Detailed Project Report) download on saved plans.
  "planner.nlmSubsidy": "Apply NLM subsidy",
  "planner.nlmSubsidyHelp":
    "NLM Jan 2025: conditional estimate from an explicit eligible capital budget and published breeding-unit limits. Approved half installments enter cash only in declared receipt months; future grants do not fund opening investment.",
  "planner.downloadDpr": "Download DPR",
  "planner.downloadingDpr": "Downloading…",
  "planner.downloadDprFor": "Download DPR for {name}",
  "planner.dprDownloaded": "DPR downloaded.",
  "planner.dprFailed": "Could not download the DPR.",

  // ---------- feeding page static guidance ----------
  "feeding.shiftsLine":
    "Shifts: {morning} 6:30 AM (sweep bunks first) · {afternoon} 1:30 PM · {night} 7:30 PM.",
  "feeding.phase.maintenance": "Maintenance",
  "feeding.phase.flush": "Flush",
  "feeding.frameBuilder": "frame-builder",
  "feeding.fattening": "fattening",
  "feeding.rotationNote":
    "{resting} switches {maintenance} → {flush} at day 10; {maleKids} {frameBuilder} → {fattening} at day 91.",
  "feeding.rotationNoteStepUp":
    "A male over 3 months moved into {maleKids} eats the {frameBuilder} mix for his first 14 days there, then the {fattening} mix.",

  // ---------- animal phenotype ----------
  "animals.coatColor": "Coat colour",
  "animals.coatColor.black": "Black",
  "animals.coatColor.black_patched": "Black with patches",
  "animals.coatColor.brown": "Brown",
  "animals.coatColor.white": "White",
  "animals.coatColor.spotted": "Spotted",
  "animals.horned": "Horned",
  "animals.editPhenotype": "Edit phenotype",
  "animals.phenotypeSaved": "Phenotype saved.",
  // decision-7-extras: a male kept for breeding is never suggested for sale.
  "animals.retainAsSire.badge": "Kept for breeding",
  "animals.retainAsSire.keep": "Keep for breeding",
  "animals.retainAsSire.stop": "Stop keeping for breeding",
  "animals.retainAsSire.keepBody":
    "The app stops suggesting {tag} for sale. Move him to the Breeding pen when he is 12 months old and 25 kg; the dashboard reminds you.",
  "animals.retainAsSire.stopBody": "{tag} can be suggested for sale again.",
  "animals.notRecorded": "Not recorded",
  "common.unknown": "Unknown",
  "charts.distribution": "Distribution: {items}",

  // ---------- animals list page chrome ----------
  // the list page's header, filter sentinels, search
  // placeholder and empty states were hardcoded English.
  "animals.pageTitle": "Animals",
  "animals.pageDescription":
    "Your herd at a glance — filter by bucket, sex or status, or search by tag or name.",
  "animals.filter.allBuckets": "All buckets",
  "animals.filter.allStatuses": "All statuses",
  "animals.filter.bothSexes": "Both sexes",
  "animals.filter.searchPlaceholder": "Search tag or name…",
  "animals.empty.filteredTitle": "No animals match these filters.",
  "animals.empty.filteredDescription": "Try clearing the filters.",
  "animals.empty.clearFilters": "Clear filters",
  // animals-fu-02: the default list is the goats on the farm now (ACTIVE), so
  // an empty one may be a farm whose goats have all left; its every-status
  // button lists them.
  "animals.empty.noneActive": "No goats on the farm now",
  "animals.empty.noneDescription": "Add your first animal to start the herd register.",
  "animals.empty.addAnimal": "Add animal",

  // ---------- dashboard advisories ----------
  "dashboard.advisory.bakridHold":
    "{count} males will be at least {minAge} months old on Bakrid ({date}): old enough for Qurbani buyers. Sell them in the 1–3 weeks before the festival.",
  "dashboard.advisory.bakridHold_one": "1 male will be at least {minAge} months old on Bakrid ({date}): old enough for Qurbani buyers. Sell him in the 1–3 weeks before the festival.",
  "dashboard.advisory.bakridTooYoung": "{count} males reach selling age before Bakrid ({date}) but will be under {minAge} months old on the day: Qurbani buyers will not take them. Sell them when they are ready; do not hold them for the festival.",
  "dashboard.advisory.bakridTooYoung_one": "1 male reaches selling age before Bakrid ({date}) but will be under {minAge} months old on the day: Qurbani buyers will not take him. Sell him when he is ready; do not hold him for the festival.",

  // ---------- simulation ----------
  "simulation.page.title": "Simulation",
  "simulation.page.description":
    "Project herd growth, cash flow and viability from editable bio-economic assumptions.",
  "simulation.noAccess": "You don't have access to this page.",
  "simulation.nav.label": "Simulation sections",
  "simulation.nav.setup": "Setup",
  "simulation.nav.calibration": "Calibration",
  "simulation.nav.assumptions": "Assumptions",
  "simulation.nav.herdEvents": "Herd events",
  "simulation.nav.results": "Results",
  "simulation.nav.scenarios": "Scenarios",

  "simulation.action.addEvent": "Add event",
  "simulation.action.calibrateFromFarm": "Calibrate from farm",
  "simulation.action.calibrating": "Calibrating…",
  "simulation.action.compareSelected": "Compare selected",
  "simulation.action.comparing": "Comparing…",
  "simulation.action.delete": "Delete",
  "simulation.action.deleteScenario": "Delete scenario",
  "simulation.action.deleting": "Deleting…",
  "simulation.action.generateRows": "Generate rows",
  "simulation.action.load": "Load",
  "simulation.action.loadDefaults": "Load defaults",
  "simulation.action.remove": "Remove",
  "simulation.action.repeatPlan": "Repeat plan",
  "simulation.action.run": "Run",
  "simulation.action.runSimulation": "Run simulation",
  "simulation.action.running": "Running…",
  "simulation.action.saveAsScenario": "Save as scenario",
  "simulation.action.saveScenario": "Save scenario",
  "simulation.action.saving": "Saving…",
  "simulation.action.updateScenario": "Update {name}",
  "simulation.action.updating": "Updating…",
  "simulation.action.useCurrentHerd": "Use current herd",

  "simulation.accessibility.inputsChanged": " — inputs changed since this run",
  "simulation.accessibility.lastRunNpv": "Net present value (last run): {value}{changed}",
  "simulation.accessibility.lastRunNpvTitle": "Net present value (last run){changed}",
  "simulation.accessibility.lastRunIrr": "Internal rate of return (last run): {value}{changed}",
  "simulation.accessibility.lastRunIrrTitle": "Internal rate of return (last run){changed}",
  "simulation.accessibility.explainMetric": "Explain {label}",
  "simulation.accessibility.whatIsField": "What is {label}?",
  "simulation.accessibility.explainField": "Explain {label}",

  "simulation.array.weightByAge": "weights (ages 0-12)",
  "simulation.array.simulationMonths": "simulation months",
  "simulation.array.monthlyMultipliers": "monthly multipliers (Jan-Dec)",
  "simulation.array.values": "values",
  "simulation.field.arrayLabel": "{label} ({items}, comma-separated)",
  "simulation.field.blankNoLimit": "blank means no limit",
  "simulation.field.blankNoLimitWithUnit": "Unit: {unit} — blank means no limit",
  "simulation.field.noExplanation":
    "No written explanation for this field yet — the unit, allowed values and current value are listed below.",
  "simulation.field.unit": "Unit: {unit}",

  "simulation.input.required": "A value is required.",
  "simulation.input.validNumber": "Enter a valid number.",
  "simulation.input.wholeNumber": "Enter a whole number.",
  "simulation.input.greaterThan": "Must be greater than {value}.",
  "simulation.input.atLeast": "Must be at least {value}.",
  "simulation.input.atMost": "Must be at most {value}.",
  "simulation.input.commaSeparatedNumbers": "Enter only comma-separated numbers.",
  "simulation.input.exactlyItems": "Enter exactly {count} {label}.",
  "simulation.input.atMostItems": "Enter at most {count} {label}.",
  "simulation.input.eachItemWhole": "Every {label} entry must be a whole number.",
  "simulation.input.eachGreaterThan": "Every entry must be greater than {value}.",
  "simulation.input.eachAtLeast": "Every entry must be at least {value}.",
  "simulation.input.eachAtMost": "Every entry must be at most {value}.",
  "simulation.input.noDuplicates": "{label} must not contain duplicates.",
  "simulation.input.nondecreasing": "{label} must not decrease.",

  "simulation.facts.choices": "Choices",
  "simulation.facts.unit": "Unit",
  "simulation.facts.greaterThan": "greater than {value}",
  "simulation.facts.atLeast": "at least {value}",
  "simulation.facts.atMost": "at most {value}",
  "simulation.facts.exactlyValues": "exactly {count} values",
  "simulation.facts.atMostValues": "at most {count} values",
  "simulation.facts.wholeNumbersOnly": "whole numbers only",
  "simulation.facts.allowedValues": "Allowed values",
  "simulation.facts.currentValue": "Current value",
  "simulation.facts.valueCount": "{count} values",
  "simulation.facts.on": "On",
  "simulation.facts.off": "Off",

  "simulation.unit.acres": "acres",
  "simulation.unit.currency": "₹",
  "simulation.unit.currencyPerHead": "₹/head",
  "simulation.unit.currencyPerLitre": "₹/litre",
  "simulation.unit.currencyPerMonth": "₹/month",
  "simulation.unit.currencyPerYear": "₹/yr",
  "simulation.unit.femalesPerMale": "females per male",
  "simulation.unit.fraction": "fraction",
  "simulation.unit.head": "head",
  "simulation.unit.headPerLabourer": "head per labourer",
  "simulation.unit.kg": "kg",
  "simulation.unit.kgDm": "kg DM",
  "simulation.unit.litresDay": "litres/day",
  "simulation.unit.litresDoeDay": "litres/doe/day",
  "simulation.unit.months": "months",
  "simulation.unit.monthsZeroSellAtFinish": "months; 0 = sell at finish",
  "simulation.unit.monthsZeroAnyAge": "months; 0 = any age",
  "simulation.unit.multiplier": "multiplier",
  "simulation.unit.services": "services",
  "simulation.unit.servicesZeroOff": "services; 0 = off",
  "simulation.unit.tonnesDmPerAcreYear": "t DM/acre/yr",
  "simulation.unit.years": "years",

  "simulation.option.weaning60": "60 days (operational standard)",
  "simulation.option.weaning90": "90 days (research standard)",
  "simulation.option.mixed": "Mixed",
  "simulation.option.open": "Open",
  "simulation.option.stallFed": "Stall-fed",
  "simulation.option.semiIntensive": "Semi-intensive (grazing)",
  "simulation.option.projectedPeak": "Projected peak",
  "simulation.option.plannedCapacity": "Planned capacity",
  "simulation.option.openingHerd": "Opening herd",
  "simulation.option.balanced": "Balanced",
  "simulation.option.highestNpv": "Highest NPV",
  "simulation.option.strongestLiquidity": "Strongest liquidity",
  "simulation.option.festivalScopeMales": "Males (and cull bucks)",
  "simulation.option.festivalScopeAll": "All animals",

  "simulation.event.number": "Event {number}",
  "simulation.event.kind.purchase": "Purchase",
  "simulation.event.kind.sale": "Sale",
  "simulation.event.class.femaleYoung": "Female {young}",
  "simulation.event.class.maleYoung": "Male {young}",
  "simulation.event.class.femaleWeaner": "Female weaner",
  "simulation.event.class.maleWeaner": "Male weaner",
  "simulation.event.class.femaleGrower": "Female grower",
  "simulation.event.class.maleGrower": "Male grower",
  "simulation.events.title": "Herd events",
  "simulation.events.description": "Purchases or sales that fire at a given simulation month.",
  "simulation.events.emptyTitle": "No scheduled events",
  "simulation.events.emptyDescription": "Add purchases or sales that fire at a given simulation month.",
  "simulation.events.month": "Month",
  "simulation.events.kind": "Kind",
  "simulation.events.class": "Class",
  "simulation.events.count": "Count",
  "simulation.events.pricePerHead": "Price per head",
  "simulation.events.pricePerHeadColumn": "Price/head",
  "simulation.events.auto": "auto",

  "simulation.validation.eventMonth": "{label}: month must be a whole number between 1 and {horizon}.",
  "simulation.validation.eventCount": "{label}: count must be greater than 0 and at most 100,000.",
  "simulation.validation.eventPrice": "{label}: price per head must be zero or more (or left blank).",
  "simulation.validation.startYearMonth": "Start year month must be a real month from 1900-01 to 2200-12.",
  "simulation.validation.startYearMonthInput": "Enter a real month from 1900-01 to 2200-12.",
  "simulation.validation.loanPlusSubsidy": "Loan fraction plus subsidy fraction must not exceed 1.",
  "simulation.validation.moratorium": "Moratorium must be shorter than the loan term.",
  "simulation.validation.fodderStock": "Initial fodder stock must fit within fodder storage capacity.",
  "simulation.validation.plannedCapacity": "Planned capacity must be greater than 0 when the capacity basis is planned.",
  "simulation.validation.foundationAgeWindow": "Minimum foundation age must not exceed maximum foundation age.",
  "simulation.validation.festivalDuplicates": "Festival sale months must not contain duplicates.",
  "simulation.validation.festivalMonths": "Festival sale months must be whole numbers of 1 or more.",
  "simulation.validation.herdScale": "Herd scale low must be less than or equal to herd scale high (measured in {herd}).",
  "simulation.validation.weightCurve": "Weight by age months must not decrease from birth to month 12 — lower the birth weight or raise the curve.",
  "simulation.validation.adultWeight": "Adult {female} and {male} weights must be at least the highest yearling weight.",
  "simulation.validation.adultMaleWeight": "Adult {male} weight must be at least {min} kg (the highest yearling weight plus the young-male weight premium): an adult {male} cannot weigh less than a young male.",
  "simulation.validation.riskBracket": "{label} low and high must bracket 1.",
  "simulation.validation.maxEvents": "A simulation can contain at most 500 herd events.",
  "simulation.validation.fixHighlightedOne": "Fix {count} highlighted numeric field before running or saving.",
  "simulation.validation.fixHighlightedMany": "Fix {count} highlighted numeric fields before running or saving.",

  "simulation.error.runTimeout": "The simulation run timed out on the connection — the server may still be computing. Try again with fewer Monte Carlo runs or less analysis enabled.",
  "simulation.error.recurrenceBeyondHorizon": "That repeat plan starts beyond the simulation horizon.",
  "simulation.error.recurrenceCapacity": "That repeat plan needs {rows} rows; only {remaining} event slots remain.",
  "simulation.error.herdSnapshot": "Could not load the herd snapshot.",
  "simulation.error.herdSnapshotStale": "The editor changed while the herd snapshot was loading. Click “Use current herd” again to replace it deliberately.",
  "simulation.error.calibration": "Could not calibrate from farm records.",
  "simulation.error.calibrationStale": "The editor or calibration settings changed while calibration was running. Calibrate again to apply fresh farm evidence.",
  "simulation.error.run": "Simulation failed",
  "simulation.error.scenarioRun": "Scenario run failed",
  "simulation.error.deleteScenario": "Could not delete the scenario.",
  "simulation.error.saveScenario": "Could not save the scenario.",
  "simulation.error.scenarioConflict": "This scenario changed elsewhere. The editor was refreshed to the latest revision; review it before saving again.",
  "simulation.error.updateScenario": "Could not update the scenario.",
  "simulation.error.defaults": "Could not load the defaults.",
  "simulation.error.breeds": "Could not load available breeds and systems.",
  "simulation.error.savedScenarios": "Could not load saved scenarios.",
  "simulation.error.compareScenarios": "Could not compare the selected scenarios.",

  "simulation.toast.recurrenceAdded": "Added {count} recurring {kind} event(s).",
  "simulation.toast.currentHerdLoaded": "Loaded current herd ({count} head).",
  "simulation.toast.calibrated": "Calibrated {count} assumptions from farm records.",
  "simulation.toast.scenarioDeleted": "Scenario deleted.",
  "simulation.toast.scenarioSaved": "Scenario saved.",
  "simulation.toast.scenarioUpdated": "Scenario updated.",
  "simulation.result.currentEditor": "Current editor assumptions",
  "simulation.result.savedScenario": "Saved scenario “{name}”",
  "simulation.result.annualWaterDemand": "Annual water demand: {values}",
  "simulation.result.annualWaterYear": "Y{year} {value} L",
  "simulation.result.report": "Report",
  "simulation.result.capacityShortfall": "Projected peak herd exceeds funded housing and equipment capacity by {count} head. This plan is not physically feasible at the configured capacity.",
  "simulation.result.monteCarloTitle": "Monte Carlo ({runs} runs, seed {seed})",
  "simulation.result.meanPathEvents": "Mean path events: {disease} disease, {drought} drought, and {market} market crash.",
  "simulation.verdict.viable": "VIABLE",
  "simulation.verdict.viableWithCaution": "VIABLE WITH CAUTION",
  "simulation.verdict.notViable": "NOT VIABLE",

  "simulation.metric.npv": "NPV",
  "simulation.metric.irr": "IRR",
  "simulation.metric.mirr": "MIRR",
  "simulation.metric.bcr": "BCR",
  "simulation.metric.avgDscr": "Avg DSCR",
  "simulation.metric.minimumDscr": "Minimum DSCR",
  "simulation.metric.operatingMargin": "Operating margin",
  "simulation.metric.paybackMonth": "Payback month",
  "simulation.metric.breakEvenMeat": "Break-even meat (₹/kg)",
  "simulation.metric.projectCost": "Project cost",
  "simulation.metric.loan": "Loan",
  "simulation.metric.subsidy": "Subsidy",
  "simulation.metric.equity": "Equity",
  "simulation.metric.fundedCapacity": "Funded capacity (head)",
  "simulation.metric.terminalValue": "Terminal value",
  "simulation.metric.minimumCash": "Minimum cash",
  "simulation.metric.minimumCashMonth": "Minimum cash (month {month})",
  "simulation.metric.additionalWorkingCapital": "Additional working capital",
  "simulation.metric.acresValue": "{value} acres",
  "simulation.metric.fodderLandRequired": "Fodder land required",
  "simulation.metric.fodderDeficitMonths": "Fodder deficit months",
  "simulation.metric.litresPerDay": "{value} L/day",
  "simulation.metric.peakWaterDemand": "Peak water demand",
  "simulation.metric.npvMean": "NPV mean",
  "simulation.metric.npvStd": "NPV std",
  "simulation.metric.npvP5": "P5",
  "simulation.metric.npvP50": "P50",
  "simulation.metric.npvP95": "P95",
  "simulation.metric.probabilityNegativeNpv": "P(NPV < 0)",
  "simulation.metric.probabilityCashShortfall": "P(cash shortfall)",
  "simulation.metric.probabilityDscrBelowOne": "P(DSCR < 1)",
  "simulation.metric.minimumCashP5": "Minimum cash P5",
  "simulation.metric.minimumCashP50": "Minimum cash P50",

  "simulation.monteCarlo.medianP50": "Median (P50)",
  "simulation.monteCarlo.runs": "runs",
  "simulation.monteCarlo.histogramAria": "NPV histogram: {runs} runs across {bins} bins, most frequent {start} – {end} with {count} runs",
  "simulation.riskBands.title": "Annual uncertainty checkpoints",
  "simulation.riskBands.month": "Month",
  "simulation.riskBands.herdP5": "Herd P5",
  "simulation.riskBands.herdP50": "Herd P50",
  "simulation.riskBands.herdP95": "Herd P95",
  "simulation.riskBands.cashP5": "Cash P5",
  "simulation.riskBands.cashP50": "Cash P50",
  "simulation.riskBands.cashP95": "Cash P95",
  "simulation.optimization.baselineRecommended": "Baseline / recommended",
  "simulation.optimization.baseline": "Baseline",
  "simulation.optimization.recommended": "Recommended",
  "simulation.optimization.alternative": "Alternative {rank}",
  "simulation.optimization.title": "Optimization",
  "simulation.optimization.description": "{feasible} of {evaluated} evaluated candidates satisfy the {objective} objective constraints.",
  "simulation.optimization.noFeasible": "No evaluated candidate satisfies every financing and capacity constraint. The baseline below is diagnostic, not a recommendation.",
  "simulation.optimization.decisionSet": "Decision set",
  "simulation.optimization.status": "Status",
  "simulation.optimization.herdColumns": "{female}s / {male}s / ceiling",
  "simulation.optimization.saleAge": "Sale age",
  "simulation.optimization.retention": "Retention",
  "simulation.optimization.debtShare": "Debt share",
  "simulation.optimization.projectCost": "Project cost",
  "simulation.optimization.capacityPeak": "Capacity / peak",
  "simulation.optimization.minimumDscr": "Min DSCR",
  "simulation.optimization.minimumCash": "Minimum cash",
  "simulation.optimization.fundingGap": "Funding gap",
  "simulation.optimization.constraintFindings": "Constraint findings",
  "simulation.optimization.feasible": "Feasible",
  "simulation.optimization.infeasible": "Infeasible",
  "simulation.optimization.monthsShort": "{count} mo",
  "simulation.optimization.none": "None",

  "simulation.table.capitalBridge": "Capital and terminal-value bridge",
  "simulation.table.capitalBridgeDescription": "{basis} basis funds {places} places against a projected peak of {peak} head.",
  "simulation.table.component": "Component",
  "simulation.table.openingProjectCost": "Opening project cost",
  "simulation.table.closingRecovery": "Closing recovery",
  "simulation.table.shed": "Shed",
  "simulation.table.equipment": "Equipment",
  "simulation.table.livestock": "Livestock",
  "simulation.table.workingCapital": "Working capital",
  "simulation.table.total": "Total",
  "simulation.table.annualPl": "Annual P&L",
  "simulation.table.annualPlDescription": "Accrual profit, tax, debt service and project cash flow by year. Revenue splits into meat (young-stock sold at live weight), cull (spent-animal disposals) and manure.",
  "simulation.table.year": "Year",
  "simulation.table.revenue": "Revenue",
  "simulation.table.meatTitle": "Young-stock meat sales (surplus males and females sold at live weight)",
  "simulation.table.meatCurrency": "Meat ₹",
  "simulation.table.cullTitle": "Cull animal disposals (spent females, rotated males, repeat breeders)",
  "simulation.table.cullCurrency": "Cull ₹",
  "simulation.table.manureTitle": "Manure/dung income",
  "simulation.table.manureCurrency": "Manure ₹",
  "simulation.table.opex": "Opex",
  "simulation.table.ebitda": "EBITDA",
  "simulation.table.depreciation": "Depreciation",
  "simulation.table.disposalCost": "Disposed breeding stock book value",
  "simulation.table.ebit": "EBIT",
  "simulation.table.interest": "Interest",
  "simulation.table.tax": "Tax",
  "simulation.table.pat": "PAT",
  "simulation.table.debtService": "Debt service",
  "simulation.table.terminalValue": "Terminal value",
  "simulation.table.netCashFlow": "Net cash flow",
  "simulation.table.monthlyProjection": "Monthly projection",
  "simulation.table.monthlyProjectionDescription": "Herd and cash-flow detail over {count} months.",
  "simulation.table.month": "Month",
  "simulation.table.totalHerd": "Total herd",
  "simulation.table.births": "Births",
  "simulation.table.deaths": "Deaths",
  "simulation.table.salesHead": "Sales head",
  "simulation.table.meatPerKg": "Meat ₹/kg",
  "simulation.table.salesRevenue": "Sales revenue",
  "simulation.table.cullHead": "Cull head",
  "simulation.table.cullRevenue": "Cull revenue",
  "simulation.table.purchasedGreenKg": "Purchased green kg",
  "simulation.table.feedCost": "Feed cost",
  "simulation.table.sellingCost": "Selling cost",
  "simulation.table.cashBalance": "Cash balance",
  "simulation.table.cumulativeCashFlow": "Cumulative cash flow",
  "simulation.table.fodderStock": "Fodder stock (kg DM)",
  "simulation.table.water": "Water (L)",
  "simulation.table.events": "Events",
  "simulation.table.sensitivity": "Sensitivity (ΔNPV)",
  "simulation.table.sensitivityDescription": "Parameters ranked by their largest absolute NPV swing.",
  "simulation.table.parameter": "Parameter",
  "simulation.table.deltaNpvLow": "ΔNPV low",
  "simulation.table.deltaNpvHigh": "ΔNPV high",

  "simulation.setup.title": "Setup",
  "simulation.setup.description": "Pick a breed and rearing system, then load the baseline assumptions.",
  "simulation.setup.breed": "Breed",
  "simulation.setup.system": "System",
  "simulation.setup.calibrationHistory": "Calibration history",
  "simulation.setup.months": "{count} months",
  "simulation.calibration.title": "Farm calibration evidence",
  "simulation.calibration.description": "Records through {date}, using a {months}-month lookback.",
  "simulation.calibration.coverage": "{value} coverage",
  "simulation.calibration.empty": "No farm observations met the evidence thresholds; breed-system defaults remain in use.",
  "simulation.calibration.assumption": "Assumption",
  "simulation.calibration.baseline": "Baseline",
  "simulation.calibration.calibrated": "Calibrated",
  "simulation.calibration.sample": "Sample",
  "simulation.calibration.confidence": "Confidence",
  "simulation.calibration.evidence": "Evidence",
  "simulation.assumptions.title": "Assumptions",
  "simulation.assumptions.description": "Model inputs grouped by section — values start from your farm's calibration or the breed-system defaults.",
  "simulation.assumptions.loading": "Loading defaults…",
  "simulation.assumptions.horizonPresets": "Horizon presets:",
  "simulation.assumptions.horizonPreset": "{years} yr",
  "simulation.assumptions.horizonExample": "120 months = 10 years",
  "simulation.assumptions.sectionTitle": "{section} assumptions",
  "simulation.recurrence.title": "Recurring event plan",
  "simulation.recurrence.description": "Generate rows for a repeated purchase or sale — e.g. 50 does every 2 months. Rows land in the herd-events table for review, never silently.",
  "simulation.recurrence.firstMonth": "First month",
  "simulation.recurrence.everyMonths": "Every (months)",
  "simulation.recurrence.repeats": "Repeats",
  "simulation.runOptions.title": "Run options",
  "simulation.runOptions.monteCarlo": "Monte Carlo",
  "simulation.runOptions.sensitivity": "Sensitivity",
  "simulation.runOptions.optimization": "Optimization",
  "simulation.runOptions.editingScenario": "Editing scenario: {name}",
  "simulation.results.title": "Results",
  "simulation.results.source": "Source: {source}",
  "simulation.results.modelFingerprint": "Model {model} · assumptions fingerprint",
  "simulation.results.editorAssumptions": "editor assumptions",
  "simulation.results.savedScenario": "saved scenario",
  "simulation.results.stale": "These results do not match the current {source} or run options. Run the simulation again before using them for a decision.",
  "simulation.scenarios.title": "Scenarios",
  "simulation.scenarios.description": "Saved assumption sets to load, run, update or compare. Select 2–{max} valid scenarios ({selected} selected).",
  "simulation.scenarios.emptyTitle": "No saved scenarios yet.",
  "simulation.scenarios.emptyDescription": "Save the current assumptions as a scenario to rerun or compare later.",
  "simulation.scenarios.pageMoved": "This scenario page no longer exists. Returning to the last available page…",
  "simulation.scenarios.compareSelection": "Scenarios selected for comparison",
  "simulation.scenarios.offPageChip": "Scenario #{id} (another page)",
  "simulation.scenarios.removeSelection": "Remove {name} from the comparison selection",
  "simulation.scenarios.name": "Name",
  "simulation.scenarios.nameRequired": "Name *",
  "simulation.scenarios.notes": "Notes",
  "simulation.scenarios.updated": "Updated",
  "simulation.scenarios.compareScenario": "Compare {name}",
  "simulation.scenarios.invalidAssumptions": "Invalid saved assumptions",
  "simulation.scenarios.paginationLabel": "saved scenarios",
  "simulation.scenarios.comparison": "Comparison",
  "simulation.scenarios.metric": "Metric",
  "simulation.delete.title": "Delete scenario?",
  "simulation.delete.descriptionBefore": "This permanently deletes",
  "simulation.delete.descriptionAfter": "and its saved assumptions. Results already on screen stay until the next run.",

  // Data-driven assumption labels are assembled from these stable field tokens.
  "simulation.token.active": "Active",
  "simulation.token.adult": "Adult",
  "simulation.token.age": "Age",
  "simulation.token.annual": "Annual",
  "simulation.token.asset": "Asset",
  "simulation.token.at": "At",
  "simulation.token.auto": "Auto",
  "simulation.token.basis": "Basis",
  "simulation.token.birth": "Birth",
  "simulation.token.breed": "Breed",
  "simulation.token.breeding": "Breeding",
  "simulation.token.buck": "Buck",
  "simulation.token.buffer": "Buffer",
  "simulation.token.calf": "Calf",
  "simulation.token.candidates": "Candidates",
  "simulation.token.capacity": "Capacity",
  "simulation.token.carryforward": "Carryforward",
  "simulation.token.conception": "Conception",
  "simulation.token.concentrate": "Concentrate",
  "simulation.token.correlation": "Correlation",
  "simulation.token.cost": "Cost",
  "simulation.token.costs": "Costs",
  "simulation.token.cull": "Cull",
  "simulation.token.cultivated": "Cultivated",
  "simulation.token.days": "Days",
  "simulation.token.discount": "Discount",
  "simulation.token.disease": "Disease",
  "simulation.token.dm": "DM",
  "simulation.token.dmi": "DMI",
  "simulation.token.doe": "Doe",
  "simulation.token.does": "Does",
  "simulation.token.drought": "Drought",
  "simulation.token.dry": "Dry",
  "simulation.token.duration": "Duration",
  "simulation.token.eid": "Eid",
  "simulation.token.enabled": "Enabled",
  "simulation.token.equipment": "Equipment",
  "simulation.token.feed": "Feed",
  "simulation.token.female": "Female",
  "simulation.token.festival": "Festival",
  "simulation.token.flock": "Flock",
  "simulation.token.fodder": "Fodder",
  "simulation.token.fraction": "Fraction",
  "simulation.token.foundation": "Foundation",
  "simulation.token.gap": "Gap",
  "simulation.token.gestation": "Gestation",
  "simulation.token.grazing": "Grazing",
  "simulation.token.green": "Green",
  "simulation.token.growers": "Growers",
  "simulation.token.growth": "Growth",
  "simulation.token.head": "Head",
  "simulation.token.herd": "Herd",
  "simulation.token.meta": "Meta",
  "simulation.token.reproduction": "Reproduction",
  "simulation.token.culling": "Culling",
  "simulation.token.sales": "Sales",
  "simulation.token.finance": "Finance",
  "simulation.token.optimization": "Optimization",
  "simulation.token.high": "High",
  "simulation.token.hold": "Hold",
  "simulation.token.horizon": "Horizon",
  "simulation.token.include": "Include",
  "simulation.token.income": "Income",
  "simulation.token.initial": "Initial",
  "simulation.token.insurance": "Insurance",
  "simulation.token.interest": "Interest",
  "simulation.token.kg": "Kg",
  "simulation.token.kid": "Kid",
  "simulation.token.kids": "Kids",
  "simulation.token.lactating": "Lactating",
  "simulation.token.lactation": "Lactation",
  "simulation.token.labour": "Labour",
  "simulation.token.life": "Life",
  "simulation.token.litter": "Litter",
  "simulation.token.livestock": "Livestock",
  "simulation.token.loan": "Loan",
  "simulation.token.loss": "Loss",
  "simulation.token.low": "Low",
  "simulation.token.male": "Male",
  "simulation.token.manure": "Manure",
  "simulation.token.market": "Market",
  "simulation.token.max": "Max",
  "simulation.token.maximum": "Maximum",
  "simulation.token.meat": "Meat",
  "simulation.token.minimum": "Minimum",
  "simulation.token.misc": "Miscellaneous",
  "simulation.token.month": "Month",
  "simulation.token.monthly": "Monthly",
  "simulation.token.months": "Months",
  "simulation.token.mortality": "Mortality",
  "simulation.token.multipliers": "Multipliers",
  "simulation.token.nlm": "NLM",
  "simulation.token.open": "Open",
  "simulation.token.operating": "Operating",
  "simulation.token.overhead": "Overhead",
  "simulation.token.pct": "%",
  "simulation.token.per": "Per",
  "simulation.token.planned": "Planned",
  "simulation.token.price": "Price",
  "simulation.token.premium": "Premium",
  "simulation.token.probability": "Probability",
  "simulation.token.process": "Process",
  "simulation.token.project": "Project",
  "simulation.token.purchased": "Purchased",
  "simulation.token.parity": "Parity",
  "simulation.token.rate": "Rate",
  "simulation.token.radius": "Radius",
  "simulation.token.recovery": "Recovery",
  "simulation.token.regime": "Regime",
  "simulation.token.reinvestment": "Reinvestment",
  "simulation.token.residual": "Residual",
  "simulation.token.retention": "Retention",
  "simulation.token.rho": "Rho",
  "simulation.token.risk": "Risk",
  "simulation.token.runs": "Runs",
  "simulation.token.sale": "Sale",
  "simulation.token.scale": "Scale",
  "simulation.token.scope": "Scope",
  "simulation.token.seed": "Seed",
  "simulation.token.sell": "Sell",
  "simulation.token.service": "Service",
  "simulation.token.services": "Services",
  "simulation.token.settling": "Settling",
  "simulation.token.sex": "Sex",
  "simulation.token.shed": "Shed",
  "simulation.token.share": "Share",
  "simulation.token.size": "Size",
  "simulation.token.sold": "Sold",
  "simulation.token.start": "Start",
  "simulation.token.state": "State",
  "simulation.token.stillbirth": "Stillbirth",
  "simulation.token.stock": "Stock",
  "simulation.token.storage": "Storage",
  "simulation.token.subsidy": "Subsidy",
  "simulation.token.tax": "Tax",
  "simulation.token.term": "Term",
  "simulation.token.terminal": "Terminal",
  "simulation.token.threshold": "Threshold",
  "simulation.token.tonnes": "Tonnes",
  "simulation.token.useful": "Useful",
  "simulation.token.value": "Value",
  "simulation.token.variation": "Variation",
  "simulation.token.vet": "Vet",
  "simulation.token.water": "Water",
  "simulation.token.weaner": "Weaner",
  "simulation.token.weaners": "Weaners",
  "simulation.token.weaning": "Weaning",
  "simulation.token.weight": "Weight",
  "simulation.token.within": "Within",
  "simulation.token.working": "Working",
  "simulation.token.year": "Year",
  "simulation.token.years": "Years",
  "simulation.token.yield": "Yield",
  "simulation.token.young": "Young",
  "simulation.token.acre": "Acre",
  "simulation.token.acres": "Acres",
  "simulation.token.animal": "Animal",
  "simulation.token.before": "Before",
  "simulation.token.bucks": "Bucks",
  "simulation.token.by": "By",
  "simulation.token.capital": "Capital",
  "simulation.token.carlo": "Carlo",
  "simulation.token.class": "Class",
  "simulation.token.count": "Count",
  "simulation.token.crash": "Crash",
  "simulation.token.creep": "Creep",
  "simulation.token.day": "Day",
  "simulation.token.dscr": "DSCR",
  "simulation.token.family": "Family",
  "simulation.token.first": "First",
  "simulation.token.funding": "Funding",
  "simulation.token.grower": "Grower",
  "simulation.token.kind": "Kind",
  "simulation.token.litre": "Litre",
  "simulation.token.litres": "Litres",
  "simulation.token.maintenance": "Maintenance",
  "simulation.token.milk": "Milk",
  "simulation.token.min": "Min",
  "simulation.token.monte": "Monte",
  "simulation.token.moratorium": "Moratorium",
  "simulation.token.multiplier": "Multiplier",
  "simulation.token.objective": "Objective",
  "simulation.token.of": "Of",
  "simulation.token.outbreak": "Outbreak",
  "simulation.token.place": "Place",
  "simulation.token.post": "Post",
  "simulation.token.pre": "Pre",
  "simulation.token.pregnant": "Pregnant",
  "simulation.token.purchase": "Purchase",
  "simulation.token.ratio": "Ratio",
  "simulation.token.realization": "Realization",
  "simulation.token.rotation": "Rotation",
  "simulation.token.run": "Run",
  "simulation.token.selling": "Selling",
  "simulation.token.step": "Step",
  "simulation.token.steps": "Steps",
  "simulation.token.strength": "Strength",
  "simulation.token.transport": "Transport",
  "simulation.token.uplift": "Uplift",

  // ---------- disease screening (photo pipeline review queue) ----------
  "screening.title": "Photo screening",
  "screening.description":
    "Daily herd photos screened by the gate model — flagged photos need a vet review.",
  "screening.empty.title": "No screened photos yet",
  "screening.empty.description":
    "Upload daily photos to the farm bucket (raw/<farm>/<date>/); screened photos appear here.",
  // ui-bug-09: a direct visit when this server has Photo screening off.
  "screening.notAvailable": "Photo screening is not set up on this server.",
  "screening.table.photo": "Photo",
  "screening.table.status": "Status",
  "screening.table.date": "Captured",
  "screening.table.findings": "Findings",
  "screening.table.model": "Model",
  "screening.table.openDetail": "Open screening photo #{id} details",
  "screening.filter.all": "All statuses",
  "screening.filter.flagged": "Flagged only",
  "screening.filter.healthy": "Healthy only",
  "screening.filter.errors": "Errors",
  "screening.detail.title": "Photo review",
  "screening.detail.back": "Back to list",
  "screening.detail.runs": "Model runs",
  "screening.detail.findings": "Findings",
  "screening.detail.noFindings": "No findings recorded for this photo.",
  "screening.detail.imageUnavailable": "Image preview unavailable (screening storage not configured).",
  "screening.detail.confidence": "confidence",
  "screening.status.PENDING": "Pending",
  "screening.status.PROCESSING": "Screening",
  "screening.status.HEALTHY": "Healthy",
  "screening.status.FLAGGED": "Flagged",
  "screening.status.SKIPPED": "Skipped",
  "screening.status.ERROR": "Error",
  "screening.finding.PENDING_REVIEW": "Pending review",
  "screening.finding.CONFIRMED": "Confirmed",
  "screening.finding.REJECTED": "Rejected",
  "screening.note.modelScreenNotDiagnosis":
    "Model screening flags photos for a vet check — it is not a diagnosis.",
  "screening.check.button": "Disease check",
  "screening.check.title": "Disease check",
  "screening.check.description":
    "Walk the pens: pick a bucket, take photos of its goats, upload each as you go. Finish to send everything to screening.",
  "screening.check.start": "Start walkthrough",
  "screening.check.buckets": "Your farm buckets",
  "screening.check.photosUploaded": "{count} uploaded",
  "screening.check.minHint": "Aim for at least 10 photos per bucket with goats clearly visible.",
  "screening.check.takePhoto": "Take photo",
  "screening.check.retake": "Retake",
  "screening.check.uploadPhoto": "Upload photo",
  "screening.check.uploading": "Uploading…",
  "screening.check.uploaded": "Photo uploaded",
  "screening.check.finish": "Finish & process",
  "screening.check.finishing": "Finishing…",
  "screening.check.finished":
    "Walkthrough submitted — photos screen within a few minutes and results appear in the review list.",
  "screening.check.noBatch": "Could not start the walkthrough — try again.",
  "screening.check.uploadFailed": "Upload failed — check your connection and retry.",
  "screening.check.noPhotos": "Upload at least one photo before finishing.",
  "screening.stats.title": "Provider scoreboard",
  "screening.stats.description":
    "Gate volume, conditional precision among emitted findings, sampled healthy-verdict false-negative rate, and cross-check agreement per provider ({days}d window). These sampled metrics are not full sensitivity or specificity.",
  "screening.stats.provider": "Provider",
  "screening.stats.gateRuns": "Gate calls",
  "screening.stats.flagRate": "Flag rate",
  "screening.stats.errors": "Errors",
  "screening.stats.latency": "Avg latency",
  "screening.stats.crossCheck": "Cross-checks",
  "screening.stats.agreement": "Agreement",
  "screening.stats.confirmed": "Confirmed",
  "screening.stats.rejected": "Rejected",
  "screening.stats.pending": "Pending",
  "screening.stats.positivePrecision": "Positive precision (reviewed flags)",
  "screening.stats.healthyFalseNegative": "Healthy-control misses",
  "screening.stats.metricWithInterval": "{rate}% (95% CI {low}–{high}; {reviewed} reviewed, {pending} pending)",
  "screening.stats.pendingOnly": "— ({pending} pending)",
  "screening.check.discardPhoto": "Discard selected photo",
  "screening.stats.unavailable": "Screening statistics are unavailable. Try again.",
  "screening.stats.stale": "Screening statistics could not refresh. Showing the last available results.",
  "language.recovery.en": "Language could not load. Reconnect and retry, or continue in English.",
  "language.recovery.te": "భాష లోడ్ కాలేదు. ఇంటర్నెట్‌కు కనెక్ట్ చేసి మళ్లీ ప్రయత్నించండి లేదా ఆంగ్లంలో కొనసాగించండి.",
  "language.recovery.retry": "Retry / మళ్లీ ప్రయత్నించండి",
  "screening.stats.empty": "No model runs recorded yet.",
  "screening.export.button": "Export dataset",
  "screening.export.done_one": "Dataset exported ({count} record).",
  "screening.export.done": "Dataset exported ({count} records).",
  "screening.list.loadFailed": "Could not load the screening photos.",
  "screening.crops.title": "Goats in this photo",
  "screening.crops.goat": "Goat",
  "screening.crops.none": "No goats were detected — the whole photo was screened.",
  "screening.detail.crossCheck": "Cross-check",
  "screening.detail.agrees": "Second model agrees",
  "screening.detail.disagrees": "Models disagree",
  "screening.review.confirm": "Confirm",
  "screening.review.reject": "Reject",
  "screening.review.qualityControl": "Quality-control review",
  "screening.review.noVisibleAbnormality": "No visible abnormality",
  "screening.review.visibleAbnormality": "Visible abnormality found",
  "screening.review.outcomeHidden": "The model outcome and confidence are hidden until this neutral quality-control review is completed.",
  "screening.review.outcomeHiddenShort": "Outcome hidden pending review",
  "screening.review.conflict": "Already reviewed — refresh to see the current status.",
  "screening.review.reviewed": "Reviewed",
  "screening.severity.mild": "Mild",
  "screening.severity.moderate": "Moderate",
  "screening.severity.severe": "Severe",

  "owner.title": "All farms",
  "owner.description": "One screen across every farm you own — attention first, benchmarks beside it.",
  "owner.noAccess.title": "Owners only",
  "owner.noAccess.description": "The cross-farm console is available to farm owners only.",
  "owner.overview.title": "Farm attention board",
  "owner.overview.description": "Worst first: overdue duties, today's progress, kidding watch, holds and screening flags.",
  "owner.overview.loadFailed": "Could not load the cross-farm overview.",
  "owner.overview.empty": "No farms yet",
  "owner.overview.emptyDescription": "Farms you own will appear here with their headlines.",
  "owner.overview.farm": "Farm",
  "owner.overview.active": "Active animals",
  "owner.overview.overdue": "Overdue",
  "owner.overview.today": "Today done",
  "owner.overview.watch": "Kidding watch",
  "owner.overview.holds": "On hold",
  "owner.overview.flags": "Screening flags",
  "owner.overview.monthNet": "Month net",
  "owner.overview.open": "Open farm",
  "owner.benchmarks.title": "Benchmarks",
  "owner.benchmarks.description": "Performance per farm over the last {days} days — compare farms against each other.",
  "owner.benchmarks.window": "Benchmark window",
  "owner.benchmarks.days": "{days}d",
  "owner.benchmarks.empty": "No benchmark data in this window yet.",
  "owner.benchmarks.conception": "Conception",
  "owner.benchmarks.kidMortality": "Kid mortality",
  "owner.benchmarks.dailyGain": "Daily gain",
  "owner.benchmarks.feedPerKg": "Feed ₹/kg gained",
  "owner.benchmarks.profitPerSold": "₹ per animal sold",
  "owner.benchmarks.sold": "Sold",

  "worker.title": "My duties",
  "worker.description": "Today's and overdue duties for your shift.",
  "worker.offlineBadge": "Offline",
  "worker.queued": "{count} saved — will send when online",
  "worker.endShift": "End shift",
  "worker.endShiftConfirm.title": "Unsent duties",
  "worker.endShiftConfirm.description_one": "{count} saved duty has not been sent yet. It will stay on this tablet for you to send or review after signing in again.",
  "worker.endShiftConfirm.description_many": "{count} saved duties have not been sent yet. They will stay on this tablet for you to send or review after signing in again.",
  // security-10: End shift when the tablet could not read its saved duties (or
  // that read did not answer within five seconds). Signing out deletes
  // nothing, so the worker can still end the shift.
  "worker.endShiftConfirm.title_unknown": "End shift?",
  "worker.endShiftConfirm.description_unknown": "This tablet could not check its saved duties. Ending the shift will not delete any duties saved on this tablet.",
  "worker.endShiftConfirm.confirm": "Keep duties and end shift",
  // security-07: the PIN pad after an End shift the server never heard.
  "worker.endShift.pendingRevocation": "Sign-out will finish when the tablet is back online.",
  "worker.receipts.title": "Saved duties and delivery receipts",
  "worker.receipts.description": "Only your duties for this farm appear here. Offline drafts require your confirmation after sign-in. Other duties needing review stay saved: check what happened with your manager before recording another action. Download receipts to keep a copy.",
  "worker.receipts.task": "Duty {id}",
  "worker.receipts.pending": "Waiting to send",
  "worker.receipts.review": "Needs review — kept on this tablet",
  "worker.receipts.reviewCount": "{count} need review",
  "worker.receipts.confirmOffline": "Confirm this offline action",
  "worker.receipts.discardOffline": "Discard this offline draft",
  "worker.receipts.reviewHelp": "Check what happened with your manager. You can retry the same saved action or dismiss its receipt.",
  "worker.receipts.retry": "Retry saved action",
  "worker.receipts.retrySuccess": "Saved action is ready to send again.",
  "worker.receipts.retryFailed": "This saved action could not be retried. It remains saved for review.",
  "worker.receipts.dismiss": "Dismiss receipt",
  "worker.receipts.dismissTitle": "Dismiss this review receipt?",
  // duties-11: the duty is shown above this sentence, as the panel shows it.
  "worker.receipts.dismissDescription": "This receipt will be removed from this tablet. Download your receipts first if you need to keep a copy.",
  "worker.receipts.dismissConfirm": "Dismiss receipt",
  "worker.receipts.dismissSuccess": "Review receipt dismissed.",
  "worker.receipts.dismissFailed": "This review receipt could not be dismissed. It remains saved.",
  "worker.receipts.offlineConfirmed": "Offline action confirmed. It will send when connected.",
  "worker.receipts.offlineConfirmFailed": "This offline action could not be confirmed. It remains saved for review.",
  "worker.receipts.offlineDiscarded": "Offline draft discarded.",
  "worker.receipts.offlineDiscardFailed": "This offline draft could not be discarded. It remains saved for review.",
  "worker.receipts.sent": "Accepted by the server",
  "worker.receipts.export": "Download my receipts",
  // duties-10: the saved-duties panel's two lists, and the button under the
  // newest 20 accepted receipts.
  "worker.receipts.needsAction": "Waiting to send or needing review",
  "worker.receipts.acceptedList": "Accepted receipts",
  "worker.receipts.showAllAccepted": "Show all {count} accepted receipts",
  // duties-11: what each saved action is. {title} is the duty's title as the
  // tablet showed it (worker.receipts.task for one saved before this update);
  // Done or Skip comes from the saved request. Then the animal when the title
  // does not name it, the due date and when it was recorded, and a mark on
  // every action recorded on the offline page.
  "worker.receipts.completedLine": "Completed: {title}",
  "worker.receipts.skippedLine": "Skipped: {title}",
  "worker.receipts.animal": "Animal {tag}",
  "worker.receipts.due": "Due {date}",
  "worker.receipts.recordedAt": "Recorded {time}",
  "worker.receipts.recordedOffline": "Recorded without sign-in",
  "worker.receipts.offlineHelp": "Confirm only if you recorded this yourself. If not, discard it.",
  "worker.overdueSection": "Overdue",
  "worker.todaySection": "Today",
  "worker.moreDutiesAtLeast_one": "At least {count} more duty not shown — ask a manager for the full board.",
  "worker.moreDutiesAtLeast_many": "At least {count} more duties not shown — ask a manager for the full board.",
  "worker.remainingDutyCountUnknown": "The full duty count is unavailable — ask a manager for the full board.",
  "worker.moreDuties_one": "{count} more duty not shown — ask a manager for the full board.",
  "worker.moreDuties_many": "{count} more duties not shown — ask a manager for the full board.",
  "worker.empty.title": "No duties right now",
  "worker.empty.description": "Nothing is due today or overdue for you. Good work!",
  // UI-069: the board failed to load. It names the Retry button it sits above.
  "worker.loadFailed.title": "Duties could not load",
  "worker.loadFailed.description": "This is not an empty list. Check the signal and tap Retry.",
  // ui-bug-02-fu: the server answered with an error, so the signal is fine.
  "worker.loadFailed.server": "The server answered with an error. Tap Retry; if it keeps happening, tell the manager.",
  "worker.complete": "Done",
  "worker.skip": "Skip",
  // duties-07 (UI-053): a duty the verifier sent back, on the tablet's card
  // and the offline page; {note} is the verifier's own words.
  "worker.card.sentBack": "Sent back",
  "worker.card.sentBackNote": "Sent back: {note}",
  // duties-09 (UI-053): what the tablet holds for a duty card: a Done or
  // Skip saved and waiting to send, one that needs checking (a refusal, an
  // offline draft, a save left too long), or one sent after the board was
  // read, shown as done until the board reloads.
  "worker.card.saved": "Saved on tablet",
  "worker.card.needsReview": "Needs checking",
  "worker.card.sent": "Sent",
  // duties-05 (UI-012): a form duty's one button names the job; any other
  // form duty says "Record details" (the key keeps its old name).
  "worker.openForm": "Record details",
  "worker.recordVaccination": "Record vaccination",
  "worker.recordDeworming": "Record deworming",
  "worker.recordScan": "Record scan result",
  "worker.recordKidding": "Record kidding",
  // The board refuses to save a Done for a form duty.
  "worker.formRequired": "Use the Record button for this duty.",
  "worker.completedToast": "Marked done.",
  "worker.skippedToast": "Skipped.",
  "worker.queuedToast": "Saved — will send when online.",
  "worker.offlineDraftSaved": "Draft saved — sign in as this worker to review and confirm it before sending.",
  "worker.queueFull": "Too many saved duties — reconnect before saving more.",
  // security-10: the shell's alert when the tablet could not read its saved
  // duties (its storage failed), never the full-queue sentence above.
  "worker.outboxUnreadable": "This tablet could not read its saved duties, so it cannot send them right now. If this keeps happening, tell the manager.",
  "worker.genericError": "Something went wrong.",
  // frontend-02: a refusal the board has no sentence for; {code} is E and
  // the HTTP status (E409). The server's own words stay on the receipt.
  "worker.unknownError": "Not saved — tell the manager ({code})",
  // duties-fu-03: the weighing round refused for missing weights. The tablet
  // has no animal pages, so the weigh sheet goes to the manager.
  "worker.weighingNeedsWeights":
    "No weights are recorded for this round yet. Give the weigh sheet to the manager; after the weights are entered, tap Done again. If nobody could weigh, tell the manager.",
  "worker.staleBoard": "Could not refresh duties. Showing the board last checked {date}. Actions remain available and are saved on this tablet for server reconciliation.",
  "worker.staleActionSuffix": "saved against the last checked board",
  "worker.dutyDiscarded": "Shift or farm changed — this saved duty was not sent.",
  "worker.offlineRejected_one": "{count} saved duty was rejected by the server — please check the board.",
  "worker.offlineRejected_many": "{count} saved duties were rejected by the server — please check the board.",
  "worker.login.title": "Who is working?",
  "worker.login.description": "Tap your name, then enter your PIN.",
  "worker.login.pinLabel": "PIN",
  "worker.login.signIn": "Sign in",
  "worker.login.deleteDigit": "Delete digit",
  "worker.login.wrongPin": "Wrong PIN — try again.",
  "worker.login.networkError":
    "No connection — the PIN never reached the server. Check the network and try again.",
  "worker.login.loadFailed": "Could not load the worker list. Check your connection.",
  "worker.login.retry": "Retry",
  // ui-bug-09: the tablet's roster switched off on the server, and a roster
  // with nobody on it yet.
  "worker.roster.disabled": "Tablet sign-in is off on this server. Ask the manager.",
  "worker.roster.empty": "No workers have a tablet PIN yet — a manager can set PINs on the Team page.",
  // security-02 (UI-047): each roster failure says what happened. On a 429 or
  // with no signal the tablet shows the names it saved the last time they
  // loaded, so the PIN pad stays one tap away.
  "worker.roster.rateLimited": "Too many tries — wait {minutes} minutes.",
  "worker.roster.rateLimited_one": "Too many tries — wait 1 minute.",
  "worker.roster.offlineSaved": "No signal — showing saved names.",
  "worker.roster.offlineNone": "No signal — names will load when the tablet is back online.",
  // security-02 (UI-046): only the owner or a team manager of the tablet's
  // farm can move it to another farm; the roster's one-tap "Change farm" is gone.
  "worker.manageTablet": "Manager: set this tablet up for another farm",
  "worker.manageTablet.description":
    "Only the owner or a team manager of this tablet's farm can do this. After you sign in, the tablet leaves this farm and you choose its new farm.",
  "worker.manageTablet.refused":
    "Only the owner or a team manager of this tablet's farm can move it. The tablet stays on its farm.",
  "worker.manageTablet.failed":
    "The tablet could not be taken off this farm — check the signal and try again. It stays on its farm.",
  // security-11: someone is still signed in, but the farm list did not load
  // after the PIN sign-in or a reload (no signal, the server restarting).
  "worker.farmUnavailable.title": "The farm did not load",
  "worker.farmUnavailable.description":
    "You are still signed in. Check the signal and tap Retry. If someone else needs the tablet, tap End shift.",
  "worker.needFarm.title": "No farm on this tablet",
  "worker.needFarm.description": "A manager must set this tablet's farm once from the farm picker.",
  "worker.setup.title": "Set up this tablet",
  "worker.setup.description": "One-time setup: a manager or owner signs in and picks this tablet's farm. Workers then sign in daily with just their PIN.",
  "worker.setup.email": "Email",
  "worker.setup.password": "Password",
  "worker.setup.code": "Verification code",
  "worker.setup.codeHint": "6-digit code from your authenticator app, or a recovery code.",
  "worker.setup.continue": "Continue",
  "worker.setup.chooseFarm": "Choose this tablet's farm",
  "worker.setup.failed": "Sign-in failed. Check your details and try again.",
  "worker.setup.noFarms": "This account has no farms to pin.",
  "worker.setup.pinnedToast": "Tablet farm pinned.",
  "worker.setup.enrollFailed":
    "Tablet farm pinned, but the tablet did not get its own sign-in allowance, so busy traffic can still block its name list. Ask the owner or a team manager to set it up again.",

  "farmSelect.signOut": "Sign out",
  "farmSelect.title": "Your farms",
  "farmSelect.subtitle": "Choose a farm to continue, or create a new one below.",
  "farmSelect.empty": "No farms yet — create your first one below.",
  // security-11: signed in, but the farm list could not be read (no
  // connection, a server restart, a busy server). Never the empty state above.
  "farmSelect.loadFailed.title": "Couldn't load your farms",
  "farmSelect.loadFailed.description":
    "You are still signed in. This does not mean you have no farms: check the connection and tap Retry.",
  "farmSelect.createTitle": "Create a farm",
  "farmSelect.createDescription": "Set up a new goat farm. You will be the owner and can invite workers.",
  "farmSelect.nameLabel": "Farm name",
  "farmSelect.namePlaceholder": "e.g. Lakshmi Goat Farm",
  "farmSelect.timezoneLabel": "Farm timezone",
  "farmSelect.createButton": "Create farm",
  "farmSelect.creating": "Creating…",
  "farmSelect.opening": "Opening…",
  "farmSelect.openFarm": "Open",
  "farmSelect.current": "current",
  "farmSelect.multiOwner": "Owners can manage multiple farms.",
  "farmSelect.locationLabel": "Location (optional)",
  "farmSelect.locationPlaceholder": "Village, district or landmark",
  "farmSelect.timezoneHint": "IANA name used for due dates and daily records, for example Asia/Kolkata.",
  "farmSelect.ownerRole": "Owner",
  "farmSelect.permissionsFailed": "Could not load permissions for this farm.",
  "farmSelect.createFailed": "Could not create the farm.",
  "farmSelect.errors.nameRequired": "Name is required",
  "farmSelect.errors.nameTooLong": "Farm name must be at most 120 characters",
  "farmSelect.errors.locationTooLong": "Location must be at most 120 characters",
  "farmSelect.errors.timezoneRequired": "Timezone is required",
  "farmSelect.errors.timezoneTooLong": "Timezone must be at most 64 characters",
  "farmSelect.errors.timezoneInvalid": "Enter a real location timezone",
  "noaccess.title": "No farm modules assigned",
  "noaccess.description": "Your role does not include any module yet. Ask the farm owner to grant access, or choose another farm.",
  "noaccess.chooseFarm": "Choose another farm",

  "serverErrors.invalidPin": "That PIN is wrong.",
  "serverErrors.tooManyAttempts": "Too many attempts — wait a few minutes and try again.",
  // platform-01: the account's write limit refused a fresh save (it did not run).
  "serverErrors.tooManySaves":
    "Too many saves from this account on this farm in a short time, so this was not saved. Wait {minutes} minutes, then try again.",
  "serverErrors.tooManySaves_one":
    "Too many saves from this account on this farm in a short time, so this was not saved. Wait 1 minute, then try again.",
  "serverErrors.kiddingNeedsPregnancy": "Kidding needs a confirmed pregnancy record.",
  "serverErrors.acidifierForDoes":
    "Not recorded: this feed contains ammonium chloride, and this bucket can hold pregnant or nursing does. If it was really fed, tick the confirmation and record it again.",
  "serverErrors.quarantineRoundAddition": "This animal is in purchase-batch quarantine. Tick the confirmation to add it anyway.",
  "serverErrors.nothingLeftToRecord":
    "Every animal of this batch already had this dose, so nothing new is recorded. Leave the cost and the suspected-disease box empty.",
  // health-06: a combined ET + Tetanus duty recorded with a disease target the
  // server cannot read and without both vaccines ticked.
  "serverErrors.combinedTargetUnreadable":
    "This duty's vaccine gives ET and Tetanus (TT) in one dose, and the app could not find either name in the disease target. Write both (for example ET + TT), leave it empty, or tick both vaccines.",
  // quarantine-v2 (H06-PARTIAL), repair 3: a quarantine ET + TT step recorded
  // with one vaccine ticked and a product that gives the other too.
  "serverErrors.oneVaccineProduct":
    "Not recorded: the vaccine you chose gives more than the one vaccine you ticked (an ET + TT vial gives both ET and Tetanus (TT)). If you gave that vial, tick both vaccines. If you gave only one vaccine, choose the vial of that vaccine alone.",
  "serverErrors.feedPriceNeedsFinance": "Only someone who records money can enter a feed price.",
  "serverErrors.feedingVoidNotAllowed":
    "Only a manager can cancel another worker's entry or one from an earlier day.",
  "serverErrors.feedingAlreadyCancelled": "This entry was already cancelled.",
  // hfu-09: a refused health-record void.
  "serverErrors.withdrawalVoidAck":
    "This record holds a medicine withdrawal. Tick the confirmation to void it.",
  "serverErrors.healthAlreadyVoided": "This record is already voided.",
  "serverErrors.healthVoidOwnerOnly": "Only the farm owner can void this record.",
  "serverErrors.roleChangeNoticeClosed":
    "This notice was already answered or no longer applies. The page now shows the role as it is.",
  "serverErrors.roleChangeOwnerOnly": "Only the farm owner can answer this notice.",
  // security-01: a tablet PIN is set only on an active member who is not the owner.
  "serverErrors.pinMembershipInactive":
    "This worker is deactivated. Activate them first, then set the tablet PIN.",
  "serverErrors.pinFarmOwner": "The farm owner signs in with a password, not a tablet PIN.",
  "serverErrors.weighingNeedsWeights":
    "Record the weights first: open each animal and use Record weight. If the round cannot be done, skip it with a reason.",
  "serverErrors.lifecycleConflict": "This action no longer matches the current state — refresh and try again.",
  "serverErrors.quotaExceeded": "A limit for this farm is full — finish or clear existing items first.",
  "serverErrors.staleState": "This changed elsewhere — reload the latest version and try again.",
  // frontend-02: a refusal's reason code with its parameters
  // (lib/server-error-phrases.ts reasonSentence).
  "serverErrors.withdrawal": "Sale or cull is blocked: medicine withdrawal until {until}.",
  "serverErrors.movementRestricted":
    "Blocked by a movement restriction. Record a health clearance first.",
  "serverErrors.inQuarantine":
    "This goat is in quarantine until {release_date}; it leaves through the batch release duty.",
  "serverErrors.inQuarantinePen":
    "This goat is still in the quarantine pen, so it cannot be sold. Move it out of quarantine first.",
  "serverErrors.notPregnant":
    "This doe has no live pregnancy, so she cannot move to a pregnancy pen.",
  "serverErrors.illegalMove": "{from} cannot move to {to}. Allowed: {allowed}.",
  "serverErrors.illegalMoveNoneAllowed":
    "{from} cannot move to {to}. No pen can be chosen by hand from {from}.",
  "serverErrors.feedShortage":
    "Only {available} kg of {mix} is mixed; this needs {needed} kg. Mix more first.",
  "serverErrors.ownerDeleteBlocked":
    "You own a farm, so this account cannot be deleted. First transfer the farm to an active team member who signs in with a password (Team page).",
  // hfu-16: the record route's next-due confirmation and the chronology
  // refusal of a date before the purchase date. health-fu-04: the date is
  // checked first, since a farm dose mis-dated before the purchase must not
  // be saved as the seller's (it would lose the farm's withdrawal date).
  "serverErrors.nextDueShortGap":
    "The next-due date is very close to this dose. Check it, and tick the confirmation if the vet set it.",
  "serverErrors.healthBeforePurchase":
    "This date is before the animal was bought. Check the date first: if the farm gave this dose, correct it. Only for a dose the seller gave, tick ‘Given before this animal was bought’.",
  // The same refusal where that box is not offered (a pen, a batch, a
  // treatment, a linked duty). {tag} is the animal the server named.
  "serverErrors.healthBeforePurchaseOther":
    "{tag} was bought after this date, so it did not get this dose here. Check the date, or record the dose for the other animals one by one.",
  // health-fu-04: the record route refused the seller's box for an animal
  // with no purchase date (born on the farm), or a dose dated on or after it.
  "serverErrors.beforePurchaseNotBought":
    "Only a bought animal's dose, dated on or before its purchase date, can be marked ‘Given before this animal was bought’. Untick the box.",
  // quarantine-v2: the seller's card, the drench-later ticks, the quarantine
  // pen's vaccines and a quarantine goat's round addition near her drench.
  "serverErrors.sellerCardScope":
    "‘I saw the seller's card’ goes only with ‘Given before this animal was bought’. Untick it.",
  "serverErrors.drenchLaterScope":
    "‘Not drinking: drench later’ is only for a quarantine drench duty's list.",
  "serverErrors.drenchLaterNotListed":
    "A goat ticked ‘Not drinking: drench later’ is no longer on this drench's list. Review the list again.",
  "serverErrors.quarantinePenVaccine":
    "The quarantine pen's bought goats get their vaccines from their batch's quarantine duties: record the dose from the duty, or one goat at a time.",
  "serverErrors.quarantineAdditionNearDrench":
    "A goat you picked is in purchase-batch quarantine within a week of her quarantine drench (or her drench is still owed): her quarantine duties give this vaccine after it.",
  // hfu-10: the pen write would record a product twice the same day.
  "serverErrors.sameDayRepeat":
    "Some of these animals already have this product recorded for this date. Review the pen again.",
  // health-fu-02: a pen set whose animals have the product recorded within 7
  // days of its date, without the vet's tick.
  "serverErrors.recentDose":
    "Not saved: some of these animals already have this medicine recorded in the last 7 days. Check the date; tick the box only if the vet ordered a repeat.",
  // health-fu-03: an ET-giving record for animals that had an ET dose within
  // 14 days of its date, without the vet's tick. {tag} is one tag, or several
  // that had it the same day; the Many form lists each with its own date.
  "serverErrors.etRepeat":
    "Not saved: {tag} had an ET dose on {date}. Tick a box below: the vet ordered another, or it was already given.",
  "serverErrors.etRepeatMany":
    "Not saved: these animals had an ET dose within 14 days of this date: {animals}. Tick a box below: the vet ordered another, or it was already given.",
  "serverErrors.alreadyTerminal": "This animal is already sold, dead or culled — refresh the board.",
  // breeding-02: a service dated on or after the day its buck left the herd.
  "serverErrors.sireLeftHerd":
    "{tag} left the herd on {date}. Only services dated before that day can be recorded for him: check the breeding date, or pick the buck who served.",
  // breeding-fu-01: a herd buck named for a pregnancy from an estimated
  // service date who was not in the herd on that date.
  "serverErrors.sireNotInHerd": "{tag} was not in the herd on the estimated service date.",
  // breeding-fu-02: a dam that kidded in her purchase quarantine waits for her
  // batch's release (weaning, its skip, a new pregnancy); a doe in the
  // quarantine pen with no release coming leaves it before a pregnancy or a
  // kidding is recorded.
  "serverErrors.awaitsQuarantineRelease":
    "This doe is waiting for her batch's quarantine release; complete the release first.",
  "serverErrors.quarantineNoRelease":
    "{tag} is in the quarantine pen with no batch release pending. She must be moved out of quarantine before this can be recorded.",
  // ui-bug-05: a typed tag in a purchase batch's B12-01 shape (an animal, a
  // kid, a batch's ear tags).
  "serverErrors.tagReserved": "Tags like B12-01 are reserved for purchase batches.",
  // animals-fu-02: a batch's tag won by a concurrent save (the 409s of POST
  // /api/purchases/new): its ear tags, or its generated B12-01 numbers.
  "serverErrors.earTagRace":
    "Another save took this ear tag at the same moment; check the tags and save again.",
  "serverErrors.generatedTagRace":
    "Another save took these batch tags at the same moment; save again.",
  // decision-7-extras: the kept-for-breeding refusals (a female, a female batch).
  "serverErrors.retainAsSireMale": "Only a male can be kept for breeding.",
  "serverErrors.sirePurposeMale": "Only a batch of males can be bought as breeding bucks.",
  "serverErrors.notAssigned": "This duty is not assigned to you.",
  "serverErrors.taskNotPending": "This duty is already closed.",
  "serverErrors.useLinkedForm": "Close this duty through its linked form.",
  "serverErrors.notDueYet": "This duty is not due yet.",
  "serverErrors.currentPasswordIncorrect": "Your current password is incorrect.",
  // security-04: a two-factor account's password change, deletion or farm
  // transfer sent without the authenticator (or recovery) code.
  "serverErrors.stepUpCodeRequired": "Enter the code from your authenticator app.",
  // security-05: two-factor switched on, or new recovery codes made, three
  // times within the hour.
  "serverErrors.totpActivationLimited":
    "You have turned on two-factor or made new recovery codes too many times. Try again in an hour.",
  "serverErrors.mustChangePassword": "This password was set by the farm owner — change it before using the farm.",
  "serverErrors.idempotencyConflict": "This action was already completed with different details. Refresh and check.",
  "serverErrors.batchTooManyPhotos": "Too many photos in this walkthrough.",
  "serverErrors.quotaWait": "Too many requests — wait a moment and retry.",
  "serverErrors.sessionExpired": "Your session ended — sign in again.",
  "serverErrors.farmNotFound": "Farm not found.",
  "serverErrors.permissionDenied": "Your role does not allow this action.",
  "serverErrors.validationRejected":
    "The server rejected these values. Check the entered data and try again.",

  // ---------- team: per-worker notification preferences (playbook ITEM 4.6) ----------
  "team.notifications.action": "Notifications",
  "team.notifications.title": "Notifications — {name}",
  "team.notifications.description":
    "Choose the phone number and which alert classes this worker receives by SMS. The farm owner enters and confirms the number; a delegated team manager may view but not change it.",
  "team.notifications.noneYet": "No preferences set yet — every alert starts switched off.",
  "team.notifications.phoneLabel": "Phone number *",
  "team.notifications.phonePlaceholder": "e.g. 9876543210",
  "team.notifications.phoneInvalid": "Enter 10–19 digits, optionally starting with +.",
  "team.notifications.classesTitle": "Alerts",
  "team.notifications.classesHint": "Switch on each alert class this worker should receive.",
  "team.notifications.class.daily_digest": "Daily digest",
  "team.notifications.class.screening_flags": "Screening flags",
  "team.notifications.class.kidding_watch": "Kidding watch",
  "team.notifications.class.overdue_critical": "Overdue critical",
  "team.notifications.class.feed_reorder": "Feed reorder",
  "team.notifications.class.movement_restriction": "Movement restriction",
  "team.notifications.verified": "Number verified with the worker",
  "team.notifications.verifiedHint":
    "The owner confirms the number with the worker in person; there is no SMS verification round-trip.",
  "team.notifications.readOnlyHint": "Only the farm owner can change notification settings.",
  "team.notifications.saving": "Saving…",
  "team.notifications.retrySave": "Retry save",
  "team.notifications.savedToast": "Notification settings saved.",
  // ui-bug-09: the Team page's one line in place of every SMS control when
  // this server sends no SMS.
  "team.sms.notAvailable": "SMS alerts are not switched on for this server.",

  // ---------- dashboard page (playbook ITEM 5.1) ----------
  // Every string the dashboard renders besides the advisory above; the
  // species nouns ("kidding", "doe") are baked in per the goat-only
  // farmVocabulary, mirroring how nav.kidding carries them.
  "dashboard.title": "Dashboard",
  "dashboard.titleFarm": "{farm} — Dashboard",
  "dashboard.description": "Herd overview — tasks, breeding dates and recent weights.",
  "dashboard.loading": "Loading the dashboard…",
  "dashboard.loadFailed": "Could not load the dashboard.",
  "dashboard.retry": "Retry dashboard",
  "dashboard.withheldStat": "Requires {permission} access",
  "dashboard.previewCap":
    "Dashboard operational previews are capped at {previewLimit} rows; recent weights are capped at {weightsLimit}. Exact totals are shown, and the operational links open the full registers.",

  "dashboard.welcome.title": "Welcome to your new farm",
  "dashboard.welcome.description":
    "Set up in three steps — everything else on this page fills in as you go.",
  "dashboard.welcome.step1Title": "Add your first animals",
  // animals-01: the owner starts with the goats already on the farm (no
  // quarantine); anyone else adding animals records new purchases.
  "dashboard.welcome.step1Description":
    "Add the goats you already own (no quarantine) — tags are how the whole farm connects.",
  "dashboard.welcome.step1Cta": "Add goats you own",
  "dashboard.welcome.step1NewPurchaseDescription":
    "Add each goat as it is bought: it starts its 45-day quarantine. The owner adds the goats already on the farm.",
  "dashboard.welcome.step1NewPurchaseCta": "Add animal",
  "dashboard.welcome.step2Title": "Record a purchase batch",
  "dashboard.welcome.step2Description":
    "Buying animals? A batch auto-creates their 45-day quarantine plan.",
  "dashboard.welcome.step2Cta": "Open purchases",
  "dashboard.welcome.step3Title": "Log today's work",
  "dashboard.welcome.step3Description":
    "Feeding, health events and tasks live here — check in each morning.",
  "dashboard.welcome.step3Cta": "Open tasks",

  "dashboard.stat.active": "Active animals",
  "dashboard.stat.females": "Females",
  "dashboard.stat.males": "Males",
  "dashboard.stat.sold": "Sold (all time)",
  "dashboard.stat.tasks": "Tasks due + overdue",

  "dashboard.overdue.title": "Overdue tasks ({count})",
  "dashboard.overdue.viewAll": "View all overdue tasks",
  "dashboard.openAction": "Open",
  "dashboard.viewAction": "View",
  "dashboard.actionUnavailable": "Action unavailable",
  "dashboard.showingOf": "Showing {shown} of {total}.",

  "dashboard.today.titleCount": "Today's tasks ({count})",
  "dashboard.today.title": "Today's tasks",
  "dashboard.today.viewAll": "View all",
  "dashboard.today.withheldTitle": "Today's tasks require tasks access.",
  "dashboard.today.withheldDescription":
    "Ask an admin to grant tasks.view to see today's duties here.",
  "dashboard.today.empty": "Nothing due today.",

  "dashboard.kiddings.titleCount": "Kiddings due or overdue ({count})",
  "dashboard.kiddings.title": "Kiddings due or overdue",
  "dashboard.kiddings.viewRegister": "View the kidding register",
  "dashboard.kiddings.withheldTitle": "Kiddings require breeding access.",
  "dashboard.kiddings.withheldDescription":
    "Ask an admin to grant breeding.view to see kiddings due here.",
  "dashboard.kiddings.empty": "No kiddings due.",
  "dashboard.kiddings.emptyDescription":
    "Confirmed pregnancies appear here as their due dates approach.",
  "dashboard.kiddings.duePrefix": "due {date}",
  "dashboard.kiddings.parentFallback": "Doe #{id}",

  "dashboard.breedingLink": "Breeding",
  "dashboard.ultrasounds.titleCount": "Ultrasounds due in 7 days ({count})",
  "dashboard.ultrasounds.title": "Ultrasounds due in 7 days",
  // ui-bug-07: the card is a farm-wide breeding section, like Kiddings.
  "dashboard.ultrasounds.withheldTitle": "Ultrasounds require breeding access.",
  "dashboard.ultrasounds.withheldDescription":
    "Ask an admin to grant breeding.view to see pregnancy-check scans due here.",
  "dashboard.ultrasounds.empty": "No ultrasounds due.",
  "dashboard.ultrasounds.emptyDescription":
    "Pregnancy-check scans scheduled in the next 7 days appear here.",
  "dashboard.ultrasounds.recordResult": "Record result",

  "dashboard.suggestions.titleCount": "Ready to move ({count})",
  "dashboard.suggestions.title": "Ready to move",
  "dashboard.suggestions.viewHerd": "View herd",
  "dashboard.suggestions.withheldTitle": "Move suggestions require animal and breeding access.",
  "dashboard.suggestions.withheldDescription":
    "Ask an admin to grant animals.view and breeding.view to see which animals are ready to move.",
  "dashboard.suggestions.empty": "No move suggestions.",
  "dashboard.suggestions.emptyDescription":
    "When an animal is ready for the next pen, the move appears here.",
  "dashboard.suggestions.showingOf": "Showing {shown} of {total} move suggestions.",

  "dashboard.cull.bannerPrefix": "{count} cull candidate(s) —",
  "dashboard.cull.seeBreeding": "see breeding page",
  "dashboard.cull.flaggedInRecords": "flagged in breeding records",

  "dashboard.restrictions.title": "Movement restrictions ({count})",
  "dashboard.restrictions.banner":
    "These animals cannot move, breed or be sold until a vet records a referenced clearance.",
  "dashboard.restrictions.showingOf": "Showing {shown} of {total} held animals.",

  "dashboard.insurance.title": "Insurance renewals due soon ({count})",
  "dashboard.insurance.inDays": "(in {days}d)",
  "dashboard.insurance.overdue": "({days}d overdue)",
  "dashboard.insurance.viewRegister": "View the insurance register",

  "dashboard.buckets.title": "Herd by bucket",
  "dashboard.buckets.withheldTitle": "Bucket counts require animals access.",
  "dashboard.buckets.withheldDescription":
    "Ask an admin to grant animals.view to see the herd by bucket here.",
  "dashboard.buckets.centerLabel": "active animals",

  "dashboard.weights.title": "Recent weight records",
  "dashboard.weights.withheldTitle": "Weight records require animals access.",
  "dashboard.weights.withheldDescription":
    "Ask an admin to grant animals.view to see recent weight records here.",
  "dashboard.weights.empty": "No weight records yet.",
  "dashboard.weights.emptyDescription": "Weights you record will show up here.",
  "dashboard.weights.addFirst": "Add your first animal",
  "dashboard.weights.showingOf": "Showing {shown} of {total} recent weight records.",

  "dashboard.col.due": "Due",
  "dashboard.col.task": "Task",
  "dashboard.col.open": "Open",
  "dashboard.col.femaleParent": "Doe",
  "dashboard.col.record": "Record",
  "dashboard.col.animal": "Animal",
  "dashboard.col.reason": "Reason",
  "dashboard.col.moveTo": "Move to",
  "dashboard.col.bucket": "Bucket",
  "dashboard.col.heldSince": "Held since",
  "dashboard.col.policy": "Policy",
  "dashboard.col.insurer": "Insurer",
  "dashboard.col.renewalDate": "Renewal date",
  "dashboard.col.date": "Date",
  "dashboard.col.weight": "Weight",
  "dashboard.col.notes": "Notes",

  // ---------- reports page (playbook ITEM 5.1) ----------
  "reports.title": "Reports",
  "reports.description": "Key herd, breeding and mortality numbers at a glance.",
  "reports.loading": "Loading reports…",
  "reports.loadFailed": "Could not load the reports.",
  "reports.retry": "Retry reports",
  "reports.financialSummary": "Financial summary →",
  "reports.withheld": "Requires {permission} access",

  "reports.summary.titleCount": "Herd summary ({count} active)",
  "reports.summary.title": "Herd summary",
  "reports.summary.description":
    "Headcount and average weight per bucket, plus sex and status totals.",
  "reports.summary.femalesActive": "Females (active)",
  "reports.summary.malesActive": "Males (active)",
  "reports.summary.allTimeSuffix": "(all time)",

  "reports.col.bucket": "Bucket",
  "reports.col.heads": "Heads",
  "reports.col.avgWeight": "Avg weight",

  "reports.breeding.title": "Breeding performance",
  "reports.breeding.description":
    "Conception, kidding and twinning rates across all breeding records. A pregnancy confirmed by ultrasound counts as a conception even if it was later lost.",
  "reports.breeding.records": "Breeding records",
  "reports.breeding.conceptionRate": "Conception rate (ultrasound-confirmed / completed)",
  "reports.breeding.firstCycle": "First-cycle success",
  "reports.breeding.kiddingsRecorded": "Kiddings recorded",
  "reports.breeding.aliveYoungPerParturition": "Alive kids per kidding",
  "reports.breeding.twinRate": "Twin rate (≥2 kids)",
  "reports.breeding.cullCandidates": "Cull candidates",
  "reports.breeding.showingCapped":
    "Showing {shown} of {total}; this report preview is capped at {limit}.",
  "reports.breeding.reviewFull": "Review the full operational list",
  "reports.breeding.fullListWithheld": "The full list requires breeding access.",

  "reports.mortality.title": "Mortality",
  "reports.mortality.description": "Deaths, stillbirths and monthly losses for the herd.",
  "reports.mortality.totalDeaths": "Total deaths (herd)",
  "reports.mortality.kidsBorn": "Kids born (recorded)",
  "reports.mortality.stillborn": "Stillborn",
  "reports.mortality.stillbornRate": "Stillborn rate",
  "reports.mortality.noDeaths": "No deaths recorded.",
  "reports.mortality.month": "Month",
  "reports.mortality.deaths": "Deaths",

  // ---------- /health/new redirect shim ----------
  "health.newRedirect": "Opening the health event form…",

  // ===================================================================== ITEM 5.1
  // Telugu completion: five more surfaces — buckets board, feed inventory, feed
  // recipes, insurance register and ops simulation. Every English value is
  // byte-identical to the literal the page previously hardcoded (the default language
  // and the page tests assert these strings); te.ts mirrors every key.
  // =====================================================================

  // ---------- buckets board ----------
  "buckets.title": "Buckets",
  "buckets.description": "Daily feed plan and occupancy per bucket.",
  "buckets.loading": "Loading buckets…",
  "buckets.loadFailed": "Could not load buckets.",
  "buckets.retry": "Retry buckets",
  "buckets.empty.title": "No buckets configured.",
  "buckets.empty.description":
    "Buckets group animals by life stage and set their daily feed allowance.",
  "buckets.headCount": "{count} head",
  "buckets.emptyBucket.title": "No animals in this bucket.",
  "buckets.emptyBucket.description":
    "Animals appear here as they are moved into this bucket from the herd register.",
  "buckets.col.tag": "Tag",
  "buckets.col.name": "Name",
  "buckets.col.sex": "Sex",
  "buckets.col.weight": "Weight",
  "buckets.col.daysInBucket": "Days in bucket",
  "buckets.exitRule": "Exit: {rule}",
  "buckets.rationFixed": "Fixed by farm",
  "buckets.showingOf": "Showing {shown} of {total} animals.",
  "buckets.viewFullRegister": "View the full bucket register",
  "buckets.fullRegisterNoAccess": "The full register requires animal access.",
  "buckets.previewLimit": "Board preview limit: {count} animals.",

  // ---------- feed inventory ----------
  "feedingInventory.title": "Feed inventory",
  "feedingInventory.description": "Ingredient stock and ready-to-dispense mixed feed.",
  "feedingInventory.loading": "Loading feed inventory…",
  "feedingInventory.loadFailed": "Could not load feed inventory.",
  "feedingInventory.retry": "Retry inventory",
  "feedingInventory.empty.title": "No feed inventory items yet.",
  "feedingInventory.empty.description":
    "Ingredients appear here once the first feed purchase is recorded.",
  "feedingInventory.col.category": "Category",
  "feedingInventory.col.ingredient": "Ingredient",
  "feedingInventory.col.onHand": "On hand (kg)",
  "feedingInventory.col.reorderAt": "Alert level (kg)",
  "feedingInventory.col.lastPrice": "Last price / kg",
  "feedingInventory.low": "low",
  "feedingInventory.cardMeta": "{category} · Alert below {level} kg · Last price {price}/kg",
  "feedingInventory.cardMetaNoAlerts": "{category} · No alerts · Last price {price}/kg",
  // feeding-05: per-ingredient alert level (PATCH /api/feeding/inventory/{id}).
  "feedingInventory.reorder.noAlerts": "No alerts",
  "feedingInventory.reorder.edit": "Alert level",
  "feedingInventory.reorder.editAria": "Alert level for {ingredient}",
  "feedingInventory.reorder.title": "Alert level — {ingredient}",
  "feedingInventory.reorder.hint":
    "While stock is below this level the Farm Manager gets one “Buy feed” duty. Choose No alerts for anything this farm does not buy.",
  "feedingInventory.reorder.label": "Alert when stock is below (kg)",
  "feedingInventory.reorder.save": "Save level",
  "feedingInventory.reorder.saving": "Saving…",
  "feedingInventory.reorder.savedToast": "{ingredient}: alert below {kg} kg.",
  "feedingInventory.reorder.offToast": "{ingredient}: alerts turned off.",
  // ?low=1 (the Feed stock duty's link): only the items below their level.
  "feedingInventory.lowFilter.showing": "Showing only items below their alert level.",
  "feedingInventory.lowFilter.showAll": "Show all stock",
  "feedingInventory.lowFilter.empty": "Nothing is below its alert level now.",
  "feedingInventory.stockOnHand": "Stock on hand",
  "feedingInventory.addStock": "Add stock",
  "feedingInventory.addStockTitle": "Add stock — {ingredient}",
  // feeding-fu-03: Add stock is for feed arriving now; a delivery the crew
  // already added is priced as a Feed expense under Finance, not added twice.
  "feedingInventory.addStockHint":
    "For feed arriving now. A price books a Feed expense. If the crew already added this delivery, do not add it again: record the bill under Finance as a Feed expense.",
  "feedingInventory.qtyLabel": "Quantity (kg) *",
  "feedingInventory.priceLabel": "Price per kg (₹, optional)",
  // ui-bug-03: shown instead of the price field to whoever cannot record money.
  "feedingInventory.priceHint": "Give the bill to the owner or accountant. They record it under Finance.",
  "feedingInventory.adding": "Adding…",
  "feedingInventory.add": "Add",
  "feedingInventory.stockAddedToast": "Stock added — {ingredient} is now at {kg} kg.",
  "feedingInventory.stockAddedSimpleToast": "Stock added — {ingredient}.",
  "feedingInventory.mixBatch": "Mix batch",
  "feedingInventory.mixTitle": "Mix a recipe batch",
  "feedingInventory.mixHint":
    "One batch is 100 kg of mixed feed. Stock is decremented per the recipe's ingredient lines.",
  "feedingInventory.cannotMix": "Cannot mix — insufficient stock: {detail}",
  "feedingInventory.recipe": "Recipe",
  "feedingInventory.loadingRecipes": "Loading recipes…",
  "feedingInventory.recipesLoadFailed": "Could not load recipes. Retry before mixing a batch.",
  "feedingInventory.retryRecipes": "Retry recipes",
  "feedingInventory.recipePlaceholder": "recipe…",
  "feedingInventory.batchesLabel": "Batches (1–50, each 100 kg)",
  "feedingInventory.mixing": "Mixing…",
  "feedingInventory.mixedToast": "Mixed {kg} kg — inventory decremented.",
  "feedingInventory.readyTitle": "Ready-to-dispense mixed feed",
  "feedingInventory.readyDescription":
    "Mixing adds to these recipe balances; recording a recipe dispense deducts from them.",
  "feedingInventory.loadingFinished": "Loading mixed-feed stock…",
  "feedingInventory.finishedLoadFailed": "Could not load mixed-feed stock.",
  "feedingInventory.emptyFinished.title": "No mixed feed is ready.",
  "feedingInventory.emptyFinished.description":
    "Use Mix batch to turn ingredient stock into a ready recipe balance.",
  "feedingInventory.mixFirstBatch": "Mix your first batch",
  "feedingInventory.col.recipe": "Recipe",
  "feedingInventory.col.code": "Code",
  "feedingInventory.col.ready": "Ready (kg)",
  "feedingInventory.footnote":
    "Mixing a recipe batch decrements stock per recipe lines. Purchases with a price book a FEED expense automatically.",

  // ---------- feed recipes ----------
  "feedingRecipes.title": "TMR recipes",
  "feedingRecipes.description": "Total mixed ration formulas and the bucket each one feeds.",
  "feedingRecipes.loading": "Loading recipes…",
  "feedingRecipes.loadFailed": "Could not load recipes.",
  "feedingRecipes.retry": "Retry recipes",
  "feedingRecipes.empty.title": "No recipes configured.",
  "feedingRecipes.empty.description":
    "The recipe catalog is provisioned by the farm's feed setup; contact an administrator.",
  "feedingRecipes.col.ingredient": "Ingredient",
  "feedingRecipes.col.kgPer100": "kg / 100 kg",
  "feedingRecipes.col.category": "Category",
  "feedingRecipes.allocationTitle": "Bucket → recipe allocation (reference)",
  "feedingRecipes.col.bucket": "Bucket",
  "feedingRecipes.col.feed": "Feed",
  "feedingRecipes.composition.dm": "Dry matter {pct}%",
  "feedingRecipes.composition.caP": "Ca:P {ratio}:1",
  "feedingRecipes.composition.caPUnknown": "Ca:P not known",
  "feedingRecipes.composition.salt": "Salt {kg} kg per 100 kg",
  "feedingRecipes.composition.note":
    "Book values — confirm with a feed test. Against urinary stones, the finisher ration (fed to male kids from day 91) needs Ca:P of at least 2:1; the ration for male kids aged 61–90 days awaits a vet decision.",

  // ---------- finance: insurance register ----------
  "finance.nav.ledger": "Ledger",
  "finance.nav.insurance": "Insurance",
  "finance.nav.aria": "Finance sections",
  "insurance.title": "Insurance",
  "insurance.description": "Policy register with renewal dates, most urgent first.",
  "insurance.loading": "Loading insurance…",
  "insurance.loadFailed": "Could not load the insurance register.",
  "insurance.retry": "Retry insurance",
  "insurance.empty.title": "No policies registered.",
  "insurance.empty.description":
    "Register a policy to track its sum insured, premium and renewal duty.",
  "insurance.registerPolicy": "Register policy",
  "insurance.registerFirstPolicy": "Register your first policy",
  "insurance.policiesTitle": "Policies",
  "insurance.policiesDescriptionOne": "{count} policy recorded, most urgent renewal first.",
  "insurance.policiesDescriptionMany": "{count} policies recorded, most urgent renewal first.",
  "insurance.updating": "Updating policies…",
  "insurance.paginationLabel": "policies",
  "insurance.col.policyNumber": "Policy number",
  "insurance.col.insurer": "Insurer",
  "insurance.col.animal": "Animal",
  "insurance.col.sumInsured": "Sum insured",
  "insurance.col.premium": "Premium",
  "insurance.col.renewalDate": "Renewal date",
  "insurance.col.status": "Status",
  "insurance.col.history": "History",
  "insurance.renew": "Renew",
  "insurance.claim": "Claim",
  "insurance.dialog.description":
    "A future renewal date queues the renewal duty automatically. The policy number must be unique on this farm.",
  "insurance.form.policyNumber": "Policy number *",
  "insurance.form.insurer": "Insurer *",
  "insurance.form.sumInsured": "Sum insured (₹) *",
  "insurance.form.premium": "Premium (₹) *",
  "insurance.form.startDate": "Start date *",
  "insurance.form.renewalDate": "Renewal date *",
  "insurance.form.renewalHint": "May lie ahead — the renewal duty is spawned from it.",
  "insurance.form.animalOptional": "Animal (optional)",
  "insurance.form.noAnimal": "No animal",
  "insurance.form.chooseAnimal": "Choose an animal for this policy",
  "insurance.form.herdLevelHint": "Leave unlinked for a herd-level policy.",
  "insurance.form.noAnimalAccess":
    "You don't have animal access, so this policy will be saved as herd-level.",
  "insurance.form.notes": "Notes",
  "insurance.saving": "Saving…",
  "insurance.retrySave": "Retry save",
  "insurance.registeredToast": "Policy registered.",
  "insurance.renewTitle": "Renew policy {number}",
  "insurance.renewDescription":
    "The policy keeps its number and history — only the renewal horizon moves forward.",
  "insurance.renewNewDate": "New renewal date *",
  "insurance.renewPremium": "Corrected premium (₹)",
  "insurance.renewPremiumHint": "Leave blank to keep the current {amount} premium.",
  "insurance.renewing": "Renewing…",
  "insurance.retryRenewal": "Retry renewal",
  "insurance.renewPolicyButton": "Renew policy",
  "insurance.renewedToast": "Policy renewed.",
  "insurance.claimTitle": "Record claim on {number}",
  "insurance.claimDescription":
    "The register's terminal event — the policy keeps its history and cannot be claimed twice. Any payout the insurer settles belongs in the ledger as income, not here.",
  "insurance.recording": "Recording…",
  "insurance.recordClaim": "Record claim",
  "insurance.claimToast": "Claim recorded on policy {number}.",
  "insurance.historySummary": "Premium & claim history",
  "insurance.historyAria": "Premium and claim history for {number}",
  "insurance.loadingHistory": "Loading history…",
  "insurance.historyLoadFailed": "Could not load policy history.",
  "insurance.retryHistory": "Retry history",
  "insurance.premiumEntries": "Premium entries",
  "insurance.ofTotal": "{shown} of {total}",
  "insurance.noPremiums": "No premium entries recorded.",
  "insurance.premiumEntriesAria": "Premium entries",
  "insurance.coverageSuffix": " · Coverage {from}–{until}",
  "insurance.recordedSuffix": " · Recorded {date}",
  "insurance.byUserSuffix": " by user #{id}",
  "insurance.loadMore": "Load more",
  "insurance.claimSection": "Claim",
  "insurance.claimRecorded": "Recorded {date}",
  "insurance.noClaim": "No claim recorded.",

  // ---------- ops simulation ----------
  "opsSim.title": "Ops Simulation",
  "opsSim.description":
    "Replay the farm one day at a time — one building per bucket, feed mixed and delivered in three shifts, pens cleaned twice daily, and every {young} move verified against the legal lifecycle.",
  "opsSim.gateDescription": "The farm day by day: buildings, duties, feed and every bucket move.",
  "opsSim.staleNotice":
    "The starting herd or run settings changed after this simulation — the figures below describe the previous inputs. Run again for the current ones.",
  "opsSim.stat.herd": "Herd (final day)",
  "opsSim.stat.headValue": "{count} head",
  "opsSim.stat.fromStart": "from {count} at the start",
  "opsSim.stat.services": "Services → conceptions",
  "opsSim.stat.kidsBorn": "{count} kids born alive",
  "opsSim.stat.moves": "Bucket moves",
  "opsSim.stat.exitsHint": "{deaths} died · {culled} culled · {sold} sold",
  "opsSim.stat.feed": "Feed delivered",
  "opsSim.stat.kgValue": "{kg} kg",
  "opsSim.stat.feedHint": "{days} days · {recipes} recipes",
  "opsSim.setup.title": "Run setup",
  "opsSim.setup.description":
    "Where does the herd stand on day 1? Each row is one animal in one bucket (building). The same input and seed always replay the same farm.",
  "opsSim.setup.startDate": "Start date",
  "opsSim.setup.horizon": "Horizon (days)",
  "opsSim.setup.seed": "Seed",
  "opsSim.setup.includeLedger": "Include Markdown ledger",
  "opsSim.setup.ledgerHint": "A day-by-day audit document you can download and verify by hand.",
  "opsSim.preset.toyHerd": "Toy herd (10 does + 1 buck)",
  "opsSim.preset.mixedHerd": "Mixed herd (pregnancy + quarantine + kids)",
  "opsSim.addAnimal": "Add animal",
  "opsSim.col.tag": "Tag",
  "opsSim.col.sex": "Sex",
  "opsSim.col.bucketBuilding": "Bucket (building)",
  "opsSim.col.age": "Age (mo)",
  "opsSim.col.daysInBucket": "Days in bucket",
  "opsSim.col.bredDays": "Bred days ago",
  "opsSim.col.creepKid": "Creep kid",
  "opsSim.aria.tagForRow": "Tag for row {row}{tag}",
  "opsSim.aria.tagSuffix": " ({tag})",
  "opsSim.aria.sexFor": "Sex for {tag}",
  "opsSim.aria.bucketFor": "Bucket for {tag}",
  "opsSim.aria.ageFor": "Age months for {tag}",
  "opsSim.aria.daysFor": "Days in bucket for {tag}",
  "opsSim.aria.bredFor": "Bred days ago for {tag}",
  "opsSim.aria.creepFor": "Unweaned kid with dam for {tag}",
  "opsSim.aria.remove": "Remove {tag}",
  "opsSim.rowFallback": "row",
  "opsSim.simulating": "Simulating…",
  "opsSim.runDays": "Run {days} days",
  "opsSim.downloadLedger": "Download ledger",
  "opsSim.empty.title": "No run yet",
  "opsSim.empty.description":
    "Pick a preset herd or enter your own, then run the simulation to see the farm's daily schedule, feeding manifest and every bucket move.",
  "opsSim.timeline.title": "Day timeline",
  "opsSim.timeline.description":
    "Pick a day. The schedule below is exactly what the crews do that day, in order: morning feed and cleaning, the 09:00 duties round, lifecycle events, then the afternoon and night rounds.",
  "opsSim.dayButtonAria": "Go to day {day} — {badges}",
  "opsSim.dayRoutineAria": "Go to day {day} — routine",
  "opsSim.dayRoutineTitle": "Day {day} — routine only",
  "opsSim.badge.moves": "{count} moves",
  "opsSim.badge.births": "{count} births",
  "opsSim.badge.exits": "{count} exits",
  "opsSim.dayHeading": "Day {day} — {date}",
  "opsSim.dayBadgesSuffix": " ({badges})",
  "opsSim.routineDaySuffix": " (routine day)",
  "opsSim.col.time": "Time",
  "opsSim.col.duty": "Duty",
  "opsSim.col.building": "Building",
  "opsSim.col.crew": "Crew",
  "opsSim.col.feedingManifest": "Feeding manifest",
  "opsSim.col.heads": "Heads",
  "opsSim.col.kgPerHead": "kg/head",
  "opsSim.col.am": "AM",
  "opsSim.col.noon": "Noon",
  "opsSim.col.pm": "PM",
  "opsSim.col.occupancy": "End-of-day occupancy",
  "opsSim.col.head": "Head",
  "opsSim.col.animal": "Animal",
  "opsSim.col.move": "Move",
  "opsSim.col.context": "Context",
  "opsSim.col.reason": "Reason",
  "opsSim.kiddedSummary": " kidded {live} live of {total}: ",
  "opsSim.matrix.title": "Transition matrix",
  "opsSim.matrix.description":
    "Every simulated move, validated against the same legal bucket graph the live app enforces.",
  "opsSim.col.from": "From",
  "opsSim.col.to": "To",
  "opsSim.col.count": "Count",
  "opsSim.journeys.title": "Animal journeys",
  "opsSim.journeys.description":
    "One row per animal: where it started, every hop between buildings, and how it ended.",
  "opsSim.col.born": "Born",
  "opsSim.col.hops": "Hops",
  "opsSim.col.final": "Final",
  "opsSim.startLabel": "start",
  "opsSim.hopAria": "Day {day}: {from} to {to} ({context})",
  "opsSim.activeSuffix": " (active)",
  "opsSim.exitSummary": "{kind} on day {day} — {reason}",
  "opsSim.howItWorks.title": "How this run works",
  "opsSim.howItWorks.description":
    "Every rule is echoed with the exact numbers it used — verify any day against the ledger.",
  "opsSim.downloadLedgerFull": "Download the day-by-day ledger",
  "opsSim.hideLedger": "Hide the ledger preview",
  "opsSim.previewLedger": "Preview the ledger (Markdown)",
  "opsSim.modelFooter": "Model {model} · seed {seed} · {days} days · {head} head at the start.",
  "opsSim.building.QUARANTINE": "Quarantine Ward",
  "opsSim.building.FOUNDATION": "Foundation / Grow-out",
  "opsSim.building.BREEDING": "Breeding Bucket",
  "opsSim.building.PREGNANCY_EARLY": "Pregnancy A",
  "opsSim.building.PREGNANCY_LATE": "Pregnancy B",
  "opsSim.building.DELIVERY": "Delivery Ward",
  "opsSim.building.RECOVERY": "Recovery Ward",
  "opsSim.building.RESTING": "Resting / Dry-off + Flush",
  "opsSim.building.MALE_KIDS": "Male Kids Growing",
  "opsSim.building.FEMALE_KIDS": "Female Kids Growing",
  "opsSim.building.FEED_STORE": "Feed Store & Mixing Area",
  "opsSim.buildingShort.QUARANTINE": "Quarantine",
  "opsSim.buildingShort.FOUNDATION": "Foundation",
  "opsSim.buildingShort.BREEDING": "Breeding",
  "opsSim.buildingShort.PREGNANCY_EARLY": "Pregnancy A",
  "opsSim.buildingShort.PREGNANCY_LATE": "Pregnancy B",
  "opsSim.buildingShort.DELIVERY": "Delivery",
  "opsSim.buildingShort.RECOVERY": "Recovery",
  "opsSim.buildingShort.RESTING": "Resting",
  "opsSim.buildingShort.MALE_KIDS": "Male Kids",
  "opsSim.buildingShort.FEMALE_KIDS": "Female Kids",
  "opsSim.buildingShort.FEED_STORE": "Feed Store",
  "opsSim.validation.needTag": "Every animal needs a tag.",
  "opsSim.validation.duplicateTags": "Duplicate tags: {tags}",
  "opsSim.validation.needAnimal": "Add at least one animal.",
  "opsSim.validation.maxHead": "At most {max} head per run.",
  "opsSim.validation.unnamed": "an unnamed animal",
  "opsSim.validation.ageRange": "{label}: age must be 0–{max} months.",
  "opsSim.validation.daysRange": "{label}: days in bucket must be 0–{max}.",
  "opsSim.validation.bredRange": "{label}: bred days ago must be a whole number 0–{max}.",
  "opsSim.validation.maleKidsOnly": "{label}: only males may start in MALE_KIDS.",
  "opsSim.validation.doeOnly": "{label}: pregnancy buckets are doe-only.",
  "opsSim.validation.needsBred": "{label}: the {bucket} bucket needs the days since breeding.",
  "opsSim.validation.quarantineLimit":
    "{label}: quarantine releases at protocol day 45; days in bucket cannot exceed 44.",
  "opsSim.validation.bredDoesOnly": "{label}: bred days ago applies to does only.",
  "opsSim.validation.horizonRange": "Horizon must be {min}–{max} days.",
  "opsSim.runFailed": "The simulation could not run.",

  // ---------- animal detail (profile) page ----------
  "animalDetail.page.title": "Animal",
  "animalDetail.page.description": "Profile, history and lifecycle actions.",
  "animalDetail.back.animals": "Back to animals",
  "animalDetail.back.dashboard": "Back to dashboard",
  "animalDetail.back.tasks": "Back to tasks",
  "animalDetail.back.health": "Back to health",
  "animalDetail.invalidId": "Invalid animal id.",
  "animalDetail.loadFailed": "Could not load this animal.",
  "animalDetail.retryProfile": "Retry animal profile",
  "animalDetail.refreshFailed": "Could not refresh this profile — showing the last loaded data.",
  "animalDetail.saving": "Saving…",

  "animalDetail.actions.recordWeight": "Record weight",
  "animalDetail.actions.moveBucket": "Move bucket",
  "animalDetail.actions.changeStatus": "Change status",
  "animalDetail.actions.recordClearance": "Record clearance",

  "animalDetail.section.details": "Details",
  "animalDetail.detail.breed": "Breed",
  "animalDetail.detail.bucket": "Bucket",
  "animalDetail.detail.daysInBucket": "Days in bucket",
  "animalDetail.detail.dateOfBirth": "Date of birth",
  "animalDetail.detail.age": "Age",
  "animalDetail.detail.ageMonths": "{count} months",
  "animalDetail.detail.ageMonths_one": "{count} month",
  "animalDetail.detail.birthType": "Birth type",
  "animalDetail.detail.birthWeight": "Birth weight",
  "animalDetail.detail.latestWeight": "Latest weight",
  "animalDetail.detail.source": "Source",
  "animalDetail.detail.purchaseDate": "Purchase date",
  "animalDetail.detail.purchasePrice": "Purchase price",
  "animalDetail.detail.seller": "Seller",
  "animalDetail.detail.statusDate": "Status date",
  "animalDetail.detail.salePrice": "Sale price",
  "animalDetail.detail.saleWeight": "Sale weight",
  "animalDetail.detail.buyer": "Buyer",
  "animalDetail.detail.causeCode": "Cause code",
  "animalDetail.detail.mortalityReported": "Mortality reported",
  "animalDetail.detail.scheduledDiseaseSuspected": "Scheduled disease suspected",
  "animalDetail.detail.authorityNotified": "Authority notified",
  "animalDetail.detail.restrictionCleared": "Restriction cleared",
  "animalDetail.detail.clearanceReference": "Clearance reference",
  "animalDetail.detail.dam": "Dam",
  "animalDetail.detail.sire": "Sire",

  "animalDetail.field.sex": "Sex",
  "animalDetail.field.mortalityCause": "Mortality cause",
  "animalDetail.field.disposalMethod": "Disposal method",
  "animalDetail.field.necropsyPerformed": "Necropsy performed",
  "animalDetail.field.necropsyFindings": "Necropsy findings",
  "animalDetail.field.suspectedDisease": "Suspected disease",
  "animalDetail.field.notes": "Notes",
  "animalDetail.field.reason": "Reason",
  "animalDetail.field.dateDefaultsToday": "Date (defaults to today)",

  "animalDetail.restriction.title": "Movement restricted",
  "animalDetail.restriction.holdFallback": "A health hold is active for this animal.",
  "animalDetail.restriction.movementNote":
    "Bucket movement is unavailable until a factual clearance is recorded.",

  "animalDetail.restrictionAudit.title": "Movement restriction audit ({count})",
  "animalDetail.restrictionAudit.description":
    "Immutable placement and clearance actions grouped by restriction episode.",
  "animalDetail.restrictionAudit.loading": "Loading restriction audit…",
  "animalDetail.restrictionAudit.loadFailed": "Could not load the restriction audit.",
  "animalDetail.restrictionAudit.retry": "Retry audit",
  "animalDetail.restrictionAudit.episode": "Episode",
  "animalDetail.restrictionAudit.action": "Action",
  "animalDetail.restrictionAudit.when": "When",
  "animalDetail.restrictionAudit.reference": "Reference",
  "animalDetail.restrictionAudit.disease": "Disease",

  "animalDetail.table.date": "Date",
  "animalDetail.weights.title": "Weight history ({count})",
  "animalDetail.weights.weight": "Weight",
  "animalDetail.weights.emptyTitle": "No weight records yet.",
  "animalDetail.weights.emptyDescriptionCanRecord":
    "Use the “Record weight” action above to log the first entry and start the growth curve.",
  "animalDetail.weights.emptyDescriptionNoPermission":
    "A user with the weight permission can log the first entry and start the growth curve.",

  "animalDetail.moves.title": "Bucket moves ({count})",
  "animalDetail.moves.emptyTitle": "No moves recorded.",
  "animalDetail.moves.emptyDescription": "Bucket changes will appear here once recorded.",
  "animalDetail.moves.effectiveDate": "Effective date",
  "animalDetail.moves.recorded": "Recorded",
  "animalDetail.moves.from": "From",
  "animalDetail.moves.to": "To",

  "animalDetail.healthEvents.title": "Health events ({count})",
  "animalDetail.healthEvents.emptyTitle": "No health events.",
  "animalDetail.healthEvents.emptyDescription":
    "Treatments, vaccines and dewormings will appear here.",
  "animalDetail.healthEvents.addEvent": "Add a health event",
  "animalDetail.healthEvents.type": "Type",
  "animalDetail.healthEvents.product": "Product",
  "animalDetail.healthEvents.cost": "Cost",
  "animalDetail.healthEvents.nextDue": "Next due",
  "animalDetail.healthEvents.traceability": "Traceability",
  "animalDetail.healthEvents.traceLot": "Lot {lot}",
  "animalDetail.healthEvents.traceCert": "Cert {cert}",
  "animalDetail.healthEvents.traceWithdrawal": "Withdrawal to {date}",
  "animalDetail.healthEvents.scheduledHold": "Scheduled-disease hold",

  "animalDetail.kids.title": "{young} ({count})",
  "animalDetail.kids.emptyTitle": "No {young} recorded.",
  "animalDetail.kids.emptyDescription":
    "Offspring from this animal appear here as {parturition} records are added.",
  "animalDetail.kids.tag": "Tag",
  "animalDetail.kids.born": "Born",
  "animalDetail.kids.status": "Status",

  "animalDetail.breeding.title": "Breeding history ({count})",
  "animalDetail.breeding.emptyTitle": "No breeding records.",
  "animalDetail.breeding.emptyDescription": "Linked breeding records will appear here.",
  "animalDetail.breeding.recordLink": "Breeding record #{id}",

  "animalDetail.breeding.recordPregnancy": "Record pregnancy (bought pregnant / off-farm buck)",
  "animalDetail.pnl.title": "Lifetime P&L",
  "animalDetail.pnl.description": "Money in and out recorded against this animal.",
  "animalDetail.pnl.loading": "Loading lifetime P&L…",
  "animalDetail.pnl.loadFailed": "Could not load the lifetime P&L.",
  "animalDetail.pnl.retry": "Retry P&L",
  "animalDetail.pnl.line": "Line",
  "animalDetail.pnl.amount": "Amount",
  "animalDetail.pnl.purchaseCost": "Purchase cost",
  "animalDetail.pnl.healthCost": "Health cost",
  "animalDetail.pnl.insurancePremiums": "Insurance premiums",
  "animalDetail.pnl.saleIncome": "Sale income",
  "animalDetail.pnl.net": "Net",

  "animalDetail.pagination.weightRecords": "weight records",
  "animalDetail.pagination.bucketMoves": "bucket moves",
  "animalDetail.pagination.healthEvents": "health events",
  "animalDetail.pagination.offspring": "offspring",
  "animalDetail.pagination.breedingRecords": "breeding records",
  "animalDetail.pagination.restrictionActions": "movement restriction actions",

  "animalDetail.weightDialog.weightLabel": "Weight (kg) *",
  "animalDetail.weightDialog.bcsLabel": "BCS (1–5)",
  "animalDetail.moveDialog.toBucketLabel": "To bucket *",
  "animalDetail.moveDialog.chooseBucket": "Choose bucket…",
  "animalDetail.moveDialog.submit": "Move",
  "animalDetail.moveDialog.submitting": "Moving…",

  "animalDetail.statusDialog.newStatusLabel": "New status *",
  "animalDetail.statusDialog.saleWeightLabel": "Weight at sale (kg)",
  "animalDetail.statusDialog.salePriceLabel": "Sale price (₹)",
  "animalDetail.statusDialog.pricePerKgLabel": "Price per kg (₹)",
  "animalDetail.statusDialog.rateHint":
    "The sale price can be derived from weight × rate — leave the total price blank and the server books it paise-exact.",
  "animalDetail.statusDialog.buyerNameLabel": "Buyer name",
  "animalDetail.statusDialog.estimatedDobLabel": "Estimated date of birth *",
  "animalDetail.statusDialog.estimatedDobHint":
    "This male has no birth or estimated date on record; the estimate is saved to the animal so the meat-sale age floor can be verified.",
  "animalDetail.statusDialog.mortalityLegend": "Mortality & disease reporting",
  "animalDetail.statusDialog.mortalityCausePlaceholder": "confirmed or suspected cause",
  "animalDetail.statusDialog.causeCodedLabel": "Cause (coded)",
  "animalDetail.statusDialog.codedCauseHint":
    "Coded causes drive the mortality breakdown; pick the closest and keep the detail in the free-text cause.",
  "animalDetail.statusDialog.mortalityReportedDate": "Mortality reported date",
  "animalDetail.statusDialog.scheduledDiseaseCheckbox": "Suspected scheduled/notifiable disease",
  "animalDetail.statusDialog.authorityNotifiedDate": "Authority notified date",
  "animalDetail.statusDialog.confirm": "Confirm",
  "animalDetail.statusDialog.notCoded": "— not coded —",
  "animalDetail.statusDialog.disposalNotRecorded": "— not recorded —",

  "animalDetail.clearance.title": "Clear movement restriction?",
  "animalDetail.clearance.description":
    "Only record a factual release issued by a veterinarian or competent authority. The hold and this clearance remain in the audit trail.",
  "animalDetail.clearance.referenceLabel": "Clearance reference *",
  "animalDetail.clearance.referencePlaceholder": "certificate/order number and issuing authority",
  "animalDetail.clearance.referenceRequired":
    "A veterinary or authority clearance reference is required.",
  "animalDetail.clearance.failed": "Could not clear the restriction.",
  "animalDetail.clearance.refreshingEpisode":
    "Refreshing the current restriction episode before retrying.",
  "animalDetail.clearance.recording": "Recording…",
  "animalDetail.clearance.waiting": "Waiting for current episode…",
  "animalDetail.clearance.retry": "Retry clearance",
  "animalDetail.clearance.confirm": "Confirm clearance",
  "animalDetail.clearance.refreshEpisode": "Refresh episode",

  "animalDetail.toast.weightRecorded": "Weight recorded.",
  "animalDetail.toast.moved": "Animal moved.",
  "animalDetail.toast.statusChanged": "Marked {status}.",
  "animalDetail.toast.restrictionCleared": "Movement restriction cleared with an audit reference.",

  "animalDetail.validation.dateFuture": "Date can't be in the future",
  "animalDetail.validation.weightPositive": "Weight must be greater than 0",
  "animalDetail.validation.weightTooLargeSpecies":
    "Weight must be at most {max} kg for this farm's species",
  "animalDetail.validation.weightTooLarge": "Weight must be at most 1000 kg",
  "animalDetail.validation.notesTooLong": "Notes cannot exceed 255 characters",
  "animalDetail.validation.reasonTooLong": "Reason cannot exceed 255 characters",
  "animalDetail.validation.salePriceTooLarge": "Sale price cannot exceed ₹1,000,000,000",
  "animalDetail.validation.moneyMin": "Amount must be ₹0 or at least ₹0.005",
  "animalDetail.validation.pricePerKgPositive": "Price per kg must be greater than 0",
  "animalDetail.validation.pricePerKgTooLarge": "Price per kg cannot exceed ₹1,000,000,000",
  "animalDetail.validation.buyerNameTooLong": "Buyer name cannot exceed 120 characters",
  "animalDetail.validation.mortalityCauseTooLong": "Mortality cause cannot exceed 120 characters",
  "animalDetail.validation.necropsyFindingsTooLong":
    "Necropsy findings cannot exceed 4000 characters",
  "animalDetail.validation.suspectedDiseaseTooLong":
    "Suspected disease cannot exceed 120 characters",
  "animalDetail.validation.estimatedDobSalesOnly":
    "An estimated date of birth only applies to sales",
  "animalDetail.validation.reportBeforeDeath":
    "Mortality report cannot be before the death date",
  "animalDetail.validation.weightBeforeRate": "Enter the weight at sale before the price per kg",
  "animalDetail.validation.necropsyFindingsNeedDone":
    "Necropsy findings require a performed necropsy",
  "animalDetail.validation.nameSuspectedDisease": "Identify the suspected scheduled disease",
  "animalDetail.validation.maleNeedsEstimatedDob":
    "This male has no birth or estimated date on record — estimate one so the sale age floor can be verified",

  // ---------- planner page (target-based backward planning) ----------
  "planner.page.title": "Planner",
  "planner.page.description":
    "State what must be sold and when — the planner works backward through breeding, gestation, mortality and culling to tell you what to do starting {month}.",
  "planner.gate.description":
    "Set sale targets by month; the planner works backward to today's to-do list.",
  "planner.form.planName": "Plan name",
  "planner.form.planNamePlaceholder": "Plan name (e.g. Festival 2028)",
  "planner.form.savePlan": "Save plan",
  "planner.form.updateNamed": "Update “{name}”",
  "planner.targets.title": "Sale targets",
  "planner.targets.description":
    "What you must sell, and when. Any month up to 20 years out; any class of animal.",
  "planner.targets.add": "Add target",
  "planner.targets.emptyTitle": "No sale targets yet",
  "planner.targets.emptyDescription":
    "Add your first target — e.g. “{count} {species} in {month}”. The planner checks it against breeding, gestation, mortality and culling, and tells you what to do.",
  "planner.targets.saleMonth": "Sale month",
  "planner.targets.class": "Class",
  "planner.targets.count": "Count",
  "planner.targets.month": "Month",
  "planner.targets.remove": "Remove",
  "planner.targets.removeAria": "Remove target {month}",
  "planner.species": "goat",
  "planner.speciesPlural": "goats",
  "planner.run.button": "Plan",
  "planner.run.busy": "Planning…",
  "planner.validation.targetLabel": "Target {index}",
  "planner.validation.monthInvalid": "{label}: pick a real month (YYYY-MM).",
  "planner.validation.monthAfterStart":
    "{label}: the month must come after the plan start ({start}).",
  "planner.validation.beyondCeiling": "{label}: beyond the 20-year planning ceiling.",
  "planner.validation.countRange":
    "{label}: count must be greater than 0 and at most 100,000.",
  "planner.basis.title": "Plan basis",
  "planner.basis.description":
    "The herd and biology the plan starts from. Month 1 of the plan is the start month; every date in the plan is counted from it.",
  "planner.basis.start": "Plan start",
  "planner.basis.breedPreset": "Breed preset",
  "planner.basis.system": "Production system",
  "planner.system.stallFed": "Stall-fed",
  "planner.system.semiIntensive": "Semi-intensive",
  "planner.basis.useFarmRecords": "Use farm records",
  "planner.basis.calibrating": "Calibrating…",
  "planner.basis.calibrateDenied":
    "Needs animals, breeding, births, feeding and finance read access.",
  "planner.basis.note.preset": "Starting from breed-preset defaults.",
  "planner.basis.note.herd":
    "Starting from your live herd's head counts on top of the {breed} preset.",
  "planner.basis.note.calibration":
    "Starting from assumptions calibrated against this farm's own records.",
  "planner.basis.note.saved": "Starting from a saved plan's assumptions.",
  "planner.basis.note.moreControlPrefix":
    "For full control of every assumption (feed, prices, finance), build them in",
  "planner.basis.note.simulationLink": "Simulation",
  "planner.basis.note.moreControlSuffix": "and calibrate there first.",
  // ui-bug-11: a breed or system change never replaces the owner's values
  // without asking, and "Use farm records" shows what the records covered.
  "planner.basis.replaceConfirm.title": "Replace your values?",
  "planner.basis.replaceConfirm.body":
    "This replaces your herd numbers and calibrated values with {breed} {system} defaults.",
  "planner.basis.replaceConfirm.replace": "Replace",
  "planner.basis.replaceConfirm.keep": "Keep my values",
  "planner.calibration.summary":
    "Calibrated from records: {areas} areas · {low} low-confidence values",
  "planner.calibration.warningsTitle": "Check before lending decisions",
  "planner.eval.feasible": "The plan is feasible",
  "planner.eval.cannotClose": "The plan cannot fully close",
  "planner.eval.staleSuffix": " · stale — re-run after edits",
  "planner.eval.description":
    "Shortfall {shortfall} head after recommendations · {purchases} recommended purchase event(s) · NPV {npvBefore} before purchases{npvAfterSuffix}.",
  "planner.eval.npvAfterSuffix": ", {npv} after",
  "planner.eval.month": "Month",
  "planner.eval.class": "Class",
  "planner.eval.target": "Target",
  "planner.eval.filledNow": "Filled now",
  "planner.eval.withPurchases": "With purchases",
  "planner.eval.pFull": "P(full)",
  "planner.eval.minimumCash": "Minimum cash (month {month})",
  "planner.eval.workingCapital": "Additional working capital",
  "planner.festivalMonths": "Bakrid months used in this plan: {months}",
  "planner.festivalMonthsNone": "This plan prices no month at the Bakrid price.",
  "planner.actions.title": "What to do and when",
  "planner.actions.description":
    "The dated to-do list that delivers the targets. Actions dated before the plan start are missed deadlines — the reason a target cannot fill.",
  "planner.action.purchase": "Buy",
  "planner.action.breed": "Breed",
  "planner.action.expectBirths": "Expect births",
  "planner.action.retain": "Retain",
  "planner.action.sell": "Sell",
  "planner.chain.title": "Why these numbers — each target worked backward",
  "planner.chain.description":
    "The chain from the sale date back through survival, litter size, sex share and conception to the does that must be bred.",
  "planner.chain.summary": "{count} {cls} in {month}",
  "planner.chain.achievable": "· achievable",
  "planner.chain.notAchievable": "not achievable as planned",
  "planner.chain.when": "When",
  "planner.chain.howMany": "How many",
  "planner.chain.what": "What",
  "planner.stage.title": "Stage plan — the herd shape the targets require",
  "planner.stage.description":
    "How many animals must stand in each stage every month (end-of-month head), plus that month's flows. This is the herd you are managing toward.",
  "planner.stage.caption":
    "End-of-month herd head by stage for every plan month, followed by that month's births, deaths, culls, sales and purchases.",
  "planner.stage.month": "Month",
  "planner.stage.femaleKids": "F kids",
  "planner.stage.maleKids": "M kids",
  "planner.stage.femaleWeaners": "F weaners",
  "planner.stage.maleWeaners": "M weaners",
  "planner.stage.femaleGrowers": "F growers",
  "planner.stage.maleGrowers": "M growers",
  "planner.stage.openDoes": "Open does",
  "planner.stage.pregnant": "Pregnant",
  "planner.stage.lactating": "Lactating",
  "planner.stage.bucks": "bucks",
  "planner.stage.total": "Total",
  "planner.stage.born": "Born",
  "planner.stage.died": "Died",
  "planner.stage.culled": "Culled",
  "planner.stage.sold": "Sold",
  "planner.stage.bought": "Bought",
  "planner.stage.headCount": "{count} head",
  "planner.stage.flows":
    "Born {births} · Died {deaths} · Culled {culls} · Sold {sales} · Bought {purchases}",
  "planner.notes.title": "Notes",
  "planner.saved.title": "Saved plans",
  "planner.saved.description":
    "Named target lists with the assumptions they run against. Opening a plan never runs it — biology and prices change, so press Plan to re-check it against today.",
  "planner.saved.loadFailed": "Saved plans could not be loaded. Refresh the page to retry.",
  "planner.saved.emptyTitle": "No saved plans",
  "planner.saved.emptyDescription":
    "Enter targets above, name the plan, and save it to revisit the plan each season.",
  "planner.saved.open": "Open",
  "planner.saved.delete": "Delete",
  "planner.saved.deleteAria": "Delete plan {name}",
  "planner.saved.updatedAt": "Updated {datetime}",
  "planner.saved.startsAt": "Starts {month}",
  "planner.saved.colName": "Name",
  "planner.saved.colStart": "Start",
  "planner.saved.colTargets": "Targets",
  "planner.saved.colNotes": "Notes",
  "planner.saved.colUpdated": "Updated",
  "planner.saved.showingFirst": "Showing the first {shown} of {total} saved plans.",
  "planner.delete.title": "Delete plan?",
  "planner.delete.intro": "This permanently deletes ",
  "planner.delete.outro":
    " and its saved assumptions. Runs already exported are not affected.",
  "planner.delete.confirm": "Delete plan",
  "planner.delete.busy": "Deleting…",
  "planner.toast.presetLoading": "The breed preset is still loading — try again in a moment.",
  "planner.toast.herdApplied": "Starting stock set to your current herd ({count} head).",
  "planner.toast.herdSnapshotFailed": "Could not load the herd snapshot.",
  "planner.toast.calibrated": "Calibrated {count} assumptions from your farm records.",
  "planner.toast.calibrateFailed": "Could not calibrate from farm records.",
  "planner.toast.planFailed": "Plan failed",
  "planner.toast.fixTargetsSave": "Fix the targets before saving the plan.",
  "planner.toast.nameRequiredSave": "Give the plan a name before saving.",
  "planner.toast.saved": "Saved plan “{name}”.",
  "planner.toast.saveFailed": "Could not save the plan.",
  "planner.toast.fixTargetsUpdate": "Fix the targets before updating the saved plan.",
  "planner.toast.nameRequiredUpdate": "Give the plan a name before updating it.",
  "planner.toast.updated": "Updated “{name}”.",
  "planner.toast.updateFailed": "Could not update the saved plan.",
  "planner.toast.revisionConflict":
    "This plan changed. Review the latest saved contents before updating.",
  "planner.toast.deleted": "Deleted “{name}”.",
  "planner.toast.deleteFailed": "Could not delete the plan.",
  "planner.toast.deleteConflict":
    "This plan changed in another tab — the list was refreshed; delete again against the latest revision.",
  "planner.toast.opened":
    "Opened “{name}” — press Plan to re-run it against today's biology.",

  // ---------- purchases page (batch intake + quarantine kickoff) ----------
  "purchases.page.title": "Purchases",
  "purchases.page.description":
    "Incoming groups of {species} — each batch auto-creates its 45-day quarantine protocol.",
  "purchases.page.loading": "Loading purchase batches…",
  "purchases.page.loadFailed": "Could not load purchase batches.",
  "purchases.page.retry": "Retry batches",
  "purchases.page.newBatch": "New batch",
  "purchases.empty.title": "No purchase batches yet.",
  "purchases.empty.description":
    "Record your first batch to create animal stubs and its quarantine task schedule.",
  "purchases.empty.addFirst": "Add your first batch",
  "purchases.list.title": "All batches",
  "purchases.list.description_one": "{count} batch recorded",
  "purchases.list.description_many": "{count} batches recorded",
  "purchases.list.noSupplier": "No supplier",
  "purchases.list.noPrice": "No price recorded",
  "purchases.list.headCount": "{count} head",
  "purchases.list.openTasks_one": " · {count} open task",
  "purchases.list.openTasks_many": " · {count} open tasks",
  "purchases.list.ageMo": "{months} mo",
  "purchases.list.weightKg": "{kg} kg",
  "purchases.list.cardLine_one": "{age} avg age · {weight} avg weight · {count} animal created",
  "purchases.list.cardLine_many": "{age} avg age · {weight} avg weight · {count} animals created",
  "purchases.list.updating": "Updating purchase batches…",
  "purchases.pagination.label": "purchase batches",
  "purchases.table.batch": "Batch",
  "purchases.table.date": "Date",
  "purchases.table.supplier": "Supplier",
  "purchases.table.count": "Count",
  "purchases.table.avgAge": "Avg age",
  "purchases.table.avgWt": "Avg wt",
  "purchases.table.totalPrice": "Total price",
  "purchases.table.animals": "Animals",
  "purchases.table.openTasks": "Open tasks",
  "purchases.table.view": "View",
  "purchases.detail.title": "Batch #{id}",
  "purchases.detail.loading": "Loading batch…",
  "purchases.detail.loadFailed": "Could not load the batch.",
  "purchases.detail.animalsCreated": "Animals created ({count})",
  "purchases.detail.noAnimals": "No animal stubs for this batch.",
  "purchases.detail.noAnimalsDescription":
    "This batch was recorded without creating animals.",
  "purchases.detail.colTag": "Tag",
  "purchases.detail.colSex": "Sex",
  "purchases.detail.colBucket": "Bucket",
  "purchases.detail.colStatus": "Status",
  "purchases.detail.openTasks": "Open quarantine tasks ({count})",
  "purchases.detail.noTasks": "No open quarantine tasks.",
  "purchases.detail.noTasksDescription":
    "Every quarantine task for this batch is completed.",
  "purchases.detail.colDue": "Due",
  "purchases.detail.colTask": "Task",
  "purchases.detail.paginationLabel": "animals",
  "purchases.detail.purposeSire": "Bought as breeding bucks",
  "purchases.dialog.title": "New purchase batch",
  "purchases.dialog.createAnimalsHint":
    "Animal stubs and the 45-day quarantine protocol will be created: day 1 arrival check, dung sample and rest → day 4 four-drug drench and ET + TT → days 5-9 liver tonic + AD3E → day 11 PPR, goat pox (males and young females) and FMD → day 18 dung counts → day 25 ET + TT booster → day 30 vet visit (females and breeding bucks) → day 39 FMD booster → day 45 footbath and release. Goats left out of a dose get it on a later handling day. ",
  "purchases.dialog.noAnimalsHint":
    "With animal-stub creation off, this records only the batch and any purchase expense; it creates no quarantine protocol tasks. ",
  "purchases.dialog.expenseHint":
    "An ANIMAL_PURCHASE expense is booked when a total price is provided.",
  // decision-7-extras: a male batch is for fattening (the default) or kept as sires.
  "purchases.dialog.purpose": "What are they for?",
  "purchases.dialog.purposeFattening": "Fattening for sale",
  "purchases.dialog.purposeSire": "Breeding bucks to keep",
  "purchases.form.sectionTitle": "Batch details",
  "purchases.form.date": "Date *",
  "purchases.form.supplier": "Supplier",
  "purchases.form.originMarket": "Origin market",
  "purchases.form.transportHours": "Transport hours",
  "purchases.form.transportHint":
    "Journey length from the purchase market to the farm (0–{max} h).",
  "purchases.form.count": "Count *",
  "purchases.form.sex": "Sex *",
  "purchases.form.avgAge": "Avg age (months)",
  "purchases.form.avgAgeHint":
    "Fractional months are spread across the actual day span of the surrounding calendar month, not a fixed average, so the estimated birth date stays accurate even across February.",
  "purchases.form.avgWeight": "Avg weight (kg)",
  "purchases.form.totalPrice": "Total price (₹)",
  "purchases.form.weights": "Individual arrival weights (kg)",
  "purchases.form.weightsHelp_one":
    "One weight per line — exactly {count} line for this animal. Left blank, every stub gets the average weight above.",
  "purchases.form.weightsHelp_many":
    "One weight per line — exactly {count} lines for these {count} animals. Left blank, every stub gets the average weight above.",
  "purchases.form.history": "Seller health history",
  "purchases.form.historyHint":
    "Vaccinations and deworming the seller reports for the source herd.",
  "purchases.form.notes": "Notes",
  "purchases.form.createStubs": "Create animal stubs in QUARANTINE",
  // ui-bug-05: the goats' real ear tags, or short numbers B12-01 … when blank.
  "purchases.earTags.label": "Ear tags (optional, one per line)",
  "purchases.earTags.countMismatch": "Enter exactly {count} ear tags, one per goat — {got} given",
  // animals-fu-02: a batch of one goat (count 1), and a pasted line carrying a
  // tab (tag<TAB>weight from a spreadsheet) or another control character.
  "purchases.earTags.countMismatch_one": "Enter exactly 1 ear tag, one per goat.",
  "purchases.earTags.lineInvalid": "Line {line}: remove the tab or other hidden character.",
  "purchases.earTags.pairing":
    "Write them in the same order as the weights: the first weight is the goat with the first tag.",
  "purchases.earTags.duplicate": "Ear tag {tag} is entered twice. Each goat needs its own tag.",
  "purchases.earTags.taken": "Ear tag {tag} is already on a goat of this farm. Check the tag.",
  "purchases.earTags.lineTooLong": "Line {line}: an ear tag can have at most {max} characters",
  "purchases.autoTags.label": "Leave blank to number them B{batch}-01, B{batch}-02 ...",
  // Fills {batch} above: the number is the batch's, known once it is created.
  "purchases.autoTags.batchNo": "<batch no.>",
  "purchases.form.review": "Review batch",
  "purchases.form.reviewing": "Reviewing…",
  "purchases.review.title": "Review purchase consequences",
  "purchases.review.description":
    "Confirm the batch before these linked farm records are created.",
  "purchases.review.batch": "Batch",
  "purchases.review.batchSummary": "{count} {sex} {species}",
  "purchases.review.sexFemale": "female",
  "purchases.review.sexMale": "male",
  "purchases.species": "goat",
  "purchases.speciesPlural": "goats",
  "purchases.review.purchaseDate": "Purchase date",
  "purchases.review.animalStubs": "Animal stubs",
  "purchases.review.stubsInQuarantine": "{count} in QUARANTINE",
  "purchases.review.none": "None",
  "purchases.review.protocolTasks": "Protocol tasks",
  "purchases.review.quarantineSchedule": "45-day quarantine schedule",
  // animals-01 / UI-057: where the day-45 release puts the batch (males to
  // Male kids, females to Foundation), on the review and the batch detail.
  "purchases.releasePen": "After quarantine: {pen}",
  // animals-fu-01: a batch with both sexes (a legacy batch with no sex) says
  // which goes where; each goat the release places elsewhere gets a line.
  "purchases.releasePenMixed": "After quarantine: females {female}, males {male}",
  "purchases.releasePenException": "{tag}: {pen}",
  "purchases.review.noneNoStubs": "None (no animal stubs)",
  "purchases.review.financeEntry": "Finance entry",
  "purchases.review.financeAmount": "{amount} ANIMAL_PURCHASE",
  "purchases.review.noExpense": "No expense amount",
  "purchases.review.noReversal":
    "Creation is immediate. This page does not currently provide a batch reversal.",
  "purchases.review.back": "Back and edit",
  "purchases.review.confirm": "Confirm and create",
  "purchases.review.creating": "Creating…",
  "purchases.toast.created": "Purchase batch created.",
  "purchases.validation.dateRequired": "Date is required",
  "purchases.validation.textMax": "At most {max} characters",
  "purchases.validation.wholeHours": "Whole hours only",
  "purchases.validation.nonnegative": "Cannot be negative",
  "purchases.validation.transportMax": "At most {max} hours",
  "purchases.validation.historyMax": "Seller health history cannot exceed {max} characters",
  "purchases.validation.countWhole": "Count must be a whole number",
  "purchases.validation.countMin": "At least 1 animal",
  "purchases.validation.countMax": "At most {max} animals",
  "purchases.validation.ageMax": "At most {max} months",
  "purchases.validation.weightMax": "At most {max} kg for this farm's species",
  "purchases.validation.priceMax": "Total price cannot exceed ₹1,000,000,000",
  "purchases.validation.moneyMin": "Amount must be ₹0 or at least ₹0.005",
  "purchases.validation.notesMax": "Notes cannot exceed {max} characters",
  "purchases.validation.weightsCount":
    "Enter exactly {count} weights (one per animal) — got {got}",
  "purchases.validation.weightLineRange":
    "Line {line}: each weight must be between {min} and {max} kg",
  "purchases.validation.dateYearMin": "Date must be year 2000 or later",
  "purchases.validation.dateFuture": "Date cannot be in the future",

  // ---------- team page: workers, roles & permission matrix ----------
  "team.title": "Team",
  "team.headerDescription":
    "Manage the workers on this farm, their roles and what each role can do.",
  "team.loading": "Loading the team…",
  "team.loadFailed": "Could not load the team.",
  // security-02: the farm's enrolled worker tablets (Team page card).
  "team.tablets.title": "Worker tablets",
  "team.tablets.description":
    "Tablets set up for this farm's tap-your-name sign-in. Each has its own sign-in allowance, so heavy traffic from elsewhere cannot stop its name list loading.",
  "team.tablets.empty":
    "No tablet is set up yet. On the tablet, open the worker sign-in and tap “Set up this tablet”.",
  "team.tablets.loadFailed": "Could not load the tablets.",
  "team.tablets.name": "Tablet {id}",
  "team.tablets.thisDevice": "This device",
  "team.tablets.setUpBy": "Set up by {name} on {date}",
  "team.tablets.lastUsed": "Last used {date}",
  "team.tablets.notUsedYet": "Not used yet",
  "team.tablets.revoke": "Revoke",
  "team.tablets.revokeTitle": "Revoke this tablet?",
  "team.tablets.revokeBody":
    "It loses its own sign-in allowance and shares the public one, which busy traffic can use up. Workers can still sign in on it with their PINs: for a lost tablet, also change their PINs.",
  "team.tablets.revokeConfirm": "Revoke tablet",
  "team.tablets.revoked": "Tablet revoked.",
  "team.retryTeam": "Retry team",
  "team.staleBanner":
    "Team data could not be refreshed. Actions are disabled until the latest team snapshot loads.",
  "team.retryRefresh": "Retry team refresh",
  "team.waitingForData":
    "Waiting for the latest team data… actions will be available when it finishes.",
  "team.workers.title": "Workers",
  "team.workers.descriptionOwner": "People who can sign in to this farm.",
  "team.workers.descriptionManager":
    "People who can sign in to this farm. Only the farm owner can create worker accounts.",
  "team.workers.emptyTitle": "No workers yet",
  "team.workers.emptyDescription":
    "Add your first worker — they'll see only what their role allows.",
  "team.workers.selfPasswordHint": "Manage your password from Account.",
  "team.workers.protectedHint":
    "You can only manage workers whose current role stays within your own permissions.",
  "team.workers.roleFieldAria": "Role for {name}",
  "team.workers.noRole": "No role",
  "team.table.name": "Name",
  "team.table.email": "Email",
  "team.table.role": "Role",
  "team.table.status": "Status",
  "team.table.actions": "Actions",
  "team.actions.activate": "Activate",
  "team.actions.deactivate": "Deactivate",
  "team.actions.retryActivate": "Retry activate",
  "team.actions.retryDeactivate": "Retry deactivate",
  "team.actions.retryRoleChange": "Retry role change",
  "team.actions.resetPassword": "Reset password",
  "team.actions.edit": "Edit",
  "team.actions.delete": "Delete",
  "team.deactivate.title": "Deactivate {name}?",
  "team.deactivate.body":
    "They will immediately lose access to this farm. The membership and its audit history are retained and can be reactivated later.",
  "team.deactivate.confirm": "Deactivate worker",
  "team.workerForm.title": "Add worker",
  "team.workerForm.description":
    "Choose a web password or tablet PIN. The worker sees only what the selected role allows. This form creates a new worker account; an email that is already registered cannot be enrolled here.",
  "team.workerForm.noAssignableRoles":
    "You have no roles you are allowed to assign. Ask the farm owner to create or grant an assignable role first.",
  "team.workerForm.nameLabel": "Name",
  "team.workerForm.namePlaceholder": "e.g. Ravi Kumar",
  "team.workerForm.emailLabel": "Email *",
  "team.workerForm.passwordLabel": "Password (min 12 chars) *",
  "team.workerForm.roleLabel": "Role *",
  "team.workerForm.adding": "Adding…",
  "team.workerForm.retry": "Retry add worker",
  "team.resetForm.title": "Reset password — {name}",
  "team.resetForm.passwordLabel": "New password (min 12 chars) *",
  "team.resetForm.resetting": "Resetting…",
  "team.resetForm.retry": "Retry password reset",
  "team.roles.title": "Roles",
  "team.roles.description":
    "A role bundles the pages and actions a worker can use. Preset roles are built in — edit them, but they can't be deleted.",
  "team.roles.new": "New role",
  "team.roles.editTitle": "Edit role: {name}",
  "team.roles.emptyTitle": "No roles yet.",
  "team.roles.emptyDescription": "Create a role to control what workers can see and do.",
  "team.roles.emptyCta": "Create a role",
  "team.roles.preset": "Preset",
  "team.roles.presetSuffix": " · built in — edits allowed, deletion not",
  "team.roles.memberCount_one": "{count} member",
  "team.roles.memberCount_many": "{count} members",
  "team.roles.noPermissions": "No permissions.",
  "team.roles.ownerOnlyHint":
    "Only the farm owner can edit or delete a team-manager role.",
  "team.roles.ceilingHint":
    "You can only edit or delete roles whose permissions you also hold.",
  "team.roles.presetDeleteHint": "Preset roles can't be deleted.",
  "team.roles.assignedDeleteHint":
    "Role still has workers assigned — reassign them first.",
  "team.roles.deleteTitle": "Delete role \"{name}\"?",
  "team.roles.deleteBody":
    "Workers holding only this role lose their assignment. The action cannot be undone.",
  "team.roles.deleteConfirm": "Delete role",
  "team.roles.retryDelete": "Retry delete role",
  "team.roles.nameLabel": "Role name *",
  "team.roles.namePlaceholder": "e.g. Night Watchman",
  "team.roles.descriptionLabel": "Description",
  "team.roles.descriptionPlaceholder": "what this role is responsible for",
  "team.roles.permissionsTitle": "Permissions",
  "team.roles.permissionsHint":
    "Selecting an action also selects the view permission needed to reach it. Permissions you do not hold are shown disabled; existing checked ones are retained when you save.",
  "team.roles.retainedHint": "(retained; you cannot change this)",
  "team.roles.ownerGrantOnlyHint": "(only the farm owner can grant this)",
  "team.roles.cannotGrantHint": "(you cannot grant this)",
  "team.roles.requiresHint": "Requires {label}.",
  "team.roles.requiredByHint": "Required by {labels}.",
  "team.roles.saving": "Saving…",
  "team.roles.retrySave": "Retry save role",
  "team.roles.retryCreate": "Retry create role",
  "team.roles.save": "Save role",
  "team.roles.create": "Create role",
  "team.roleChange.title": "{name} no longer sees Plan or Money",
  "team.roleChange.titlePlan": "{name} no longer sees Plan",
  "team.roleChange.titleMoney": "{name} no longer sees Money",
  "team.roleChange.body":
    "Planner, Simulation, Ops Simulation and Finance are no longer in this role's menu. The farm's plans and money stay with you unless this role's work needs them.",
  "team.roleChange.bodyPlan":
    "Planner, Simulation and Ops Simulation are no longer in this role's menu. The farm's plans stay with you unless this role's work needs them.",
  "team.roleChange.bodyMoney":
    "Finance is no longer in this role's menu. The farm's money stays with you unless this role's work needs it.",
  "team.roleChange.keep": "Keep as is",
  "team.roleChange.giveBack": "Give back",
  "team.roleChange.givenBack": "{name} can see Plan and Money again.",
  "team.roleChange.kept": "{name} stays as it is now.",
  "team.validation.emailInvalid": "Enter a valid email address",
  "team.validation.emailMax": "Email must be at most 254 characters",
  "team.validation.pickRole": "Pick a role",
  "team.validation.passwordMin": "Password must be at least 12 characters",
  "team.validation.passwordMax": "Password must be at most 128 characters",
  "team.validation.nameRequired": "Name is required",
  "team.toast.roleUpdated": "Role updated.",
  "team.toast.workerActivated": "Worker activated.",
  "team.toast.workerDeactivated": "Worker deactivated.",
  "team.toast.workerAdded": "Worker added.",
  "team.toast.passwordReset": "Password reset.",
  "team.toast.roleSaved": "Role saved.",
  "team.toast.roleCreated": "Role created.",
  "team.toast.roleDeleted": "Role deleted.",

  // ---------- finance ledger ----------
  "finance.title": "Finance",
  "finance.description": "Income, expenses and monthly profit & loss for the farm.",
  "finance.loading": "Loading finance…",
  "finance.loadFailed": "Could not load finance.",
  "finance.retry": "Retry finance",
  "finance.newTransaction": "New transaction",
  "finance.addTransaction": "Add transaction",
  "finance.retryAdd": "Retry add transaction",
  "finance.saving": "Saving…",
  "finance.toast.saved": "Transaction saved.",
  "finance.totalIncome": "Total income (all time)",
  "finance.totalExpense": "Total expense (all time)",
  "finance.netAllTime": "Net (all time)",
  "finance.pnlTitle": "Monthly P&L (last 12 months)",
  "finance.pnlEmpty.title": "No transactions yet.",
  "finance.pnlEmpty.description": "Record income and expenses to build the monthly P&L.",
  "finance.income": "Income",
  "finance.expense": "Expense",
  "finance.net": "Net",
  "finance.memo.feedStock": "Feed stock on hand {amount} (memo — not an expense).",
  "finance.memo.deathsOne":
    "{count} death in the last {months} months, est. {loss} (memo — not an expense).",
  "finance.memo.deathsMany":
    "{count} deaths in the last {months} months, est. {loss} (memo — not an expense).",
  "finance.memo.lossUnvalued": "loss unvalued — no weighed sale in the window",
  "finance.transactionsTitle": "Transactions",
  "finance.transactionsDescription": "Filter the ledger by month, type or category.",
  "finance.sortingNote": "Sorting applies to the current page.",
  "finance.updating": "Updating transactions…",
  "finance.filterByMonth": "Filter by month",
  "finance.filterByType": "Filter transactions by type",
  "finance.filterByCategory": "Filter transactions by category",
  "finance.allTypes": "All types",
  "finance.allCategories": "All categories",
  "finance.clearFilters": "Clear filters",
  "finance.emptyFiltered.title": "No transactions match.",
  "finance.emptyFiltered.description": "Try clearing the filters.",
  "finance.empty.title": "No transactions yet",
  "finance.empty.description": "Record income and expenses to build the farm ledger.",
  "finance.paginationLabel": "transactions",
  "finance.date": "Date",
  "finance.type": "Type",
  "finance.category": "Category",
  "finance.amount": "Amount",
  "finance.animal": "Animal",
  "finance.notes": "Notes",
  "finance.col.month": "Month",
  "finance.col.source": "Source / audit",
  "finance.col.actions": "Actions",
  "finance.void": "VOID",
  "finance.manualEntry": "Manual entry",
  "finance.correctionOf": "Correction of transaction #{number}",
  "finance.sourceLine": "Source: {source}",
  "finance.voidReasonLine": "Void reason: {reason}",
  "finance.correct": "Correct",
  "finance.animalNumber": "Animal #{number}",
  "finance.source.animalPurchase": "Animal purchase",
  "finance.source.animalSale": "Animal sale",
  "finance.source.healthEvent": "Health event",
  "finance.source.purchaseBatch": "Purchase batch",
  "finance.form.amountLabel": "Amount (₹) *",
  "finance.form.animalOptional": "Animal (optional)",
  "finance.form.noAnimal": "No animal",
  "finance.form.chooseAnimal": "Choose an animal for this transaction",
  "finance.form.noAnimalAccess":
    "You don't have animal access, so this transaction will be saved without an animal link.",
  "finance.form.notesPlaceholder": "description",
  "finance.correction.title": "Correct transaction #{number}",
  "finance.correction.description":
    "The original row will be marked void and retained. This creates an audited replacement; it does not rewrite financial history.",
  "finance.correction.confirmHint":
    "Confirm the consequence checkbox before recording the correction.",
  "finance.correction.confirmLabel":
    "I understand the original transaction will be voided and replaced.",
  "finance.correction.feedQuantity": "Corrected quantity (kg)",
  "finance.correction.animalReadOnly": "Animal (read only)",
  "finance.correction.linkedAnimal": "Linked animal",
  "finance.correction.noAnimalLinked": "No animal linked",
  "finance.correction.noAnimalAccess":
    "You don't have animal access, so this correction preserves the existing link.",
  "finance.correction.chooseAnimal": "Choose an animal for the correction",
  "finance.correction.reasonLabel": "Correction reason *",
  "finance.correction.saving": "Saving correction…",
  "finance.correction.retry": "Retry correction",
  "finance.correction.submit": "Record correction",
  "finance.correction.toast": "Correction recorded. The original entry remains in the audit trail.",
  "finance.validation.dateRequired": "Date is required",
  "finance.validation.dateFuture": "Date can't be in the future",
  "finance.validation.amountPositive": "Amount must be greater than 0",
  "finance.validation.amountMin": "Amount must be at least ₹0.005",
  "finance.validation.amountMax": "Amount cannot exceed {max}",
  "finance.validation.amountRequired": "Amount is required",
  "finance.validation.amountNegative": "Amount can't be negative",
  "finance.validation.moneyMin": "Amount must be ₹0 or at least ₹0.005",
  "finance.validation.quantityPositive": "Quantity must be greater than 0",
  "finance.validation.kgMin": "Quantity must be at least 0.0005 kg",
  "finance.validation.quantityMax": "Quantity cannot exceed 1,000,000 kg",
  "finance.validation.reasonMin": "Reason must be at least 3 characters",

  // ---------- insurance validation ----------
  "insurance.validation.policyNumberRequired": "Policy number is required",
  "insurance.validation.policyNumberMax": "Policy number cannot exceed 60 characters",
  "insurance.validation.insurerRequired": "Insurer is required",
  "insurance.validation.insurerMax": "Insurer cannot exceed 120 characters",
  "insurance.validation.sumInsuredPositive": "Sum insured must be greater than 0",
  "insurance.validation.sumInsuredMax": "Sum insured cannot exceed {max}",
  "insurance.validation.premiumRequired": "Premium is required",
  "insurance.validation.premiumNegative": "Premium cannot be negative",
  "insurance.validation.premiumMax": "Premium cannot exceed {max}",
  "insurance.validation.startDateRequired": "Start date is required",
  "insurance.validation.startDateFuture": "Start date can't be in the future",
  "insurance.validation.renewalDateRequired": "Renewal date is required",
  "insurance.validation.renewalBeforeStart": "Renewal date cannot be before the start date",
  "insurance.validation.notesMax": "Notes cannot exceed {max} characters",
  "insurance.validation.newRenewalDateRequired": "New renewal date is required",
  "insurance.validation.renewalAfterCurrent": "Must be after the current renewal date {date}",
  "insurance.validation.moneyMin": "Amount must be ₹0 or at least ₹0.005",

  // ---------- feeding plan page ----------
  "feeding.plan.title": "Feeding — today",
  "feeding.plan.description": "The 3-shift ration plan and what's been dispensed so far.",
  "feeding.plan.loading": "Loading feeding plan…",
  "feeding.plan.suspenseTitle": "Feeding",
  "feeding.plan.suspenseDescription":
    "Today's three-shift feed plan, dispensing log and ration settings.",
  "feeding.plan.loadFailed": "Could not load the feeding plan.",
  "feeding.plan.retry": "Retry feeding plan",
  "feeding.plan.recipesLoadFailed":
    "Could not load the recipe catalog. Recipes already present in today's plan remain available; reload the catalog before recording any other ration.",
  "feeding.plan.retryRecipes": "Retry recipes",
  "feeding.plan.cardTitle": "Plan (headcount × kg/head, split 40 / 20 / 40)",
  "feeding.plan.cardDescription": "Per-bucket rations split across the three daily shifts.",
  "feeding.plan.empty.title": "No active animals — nothing to feed.",
  "feeding.plan.empty.description":
    "Once animals are active, their ration plan will show up here.",
  "feeding.plan.empty.addAnimals": "Add animals",
  "feeding.plan.logTruncatedNotice":
    "Today's dispensing log contains {total} entries; the log below shows only the latest {shown} (response limit {limit}). Plan progress and completion remain exact because they use full-day totals computed by the server.",
  "feeding.plan.bucketTotalsHint":
    "Bucket totals show volume. A bucket is complete only when every planned recipe and shift is complete.",
  "feeding.plan.complete": "complete",
  "feeding.plan.rationsProgress": "{complete}/{total} rations",
  "feeding.plan.bucketRecorded": "{recorded} / {planned} kg recorded",
  "feeding.plan.lineMeta": "{heads} heads · {kgPerHead} kg/head · {dailyKg} kg/day",
  "feeding.plan.scaledFromMean": "scaled from mean {kg} kg",
  "feeding.plan.dryMatter": "approx. {kg} kg dry matter",
  "feeding.plan.dryMatterPctBw": "approx. {kg} kg dry matter, {pct}% of body weight",
  "feeding.plan.weaningOverdue": "weaning overdue — complete the weaning duty",
  "feeding.plan.buckSupplement": "includes {kg} kg breeding-season supplement",
  "feeding.plan.fixedBadge": "Fixed by farm",
  "feeding.plan.belowNeed": "Fixed amount gives {pct}% of the dry-matter need — check the ration",
  // feeding-fu-04: the same warning to whoever cannot change the ration
  // (no feeding.rations: the feed crew).
  "feeding.plan.belowNeedCrew":
    "Fixed amount gives {pct}% of the dry-matter need — tell the farm manager",
  "feeding.plan.creepRamp": "follows the age ramp",
  "feeding.plan.recordedLine": "Recorded {dispensed} / {daily} kg",
  "feeding.plan.recordedAllocation": "Shared allocation recorded {dispensed} / {daily} kg",
  "feeding.plan.sharedSegments": "shared across {count} segments",
  "feeding.plan.segmentAll": "all animals",
  "feeding.plan.segmentCreep": "creep band {band}",
  // decision-7-extras: the males moved into Male kids, on their 14-day step-up.
  "feeding.plan.segmentStepUp": "Moved in (first 14 days: step-up before the finisher)",
  // feeding-fu-05: quarantined does nursing or late in pregnancy, fed the
  // amount of the pen named in {pen} (the plan line's amount_class).
  "feeding.plan.segmentClass.RECOVERY": "Nursing does ({pen} amount)",
  "feeding.plan.segmentClass.RECOVERYOne": "Nursing doe ({pen} amount)",
  "feeding.plan.segmentClass.PREGNANCY_LATE": "Late-pregnant does ({pen} amount)",
  "feeding.plan.segmentClass.PREGNANCY_LATEOne": "Late-pregnant doe ({pen} amount)",
  "feeding.plan.segmentClass.DELIVERY": "Does near kidding ({pen} amount)",
  "feeding.plan.segmentClass.DELIVERYOne": "Doe near kidding ({pen} amount)",
  // feeding-fu-05: under the quarantine dry-stover line (arrival rest days).
  "feeding.plan.latePregnantRest":
    "{count} late-pregnant does here (day 100 or more): watch for pregnancy toxaemia (dull, off feed, unsteady) and ask the vet whether they need concentrate on the rest days.",
  "feeding.plan.latePregnantRestOne":
    "{count} late-pregnant doe here (day 100 or more): watch her for pregnancy toxaemia (dull, off feed, unsteady) and ask the vet whether she needs concentrate on the rest days.",
  "feeding.plan.doneSuffix": " · Done",
  "feeding.plan.done": "Done",
  "feeding.plan.col.bucket": "Bucket",
  "feeding.plan.col.recipeToday": "Recipe today",
  "feeding.plan.col.heads": "Heads",
  "feeding.plan.col.kgPerHeadDay": "kg/head/day",
  "feeding.plan.col.dailyKg": "Daily kg",
  "feeding.plan.col.morning": "Morning recorded / planned",
  "feeding.plan.col.afternoon": "Afternoon recorded / planned",
  "feeding.plan.col.night": "Night recorded / planned",
  "feeding.plan.col.recipeTotal": "Recipe total",

  // ---------- feeding today's dispensing log ----------
  "feeding.log.title": "Today's dispensing log ({total})",
  "feeding.log.empty.title": "Nothing dispensed yet today.",
  "feeding.log.empty.description":
    "Recorded dispensing will appear here as the shifts progress.",
  "feeding.log.col.shift": "Shift",
  "feeding.log.col.bucket": "Bucket",
  "feeding.log.col.recipe": "Recipe",
  "feeding.log.col.qty": "Qty (kg)",
  "feeding.log.truncatedNotice":
    "Showing the latest {shown} of {total} entries. Use dispensing history below to browse the full ledger.",

  // ---------- feeding dispensing history ----------
  "feeding.history.title": "Dispensing history",
  "feeding.history.description":
    "Browse earlier and backdated dispensing entries; the total comes from the full ledger.",
  "feeding.history.fromDate": "From date",
  "feeding.history.toDate": "To date",
  "feeding.history.clearDates": "Clear dates",
  "feeding.history.rangeError": "From date must be on or before to date.",
  "feeding.history.loading": "Loading history…",
  "feeding.history.updating": "Updating dispensing history…",
  "feeding.history.loadFailed": "Could not load dispensing history.",
  "feeding.history.empty.title": "No dispensing records in this date range.",
  "feeding.history.empty.description":
    "Clear or widen the dates, or record a dispensing entry.",
  "feeding.history.col.date": "Date",
  "feeding.history.paginationLabel": "dispensing records",

  // ---------- feeding dispense dialog ----------
  "feeding.dispense.bucketLabel": "Bucket",
  "feeding.dispense.shiftLabel": "Shift",
  "feeding.dispense.recipeLabel": "Recipe *",
  "feeding.dispense.qtyLabel": "Quantity (kg) *",
  "feeding.dispense.dateLabel": "Date",
  "feeding.dispense.recipePlaceholder": "recipe…",
  "feeding.dispense.dryRoughage": "Dry roughage only",
  // frontend-02: beside a ready-mix shortage in the dispense dialog.
  "feeding.dispense.mixFeed": "Mix feed",

  // ---------- feeding validation (plan + inventory shared floors) ----------
  // kgMin stays byte-identical to MIN_PERSISTED_KG_MESSAGE (lib/persisted-numbers.ts)
  // — the i18n tests pin that, same as the health/purchases money floor.
  "feeding.validation.pickRecipe": "Pick a recipe",
  "feeding.validation.qtyPositive": "Quantity must be greater than 0",
  "feeding.validation.kgMin": "Quantity must be at least 0.0005 kg",
  "feeding.validation.qtyMax": "Quantity cannot exceed 1,000,000 kg",
  "feeding.validation.dateRequired": "Date is required",
  "feeding.validation.dateFuture": "Date can't be in the future",
  "feeding.validation.kgPerHeadPositive": "kg/head must be greater than 0",

  // ---------- feed inventory validation ----------
  "feedingInventory.validation.priceNegative": "Price cannot be negative",
  "feedingInventory.validation.priceMax": "Price cannot exceed ₹1,000,000,000 per kg",
  "feedingInventory.validation.priceFloor":
    "Price must be ₹0 or at least ₹0.005 (or leave blank)",
  "feedingInventory.validation.restockTotalTooSmall":
    "Restock total is too small to round up to ₹0.01",
  "feedingInventory.validation.restockCostMax": "Restock cost cannot exceed ₹1,000,000,000",
  "feedingInventory.validation.wholeBatches": "Whole batches only",
  "feedingInventory.validation.batchesMin": "At least 1 batch",
  "feedingInventory.validation.batchesMax": "At most 50 batches",
  "feedingInventory.validation.levelRequired": "Enter a level, or choose No alerts",
  "feedingInventory.validation.levelPositive": "The level must be more than 0 kg",
  "feedingInventory.validation.levelMax": "The level cannot exceed 1,000,000 kg",
  "feedingInventory.validation.levelGrams": "Use at most 3 decimal places (whole grams)",
  "animals.list.title": "Herd",
  "animals.list.description_one": "{count} animal",
  "animals.list.description_many": "{count} animals",
  "animals.list.sortNeedsOnePage":
    "Sorting works when the list fits on one page — filter by pen or male/female first.",
  "animals.list.loading": "Loading animals…",
  "animals.list.updating": "Updating animals…",
  "animals.list.loadFailed": "Could not load animals.",
  "animals.list.retry": "Retry animals",
  "animals.list.paginationLabel": "animals",
  "animals.list.colTag": "Tag",
  "animals.list.colName": "Name",
  "animals.list.colSex": "Sex",
  "animals.list.colBreed": "Breed",
  "animals.list.colBucket": "Bucket",
  "animals.list.colStatus": "Status",
  "animals.list.colAge": "Age (mo)",
  "animals.list.colWeight": "Weight",
  "animals.list.ageMonths": "{count} mo",
  "animals.list.weightNotRecorded": "weight not recorded",
  "animals.filter.byBucket": "Filter animals by bucket",
  "animals.filter.bySex": "Filter animals by sex",
  "animals.filter.byStatus": "Filter animals by status",
  "animals.filter.searchAriaLabel": "Search animals by tag or name",
  "animals.create.title": "Add animal",
  "animals.create.submit": "Save animal",
  "animals.create.saving": "Saving…",
  "animals.create.tagNumber": "Tag number",
  "animals.create.tagPlaceholder": "Auto-generated if blank (e.g. {prefix}-7KP2D)",
  "animals.create.name": "Name",
  "animals.create.sexLabel": "Sex *",
  "animals.create.sourceLabel": "Source *",
  "animals.create.sourceBorn": "Historical born-on-farm import",
  // animals-01: the Source select is an entry mode. A new purchase gets its
  // one-head batch and 45-day quarantine; the two "already on the farm" modes
  // are owner-attested historical imports into a chosen pen, no quarantine.
  "animals.create.sourcePurchased": "New purchase (arrives into quarantine)",
  "animals.create.sourceExistingPurchased": "Already on the farm – bought earlier",
  "animals.create.noGrantHint":
    "You cannot create animals directly: a new purchase needs purchases.manage, and adding goats already on the farm is owner-only. Ask the farm owner to record the purchase batch.",
  "animals.create.chooseBucket": "Choose a bucket",
  "animals.create.existingPurchasedNote":
    "For a goat the farm bought before it used this app: it goes straight into the bucket you choose, with no quarantine duties. Only the owner can add one, and the reason is kept on its record.",
  "animals.create.recentPurchaseHint":
    "Bought in the last 45 days? Use 'New purchase' with the real purchase date, so its quarantine is tracked.",
  "animals.create.historicalExpenseHint":
    "A price books the purchase as an expense on the purchase date (leave it blank for no cost).",
  "animals.create.saveAndAddAnother": "Save and add another",
  "animals.create.bucketLabel": "Bucket *",
  "animals.create.quarantineNote":
    "Purchased animals must enter quarantine. Complete the quarantine protocol before moving this animal into the production herd.",
  "animals.create.breedingHint":
    "BREEDING imports require {animal} of at least {months} months and {weight} kg.",
  "animals.create.breed": "Breed",
  "animals.create.breedPlaceholder": "e.g. {breed} (the default when blank)",
  "animals.create.dateOfBirth": "Date of birth",
  "animals.create.estimatedDob": "Estimated DOB",
  "animals.create.historicalNote":
    "Historical import only. Normal births must be recorded through the {parturition} register so the dam, sire and {parturition} record remain linked.",
  "animals.create.importReasonLabel": "Historical import reason *",
  "animals.create.birthType": "Birth type",
  "animals.create.birthWeight": "Birth weight (kg)",
  "animals.create.entryWeight": "Entry weight (kg)",
  "animals.create.entryWeightDate": "Entry weight date",
  "animals.create.purchaseDate": "Purchase date",
  "animals.create.purchasePrice": "Purchase price (₹)",
  "animals.create.sellerName": "Seller name",
  "animals.create.notes": "Notes",
  "animals.create.requiredNote": "Fields marked * are required.",
  "animals.validation.dateFuture": "Date can't be in the future",
  "animals.validation.birthWeightMin": "A newborn {young} weighs at least {min} kg",
  "animals.validation.birthWeightMax": "A newborn {young} weighs at most {max} kg",
  "animals.validation.weightMin": "Weight must be 0 kg or at least 0.0005 kg",
  "animals.validation.purchasePriceMax": "Purchase price cannot exceed ₹1,000,000,000",
  "animals.validation.moneyMin": "Amount must be ₹0 or at least ₹0.005",
  "animals.validation.kgMin": "Quantity must be at least 0.0005 kg",
  "animals.validation.weightMax": "At most {max} kg for this farm's species",
  "animals.validation.textMax": "Max {max} characters",
  "animals.validation.weightDateNeedsWeight": "Entry weight date requires an entry weight",
  "animals.validation.bucketSex": "Only {sex} animals may enter {bucket}",
  "animals.validation.sexMale": "male",
  "animals.validation.sexFemale": "female",
  "animals.validation.chooseBucket": "Choose the bucket this animal is in",
  "animals.validation.existingNoQuarantine":
    "A goat already on the farm does not go into quarantine: choose the bucket it is in",
  "animals.validation.historicalPriceNeedsDate":
    "Enter the purchase date for this price: the expense is booked on that date",
  "animals.validation.importReasonRequired":
    "Explain why this historical animal is being imported",
  "animals.validation.workflowBuckets":
    "Pregnancy, delivery and recovery buckets require their linked workflow records",
  "animals.validation.breedingNeedsDob":
    "A breeding import requires a date of birth or estimated DOB",
  "animals.validation.breedingMinAge":
    "A {animal} must be at least {min} months old to enter BREEDING",
  "animals.validation.breedingMinWeight":
    "Entry weight must be at least {min} kg to enter BREEDING",
  "animals.toast.added": "Animal added.",
  "picker.animal.placeholder": "Pick an animal",
  "picker.animal.dialogTitle": "Choose an animal",
  "picker.animal.dialogDescription": "Search by tag or name. Results are loaded in pages.",
  "picker.animal.searchLabel": "Search animals",
  "picker.animal.searchPlaceholder": "Search tag or name…",
  "picker.animal.noMatch": "No animals match this search.",
  "picker.animal.noEligibleMatch": "No eligible animals match this search.",
  "picker.animal.noEligibleYet":
    "No eligible animals in the records checked yet. Load more to continue.",
  "picker.healthAnimal.dialogDescription": "Search active animals by tag, name or exact #id.",
  "picker.healthAnimal.searchLabel": "Search health animals",
  "picker.healthAnimal.searchPlaceholder": "Search tag, name or #animal ID…",
  "picker.healthAnimal.noMatch": "No active animals match this search.",
  "picker.healthAnimal.restrictedSuffix": " — movement restricted",
  "picker.batch.placeholder": "Pick a purchase batch",
  "picker.batch.dialogTitle": "Choose a purchase batch",
  "picker.batch.dialogDescription": "Find a targetable purchase batch by its exact batch ID.",
  "picker.batch.searchLabel": "Search health purchase batches",
  "picker.batch.searchPlaceholder": "Enter batch ID…",
  "picker.batch.noMatch": "No targetable purchase batches match this search.",
  "picker.batch.optionLabel": "Batch #{id} — {count} active in quarantine",

  // ---------- breeding page ----------
  "breeding.title": "Breeding",
  "breeding.ultrasoundRedirect.description": "Opening the ultrasound check for this breeding record…",
  "breeding.ultrasoundRedirect.loading": "Loading the ultrasound check…",
  "breeding.description": "Breeding records, ultrasound checks and pregnancy outcomes.",
  "breeding.add": "Add breeding",
  "breeding.loading": "Loading breeding records…",
  "breeding.updating": "Updating breeding records…",
  "breeding.error.loadFailed": "Could not load breeding records.",
  "breeding.error.retry": "Retry breeding records",
  "breeding.error.loadLinkedFailed": "Could not load the linked ultrasound record.",
  "breeding.error.retryLinked": "Retry ultrasound record",
  "breeding.empty.title": "No breeding records yet.",
  "breeding.empty.description":
    "Add a breeding to start tracking ultrasound checks and expected {parturition} dates.",
  "breeding.list.title": "Breeding records",
  "breeding.list.description":
    "Ultrasound is due {days} days after breeding; confirmed pregnancies get an expected {parturition} date.",
  "breeding.list.paginationLabel": "breeding records",
  "breeding.table.bred": "Bred",
  "breeding.table.cycle": "Cycle",
  "breeding.table.ultrasound": "Ultrasound",
  "breeding.table.outcome": "Outcome",
  "breeding.table.actions": "Actions",
  "breeding.table.expectedParturition": "Expected {parturition}",
  "breeding.table.ultrasoundDone": "done",
  "breeding.table.ultrasoundDue": "due {date}",
  "breeding.card.cycle": "Cycle {number}",
  "breeding.card.ultrasoundDone": "Ultrasound done",
  "breeding.card.ultrasoundDue": "Ultrasound due {date}",
  "breeding.card.noUltrasound": "No ultrasound planned",
  "breeding.card.youngDetected": "{young} detected: {count}",
  "breeding.card.expectedParturition": "Expected {parturition}: {date}",
  "breeding.card.lossNotes": "Loss notes",
  // breeding-09: the sire of a record with no herd buck (a legacy AI service,
  // or breeding-01's pregnancy from an off-farm service). Only a herd buck has
  // a profile to link, so these are plain text.
  "breeding.sire.semenNotRecorded": "Semen {noun} not recorded",
  "breeding.sire.notRecorded": "not recorded",
  "breeding.sire.offFarm": "Off-farm {noun}",
  "breeding.sire.offFarmPhrase": "an off-farm {noun}",
  // breeding-fu-02: the note names a buck the app has no record of: an
  // off-farm buck, or one of the farm's sold before go-live.
  "breeding.sire.notInRecords": "{noun} not in records: {note}",
  "breeding.actions.scanPlanned": "Scan planned {date}",
  "breeding.actions.recordLoss": "Record loss",
  "breeding.deepLink.notAwaiting":
    "Ultrasound record #{id} ({outcome}) is not awaiting a result — nothing to record.",
  "breeding.deepLink.clear": "Clear link",
  "breeding.noun.female": "doe",
  "breeding.noun.femaleCap": "Doe",
  "breeding.noun.male": "buck",
  "breeding.noun.maleCap": "Buck",
  "breeding.noun.malePlural": "bucks",
  "breeding.noun.malePluralCap": "Bucks",
  "breeding.noun.young": "kid",
  "breeding.noun.youngCap": "Kid",
  "breeding.noun.youngPluralCap": "Kids",
  "breeding.noun.parturition": "kidding",
  "breeding.noun.parturitionPastCap": "Kidded",
  "breeding.dialog.description":
    "A pregnancy-check task is auto-created ({days} days after the service).",
  "breeding.dialog.availabilityUnavailable":
    "Candidate availability is unavailable. Refresh the breeding records before adding a breeding.",
  "breeding.dialog.noEligibleFemales": "No breeding-ready females right now.",
  "breeding.dialog.gateCopy":
    "A {female} must be at least {femaleMonths} months old and {femaleWeight} kg to breed; {males} {maleMonths} months and {maleWeight} kg.",
  "breeding.form.femaleLabel": "{noun} *",
  "breeding.form.maleLabel": "{noun} *",
  "breeding.form.selectFemalePlaceholder": "Select {noun}",
  "breeding.form.chooseFemaleTitle": "Choose a breeding-ready {noun}",
  "breeding.form.selectMalePlaceholder": "Select {noun}",
  "breeding.form.chooseMaleTitle": "Choose an active {noun}",
  // breeding-02: the buck picker for an earlier service date lists bucks in
  // the herd on that day, including one sold, culled or dead since.
  // breeding-fu-02: titled by the service, since the pen is judged on today.
  "breeding.form.chooseMaleTitleOnDate": "Choose a {noun} for a service on {date}",
  "breeding.form.methodLabel": "Method *",
  "breeding.form.methodAria": "Breeding method",
  "breeding.form.methodNaturalHint": "Herd {noun}",
  "breeding.form.methodNote":
    "Natural cover with a herd {noun} is the only supported method — AI is not part of the protocol.",
  "breeding.form.noEligibleMales":
    "No eligible {nouns} are available. {nounsCap} on hold, in quarantine, or otherwise restricted cannot be selected.",
  "breeding.form.semenSireLabel": "Semen {noun} (optional)",
  "breeding.form.semenSirePlaceholder": "{noun} name / straw code",
  "breeding.form.semenSireHint": "The sire named on the straw used for this {noun}.",
  "breeding.form.dateLabel": "Breeding date *",
  "breeding.form.dateAsOfHint":
    "Pick this date first: the lists below are checked on it, so a {noun} sold, culled or dead since can still be picked for a service before he left the herd.",
  // breeding-fu-02: past the {days}-day window the server judges candidates
  // on, the lists are today's.
  "breeding.form.dateAsOfOld":
    "For a date more than {days} days ago the lists show today's animals; a buck who has left cannot be picked.",
  "breeding.form.departedBuckCleared":
    "The {noun} you picked had left the herd by this date, so he was taken off. Pick the {noun} who served on this date.",
  "breeding.form.saving": "Saving…",
  "breeding.form.retrySave": "Retry save breeding",
  "breeding.form.submit": "Save breeding",
  "breeding.validation.selectFemale": "Select a {noun}",
  "breeding.validation.selectMaleNatural": "Select a {noun} for a natural service",
  "breeding.validation.dateInvalid": "Pick a valid date",
  "breeding.validation.dateFuture": "Date can't be in the future",
  "breeding.toast.saved": "Breeding saved.",
  "breeding.ultrasound.title": "Ultrasound result",
  "breeding.ultrasound.description": "{female} {doeTag} · bred {date} by {buck}",
  // breeding-09: an AI service names its semen buck, or says none was recorded.
  "breeding.ultrasound.descriptionSemen":
    "{female} {doeTag} · {method} on {date} · semen {noun}: {sire}",
  "breeding.ultrasound.plannedScanSuffix": " · planned scan {date}",
  "breeding.ultrasound.resultDateLabel": "Result date *",
  "breeding.ultrasound.dateExplainer":
    "Planned check: {date}. A pregnant result needs that scan. A not-pregnant one is recordable on the service day or the day after (the service was watched and failed), or from day {days} onwards ({female} back in heat) — not in the gap between, where neither is observable. Use the actual historical date for backdated entry.",
  "breeding.ultrasound.youngCountLabel": "{young} count detected",
  "breeding.ultrasound.submit": "Save result",
  "breeding.ultrasound.retrySubmit": "Retry save result",
  "breeding.ultrasound.validation.required": "Result date is required",
  "breeding.ultrasound.validation.tooEarly": "Result date cannot be before {date}",
  "breeding.ultrasound.validation.future": "Result date can't be in the future",
  "breeding.ultrasound.validation.unobservable":
    "A not-pregnant result {days} days after service is not observable — record it on the service day or the day after, or from day {earliest} (return to heat).",
  "breeding.ultrasound.validation.youngCount": "Select the detected {young} count",
  // breeding-05: no result can be dated after the service + 200 days (the
  // longest goat gestation); the server refuses it.
  "breeding.ultrasound.validation.afterCeiling":
    "Result date cannot be after {date} (gestation over {days} days)",
  "breeding.ultrasound.ceilingHint":
    "No goat pregnancy lasts longer than {days} days, so a result for this service can be dated no later than {date}, day {days} after it. Enter the day she was actually checked.",
  // breeding-05 (r1): past day 200 a Pregnant answer is an old scan entered
  // late; her kidding cannot be recorded before it, so it stops at her
  // expected kidding day, never on the day-200 date the box opened on.
  "breeding.ultrasound.validation.pregnantAfterDue":
    "A pregnant result here must be dated on or before {date}, her expected kidding day (day {dueDay} after the service). Her kidding cannot be recorded before the scan date, so enter the day she was actually scanned.",
  "breeding.ultrasound.ceilingHintPregnant":
    "Day {max} after this service has passed, so she is no longer carrying and this records an old scan. Enter the day she was actually scanned pregnant, on or before {date}, her expected kidding day (day {dueDay}). Her kidding can be recorded only from that day on.",
  "breeding.toast.ultrasoundSaved": "Ultrasound result saved.",
  // breeding-04 (UI-024): the scan's three answers, none pre-selected.
  "breeding.scan.result.legend": "Scan result *",
  "breeding.scan.result.pregnant": "Pregnant",
  "breeding.scan.result.notPregnant": "Not pregnant",
  "breeding.scan.result.notSure": "Not sure — check again",
  "breeding.scan.result.required": "Choose the scan result.",
  "breeding.scan.recheckOn": "Check again on",
  "breeding.scan.recheckHint":
    "Usually {days} days after this scan, and no later than {date} (day {max} after the service).",
  "breeding.scan.validation.recheckRequired": "Choose the day to check again.",
  "breeding.scan.validation.recheckAfterScan": "Check again on a day after the scan.",
  "breeding.scan.validation.recheckTooLate":
    "Check again no later than {date} (day {days} after the service).",
  "breeding.scan.validation.recheckClosed":
    "By day {days} a scan can tell — choose Pregnant or Not pregnant.",
  "breeding.scan.validation.notSureTooEarly":
    "Too early: no scan can tell before the pregnancy check on {date} (day {days} after the service).",
  "breeding.toast.recheckPlanned": "Saved as not sure — check again on {date}.",
  "breeding.loss.title": "Record pregnancy loss",
  "breeding.loss.description":
    "{female} {doeTag} · bred {date}. This closes the pregnancy and retains an auditable reason.",
  "breeding.loss.dateLabel": "Loss date *",
  "breeding.loss.causeLabel": "Cause *",
  "breeding.loss.notesLabel": "Notes",
  "breeding.loss.recording": "Recording…",
  "breeding.loss.retrySubmit": "Retry record loss",
  "breeding.loss.validation.required": "Loss date is required",
  "breeding.loss.validation.tooEarly": "Loss date cannot be before {date}",
  "breeding.loss.validation.future": "Loss date can't be in the future",
  "breeding.loss.validation.notesTooLong": "Notes cannot exceed {max} characters",
  // breeding-05: no loss can be dated after the recorded service + 200 days.
  "breeding.loss.validation.afterCeiling":
    "Loss date cannot be after {date} (gestation over {days} days)",
  "breeding.loss.ceilingHint":
    "No goat pregnancy lasts longer than {days} days, so a loss on this pregnancy can be dated no later than {date}, day {days} after the recorded service. If she was never really pregnant (a false pregnancy), say so in the notes.",
  // breeding-fu-01: a pregnancy recorded from an estimated service date
  // (breeding-01) is anchored on its confirmation: its loss, like its
  // kidding, can be dated up to 200 days after it.
  "breeding.loss.estimatedWindow":
    "For a pregnancy recorded from an estimate, the loss date can be up to {date} ({days} days after it was confirmed). If she was never really pregnant (a false pregnancy), say so in the notes.",
  "breeding.toast.lossRecorded": "Pregnancy loss recorded.",
  "breeding.pregnancy.open": "Bought pregnant / off-farm buck",
  "breeding.pregnancy.title": "Record a pregnancy from an off-farm or unrecorded service",
  "breeding.pregnancy.description": "For a doe bought already pregnant, or covered by the seller's or a neighbour's buck. She is recorded pregnant from an estimated service date, and her pre-kidding duties start from today.",
  "breeding.pregnancy.doeLabel": "{noun} *",
  "breeding.pregnancy.doeTitle": "Choose the pregnant {noun}",
  "breeding.pregnancy.prefillIneligible": "{tag} cannot be recorded pregnant now: this {noun} already has an open service or pregnancy, or is in a pen the record cannot start from. Choose another.",
  "breeding.pregnancy.confirmedOnLabel": "Pregnancy confirmed on *",
  "breeding.pregnancy.confirmedOnHint": "The day she was found pregnant: the scan, or the vet's or seller's word checked when she arrived. Not before she was bought.",
  "breeding.pregnancy.modeLabel": "How do you know when she was covered? *",
  "breeding.pregnancy.mode.serviceDate": "Service date",
  "breeding.pregnancy.mode.serviceDateHint": "The day she was covered, as seen or as the seller said",
  "breeding.pregnancy.mode.monthsPregnant": "Months pregnant",
  "breeding.pregnancy.mode.monthsPregnantHint": "What the seller or the vet said, on the confirmation day",
  "breeding.pregnancy.mode.expectedKidding": "Expected kidding date",
  "breeding.pregnancy.mode.expectedKiddingHint": "The kidding date the vet gave",
  "breeding.pregnancy.mode.foetalAge": "Age at the scan",
  "breeding.pregnancy.mode.foetalAgeHint": "The age of the unborn kids the scan gave, in days",
  "breeding.pregnancy.serviceDateLabel": "Service date *",
  "breeding.pregnancy.monthsLabel": "Months pregnant on the confirmation day *",
  "breeding.pregnancy.expectedKiddingLabel": "Expected kidding date *",
  "breeding.pregnancy.foetalAgeLabel": "Age of the unborn kids at the scan (days) *",
  "breeding.pregnancy.preview.title": "What will be recorded",
  "breeding.pregnancy.preview.estimate": "Estimated service date: {date}",
  "breeding.pregnancy.preview.expectedKidding": "Expected kidding: {date}",
  "breeding.pregnancy.preview.gestationDay": "Day {day} of pregnancy today",
  "breeding.pregnancy.preview.staysInQuarantine": "She stays in quarantine. When her batch is released she goes to the pregnancy pen for her day of pregnancy then.",
  "breeding.pregnancy.preview.movesTo": "She moves to the {bucket} pen now.",
  "breeding.pregnancy.preview.duties": "Her pre-kidding duties (ET+TT vaccine, birthing kit, kidding watch) are added; none is dated before today.",
  // breeding-fu-02: her kidding-due duty keeps her expected kidding date.
  "breeding.pregnancy.preview.ekdPassed": "Her expected kidding date ({date}) has passed; the kidding-due duty shows as overdue.",
  "breeding.pregnancy.kidCountLabel": "Kids detected",
  "breeding.pregnancy.kidCountUnknown": "Not known",
  "breeding.pregnancy.sireLabel": "Which buck covered her? *",
  // breeding-fu-02: also a farm buck the app has no record of (sold before go-live).
  "breeding.pregnancy.sireOffFarm": "An off-farm {noun}, or one not in the app",
  "breeding.pregnancy.sireHerd": "Our herd {noun} (owner only)",
  "breeding.pregnancy.sireNoteLabel": "About the {noun} (optional)",
  "breeding.pregnancy.sireNotePlaceholder": "e.g. the seller's black buck",
  "breeding.pregnancy.sireBreedLabel": "Breed of the {noun} (optional)",
  "breeding.pregnancy.buckLabel": "Herd {noun} *",
  // breeding-fu-01: the herd-sire picker lists every male in the herd on the
  // estimated service date, with no mating gate.
  "breeding.pregnancy.herdSireTitle": "Which of our bucks? (any male in the herd on {date})",
  "breeding.pregnancy.buckHint": "Listed as of the estimated service date. Her kids are recorded as this {noun}'s.",
  // breeding-fu-01: a soft check when the doe would have been under about 5
  // months old on the estimated service date.
  "breeding.pregnancy.youngDoeConfirm": "She was only {months} months old then. Check the doe and the estimate before saving.",
  "breeding.pregnancy.youngDoeChecked": "I have checked the doe and the estimate",
  "breeding.pregnancy.ownerOnly": "Only the farm owner can record this. A manager can record a pregnancy only for a doe bought already pregnant (covered before her purchase date), with no herd buck named.",
  "breeding.pregnancy.validation.selectDoe": "Select a {noun}",
  "breeding.pregnancy.validation.dateRequired": "Pick a valid date",
  "breeding.pregnancy.validation.months": "Enter the months pregnant, for example 2 or 2.5",
  "breeding.pregnancy.validation.foetalAge": "Enter the age in whole days",
  "breeding.pregnancy.validation.afterConfirmation": "The service cannot be after the confirmation day",
  "breeding.pregnancy.validation.tooSoonToConfirm": "A pregnancy can be confirmed only from about {days} days after the service. Check the dates.",
  "breeding.pregnancy.validation.tooLongAgo": "This puts the service more than {days} days ago, longer than any goat pregnancy. Check the estimate.",
  "breeding.pregnancy.validation.confirmedBeforePurchase": "The confirmation cannot be before she was bought ({date})",
  "breeding.pregnancy.validation.future": "Date can't be in the future",
  "breeding.pregnancy.validation.selectBuck": "Select the herd {noun}",
  "breeding.pregnancy.submit": "Record pregnancy",
  "breeding.pregnancy.retry": "Retry record pregnancy",
  "breeding.pregnancy.toast": "Pregnancy recorded.",
  "breeding.pregnancy.estimatedBadge": "Estimated date",
  "breeding.pregnancy.estimatedBadgeHint": "Service date estimated: a pregnancy recorded from an off-farm or unrecorded service",

  // ---------- kidding page ----------
  "kidding.title": "Kidding",
  "kidding.description": "Confirmed pregnancies due soon and recent {parturition} history.",
  "kidding.loading": "Loading {parturition} data…",
  "kidding.updating": "Updating {parturition} queues…",
  "kidding.record": "Record {parturition}",
  // ui-bug-08: the header's Record kidding picks any confirmed pregnancy, and
  // an overdue row records a loss.
  "kidding.header.record": "Record kidding",
  "kidding.picker.title": "Which doe kidded?",
  "kidding.picker.empty": "No confirmed pregnancies.",
  "kidding.picker.gestationDay": "Day {day}",
  "kidding.row.recordLoss": "Record loss",
  "kidding.error.loadFailed": "Could not load {parturition} data.",
  "kidding.error.retry": "Retry {parturition} data",
  "kidding.error.loadLinkedFailed": "Could not load the linked pregnancy.",
  "kidding.error.retryLinked": "Retry linked pregnancy",
  "kidding.deepLink.notFound":
    "Pregnancy #{id} is no longer available — it was resolved, recorded, or removed. There is nothing to record here.",
  "kidding.deepLink.alreadyRecorded": "Pregnancy #{id} already has a {parturition} recorded.",
  "kidding.deepLink.notConfirmed":
    "Pregnancy #{id} is no longer confirmed pregnant — no {parturition} to record.",
  "kidding.deepLink.clear": "Clear link",
  "kidding.noun.female": "doe",
  "kidding.noun.femaleCap": "Doe",
  "kidding.noun.young": "kid",
  "kidding.noun.youngCap": "Kid",
  "kidding.noun.youngPlural": "kids",
  "kidding.noun.youngPluralCap": "Kids",
  "kidding.noun.parturition": "kidding",
  "kidding.noun.parturitionCap": "Kidding",
  "kidding.noun.parturitionPlural": "kiddings",
  "kidding.overdue.title": "Overdue (past expected date, no {parturition} recorded)",
  "kidding.overdue.description": "{count} overdue pregnancies in the full queue.",
  "kidding.overdue.wasDue": "was due {date}",
  "kidding.overdue.wasDueHead": "Was due",
  "kidding.overdue.daysLate": "({days}d late)",
  "kidding.overdue.paginationLabel": "overdue pregnancies",
  "kidding.upcoming.title": "Upcoming (next 30 days)",
  "kidding.upcoming.description": "{count} confirmed pregnancies in the full 30-day queue.",
  "kidding.upcoming.emptyTitle": "No confirmed pregnancies due in the next 30 days.",
  "kidding.upcoming.emptyDescription":
    "Confirmed pregnancies appear here as their due dates approach — record ultrasound results in Breeding.",
  "kidding.upcoming.goToBreeding": "Go to Breeding",
  "kidding.upcoming.daysLeft": "{days}d left",
  "kidding.upcoming.cardLine": "Bred {bred} · Expected {expected} · {young} detected: {count}",
  "kidding.upcoming.paginationLabel": "upcoming pregnancies",
  "kidding.table.bred": "Bred",
  "kidding.table.expected": "Expected",
  "kidding.table.daysLeft": "Days left",
  "kidding.table.youngDetected": "{young} detected",
  "kidding.history.title": "Recent {parturitions}",
  "kidding.history.description":
    "Latest recorded {parturitions} with ease and {youngPlural} outcomes.",
  "kidding.history.emptyTitle": "No {parturitions} recorded yet.",
  "kidding.history.emptyDescription":
    "Record a {parturition} from the upcoming list once a {female} delivers.",
  "kidding.history.tableDate": "Date",
  "kidding.history.paginationLabel": "{parturition} records",
  "kidding.history.parityFact": "parity {value}",
  "kidding.history.placentaYes": "placenta passed",
  "kidding.history.placentaNo": "placenta not passed",
  "kidding.history.mastitisFact": "mastitis suspected",
  "kidding.history.colostrumYes": "colostrum within 2 h: yes",
  "kidding.history.colostrumNo": "colostrum within 2 h: no",
  "kidding.history.navelYes": "navel dipped yes",
  "kidding.history.navelNo": "navel dipped no",
  "kidding.history.damRejected": "dam rejected",
  // kidding-litter-and-colostrum: the dam's status at kidding and each kid's
  // colostral ET protection, as stored by the kidding (register Q4, Q6).
  "kidding.history.damEtBoosted": "dam's ET boosted before kidding",
  "kidding.history.damEtNotBoosted": "dam's ET not boosted before kidding",
  "kidding.history.damTtBoosted": "dam's tetanus boosted",
  "kidding.history.damTtNotBoosted": "dam's tetanus not boosted",
  "kidding.history.etProtected": "protected against ET by colostrum",
  "kidding.history.etUnprotected": "no colostral ET protection: ET at 7 days",
  "kidding.history.coccidiosisConfirmed": "coccidiosis confirmed {date}",
  // kidding-litter-and-colostrum (register LITTER-CHECKS): a litter's
  // confirmed coccidiosis puts toltrazuril at the 4-week check of its kidding
  // window's other litters, this year and next (each kid up to 6 weeks and
  // 20 kg not yet treated); the litter's own check only when its kids were
  // under 3 weeks old on the day it was confirmed.
  "kidding.coccidiosis.open": "Coccidiosis confirmed…",
  "kidding.coccidiosis.title": "Coccidiosis confirmed in this litter",
  "kidding.coccidiosis.description":
    "{female} {doeTag}'s litter, born {date}. Record it only when the lab found coccidia in a scouring kid's sample, or a post-mortem found coccidiosis. Treat every kid 3 weeks to 6 months old in this litter's pen now, by the scours rule. Every other litter of this kidding window still to have its 4-week check, and the same window next year, then gets toltrazuril 20 mg/kg once at that check: each kid up to 6 weeks and 20 kg not yet given a coccidiosis drug. This litter's own check keeps the sample rule, unless its kids were under 3 weeks old on the day it was confirmed: then it gets the toltrazuril too.",
  "kidding.coccidiosis.dateLabel": "Confirmed on",
  "kidding.coccidiosis.save": "Save confirmation",
  "kidding.coccidiosis.withdraw": "Withdraw confirmation",
  "kidding.coccidiosis.withdrawHint":
    "Withdraw it only if it was entered by mistake: the 4-week checks go back to the sample rule.",
  "kidding.coccidiosis.saved": "Coccidiosis confirmation saved.",
  "kidding.coccidiosis.withdrawn": "Coccidiosis confirmation withdrawn.",
  "kidding.coccidiosis.validation.required": "Pick the date it was confirmed.",
  "kidding.coccidiosis.validation.beforeBirth": "Cannot be before the litter was born ({date}).",
  "kidding.coccidiosis.validation.future": "Date can't be in the future",
  "kidding.form.ease": "Ease",
  // breeding-04 (UI-024): ease, sex and status start unselected.
  "kidding.form.choose": "Choose",
  "kidding.easeRequired": "Choose how the birth went.",
  "kidding.kid.sexRequired": "Choose male or female.",
  "kidding.kid.statusRequired": "Choose alive, stillborn or died.",
  "kidding.form.placenta": "Placenta passed",
  "kidding.form.notRecorded": "Not recorded",
  "kidding.form.mastitis": "Mastitis suspected",
  "kidding.form.notes": "Notes",
  "kidding.form.saving": "Saving…",
  "kidding.dialog.description": "{female} {doeTag} · due {date}",
  "kidding.dialog.estimatedWindow": "Her service date is an estimate, so the kidding can be dated from her pregnancy confirmation ({from}) up to {to}.",
  "kidding.dialog.detectedSuffix": " ({count} detected)",
  "kidding.dialog.dateLabel": "{parturition} date *",
  "kidding.dialog.addYoung": "Add {young}",
  "kidding.dialog.youngTagLabel": "{young} {index} tag (auto if blank)",
  "kidding.dialog.tagPlaceholder": "auto",
  "kidding.dialog.youngSexLabel": "{young} {index} sex",
  "kidding.dialog.youngWeightLabel": "{young} {index} weight (kg)",
  "kidding.dialog.youngStatusLabel": "{young} {index} status",
  "kidding.dialog.removeYoung": "Remove {young} {index}",
  "kidding.dialog.colostrumLabel": "{young} {index} colostrum within 2 h",
  // kidding-litter-and-colostrum (register Q6): what the colostrum answer
  // decides.
  "kidding.dialog.colostrumHint":
    "A kid that had colostrum within 2 hours from a dam boosted before kidding is protected against ET. Any other kid, or one whose colostrum is not recorded, gets its ET at 7 days old.",
  "kidding.dialog.navelLabel": "{young} {index} navel dipped (7% iodine)",
  "kidding.dialog.damRejectedLabel": "{young} {index} dam rejected",
  "kidding.dialog.mortalityLabel": "{young} {index} mortality date *",
  "kidding.dialog.listedCount": "{count} {noun} listed",
  "kidding.dialog.detectedMismatch":
    " — ultrasound detected {count}. Reconcile the difference or note the reason.",
  "kidding.dialog.outcomeNoteWithDam":
    "Alive {youngPlural} are auto-created as animals (source BORN, {parents}, raised alongside the dam in the RECOVERY bucket). A weaning task is auto-created for {parturition} date + {days} days.",
  "kidding.dialog.outcomeNotePens":
    "Alive {youngPlural} are auto-created as animals (source BORN, {parents}, raised in their sexed young-stock pens). A weaning task is auto-created for {parturition} date + {days} days.",
  "kidding.dialog.outcomeNoteQuarantine":
    "Alive {youngPlural} are auto-created as animals (source BORN, {parents}). The dam is in quarantine, so they stay with her in the QUARANTINE bucket until her batch's quarantine release moves them with her to the RECOVERY bucket. Do not move them out before that. A weaning task is auto-created for {parturition} date + {days} days.",
  "kidding.dialog.parentsDamSire": "dam/sire linked",
  "kidding.dialog.parentsDamOnly": "dam linked; no herd buck is recorded as sire",
  "kidding.dialog.retrySubmit": "Retry save {parturition}",
  "kidding.dialog.submit": "Save {parturition}",
  "kidding.toast.recorded": "Delivery recorded.",
  "kidding.validation.tagMax": "Max {max} characters",
  "kidding.validation.birthWeightMin": "A newborn {young} weighs at least {min} kg",
  "kidding.validation.birthWeightMax": "A newborn {young} weighs at most {max} kg",
  "kidding.validation.dateInvalid": "Pick a valid date",
  "kidding.validation.dateFuture": "Date can't be in the future",
  "kidding.validation.notesTooLong": "Notes cannot exceed {max} characters",
  "kidding.validation.youngMin": "At least one {young}",
  "kidding.validation.litterMax": "A {parturition} delivers at most {max} {youngPlural} on this farm",
  "kidding.validation.mortalityRequired": "Mortality date is required",
  "kidding.validation.mortalityBeforeParturition": "Can't be before the {parturition} date",
  "kidding.validation.dateBeforeWindow": "{parturition} date cannot be before {date}",
  "kidding.validation.dateAfterWindow":
    "{parturition} date cannot be after {date} (gestation over {days} days)",
  // breeding-fu-02: a pregnancy recorded from an estimated service date is
  // anchored on its confirmation, and no date can be after today.
  "kidding.validation.dateAfterWindowEstimated":
    "Kidding date cannot be after {date}: {days} days after the pregnancy was confirmed, or today.",

  "worker.noPermission.title": "No duty access on this account",
  "worker.noPermission.description":
    "This tablet has a farm, but your account can't view duties. Ask a manager to grant duty access.",
  "worker.skipReason": "Skipped on the tablet",
  "nav.primaryAria": "Primary navigation",
  "nav.toggleSidebar": "Toggle Sidebar",
  "nav.mobileSheetTitle": "Sidebar",
  "nav.mobileSheetDescription": "Displays the mobile sidebar.",

  // ---------- account dialog (profile export / password / deletion) ----------
  "account.triggerAria": "Account — {name}",
  "account.title": "Account & password",
  "account.export.heading": "Your data",
  "account.export.description":
    "Download a JSON copy of your account, owned farms and memberships.",
  "account.export.button": "Download my data",
  "account.export.preparing": "Preparing…",
  "account.export.toast": "Your account data export was downloaded.",
  "account.export.failed": "Could not download your account data.",
  "account.password.change": "Change password",
  "account.password.currentLabel": "Current password for password change",
  "account.password.newLabel": "New password",
  "account.password.confirmLabel": "Confirm new password",
  // security-04: shown when two-factor is on.
  "account.password.codeLabel": "Authenticator code for password change",
  "account.password.hint":
    "Changing your password signs out every other device and keeps this one active.",
  "account.password.submitting": "Changing…",
  "account.password.toastRevoked": "Password changed. Other signed-in sessions were revoked.",
  "account.password.toastReconnecting": "Password changed. Reconnecting to your session…",
  "account.password.toastSignInAgain": "Password changed. Sign in again to continue.",
  "account.password.failed": "Could not change the password.",
  "account.validation.currentRequired": "Current password is required",
  "account.validation.newTooShort": "Password must be at least 12 characters",
  "account.validation.confirmRequired": "Confirm the new password",
  "account.validation.mismatch": "Passwords do not match",
  "account.delete.heading": "Delete account",
  "account.delete.description":
    "Deletion removes your sign-in identity and profile and disables your farm access. Inactive membership rows and operational records may retain a pseudonymous audit reference. If you own any farm, deletion is blocked so its records cannot be orphaned.",
  "account.delete.start": "Delete my account…",
  "account.delete.confirmPrompt":
    "Enter your current password to confirm deletion of your sign-in identity and farm access.",
  "account.delete.passwordLabel": "Current password to delete account",
  "account.delete.codeLabel": "Authenticator code to delete account",
  "account.delete.confirm": "Delete account and access",
  "account.delete.deleting": "Deleting…",
  "account.delete.toast":
    "Your sign-in identity and profile were removed, and your farm access was disabled. Inactive membership audit anchors and de-identified operational references may remain.",
  "account.delete.failed": "Could not delete your account.",
  "totp.recoveryCopyFailed": "Could not copy the codes — select and copy them by hand.",

  // ---------- remote picker (shared async-picker chrome) ----------
  "picker.remote.searchPlaceholder": "Search…",
  "picker.remote.dialogDescription": "Search the farm records, then choose one option.",
  "picker.remote.empty": "No matching options.",
  "picker.remote.noEligibleYet": "No eligible options in the records checked yet.",
  "picker.remote.loading": "Loading options…",
  "picker.remote.loadFailed": "Could not load options.",
  "picker.remote.tryAgain": "Try again",
  "picker.remote.searching": "Searching…",
  "picker.remote.moreAvailable": "More records are available.",
  "picker.remote.allChecked": "All matching records checked.",
  "picker.remote.resultsOnOpen": "Results load when this picker opens.",
  "picker.remote.loadMore": "Load more",
  "picker.remote.loadingMore": "Loading more…",
  "picker.remote.nextPageFailed": "The next page could not be loaded. Try Load more again.",
  "picker.remote.refreshFailed":
    "Could not refresh options. Showing the previously loaded results.",
  "picker.remote.selectedItem": "Selected item {value}",
  "picker.remote.resultsAria": "{title} results",
  "picker.remote.statusOptions_one": "{count} option available.",
  "picker.remote.statusOptions_many": "{count} options available.",
  "picker.remote.statusChecked_one": "Checked {checked} of {total} matching record.",
  "picker.remote.statusChecked_many": "Checked {checked} of {total} matching records.",
  "picker.candidates.description": "Search eligible animals by tag or name. Results are loaded in pages.",
  "picker.candidates.searchLabel": "Search breeding candidates",
  "picker.candidates.searchPlaceholder": "Search tag or name…",
  "picker.candidates.emptyMessage": "No eligible {kind} match this search.",
  "picker.candidates.noEligibleYet": "No listed eligible animals in the records checked yet. Load more to continue.",
  "picker.candidates.cullSuffix": " — cull candidate (owner only)",
  "picker.candidates.departedSuffix": " — left the herd {date}",
  // breeding-fu-01: each herd-sire row says whether the male is still in the
  // herd, or when he was sold, died or was culled ({status}: enum status.*).
  "picker.candidates.sireInHerd": " — in the herd",
  "picker.candidates.sireLeft": " — {status} on {date}",
  "simulation.nlm.title": "NLM funding evidence",
  "simulation.nlm.help": "Conditional Jan 2025 policy estimate only. Enter an eligible capital budget excluding working capital, land purchase/rent/lease and personal vehicles. Opening investment needs bank and own funds; a future grant does not fund month zero.",
  "simulation.nlm.unitFemales": "Declared breeding females in eligible unit",
  "simulation.nlm.unitMales": "Declared breeding males in eligible unit",
  "simulation.nlm.eligibleCost": "Eligible capital budget (₹)",
  "simulation.nlm.approvedAmount": "Documented approved subsidy (₹)",
  "simulation.nlm.receiptMonth": "Approved installment {index}: receipt month",
  "simulation.nlm.receiptHelp": "Leave receipt months blank until timing is supported by approval evidence. Each declared receipt is half the approved amount; first after the policy funding milestone, second after verified completion. Months begin at 1.",
  "simulation.nlm.invalid": "Check NLM evidence: paired unit counts, positive approved amount within 50% of eligible capital and the published unit cap, and at most two chronological half installments.",
  "simulation.nlm.estimate": "Conditional subsidy estimate",
  "simulation.nlm.receipts": "Approved receipts within horizon",
  "simulation.nlm.status": "Assessment: {status}",
  "simulation.nlm.policy": "Read the official NLM Jan 2025 policy",
  "simulation.irr.status": "IRR assessment: {status}. Use NPV and MIRR when a unique IRR is unproven.",
  "simulation.results.revision": "Executed saved revision: {revision}",
  "simulation.results.unverifiedBasis": "Execution snapshot unavailable for this older result; rerun to verify its basis.",
  "simulation.festival.title": "Confirmed festival dates (optional)",
  "simulation.festival.help": "Embedded future dates are projections; moon sighting can change the month. 2039 has January and December occurrences. Supply local confirmed dates as YYYY-MM-DD separated by commas, or leave blank to use the embedded calendar.",
  "simulation.festival.source": "Festival date source",
  "simulation.festival.invalid": "Use valid, distinct YYYY-MM-DD dates (at most 40).",
  "simulation.festivalMonths.auto": "Auto – Bakrid calendar",
  "simulation.festivalMonths.autoMonths": "Bakrid months: {months}",
  "simulation.festivalMonths.autoHelp": "Worked out from the embedded Bakrid calendar for this start month and horizon every time you run or save, so changing either never leaves the festival price on the wrong months.",
  "simulation.festivalMonths.customize": "Customize",
  "simulation.festivalMonths.reset": "Reset to Bakrid calendar",
  "simulation.festivalMonths.calendar": "Calendar months: {months}",
  "simulation.festivalMonths.pastHorizon": "Months past the horizon are left out of this run: {months}.",
  "simulation.festivalMonths.fromDates": "Worked out from the confirmed festival dates below.",
  "owner.benchmarks.loadFailed": "Could not load farm benchmarks. Retry to retrieve performance data.",
  "owner.refreshFailed": "Refresh failed. The table shows the last successfully loaded figures.",
  "opsSim.feeding.shiftHeads": "Heads per shift: AM / noon / PM",
  "opsSim.feeding.prepared": "Prepared feed, including top-ups",
  "opsSim.feeding.unused": "Unused prepared feed: reconcile safe reuse or disposal",
  "opsSim.feeding.shiftHelp": "Each delivery follows actual shift occupancy. Morning preparation can need top-ups after moves; unused feed is recorded separately.",
  "screening.filter.unassessable": "Needs retake",
  "screening.status.UNASSESSABLE": "Cannot assess",
  "screening.quality.guidance": "This photo cannot establish health. Take a clear, well-lit photo with the goat visible, then upload it again.",
  "screening.quality.retake": "Upload a clearer photo",
  "screening.stats.unassessable": "Needs retake",
  "screening.review.note": "Review note",
  "screening.review.history": "Review history",
  "screening.review.historyEntry": "Revision {revision} · Reviewer #{author} · {date}",
  "screening.review.legacy": "The original review predates revision history.",
  "screening.review.noHistory": "No review decisions recorded yet.",
  "health.round.title": "Herd round progress",
  "health.round.explainer": "Start to declare which animals this round covers. Record each required component for every listed animal; exclusions need a reason.",
  // health-08-worm-checks round 3: a worm check's panel in place of the
  // general explainer, whose "record ... for every listed animal" is a pen
  // drench (Q8: only the goats the rules pick are dewormed). Round 4: the
  // exclusions wait for the pen's egg count from the lab, and a goat dewormed
  // on the check day is recorded on the goat itself.
  "health.round.explainerWormCheck": "This round is a worm check: deworm only the goats the rules pick (How to work this worm check, below), and record a goat dewormed on the check day on the goat itself (set Linked duty to none, then pick Single animal). Before you record a pen, and only once its egg count is back from the lab, exclude with a reason each of its listed goats you checked and will not deworm: a pen's record marks every goat it still lists as dewormed, and an exclusion cannot be undone.",
  "health.round.start": "Start herd round",
  "health.round.progress": "{covered} of {total} targets covered · {excluded} excluded · {remaining} component doses remaining",
  "health.round.component": "Component being recorded",
  "health.round.pickComponent": "Select a required component",
  // hfu-09: a round asking both halves of a combined vial (ET + TT).
  "health.round.combinedHint": "One vial of {label} gives both: choose it to record both at once.",
  "health.round.snapshot": "Declared on {date}",
  "health.round.coverage": "Recorded components",
  "health.round.exclusion": "Exclusion reason",
  "health.round.targetLeft": "Left the herd: {status}",
  "health.round.exclude": "Exclude selected targets",
  // health-08-worm-checks round 4: said before Exclude on a worm check, where
  // the exclusion is final and can close the check before a pen's egg count
  // decides its drench.
  "health.round.excludeWormCheck": "Worm check: exclude a goat checked and not dewormed only once its pen's egg count is back from the lab. An exclusion cannot be undone: the goat cannot be put back on this check, and the check closes once every listed goat is dewormed or excluded.",
  "health.round.excludeAllDoses": "An exclusion covers every dose of this round ({components}): none can be recorded for the selected animals afterwards. Record the doses the vet still wants them to have first, then exclude them.",
  "health.round.excludeAlsoStops": "Excluding {tag} also stops this round asking for {components}.",
  "health.round.add": "Add an animal to this round",
  "health.round.addAnimal": "Animal to add",
  "health.round.reason": "Reason for cohort change",
  "health.round.selectTarget": "Select {tag} for exclusion",
  "health.round.changed": "Round cohort updated",
  // hfu-02: a batch's release lists its animals in an open whole-herd round
  // and catches up a closed one's CCPP/HS; young-stock and catch-up rounds
  // leave them to a later round (quarantine_joins_on_release false). hfu-13:
  // so does a SKIPPED round, and an open round's note says only those old
  // enough join, and a catch-up round follows if it closes before release.
  // health-fu-01: a closed round's catch-up lists only those old enough
  // (past the round's age gate), so its note says so.
  "health.round.quarantineNote": "{count} animals in purchase-batch quarantine are not on this list: their batch's 45-day schedule vaccinates them. If this round is still open when the batch is released, those old enough join it automatically and their quarantine doses are counted; if it has closed by then, the release puts a catch-up round on the duty board for any CCPP or HS this round gave. Do not add them before release.",
  "health.round.quarantineNoteOne": "{count} animal in purchase-batch quarantine is not on this list: its batch's 45-day schedule vaccinates it. If this round is still open when the batch is released, it joins automatically if old enough and its quarantine doses are counted; if it has closed by then, the release puts a catch-up round on the duty board for any CCPP or HS this round gave. Do not add it before release.",
  "health.round.quarantineNoteClosed": "{count} animals in purchase-batch quarantine were not on this list: their batch's schedule vaccinates them. If this round gave a vaccine their schedule does not give (CCPP, HS), their release puts a catch-up round on the duty board for those old enough.",
  "health.round.quarantineNoteClosedOne": "{count} animal in purchase-batch quarantine was not on this list: its batch's schedule vaccinates it. If this round gave a vaccine its schedule does not give (CCPP, HS), its release puts a catch-up round on the duty board if it is old enough.",
  "health.round.quarantineNoteLater": "{count} animals in purchase-batch quarantine are not on this list: their batch's 45-day schedule vaccinates them, and after release a later round lists them when a dose is due.",
  "health.round.quarantineNoteLaterOne": "{count} animal in purchase-batch quarantine is not on this list: its batch's 45-day schedule vaccinates it, and after release a later round lists it when a dose is due.",
  "health.round.quarantineNoteWormCheck":
    "{count} goats in purchase-batch quarantine are not on this list: their batch's schedule deworms them. If this check is still open when the batch is released, those 2 months and older in its pens join it and are checked like the rest; a deworming given before the release day does not count on this check. Do not add them before release.",
  "health.round.quarantineNoteWormCheckOne":
    "{count} goat in purchase-batch quarantine is not on this list: its batch's schedule deworms it. If this check is still open when the batch is released, it joins if it is 2 months or older and in one of its pens, and is checked like the rest; a deworming given before the release day does not count on this check. Do not add it before release.",
  // Round 2: scored in the quarantine pen, last, with that pen's own boots
  // and tools (the batch's arrival duty), never with the herd.
  "health.round.quarantineNoteWetCheck":
    "{count} goats in purchase-batch quarantine are not on this list: their batch's schedule deworms them. This check is also their eyelid and Five Point Check: score those 1 month and older in the quarantine pen, last, after all the other pens, with that pen's own boots and tools, then wash your hands with soap; tell the owner at once about one at eyelid score 4-5 or with bottle jaw, and do not deworm them from this round. If the check is still open when the batch is released, those 2 months and older join it and are checked like the rest; a deworming given before the release day does not count on this check. Do not add them before release.",
  "health.round.quarantineNoteWetCheckOne":
    "{count} goat in purchase-batch quarantine is not on this list: its batch's schedule deworms it. This check is also its eyelid and Five Point Check: if it is 1 month or older, score it in the quarantine pen, last, after all the other pens, with that pen's own boots and tools, then wash your hands with soap; tell the owner at once if it scores 4-5 or has bottle jaw, and do not deworm it from this round. If the check is still open when the batch is released, it joins if it is 2 months or older and is checked like the rest; a deworming given before the release day does not count on this check. Do not add it before release.",
  "health.round.youngStockNote": "{count} animals are not on this round's list because the kids' rounds and the booster and repeat rounds vaccinate them: kids too young for this round, and animals due this vaccine in a kids' round or a booster and repeat round this month or next. Do not vaccinate them in this round, even if they share a pen with listed animals; vaccinate them when their own round lists them.",
  "health.round.youngStockNoteOne": "{count} animal is not on this round's list because the kids' rounds and the booster and repeat rounds vaccinate it: a kid too young for this round, or an animal due this vaccine in a kids' round or a booster and repeat round this month or next. Do not vaccinate it in this round, even if it shares a pen with listed animals; vaccinate it when its own round lists it.",
  "health.round.youngStockNoteGap": "{count} kids under {age} months are not on this list. The kids' rounds give them {course}; {gap} waits for next year's round unless the vet adds it. Do not vaccinate them in this round.",
  "health.round.youngStockNoteGapOne": "{count} kid under {age} months is not on this list. The kids' rounds give it {course}; {gap} waits for next year's round unless the vet adds it. Do not vaccinate it in this round.",
  // herd-vaccines-01-cadence: the chosen vaccine's timing note, under the
  // round panel of a vaccine round's record (lib/programme-notes.ts).
  "health.round.programmeNote": "How to give {programme}: {note}",
  // health-07: a round with no course programme, gated by its own first-dose
  // age (the deworming round from 2 months, worked as a check).
  "health.round.youngStockNoteTooYoung":
    "{count} kids under {age} months are not on this list: they are too young for this round. Do not dose them from this round, even if they share a pen with listed animals.",
  "health.round.youngStockNoteTooYoungOne":
    "{count} kid under {age} months is not on this list: it is too young for this round. Do not dose it from this round, even if it shares a pen with listed animals.",
  // Round 2: a kid born in quarantine belongs to no batch, so it is counted
  // here, not in the batch note: one in the quarantine pen is scored there,
  // last, with that pen's own boots and tools, never with the herd.
  "health.round.youngStockNoteWetCheck":
    "{count} kids under {age} months are not on this list, and are never dewormed from this round or with their pen. This check is also their eyelid and Five Point Check: score those 1 month and older with the rest (a kid in the quarantine pen: there, last, after all the other pens, with that pen's own boots and tools, then wash your hands with soap). Deworm one only at eyelid score 4-5 or with bottle jaw, on its own, with fenbendazole then levamisole by its own weighed weight, and record it on the kid.",
  "health.round.youngStockNoteWetCheckOne":
    "{count} kid under {age} months is not on this list, and is never dewormed from this round or with its pen. This check is also its eyelid and Five Point Check: score it with the rest if it is 1 month or older (in the quarantine pen: there, last, after all the other pens, with that pen's own boots and tools, then wash your hands with soap). Deworm it only at eyelid score 4-5 or with bottle jaw, on its own, with fenbendazole then levamisole by its own weighed weight, and record it on the kid.",
  "health.round.nothingToStart": "No animal can join this round yet: animals in purchase-batch quarantine follow their batch's schedule, and young kids follow the kids' vaccination rounds.",
  "health.round.bucket": "Bucket: {bucket}",
  "health.round.coveredEarlier": "Covered by an earlier dose: {components}",
  "health.round.finishPendingChange": "Finish or clear the change to the round list before recording.",
  // hfu-12: ticks on other pages of the round's list, and clearing them.
  "health.round.tickedCount": "{count} animals ticked across the pages of this list.",
  "health.round.tickedCountOne": "{count} animal ticked, on another page of this list.",
  "health.round.clearSelection": "Clear selection",
  "health.round.alsoAskedBy": "Also on “{round}” for {component}: give it once, record it in either round.",
  "health.round.alsoAskedByBatch": "Its batch's duty “{duty}” (due {date}) also gives {component}: give it once. A dose recorded here leaves this animal out of that duty.",
  "health.round.alsoAskedByBatchCombined": "Its batch's duty “{duty}” (due {date}) gives {component} together with Tetanus: ask the vet before giving {component} here.",
  "health.round.quarantineAddWarning": "{tag} is in purchase-batch quarantine. Its batch schedule gives deworming, PPR, ET + Tetanus, Goat Pox and FMD. If this round is still open when the batch is released, it joins by itself if its age allows; if the round closes first, a catch-up round asks for any CCPP or HS it gave. Add it now only if the vet orders a vaccine its schedule does not give.",
  "health.round.quarantineAddWarningLater": "{tag} is in purchase-batch quarantine. Its batch schedule gives deworming, PPR, ET + Tetanus, Goat Pox and FMD, and after release a later round lists it when a dose is due. Add it now only if the vet orders a vaccine its schedule does not give.",
  "health.round.quarantineAddOverlap": "This round asks {components}, which its batch schedule also gives.",
  "health.round.quarantineAddConfirm": "The vet ordered this dose during quarantine",
  "worker.offlineShift.title": "Saved shift — offline",
  "worker.offlineShift.description": "This is the last checked board for your current shift, available for up to 12 hours. New duties and permission changes require connection. Actions are saved as drafts; the same worker must sign in, review, and confirm each one before it can be sent.",
  "worker.offlineShift.checked": "Last checked: {date}",
  "worker.offlineShift.formOnline": "This duty needs its linked form and an online session.",
  "worker.offlineShift.unavailable": "No current saved shift is available. Connect and sign in to load the board. Pending duties remain saved for their original worker.",
  "worker.offlineShift.signIn": "Sign in to review offline drafts",
  "worker.offlineShift.continue": "Continue my saved shift offline",
  "simulation.irr.unique": "Unique root verified",
  "simulation.irr.multiple_roots": "Multiple roots",
  "simulation.irr.no_root": "No root in the supported rate range",
  "simulation.irr.indeterminate": "Uniqueness unproven in the solver domain",
  "simulation.irr.not_assessed": "Not assessed",
  "simulation.nlm.ineligible": "Below the published minimum breeding unit",
  "simulation.nlm.unsupported_unit": "Unit size requires an authoritative eligibility decision",
  "simulation.nlm.eligible_cost_unknown": "Eligible capital budget not supplied",
  "simulation.nlm.estimate_only": "Conditional estimate; approval not supplied",
  "simulation.nlm.approved_unscheduled": "Declared approval; no receipts within this horizon",
  "simulation.nlm.approved_scheduled": "Declared approved receipts scheduled in this horizon",
  "simulation.nlm.not_assessed": "Not assessed",
  "planner.conflict.title": "This plan changed",
  "planner.conflict.description": "Your draft and its original revision are preserved. Load the latest saved contents to replace this draft, or keep the draft to review your changes. Keeping it does not authorize overwriting the newer plan.",
  "planner.conflict.latest": "Latest saved plan: {name}, revision {revision}",
  "planner.conflict.keepDraft": "Keep my draft",
  "planner.conflict.loadLatest": "Load latest contents",
  "planner.saved.invalid": "This saved plan needs repair. Its current assumptions are invalid; delete it or ask an administrator to recover its contents.",
  "team.pin.credentialLabel": "Sign-in method",
  "team.pin.passwordMode": "Web password",
  "team.pin.pinMode": "Tablet PIN",
  "team.pin.label": "Worker PIN",
  // ui-bug-09: the PIN lengths this server accepts, under the PIN field and
  // in its error; one sentence for a range, another for a single length.
  "team.pin.validation": "Use {min}–{max} digits for the PIN",
  "team.pin.validationExact": "The PIN must be exactly {n} digits",
  "team.pin.help": "PIN workers sign in on the shared tablet with their farm and name. Share the PIN privately with the worker; it is never shown again after saving.",
  "team.pin.generate": "Generate a {n}-digit PIN",
  "team.pin.set": "Set tablet PIN",
  "team.pin.reset": "Reset tablet PIN",
  "team.pin.title": "Tablet PIN for {name}",
  "team.pin.resetHelp": "This replaces the worker's tablet PIN for this farm and signs them out of this farm's tablets. If this farm created their account and they have no other farm, it also signs them out on every device. An active role is required for tablet sign-in. Workers still awaiting their first password change must complete it before using a PIN. Share the new PIN privately.",
  "team.pin.passwordResetHelp": "This changes the worker's account password and revokes their current sessions. They must change the temporary password at their next sign-in.",
  "team.pin.save": "Save PIN",
  "team.pin.saved": "Worker PIN saved",
  "simulation.evidence.unit.lakh": "lakh",
  "simulation.evidence.unit.crore": "crore",
  "simulation.evidence.unit.kg": "kg",
  "simulation.evidence.quantities": "Quantities used in the explanation: {values}.",
  "simulation.evidence.provenance": "Source references: {sources}.",
  "simulation.evidence.metricUnknownTitle": "Metric explanation",
  "simulation.evidence.metricUnknownBasis": "Read the recorded figures and source references. A translated calculation basis is not available for this metric.",
  "simulation.evidence.metric.project_cost.title": "Project cost",
  "simulation.evidence.metric.project_cost.basis": "Starting capital is the sum of housing, equipment, opening livestock and working capital. Working capital covers average first-year recurring operations for the configured months and excludes livestock purchases. Funded housing capacity uses the selected capacity basis; peak headcount is the larger of the opening herd and the projected physical peak.",
  "simulation.evidence.metric.loan_amount.title": "Bank loan",
  "simulation.evidence.metric.loan_amount.basis": "The bank funds the declared fraction of project cost. Repayment follows the declared term and annual interest rate; a moratorium initially pays interest without repaying principal.",
  "simulation.evidence.metric.subsidy_amount.title": "Subsidy",
  "simulation.evidence.metric.subsidy_amount.basis": "An NLM estimate depends on eligible capital and supported unit bands; only declared approved instalments scheduled within the projection enter cash flow. Working capital, land and personal vehicles are excluded. An estimate is not approval or guaranteed payment, and future grants do not reduce opening equity. Other subsidy inputs are user assumptions about opening-date receipts.",
  "simulation.evidence.metric.equity.title": "Your investment (equity)",
  "simulation.evidence.metric.equity.basis": "Opening equity is project cost less the bank loan and subsidies actually received at opening. It is the owner's initial cash outflow; later subsidy receipts require bridge funding until paid.",
  "simulation.evidence.metric.npv.title": "Net present value (NPV)",
  "simulation.evidence.metric.npv.basis": "Discount monthly cash flows, including recoverable closing assets, at the declared annual rate and subtract opening equity. Loan repayments are costs; this measures the equity owner's return rather than the unlevered whole-project return.",
  "simulation.evidence.metric.mirr.title": "Modified IRR (MIRR)",
  "simulation.evidence.metric.mirr.basis": "Finance negative cash flows at the loan rate and reinvest positive flows at the reinvestment rate. MIRR yields one annual return when both positive and negative flows exist, even if ordinary IRR is ambiguous.",
  "simulation.evidence.metric.irr.title": "Internal rate of return (IRR)",
  "simulation.evidence.metric.irr.basis": "IRR is the annual discount rate at which the same monthly cash-flow series has zero NPV. Compare it with the required return. A missing or unproven unique solution should be judged using NPV and MIRR and the reported solver status.",
  "simulation.evidence.metric.bcr.title": "Benefit-cost ratio (BCR)",
  "simulation.evidence.metric.bcr.basis": "Discounted gross operating revenue plus closing asset recovery is divided by discounted equity, operating costs, tax and debt service. Above 1 means benefits exceed costs. This owner's ratio counts the loan as a cost, so it is not directly comparable with a lender's total-investment benchmark.",
  "simulation.evidence.metric.avg_dscr.title": "Average DSCR",
  "simulation.evidence.metric.avg_dscr.basis": "Divide operating surplus after cash tax by annual loan payments, then average only operating years with principal repayment. Interest-only years and the final balloon are excluded. A ratio above 1 covers debt service from operations; the commonly used bank reference is 1.5.",
  "simulation.evidence.metric.min_dscr.title": "Weakest-year DSCR",
  "simulation.evidence.metric.min_dscr.basis": "This is the lowest DSCR among operating principal-repayment years. Below 1, that year's operations cannot cover debt payments and need extra cash or rescheduling; zero or a negative value means operations cannot fund any part of the instalment.",
  "simulation.evidence.metric.peak_capacity_head.title": "Funded capacity",
  "simulation.evidence.metric.peak_capacity_head.basis": "Compare funded animal places with the larger of the opening herd and the projected physical peak. Their difference is spare capacity; a negative reserve identifies an unfunded housing shortfall.",
  "simulation.evidence.metric.terminal_value.title": "Terminal value",
  "simulation.evidence.metric.terminal_value.basis": "The final cash flow recovers the declared closing livestock, breeding-stock book value, shed, equipment and working capital. These recoveries are asset values rather than operating revenue.",
  "simulation.evidence.metric.tax_total.title": "Cash tax",
  "simulation.evidence.metric.tax_total.basis": "Apply the assumed tax rate after interest, straight-line depreciation and the remaining book value of disposed breeding stock. Deduct eligible losses according to whether loss carryforward is enabled; tax is a cash expense.",
  "simulation.evidence.metric.accounting_profit_total.title": "Accounting profit",
  "simulation.evidence.metric.accounting_profit_total.basis": "Cumulative accrual profit deducts depreciation, the remaining book value of disposed breeding stock, interest and tax and excludes terminal asset recovery. It differs from cash flow because depreciation is non-cash and principal repayment is not an accounting expense.",
  "simulation.evidence.metric.minimum_cash_balance.title": "Liquidity low point",
  "simulation.evidence.metric.minimum_cash_balance.basis": "Identify the lowest operating cash reserve and its month. A negative reserve requires additional working capital beyond the funded reserve; a non-negative reserve remains covered throughout the projection.",
  "simulation.evidence.metric.operating_margin.title": "Operating margin",
  "simulation.evidence.metric.operating_margin.basis": "EBITDA as a fraction of operating revenue measures farm operations before depreciation, financing and tax. It is undefined when operating revenue is zero.",
  "simulation.evidence.metric.payback_month.title": "Payback period",
  "simulation.evidence.metric.payback_month.basis": "This is the first month cumulative undiscounted cash flow covers opening equity. Distinguish steady operating recovery from a single final injection or closing asset liquidation.",
  "simulation.evidence.metric.break_even_meat_price_per_kg.title": "Break-even meat price",
  "simulation.evidence.metric.break_even_meat_price_per_kg.basis": "Search for the live-weight meat price at which NPV becomes zero. Compare it with the assumed market price to find the safety margin. A missing search result is distinct from a skipped search.",
  "simulation.evidence.npvPositive": "NPV is positive: owner value exceeds the required return.",
  "simulation.evidence.npvNegative": "NPV is negative: this plan loses owner value at the declared discount rate.",
  "simulation.evidence.npvZero": "NPV is zero: the plan exactly meets the required return with no safety margin.",
  "simulation.evidence.undefinedMetric": "This metric has no defined or proven result for the reported cash flows; do not treat it as a positive result.",
  "simulation.evidence.noRepaymentYears": "No operating principal-repayment year falls within the projection, so DSCR is unavailable.",
  "simulation.evidence.loanBalloon": "The loan outlasts the projection. Its remaining balance becomes one large final-month repayment; arrange cash for that payment.",
  "simulation.evidence.noPayback": "Opening equity is not fully recovered within the projection.",
  "simulation.evidence.terminalPayback": "Recovery occurs only through the final-month injection or liquidation; it is not steady operating payback.",
  "simulation.evidence.operatingPayback": "The cumulative cash-flow series reaches full equity recovery in the stated month.",
  "simulation.evidence.breakEvenNotComputed": "The break-even search was not run. Enable it and run again to calculate the threshold.",
  "simulation.evidence.breakEvenCeiling": "Even the search ceiling did not reach zero NPV; review costs, herd size and financing rather than assuming a higher price is sufficient.",
  "simulation.evidence.noTerminalRecovery": "Closing asset recovery is disabled in this run.",
  "simulation.evidence.source.animals": "Animal register",
  "simulation.evidence.source.weight_records": "Weight records",
  "simulation.evidence.source.breeding_records": "Breeding records",
  "simulation.evidence.source.kidding_records": "Birth records",
  "simulation.evidence.source.kid_entries": "Offspring entries",
  "simulation.evidence.source.transactions": "Financial ledger",
  "simulation.evidence.source.feed_inventory": "Feed inventory",
  "simulation.evidence.source.unknown": "Recorded source",
  "simulation.evidence.method.activeCohort": "Exact active-animal cohort count on the reference date.",
  "simulation.evidence.method.growthCurve": "Median recorded weight at each age-month, fitted to a non-decreasing curve. Missing ages interpolate between observed points; the preset curve is rescaled outside them.",
  "simulation.evidence.method.adultWeight": "Median of each adult animal's latest recorded weight.",
  "simulation.evidence.method.conception": "Pregnant or aborted services divided by assessed breeding services.",
  "simulation.evidence.method.litter": "Mean total offspring recorded per birth.",
  "simulation.evidence.method.gestation": "Median interval from breeding to birth, rounded to model months.",
  "simulation.evidence.method.birthWeight": "Median recorded birth weight of live-born offspring.",
  "simulation.evidence.method.stillbirth": "Stillborn entries divided by all offspring entries, limited to the model ceiling.",
  "simulation.evidence.method.femaleRatio": "Live-born female entries divided by all live-born entries.",
  "simulation.evidence.method.preWeaningDeaths": "Observed death fraction over the full three-month pre-weaning phase. Count only offspring old enough to have completed it and deaths within that phase.",
  "simulation.evidence.method.postWeaningDeaths": "Deaths per animal-month at risk, converted to a whole three-month post-weaning death probability.",
  "simulation.evidence.method.annualDeaths": "Deaths per animal-month at risk in this class, converted to an annual rate.",
  "simulation.evidence.method.purchasePrice": "Median recorded purchase price per animal.",
  "simulation.evidence.method.salePrice": "Median sale amount per latest recorded pre-sale live weight, scaled by the fitted seasonal curve when there is one. Bakrid-month sales of the animals the Bakrid price applies to lose that premium first when festival pricing will add it again.",
  "simulation.evidence.method.seasonalPrice": "Each calendar month's median live-weight price divided by the overall median, with festival premiums removed and multipliers normalized to mean 1.0.",
  "simulation.evidence.method.cullPrice": "Median cull sale amount divided by latest pre-sale live weight. Bakrid-month culls the Bakrid price applies to lose that premium first when festival pricing will add it again.",
  "simulation.evidence.method.feedPrice": "Recorded feed purchase unit price weighted by purchased quantity.",
  "simulation.evidence.method.adultWeightFloor": "Raised adult weight to the heaviest calibrated yearling weight because the breed preset was below observed farm growth.",
  "simulation.evidence.method.adultMaleWeightFloor": "Raised the adult male weight to the heaviest calibrated yearling weight plus the young-male weight premium, so an adult male never weighs less than a young male.",
  "simulation.evidence.method.birthCurve": "Set age zero to median recorded live-born birth weight; raise later ages only where the curve would otherwise decrease.",
  "simulation.evidence.method.birthCurveAdjustment": "Age-zero weight also uses the median recorded birth weight.",
  "simulation.evidence.method.labour": "Divide total labour expense by {months} recorded ledger months, then by {units} attendant units for {females} adult females. Staffing uses about one attendant per {threshold} adult females with offspring.",
  "simulation.evidence.method.noLabour": "Recorded labour expense is {expense} for {females} adult females, but staffing implies 0 paid attendant units. The configured per-attendant wage stays unchanged; no division is attempted.",
  "simulation.evidence.method.vet": "Divide veterinary and medicine spend by {months} recorded ledger months, annualize it and divide by the active animal count.",
  "simulation.evidence.method.overhead": "Divide total other operating expense by {months} recorded ledger months.",
  "simulation.evidence.method.unknown": "This recorded calculation method has no translated basis yet. Review its calibrated values, sample and source before relying on it.",
  "simulation.evidence.group.herd": "Herd",
  "simulation.evidence.group.growth": "Growth",
  "simulation.evidence.group.reproduction": "Reproduction",
  "simulation.evidence.group.mortality": "Mortality",
  "simulation.evidence.group.sales": "Sales",
  "simulation.evidence.group.feed": "Feed",
  "simulation.evidence.group.costs": "Costs",
  "simulation.evidence.warning.noAnimals": "No active animals were found; opening herd counts were set to zero.",
  "simulation.evidence.warning.historyLimit": "{group} calibration used only the {count} most recent records.",
  "simulation.evidence.warning.herdExact": "Current herd counts remain exact.",
  "simulation.evidence.warning.historyStart": "The complete ledger history starts on {date}.",
  "simulation.evidence.warning.estimatedSaleWeight": "{count} sale-price observations used estimated exit weight from a routine weighing within {days} days before sale.",
  "simulation.evidence.warning.excludedSaleWeight": "Excluded {count} sale-price observations because no sale weight or routine weighing within {days} days was recorded.",
  "simulation.evidence.warning.ledgerMonths": "Recurring costs use the {actual} months of existing ledger history, rather than the {requested} months requested.",
  "simulation.evidence.warning.lowConfidence": "{count} calibrated inputs have low confidence. Review their evidence before lending or investing.",
  "simulation.evidence.warning.stillbirthCeiling": "The observed stillbirth rate is {rate}%, above the 50% model ceiling; the model uses 50%.",
  "simulation.evidence.warning.missingEvidence": "Insufficient farm evidence for {groups}; preset values remain.",
  "simulation.evidence.warning.unknown": "An additional evidence warning needs translated review. Check the recorded values and provenance before making a decision.",
  "simulation.help.field.meta.horizon_months": "How many months the projection runs. 120 months = 10 years, the standard appraisal window. All cost, revenue and loan figures cover exactly this span.",
  "simulation.help.field.meta.start_year_month": "The calendar month simulation month 1 falls in (format YYYY-MM). The January-indexed seasonal price curves and the Bakrid festival months are placed on real calendar months from this anchor. Moving it works the Bakrid calendar out again for the new start, and moves your own festival months so they stay on the same calendar months.",
  "simulation.help.field.herd.does": "Adult breeding {femaleAdultPlural} in the starting herd. These are the foundation animals: they are spread across ages and reproductive states per the foundation settings below, and the whole projection grows from them.",
  "simulation.help.field.herd.bucks": "Adult {maleAdultPlural} in the starting herd. Natural-service capacity comes only from sires the model carries or auto-purchases: with 0 {maleAdultPlural} and auto-purchase off, no females can be served. Keep roughly one {maleAdult} per buck-doe-ratio females.",
  "simulation.help.field.herd.female_growers": "Female young stock aged 6 months up to first-breeding age already on the ground at month 1. They graduate into the breeding pool per the retention fraction.",
  "simulation.help.field.herd.male_growers": "Male young stock aged 6 months up to the sale age already on the ground at month 1. They are sold for meat when they reach the sale age.",
  "simulation.help.field.herd.female_weaners": "Female weaners (age 3–5 months) in the starting herd. Placed mid-class; they grow on and age into the grower pool.",
  "simulation.help.field.herd.male_weaners": "Male weaners (age 3–5 months) in the starting herd. They grow on to the sale age and are sold for meat.",
  "simulation.help.field.herd.female_kids": "Female {youngPlural} (age 0–2 months) in the starting herd. Placed mid-class; they face the pre-weaning mortality rate first.",
  "simulation.help.field.herd.male_kids": "Male {youngPlural} (age 0–2 months) in the starting herd. The at-birth sale fraction applies only to newborns during the run, not to this opening count.",
  "simulation.help.field.herd.female_retention_fraction": "Share of home-grown females reaching breeding age that are KEPT as replacements; the rest are sold for meat at that age. Raise it to grow the {femaleAdult} pool, lower it to cash surplus young stock. It must cover the cull + mortality outflow or the herd shrinks.",
  "simulation.help.field.herd.max_breeding_does": "Ceiling on the breeding-{femaleAdult} pool. 0 means unlimited — the herd grows as far as retention takes it. The default 50 holds a goat unit at the NABARD 50+2 size and sells every surplus replacement.",
  "simulation.help.field.herd.doe_purchase_price": "Purchase price of one adult {femaleAdult} (₹). Prices the starting stock for the project cost and any scheduled or planner purchases of adult females.",
  "simulation.help.field.herd.buck_purchase_price": "Purchase price of one adult {maleAdult} (₹). Used when auto-purchase replaces sires or a scheduled event buys {maleAdultPlural}.",
  "simulation.help.field.herd.auto_purchase_bucks": "When on, the model automatically buys {maleAdultPlural} whenever the natural-service sire ratio falls short. When off, breeding is sire-limited; 0 {maleAdultPlural} means zero service capacity until a sire is added by a scheduled event.",
  "simulation.help.field.herd.foundation_doe_age_min_months": "Youngest age (months) of the foundation {femaleAdultPlural} bought at month 1 — with the max below, the opening animals are spread uniformly across this window. Buying young proven animals avoids an immediate max-age cull wave. Must be ≤ the max.",
  "simulation.help.field.herd.foundation_doe_age_max_months": "Oldest age (months) of the foundation {femaleAdultPlural}. Animals near the max {femaleAdult} age face age culling soon — a window close to the max age sends a rolling cull wave through the first years.",
  "simulation.help.field.herd.purchased_doe_settling_months": "Months a bought-in adult {femaleAdult} spends settling (transport stress, new ration) before her first service. She is fed, insured and mortal during settling but cannot conceive. 0 = same-month breeding.",
  "simulation.help.field.herd.foundation_flock_state": "Reproductive spread of the foundation {femaleAdultPlural} at month 1. \"Mixed\" spreads them uniformly across the cycle — a realistic purchased flock with some pregnant, some lactating, some open, so income starts in year 1. \"Open\" starts every animal empty and ready to breed in month 1 (cleaner projection start).",
  "simulation.help.field.reproduction.conception_rate": "Share of services that conceive, per service. ~0.85 for naturally served goats; AI services run lower under field conditions. Every failed service pushes the next conception attempt a month later.",
  "simulation.help.field.reproduction.gestation_months": "Months from conception to {parturition} (~5 for goats). Whole months only.",
  "simulation.help.field.reproduction.lactation_months": "Months the {femaleAdult} stays in the nursing pool after each {parturition} before her rebreed wait begins — the weaning-plus-rebreed interval, not a saleable-milk length. Default 2 matches the day-60 wean; 90-day weaning derives 3.",
  "simulation.help.field.reproduction.weaning_days": "When kids are weaned off the dam. 60 days is the operational standard (the ~8-month kidding interval); 90 is the conservative research standard — better kid thrift, but it stretches the cycle by a month.",
  "simulation.help.field.reproduction.months_open_before_breeding": "Months after {parturition} before the female is served again (voluntary waiting period). ~1 for goats.",
  "simulation.help.field.reproduction.litter_size": "{youngPlural} born per {parturition} (average — 1.6 means twins roughly half the time for goats). The model caps litters at the species maximum (4 for goats).",
  "simulation.help.field.reproduction.sex_ratio_female": "Share of births that are female under natural service (~0.5).",
  "simulation.help.field.reproduction.age_at_first_breeding_months": "Age at which a home-grown female is first served (and the age at which surplus females are sold). ~12 months/22 kg for goats (the species profile's first-service floor; the model default is 12).",
  "simulation.help.field.reproduction.stillbirth_rate": "Share of births born dead — lost before any meat value accrues.",
  "simulation.help.field.reproduction.max_services_before_cull": "A female failing this many consecutive services is culled as a repeat breeder (standard 3-service discipline). 0 disables — females are re-served indefinitely. Repeat breeders leave the breeding pool immediately.",
  "simulation.help.field.mortality.kid_pre_weaning": "Share of each {young} crop lost from birth to weaning (whole 0–2 month phase, the way literature quotes it: 5–15% stall-fed). Not an annual rate.",
  "simulation.help.field.mortality.kid_post_weaning": "Share of the {young} crop lost across the whole weaner phase (months 3–5).",
  "simulation.help.field.mortality.grower": "Annual death rate of growers (young stock from 6 months to sale/first breeding), compounded monthly.",
  "simulation.help.field.mortality.adult": "Annual death rate of adult {femaleAdultPlural} and {maleAdultPlural}, compounded monthly.",
  "simulation.help.field.culling.doe_cull_rate_annual": "Share of the breeding pool culled each year on purpose (age, teeth, udder, productivity). Applied from month 13 — the foundation stock gets one full year of grace. Together with mortality and any repeat-breeder rule it sets herd life: 20%/yr ≈ a 5-year breeding life.",
  "simulation.help.field.culling.max_doe_age_months": "Maximum {femaleAdult} age: animals reaching it are culled. Goats stay productive to roughly 72 months (6 years). Must be at least 36.",
  "simulation.help.field.culling.buck_rotation_years": "Years a {maleAdult} serves before being rotated out (replaced) to avoid inbreeding.",
  "simulation.help.field.culling.buck_doe_ratio": "Females per {maleAdult}: one {maleAdult} can serve this many {femaleAdultPlural} (published 1:20–30; the app's operational limit is 1:20). Service capacity constrains conception when the battery is short.",
  "simulation.help.field.growth.birth_weight_kg": "Live weight at birth. Must equal the first value of the weight-by-age curve (the editor keeps them in sync). ~2.5–3.5 kg for goats.",
  "simulation.help.field.growth.adult_weight_doe_kg": "Mature live weight of an adult {femaleAdult} — drives feed intake, cull revenue and stock value. ~33 kg Osmanabadi.",
  "simulation.help.field.growth.adult_weight_buck_kg": "Mature live weight of an adult {maleAdult}. ~35 kg Osmanabadi (the model default; NBAGR descriptors 33.5-36 kg).",
  "simulation.help.field.growth.weight_by_age_months": "Exactly 13 comma-separated live weights (kg) at ages 0–12 months — the growth curve every young-animal weight is read from. Must not decrease with age, and age 0 must equal the birth weight. After month 12 the curve approaches the adult weight linearly.",
  "simulation.help.field.growth.adult_weight_age_months": "Age at which the animal reaches its adult weight (curve matures). Goats ~24 months — maturing them too early overstates weights, feed and sale value.",
  "simulation.help.field.growth.growth_regime": "Which calibrated growth curve the weight-by-age table defaults to: stall_fed (managed-herd curve that finishes males into the 8–9 month sale window) or semi_intensive (grazing field curve — roughly half the early gains, so field males sell later and lighter).",
  "simulation.help.field.growth.young_male_weight_premium": "How much heavier young males run than female contemporaries, as a fraction (0.10 = 10% heavier in goats), up to 12 months. After that a male grows in a straight line to the adult {maleAdult} weight and never passes it. The adult {maleAdult} weight is set on its own and must be at least the highest yearling weight plus this premium.",
  "simulation.help.field.growth.sale_age_months": "Age at which surplus young stock is sold for meat at its live-weight price. 8–9 months for stall-fed goats (24–28 kg). Must be ≥ 6 so animals pass through the grower stage.",
  "simulation.help.field.sales.meat_price_per_kg": "Annual-mean farm-gate price per kg LIVE weight for young stock sold for meat (₹/kg). Seasonal multipliers and festival uplift move months around this mean; cull animals have their own prices below. This is the single price the break-even metric searches.",
  "simulation.help.field.sales.cull_doe_price_per_kg": "Price per kg live weight for culled {femaleAdultPlural} (₹/kg) — spent animals price below young stock. Cull revenue is a material income line.",
  "simulation.help.field.sales.cull_buck_price_per_kg": "Price per kg live weight for culled/rotated-out {maleAdultPlural} (₹/kg).",
  "simulation.help.field.sales.monthly_meat_price_multipliers": "Twelve January-indexed multipliers (Jan first) scaling the mean meat price by calendar month. Auto-normalized to average exactly 1.0 so the base price stays the annual mean.",
  "simulation.help.field.sales.annual_livestock_price_growth_rate": "Nominal annual growth of meat and cull prices (0.04 = 4%/yr). Enter as a fraction; negative values model a declining market.",
  "simulation.help.field.sales.eid_month": "Legacy way to schedule the Bakrid price uplift: the calendar MONTH (1–12) it applies in every year. Prefer the explicit festival months list below; 0 disables this field.",
  "simulation.help.field.sales.eid_price_uplift": "Bakrid (Eid al-Adha) sacrificial-demand premium on the live price in festival months (0.35 = +35%, the documented 30–60% range's conservative mid). Only the animals Qurbani buyers take get it: at least the festival minimum age below and, by default, males (cull bucks included). Everything else sold in a festival month gets the ordinary price.",
  "simulation.help.field.sales.festival_min_age_months": "The youngest animal the Bakrid premium is paid for. Most Telangana buyers follow the rule that a Qurbani goat must have completed one year (they check for two permanent teeth), so the default is 12 months: younger animals sold in a festival month get the ordinary price, and the festival hold keeps only males who reach this age by the festival. 0 pays the premium at every age (the old behaviour); lower it only if your buyers really pay a festival premium for younger males.",
  "simulation.help.field.sales.festival_uplift_scope": "Who the Bakrid premium is paid for. Males (the default): young males of at least the festival minimum age, and cull bucks, the Qurbani trade. All animals: surplus females and cull does of that age as well.",
  "simulation.help.field.sales.festival_sale_months": "1-based SIMULATION months in which the festival premium applies — the accurate way to model a lunar festival over a multi-year plan. By default they follow the embedded Bakrid calendar, worked out again for the start month and horizon every time you run or save, so changing either never leaves the premium on the wrong months. Customize to type your own months; they move with the start month to stay on the same calendar months. An empty list disables festival pricing; months beyond the horizon are left out of the run, not rejected.",
  "simulation.help.field.sales.festival_hold_months": "Males who finish up to this many months BEFORE a festival month are held (still growing, eating and at risk) and sold in the festival month at the festival price — Telangana herds finish males into Bakrid — but only if they will be at least the festival minimum age by then: a male too young for Qurbani sells the month he finishes. 5 (the default) carries a 9-month finisher to 12–14 months. 0 = sell every male the month he finishes.",
  "simulation.help.field.sales.selling_cost_fraction": "Direct selling cost as a fraction of livestock revenue (mandi commission etc., 0.05 = 5%). Reported as a cost line, never netted out of the price you enter.",
  "simulation.help.field.sales.transport_cost_per_head": "Transport/handling per head sold (₹). Added to selling cost per animal sold.",
  "simulation.help.field.sales.milk_sale_litres_per_doe_day": "Saleable surplus milk per lactating {femaleAdult} per day (litres). 0 = nothing sold (the default — this is a meat projection with a small milk side-line, not a dairy model). Osmanabadi does genuinely yield 0.5–1.5 kg/day over the ~60–90 day nursing window.",
  "simulation.help.field.sales.milk_price_per_litre": "₹/litre for the surplus-milk line (~₹30 farm-gate for goat milk sold locally in Telangana). Only applies when the litres-per-doe-day above is above zero.",
  "simulation.help.field.sales.manure_income_per_adult_per_year": "Yearly income per adult animal from manure/dung (₹ — slurry, biogas savings, or sale). A small but real income line; counted separately from meat.",
  "simulation.help.field.feed.dmi_kid_creep": "Dry-matter intake of a suckling {young} as a share of its body weight (creep feed). Fraction of body weight per day, not kg.",
  "simulation.help.field.feed.dmi_weaner": "Dry-matter intake of a weaner (3–5 months) as a share of body weight per day.",
  "simulation.help.field.feed.dmi_grower": "Dry-matter intake of a grower (6 months to sale/first breeding) as a share of body weight per day.",
  "simulation.help.field.feed.dmi_doe_maintenance": "Dry-matter intake of a dry/non-milking adult {femaleAdult} at maintenance, as a share of body weight per day.",
  "simulation.help.field.feed.dmi_doe_pregnant": "Dry-matter intake of a pregnant {femaleAdult} as a share of body weight per day (above maintenance).",
  "simulation.help.field.feed.dmi_doe_lactating": "Dry-matter intake of a nursing {femaleAdult} as a share of body weight per day — the biggest feed line while {youngPlural} are on her.",
  "simulation.help.field.feed.dmi_buck": "Dry-matter intake of an adult {maleAdult} as a share of body weight per day.",
  "simulation.help.field.feed.concentrate_share_kid_creep": "Concentrate's share of the suckling {young}'s dry matter (creep feed is mostly concentrate). The rest splits green:dry fodder 2:1.",
  "simulation.help.field.feed.concentrate_share_weaner": "Concentrate share of a weaner's dry matter.",
  "simulation.help.field.feed.concentrate_share_grower": "Concentrate share of a grower's dry matter.",
  "simulation.help.field.feed.concentrate_share_doe_maintenance": "Concentrate share of a maintenance (dry) {femaleAdult}'s dry matter — near zero in a straw-based dry period.",
  "simulation.help.field.feed.concentrate_share_doe_pregnant": "Concentrate share of a pregnant {femaleAdult}'s dry matter (steamed-up before kidding).",
  "simulation.help.field.feed.concentrate_share_doe_lactating": "Concentrate share of a nursing {femaleAdult}'s dry matter — the ration's cost driver.",
  "simulation.help.field.feed.concentrate_share_buck": "Concentrate share of an adult {maleAdult}'s dry matter.",
  "simulation.help.field.feed.green_dm_pct": "Dry-matter content of green fodder as a fraction of the as-fed weight (fresh maize/napier ≈ 0.20–0.25) — converts kg DM into as-fed kg you actually cut and carry.",
  "simulation.help.field.feed.dry_dm_pct": "Dry-matter content of dry fodder (paddy straw ≈ 0.88) as a fraction of as-fed weight.",
  "simulation.help.field.feed.concentrate_dm_pct": "Dry-matter content of concentrate as a fraction of as-fed weight (≈0.90).",
  "simulation.help.field.feed.green_price_per_kg": "HOME-GROWN production cost per kg as-fed green fodder (₹) — what growing it costs you. Keep separate from the purchase price below: land you own is not free, but it is cheaper than the market.",
  "simulation.help.field.feed.purchased_green_price_per_kg": "Market price per kg as-fed green fodder (₹) paid when your cultivated supply falls short.",
  "simulation.help.field.feed.dry_price_per_kg": "Price per kg as-fed dry fodder (₹) — paddy straw runs ₹4–6/kg.",
  "simulation.help.field.feed.concentrate_price_per_kg": "Price per kg as-fed concentrate (₹) — commercial goat feed ₹22–28.",
  "simulation.help.field.feed.annual_feed_price_growth_rate": "Nominal annual growth of ALL feed prices (0.06 = 6%/yr — the maize/ethanol structural driver). Feed is the largest cost line; this rate moves NPV more than most revenue levers.",
  "simulation.help.field.feed.monthly_green_price_multipliers": "Twelve January-indexed multipliers for green-fodder prices by calendar month (lean-season spikes).",
  "simulation.help.field.feed.monthly_dry_price_multipliers": "Twelve January-indexed multipliers for dry-fodder prices by calendar month.",
  "simulation.help.field.feed.monthly_concentrate_price_multipliers": "Twelve January-indexed multipliers for concentrate prices by calendar month.",
  "simulation.help.field.feed.water_litres_kid_per_day": "Planning water demand for a suckling {young} (litres/head/day). The engine reports monthly litres and the herd's peak daily demand from these per-class rates.",
  "simulation.help.field.feed.water_litres_weaner_per_day": "Planning water demand for a weaner (3–5 months), litres/head/day.",
  "simulation.help.field.feed.water_litres_grower_per_day": "Planning water demand for a grower (6 months to sale/first breeding), litres/head/day.",
  "simulation.help.field.feed.water_litres_doe_per_day": "Planning water demand for a dry adult {femaleAdult} (litres/head/day; Deccan guidance runs 5–10 L).",
  "simulation.help.field.feed.water_litres_lactating_doe_per_day": "Planning water demand for a nursing {femaleAdult} (litres/head/day) — the single hardest summer line: a nursing {femaleAdult} in the Telangana summer genuinely drinks 10–15 L/day.",
  "simulation.help.field.feed.water_litres_buck_per_day": "Planning water demand for an adult {maleAdult} (litres/head/day).",
  "simulation.help.field.feed.grazing_dm_fraction": "Share of dry matter obtained free from grazing (0 = stall-fed; ~0.3 = semi-intensive). Grazed DM costs nothing but field exposure raises mortality in the semi-intensive system preset.",
  "simulation.help.field.feed.cultivated_fodder_acres": "Acres of your own fodder plot. Supply = acres × yield below, spread over the year by the monthly yield curve; shortfalls are bought at the purchase price.",
  "simulation.help.field.feed.fodder_yield_t_dm_per_acre_year": "Tonnes of fodder DRY MATTER per acre per year (single-cut maize ≈ 5; multi-cut napier/BMR sorghum 8–16). Sets how much land the herd's green DM actually needs.",
  "simulation.help.field.feed.monthly_fodder_yield_multipliers": "Twelve January-indexed multipliers for fodder growth by calendar month (rainy flush, summer trough). Normalized so the annual yield stays exactly what you stated.",
  "simulation.help.field.feed.initial_fodder_stock_kg_dm": "Green-fodder dry matter already in storage at month 1 (kg DM). Cannot exceed the storage capacity below.",
  "simulation.help.field.feed.fodder_storage_capacity_kg_dm": "Maximum fodder dry matter storage (kg DM) — silage/hay capacity. Production above it is wasted.",
  "simulation.help.field.feed.fodder_storage_loss_fraction_monthly": "Share of STORED fodder dry matter lost per month (spoilage; silage ≈ 2%).",
  "simulation.help.field.costs.vet_per_animal_per_year": "Veterinary cost per animal per year (₹) — retainer, vaccines, dewormers. 2025-26 private-practice rates run ₹400–600/head.",
  "simulation.help.field.costs.labour_per_month": "Monthly wage per worker (₹). The number of workers scales with herd size per the threshold below.",
  "simulation.help.field.costs.labour_per_head_threshold": "Does per worker: attendants scale with the adult breeding-doe pool. ~60 for a stall-fed goat unit (the model default; TNAU/NABARD norm is one worker per ~50 does with progeny). Very large values mean labour never scales with the herd.",
  "simulation.help.field.costs.insurance_pct_stock_value_annual": "Annual livestock insurance premium as a fraction of herd value (0.04 = 4%/yr). Charged on the current stock value every month.",
  "simulation.help.field.costs.misc_overhead_per_month": "Fixed monthly overhead beyond feed/labour/vet/insurance (₹) — electricity, repairs, office.",
  "simulation.help.field.costs.operating_cost_growth_rate_annual": "Annual escalation of labour, vet and overheads (0.05 = 5%/yr, recent Indian CPI). Feed and prices have their own growth rates.",
  "simulation.help.field.costs.shed_cost_per_animal_place": "Construction cost per animal PLACE in the shed (₹) — raised-floor goat housing ₹5,500–7,000.",
  "simulation.help.field.costs.equipment_cost_per_animal": "Equipment cost per animal place (₹) — feeders, waterers and other pen equipment.",
  "simulation.help.field.costs.capacity_basis": "\"Projected peak\" funds housing/equipment for the largest headcount the projection reaches plus a reserve (recommended). \"Planned capacity\" funds your stated number. \"Opening herd\" funds only month-1 stock (legacy comparisons).",
  "simulation.help.field.costs.planned_capacity_head": "Your own capacity number (head), used only when the capacity basis is \"Planned capacity\". Must be > 0 then.",
  "simulation.help.field.costs.capacity_buffer_fraction": "Reserve places added on top of the capacity basis (0.10 = 10% spare housing).",
  "simulation.help.field.costs.shed_useful_life_years": "Depreciable life of the shed (years) — straight-line depreciation and residual value come from it.",
  "simulation.help.field.costs.equipment_useful_life_years": "Depreciable life of equipment (years).",
  "simulation.help.field.costs.shed_residual_fraction": "Share of shed cost recoverable at the end (salvage; 0.10 = 10%).",
  "simulation.help.field.costs.equipment_residual_fraction": "Share of equipment cost recoverable at the end.",
  "simulation.help.field.finance.initial_stock_cost": "Explicit cost of the starting herd (₹). 0 = auto-computed from the starting head counts × purchase prices.",
  "simulation.help.field.finance.loan_fraction_of_project_cost": "Share of project cost borrowed from the bank (0.85 = 85%). Loan plus an ordinary up-front subsidy cannot exceed 100%. Future NLM receipts do not fund opening investment.",
  "simulation.help.field.finance.interest_rate_annual": "Annual loan interest rate (0.09 = 9%, agri term lending).",
  "simulation.help.field.finance.loan_term_months": "Loan repayment period in months. If the term outlives the projection, the outstanding balance is charged as a balloon in the final month.",
  "simulation.help.field.finance.moratorium_months": "Interest-only months at the start of the loan (NABARD schemes ≈ 12) — breathing room while the herd starts producing. Must be shorter than the term.",
  "simulation.help.field.finance.subsidy_fraction": "Ordinary up-front capital subsidy as a share of project cost (0.02 = 2%); reduces opening equity. This up-front treatment does not apply to staged NLM receipts.",
  "simulation.help.field.finance.discount_rate_annual": "The return you require on your money (0.12 = 12%) — the rate NPV discounts future cash flows at. NPV > 0 means the project beats this rate.",
  "simulation.help.field.finance.nlm_subsidy": "National Livestock Mission Jan 2025 policy: exact breeding units from 100 females + 5 males to 500 + 25 have subsidy ceilings from ₹10 lakh to ₹50 lakh, up to 50% of an explicitly declared eligible capital budget. Working capital, personal vehicles and land purchase/rent/lease are excluded. This is a conditional estimate, not applicant approval. Only declared approved half installments are booked on their supported receipt months; bank and own funds cover opening investment until those receipts arrive.",
  "simulation.help.field.finance.working_capital_months": "Months of year-1 running costs held inside the project cost as the opening cash buffer. A breeding-start unit sells nothing for ~a year — 12 months is the honest default.",
  "simulation.help.field.finance.income_tax_rate": "Tax rate on profits (0.0 = tax-free agricultural income default). Applied after interest, depreciation and disposed breeding stock book value, with optional loss carry-forward.",
  "simulation.help.field.finance.tax_loss_carryforward": "When on, early-year losses offset later profits before tax is charged (the way real farm accounts work).",
  "simulation.help.field.finance.include_terminal_value": "Count the closing herd, sheds, equipment and working capital as a final recovery in the last month — a continuing business still owns these. Off = nothing recovered at the horizon.",
  "simulation.help.field.finance.terminal_livestock_realization_fraction": "Share of closing herd VALUE actually realizable if sold at the horizon (0.90 = 90% — a rushed sale discounts).",
  "simulation.help.field.finance.terminal_asset_realization_fraction": "Share of closing shed/equipment cost recoverable at the horizon (use the residuals; 1.0 = full).",
  "simulation.help.field.finance.terminal_working_capital_recovery_fraction": "Share of the working-capital reserve recovered at the end (1.0 = it is still cash).",
  "simulation.help.field.finance.reinvestment_rate_annual": "Rate positive cash flows are assumed to earn when computing MIRR (0.08 = 8%) — the conservative reinvestment assumption that keeps MIRR single-valued.",
  "simulation.help.field.risk.monte_carlo_runs": "Number of randomized re-runs behind the Monte Carlo distributions (P5–P95, P(NPV<0)...). More runs = smoother percentiles and longer compute; 200–500 is plenty for planning.",
  "simulation.help.field.risk.seed": "Random seed — the same seed reproduces the same risk paths exactly, so comparisons between runs are apples-to-apples. Change it to sample a different set of futures.",
  "simulation.help.field.risk.correlation_strength": "How strongly the risk factors move together (0 = independent, 0.95 = near-locked). Real farms see bad years cluster — disease WITH feed scarcity WITH price crashes; higher correlation fattens the tail risks.",
  "simulation.help.field.risk.disease_outbreak_probability_annual": "Chance of a disease outbreak (FMD, PPR, LSD) in any year (0.10 = once a decade-ish). During an outbreak the multipliers below apply for its duration.",
  "simulation.help.field.risk.disease_outbreak_duration_months": "How long an outbreak lasts when it happens (months).",
  "simulation.help.field.risk.disease_adult_mortality_multiplier": "How many times higher adult mortality runs during an outbreak (2.0 = double).",
  "simulation.help.field.risk.disease_kid_mortality_multiplier": "How many times higher {young}/weaner mortality runs during an outbreak (2.5 = two-and-a-half times).",
  "simulation.help.field.risk.disease_conception_multiplier": "Conception-rate multiplier during an outbreak (0.70 = 30% fewer conceptions per service).",
  "simulation.help.field.risk.drought_probability_annual": "Chance of a drought/failed monsoon in any year. Triggers the fodder-yield crash and feed-price spike below for its duration.",
  "simulation.help.field.risk.drought_duration_months": "How long a drought's effects last (months).",
  "simulation.help.field.risk.drought_fodder_yield_multiplier": "Fodder-yield multiplier during a drought (0.50 = half your usual fodder harvest).",
  "simulation.help.field.risk.drought_feed_price_multiplier": "Feed-price multiplier during a drought (1.30 = +30% — scarcity pricing).",
  "simulation.help.field.risk.market_crash_probability_annual": "Chance of a livestock-price crash in any year; during one, meat/cull prices take the multiplier below.",
  "simulation.help.field.risk.market_crash_duration_months": "How long a market crash lasts (months).",
  "simulation.help.field.risk.market_crash_price_multiplier": "Livestock-price multiplier during a crash (0.75 = animals sell at 25% off).",
  "simulation.help.field.optimization.objective": "\"balanced\" ranks plans on a blend of NPV, cash and DSCR; \"npv\" maximizes NPV regardless of liquidity; \"liquidity\" prefers plans whose worst cash year is safest.",
  "simulation.help.field.optimization.max_candidates": "How many candidate plans the search evaluates (each is a full simulation — more candidates, more compute).",
  "simulation.help.field.optimization.minimum_dscr": "The debt-service coverage a plan must clear in every repaying year to count as feasible (banks usually want ≥1.2).",
  "simulation.help.field.optimization.maximum_project_cost": "Reject plans whose total project cost exceeds this (₹). Blank = no ceiling.",
  "simulation.help.field.optimization.maximum_funding_gap": "Reject plans needing more than this additional working capital (₹). Blank = no ceiling.",
  "simulation.help.field.optimization.doe_scale_low": "Smallest multiplier applied to the starting {femaleAdult} count when searching plans (0.75 = a quarter smaller).",
  "simulation.help.field.optimization.doe_scale_high": "Largest multiplier applied to the starting {femaleAdult} count (1.25 = a quarter larger).",
  "simulation.help.field.optimization.doe_scale_steps": "How many herd sizes to try between the low and high multipliers (3 = small/mid/large).",
  "simulation.help.field.optimization.sale_age_radius_months": "How many months either side of your sale age the search also tries (2 = tries sale-age −2, −1, …, +2).",
  "simulation.help.field.optimization.retention_step": "Granularity of the female-retention values the search tries (0.25 = tries retention in steps of a quarter).",
  "simulation.help.field.optimization.loan_fraction_step": "Granularity of the loan-share values the search tries (0.15 = tries 60%, 75%, 85%... within limits).",
  "simulation.help.section.meta": "How long the projection runs and the calendar month it starts from. Seasonal prices (festivals, lean seasons) are placed on real months from these two values.",
  "simulation.help.section.herd": "The animals on the ground on day 1, their purchase prices, and the replacement policy: how many home-grown females are kept as breeding stock and whether the breeding pool has a ceiling. A bought-in adult {femaleAdult} first spends a settling period acclimatising before her first service.",
  "simulation.help.section.reproduction": "Breeding biology at monthly resolution: conception per service, gestation length, {parturition} interval, and the repeat-breeder cull rule.",
  "simulation.help.section.mortality": "Death rates by class. Kid and weaner rates are whole-phase rates (the share of a crop lost across the whole 3-month class); grower and adult rates are annual.",
  "simulation.help.section.culling": "Why animals leave the breeding pool on purpose: the annual cull rate, the maximum {femaleAdult} age, sire rotation, and how many {femaleAdultPlural} one {maleAdult} serves.",
  "simulation.help.section.growth": "The live-weight curve from birth to adult and the age at which surplus young stock is sold for meat. Sale weight — and therefore sale revenue — comes straight off this curve.",
  "simulation.help.section.sales": "Market prices and selling terms: meat price per kg live weight, cull prices, festival timing and uplift, seasonality curves, and what happens to male {youngPlural}.",
  "simulation.help.section.feed": "Ration physics and prices: dry-matter intake per class as a share of body weight, concentrate/green/dry splits, fodder you grow versus buy, and how the feed budget escalates over the years.",
  "simulation.help.section.costs": "Recurring running costs (vet, labour, insurance, overheads) and the capital cost of sheds and equipment per animal place, including how capacity is sized.",
  "simulation.help.section.finance": "How the project is funded and judged: loan share, interest, term and moratorium, subsidy, the discount rate for NPV, working capital, tax, and what closing assets are worth at the end.",
  "simulation.help.section.risk": "Monte Carlo controls: how many risk runs, the random seed, the triangular spread each uncertain parameter is drawn from, and the probability/severity of disease, drought and market crashes.",
  "simulation.help.section.optimization": "The bounded search that varies herd size, sale age, retention and loan share to find the best feasible plan under your DSCR, cost and funding-gap constraints.",
  "simulation.help.risk.enabled": "Turn this uncertainty on/off in the Monte Carlo draws. Off = the parameter stays fixed at its base value in every risk run.",
  "simulation.help.risk.low": "The lowest multiplier drawn — 0.8 means the parameter can fall to 80% of its base value in a bad draw. Must bracket 1.0.",
  "simulation.help.risk.high": "The highest multiplier drawn — 1.2 means the parameter can rise to 120% of its base value. Must bracket 1.0.",
  "simulation.help.risk.label.meat_price": "Meat price",
  "simulation.help.risk.label.feed_price": "Feed price",
  "simulation.help.risk.label.adult_mortality": "Adult {femaleAdult} mortality",
  "simulation.help.risk.label.kid_mortality": "Kid mortality",
  "simulation.help.risk.label.litter_size": "Litter size ({youngPlural} per birth)",
  "simulation.help.risk.label.conception_rate": "Conception rate",
  "simulation.help.risk.label.fodder_yield": "Fodder yield",
  "simulation.help.risk.label.operating_cost": "Operating cost",
  "simulation.help.risk.variable": "Monte Carlo uncertainty on the {variable}: each risk run draws a random multiplier between the low and high values below (centred on the current base value), so the NPV distribution reflects how this parameter’s luck moves the whole farm. Toggle it off to hold the parameter fixed.",
  "simulation.help.noun.parturition": "kidding",
  "team.transfer.action": "Transfer ownership",
  "team.transfer.title": "Transfer farm ownership",
  "team.transfer.description": "Ownership moves to an active team member who uses a web password and has completed their first password change. Tablet PIN memberships cannot be selected. The server verifies their current eligibility. The new owner's sessions are revoked and they must sign in again. You lose owner authority and may lose access to this farm; operational records remain with the farm.",
  "team.transfer.noRecipients": "No confirmed password-enabled active recipients. Activate a suitable team member and have them complete password rotation first.",
  "team.transfer.recipient": "New farm owner",
  "team.transfer.recipientPlaceholder": "Choose a new farm owner",
  "team.transfer.password": "Your current password",
  "team.transfer.codeLabel": "Your authenticator code",
  "team.transfer.confirm": "I understand that the selected member will become the owner and that I will lose owner authority.",
  "team.transfer.transferring": "Transferring ownership…",
  "team.transfer.success": "Farm ownership transferred. Choose an accessible farm.",
  "team.pin.show": "Show PIN",
  "team.pin.hide": "Hide PIN",
  "simulation.narrative.title.overview": "Overview",
  "simulation.narrative.title.herd_trajectory": "Herd trajectory",
  "simulation.narrative.title.revenue_mix": "Where the money comes from",
  "simulation.narrative.title.cost_mix": "Where the money goes",
  "simulation.narrative.title.viability_verdict": "Bottom line",
  "simulation.narrative.title.risks": "Risks",
  "simulation.narrative.title.optimization": "Decision optimization",
  "simulation.narrative.title.unknown": "Report section",
  "simulation.narrative.unknown": "A complete translation is unavailable for this paragraph. Review its original English text before deciding.",
  "simulation.narrative.overview": "This projection runs {months} months ({years} years) from {start}. You start with {does} does and {bucks} bucks{young}; {head} head are present in month 1.{events}",
  "simulation.narrative.young": " plus {kids} kids, {weaners} weaners and {growers} growers",
  "simulation.narrative.events": " {count} herd events are scheduled: {actions}.",
  "simulation.narrative.buy": "buy {head} head",
  "simulation.narrative.sell": "sell {head} head",
  "simulation.narrative.funding": "Total project cost is {cost}: bank borrowing {loan} and own funds {equity}.{subsidy}",
  "simulation.narrative.subsidyLater": " Approved NLM receipts of {amount} arrive later.",
  "simulation.narrative.subsidyUpfront": " An up-front subsidy of {amount} is assumed.",
  "simulation.narrative.herd": "From {start} head in month 1, the herd peaks at {peak} in {when}, ending at {end} head ({does} breeding does and {bucks} bucks).",
  "simulation.narrative.time": "month {month} (year {year})",
  "simulation.narrative.timeZero": "project start (month 0)",
  "simulation.narrative.production": "Over {years} years, {births} kids are born, {deaths} animals die, {sold} are sold for meat and {culled} as culls.",
  "simulation.narrative.litterHigh": "Expect multiples: twins occur in 35-40% of kiddings and triplets in 5-13%; the mature average is ~{mature} kids.",
  "simulation.narrative.litterMid": "Occasional twins are expected; the mature average of ~{mature} kids lies between mostly singles and routine multiples.",
  "simulation.narrative.litterLow": "Most kiddings produce a single kid; the mature average is only ~{mature}.",
  "simulation.narrative.maiden": " First-time does (parity 1) average {maiden}, mostly singles; a maiden crop of singles is normal.",
  "simulation.narrative.revenue": "Revenue over {years} years totals {amount}, largest source first: {items}.",
  "simulation.narrative.festivalNoSales": "Bakrid adds +{uplift}% to base prices in {months} for {eligible}, but none of them is sold then; festival sale timing is the largest available pricing lever.",
  "simulation.narrative.festivalSales": "Bakrid adds +{uplift}% in {months} for {eligible}; {head} such head are sold then.",
  "simulation.narrative.festivalMonth": "{month} (month {index})",
  "simulation.narrative.eligibleMales": "males at least {age} months old",
  "simulation.narrative.eligibleAnimals": "animals at least {age} months old",
  "simulation.narrative.eligibleMalesAnyAge": "males of any age",
  "simulation.narrative.eligibleAnimalsAnyAge": "animals of any age",
  "simulation.narrative.costs": "Operating costs total {amount} over {years} years, largest first: {items}.",
  "simulation.narrative.breedingCapex": "Breeding stock cost {amount} in cash, capitalized and depreciated over {months} months; it is excluded from EBITDA.",
  "simulation.narrative.familyLabour": "No hired labour is charged. At {wage}/month, equivalent labour would cost {amount}; the profit relies on unpaid family work.",
  "simulation.narrative.fodder": "Green fodder requires {acres} acres on average.",
  "simulation.narrative.fodderDeficit": "Green fodder requires {acres} acres on average. Cultivated area is insufficient in {months} months: {kg} kg as-fed is purchased at market prices; own supply is costed separately.",
  "simulation.narrative.water": "Water averages {average} litres/day and peaks at {peak}; a lactating doe needs 10-15 L/day in Deccan summer. Size supply and storage for the peak.",
  "simulation.narrative.viability": "At these assumptions the project is {verdict}. Over {years} years, revenue {revenue} minus operating costs {costs} gives EBITDA {ebitda}.",
  "simulation.narrative.verdict.VIABLE": "viable",
  "simulation.narrative.verdict.VIABLE WITH CAUTION": "viable with caution",
  "simulation.narrative.verdict.NOT VIABLE": "not viable",
  "simulation.narrative.watch": "Watch out: {problems}.",
  "simulation.narrative.problem.npvNegative": "NPV is negative",
  "simulation.narrative.problem.npvZero": "NPV is exactly zero; the discount rate is just met with no margin",
  "simulation.narrative.problem.bcr": "BCR is below 1.0",
  "simulation.narrative.problem.irrMissing": "A unique IRR is unproven ({status}); use NPV and MIRR",
  "simulation.narrative.problem.irrLow": "IRR is below the discount rate",
  "simulation.narrative.problem.dscrNonpositive": "Worst-year DSCR is non-positive; no operating surplus can pay the installment",
  "simulation.narrative.problem.dscrLow": "Worst-year DSCR is below 1.0",
  "simulation.narrative.problem.noPayback": "Equity is not recovered within the horizon",
  "simulation.narrative.problem.liquidity": "Funded working-capital reserve becomes negative; additional liquidity is needed",
  "simulation.narrative.problem.capacity": "Peak herd exceeds funded housing/equipment by {head} head",
  "simulation.narrative.status.unique": "unique",
  "simulation.narrative.status.multiple_roots": "multiple roots",
  "simulation.narrative.status.no_root": "no root",
  "simulation.narrative.status.indeterminate": "indeterminate",
  "simulation.narrative.checks": "All checks pass: NPV {npv} is positive, BCR {bcr}{irr}; equity returns at {when}.",
  "simulation.narrative.irr": ", IRR is {value}",
  "simulation.narrative.monteCarlo": "Across {runs} correlated Monte Carlo runs varying prices, feed, fodder yield, operating costs, mortality and reproduction{variation}, mean NPV is {mean}, with a 90% range {low} to {high}. Loss occurs in {loss} of runs and cash shortage in {liquidity}.{events}",
  "simulation.narrative.variation": ", with monthly adverse events and year-to-year price swings",
  "simulation.narrative.riskEvents": " Every path draws {events}; these results sit below the no-disaster headline. Compare risk runs with each other rather than the deterministic base.",
  "simulation.narrative.noRiskEvents": " No adverse-event draws are configured; this is parameter uncertainty only.",
  "simulation.narrative.event.disease": "disease events",
  "simulation.narrative.event.drought": "drought events",
  "simulation.narrative.event.market-crash": "market-crash events",
  "simulation.narrative.noDscr": "No Monte Carlo run repays principal, so DSCR breach probability is unavailable, not zero.",
  "simulation.narrative.sampling": "At {runs} runs sampling noise remains: 5th-percentile NPV {p5}, bootstrap 95% interval {low} to {high}; loss probability {loss} has standard error {error}. More runs narrow both.",
  "simulation.narrative.sensitivity": "The assumptions moving NPV most: {items}.",
  "simulation.narrative.sensitivityItem": "{parameter} ({change} moves NPV by {amount})",
  "simulation.narrative.monthsChange": "{from} → {to} months",
  "simulation.narrative.noRiskAnalysis": "Enable Monte Carlo and sensitivity to examine price, disease and breeding-year resilience.",
  "simulation.narrative.nlm": "NLM calculations are conditional, not approval. Only supplied approved installments are booked when due; arrange bridge funds. Working capital, personal vehicles and land purchase/rent/lease are excluded.",
  "simulation.narrative.nlmUnsupported": "NLM unit is outside published bands; no subsidy is estimated.",
  "simulation.narrative.irrUnproven": "Ordinary IRR uniqueness is unproven; use NPV and MIRR.",
  "simulation.narrative.festivalOverrides": "Festival dates are user overrides; source: {source}",
  "simulation.narrative.unverifiedSource": "not supplied / not independently verified",
  "simulation.narrative.festivalProjected": "Embedded future festival dates are projections requiring local confirmation; moon sighting can change a boundary month. 2039 has January and December occurrences.",
  "simulation.narrative.festivalCoverage": "Calendar covers through {year}; later months have no Bakrid uplift.",
  "simulation.narrative.festivalCustom": "Custom festival months are tied to {months}; re-check them after moving the start month.",
  "simulation.narrative.festivalNoEligible": "Bakrid pricing is on, but none of the animals it applies to ({eligible}) sells in a festival month, so the premium adds nothing to this plan.",
  "simulation.narrative.festivalShortHold": "A festival hold of {hold} month(s) holds no male: males finishing at {saleAge} months need a hold of at least {needed} months to be {minAge} months old at the festival.",
  "simulation.narrative.noFeasiblePlan": "None of {count} tested plans meets all finance, liquidity, capacity and DSCR constraints. No recommendation; revise before acting.",
  "simulation.narrative.recommended": "For {objective}, the best feasible plan starts with {does} does and {bucks} bucks, targets {target} breeding does, sells at {age} months, retains {retention} of eligible females and uses {debt} debt. NPV {npv}; minimum DSCR {dscr}.",
  "simulation.narrative.unavailable": "unavailable",
  "simulation.narrative.objective.balanced": "balanced",
  "simulation.narrative.objective.npv": "NPV",
  "simulation.narrative.objective.liquidity": "liquidity",
  "simulation.narrative.label.meat_sales": "Meat sales",
  "simulation.narrative.label.cull_sales": "Cull sales",
  "simulation.narrative.label.surplus_milk": "Surplus milk",
  "simulation.narrative.label.manure": "Manure",
  "simulation.narrative.label.feed": "Feed",
  "simulation.narrative.label.labour": "Labour",
  "simulation.narrative.label.stock_purchases": "Stock purchases",
  "simulation.narrative.label.selling": "Selling",
  "simulation.narrative.label.vet": "Veterinary",
  "simulation.narrative.label.insurance": "Insurance",
  "simulation.narrative.label.overheads": "Overheads",
  "simulation.narrative.parameter.meat_price": "Meat price",
  "simulation.narrative.parameter.milk_price": "Milk price",
  "simulation.narrative.parameter.feed_prices": "Feed prices",
  "simulation.narrative.parameter.kid_pre_weaning_mortality": "Pre-weaning kid mortality",
  "simulation.narrative.parameter.litter_size": "Litter size",
  "simulation.narrative.parameter.conception_rate": "Conception rate",
  "simulation.narrative.parameter.sale_age_months": "Sale age",
  "simulation.narrative.parameter.labour_cost": "Labour cost",
  "simulation.narrative.parameter.interest_rate": "Interest rate",
  "simulation.narrative.monthsDelta": "{value} months",
  "worker.receipts.clearAccepted": "Clear accepted receipts",
  "worker.receipts.clearAcceptedTitle": "Clear accepted receipts?",
  "worker.receipts.clearAcceptedDescription": "Remove {count} accepted receipts for your work on this farm from this tablet. Download a copy first if you need it. Pending duties and duties needing review will stay saved. The recorded work on the server will remain.",
  "worker.receipts.clearAcceptedConfirm": "Clear accepted receipts",
  "worker.receipts.clearAcceptedSuccess": "{count} accepted receipts cleared.",
  "worker.receipts.clearAcceptedFailed": "Receipts could not be cleared. Your saved duties are still on this tablet.",
  // medicine-register (register CAL-BAKRID B-D, CAL-DEWORMING, LITTER-CHECKS, Q14, Q18, CAL-ECTOPARASITE, CAL-FMD).
  "medicine.substance.fenbendazole": "Fenbendazole",
  "medicine.substance.albendazole": "Albendazole",
  "medicine.substance.triclabendazole": "Triclabendazole",
  "medicine.substance.levamisole": "Levamisole",
  "medicine.substance.tetramisole": "Tetramisole",
  "medicine.substance.ivermectin": "Ivermectin",
  "medicine.substance.moxidectin": "Moxidectin",
  "medicine.substance.doramectin": "Doramectin",
  "medicine.substance.eprinomectin": "Eprinomectin",
  "medicine.substance.abamectin": "Abamectin",
  "medicine.substance.closantel": "Closantel",
  "medicine.substance.rafoxanide": "Rafoxanide",
  "medicine.substance.oxyclozanide": "Oxyclozanide",
  "medicine.substance.niclosamide": "Niclosamide",
  "medicine.substance.toltrazuril": "Toltrazuril",
  "medicine.substance.amprolium": "Amprolium",
  "medicine.substance.cypermethrin": "Cypermethrin",
  "medicine.substance.deltamethrin": "Deltamethrin",
  "medicine.substance.flumethrin": "Flumethrin",
  "medicine.substance.amitraz": "Amitraz",
  "medicine.substance.chlorpyrifos": "Chlorpyrifos",
  "medicine.substance.coumaphos": "Coumaphos",
  "medicine.substance.diazinon": "Diazinon",
  "medicine.substance.dichlorvos": "Dichlorvos",
  "medicine.substance.malathion": "Malathion",
  "medicine.substance.phoxim": "Phoxim",
  "medicine.substance.trichlorfon": "Trichlorfon",
  "medicine.substance.fenthion": "Fenthion",
  "medicine.substance.propetamphos": "Propetamphos",
  "medicine.substance.ethion": "Ethion",
  "medicine.substance.oxytetracycline": "Oxytetracycline",
  "medicine.substance.tylosin": "Tylosin",
  "medicine.substance.enrofloxacin": "Enrofloxacin",
  "medicine.substance.ceftiofur": "Ceftiofur",
  "medicine.substance.penicillin": "Penicillin",
  "medicine.substance.meloxicam": "Meloxicam",
  "medicine.substance.flunixin": "Flunixin",
  "medicine.substance.nitrofuran": "Nitrofurans (furazolidone)",
  "medicine.substance.nitroimidazole": "Nitroimidazoles (metronidazole, tinidazole)",
  "medicine.substance.glycopeptide": "Glycopeptides (vancomycin)",
  "medicine.substance.chloramphenicol": "Chloramphenicol",
  "medicine.substance.colistin": "Colistin",
  "medicine.substance.streptomycin": "Streptomycin (penicillin-streptomycin mixes too)",
  "medicine.substance.dihydrostreptomycin": "Dihydrostreptomycin",
  "medicine.substance.sulphamethoxazole": "Sulphamethoxazole (co-trimoxazole)",
  "medicine.substance.carbadox": "Carbadox",
  // medicine-fu-01: the substances the reference added (pa-22, pa-27, India's animal-use bans).
  "medicine.substance.fenvalerate": "Fenvalerate",
  "medicine.substance.permethrin": "Permethrin",
  "medicine.substance.fipronil": "Fipronil",
  "medicine.substance.amoxicillin": "Amoxicillin",
  "medicine.substance.ampicillin": "Ampicillin",
  "medicine.substance.cloxacillin": "Cloxacillin",
  "medicine.substance.doxycycline": "Doxycycline",
  "medicine.substance.chlortetracycline": "Chlortetracycline",
  "medicine.substance.tetracycline": "Tetracycline",
  "medicine.substance.florfenicol": "Florfenicol",
  "medicine.substance.lincomycin": "Lincomycin",
  "medicine.substance.tilmicosin": "Tilmicosin",
  "medicine.substance.tulathromycin": "Tulathromycin",
  "medicine.substance.aminoglycoside": "Aminoglycosides (gentamicin, amikacin, neomycin)",
  "medicine.substance.sulphonamide": "Sulpha drugs (sulphadimidine; trimethoprim mixes)",
  "medicine.substance.quinolone": "Other fluoroquinolones (ciprofloxacin, norfloxacin)",
  "medicine.substance.cephalosporin": "Third- or fourth-generation cephalosporins (ceftriaxone, cefoperazone)",
  "medicine.substance.cefalexin": "Older cephalosporins (cefalexin, cefadroxil)",
  "medicine.substance.clavulanate": "Clavulanic acid",
  "medicine.substance.sulbactam": "Sulbactam",
  "medicine.substance.tazobactam": "Tazobactam",
  "medicine.substance.buparvaquone": "Buparvaquone",
  "medicine.substance.diminazene": "Diminazene",
  "medicine.substance.imidocarb": "Imidocarb",
  "medicine.substance.ureidopenicillin": "Ureidopenicillins (piperacillin)",
  "medicine.substance.ceftaroline": "Ceftaroline and ceftobiprole",
  "medicine.substance.carbapenem": "Carbapenems (meropenem, imipenem)",
  "medicine.substance.monobactam": "Monobactams (aztreonam)",
  "medicine.substance.lipopeptide": "Lipopeptides (daptomycin)",
  "medicine.substance.oxazolidinone": "Oxazolidinones (linezolid)",
  "medicine.substance.fidaxomicin": "Fidaxomicin",
  "medicine.substance.plazomicin": "Plazomicin",
  "medicine.substance.glycylcycline": "Glycylcyclines (tigecycline)",
  "medicine.substance.antiviral": "Human antivirals (oseltamivir, ribavirin)",
  "medicine.substance.nitazoxanide": "Nitazoxanide",
  "medicine.substance.diclofenac": "Diclofenac",
  "medicine.substance.aceclofenac": "Aceclofenac",
  "medicine.substance.ketoprofen": "Ketoprofen",
  "medicine.substance.nimesulide": "Nimesulide",
  "medicine.class.BENZIMIDAZOLE": "Benzimidazole",
  "medicine.class.IMIDAZOTHIAZOLE": "Imidazothiazole",
  "medicine.class.MACROCYCLIC_LACTONE": "Macrocyclic lactone",
  "medicine.class.SALICYLANILIDE": "Salicylanilide",
  "medicine.class.COCCIDIOSTAT": "Coccidiosis medicine",
  "medicine.class.PYRETHROID": "Pyrethroid",
  "medicine.class.ORGANOPHOSPHATE": "Organophosphate",
  "medicine.class.FORMAMIDINE": "Formamidine",
  "medicine.class.ANTIBIOTIC": "Antibiotic",
  "medicine.class.NSAID": "Pain and fever medicine",
  "medicine.class.TICK_FEVER": "Tick fever medicine",
  "medicine.class.BETA_LACTAMASE_INHIBITOR": "Beta-lactamase inhibitor",
  "medicine.class.PHENYLPYRAZOLE": "Phenylpyrazole (fipronil)",
  "medicine.class.PROHIBITED": "Banned for food animals",
  "medicine.rule.LABEL": "the label's value for goats",
  "medicine.rule.TABLE": "the goat table",
  "medicine.rule.OFF_LABEL": "1.5 times the label's longest",
  "medicine.rule.DEFAULT": "28 days: the label states none",
  "medicine.rule.UNREGISTERED": "not on the farm's list",
  "medicine.rule.UNNAMED": "no medicine named",
  "medicine.rule.PROHIBITED_GIVEN": "a banned drug already given",
  "health.medicine.title": "Medicine and sale hold",
  "health.medicine.loading": "Checking the medicine…",
  "health.medicine.failed": "The medicine check did not load. The server checks again when you save.",
  "health.medicine.failedReason": "The medicine check could not read this record: {reason}",
  "health.medicine.holdUntil": "Not for sale until {date}",
  "health.medicine.holdBasis": "{days} days from the last dose: {basis}",
  "health.medicine.noHold": "This record keeps no goat from sale.",
  "health.medicine.unregistered": "Not on the farm's list: the goats are kept from sale for at least {days} days, and the app cannot check its marks or doses. Ask the owner or the vet to add it on the Medicines page.",
  "health.medicine.unnamed": "No medicine named: the goats are kept from sale for {days} days. A treatment that gave no medicine: tick 'No medicine was given'.",
  "health.medicine.unnamedNoTick": "No medicine named: the goats are kept from sale for {days} days. Pick the medicine from the farm's list, or type its name.",
  "health.medicine.archivedMatch": "{name} is archived on the farm's list: its hold still applies.",
  "health.medicine.archivedMatchNoHold": "{name} is archived on the farm's list: its label keeps no goat from sale.",
  "health.medicine.antiCoccidialUnknown": "A coccidiosis treatment naming no coccidiosis medicine is held as toltrazuril would be ({days} days), and its dung goes to the T heap. Name the medicine to hold it only as long as it needs.",
  "health.medicine.noMedicine": "No medicine was given",
  "health.medicine.noMedicineHint": "A wound cleaned or a hoof trimmed: no hold.",
  "health.medicine.courseDays": "Days given",
  "health.medicine.courseDaysHint": "A course is recorded once, on its first day. Recorded each day on its own: enter 1.",
  "health.medicine.amproliumHint": "Amprolium is given daily for 5 days: record the course once, on its first day.",
  "health.medicine.authority": "Vet's authority",
  "health.medicine.authorityHint": "A date earlier than {date} needs the vet's name and prescription.",
  "health.medicine.doseDayTitle": "When were these doses given?",
  "health.medicine.doseDayOn": "On {date}",
  "health.medicine.doseDayToday": "Today",
  "health.medicine.doseDayHint": "The withdrawal and the marks count from the day the doses were given.",
  "health.medicine.doseDayTooLate": "Doses given more than {days} days after this date: save them as their own record, dated the day they were given.",
  "health.medicine.prohibitedTitle": "Banned for food animals: {names}",
  "health.medicine.prohibitedGiven": "It was already given",
  "health.medicine.prohibitedMisread": "If this medicine was not given, words in 'Disease target' may read as its name: write the target another way.",
  "health.medicine.prohibitedOwnRecord": "A record with medicines picked from the list cannot hold a banned drug. If one was already given, record it on its own record by typing its name.",
  "health.medicine.alternativesTitle": "Which was given? Tick both if you do not know.",
  "health.medicine.cautionsTitle": "Read each goat's mark before you dose",
  "health.medicine.everyGoat": "Every goat on this record",
  "health.medicine.caution.salicylanilideRepeat": "Had a closantel-type drug on {date}: no closantel within 21 days of it.",
  "health.medicine.caution.salicylanilideTwice": "Two closantel-type drugs in one record: give only one.",
  "health.medicine.caution.salicylanilideCourse": "A closantel-type drug for {days} days: it is given once, never again within 21 days. Give one dose, and record it on its own record with 'Days given' 1.",
  "health.medicine.caution.closantelYearlyLimit": "This would be closantel number {count} for this goat in a year (at most 3): give another drug and tell the owner.",
  "health.medicine.caution.albendazoleFemale": "No albendazole for a female 6 months or older, of unknown age, pregnant or in quarantine. Give fenbendazole in its place, always with the farm's second dewormer (closantel or levamisole); never fenbendazole alone.",
  "health.medicine.caution.levamisoleLatePregnancy": "Late in pregnancy (day {day}): no levamisole. Also none for a doe whose udder is filling.",
  "health.medicine.caution.levamisoleLateCourse": "This course's last dose falls on day {day} of her pregnancy: no levamisole from day 100. Also none for a doe whose udder is filling.",
  "health.medicine.caution.levamisoleLateBucket": "Late-pregnant or kidding doe: no levamisole.",
  "health.medicine.caution.levamisoleWithOrganophosphate": "An organophosphate and levamisole on the same day: no levamisole on that day.",
  "health.medicine.caution.organophosphate": "{drugs}: an organophosphate. The farm never uses organophosphates (levamisole is more poisonous with them).",
  "health.medicine.caution.nonPyrethroid": "{drugs}: not the farm's tick drug. For ticks the farm uses a pyrethroid (deltamethrin, cypermethrin or flumethrin) until a tick recheck shows ticks survive it; for mange, give it only on the vet's or the label's mange course.",
  "health.medicine.caution.bakridWithdrawal": "In the Bakrid lot: with this medicine he cannot be sold for Bakrid on {date} and leaves the lot. Treat him if he needs it, and tell the owner.",
  "health.medicine.caution.bakridTypedHold": "In the Bakrid lot: the 'Withdrawal until' date entered keeps him from the Bakrid sale on {date}, and he leaves the lot. Keep that date only if the label or the vet says so, and tell the owner.",
  "health.medicine.caution.doubleDose": "{drugs} twice: two of the medicines picked for this goat give it. Give it from one of them only: a double dose can harm the goat. Only a spray or ointment on a wound, beside an injection of the same drug, may be given anyway.",
  "health.medicine.caution.doubleDoseDay": "{drugs} again: this goat already had it on {date}. A second dose the same day doubles it: do not give it today.",
  // medicine-fu-01: the Bakrid wording by medicine, the farm's tick state, tick fever and a drug that kills goats.
  "health.medicine.caution.bakridAntibiotic": "In the Bakrid lot: with this antibiotic he cannot be sold for Bakrid on {date} and leaves the lot. Give the first-line antibiotic for the illness, as the vet prescribed; never a reserve antibiotic or a switch to shorten the hold. Tell the owner.",
  "health.medicine.caution.bakridDrench": "In the Bakrid lot: with this drench he cannot be sold for Bakrid on {date} and leaves the lot. Treat him if he needs it; use a drench with a shorter hold if it will do, and tell the owner.",
  "health.medicine.caution.nonPyrethroidAmitraz": "{drugs}: not the farm's tick drug. Ticks survived pyrethroids here, so the farm uses amitraz by its label.",
  "health.medicine.caution.acaricideFailed": "Ticks survived {failures} on this farm: pyrethroids no longer work here. Use amitraz from the farm's list, by its label.",
  "health.medicine.caution.acaricideFailedPyrethroid": "Ticks survived {failures} on this farm: use a pyrethroid from the farm's list instead.",
  "health.medicine.caution.acaricideFailedVet": "Ticks survived {failures} on this farm. Ask the vet which drug to use before you treat.",
  "health.medicine.caution.tickFailure": "{drug} (recheck on {date})",
  "health.medicine.caution.imidocarbSameDay": "Imidocarb and {drugs} on the same day: both block the same nerve enzyme, so together they can poison the goat. Do not give them on the same day.",
  "health.medicine.caution.tickFeverPregnancy": "Pregnant (day {day}): {drug} is not given to a pregnant doe unless the vet judges the tick fever worse than the risk. Ask the vet first.",
  "health.medicine.caution.tickFeverLateLook": "Looked late-pregnant at the arrival check: {drug} is not given to a pregnant doe unless the vet judges the tick fever worse than the risk. Ask the vet first.",
  "health.medicine.caution.goatFatal": "{drugs}: an injection of it has killed goats, and its label forbids it for goats. Do not give it. If it was already given, tell the owner today and watch the goat closely.",
  "health.medicine.choice.omit": "Gave the rest, left {drug} out",
  "health.medicine.choice.keepOnly": "Gave only {drug}",
  "health.medicine.choice.leaveOut": "Not given: leave out",
  "health.medicine.choice.ownFirst": "This is the batch's duty: leave only the marked drug out on her row. She then counts as drenched with the rest.",
  "health.medicine.choice.givenAnyway": "Given anyway",
  "health.medicine.choice.keepDate": "Keep the date",
  "health.medicine.choice.tickAll": "Given anyway, for every marked goat",
  "health.medicine.note.saleStockPair": "Male kid or sale stock: the farm's pair is fenbendazole, then levamisole (closantel holds 56 days).",
  "health.medicine.note.singleDrenchGroup": "One drug group only: give two unrelated groups, one after the other; never fenbendazole alone.",
  "health.medicine.dose.band": "{substance}: {ml} ml ({mg} mg) for the {band} kg band (weighed {weight} kg on {date})",
  "health.medicine.dose.own": "{substance}: {ml} ml ({mg} mg) by its own weight, {weight} kg (weighed {date})",
  "health.medicine.dose.mgOnly": "{substance}: {mg} mg (the product has no strength: dose by the label)",
  "health.medicine.dose.weighFirst": "{substance}: weigh before dosing (it is dosed by a weight taken on the dose day)",
  "health.medicine.dose.byLabel": "A combination product: dose by the label",
  "health.medicine.dose.fromList": "Choose it from the farm's list to see each goat's dose",
  "health.medicine.dose.noAlbendazole": "No albendazole for this female: no dose shown",
  "health.medicine.dose.doubleDose": "{substance}: no dose from this medicine, because another medicine picked for this goat already gives it. Give it only once.",
  "health.medicine.dose.givenEarlier": "{substance}: no dose, because this goat already had it on another record that day.",
  "health.medicine.dose.dilute": "Dilute levamisole so you can measure the dose (graduated syringe).",
  "health.medicine.dose.strength": "{product}: these doses are worked out for {mg} mg of {substance} in 1 ml ({percent}% w/v). Before you dose, check the bottle's label says the same strength.",
  "health.medicine.pairsTitle": "The farm's drench pair for each goat",
  "health.medicine.pair.saleStock": "Fenbendazole, then levamisole: {tags}",
  "health.medicine.pair.other": "Fenbendazole, then closantel: {tags}",
  "health.medicine.scoursNote": "Where scours or dirty tails, not pale eyelids, are the problem: levamisole or ivermectin in place of closantel.",
  "health.medicine.manure": "Toltrazuril dung: to the T heap until {date}",
  "health.medicine.testDip": "Before you dip or spray the whole pen: dip 5 to 10 of its goats the day before and watch them.",
  "health.medicine.fmd": "FMD vaccine: a meat sale until {date} may show an injection blemish on the carcass.",
  "health.medicine.rowsTitle": "Goats with a different hold",
  "health.medicine.row": "{tag}: not for sale until {date}",
  "health.medicine.rowNoHold": "{tag}: no hold",
  "health.medicine.leftOutNote": "Left out of this record: {tags}. Give what each mark names instead, on its own, and record it on that goat.",
  "health.medicine.leftOutPlainNote": "Left out of this record: {tags}. Record what each of them was given on its own record.",
  "health.medicine.leftOutList": "Left out of this record: {tags}",
  "health.medicine.putBack": "Put {tag} back",
  "health.medicine.givenEditor": "Every goat got every medicine. Change for some goats",
  "health.medicine.givenEditorLeaveOut": "Leave {drug} out for the selected goats",
  "health.medicine.givenEditorLastProduct": "Each goat keeps at least one medicine here: on a deworming record a dewormer, on the anti-coccidial drench a coccidiosis medicine. Leave a goat that got none out of the record.",
  "health.medicine.vaccineEveryGoat": "Every goat on this record gets every vaccine on it. If some goats missed one, record that vaccine on its own record without them.",
  "health.medicine.procedureTitle": "How to give and record a medicine",
  "health.medicine.cautionProcedureTitle": "A goat with a mark",
  "health.medicine.prohibitedProcedureTitle": "A banned medicine",
  "health.medicine.acaricideTitle": "Ticks, lice and mange",
  "health.medicine.manureTitle": "After a coccidiosis medicine: the T heap",
  "health.medicine.pickerLabel": "From the farm's list",
  "health.medicine.pickerHint": "Pick up to {count} medicines given in one handling.",
  "health.medicine.pickerEmpty": "No medicines on the farm's list yet.",
  "health.medicine.pickerAdd": "Add medicines",
  "health.medicine.suggest": "Choose {name}",
  "health.medicine.headerLink": "Medicines",
  // medicine-fu-01: the prescription, the reserve antibiotic's justification, the escape, the tick question, the farm's tick drug, the tick fever note and the save toasts.
  "health.medicine.prescriptionTitle": "The vet's prescription: {drugs}",
  "health.medicine.prescriptionRef": "Prescription number or date",
  "health.medicine.prescriptionVet": "Write the prescribing vet's name in 'Vet'.",
  "health.medicine.prescriptionProhibited": "A banned drug already given: enter the vet's prescription if there is one; without it the vet gets a duty to review the record.",
  "health.medicine.reserveTitle": "Reserve antibiotic: {drugs}",
  "health.medicine.justification.CULTURE": "Lab culture result",
  "health.medicine.justification.VET_REASON": "The vet's written reason",
  "health.medicine.justificationText": "The culture result or the vet's reason, as written",
  "health.medicine.cultureOnly.CATEGORY_A": "A third- or fourth-generation cephalosporin with a beta-lactamase inhibitor: only a culture result will do.",
  "health.medicine.cultureOnly.BAKRID_LOT": "A male in the Bakrid lot within 6 weeks of Bakrid: only a culture result will do.",
  "health.medicine.prescriptionMissing": "Already given without this paperwork",
  "health.medicine.prescriptionMissingHint": "The record is saved and the vet gets a duty to review it.",
  "health.medicine.tick.title": "Ticks: count before you treat",
  "health.medicine.tick.question": "Did you count the ticks before treating?",
  "health.medicine.tick.answer.COUNTED": "Counted before treating",
  "health.medicine.tick.answer.NOT_COUNTED": "Treated without counting",
  "health.medicine.tick.answer.NO_TICKS": "No ticks: lice or mange only",
  "health.medicine.tick.answer.TEST_DIP": "Test dip",
  "health.medicine.tick.rows": "The {count} goats with the most ticks, counted before treating:",
  "health.medicine.tick.goat": "Goat {n}",
  "health.medicine.tick.pickGoat": "Choose the goat",
  "health.medicine.tick.count": "Live adult ticks on goat {n}",
  "health.medicine.tick.countHint": "Each count is from 1 to {max} live adult ticks.",
  "health.medicine.tick.ineligible.LATE_PREGNANT": "Not to be marked: {tags} (late-pregnant or kidding)",
  "health.medicine.tick.ineligible.RECENTLY_TREATED": "Not to be marked: {tags} (given another tick drug shortly before)",
  "health.medicine.tick.recheck": "Recheck between {from} and {to}.",
  "health.medicine.tick.late": "Recorded too long after the treatment on {date}: the recheck window ({from} to {to}) has passed, so no tick count is asked. Count before the next treatment.",
  "health.medicine.tick.sameTreatment": "This pen's ticks are already counted for this treatment (an earlier set of the same pen): no count is asked again.",
  "health.medicine.tick.spotOnly": "Late-pregnant and kidding does are only spot-treated: no tick count is asked for this pen.",
  "health.medicine.tickDrug.PYRETHROID": "The farm's tick drug: a pyrethroid (deltamethrin, cypermethrin or flumethrin).",
  "health.medicine.tickDrug.AMITRAZ": "The farm's tick drug: amitraz, by its label (ticks survived pyrethroids here).",
  "health.medicine.tickDrug.VET": "The farm's tick drug: the one the vet names (ticks survived amitraz here).",
  "health.medicine.tickFeverNote": "Tick fever medicines are given by the blood smear or PCR result, as the vet directs. Imidocarb: wear gloves, and a pregnant worker does not handle it.",
  "health.medicine.toast.sprayMark": "Spray-mark each goat this record keeps from sale: not for sale until {date}. Mark it again if the mark fades.",
  "health.medicine.toast.sprayMarkMixed": "Spray-mark each goat this record keeps from sale, until its own 'Not for sale until' date (the latest is {date}). Mark it again if the mark fades.",
  "health.medicine.toast.tickRecheckDue": "Tick recheck: count the ticks again between {from} and {to}; the duty is on the vet's list.",
  "health.medicine.procedure.step1": "Before you dose, open the record form: from the duty's Record button, from 'Record a treatment' on a FAMACHA, external-parasite or litter check, or from Record health event. Choose the type and pick each medicine you will give from the farm's list. If it is not on the list, type its name: the app then keeps the goats from sale for at least 28 days and cannot check its marks or doses. Ask the owner or the vet to add it on the Medicines page.",
  "health.medicine.procedure.step2": "An antibiotic, a pain and fever medicine or a tick fever medicine is given only on the vet's prescription: write the vet's name in 'Vet' (with the registration number if the prescription shows it), the prescription's number or date in 'Prescription number or date', the illness in 'Disease target' and the ml given in 'Dose'. A seller's antibiotic from the arrival card: record it as a Treatment dated the purchase day, with the seller's prescription if the card shows one.",
  "health.medicine.procedure.step3": "A reserve antibiotic (the form names it) also needs a lab culture result or the vet's written reason, and only a culture result for a male in the Bakrid lot within 6 weeks of Bakrid. If any of this paperwork is missing because the medicine was already given, tick 'Already given without this paperwork': the record is saved and the vet gets a duty to review it.",
  "health.medicine.procedure.step4": "A treatment that gave no medicine (a wound cleaned, a hoof trimmed): tick 'No medicine was given'. Any other record that names no medicine keeps the goats from sale.",
  "health.medicine.procedure.step5": "A course given on several days: record it once, on its first day, with the number of days in 'Days given'. If you record each day on its own, enter 1 each time. A medicine given every 2 or 3 days (a tick fever medicine): record each dose on the day you give it.",
  "health.medicine.procedure.step6": "Review the pen, or open the goat, and read each goat's mark before you dose (see 'A goat with a mark').",
  "health.medicine.procedure.step7": "Weigh each goat that gets levamisole or closantel on the day you dose it (a bought goat in quarantine: its arrival weight). Give each goat the dose the app shows: levamisole and closantel by its own weight, never more than shown; fenbendazole and ivermectin by the 5-kg band shown; a kid under 2 months, every drug by its own weight. Dilute levamisole for kids so you can measure the dose.",
  "health.medicine.procedure.step8": "Give each by mouth by the goat's weight, one after the other, never mixed, and never starve goats before drenching.",
  "health.medicine.procedure.step9": "On a pen or batch record, mark what each goat got: leave a medicine out on the row of a goat that did not get it.",
  "health.medicine.procedure.step10": "Read 'Not for sale until'. Leave it, or enter a later date if the label or the vet says longer. An earlier date needs the vet's name and prescription in 'Vet's authority'. (The form fills 'Vet's authority' from the prescription: check it.)",
  "health.medicine.procedure.step11": "Spray-mark each goat the record keeps from sale, and keep it marked until its 'Not for sale until' date: mark it again whenever the mark fades.",
  "health.medicine.procedure.step12": "If the record's date is before today, say when the doses were given: on that date, or today. Then save.",
  "health.medicine.procedure.step13": "A male marked 'Bakrid lot': treat him if he needs it. With this medicine he cannot be sold for Bakrid and leaves the Bakrid lot, so tell the owner. A drench: where one with a shorter hold will do, use it. An antibiotic: give the first-line antibiotic for the illness, as the vet prescribed; never a reserve antibiotic, and never a switch to another antibiotic, to shorten the hold.",
  "health.medicine.cautionProcedure.step1": "Do not give the goat the drug its mark names. If the mark says two of her medicines give the same drug, give it once, from one of them.",
  "health.medicine.cautionProcedure.step2": "On a pen, round or batch record: if she got the record's other medicines, choose 'Gave the rest, left the drug out' on her row; if two of her medicines give the same drug and she got one of them, choose 'Gave only' that one; if she got none of them, choose 'Not given: leave her out' (on a quarantine batch duty never leave her out: leave only the marked drug out on her row, and she counts as drenched).",
  "health.medicine.cautionProcedure.step3": "Give what the mark says instead, on its own, and record it on that goat.",
  "health.medicine.cautionProcedure.step4": "Choose 'Given anyway' only when the vet ordered it or it was already given.",
  "health.medicine.prohibited.step1": "Do not give it.",
  "health.medicine.prohibited.step2": "Ask the vet for another medicine.",
  "health.medicine.prohibited.step3": "If it was already given, tick 'It was already given': the goat is kept from any sale for 2 years, and the vet gets a duty to review it unless you enter the vet's prescription.",
  "health.medicine.prohibited.step4": "Tell the owner the same day. If a goat given a banned painkiller dies, bury it deep or burn it: never leave it where vultures can feed.",
  "health.medicine.acaricide.step1": "Look over every goat for ticks, lice and mange (itching, crusts, hair loss).",
  "health.medicine.acaricide.step2": "Treat only the goats that have them and their pen-mates.",
  "health.medicine.acaricide.step3": "Use the farm's tick drug from the farm's list: a pyrethroid (deltamethrin, cypermethrin or flumethrin) until a tick recheck shows ticks survived one here; then amitraz by its label, with its gloves, apron and face shield; if ticks survive amitraz too, the drug the vet names. Never an organophosphate, and never an ivermectin injection for ticks (it counts as a drench).",
  "health.medicine.acaricide.step4": "Before you dip or spray a whole pen, dip 5 to 10 of its goats the day before and watch them; record them that day on the pen's record, answering the tick question 'Test dip'.",
  "health.medicine.acaricide.step5": "Ticks: on the treatment day, before you treat, pick the 5 goats with the most ticks (all of them if you treat fewer), never one dipped the day before and never a late-pregnant or kidding doe. Note their ear tags and count the live adult ticks on each: ears, neck, inside the legs, udder or scrotum, belly and under the tail. Wear gloves, and never crush a tick. Enter the counts on the pen's record before you treat.",
  "health.medicine.acaricide.step6": "Mix the drug fresh at the label's dilution and wet each goat to the skin, its ears, neck, belly, inside the legs, udder or scrotum and under the tail included.",
  "health.medicine.acaricide.step7": "Treat on a dry, mild morning between 9 and 11, never on a cold, cloudy, rainy or hot day, and never a sick, weak, exhausted or thirsty goat.",
  "health.medicine.acaricide.step8": "Never dip or fully spray a late-pregnant or kidding doe: spot-treat her instead.",
  "health.medicine.acaricide.step9": "Look over the quarantine pen last, after all the other pens, with that pen's own boots and tools, then wash your hands with soap; count its goats' ticks last too.",
  "health.medicine.acaricide.step10": "Record a pen's treatment on the pen, and a goat treated alone on its own record, as a Treatment with the product.",
  "health.medicine.acaricide.step11": "5 to 7 days after a pen's treatment, do its tick recheck duty (see 'The tick recheck').",
  "health.medicine.manure.step1": "From the treatment day until the date shown, sweep the treated kids' pen dung and bedding onto the marked T heap, not the main pit.",
  "health.medicine.manure.step2": "The owner decides which field gets the T heap.",
  "health.medicine.manure.step3": "No field gets that heap more than once in 3 years.",
  "medicines.procedure.step1": "When you buy a medicine or vaccine, open Medicines and tap Add medicine.",
  "medicines.procedure.step2": "Type its name as on the pack, choose medicine or vaccine, and choose how it is given (by mouth, injection, pour-on or spray). For a vaccine, choose the disease it protects against.",
  "medicines.procedure.step3": "Copy the composition line from the label. For a medicine, tick each active ingredient and enter its strength in mg per ml, so the app can show each goat's dose: a label's % w/v times 10 (3% w/v is 30 mg per ml). The app refuses a strength that is not the composition line's figure for the ingredient, or the name's when the composition gives none. For a bolus, tablet, capsule, powder, granules or paste, leave the strength empty: the app then shows each goat's dose in mg.",
  "medicines.procedure.step4": "Enter the label's meat withdrawal for goats in days. Enter 0 only when the label says nil for goats, and tick 'The label says nil for goats'; leave it empty when the label gives none for goats. Also enter the longest meat withdrawal the label gives for any animal.",
  "medicines.procedure.step5": "Save. The app refuses an ingredient banned for food animals and shows the sale hold it will use. If the label holds other animals longer, ask the vet whether goats need longer.",
  "medicines.procedure.step6": "A wrong entry is never edited: archive it and add it again. Records already saved keep their dates.",
  "animalDetail.statusDialog.saleHolds.step1": "Open 'Change status' and choose Sold (or Culled) and the date.",
  "animalDetail.statusDialog.saleHolds.step2": "Read the dialog. 'Medicine withdrawal: not for sale until [date]' means the sale is refused until then.",
  "animalDetail.statusDialog.saleHolds.step3": "'FMD vaccine on [date]: the carcass may show an injection blemish until [date]' means: tell the buyer, or sell after that date. The sale goes ahead.",
  "animalDetail.statusDialog.saleHolds.step4": "Sell. The sale's notes start with the FMD caution.",
  "medicines.title": "Medicines",
  "medicines.description": "The farm's medicines and vaccines, from their labels. A record that names one takes its meat withdrawal from it.",
  "medicines.add": "Add medicine",
  "medicines.showArchived": "Show archived",
  "medicines.archivedBadge": "Archived",
  "medicines.archive": "Archive",
  "medicines.archived": "Medicine archived",
  "medicines.saved": "Medicine added",
  "medicines.empty": "No medicines on the farm's list yet",
  "medicines.emptyHint": "Add each medicine or vaccine you buy, from its label.",
  "medicines.readOnly": "You can see the list. Adding medicines needs health access.",
  "medicines.column.name": "Name",
  "medicines.column.kind": "Kind",
  "medicines.column.ingredients": "Ingredients",
  "medicines.column.hold": "Sale hold",
  "medicines.kind.MEDICINE": "Medicine",
  "medicines.kind.VACCINE": "Vaccine",
  "medicines.holdDays": "{days} days ({basis})",
  "medicines.noHold": "No hold",
  "medicines.longNudge": "The label holds another animal longer: ask the vet whether goats need longer.",
  "medicines.strengthPercent": "that is {percent}% w/v",
  "medicines.dialog.title": "Add a medicine",
  "medicines.dialog.name": "Name, as on the pack",
  "medicines.dialog.kind": "Medicine or vaccine",
  "medicines.dialog.route": "How it is given",
  "medicines.dialog.composition": "Composition, from the label",
  "medicines.dialog.ingredients": "Active ingredients",
  "medicines.dialog.strength": "{substance}: mg per ml",
  "medicines.dialog.strengthHint": "Strength: mg of the ingredient in 1 ml. A label's % w/v times 10: 3% w/v is 30 mg per ml. The app refuses a strength that is not the composition line's figure for the ingredient, or the name's when the composition gives none. Leave it empty for a bolus, tablet, capsule, powder, granules or paste.",
  "medicines.dialog.banned": "Banned for food animals: cannot be added",
  "medicines.dialog.goatDays": "Meat withdrawal for goats (days)",
  "medicines.dialog.nil": "The label says nil for goats",
  "medicines.dialog.nilRequired": "Tick 'The label says nil for goats' to save 0.",
  "medicines.dialog.longestDays": "Longest meat withdrawal for any animal (days)",
  "medicines.dialog.programmes": "Protects against",
  "medicines.dialog.notes": "Notes",
  "medicines.dialog.save": "Save medicine",
  "medicines.reference.title": "The goat reference",
  "medicines.reference.refused": "Refused for food animals (see 'A banned medicine')",
  "medicines.reference.withdrawal": "{substance}: {days} days",
  "medicines.reference.dose": "{substance}: {dose} mg per kg by mouth",
  "medicines.reference.rules": "A medicine is held for the longest of its label's value for goats and the goat table; with no goat value, 1.5 times the label's longest, at least {days} days. A medicine not on the list holds at least {days} days.",
  "medicines.reference.pairs": "Goats 2 months and older: male kids and goats to be sold within 8 weeks, fenbendazole, then levamisole; every other goat, fenbendazole, then closantel.",
  "medicines.reference.youngKid": "The 5-kg bands have one exception: a kid under 2 months gets every drug by its own weighed weight.",
  // medicine-fu-01: the prescription medicines, the withdrawal floors, the farm's tick drug and its tick checks.
  "medicines.reference.prescriptionTitle": "Given only on the vet's prescription (see 'How to give and record a medicine')",
  "medicines.reference.category.A": "category A: only on a lab culture result",
  "medicines.reference.category.B": "category B, reserve: a lab culture result or the vet's written reason",
  "medicines.reference.category.C": "category C",
  "medicines.reference.category.D": "category D",
  "medicines.reference.floorsTitle": "Goat withdrawal floors: no hold is ever shorter",
  "medicines.reference.floor": "{substance}: at least {days} days",
  "medicines.tickDrugTitle": "Ticks on this farm",
  "medicines.tickFailure": "Ticks survived {drug}: recheck on {date}",
  "medicines.tickChecks.title": "Tick checks",
  "medicines.tickChecks.empty": "No tick checks yet: a pen's tick treatment records one.",
  "medicines.tickChecks.loadFailed": "The tick checks did not load.",
  "medicines.tickChecks.column.pen": "Pen or batch",
  "medicines.tickChecks.column.treated": "Treated",
  "medicines.tickChecks.column.drugs": "Drugs",
  "medicines.tickChecks.column.answer": "Count before",
  "medicines.tickChecks.column.result": "Recheck",
  "medicines.tickChecks.open": "Open",
  "medicines.procedureTitle": "Adding a medicine to the farm's list",
  "animalDetail.statusDialog.withdrawalHold": "Medicine withdrawal: not for sale until {date}",
  "animalDetail.statusDialog.fmdBlemish": "FMD vaccine on {dose}: the carcass may show an injection blemish until {until}",
  "animalDetail.statusDialog.saleHoldsTitle": "Selling or culling an animal",
  "animalDetail.statusDialog.saleCheckLoading": "Checking the medicine withdrawal and the FMD caution for this date…",
  "animalDetail.statusDialog.saleCheckFailed": "The medicine withdrawal and the FMD caution could not be checked. A sale inside a medicine withdrawal is still refused when you confirm.",
  "medicines.loadFailed": "The farm's medicine list did not load.",
  "serverErrors.prohibitedMedicine": "Banned for food animals ({names}): do not give it. If it was already given, tick 'It was already given'.",
  "serverErrors.withdrawalBelowRule": "The date is before the medicine's withdrawal ({until}). An earlier date needs the vet's authority.",
  "serverErrors.medicineCaution": "Medicine marks need an answer for {animals}: leave the medicine out, leave the goat out, or tick 'Given anyway'.",
  "serverErrors.medicineContentsMismatch": "The name or composition names {names}: tick it as an active ingredient.",
  "serverErrors.strengthMismatch": "{substance}: the strength entered, {typed} mg per ml, is not the label's: it says {stated}. Enter the strength in mg per ml: 1% w/v is 10 mg per ml.",
  "serverErrors.solidStrength": "A bolus, tablet, capsule, powder, granules or paste has no strength in mg per ml: leave the strength empty. The app then shows each goat's dose in mg.",
  "serverErrors.medicineAlternatives": "The product names alternatives ({groups}): say which was given.",
  "serverErrors.medicineDuplicate": "A medicine with this name is already on the farm's list.",
  "serverErrors.dosedOnRange": "The dose day must be after the record's date, within 30 days of it, and not in the future.",
  "serverErrors.omission": "A medicine left out must be one of this record's, for a goat on it, and each goat must get at least one.",
  "serverErrors.prohibitedFlag": "'It was already given' is only for a medicine banned for food animals: untick it.",
  "serverErrors.omissionVaccine": "A vaccination record counts every goat on it as given every vaccine on it. Record each vaccine on its own record, leaving out the goats that did not get it.",
  "serverErrors.omissionProgramme": "A goat left out of a medicine must still get the record's dewormer (on the anti-coccidial drench, its coccidiosis medicine). Leave a goat that got none of them out of the record.",
  "serverErrors.programmeDewormer": "A deworming record must give a dewormer, and none of the medicines named is one. Record any other medicine as a treatment or a vitamin.",
  "serverErrors.programmeSellerDose": "The seller's card names a medicine that is not a dewormer: record it as a treatment dated the day the goat was bought, with the card's date in 'Notes'.",
  "serverErrors.programmeCoccidiostat": "The anti-coccidial drench must give a coccidiosis medicine, and none of the medicines named is one. Record any other medicine as a treatment: clear 'Schedule/template name' under 'Advanced traceability & compliance'.",
  "serverErrors.noMedicineProgramme": "A treatment filed under a programme, or for coccidiosis, always gives a medicine: name it, or leave the name empty and the goats are kept from sale by the rule for an unnamed medicine.",
  "serverErrors.noMedicine": "'No medicine was given' is only for a treatment that names no medicine anywhere, its target included, and has no sale date or course.",
  "serverErrors.vaccineTreatmentProgramme": "A vaccination record is never a coccidiosis treatment: record the coccidiosis medicine as a treatment, under the anti-coccidial drench.",
  "serverErrors.vaccineProgrammeMismatch": "As the farm's list names it, the vaccine chosen does not protect against every disease this record counts for. Choose the vaccine for that disease, or correct 'Disease target'.",
  // medicine-fu-01: the prescription, the tick question and the tick recheck.
  "serverErrors.prescriptionRequired": "{drugs}: a record giving it needs the prescribing vet in 'Vet' and the prescription's number or date. If it was already given without them, tick 'Already given without this paperwork'.",
  "serverErrors.justificationRequired": "{drugs}: a reserve antibiotic also needs a lab culture result or the vet's written reason.",
  "serverErrors.cultureRequired": "{drugs}: here only a lab culture result will do.",
  "serverErrors.tickCheckRequired": "A pen's tick treatment ({drugs}) needs the tick question answered: counted before treating, treated without counting, no ticks, or a test dip.",
  "serverErrors.tickCheckGoats.NOT_ON_RECORD": "{tags}: not given this record's tick drug, so not counted for its tick check. Choose goats this record treats.",
  "serverErrors.tickCheckGoats.LATE_PREGNANT": "{tags}: late-pregnant or kidding, never marked for the tick count. Choose other goats.",
  "serverErrors.tickCheckGoats.RECENTLY_TREATED": "{tags}: given another tick drug shortly before, so not marked for the tick count. Choose other goats.",
  "serverErrors.tickCheckGoats.TOO_FEW": "The tick count needs the number of goats asked for, each with its own count.",
  "serverErrors.tickCheckGoats.NOT_MARKED": "{tags}: not one of the goats this recheck counts.",
  "serverErrors.tickCheckGoats.MISSING": "{tags}: a marked goat is missing from the recount. List every marked goat, and leave empty the count of one you cannot find.",
  "serverErrors.tickCheckGoats.DEPARTED": "{tags}: sold or dead, so it needs no count.",
  "serverErrors.tickRecheckWindow": "The tick recheck is counted between {from} and {to}, never after today.",
  "serverErrors.tickFailureConfirm": "Live ticks are down by only {efficacy}% ({before} before, {after} now): check the counts and say whether the pen was treated by the label.",
  "tasks.recordTreatment": "Record a treatment",
  "tasks.recordTreatmentHint": "Record each goat you treat.",
  // medicine-fu-01: the ticks hint on the external-parasite check and the re-treat duty.
  "tasks.recordTreatmentHintTicks": "Ticks on a pen: before you treat, note 5 goats' ear tags and count their live ticks; the pen's record asks for them.",
  "worker.recordTreatment": "Record a treatment",
  // medicine-fu-01: the tick recheck duty's link to its page.
  "worker.recordTickCount": "Record the tick count",
  "health.log.authority": "Shorter hold on the vet's authority: {authority}",
  "health.log.course": "Course of {days} days",
  "health.log.dosedOn": "Doses given on {date}",
  "health.log.manure": "T heap until {date}",
  "health.log.productsGiven": "Given: {products}",
  "health.log.productsLeftOut": "Left out: {products}",
  "health.log.noMedicine": "No medicine given",
  "health.log.marks": "Given anyway: {marks}",
  "health.log.markKind.SALICYLANILIDE_REPEAT": "closantel within 21 days",
  "health.log.markKind.CLOSANTEL_YEARLY_LIMIT": "closantel over 3 a year",
  "health.log.markKind.ALBENDAZOLE_FEMALE": "albendazole for a female",
  "health.log.markKind.LEVAMISOLE_LATE_PREGNANCY": "levamisole late in pregnancy",
  "health.log.markKind.LEVAMISOLE_WITH_ORGANOPHOSPHATE": "levamisole with an organophosphate",
  "health.log.markKind.ORGANOPHOSPHATE": "an organophosphate",
  "health.log.markKind.NON_PYRETHROID_ACARICIDE": "a non-pyrethroid acaricide",
  "health.log.markKind.BAKRID_WITHDRAWAL": "out of the Bakrid lot",
  "health.log.markKind.DOUBLE_DOSE": "a drug given twice",
  "health.log.markKind.PROHIBITED_GIVEN": "a banned drug already given",
  // medicine-fu-01: the new marks, the prescription and the dose basis a record keeps.
  "health.log.markKind.ACARICIDE_FAILED": "a tick drug that failed here",
  "health.log.markKind.IMIDOCARB_SAME_DAY": "imidocarb with levamisole or an organophosphate the same day",
  "health.log.markKind.TICK_FEVER_PREGNANCY": "a tick fever medicine in pregnancy",
  "health.log.markKind.GOAT_FATAL": "a drug that has killed goats",
  "health.log.prescription": "Prescription: {vet}, {ref}",
  "health.log.justification.CULTURE": "Reserve antibiotic on a lab culture result: {text}",
  "health.log.justification.VET_REASON": "Reserve antibiotic on the vet's written reason: {text}",
  "health.log.prescriptionMissing": "Given without a recorded prescription: the vet reviews it",
  "health.log.prescriptionSeller": "The seller's dose: its prescription is the seller's",
  "health.log.dose": "Dose shown when saved, {product}: {dose}",
  "health.log.doseBand": "{amount} for the {band} kg band, weighed {weight} kg on {date}",
  "health.log.doseOwn": "{amount} by its own weight, {weight} kg, weighed on {date}",
  "health.log.doseAmount": "{ml} ml ({mg} mg)",
  "health.log.doseAmountMg": "{mg} mg",
  "health.log.doseDiluted": "{dose}, diluted",
  "doc.title.medicines": "Medicines",
  // medicine-fu-01: the tick recheck (P8) and its page.
  "tickCheck.procedure.step1": "Between the dates the duty names (5 to 7 days after the treatment), catch each goat the duty names, by its ear tag. A recheck whose duty names no goats (the ticks were not counted before): pick the 5 goats of the pen with the most ticks now.",
  "tickCheck.procedure.step2": "Count its live adult ticks the same way: ears, neck, inside the legs, udder or scrotum, belly and under the tail. Wear gloves, and never crush a tick.",
  "tickCheck.procedure.step3": "Count the quarantine pen's goats last, after all the other pens, with that pen's own boots and tools, then wash your hands with soap.",
  "tickCheck.procedure.step4": "Enter each goat's count and the day you counted. A goat sold or dead is shown as such and needs no count; leave a goat you cannot find empty (the app then cannot judge the drug).",
  "tickCheck.procedure.step5": "Save. The live ticks must be down by at least 9 in 10, from at least 20 counted before. If not, the app asks you to check the counts and whether the pen was treated by the label; then it records that the drug failed, gives the pen a duty to be treated again now with the next drug (amitraz, then the drug the vet names), and the farm's next tick treatments use it.",
  "tickCheck.title": "Tick recheck",
  "tickCheck.description": "Count the ticks again 5 to 7 days after a pen's treatment, to see whether the drug worked.",
  "tickCheck.summary": "{pen}: {drugs}, treated on {date}",
  "tickCheck.batch": "Batch #{id}",
  "tickCheck.window.NOT_YET": "Not yet: count between {from} and {to}.",
  "tickCheck.window.OPEN": "Count between {from} and {to}.",
  "tickCheck.window.CLOSED": "The window closed on {to}: enter only a count made between {from} and {to}; otherwise ask the manager to skip the duty.",
  "tickCheck.procedureTitle": "The tick recheck",
  "tickCheck.goatsTitle": "The marked goats",
  "tickCheck.column.goat": "Goat",
  "tickCheck.column.before": "Before",
  "tickCheck.column.now": "Now",
  "tickCheck.departed": "Sold or dead: no count",
  "tickCheck.countFor": "Live adult ticks now on {tag}",
  "tickCheck.countedOn": "The day you counted",
  "tickCheck.pickTitle": "The ticks were not counted before the treatment: pick up to {count} goats of the pen with the most ticks now.",
  "tickCheck.save": "Save the recount",
  "tickCheck.saved": "Tick recheck saved",
  "tickCheck.confirmTitle": "Check the counts before the app records a failure",
  "tickCheck.confirmBody": "The live ticks are down by only {efficacy}%: from {before} to {after}. That is less than 9 in 10.",
  "tickCheck.confirmGoat": "{tag}: {before} before, {after} now",
  "tickCheck.applicationQuestion": "Was the pen treated by the label: mixed fresh at the label's dilution, every goat wetted to the skin?",
  "tickCheck.applicationYes": "Yes, by the label",
  "tickCheck.applicationNo": "No, or not sure",
  "tickCheck.confirmSave": "These counts are right: save",
  "tickCheck.result.WORKED": "The drug worked: live ticks down by {efficacy}%.",
  "tickCheck.result.WORKED_NONE": "The drug worked: no live ticks on the goats counted.",
  "tickCheck.result.FAILED": "The drug failed: live ticks down by only {efficacy}%. Re-treat the pen now with {next}; the farm's next tick treatments use it.",
  "tickCheck.unclear.RETREATED": "Unclear: the pen had another tick treatment before this recheck, so the first drug cannot be judged.",
  "tickCheck.unclear.GOAT_NOT_COUNTED": "Unclear: a marked goat was not counted, so the drug cannot be judged.",
  "tickCheck.unclear.NONE_LEFT": "Unclear: none of the marked goats is left on the farm to count.",
  "tickCheck.unclear.NO_BEFORE_COUNT": "Unclear: ticks are still there, but they were not counted before the treatment. Tell the vet, and count before the next treatment.",
  "tickCheck.unclear.FEW_TICKS": "Unclear: too few ticks were counted before the treatment to judge the drug.",
  "tickCheck.unclear.APPLICATION": "Unclear: the pen was not treated by the label, so the drug is not judged. Treat by the label next time.",
  "tickCheck.noRecheck": "No recheck: this treatment was recorded as '{answer}'.",
  "tickCheck.voided": "Voided: {reason}",
  "tickCheck.skipped": "The recheck duty was skipped: no recount is recorded.",
  "tickCheck.readOnly": "You can see this check. Recording a recount needs health access.",
  "tickCheck.cannotRecheck": "You cannot record this recount now: the duty is not on your list, or it is closed.",
  "tickCheck.correctTitle": "Correct a wrong recheck",
  "tickCheck.correctReason": "Why is it wrong?",
  "tickCheck.correctReplace": "Enter the right counts now",
  "tickCheck.correctSave": "Void this recheck",
  "tickCheck.corrected": "Recheck voided",
  "tickCheck.audit": "Voided recheck ({result}) on {date}: {reason}",
  "tickCheck.loadFailed": "The tick check did not load.",
  "tickCheck.back": "Back",
  "tickCheck.drug.PYRETHROID": "a pyrethroid",
  "tickCheck.drug.AMITRAZ": "amitraz",
  "tickCheck.drug.VET": "the vet's drug",
  "tickCheck.pending": "Recheck due {from} to {to}",
  "tickCheck.voidedShort": "Voided",
  "tickCheck.resultShort.WORKED": "Worked",
  "tickCheck.resultShort.FAILED": "Failed: ticks survived",
  "tickCheck.resultShort.UNCLEAR": "Unclear",
  // ---------- quarantine-v2 round B: results, arrival findings, chains ----------
  // The steps the arrival check and the results create (backend
  // models/helpers QUARANTINE_STEPS, round B); a goat-list step names its
  // goats ({tags}).
  "taskGen.quarantine_skin_treatment":
    "Ticks, lice or mange found: treat every goat in the quarantine shed by the drug's label (late-pregnant does: spot treatment only) and record it as a treatment",
  // repair 4: both second treatments keep the first one's rule for a doe
  // late in pregnancy (pa-02 (3)).
  "taskGen.quarantine_skin_repeat":
    "Skin parasite treatment again, 14 days after the first, for every goat in the quarantine shed (late-pregnant does: spot treatment only): record it as a treatment",
  "taskGen.quarantine_skin_repeat_late":
    "Skin parasite second treatment for goats that came after the first treatment (late-pregnant does: spot treatment only): {tags}",
  "taskGen.quarantine_skin_scraping":
    "Vet: skin scraping of the itchy, crusted goats (kept apart, gloves on): {tags}",
  "taskGen.quarantine_mange_treatment":
    "Mange: clip the hair and remove the crusts, then the vet's ivermectin injection: {tags}",
  "taskGen.quarantine_mange_repeat":
    "Mange treatment again, 14 days after the last: the vet's ivermectin injection: {tags}",
  "taskGen.quarantine_blood_smear": "Vet: blood smear for tick fever of the pale or feverish goats: {tags}",
  "taskGen.quarantine_tick_fever_treatment":
    "Tick fever: the vet's treatment on prescription, recorded as a treatment: {tags}",
  "taskGen.quarantine_redrench_counts":
    "Worm egg count after the re-drench: dung from each goat in her own numbered pot: {tags}",
  "taskGen.quarantine_count_catch_up": "Worm egg count catch-up: dung from each goat in her own numbered pot: {tags}",
  "taskGen.quarantine_resample": "Take the sample again (the last one failed or was not taken): {tags}",
  "taskGen.quarantine_rescan": "Vet: pregnancy scan again (the last scan was not sure): {tags}",
  "taskGen.quarantine_brucellosis_rbpt": "Vet: blood for the brucellosis test (RBPT): {tags}",
  "taskGen.quarantine_brucellosis_confirm":
    "Vet: brucellosis confirmation test (iELISA or CFT) of the reactors, kept apart: {tags}",
  "taskGen.quarantine_brucellosis_reconfirm":
    "Vet: second brucellosis confirmation test, 30 or more days after the first negative: {tags}",
  "taskGen.quarantine_brucellosis_retest":
    "Vet: brucellosis retest (RBPT) of the goats kept with a reactor, 30 or more days after she left: {tags}",
  "taskGen.quarantine_johnes_retest":
    "Vet: Johne's retest: each goat's own dung PCR (and a fresh blood ELISA when asked): {tags}",
  // The vet's and the owner's duties round B creates, naming the goat ({tag}).
  "taskGen.quarantine_fever_vet": "Vet within 24 hours: {tag} had {temperature} °C at the arrival check",
  "taskGen.quarantine_fever_vet_signs":
    "Vet within 24 hours: {tag} had {temperature} °C at the arrival check with {signs}: a scheduled disease may be starting — keep her apart and tell the owner at once",
  "taskGen.quarantine_finding_vet": "Vet: see {tag} in quarantine ({findings}): keep her apart until you clear it",
  "taskGen.brucellosis_isolate":
    "Keep {tag} apart now: a brucellosis suspect (gloves and mask; no pregnant crew near her); the vet takes blood for the test",
  "taskGen.brucellosis_dvo_report":
    "Report {tag}'s confirmed brucellosis to the veterinary officer (DVO) in writing; she leaves only for slaughter as the DVO directs, or put down",
  "taskGen.brucellosis_home_herd_test":
    "Brucellosis test of the home herd once: blood (RBPT) of every female 6 months+ and every breeding male",
  "taskGen.johnes_report":
    "Report {tag}'s Johne's disease in writing (village officer or panchayat) and send the lab report to the VAS",
  "taskGen.johnes_segregate":
    "Segregate {tag} today: Johne's positive — a hospital pen with its own trough and drain; never sold live; she leaves only for slaughter",
  "taskGen.johnes_segregate_reactor":
    "Segregate {tag} today: a Johne's reactor — a hospital pen with its own trough and drain; never bred; she leaves only for slaughter",
  "taskGen.johnes_source_goats": "Johne's found in {tag}: check the other goats from the same flock ({tags})",
  "taskGen.herd_test_sample": "Vet: sample from {tag} for {tests}",
  "taskGen.quarantine_scan_review": "Vet: check {tag}'s pregnancy records",
  "taskGen.quarantine_scan_review_open":
    "Vet: {tag} was scanned empty but is recorded pregnant — record the pregnancy loss, or that the estimate was wrong",
  "taskGen.quarantine_scan_review_conflict":
    "Vet: {tag}'s scan does not fit her records (a kidding or a loss since her purchase) — check them",
  "taskGen.quarantine_record_pregnancy_owner":
    "Owner: {tag} was scanned pregnant from a service after her purchase — record the pregnancy; a male reached the females in quarantine",
  "taskGen.quarantine_mange_vet_review": "Vet: {tag} still has mange after {count} treatments — decide her treatment",
  "taskGen.quarantine_separate_male":
    "Keep {tag} apart in the quarantine shed: an intact male of 4 months must not meet the females",
  // What the arrival check finds, and the signs that may be a scheduled disease.
  "quarantine.finding.ORF": "orf (scabs on lips or nose)",
  "quarantine.finding.ABSCESS": "an abscess",
  "quarantine.finding.LAMENESS": "lameness",
  "quarantine.finding.FOOT_ROT": "foot rot",
  "quarantine.finding.ITCHY_CRUSTED": "itchy, crusted skin",
  "quarantine.finding.TICKS": "ticks",
  "quarantine.finding.LICE": "lice",
  "quarantine.finding.PALE": "pale eyelids",
  "quarantine.finding.ORCHITIS": "a hard, swollen or uneven testicle",
  "quarantine.sign.COUGH": "cough",
  "quarantine.sign.FAST_BREATHING": "fast breathing",
  "quarantine.sign.NASAL_DISCHARGE": "runny nose",
  "quarantine.sign.EYE_DISCHARGE": "runny eyes",
  "quarantine.sign.MOUTH_SORES": "mouth sores",
  "quarantine.sign.DIARRHOEA": "diarrhoea",
  "quarantine.sign.POX_LESIONS": "pox-like lumps or scabs",
  "quarantine.sign.FOOT_BLISTERS": "blisters or raw skin at the feet",
  // A breeding bar (and the two other reasons a goat is not bred).
  "quarantine.bar.BRUCELLOSIS_POSITIVE": "brucellosis positive: slaughter only",
  "quarantine.bar.JOHNES_POSITIVE": "Johne's positive: slaughter only",
  "quarantine.bar.JOHNES_REACTOR": "a Johne's reactor: slaughter only",
  "quarantine.bar.CCPP_CARRIER": "a CCPP carrier: slaughter only",
  "quarantine.bar.EGGS_AFTER_REDRENCH": "worm eggs after the re-drench: meat only",
  "quarantine.bar.MEAT_ONLY_LITTER": "meat only: never bred",
  "quarantine.bar.INVESTIGATION_OPEN": "her brucellosis tests are not finished",
  "quarantine.bar.SIRE_RBPT_REQUIRED": "a bought goat is bred only after a negative brucellosis blood test (RBPT). Take the blood first (for a male, 'Keep for breeding' on his page asks the test); a mating that already happened is entered afterwards with its real date",
  "quarantine.clearance.VET_NOTE": "Vet's note",
  "quarantine.clearance.LAB_RESULT": "Lab result",
  "quarantine.clearance.AHD_NOTE": "AH Department note",
  // Tests, samples and their results.
  "labTest.test.FEC": "worm egg count",
  "labTest.test.RBPT": "brucellosis RBPT",
  "labTest.test.IELISA": "brucellosis iELISA",
  "labTest.test.CFT": "brucellosis CFT",
  "labTest.test.JOHNES_PCR": "Johne's dung PCR",
  "labTest.test.JOHNES_ELISA": "Johne's blood ELISA",
  "labTest.test.BLOOD_SMEAR": "blood smear",
  "labTest.test.SKIN_SCRAPING": "skin scraping",
  "labTest.test.PREGNANCY_SCAN": "pregnancy scan",
  "labTest.kind.FEC_POOLED": "pooled dung sample",
  "labTest.kind.FEC": "dung sample",
  "labTest.kind.SERUM": "blood (serum)",
  "labTest.kind.JOHNES_FAECES": "dung for Johne's",
  "labTest.kind.BLOOD_SMEAR": "blood smear",
  "labTest.kind.SKIN_SCRAPING": "skin scraping",
  "labTest.kind.PREGNANCY_SCAN": "pregnancy scan",
  "labTest.result.POSITIVE": "positive",
  "labTest.result.NEGATIVE": "negative",
  "labTest.result.INCONCLUSIVE": "not clear",
  "labTest.result.SAMPLE_FAILED": "sample spoiled",
  "labTest.result.PREGNANT": "pregnant",
  "labTest.result.OPEN": "empty (not pregnant)",
  "labTest.result.NOT_SURE": "not sure",
  "labTest.route.TRANSRECTAL": "through the rectum",
  "labTest.route.TRANSABDOMINAL": "through the belly",
  "labTest.method.MCMASTER": "McMaster",
  "labTest.method.MINI_FLOTAC": "Mini-FLOTAC",
  "labTest.method.FLOTAC": "FLOTAC",
  "labTest.method.WISCONSIN": "Wisconsin",
  // The samples and results page (/health/samples?task_id=).
  "labTest.page.title": "Samples and results",
  "labTest.page.description":
    "Take each sample the duty lists, then enter each result when the lab sends it. A wrong result is corrected by voiding it and entering the right one on the same sample.",
  "labTest.page.notFound": "This duty takes no samples, or it is not on this farm.",
  "labTest.page.asks": "Samples to take",
  "labTest.page.noAsks": "Every sample this duty asks for is recorded.",
  "labTest.page.goat": "Goat",
  "labTest.page.pooled": "Pooled dung sample",
  "labTest.page.poolPick": "Pick {count} goats for the pool (every goat if fewer):",
  "labTest.page.kind": "Sample",
  "labTest.page.tests": "Tests",
  "labTest.page.pot": "Pot number",
  "labTest.page.noSample": "No sample today",
  "labTest.page.noSampleReason": "Why not",
  "labTest.page.frozen": "Keep frozen (no lab yet)",
  "labTest.page.sampledOn": "Sampled on",
  "labTest.page.sexesApart": "The males were still penned apart from the females",
  "labTest.page.sexesApartRequired": "Answer whether the males were still penned apart.",
  "labTest.page.save": "Save samples",
  "labTest.page.saved": "Samples saved.",
  "labTest.page.recorded": "Recorded samples",
  "labTest.page.noneRecorded": "No sample recorded yet.",
  "labTest.page.enterResult": "Enter result",
  "labTest.page.result": "Result",
  "labTest.page.resultedOn": "Result date",
  "labTest.page.method": "Method",
  "labTest.page.factor": "Multiplication factor",
  "labTest.page.eggsCounted": "Eggs counted",
  "labTest.page.strongyle": "Strongyle-type eggs per gram",
  "labTest.page.nematodirus": "Nematodirus eggs per gram",
  "labTest.page.trichuris": "Trichuris eggs per gram",
  "labTest.page.moniezia": "Moniezia (tapeworm) eggs per gram",
  "labTest.page.sedimentation": "Sedimentation done (fluke and amphistome eggs)",
  "labTest.page.fasciola": "Fasciola (liver fluke) eggs per gram",
  "labTest.page.amphistome": "Amphistome eggs per gram",
  "labTest.page.opg": "Coccidia oocysts per gram (OPG)",
  "labTest.page.opgRule":
    "Coccidia oocysts found. A kid 3 weeks–6 months with watery or bloody scours gets, at once, toltrazuril 20 mg/kg once (up to 6 weeks and 20 kg), else amprolium 50 mg/kg daily for 5 days, with fluids and a dung sample the same day. Treat the whole pen once oocysts are confirmed or 2 or more kids scour within 7 days. Treated kids' dung goes to the marked heap for 42 days.",
  "labTest.page.route": "Scan route",
  "labTest.page.gestationDay": "Gestation day",
  "labTest.page.kidCount": "Kids seen",
  "labTest.page.labReference": "Lab reference",
  "labTest.page.note": "Note",
  "labTest.page.saveResult": "Save result",
  "labTest.page.resultSaved": "Result saved.",
  "labTest.page.void": "Correct (void)",
  "labTest.page.voidReason": "Why is this result wrong?",
  "labTest.page.voidConfirm": "Void result",
  "labTest.page.voidedToast": "Result voided. Enter the right one on the same sample.",
  "labTest.page.voided": "Voided: {reason}",
  "labTest.page.waiting": "Waiting for the lab",
  "labTest.page.outcomeNote": "Note: {note}",
  "labTest.page.closed": "This duty is done.",
  // The arrival check page (/health/quarantine/{batch}/arrival).
  "quarantine.arrival.title": "Day-1 arrival check",
  "quarantine.arrival.description":
    "Check every goat once they have drunk and rested in shade. A hot goat breathing fast with no other sign: take her temperature again once she is cool.",
  "quarantine.arrival.oneBatch":
    "One batch at a time. The shed is emptied, cleaned, dried and disinfected before new goats come in.",
  "quarantine.arrival.notFound": "This batch is not on this farm.",
  "quarantine.arrival.noGoats": "No goat of this batch is in quarantine.",
  "quarantine.arrival.recorded": "The arrival check is recorded.",
  "quarantine.arrival.temperature": "Temperature (°C)",
  "quarantine.arrival.recheck": "Again once cool (°C)",
  "quarantine.arrival.recheckHint": "Only for a goat at 40.0 °C or more that is breathing fast with no other sign",
  "quarantine.arrival.weight": "Weight (kg)",
  "quarantine.arrival.famacha": "FAMACHA (1-5)",
  "quarantine.arrival.bcs": "Body score (1-5)",
  "quarantine.arrival.age": "Age by teeth (months)",
  "quarantine.arrival.nursing": "Kids at foot",
  "quarantine.arrival.latePregnant": "Visibly late pregnant",
  "quarantine.arrival.signs": "Signs",
  "quarantine.arrival.findings": "Found",
  "quarantine.arrival.footbath":
    "Footbath done (10% zinc sulphate, 5-10 minutes, then at least 1 hour on a dry floor)",
  "quarantine.arrival.sexesApart": "Males 4 months+ penned apart from females 3 months+",
  "quarantine.arrival.inspectedOn": "Checked on",
  "quarantine.arrival.save": "Save the arrival check",
  "quarantine.arrival.saved": "Arrival check saved.",
  "quarantine.arrival.required": "Enter the temperature, weight, FAMACHA and body score of every goat.",
  // The batch page (/health/quarantine/{batch}).
  "quarantine.batch.title": "Quarantine batch #{id}",
  "quarantine.batch.description": "Each goat's checks, findings, samples and bars.",
  "quarantine.batch.goats": "Goats",
  "quarantine.batch.ageUnknown": "age unknown",
  "quarantine.batch.cohort": "brucellosis test",
  "quarantine.batch.findings": "Findings",
  "quarantine.batch.clear": "Clear",
  "quarantine.batch.cleared": "Cleared {date} ({vet})",
  "quarantine.batch.clearTitle": "Clear {finding} on {tag}",
  "quarantine.batch.clearKind": "Reference type",
  "quarantine.batch.clearReference": "Reference (the vet's note or the lab result)",
  "quarantine.batch.vetName": "Vet's name",
  "quarantine.batch.clearSave": "Clear finding",
  "quarantine.batch.clearedToast": "Finding cleared.",
  "quarantine.batch.bars": "Bars",
  "quarantine.batch.investigation": "Brucellosis investigation open since {date}",
  "quarantine.batch.samples": "Samples",
  "quarantine.batch.steps": "Open steps",
  "quarantine.batch.noSteps": "No open step.",
  "quarantine.batch.open": "Open",
  "quarantine.batch.arrival": "Arrival check",
  "quarantine.batch.recordArrival": "Record the arrival check",
  "quarantine.batch.voidArrival": "Void the arrival check",
  "quarantine.batch.voidReason": "Why is it wrong?",
  "quarantine.batch.voidedToast": "Arrival check voided. Record the corrected one.",
  // The duty's record link when it opens a form (lib/task-treatment.ts).
  "tasks.recordSamples": "Record samples and results",
  "tasks.recordArrivalCheck": "Record the arrival check",
  "tasks.recordSamplesHint": "The duty closes once every goat it lists is sampled or marked 'no sample today'.",
  "tasks.recordArrivalHint": "The duty closes when every goat's arrival check is saved.",
  "tasks.recordTreatmentHintQuarantine": "Record the treatment for every goat it lists first, then tap Done.",
  "worker.recordSamples": "Record samples",
  "worker.recordArrivalCheck": "Record the arrival check",
  // Refusals (lib/server-error-phrases.ts).
  "serverErrors.treatmentRecordRequired": "Record the treatment first for every goat this duty lists: {tags}",
  "serverErrors.breedingBarred": "{tag} is not bred: {why}",
  "serverErrors.slaughterOnly.LIVE_SALE":
    "{tag} is never sold live: cull her to a licensed slaughterhouse with the DVO's or slaughterhouse's reference, or record her put down",
  "serverErrors.slaughterOnly.DESTINATION_REQUIRED":
    "{tag} leaves only to a licensed slaughterhouse: tick 'Sent to a licensed slaughterhouse' and give the DVO's or slaughterhouse's reference",
  "serverErrors.slaughterOnly.PREGNANT": "{tag} cannot go for slaughter while she is pregnant",
  "serverErrors.slaughterOnly.KID_UNDER_3_MONTHS": "{tag} cannot go for slaughter while she has a kid under 3 months",
  "serverErrors.slaughterOnly.PUT_DOWN_PREGNANT":
    "{tag} is pregnant: she is put down only on the vet's or veterinary officer's order. Give the order's reference",
  "serverErrors.slaughterOnly.PUT_DOWN_KID_UNDER_3_MONTHS":
    "{tag} has a kid under 3 months: she is put down only on the vet's or veterinary officer's order. Give the order's reference",
  "animalDetail.statusDialog.licensedSlaughterhouse":
    "Sent to a licensed slaughterhouse",
  "animalDetail.statusDialog.licensedSlaughterhouseHint":
    "A goat kept for slaughter only (a brucellosis or Johne's positive), or one whose brucellosis tests are not finished, leaves this way, with the DVO's or the slaughterhouse's reference.",
  "animalDetail.statusDialog.removalReference":
    "Reference (DVO letter or slaughterhouse receipt)",
  "animalDetail.statusDialog.putDownReference":
    "Order reference (the vet's or veterinary officer's order)",
  "animalDetail.statusDialog.putDownReferenceHint":
    "Needed when a goat kept for slaughter only (a brucellosis or Johne's positive) is pregnant or has a kid under 3 months.",
  "animalDetail.validation.removalReferenceTooLong":
    "The reference cannot exceed 200 characters",
  // quarantine-v2 round B, repair 1: counts, floors, sample voids, organisms.
  "labTest.page.countInvalid": "Type a whole number (1,200 and 1,20,000 are fine); fix this before saving",
  "labTest.page.notBefore": "Not yet: this sample counts from {date}",
  "labTest.page.notAfter": "Too late for the pooled sample: it is taken before any drench (by {date}). Mark it 'no sample today'.",
  "labTest.page.voidSample": "Void sample",
  "labTest.page.voidSampleReason": "Why is this sample wrong (the wrong goat's tube)?",
  "labTest.page.voidSampleConfirm": "Void sample",
  "labTest.page.sampleVoidedToast": "Sample voided. The goat is asked again.",
  "labTest.page.smearOrganism": "Organism seen",
  "labTest.organism.THEILERIA": "Theileria",
  "labTest.organism.BABESIA": "Babesia",
  "labTest.organism.ANAPLASMA": "Anaplasma",
  "labTest.organism.OTHER": "Other",
  "labTest.organism.NONE": "Not named",
  // The arrival page.
  "quarantine.arrival.answerYesNo": "Answer both questions: the footbath and the sexes kept apart",
  "quarantine.arrival.fieldInvalid": "Not readable: type a number",
  "quarantine.arrival.weightConfirm": "Weighed her again: this weight is right",
  "quarantine.arrival.weightReference": "{tag}: {weight} kg is far from her {reference} kg ({kind}). Weigh her again and tick if it is right.",
  "quarantine.arrival.referenceKind.EARLIER_WEIGHT": "her last weight",
  "quarantine.arrival.referenceKind.BATCH_AVERAGE": "the batch average",
  "quarantine.arrival.referenceKind.BREED_AGE": "an Osmanabadi goat of her age",
  // The batch page.
  "quarantine.batch.awaitingClearance": "Awaiting the vet's clearance",
  "quarantine.investigation.reactor": "a brucellosis test reactor: two negative iELISA or CFT 30+ days apart close it",
  "quarantine.inspection.visitRecorded": "Day-30 vet visit recorded",
  "quarantine.inspection.voidVisit": "Void the day-30 visit record",
  "quarantine.inspection.voidVisitConfirm": "Void the visit record",
  "quarantine.inspection.voidedToast": "The visit record is voided: no open scan of this batch counts until it is recorded again.",
  // Duty-text variants (lib/task-title.ts).
  "taskGen.quarantine_redrench_oxyclozanide": "amphistome eggs were found: oxyclozanide 15 mg/kg in place of closantel, not both",
  // repair 4: the levamisole rule its sibling drench texts carry.
  "taskGen.quarantine_drench_catch_up_redrench":
    "Re-drench catch-up (the four drugs again by each goat's weight, by mouth; oral moxidectin for ivermectin if you have it; no levamisole for a doe whose udder is filling): {tags}",
  "taskGen.quarantine_drench_catch_up_fluke":
    "Fluke drench catch-up (triclabendazole only, by mouth, by each goat's weight; no vaccine today): {tags}",
  "taskGen.quarantine_fluke_drench_baseline_missed": "no fluke egg count from before the first drench, so it is given to be safe",
  "taskGen.quarantine_brucellosis_rbpt_confirm":
    "Vet: blood for the second brucellosis test (RBPT, and iELISA or CFT on the same serum): {tags}",
  "taskGen.quarantine_scan_review_arrival":
    "Vet: {tag} was scanned empty but looked late-pregnant at arrival — record the loss, or that the look was wrong",
  // repair 4: a doe ticked visibly late pregnant with no pregnancy recorded.
  "taskGen.quarantine_scan_review_looks_pregnant":
    "Vet: {tag} looked late-pregnant at the arrival check and no vet's look since says how far on she is — record how far on she is, or that she is not pregnant",
  // Refusals (lib/server-error-phrases.ts).
  "serverErrors.sampleNotDue": "Too early for {tag}'s sample: take it on or after {date}",
  "serverErrors.sampleNotDueNoDate": "Too early for {tag}'s sample: a worm count is taken 14 days after her drench",
  "serverErrors.sampleTooLate": "The pooled dung sample counts only before the first drench (by {date}): mark it 'no sample today'",
  "serverErrors.weightConfirmRequired": "{tag}: {weight} kg is far from her reference of {reference} kg. Weigh her again; if it is right, tick 'weighed again'",
  "serverErrors.weightNotCredible": "{tag}: the weight is over {cap} kg, more than any goat weighs. Check the number",
  "serverErrors.treatmentRecordRequiredItem": "{tag}: {need}",
  "serverErrors.treatmentRecordRequiredClass": "no record of the right medicine yet",
  "serverErrors.treatmentRecordRequiredInjection": "the vet's ivermectin injection is needed (a drench by mouth does not count)",
  "serverErrors.treatmentRecordRequiredRouteUnknown":
    "the record does not say how it was given: void it and record it again with the route (do not give it again)",
  "serverErrors.treatmentRecordRequiredRepeat": "the repeat counts from {date}, 14 days after her last dose",
  "serverErrors.treatmentRecordRequiredOrganism": "this medicine does not treat the organism the smear found",
  "serverErrors.slaughterOnly.OWN_AGE_UNDER_3_MONTHS": "{tag} is under 3 months old: no goat under 3 months goes for slaughter",
  "serverErrors.slaughterOnly.AGE_UNKNOWN":
    "{tag}'s age is not known: she goes for slaughter or meat only with the vet's certificate. Give its reference",
  "serverErrors.slaughterOnly.POSSIBLY_PREGNANT":
    "{tag} may be pregnant: she goes for slaughter or meat only with the vet's certificate that she is not. Give its reference",
  "serverErrors.slaughterOnly.PUT_DOWN_OWN_AGE_UNDER_3_MONTHS":
    "{tag} is under 3 months old: she is put down only on the vet's or veterinary officer's order. Give the order's reference",
  "serverErrors.slaughterOnly.PUT_DOWN_AGE_UNKNOWN":
    "{tag}'s age is not known: she is put down only on the vet's or veterinary officer's order. Give the order's reference",
  "serverErrors.slaughterOnly.PUT_DOWN_POSSIBLY_PREGNANT":
    "{tag} may be pregnant: she is put down only on the vet's or veterinary officer's order. Give the order's reference",
  // quarantine-v2 round B, repair 2 (R40, R35): a goat whose brucellosis
  // tests are not finished is never sold live; a meat sale out of quarantine
  // waits for hers and her group's.
  "serverErrors.slaughterOnly.INVESTIGATION_OPEN":
    "{tag}'s brucellosis tests are not finished: she is never sold live until they clear her. Cull her to a licensed slaughterhouse with the DVO's or slaughterhouse's reference, or record her put down",
  "serverErrors.slaughterOnly.BRUCELLOSIS_PENDING":
    "{tag} is sold only when the brucellosis tests are finished: a result of hers is still at the lab, a test is still due for her, or a goat that shared the quarantine shed with her is still under investigation or was confirmed positive there",
  // quarantine-v2 round B, repair 4 (OD-19 parts 2 and 5): no live sale while
  // a Johne's result is at the lab or a Johne's retest is due.
  "serverErrors.slaughterOnly.JOHNES_PENDING":
    "{tag} is not sold until the Johne's tests are finished: a result is still at the lab, or a retest is due",
  // The medicine check's dose line: where its weight came from.
  "health.doseWeight.withSource": "{line} ({source})",
  "health.doseWeight.source.ARRIVAL_CHECK": "arrival check weight",
  "health.doseWeight.source.WEIGHED": "weighed",
  "health.doseWeight.source.BATCH_ESTIMATE": "batch average estimate, not her own weight",
  "health.doseWeight.source.ENTRY": "weight given when entered",
  // The animal page's weight form.
  "animalDetail.statusDialog.vetCertificate": "Vet's certificate reference (her age, or that she is not pregnant)",
  "animalDetail.weight.confirmTick": "Weighed again: this weight is right",
  // quarantine-v2 round B, repair 3 (R61, R4): FAMACHA 4-5 is pale for the
  // arrival smear; the day-1 pool is the fluke baseline only with its
  // sedimentation's Fasciola count.
  "quarantine.arrival.famachaHint": "4 or 5 (pale or white eyelids): she gets a blood smear for tick fever",
  "labTest.page.poolNoFlukeCount":
    "Without the sedimentation's Fasciola count this pooled sample says nothing about liver fluke: once drenched, the batch gets the fluke drench (triclabendazole) from day 18, to be safe.",
  "labTest.page.fasciolaRequired": "Enter the Fasciola eggs per gram the sedimentation found (0 when none were seen)",
  // ---------- quarantine-v2 round B, repair 7 ----------
  // The shed's treatment asked again because a tick recheck found the ticks
  // alive after it; the drug they survived, on its other treatments; and a
  // treatment duty whose goats are all recorded.
  "taskGen.quarantine_skin_retreat":
    "Ticks survived {failed} (counted {failed_on}): treat every goat in the quarantine shed again, with {next} by its label (late-pregnant does: spot treatment only). Dip 5 to 10 goats first, the rest the next day; record it as a treatment",
  "taskGen.quarantine_some_skin_retreat":
    "Ticks survived {failed} (counted {failed_on}): treat only these goats again, with {next} by its label (late-pregnant does: spot treatment only). Dip 5 to 10 goats first, the rest the next day; record it as a treatment: {tags}",
  "taskGen.quarantine_one_skin_retreat":
    "Ticks survived {failed} (counted {failed_on}): treat {tag} in the quarantine shed again, with {next} by its label (a late-pregnant doe: spot treatment only), and record it as a treatment",
  "taskGen.quarantine_tick_drug": "ticks survived {failed} here ({failed_on}): use {next}",
  "taskGen.quarantine_recorded": "every goat is recorded: tap Done",
  // The batch page: who is left out of a treatment, and taking a wrong one back.
  "quarantine.leftOutList.title": "Left out of a treatment",
  "quarantine.leftOutList.row": "{tag}: left out of {treatment} on {date} ({reason})",
  "quarantine.leftOutList.askedOn": "The app asks about her again on {date}.",
  "quarantine.leftOutList.skin": "the shed's skin treatment",
  "quarantine.leftOutList.mange": "the mange injection",
  "quarantine.leftOutList.tickFever": "the tick-fever treatment",
  "quarantine.takeBack.open": "Take back in",
  "quarantine.takeBack.title": "Take {tag} back into {treatment}",
  "quarantine.takeBack.why": "Left out on {date}: {reason}",
  "quarantine.takeBack.day": "From which day? *",
  "quarantine.takeBack.hint": "From that day the app asks for this treatment for her again.",
  "quarantine.takeBack.reason": "Why? (left out by mistake, the vet's new word) *",
  "quarantine.takeBack.save": "Take back in",
  "quarantine.takeBack.saved": "{tag} is asked again from {date}",
  // Any record form: a goat somebody left out of the very treatment it gives.
  "quarantine.leaveOut.formNote":
    "{tag} was left out of this treatment on {date}: {reason}. Give it only if she may have it now.",
  // ---------- quarantine-v2 round B, repair 6 ----------
  // A goat left out of the shed's first skin treatment is asked again at its
  // repeat: the duty, its form and the refusal say so, with the reason.
  "taskGen.quarantine_leave_out": "leave out: {tags}",
  "taskGen.quarantine_ask_first": "left out last time, ask the manager first: {tags}",
  "quarantine.leaveOut.repeatHint":
    "No day: they are not treated this time. The shed's repeat asks about them again, 14 days after this treatment, and shows this reason. If they still may not have it, leave them out there too.",
  "quarantine.leaveOut.before":
    "{tag} was left out on {date}: {reason}. Treat her only if she may have it now; if not, leave her out here too.",
  "health.review.leftOutBefore":
    "Left out on {date}: {reason}. Tick her only if she may have it now; if not, leave her out on the quarantine page.",
  "serverErrors.treatmentRecordRequiredLeftOutBefore":
    "left out last time: treat her if she may have it now, or leave her out of this one too (quarantine page)",
  // A fluke drench or re-drench whose day has passed still holds her vaccines.
  "health.deferral.quarantineDrenchOverdue":
    "In quarantine, her drench of {due} is not given yet: give it first, or the owner skips that duty. This vaccine waits until 7 days after it",
  // The second blood test of a swollen testicle: one confirmation is needed.
  "labTest.page.chooseConfirmation": "Tick iELISA or CFT: this blood needs one of them.",
  // ---------- quarantine-v2 round B, repair 5 ----------
  // The new and varied duty texts (lib/task-title.ts).
  "taskGen.quarantine_footbath":
    "Footbath this morning (10% zinc sulfate, 5–10 minutes, then at least 1 hour on a dry floor): it was not done at the arrival check",
  "taskGen.quarantine_some_skin_treatment":
    "Ticks, lice or mange found: treat only these goats today by the drug's label (late-pregnant does: spot treatment only) and record it as a treatment: {tags}",
  "taskGen.quarantine_some_skin_repeat":
    "Skin parasite treatment again, 14 days after their last, only for these goats (late-pregnant does: spot treatment only); record it as a treatment: {tags}",
  "taskGen.quarantine_one_skin_treatment":
    "Ticks, lice or mange found: treat {tag} in the quarantine shed by the drug's label (a late-pregnant doe: spot treatment only) and record it as a treatment",
  "taskGen.quarantine_one_skin_repeat":
    "Skin parasite treatment again for {tag} in the quarantine shed, 14 days after her last (a late-pregnant doe: spot treatment only): record it as a treatment",
  "taskGen.quarantine_tick_fever_treatment_anaplasma":
    "Tick fever (Anaplasma): the vet's treatment on prescription (oxytetracycline: one long-acting dose, or one dose daily for 3 to 5 days), recorded as a treatment: {tags}",
  "taskGen.quarantine_dung_counts_moved":
    "Dung counts: a dung sample from each goat drenched 14 or more days ago, in her own numbered pot, to the lab for a worm egg count",
  "taskGen.quarantine_rescan_missed": "Vet: pregnancy scan of a goat not scanned yet: {tags}",
  "taskGen.quarantine_resample_first_dung":
    "Dung sample for the Johne's test (PCR) of a buck kept for breeding: {tags}",
  "taskGen.quarantine_kid_scours_vet":
    "Vet today: {tag}, a bought kid, is scouring: dung sample, coccidiostat and fluids at once",
  "taskGen.quarantine_kid_scours_vet_pen":
    "Vet today: {tag}, a bought kid, is scouring: dung sample, coccidiostat and fluids at once; two or more scour, so treat the pen",
  "taskGen.quarantine_kid_scours_vet_age_unknown":
    "Vet today: {tag} is scouring and her age is not known: ask her age first; a kid of 3 weeks to 6 months gets a dung sample, a coccidiostat and fluids at once",
  "taskGen.quarantine_scan_review_much_earlier":
    "Vet: a scan puts {tag} much earlier in pregnancy than her record or the arrival check: confirm the scan, or enter the right day",
  "taskGen.herd_test_sample_why": "Vet: sample from {tag} for {tests} ({why})",
  "taskGen.leave_pregnancy_pen": "{tag} is not pregnant after all: move her to the {bucket} pen",
  // Why a goat of the herd is sampled (title_args.reason_code).
  "quarantine.askReason.NOT_SURE": "the last scan was not sure",
  "quarantine.askReason.MISSED": "no sample was taken last time",
  "quarantine.askReason.UNREADABLE": "the last sample could not be read",
  "quarantine.askReason.VOIDED": "the last sample was another goat's, or was voided",
  "quarantine.askReason.ELISA_POSITIVE":
    "her Johne's blood test was positive; only the dung test confirms it",
  "quarantine.askReason.ELISA_POSITIVE_PCR_NEGATIVE":
    "her Johne's blood and dung tests disagree: both again",
  "quarantine.askReason.POOL_POSITIVE": "a pooled sample with her dung was positive",
  "quarantine.askReason.POOL_UNREADABLE": "a pooled sample with her dung could not be read",
  "quarantine.askReason.POOL_VOIDED": "a pooled sample with her dung was voided",
  "quarantine.askReason.SUSPECT_SIX_MONTHS": "a Johne's suspect, 6 months after her release",
  "quarantine.askReason.COHORT_RETEST": "she shared the shed with a brucellosis reactor",
  "quarantine.askReason.KEPT_FOR_BREEDING": "a bought buck kept for breeding",
  "quarantine.askReason.BEFORE_BREEDING":
    "a bought doe is bred only after a negative brucellosis test",
  "quarantine.askReason.AFTER_KIDDING":
    "the home herd's brucellosis test, 30 days after her kidding or loss",
  "quarantine.askReason.AFTER_A_MATING":
    "mated with a bought goat that had no negative brucellosis test",
  // The Duties page: a finished sample duty, the owner's skip, a repeat.
  "tasks.results": "Results",
  "tasks.skip.skinTreatmentHint":
    "Its repeat 14 days later goes too: ticks, lice or mange left alive will spread through the shed. Skip only if the goats were already treated, or the vet says so.",
  "tasks.recordTreatmentHintSkinRepeat":
    "On the due day dip 5 to 10 goats and watch them for a day; do the rest the next day. Record every goat it lists, then tap Done.",
  "tasks.recordOpensOn": "Not before {date}: the last treatment must be 14 days old.",
  "tasks.openGoat": "Open the goat",
  "tasks.openGoatHint": "Record what the vet found on the goat's page.",
  "tasks.recordPregnancy": "Record the pregnancy",
  "tasks.recordPregnancyHint": "The duty closes when her pregnancy is recorded.",
  // Forms that write straight to the server, and a quarantine list that changed while it was open.
  "common.needsConnection":
    "No signal: this form needs a connection. What you typed stays here; save it when the signal is back.",
  "quarantine.list.left": "No longer in this list: {tags}",
  "quarantine.list.joined": "New in this list: {tags}",
  "quarantine.list.typedKept":
    "What you typed for the others is kept. Check the list, then save again.",
  // Samples and results (/health/samples).
  "labTest.page.waitingTitle": "Waiting for the lab",
  "labTest.page.waitingDescription":
    "Every sample whose result is not in yet. Enter each result here when the laboratory answers.",
  "labTest.page.waitingNone": "Nothing is at the laboratory",
  "labTest.page.waitingNoneHint":
    "Samples appear here from the day they are taken until their result is entered.",
  "labTest.page.waitingCount": "Samples waiting: {count}",
  "labTest.page.quarantineBatches": "Batches in quarantine",
  "labTest.page.savedWaiting":
    "Saved. When the laboratory answers, enter each result under its sample below. This page opens again from Health, 'Waiting for the lab', or from the finished duty.",
  "labTest.page.leftSince": "(has left since)",
  "labTest.page.lateTitle": "Samples taken before a goat left",
  "labTest.page.lateHint":
    "The app closed these duties when the goat died or left. If a sample was taken before that, enter it here.",
  "labTest.page.lateBy": "taken by {date}",
  "labTest.page.lateOpen": "Enter a sample",
  "labTest.page.lateUntil":
    "The app closed this duty when the goat left. A sample taken by {date} can still be entered: tick her row.",
  "labTest.page.firstDay": "No goat is due yet: the first can be sampled on {date}.",
  "labTest.page.visitOn":
    "The day-30 visit of {date} was voided. Its samples and scans stand: answer its question again, for that day.",
  "labTest.page.beforeDrench": "Was this dung taken before the drench? *",
  "labTest.page.beforeDrenchHint":
    "This is the drench day. Only dung from before the drench tells which worms and flukes the goats came with.",
  "labTest.page.gestationQuestion":
    "Is {days} days right? Her record, the arrival check or another scan says she is much further on.",
  "labTest.page.gestationRight": "Yes, {days} days is right",
  "labTest.page.gestationUnconfirmed":
    "{tag}: the scan's {days} days is saved, but it changes none of her dates until it is confirmed. The vet is asked to check her records.",
  "labTest.page.eyelid": "Eyelid colour (FAMACHA, 1 to 5)",
  "labTest.page.eyelidInvalid": "A whole number from 1 (red) to 5 (white)",
  "labTest.page.bodyScore": "Body score (1 to 5)",
  "labTest.page.bodyScoreInvalid": "From 1 to 5, with at most one decimal (2.5)",
  "labTest.page.johnesPool": "Owner: one Johne's test for a pool of 2 to 5 goats",
  "labTest.page.johnesPoolHint":
    "Cheaper than one test each. If the pool is positive, each of its goats is then asked her own dung sample.",
  "labTest.page.johnesPoolTwo": "Tick at least 2 goats, or none",
  "labTest.page.inJohnesPool": "(in the owner's pool)",
  // The batch page (/health/quarantine/{batch}).
  "quarantine.finding.LATE_PREGNANT": "Looks late in pregnancy",
  "quarantine.batch.lookStands":
    "No PPR vaccine and no levamisole until the vet says how far on she is, or clears this look",
  "quarantine.batch.clearLook": "The look was wrong",
  "quarantine.batch.clearLookHint":
    "The vet saw her: she is not late in pregnancy. Give the vet's reference.",
  "quarantine.batch.leftOn": "left on {date}",
  "quarantine.batch.johnesSuspect": "Johne's suspect: both tests again 6 months after her release",
  "quarantine.batch.pregnantDay": "Pregnant, day {days} by an estimate",
  "quarantine.batch.pregnant": "Pregnant, by an estimate",
  "quarantine.batch.howFarOn": "How far on is she?",
  "quarantine.batch.estimateWrong": "The estimate was wrong",
  "quarantine.batch.visitScores": "Day-30 visit: eyelid colour {famacha}, body score {bcs}",
  "quarantine.batch.enterResult": "Enter result",
  "quarantine.batch.pooledSamples": "Pooled dung samples",
  "quarantine.batch.recordCorrected": "Enter the corrected arrival check",
  "quarantine.batch.voidArrivalHint":
    "Everything this check found is taken back with it. Then enter the corrected check: its values are filled in, and only what really changed asks new work.",
  "quarantine.inspection.voidVisitHint":
    "Only the answer whether the males were apart is taken back. The blood and scans of that day stand, and the visit's duty opens again for the answer.",
  "quarantine.leaveOut.open": "Leave goats out",
  "quarantine.leaveOut.title": "Leave goats out of this treatment",
  "quarantine.leaveOut.goats": "Which goats? *",
  "quarantine.leaveOut.reason": "Why? (too young for the drug's label, the vet's word) *",
  "quarantine.leaveOut.againOn": "Ask again on (may stay empty)",
  "quarantine.leaveOut.againHint":
    "They get a duty of their own on that day; the others' Done does not wait for them.",
  "quarantine.leaveOut.neverHint": "No day: they are not treated for this finding.",
  "quarantine.leaveOut.save": "Leave out",
  "quarantine.leaveOut.saved": "Left out, with the reason",
  "quarantine.leaveOut.out": "{tag} left out: {reason}",
  "quarantine.leaveOut.putOff": "{tag} put off to {date}: {reason}",
  "quarantine.estimate.stageTitle": "How far on is {tag}?",
  "quarantine.estimate.stageHint":
    "The vet's own look or scan. Her kidding day, her vaccines before kidding and her pen follow it.",
  "quarantine.estimate.wrongTitle": "{tag} is not pregnant",
  "quarantine.estimate.wrongHint":
    "The estimate is closed. No pregnancy loss is recorded, so nobody looks for an abortion. If she lost her kids, record the loss on the Breeding page instead.",
  "quarantine.estimate.days": "Days pregnant on that day *",
  "quarantine.estimate.recordSays": "Her record says day {days} today.",
  "quarantine.estimate.seenOn": "The day the vet saw her *",
  "quarantine.estimate.reason": "What the vet saw *",
  "quarantine.estimate.save": "Save the correction",
  "quarantine.estimate.saved": "Her pregnancy record is corrected",
  // The arrival check.
  "quarantine.arrival.fromVoided":
    "Correcting the arrival check of {date}: every value it had is filled in. Change only what was wrong.",
  "quarantine.arrival.leftSince": "Left the shed since that day",
  "quarantine.arrival.leftSinceHint":
    "You may enter a goat that was there that day, never must. What was found on her before stays on record.",
  "quarantine.arrival.footbathDuty": "The crew gets a duty: the footbath tomorrow morning.",
  "quarantine.arrival.sexesApartDuty":
    "Each male of 4 months or more in the shed with females gets a duty today: pen him apart.",
  "health.review.notListedFirstDrenchRecent":
    "{tag}: had her first four drugs on {date}, under 14 days ago; her own worm count decides if she is drenched again",
  "health.review.notListedBakridHold":
    "{tag}: kept for Bakrid and no fluke eggs were found, so he is left out of this drench given to be safe (it would keep him from sale)",
  // The health record: a shed treatment opened from its duty, and a repeat within 14 days.
  "health.review.treatedToday": "Treated today",
  "health.form.earlyRepeatTitle": "Too soon for the same kind of medicine",
  "health.form.earlyRepeatRow": "{tags}: last given {last}; give it again from {next}",
  // The void dialog: what the quarantine asks for again.
  "quarantine.void.askAgain": "Ask for this again",
  "quarantine.void.askAgainHint":
    "Untick it if she does not need the treatment after all. It is then not asked again, unless something new is found.",
  "quarantine.void.asks": "The quarantine asks for:",
  "quarantine.void.ask": "{duty} — {tags}, on {date}",
  "quarantine.void.askNamed": "{duty}, on {date}",
  // The pregnancy and the service forms.
  "breeding.pregnancy.confirmedByLabel": "Who says how far on she is?",
  "breeding.pregnancy.confirmedBy.SELLER_WORD": "The seller",
  "breeding.pregnancy.confirmedBy.VET": "The vet, who examined her",
  "breeding.pregnancy.confirmedBy.SCAN": "A scan",
  "breeding.pregnancy.confirmedByHint":
    "The seller's word sets her dates, but a doe that looked late in pregnancy at the arrival check still waits for the vet or a scan.",
  "breeding.pregnancy.validation.confirmedBy":
    "She looked late in pregnancy at the arrival check: say whose word this is",
  "breeding.form.alreadyHappened":
    "This mating already happened and nobody chose it (a male got loose)",
  "breeding.form.alreadyHappenedHint":
    "Owner only. Pick the two goats as they were: any female, any male. Neither becomes fit for breeding by it; both are asked for a brucellosis blood test.",
  // Refusals (lib/server-error-phrases.ts), each saying what to do instead.
  "quarantine.bar.BRUCELLOSIS_PENDING":
    "her brucellosis blood test is not finished: wait for its result",
  "quarantine.bar.GROUP_BRUCELLOSIS":
    "she shared the quarantine shed with a goat whose brucellosis test is open or positive: breed her after that goat is cleared, or after her own blood test 30 days later is negative",
  "quarantine.bar.JOHNES_PENDING": "her Johne's test is not finished: wait for its result",
  "serverErrors.cullRefused":
    "{tag} may not leave the farm alive now: {why}. Send her to a licensed slaughterhouse and give its reference, or record her dead or put down",
  "serverErrors.cullRefused.BRUCELLOSIS_PENDING": "her brucellosis blood test is not finished",
  "serverErrors.cullRefused.GROUP_BRUCELLOSIS":
    "she shared the quarantine shed with a goat whose brucellosis test is open or positive ({mates})",
  "serverErrors.cullRefused.JOHNES_PENDING": "her Johne's test is not finished",
  "serverErrors.cullRefused.PREGNANT": "she is pregnant and only meat may be made of her",
  "serverErrors.cullRefused.KID_UNDER_3_MONTHS":
    "she has a kid under 3 months and only meat may be made of her",
  "serverErrors.cullRefused.OWN_AGE_UNDER_3_MONTHS": "she is under 3 months old",
  "serverErrors.cullRefused.AGE_UNKNOWN": "her age is not known and only meat may be made of her",
  "serverErrors.cullRefused.POSSIBLY_PREGNANT":
    "she may be pregnant and only meat may be made of her",
  "serverErrors.recentTreatment":
    "{tags}: treated with the same kind of medicine less than 14 days ago. Give it again from {next}, or tick that the vet ordered it",
  "serverErrors.sampleListChanged":
    "This duty no longer asks a sample of {tags} on that day: check the list again",
  "serverErrors.poolBeforeDrenchRequired":
    "Say whether the pooled dung was taken before the drench",
  "serverErrors.quarantineListChanged":
    "The goats in the quarantine shed changed while this form was open. The list is read again below",
  "serverErrors.skipNever.TEST":
    "A brucellosis or Johne's test is never skipped: take the sample, or mark the goat 'no sample today' on its form with the reason",
  "serverErrors.skipNever.CLEARANCE":
    "The vet's look is never skipped: the vet clears the finding with a reference on the goat's quarantine page",
  "serverErrors.skipNever.REPORT":
    "This written report is never skipped: send it, then mark the duty done",
  "serverErrors.skipOwnerOnly": "Only the owner skips a quarantine duty, with a reason",
  "serverErrors.cullNotPriced":
    "{tag} left the quarantine as a plain cull: no price can be put on it now. A goat that leaves for money during the 45 days is recorded with its price and buyer, or its licensed slaughterhouse and reference, on the day it leaves",
  // The arrival check's notes.
  "quarantine.arrival.batchNote": "Note about the whole batch",
  "quarantine.batch.arrivalNote": "Arrival note: {note}",
  "quarantine.batch.clearedOnDay": "The day the vet saw her (empty: today)",
  // A single bought male: what he was bought for (R44).
  "animals.create.forBreeding": "Bought as a breeding buck, to keep",
  "animals.create.forBreedingHint":
    "His brucellosis and Johne's tests are then planned from his first day in quarantine",
  "purchases.detail.quarantinePage": "Open this batch's quarantine page",
  "animalDetail.johnesSuspect":
    "Johne's suspect: her blood test was positive and her dung test negative. Both tests again 6 months after her release",
} as const;

export type MessageKey = keyof typeof en;
export default en;
