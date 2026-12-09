import type { AddedReceiptPart, ReceiptLimits, ReceiptSummary, UploadProgressListener } from "@/lib/business-api";
import { enteredIn } from "@/lib/business-grant";
import { classifyFailure, type FailureClass } from "@/lib/failure-screen";
import { randomId } from "@/lib/random-id";
import { STALE_PART_WORD, receiptPartFailure } from "@/lib/receipt-part-errors";
import { receiptFileWithType } from "./receipt-file";
import { runLanes, type Lanes } from "./receipt-upload-lanes";

/** Where a captured receipt goes next: its review, or the composer. */
export type PartTarget = `part:${string}`;
export type IntakeTarget = "inbox" | "composer" | PartTarget;
export const isPartTarget = (target: IntakeTarget | null): target is PartTarget => target?.startsWith("part:") === true;
export type UploadRejection = "unsupported" | "too_large" | "heic";
export type UploadOrigin = { target: "inbox" | PartTarget } | { target: "composer"; conversationId: string | null };
/**
 * Each file keeps the type picked when it was added, so one batch can mix receipts and sales; null lets the server
 * detect it. It also keeps the Business it was added in, so a file sent or retried after a switch still lands there.
 */
type UploadFile = { key: string; file: File; documentType: DocumentType | null; grant: string | null; addedAt?: number } & UploadOrigin;

/** A composer upload attaches only to the conversation it was added in. */
export function composerUploadDisposition(origin: UploadOrigin, current: { conversationId: string | null; intakeTarget: IntakeTarget | null }): "inbox" | "attach" | "attach_and_close" {
  if (origin.target !== "composer" || origin.conversationId !== current.conversationId) return "inbox";
  return current.intakeTarget === "composer" ? "attach_and_close" : "attach";
}

export type ReceiptUpload = UploadFile & (
  | { status: "queued" }
  | { status: "uploading"; consent: boolean; bytes: UploadBytes | null }
  | { status: "failed"; consent: boolean; failure: FailureClass; share: number; partFailure?: ReturnType<typeof receiptPartFailure> }
  | { status: "saved"; consent: boolean; receipt: ReceiptSummary; savedAt?: number }
  | { status: "saved"; consent: boolean; part: AddedReceiptPart; savedAt?: number }
  | { status: "rejected"; reason: UploadRejection }
);

export type DocumentType = "recibo" | "venta";
/** A failed file keeps `share`, the share (0 to 1) its last attempt had really sent. */
/** How far one attempt has gone; the rate and `secondsLeft` are null until a second of sending makes them honest. */
export type UploadBytes = { sent: number; total: number; bytesPerSecond: number | null; secondsLeft: number | null };
type Upload = (file: File, consent: boolean, key: string, documentType: DocumentType | null, onProgress: (sent: number, total: number) => void, grant: string | null) => Promise<ReceiptSummary>;

/** A row repaints at most this often while bytes move. */
const PROGRESS_REPAINT_MS = 100;

/** Seconds left at the rate so far; null until a second of sending gives an honest rate. */
export function uploadSecondsLeft(sent: number, total: number, elapsedMs: number): number | null {
  if (elapsedMs < 1_000 || sent <= 0) return null;
  return Math.max(0, Math.ceil(((total - sent) * elapsedMs) / sent / 1_000));
}

function bytesPerSecond(sent: number, elapsedMs: number): number | null {
  return elapsedMs < 1_000 || sent <= 0 ? null : (sent * 1_000) / elapsedMs;
}
/**
 * Files in flight at once. The server allows one person a few more
 * (`CUADRAO_DOCUMENT_UPLOADS_IN_FLIGHT`); a 429 past either limit is waited out.
 */
export const UPLOAD_LANES = 4;
/** The wait after a 429 that names no Retry-After. */
const UPLOAD_LIMIT_FALLBACK_MS = 5_000;

function limitedFor(error: unknown): number | null {
  if (!(error instanceof Error) || !("status" in error) || error.status !== 429) return null;
  const after = "retryAfterMs" in error ? error.retryAfterMs : null;
  return typeof after === "number" ? after : UPLOAD_LIMIT_FALLBACK_MS;
}
export const isUnfinishedUpload = (item: ReceiptUpload) =>
  item.status === "queued" || item.status === "uploading" || item.status === "failed";

function rejectionFor(file: File, limits: ReceiptLimits): UploadRejection | null {
  const type = file.type.split(";", 1)[0].trim().toLowerCase();
  if (type === "image/heic" || type === "image/heif" || /\.hei[cf]$/i.test(file.name)) return "heic";
  if (!limits.media_types.includes(type)) return "unsupported";
  if (file.size > limits.max_bytes) return "too_large";
  return null;
}

/**
 * Owned by one mounted business workspace, including while its dialog is
 * hidden. One drain sends up to `UPLOAD_LANES` files at once, started in
 * arrival order, whatever their target: every queued file, and every failed
 * file whose retry was asked for. The list keeps arrival order whichever
 * file is saved first. The drain ends only when nothing waits, so a file
 * added or retried while it runs is never left behind. Each file keeps one
 * upload key, so a retry never saves it twice, and one file's failure never
 * blocks its siblings. The upload limit (429) is not a failure: that file
 * waits out Retry-After and goes again while the others keep sending.
 */
export class ReceiptUploadQueue {
  private items: readonly ReceiptUpload[] = [];
  private listeners = new Set<() => void>();
  private running = false;
  private lanes: Lanes | null = null;
  /** Each Business's distinct receipts in this drain, independent of its panel rows. */
  private runReceipts = new Map<string | null, Map<string, boolean>>();
  private attempted = new Map<string, Pick<ReceiptUpload, "key" | "target" | "grant">>();
  /** Files asked to upload and not yet taken by the drain, with the consent they were asked with. */
  private asked = new Map<string, boolean>();
  /** A file was saved since the queue last stood still. */
  private savedSinceIdle = false;
  private onDrained = () => {};
  private onPartSaved: (part: AddedReceiptPart, target: IntakeTarget, grant: string | null) => void = () => {};
  private onPartStale: (grant: string | null) => void = () => {};

  setPartHandlers(saved: typeof this.onPartSaved, stale: typeof this.onPartStale) {
    this.onPartSaved = saved;
    this.onPartStale = stale;
  }

  constructor(private upload: Upload, private onSaved: (receipt: ReceiptSummary, origin: UploadOrigin) => void,
    private uploadPart?: (draftId: string, file: File, key: string, onProgress: UploadProgressListener, grant: string | null) => Promise<AddedReceiptPart>) {}

  setOnSaved(listener: (receipt: ReceiptSummary, origin: UploadOrigin) => void) { this.onSaved = listener; }
  /** Runs once the queue stands still after saving at least one file: what the batch changed is read once, here. */
  setOnDrained(listener: () => void) { this.onDrained = listener; }

  snapshot = () => this.items;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };
  get uploading() { return this.running; }
  get attempts() { return this.attempted.values(); }
  savedInRun(grant: string | null): number {
    const receipts = this.runReceipts.get(grant);
    let count = 0;
    if (receipts) for (const saved of receipts.values()) if (saved) count += 1;
    return count;
  }
  get unfinished() { return this.items.some(isUnfinishedUpload); }
  /** Whether this failed file's retry waits for the running drain. */
  retryWaiting = (key: string) => this.asked.has(key) && this.items.some((item) => item.key === key && item.status === "failed");

  /** One tap retries a failed file with the same file, upload key and consent; during a drain it waits its turn. */
  retry(key: string) {
    this.retryWhere((item) => item.key === key);
  }

  /** The connection is back: every file it stopped goes again, as if each had been tapped. */
  retryOffline() {
    this.retryWhere((item) => item.status === "failed" && item.failure === "offline");
  }

  private retryWhere(chosen: (item: ReceiptUpload) => boolean) {
    let asked = false;
    for (const item of this.items) {
      if (item.status !== "failed" || !chosen(item)) continue;
      this.asked.set(item.key, item.consent);
      asked = true;
    }
    if (!asked) return;
    this.publish([...this.items]);
    void this.drain();
  }

  updateReceipt(receipt: ReceiptSummary) {
    for (const receipts of this.runReceipts.values()) {
      if (receipts.has(receipt.id)) receipts.set(receipt.id, !receipt.deleted);
    }
    this.publish(this.items.map(item => item.status === "saved" && "receipt" in item && item.receipt.id === receipt.id ? { ...item, receipt } : item));
  }

  private waiting = (item: ReceiptUpload) => item.status === "queued" || (item.status === "failed" && this.asked.has(item.key));

  private publish(items: readonly ReceiptUpload[]) {
    this.items = items;
    this.listeners.forEach((listener) => listener());
  }
  private replace(next: ReceiptUpload) {
    this.publish(this.items.map((item) => item.key === next.key ? next : item));
  }

  /** One Business's files for one target: the queue holds every Business's files, and an action in one touches only its own. */
  private within(target: IntakeTarget, grant: string | null) {
    const entered = enteredIn(grant);
    return (item: ReceiptUpload) => item.target === target && entered(item);
  }

  /** A file already in this Business's list for the target (same name, size and last change) is not added twice.
   *  A file added while a save is running joins the tail instead of being dropped. */
  add(files: readonly File[], limits: ReceiptLimits, target: IntakeTarget, conversationId: string | null = null, documentType: DocumentType | null = null, grant: string | null = null): boolean {
    const selected = target === "inbox" ? files : files.slice(0, 1);
    if (!selected.length) return true;
    const identity = (file: File) => `${file.name}\u0000${file.size}\u0000${file.lastModified}`;
    const own = this.within(target, grant);
    const known = new Set(this.items.filter(own).map((item) => identity(item.file)));
    const fresh = selected.filter((candidate) => {
      if (known.has(identity(candidate))) return false;
      known.add(identity(candidate));
      return true;
    });
    if (!fresh.length) return true;
    const incoming: ReceiptUpload[] = fresh.map((candidate) => {
      const file = receiptFileWithType(candidate, limits);
      const origin: UploadOrigin = target === "composer" ? { target, conversationId } : { target };
      const base = { file, key: randomId(), documentType, grant, addedAt: Date.now(), ...origin };
      const reason = rejectionFor(file, limits);
      return reason ? { ...base, status: "rejected", reason } : { ...base, status: "queued" };
    });
    const replaceSingle = target === "composer" ? !this.running : isPartTarget(target) && !this.items.some(item => own(item) && (item.status === "queued" || item.status === "uploading"));
    if (isPartTarget(target) && !replaceSingle) return false;
    this.publish([...(replaceSingle ? this.items.filter((item) => !own(item)) : this.items), ...incoming]);
    return true;
  }

  /** Forgets what is finished, once it is reviewed; queued, running and failed files stay. */
  clearSettled(target: IntakeTarget, grant: string | null, keepRejected = false) {
    const own = this.within(target, grant);
    this.publish(this.items.filter((item) => !own(item) || isUnfinishedUpload(item) || (keepRejected && item.status === "rejected")));
  }

  /** A file that waits, failed or was refused leaves the list, during a drain too; one being sent stays. */
  remove(key: string) {
    if (this.items.some((item) => item.key === key && item.status === "uploading")) return;
    this.asked.delete(key);
    this.publish(this.items.filter((item) => item.key !== key));
  }

  clear(target: IntakeTarget, grant: string | null) {
    const own = this.within(target, grant);
    if (!this.running) this.publish(this.items.filter((item) => !own(item)));
  }

  /** Uploads every queued file, and the failed files of `target` that `only` names (all of them when it is omitted). */
  save(target: IntakeTarget, consent: boolean, only?: string | ReadonlySet<string>) {
    const included = (key: string) => only === undefined || (typeof only === "string" ? key === only : only.has(key));
    for (const item of this.items) {
      if (item.target !== target || !included(item.key) || this.asked.has(item.key)) continue;
      if (item.status === "queued") this.asked.set(item.key, consent);
      else if (item.status === "failed") this.asked.set(item.key, item.consent);
    }
    return this.drain();
  }

  private async drain() {
    if (this.running) {
      this.lanes?.wake();
      return;
    }
    if (!this.items.some(this.waiting)) return;
    this.running = true;
    this.attempted.clear();
    this.runReceipts.clear();
    try {
      this.lanes = runLanes(
        UPLOAD_LANES,
        () => this.items.find(this.waiting),
        async (item) => {
          const consent = this.asked.get(item.key) ?? false;
          this.asked.delete(item.key);
          this.attempted.set(item.key, { key: item.key, target: item.target, grant: item.grant });
          const attempt = { ...item, consent };
          const uploading = { ...attempt, status: "uploading" as const };
          this.replace({ ...uploading, bytes: null });
          let painted = 0;
          let share = 0;
          const onProgress = (sent: number, total: number, startedAt: number) => {
            share = total > 0 ? Math.min(1, sent / total) : 0;
            const now = Date.now();
            // The first and the last report of an attempt always show; the ones between repaint at most so often.
            if (sent > 0 && sent < total && now - painted < PROGRESS_REPAINT_MS) return;
            painted = now;
            this.replace({ ...uploading, bytes: { sent, total, bytesPerSecond: bytesPerSecond(sent, now - startedAt), secondsLeft: uploadSecondsLeft(sent, total, now - startedAt) } });
          };
          let result: ReceiptSummary | AddedReceiptPart;
          try {
            result = await this.uploadPastLimits(item, consent, onProgress);
          } catch (error: unknown) {
            if (error instanceof Error && "status" in error && error.status === 415) {
              this.replace({ ...item, status: "rejected", reason: "unsupported" });
            } else {
              const online = typeof navigator === "undefined" ? true : navigator.onLine;
              this.replace({
                ...attempt,
                status: "failed",
                failure: classifyFailure(error, { fetch: true, online }),
                share,
                ...(isPartTarget(item.target) ? { partFailure: receiptPartFailure(error) } : {}),
              });
              if (isPartTarget(item.target) && receiptPartFailure(error) === STALE_PART_WORD) this.onPartStale(item.grant);
            }
            return;
          }
          const receipts = this.runReceipts.get(item.grant) ?? new Map<string, boolean>();
          // A replay of the same server receipt is still one saved document.
          this.runReceipts.set(item.grant, receipts);
          this.savedSinceIdle = true;
          const saved = { ...attempt, status: "saved" as const, savedAt: Date.now() };
          if ("receipt_id" in result) {
            receipts.set(result.receipt_id, true);
            this.replace({ ...saved, part: result });
            this.onPartSaved(result, item.target, item.grant);
          } else {
            receipts.set(result.id, !result.deleted);
            this.replace({ ...saved, receipt: result });
            this.onSaved(result, item);
          }
        },
      );
      await this.lanes.idle;
    } finally {
      this.lanes = null;
      this.running = false;
      this.attempted.clear();
      this.publish([...this.items]);
    }
    // Something asked to upload in the moment between the last file and the end of the drain still goes.
    if (this.items.some(this.waiting)) await this.drain();
    else if (this.savedSinceIdle) {
      this.savedSinceIdle = false;
      this.onDrained();
    }
  }

  private async uploadPastLimits(item: UploadFile, consent: boolean, onProgress: (sent: number, total: number, startedAt: number) => void): Promise<ReceiptSummary | AddedReceiptPart> {
    for (;;) {
      const startedAt = Date.now();
      try {
        const progress: UploadProgressListener = (sent, total) => onProgress(sent, total, startedAt);
        if (isPartTarget(item.target)) {
          if (!this.uploadPart) throw new Error("Part upload unavailable");
          return await this.uploadPart(item.target.slice("part:".length), item.file, item.key, progress, item.grant);
        }
        return await this.upload(item.file, consent, item.key, item.documentType, progress, item.grant);
      } catch (error: unknown) {
        const waitMs = limitedFor(error);
        if (waitMs === null) throw error;
        // The refused attempt's bytes are not progress: the wait and the next attempt start from nothing sent.
        onProgress(0, item.file.size, startedAt);
        await new Promise((resolve) => setTimeout(resolve, waitMs));
      }
    }
  }
}
