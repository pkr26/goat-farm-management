/**
 * The app's one toast entry point (UI-068). Everything else imports `toast`
 * from here; ESLint forbids importing "sonner" anywhere but this file and the
 * Toaster in components/ui/sonner.tsx.
 *
 * It is sonner's `toast` with two changes. First, an error stays on screen
 * until the person closes it (or the action it reports on works, below), and
 * carries a close button. Sonner's 4 s lifetime pauses only on mouse hover,
 * so on a tablet a failed save vanished before a worker could read it (WCAG
 * 2.2 SC 2.2.1 Timing Adjustable). Success and info toasts keep sonner's
 * default lifetime.
 *
 * Because errors now persist, the same failure raised again while its toast
 * is still OPEN replaces that toast instead of stacking a copy the person
 * would have to close twice. It replaces, it does not update in place:
 * sonner keeps an updated toast where it sits in the stack, and shows only
 * the front toast's content (the older ones behind it are hidden, and past
 * the third entirely), while its live region announces only an added toast. A
 * repeat after a newer toast (a success on the next duty, another failure)
 * would update a copy nobody can see or hear, and the screen would still
 * read "Marked done." after the refused tap. So the open copy is closed and
 * the repeat enters at the front under a fresh id, as every failure did
 * before errors persisted. The one exception is a repeat raised before the
 * Toaster has drawn the first (two queries failing in the same moment):
 * nothing has been shown or announced yet, so while that copy is still the
 * newest toast the repeat folds into it and appears and is announced once.
 *
 * The fold must never reach a toast that is closing: sonner keeps every id
 * it has seen and lets a closed toast play a 200 ms exit (two animation
 * frames more after `toast.dismiss`), and an update with that id lands on
 * the leaving toast and vanishes with it. So the wrapper remembers which
 * errors are open, forgets one the moment it starts to close (close button,
 * swipe, an auto-close the caller asked for, a replacing repeat, or
 * `toast.dismiss`), and gives every new occurrence a fresh id. A replaced
 * copy closes like any other, so its caller's `onDismiss` runs.
 *
 * Only a plain failure folds: text, with no description or a text one that
 * also matches, and no action or cancel button (those close the toast
 * without telling the wrapper). A caller that passes its own `id` keeps it
 * and its own update semantics. `toast.promise` is unchanged and is not used
 * in the app.
 *
 * Second, a failure the person has since put right closes by itself
 * (ui-bug-02-fu).
 * An error stays until closed, and one Toaster serves every route, so a
 * failed save that the next try saved still read "Something went wrong" long
 * after the 4 s confirmation had gone; on the feeding page that sent people to
 * enter the feed again, and the server recorded it twice. A save surface
 * therefore names the action a toast reports on with an app-only `scope`
 * (`task:7`, `feeding:entry:12`). A success, info, warning or plain toast of
 * scope S first closes every open error of scope S, through `dismiss` below,
 * so each one's `onDismiss` runs once and the wrapper stops tracking it, and
 * then shows itself. Errors without a scope, or of another scope, stay: Done
 * on duty 8 never closes duty 7's refusal. The scope is part of the fold key,
 * so the same sentence from two actions stays two toasts, each closing on its
 * own. `scope` is removed before sonner sees the options.
 */

import { useMemo } from "react";
import { toast as sonnerToast, type ExternalToast, type ToastT } from "sonner";

type ToastMessage = Parameters<typeof sonnerToast.error>[0];
type ToastId = string | number;

/** sonner's options, plus the app-only action scope sonner never sees. */
export type AppToastOptions = ExternalToast & {
  /**
   * The action this toast reports on (`task:7`, `feeding:entry:12`). An
   * error remembers it; a success, info, warning or plain toast of the same
   * scope closes that error first. Leave it out where no later toast can
   * tell that the failure was put right. A dialog that records a new row on
   * every save names the entry it holds, never the dialog itself
   * (`useDraftScope` in lib/draft-scope.ts): another entry's success must not
   * close the failure of one that was never recorded.
   */
  scope?: string;
};

type ShowToast = (message: ToastMessage, data?: AppToastOptions) => ToastId;

/** The app's `toast`: sonner's, with persistent errors and action scopes. */
export type AppToast = ShowToast &
  Omit<typeof sonnerToast, "success" | "info" | "warning" | "error" | "message" | "dismiss"> & {
    success: ShowToast;
    info: ShowToast;
    warning: ShowToast;
    error: ShowToast;
    message: ShowToast;
    dismiss: (id?: ToastId) => ToastId;
  };

/** What an error toast gets unless its caller says otherwise. */
export const ERROR_TOAST_DEFAULTS = {
  duration: Number.POSITIVE_INFINITY,
  closeButton: true,
} as const satisfies ExternalToast;

/** The open plain-text errors: what each says, mapped to its toast's id. */
const openErrors = new Map<string, ToastId>();
/**
 * The open errors raised with a scope, mapped to it. This is the wrapper's
 * own record: sonner's `getToasts()` is not the list of toasts on screen,
 * because a toast closed by `toast.dismiss()` with no id stays in it for good
 * (only a close by id, or the Toaster unmounting a toast it did not mark
 * closed, takes one out).
 */
const errorScopes = new Map<ToastId, string>();
/**
 * Errors raised in the current task that the Toaster has not drawn yet. The
 * Toaster adds a toast on a zero-delay timer; one queued after that call runs
 * after it (equal delays run in order), so it marks the toast as drawn.
 */
const undrawn = new Set<ToastId>();
let occurrence = 0;

/** The caller's options without the app-only scope, and the scope. */
function splitScope(data: AppToastOptions | undefined): [string | undefined, ExternalToast | undefined] {
  if (data === undefined || !("scope" in data)) return [undefined, data];
  const { scope, ...options } = data;
  return [scope === "" ? undefined : scope, options];
}

/** What makes two errors the same failure, or null when this one never folds. */
function foldKey(
  message: ToastMessage,
  data: ExternalToast | undefined,
  scope: string | undefined,
): string | null {
  if (typeof message !== "string") return null;
  if (data?.id !== undefined || data?.action !== undefined || data?.cancel !== undefined) return null;
  const description = data?.description;
  if (description !== undefined && typeof description !== "string") return null;
  return JSON.stringify([message, description ?? null, scope ?? null]);
}

function forget(key: string, id: ToastId): void {
  // A late callback from an earlier occurrence must not drop a newer one.
  if (openErrors.get(key) === id) openErrors.delete(key);
}

function forgetScope(id: ToastId, scope: string): void {
  if (errorScopes.get(id) === scope) errorScopes.delete(id);
}

/** Remembers which action an open error reports on (or that it has none). */
function trackScope(id: ToastId, scope: string | undefined): void {
  if (scope === undefined) errorScopes.delete(id);
  else errorScopes.set(id, scope);
}

/** The caller's close callbacks, wrapped so the wrapper forgets the toast too. */
function closing(
  data: ExternalToast | undefined,
  forgetToast: (item: ToastT) => void,
): Pick<ExternalToast, "onDismiss" | "onAutoClose"> {
  return {
    onDismiss: (item: ToastT) => {
      forgetToast(item);
      data?.onDismiss?.(item);
    },
    onAutoClose: (item: ToastT) => {
      forgetToast(item);
      data?.onAutoClose?.(item);
    },
  };
}

/** Whether this toast is the newest one still open, so the front of the stack. */
function isNewest(id: ToastId): boolean {
  return sonnerToast.getToasts().at(-1)?.id === id;
}

function error(message: ToastMessage, data?: AppToastOptions): ToastId {
  const [scope, options] = splitScope(data);
  const key = foldKey(message, options, scope);
  if (key === null) {
    if (scope === undefined) {
      const raised = sonnerToast.error(message, { ...ERROR_TOAST_DEFAULTS, ...options });
      // A caller's own id may have carried a scope before.
      errorScopes.delete(raised);
      return raised;
    }
    const raised = sonnerToast.error(message, {
      ...ERROR_TOAST_DEFAULTS,
      ...options,
      ...closing(options, (item) => forgetScope(item.id, scope)),
    });
    trackScope(raised, scope);
    return raised;
  }

  const open = openErrors.get(key);
  const folds = open !== undefined && undrawn.has(open) && isNewest(open);
  // The copy already on screen leaves; the repeat enters at the front.
  if (open !== undefined && !folds) dismiss(open);
  const id = folds ? open : `error:${++occurrence}`;
  openErrors.set(key, id);
  trackScope(id, scope);
  const raised = sonnerToast.error(message, {
    ...ERROR_TOAST_DEFAULTS,
    ...options,
    id,
    ...closing(options, () => {
      forget(key, id);
      if (scope !== undefined) forgetScope(id, scope);
    }),
  });
  if (!folds) {
    // Queued after the Toaster's own add timer, so it runs once the toast is drawn.
    undrawn.add(id);
    setTimeout(() => undrawn.delete(id), 0);
  }
  return raised;
}

function dismiss(id?: ToastId): ToastId {
  // sonner closes every toast for a missing (or empty) id.
  if (id === undefined || id === "" || id === 0) {
    openErrors.clear();
    errorScopes.clear();
  } else {
    for (const [key, open] of openErrors) if (open === id) openErrors.delete(key);
    errorScopes.delete(id);
  }
  return sonnerToast.dismiss(id);
}

/** Closes every open error raised with this scope: its action has since worked. */
function resolveScope(scope: string | undefined): void {
  if (scope === undefined) return;
  for (const [id, open] of errorScopes) if (open === scope) dismiss(id);
}

/** A non-error tone: it settles its scope's open errors, then shows itself. */
function settling(show: (message: ToastMessage, data?: ExternalToast) => ToastId): ShowToast {
  return (message, data) => {
    const [scope, options] = splitScope(data);
    resolveScope(scope);
    return options === undefined ? show(message) : show(message, options);
  };
}

/** sonner's `toast`, with persistent, closable error toasts and action scopes. */
export const toast: AppToast = Object.assign(
  settling((message, data) => sonnerToast(message as Parameters<typeof sonnerToast>[0], data)),
  sonnerToast,
  {
    success: settling(sonnerToast.success),
    info: settling(sonnerToast.info),
    warning: settling(sonnerToast.warning),
    message: settling(sonnerToast.message),
    error,
    dismiss,
  },
);

/**
 * The toasts of one action (`useActionToast(\`task:${task.id}\`)`): its
 * failure stays until closed or until the same action succeeds, whichever
 * comes first.
 */
export function useActionToast(scope: string): {
  error: (message: ToastMessage, data?: ExternalToast) => ToastId;
  success: (message: ToastMessage, data?: ExternalToast) => ToastId;
} {
  return useMemo(
    () => ({
      error: (message, data) => toast.error(message, { ...data, scope }),
      success: (message, data) => toast.success(message, { ...data, scope }),
    }),
    [scope],
  );
}
