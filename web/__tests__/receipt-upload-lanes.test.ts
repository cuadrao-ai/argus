import { expect, test } from "bun:test";
import type { ReceiptSummary } from "../lib/business-api";
import { runLanes } from "../components/business-app/receipt-upload-lanes";
import { ReceiptUploadQueue, UPLOAD_LANES, type ReceiptUpload } from "../components/business-app/receipt-upload-queue";
import { uploadBatchView, uploadStage } from "../components/business-app/receipt-upload-view";

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

/** A `run` whose every item stays in flight until the test ends it. */
function heldRuns() {
  const started: string[] = [];
  const open = new Map<string, { resolve: () => void; reject: (error: Error) => void }>();
  let inFlight = 0;
  let most = 0;
  const run = (name: string) => {
    started.push(name);
    inFlight += 1;
    most = Math.max(most, inFlight);
    return new Promise<void>((resolve, reject) => { open.set(name, { resolve, reject }); }).finally(() => { inFlight -= 1; });
  };
  return { run, started, open, most: () => most };
}

test("runLanes keeps going after one file fails and reads the tail again", async () => {
  const waiting = ["a", "b"];
  const seen: string[] = [];
  await runLanes(
    1,
    () => waiting.shift(),
    async (name) => {
      seen.push(name);
      if (name === "a") {
        waiting.push("c");
        throw new Error("offline");
      }
    },
  ).idle;
  expect(seen).toEqual(["a", "b", "c"]);
});

test("runLanes never has more than its lanes in flight, starts in arrival order, refills a freed lane, and is idle only when all are done", async () => {
  const waiting = ["a", "b", "c", "d", "e"];
  const { run, started, open, most } = heldRuns();
  let idle = false;
  const lanes = runLanes(2, () => waiting.shift(), run);
  void lanes.idle.then(() => { idle = true; });
  expect(started).toEqual(["a", "b"]);
  open.get("a")!.reject(new Error("offline"));
  await flush();
  expect(started).toEqual(["a", "b", "c"]);
  open.get("c")!.resolve();
  await flush();
  expect(started).toEqual(["a", "b", "c", "d"]);
  open.get("b")!.resolve();
  await flush();
  expect(started).toEqual(["a", "b", "c", "d", "e"]);
  open.get("e")!.resolve();
  await flush();
  expect(idle).toBe(false);
  open.get("d")!.resolve();
  await lanes.idle;
  expect(idle).toBe(true);
  expect(most()).toBe(2);
});

test("runLanes wake starts a newly waiting item at once while others are in flight", async () => {
  const waiting = ["a"];
  const { run, started, open, most } = heldRuns();
  const lanes = runLanes(2, () => waiting.shift(), run);
  expect(started).toEqual(["a"]);
  waiting.push("b");
  expect(started).toEqual(["a"]);
  lanes.wake();
  expect(started).toEqual(["a", "b"]);
  waiting.push("c");
  lanes.wake();
  expect(started).toEqual(["a", "b"]);
  open.get("a")!.resolve();
  await flush();
  expect(started).toEqual(["a", "b", "c"]);
  open.get("b")!.resolve();
  open.get("c")!.resolve();
  await lanes.idle;
  expect(most()).toBe(2);
});

const limits = { max_bytes: 20, media_types: ["text/plain", "application/pdf"] };
const file = (name: string, type = "text/plain", contents = "receipt") => new File([contents], name, { type });
const savedReceipt = (id: string): ReceiptSummary => ({
  id, channel: "web", title: null, filename: null, media_type: "text/plain", size_bytes: 7,
  received_at: "2026-10-09T12:00:00Z", status: "saved", error_code: null,
  attention: null, preparable: true, enterable: true, expense_id: null,
  merchant: null, occurred_on: null, amount: null, currency: null, category_id: null, account_id: null,
});

test("a single file of about 4.2 MB still uploads", async () => {
  const bytes = Math.round(4.2 * 1024 * 1024);
  const roomy = { max_bytes: 10 * 1024 * 1024, media_types: ["application/pdf"] };
  const payload = new Uint8Array(bytes);
  const big = new File([payload], "factura.pdf", { type: "application/pdf" });
  let size = 0;
  const queue = new ReceiptUploadQueue(async (candidate) => {
    size = candidate.size;
    return savedReceipt(candidate.name);
  }, () => undefined);
  queue.add([big], roomy, "inbox");
  await queue.save("inbox", false);
  expect(size).toBe(bytes);
  expect(queue.snapshot().map((item) => item.status)).toEqual(["saved"]);
});

test("several files added together upload in the order they were added", async () => {
  const order: string[] = [];
  const queue = new ReceiptUploadQueue(async (candidate) => {
    order.push(candidate.name);
    return savedReceipt(candidate.name);
  }, () => undefined);
  queue.add([file("a.txt"), file("b.txt"), file("c.txt")], limits, "inbox");
  await queue.save("inbox", false);
  expect(order).toEqual(["a.txt", "b.txt", "c.txt"]);
  expect(queue.snapshot().map((item) => item.status)).toEqual(["saved", "saved", "saved"]);
});

test("a file added while another uploads waits, then uploads behind it", async () => {
  const order: string[] = [];
  let releaseA!: (receipt: ReceiptSummary) => void;
  const queue = new ReceiptUploadQueue(async (candidate) => {
    order.push(candidate.name);
    if (candidate.name === "a.txt") await new Promise<ReceiptSummary>((resolve) => { releaseA = resolve; });
    return savedReceipt(candidate.name);
  }, () => undefined);
  queue.add([file("a.txt")], limits, "inbox");
  const running = queue.save("inbox", false);
  expect(queue.snapshot()[0].status).toBe("uploading");
  queue.add([file("b.txt")], limits, "inbox");
  expect(queue.snapshot().map((item) => [item.file.name, item.status])).toEqual([
    ["a.txt", "uploading"],
    ["b.txt", "queued"],
  ]);
  releaseA(savedReceipt("a.txt"));
  await running;
  expect(order).toEqual(["a.txt", "b.txt"]);
  expect(queue.snapshot().map((item) => item.status)).toEqual(["saved", "saved"]);
});

test("a composer file added during its upload stays behind the one already sending", async () => {
  const order: string[] = [];
  let releaseA!: (receipt: ReceiptSummary) => void;
  const queue = new ReceiptUploadQueue(async (candidate) => {
    order.push(candidate.name);
    if (candidate.name === "a.txt") await new Promise<ReceiptSummary>((resolve) => { releaseA = resolve; });
    return savedReceipt(candidate.name);
  }, () => undefined);
  queue.add([file("a.txt")], limits, "composer", "chat-1");
  const running = queue.save("composer", false);
  queue.add([file("b.txt"), file("c.txt")], limits, "composer", "chat-1");
  expect(queue.snapshot().map((item) => [item.file.name, item.status])).toEqual([
    ["a.txt", "uploading"],
    ["b.txt", "queued"],
  ]);
  releaseA(savedReceipt("a.txt"));
  await running;
  expect(order).toEqual(["a.txt", "b.txt"]);
  expect(queue.snapshot().map((item) => item.status)).toEqual(["saved", "saved"]);
});

test("a failure on the file in flight still uploads the file added behind it", async () => {
  const order: string[] = [];
  let failA!: (error: Error) => void;
  const queue = new ReceiptUploadQueue(async (candidate) => {
    order.push(candidate.name);
    if (candidate.name === "a.txt") await new Promise<ReceiptSummary>((_resolve, reject) => { failA = reject; });
    return savedReceipt(candidate.name);
  }, () => undefined);
  queue.add([file("a.txt")], limits, "inbox");
  const running = queue.save("inbox", false);
  queue.add([file("b.txt")], limits, "inbox");
  failA(new Error("offline"));
  await running;
  expect(order).toEqual(["a.txt", "b.txt"]);
  expect(queue.snapshot().map((item) => [item.file.name, item.status])).toEqual([
    ["a.txt", "failed"],
    ["b.txt", "saved"],
  ]);
});

const numbered = (count: number) => Array.from({ length: count }, (_, index) => `recibo-${String(index + 1).padStart(2, "0")}.txt`);

/** A queue whose every file is held open until the test saves it. */
function heldQueue() {
  const sent: string[] = [];
  const open = new Map<string, (receipt: ReceiptSummary) => void>();
  const queue = new ReceiptUploadQueue((candidate) => {
    sent.push(candidate.name);
    return new Promise<ReceiptSummary>((resolve) => { open.set(candidate.name, resolve); });
  }, () => undefined);
  const statusOf = (name: string) => queue.snapshot().find((item) => item.file.name === name)?.status;
  const release = (name: string, id = name) => {
    open.get(name)!(savedReceipt(id));
    open.delete(name);
  };
  return { queue, sent, open, statusOf, release };
}

test("ten files send at most the lane count at once, refill a freed lane in arrival order, and keep arrival order in the list whichever is saved first", async () => {
  const names = numbered(10);
  const { queue, sent, statusOf, release } = heldQueue();
  queue.add(names.map((name) => file(name)), limits, "inbox");
  const running = queue.save("inbox", false);
  const listed = () => queue.snapshot().map((item) => item.file.name);
  const uploading = () => names.filter((name) => statusOf(name) === "uploading");
  expect(queue.snapshot().map((item) => item.status)).toEqual([
    ...Array(UPLOAD_LANES).fill("uploading"),
    ...Array(names.length - UPLOAD_LANES).fill("queued"),
  ]);
  expect(sent).toEqual(names.slice(0, UPLOAD_LANES));
  release(names[1]);
  await flush();
  expect(sent).toEqual(names.slice(0, UPLOAD_LANES + 1));
  expect(statusOf(names[1])).toBe("saved");
  expect(statusOf(names[UPLOAD_LANES])).toBe("uploading");
  for (let turn = 0; uploading().length > 0 && turn < 20; turn += 1) {
    expect(uploading().length).toBeLessThanOrEqual(UPLOAD_LANES);
    for (const name of uploading().reverse()) release(name);
    await flush();
    expect(listed()).toEqual(names);
  }
  await running;
  expect(sent).toEqual(names);
  expect(listed()).toEqual(names);
  expect(queue.snapshot().map((item) => item.status)).toEqual(Array(names.length).fill("saved"));
  expect(queue.uploading).toBe(false);
});

test("a 429 in the middle of a batch is waited out while the other lanes keep sending, then the same file goes again with its key", async () => {
  const names = numbered(UPLOAD_LANES + 2);
  const limitedName = names[2];
  const attempts: { name: string; key: string }[] = [];
  const open = new Map<string, () => void>();
  let limitedOnce = true;
  const queue = new ReceiptUploadQueue(async (candidate, _consent, key) => {
    attempts.push({ name: candidate.name, key });
    if (candidate.name === limitedName && limitedOnce) {
      limitedOnce = false;
      throw Object.assign(new Error("document_rate_limited"), { status: 429, code: "document_rate_limited", retryAfterMs: 1 });
    }
    if (candidate.name !== names[0]) await new Promise<void>((resolve) => { open.set(candidate.name, resolve); });
    return savedReceipt(candidate.name);
  }, () => undefined);
  const trails = new Map<string, string[]>();
  queue.subscribe(() => {
    for (const item of queue.snapshot()) {
      const trail = trails.get(item.file.name) ?? [];
      if (trail[trail.length - 1] !== item.status) trails.set(item.file.name, [...trail, item.status]);
    }
  });
  queue.add(names.map((name) => file(name)), limits, "inbox");
  const running = queue.save("inbox", true);
  for (let turn = 0; attempts.filter((attempt) => attempt.name === limitedName).length < 2 && turn < 50; turn += 1) await flush();
  const sentNames = attempts.map((attempt) => attempt.name);
  const limitedAttempts = attempts.filter((attempt) => attempt.name === limitedName);
  expect(limitedAttempts).toHaveLength(2);
  expect(limitedAttempts[0].key).toBe(limitedAttempts[1].key);
  expect(sentNames.indexOf(names[UPLOAD_LANES])).toBeLessThan(sentNames.lastIndexOf(limitedName));
  for (let turn = 0; open.size > 0 && turn < 20; turn += 1) {
    for (const [name, resolve] of [...open]) { open.delete(name); resolve(); }
    await flush();
  }
  await running;
  expect(queue.snapshot().map((item) => item.status)).toEqual(Array(names.length).fill("saved"));
  expect([...trails.values()].every((trail) => !trail.includes("failed"))).toBe(true);
  expect(trails.get(limitedName)).toEqual(["queued", "uploading", "saved"]);
});

test("two files in flight each show their own bytes", async () => {
  const progress = new Map<string, (sent: number, total: number) => void>();
  const queue = new ReceiptUploadQueue((candidate, _consent, _key, _type, onProgress) => {
    progress.set(candidate.name, onProgress);
    return new Promise<ReceiptSummary>(() => undefined);
  }, () => undefined);
  queue.add([file("a.txt"), file("b.txt")], limits, "inbox");
  void queue.save("inbox", false);
  progress.get("a.txt")!(2, 7);
  progress.get("b.txt")!(5, 7);
  const row = (name: string) => queue.snapshot().find((item) => item.file.name === name)!;
  const sentOf = (name: string) => { const item = row(name); return item.status === "uploading" ? item.bytes?.sent : undefined; };
  expect([sentOf("a.txt"), sentOf("b.txt")]).toEqual([2, 5]);
  expect(uploadStage(row("a.txt"), false)).toEqual({ kind: "sending", percent: 28 });
  expect(uploadStage(row("b.txt"), false)).toEqual({ kind: "sending", percent: 71 });
});

test("each Business keeps its own saved count while its files are in flight beside another Business's", async () => {
  const { queue, statusOf, release } = heldQueue();
  queue.add([file("a-uno.txt"), file("a-dos.txt")], limits, "inbox", null, null, "grant-a");
  queue.add([file("b-uno.txt")], limits, "inbox", null, null, "grant-b");
  const running = queue.save("inbox", false);
  expect(["a-uno.txt", "a-dos.txt", "b-uno.txt"].map(statusOf)).toEqual(["uploading", "uploading", "uploading"]);
  release("b-uno.txt");
  await flush();
  expect([queue.savedInRun("grant-a"), queue.savedInRun("grant-b")]).toEqual([0, 1]);
  release("a-dos.txt");
  await flush();
  expect([queue.savedInRun("grant-a"), queue.savedInRun("grant-b")]).toEqual([1, 1]);
  release("a-uno.txt");
  await running;
  expect([queue.savedInRun("grant-a"), queue.savedInRun("grant-b"), queue.savedInRun(null)]).toEqual([2, 1, 0]);
});

test("the batch share counts the sent part of every file in flight, and the time left uses their rates together", () => {
  const sized = (name: string) => new File(["x".repeat(100)], name, { type: "text/plain" });
  const base = (name: string) => ({ key: name, file: sized(name), documentType: null, grant: null, target: "inbox" as const });
  const sending = (name: string, bytesPerSecond: number): ReceiptUpload => ({
    ...base(name), status: "uploading", consent: false, bytes: { sent: 50, total: 100, bytesPerSecond, secondsLeft: null },
  });
  const entries: ReceiptUpload[] = [
    sending("a.txt", 10),
    sending("b.txt", 30),
    { ...base("c.txt"), status: "queued" },
    { ...base("d.txt"), status: "queued" },
  ];
  const batch = uploadBatchView(entries, () => false);
  expect(batch.progress?.total).toBe(4);
  expect(batch.fileShare).toBe(0.25);
  expect(batch.share).toBe(0.25);
  expect(batch.secondsLeft).toBe(Math.ceil(300 / 40));
});

for (const delay of [0, 1, 2, 3, 4, 5, 6]) {
  test(`a save asked ${delay} microtasks after the last file is saved is sent by a live drain, and the batch ends only after it`, async () => {
    const open = new Map<string, (receipt: ReceiptSummary) => void>();
    const drained: string[][] = [];
    let asked = false;
    const queue = new ReceiptUploadQueue((candidate) => (candidate.name === "tarde.txt"
      ? new Promise<ReceiptSummary>((resolve) => { open.set(candidate.name, resolve); })
      : Promise.resolve(savedReceipt(candidate.name))), () => {
      if (asked) return;
      asked = true;
      let later: Promise<void> = Promise.resolve();
      for (let tick = 0; tick < delay; tick += 1) later = later.then(() => undefined);
      void later.then(() => {
        queue.add([file("tarde.txt")], limits, "inbox");
        void queue.save("inbox", false);
      });
    });
    queue.setOnDrained(() => { drained.push(queue.snapshot().filter((item) => item.status !== "saved").map((item) => item.file.name)); });
    const sentWhileIdle: boolean[] = [];
    queue.subscribe(() => {
      if (queue.snapshot().some((item) => item.status === "uploading")) sentWhileIdle.push(!queue.uploading);
    });
    queue.add([file("a.txt")], limits, "inbox");
    void queue.save("inbox", false);
    for (let turn = 0; !open.has("tarde.txt") && turn < 50; turn += 1) await flush();
    expect(open.has("tarde.txt")).toBe(true);
    expect(queue.uploading).toBe(true);
    open.get("tarde.txt")!(savedReceipt("tarde"));
    for (let turn = 0; queue.uploading && turn < 50; turn += 1) await flush();
    expect(queue.snapshot().map((item) => [item.file.name, item.status])).toEqual([["a.txt", "saved"], ["tarde.txt", "saved"]]);
    expect(sentWhileIdle.some(Boolean)).toBe(false);
    expect(drained.length).toBeGreaterThan(0);
    expect(drained.every((unsaved) => unsaved.length === 0)).toBe(true);
  });
}

test("the batch position is the first file not yet finished, never ahead of what is done", async () => {
  const names = numbered(7);
  const { queue, release, statusOf } = heldQueue();
  queue.add(names.map((name) => file(name)), limits, "inbox");
  const running = queue.save("inbox", false);
  const progress = () => uploadBatchView(queue.snapshot(), queue.retryWaiting, queue.attempts).progress;
  const finished = () => names.filter((name) => statusOf(name) === "saved").length;
  expect(names.filter((name) => statusOf(name) === "uploading")).toHaveLength(UPLOAD_LANES);
  expect(progress()).toEqual({ position: 1, total: 7 });
  release(names[0]);
  release(names[1]);
  await flush();
  expect(progress()).toEqual({ position: 3, total: 7 });
  for (let turn = 0; queue.uploading && turn < 20; turn += 1) {
    const current = progress();
    if (current) expect(current.position).toBeLessThanOrEqual(finished() + 1);
    const sending = names.filter((name) => statusOf(name) === "uploading");
    release(sending[sending.length - 1]);
    await flush();
  }
  await running;
  expect(finished()).toBe(7);
  expect(progress()).toBeNull();
});
