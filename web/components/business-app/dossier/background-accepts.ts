"use client";

import type { TFunction } from "i18next";
import { useSyncExternalStore } from "react";
import type { BusinessDossier } from "@/lib/business-dossier";
import { browserAuthGeneration } from "@/lib/browser-auth-generation";
import { getChosenGrant, subscribeChosenGrant } from "@/lib/business-grant";
import { referenceCode } from "@/lib/failure-screen";
import { showGone, type GoneAnswer } from "../foundation/toast-outcomes";

/**
 * Aceptar y siguiente moves on at once; the approval it sent finishes here, outside the record it left. Nothing in
 * this store is a status: a row and its chip show only what the server lists. It holds an approval still out, so
 * the record cannot be accepted twice, and one the server did not record, so the person hears of it and can go back.
 */
export type BackgroundAccept = Readonly<{
  /** The browser session and Business it was sent in: another person or Business never sees it. */
  session: number;
  grant: string | null;
  draftId: string;
  /** Null when this review went to a draft directly, not to the original upload. */
  receiptId: string | null;
  title: string;
  /** Null while the approval is out; otherwise the existing line that says why it did not record. */
  failure: null | { text: "business.dossier.approval_failed" | "business.dossier.outcome_unknown"; reference?: string };
}>;

let accepts: readonly BackgroundAccept[] = [];
const listeners = new Set<() => void>();
function publish(next: readonly BackgroundAccept[]) {
  accepts = next;
  listeners.forEach((listener) => listener());
}
const subscribe = (listener: () => void) => {
  listeners.add(listener);
  const grant = subscribeChosenGrant(listener);
  return () => {
    listeners.delete(listener);
    grant();
  };
};

const here = (accept: BackgroundAccept) => accept.session === browserAuthGeneration() && accept.grant === getChosenGrant();

/** The approval the store holds for a record of the chosen Business, or none. */
function held(draftId: string): BackgroundAccept | undefined {
  return accepts.find((accept) => accept.draftId === draftId && here(accept));
}

/** True while an approval this tab sent for the record is still out. */
export function acceptStillOut(draftId: string | null | undefined): boolean {
  return Boolean(draftId) && held(draftId!)?.failure === null;
}

/**
 * Sends an approval whose record the person already left. `settled` runs after any answer, so the lists ask the
 * server again whatever it said, with the recorded dossier when the server recorded it.
 */
export function acceptInBackground(
  record: Pick<BackgroundAccept, "draftId" | "receiptId" | "title">,
  approve: () => Promise<BusinessDossier>,
  settled: (recorded: BusinessDossier | null, goneHere?: boolean) => void,
  isDeleted: (error: unknown) => Promise<GoneAnswer | null>,
  t: TFunction,
): void {
  const accept: BackgroundAccept = { ...record, session: browserAuthGeneration(), grant: getChosenGrant(), failure: null };
  publish([...accepts.filter((item) => item.draftId !== record.draftId), accept]);
  const fail = (failure: NonNullable<BackgroundAccept["failure"]>) => publish(accepts.map((item) => (item === accept ? { ...item, failure } : item)));
  approve().then(
    (answer) => {
      const status = answer.approval_result?.status;
      if (status === "recorded") publish(accepts.filter((item) => item !== accept));
      else fail({ text: status === "failed" ? "business.dossier.approval_failed" : "business.dossier.outcome_unknown" });
      settled(status === "recorded" ? answer : null);
    },
    async (error: unknown) => {
      const deleted = await isDeleted(error);
      if (deleted) {
        publish(accepts.filter((item) => item !== accept));
        const goneHere = here(accept);
        if (goneHere) showGone(t, "document", deleted);
        return settled(null, goneHere);
      }
      const status = (error as { status?: number }).status;
      fail({ text: status && status >= 400 && status < 500 ? "business.dossier.approval_failed" : "business.dossier.outcome_unknown", reference: referenceCode(error) });
      settled(null);
    },
  );
}

/** The record is open again: its own dossier says where it stands, so its failure line goes. */
export function forgetBackgroundAccept(draftId: string): void {
  const accept = held(draftId);
  if (accept?.failure) publish(accepts.filter((item) => item !== accept));
}

/** True while an approval this tab sent for the record is still out, kept current as it answers. */
export function useAcceptOut(draftId: string): boolean {
  return useSyncExternalStore(subscribe, () => acceptStillOut(draftId), () => false);
}

const snapshot = () => accepts;
/** The approvals of the chosen Business that did not record, oldest first. */
export function useAcceptFailures(): readonly BackgroundAccept[] {
  const all = useSyncExternalStore(subscribe, snapshot, snapshot);
  // Choosing another Business shows its lines, though the store itself did not change.
  useSyncExternalStore(subscribeChosenGrant, getChosenGrant, () => null);
  return all.filter((accept) => accept.failure !== null && here(accept));
}

/** For tests: nothing from an earlier mount stays. */
export function clearBackgroundAccepts(): void {
  if (accepts.length) publish([]);
}
