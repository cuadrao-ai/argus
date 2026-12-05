"use client";

import { createContext, useContext } from "react";

/**
 * What a save changed on the server, named by the reads that show it. A save names only these, so what it never
 * touches (the Business, its directory, its emails, its address) is not asked again; `reload` is for those.
 * - lists: the Bandeja and Registros rows and their counts, through the one change check.
 * - totals: the period totals.
 * - record: the open record's own read.
 * - notes: the typed notes, kept and deleted.
 * - setup: Inicio's setup steps.
 * - channels: the workspace answer's receiving channels.
 */
export type WorkspaceChange = "lists" | "totals" | "record" | "notes" | "setup" | "channels";

/** A review, an approval, a mark or a type changed one record. A typed note's row carries its draft's state, so the notes move too. */
export const RECORD_SAVED: readonly WorkspaceChange[] = ["lists", "totals", "record", "notes"];
/** A document left the Business or came back: every list it was on and what it counted in. */
export const DOCUMENT_REMOVED: readonly WorkspaceChange[] = [...RECORD_SAVED, "setup"];
/** A person linked or unlinked their WhatsApp number: the channel that states it and the setup step that counts it. */
export const WHATSAPP_LINK_CHANGED: readonly WorkspaceChange[] = ["channels", "setup"];

/** How many times each change was announced. A read keys on its own count beside the workspace revision. */
export type WorkspaceChangeCounts = Readonly<Record<WorkspaceChange, number>>;
export const NO_CHANGES: WorkspaceChangeCounts = { lists: 0, totals: 0, record: 0, notes: 0, setup: 0, channels: 0 };

export function countChanges(counts: WorkspaceChangeCounts, changed: readonly WorkspaceChange[]): WorkspaceChangeCounts {
  const next = { ...counts };
  for (const change of new Set(changed)) next[change] += 1;
  return next;
}

/** Outside a workspace nothing reads again, and nothing is announced. */
export const WorkspaceChangesContext = createContext<{ counts: WorkspaceChangeCounts; changed: (changed: readonly WorkspaceChange[]) => void }>({
  counts: NO_CHANGES,
  changed: () => undefined,
});

/** Announces what a save changed; only the reads that show it ask again. */
export const useWorkspaceChanged = () => useContext(WorkspaceChangesContext).changed;
export const useWorkspaceChangeCount = (change: WorkspaceChange) => useContext(WorkspaceChangesContext).counts[change];
