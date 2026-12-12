"use client";

/**
 * useCapabilities(): what this server has switched off, and its tablet PIN
 * length (ui-bug-09), from the permissions query.
 *
 * A component that already holds its page's usePermissions() result reads
 * `perms.capabilities` instead: a second observer of the same query would
 * refetch a stale answer on mount (see PermissionGate).
 */

import type { Capabilities } from "@/lib/capabilities";
import { usePermissions, type PermissionsOptions } from "@/lib/use-permissions";

export type CapabilitiesState = Readonly<Capabilities> & {
  /** The permissions read is still on its way. Until it answers every
   * feature reads as off (and stays so after a failed read). */
  loading: boolean;
};

export function useCapabilities(options: PermissionsOptions = {}): CapabilitiesState {
  const perms = usePermissions(options);
  return { ...perms.capabilities, loading: perms.loading && !perms.answered };
}
