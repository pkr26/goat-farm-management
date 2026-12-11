/**
 * The second factor of an identity operation (security-04, be-auth-api-2).
 *
 * On an account whose two-factor is on, changing the password, deleting the
 * account and transferring a farm also need a code: the current 6-digit code
 * from the authenticator app, or one unused recovery code (XXXXX-XXXXX). The
 * shape is the login challenge's (backend schemas/auth.py StepUpCode); the
 * server answers 400 with reason SECOND_FACTOR_REQUIRED when the code is
 * missing, and the dialogs then show their code field even if the signed-in
 * user's two-factor state was stale.
 */

export const STEP_UP_CODE_PATTERN = /^([0-9]{6}|[A-Za-z0-9]{5}-[A-Za-z0-9]{5})$/;

/** The typed code, trimmed, when it has the server's shape; null otherwise. */
export function stepUpCode(raw: string): string | null {
  const code = raw.trim();
  return STEP_UP_CODE_PATTERN.test(code) ? code : null;
}
