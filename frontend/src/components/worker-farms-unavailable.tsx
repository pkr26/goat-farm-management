"use client";

/**
 * security-11 on the shed tablet: the worker (or the setting-up manager) is
 * signed in, but the farm list could not be read right after the sign-in or
 * a reload (patchy 4G, the server restarting, a busy server). The session is
 * kept, so the tablet says the farm did not load and offers Retry, instead of
 * signing the worker out, which also deleted the offline duty list.
 *
 * The duty board (/worker) and the PIN door (/worker/login) show the panel;
 * the setup's farm choice uses the retry alone, with its own words.
 */

import { WifiOff } from "lucide-react";
import { useCallback, type ReactNode } from "react";

import { ErrorState } from "@/components/error-state";
import { authSessionEpochValue, currentRequestScope } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useT } from "@/lib/i18n";
import { readTabletFarmId } from "@/lib/tablet-farm";
import { useSingleFlight } from "@/lib/use-single-flight";

/** Read the farm list again. Once it loads, a pinned tablet opens its own
 * farm when the list has it, as a PIN sign-in does: the reload's remembered
 * choice may be another account's farm. A failure leaves the state as it was
 * (still unavailable), for the next Retry. */
export function useTabletFarmsRetry() {
  const { refreshFarms, getFarms, selectFarm } = useAuth();
  const flight = useSingleFlight();
  const { run } = flight;
  const retry = useCallback(async () => {
    await run(async () => {
      const epoch = authSessionEpochValue();
      try {
        await refreshFarms();
      } catch {
        return;
      }
      // A sign-out or another sign-in during the read owns the farm choice.
      if (authSessionEpochValue() !== epoch) return;
      const pinnedId = readTabletFarmId();
      const pinned = pinnedId === null ? undefined : getFarms().find((farm) => farm.id === pinnedId);
      if (pinned !== undefined && currentRequestScope()?.farmScope !== String(pinned.id)) {
        selectFarm(pinned.id, pinned.timezone);
      }
    });
  }, [run, refreshFarms, getFarms, selectFarm]);
  return { retry, retrying: flight.pending };
}

/** The tablet's "the farm did not load" panel, with its large Retry.
 * `children` are extra actions (the PIN door's End shift). */
export function WorkerFarmsUnavailable({ children }: { children?: ReactNode }) {
  const t = useT();
  const { retry, retrying } = useTabletFarmsRetry();
  return (
    <div data-testid="worker-farms-unavailable">
      <ErrorState
        icon={WifiOff}
        title={t("worker.farmUnavailable.title")}
        description={t("worker.farmUnavailable.description")}
        onRetry={() => void retry()}
        retryDisabled={retrying}
        retryLabel={retrying ? t("common.loading") : undefined}
        retrySize="large"
      >
        {children}
      </ErrorState>
    </div>
  );
}
