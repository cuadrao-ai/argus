"use client";

import { useCallback, useEffect, useState } from "react";
import { classifyFailure } from "@/lib/failure-screen";
import { emailDeliveriesNeedRefresh, type BusinessEmailDelivery } from "@/lib/business-email";
import type { BusinessDataSource } from "./business-data";
import { loadFailure, type LoadFailure } from "./bandeja-sources";

export const POLL_MS = 5000;
export const POLLS = 6;

export type EmailDeliveries = Readonly<{
  /** Newest first as the server lists them; null until the first answer for this business. */
  items: BusinessEmailDelivery[] | null;
  /** The last ask failed; rows from an earlier answer stay. */
  failure: LoadFailure | null;
  refreshing: boolean;
  /** Emails were still moving after the short poll; a refresh asks again. */
  stalled: boolean;
  refresh: () => void;
}>;

const NO_EMAILS: BusinessEmailDelivery[] = [];

type Loaded = { key: string | null; items: BusinessEmailDelivery[] | null; failure: LoadFailure | null };

/**
 * The received emails, loaded with the workspace's records so the Bandeja
 * rows, every count and the Negocio history read one list. While an email is
 * still moving it polls a few times, then waits for a refresh. `receiving` is
 * the workspace's answer for this Business, null until it arrives: nothing is
 * asked before it, and off is an empty list that is never asked for.
 */
export function useEmailDeliveries({ source, enabled, receiving, revision, businessKey, onAnswered }: { source: BusinessDataSource; enabled: boolean; receiving: boolean | null; revision: number; businessKey: string | null; onAnswered?: (revision: number, ok: boolean) => void }): EmailDeliveries {
  const [loaded, setLoaded] = useState<Loaded>({ key: businessKey, items: null, failure: null });
  const [attempt, setAttempt] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const [stalled, setStalled] = useState(false);
  useEffect(() => {
    if (!enabled || receiving === null) return undefined;
    if (!receiving) {
      onAnswered?.(revision, true);
      return undefined;
    }
    let current = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let polls = 0;
    setStalled(false);
    setRefreshing(true);
    const load = async () => {
      try {
        const items = await source.emailDeliveries();
        if (!current) return;
        setLoaded({ key: businessKey, items, failure: null });
        onAnswered?.(revision, true);
        if (!emailDeliveriesNeedRefresh(items)) return;
        if (polls++ < POLLS) timer = setTimeout(() => void load(), POLL_MS);
        else setStalled(true);
      } catch (error) {
        if (!current) return;
        const failure = loadFailure(error);
        const kind = classifyFailure(error);
        const refused = failure.refused || kind === "session_ended" || kind === "closed" || kind === "removed" || kind === "business_closed";
        setLoaded((value) => ({
          key: businessKey, items: refused ? NO_EMAILS : value.key === businessKey ? value.items : null,
          failure: refused ? { ...failure, refused: true } : failure,
        }));
        onAnswered?.(revision, false);
      } finally {
        if (current) setRefreshing(false);
      }
    };
    void load();
    return () => { current = false; clearTimeout(timer); };
  }, [source, enabled, receiving, revision, businessKey, attempt, onAnswered]);
  const refresh = useCallback(() => setAttempt((value) => value + 1), []);
  if (receiving === false) return { items: NO_EMAILS, failure: null, refreshing: false, stalled: false, refresh };
  const mine = loaded.key === businessKey;
  return { items: mine ? loaded.items : null, failure: mine ? loaded.failure : null, refreshing, stalled, refresh };
}
