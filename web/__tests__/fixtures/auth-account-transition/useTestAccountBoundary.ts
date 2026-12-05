import { useContext, useLayoutEffect, useRef, useState } from "react";
import { SessionRecoveryContext, useSessionRecoveryState } from "@/components/status/session-recovery-context";
import { createSessionRecovery } from "@/lib/session-recovery";

/** Observe a workspace read and its lifetime through the same recovery owner as BusinessApp. */
export function useTestAccountBoundary(
  userId: string | null,
  onRetired: () => void,
) {
  const shared = useContext(SessionRecoveryContext);
  const [standalone] = useState(() => createSessionRecovery({ initialOwner: userId }));
  const recovery = shared ?? standalone;
  const state = useSessionRecoveryState(recovery, !shared);
  const [read] = useState(() => new AbortController());
  const report = useRef(onRetired);
  useLayoutEffect(() => { report.current = onRetired; }, [onRetired]);
  useLayoutEffect(() => {
    const unsubscribe = recovery.onRetire(() => {
      read.abort();
      report.current();
    });
    return () => { unsubscribe(); read.abort(); };
  }, [recovery, read]);
  return {
    expired: state.kind !== "same-owner",
    signal: read.signal,
    invalidate: () => { if (!read.signal.aborted) recovery.recheckAfterMismatch(); },
    recovery,
  };
}
