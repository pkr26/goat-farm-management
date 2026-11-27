/**
 * The app's one toast entry point (UI-068). Everything else imports `toast`
 * from here; ESLint forbids importing "sonner" anywhere but this file and the
 * Toaster in components/ui/sonner.tsx.
 *
 * It is sonner's `toast` with one change: an error stays on screen until the
 * person closes it, and carries a close button. Sonner's 4 s lifetime pauses
 * only on mouse hover, so on a tablet a failed save vanished before a worker
 * could read it (WCAG 2.2 SC 2.2.1 Timing Adjustable). Success and info
 * toasts keep sonner's default lifetime.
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
 */

import { toast as sonnerToast, type ExternalToast, type ToastT } from "sonner";

type ToastMessage = Parameters<typeof sonnerToast.error>[0];
type ToastId = string | number;

/** What an error toast gets unless its caller says otherwise. */
export const ERROR_TOAST_DEFAULTS = {
  duration: Number.POSITIVE_INFINITY,
  closeButton: true,
} as const satisfies ExternalToast;

/** The open plain-text errors: what each says, mapped to its toast's id. */
const openErrors = new Map<string, ToastId>();
/**
 * Errors raised in the current task that the Toaster has not drawn yet. The
 * Toaster adds a toast on a zero-delay timer; one queued after that call runs
 * after it (equal delays run in order), so it marks the toast as drawn.
 */
const undrawn = new Set<ToastId>();
let occurrence = 0;

/** What makes two errors the same failure, or null when this one never folds. */
function foldKey(message: ToastMessage, data: ExternalToast | undefined): string | null {
  if (typeof message !== "string") return null;
  if (data?.id !== undefined || data?.action !== undefined || data?.cancel !== undefined) return null;
  const description = data?.description;
  if (description !== undefined && typeof description !== "string") return null;
  return JSON.stringify([message, description ?? null]);
}

function forget(key: string, id: ToastId): void {
  // A late callback from an earlier occurrence must not drop a newer one.
  if (openErrors.get(key) === id) openErrors.delete(key);
}

/** Whether this toast is the newest one still open, so the front of the stack. */
function isNewest(id: ToastId): boolean {
  return sonnerToast.getToasts().at(-1)?.id === id;
}

function error(message: ToastMessage, data?: ExternalToast): ToastId {
  const key = foldKey(message, data);
  if (key === null) return sonnerToast.error(message, { ...ERROR_TOAST_DEFAULTS, ...data });

  const open = openErrors.get(key);
  const folds = open !== undefined && undrawn.has(open) && isNewest(open);
  // The copy already on screen leaves; the repeat enters at the front.
  if (open !== undefined && !folds) dismiss(open);
  const id = folds ? open : `error:${++occurrence}`;
  openErrors.set(key, id);
  const raised = sonnerToast.error(message, {
    ...ERROR_TOAST_DEFAULTS,
    ...data,
    id,
    onDismiss: (item: ToastT) => {
      forget(key, id);
      data?.onDismiss?.(item);
    },
    onAutoClose: (item: ToastT) => {
      forget(key, id);
      data?.onAutoClose?.(item);
    },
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
  } else {
    for (const [key, open] of openErrors) if (open === id) openErrors.delete(key);
  }
  return sonnerToast.dismiss(id);
}

/** sonner's `toast`, with persistent, closable error toasts. */
export const toast: typeof sonnerToast = Object.assign(
  (...args: Parameters<typeof sonnerToast>) => sonnerToast(...args),
  sonnerToast,
  { error, dismiss },
);
