import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, beforeEach, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { withBusinessSession, type BusinessDataSource } from "@/components/business-app/business-data";
import { ReceiptUploadQueue, UPLOAD_LANES } from "@/components/business-app/receipt-upload-queue";
import { browserAuthGeneration, invalidateBrowserAuth, observeBrowserAuth } from "@/lib/browser-auth-generation";
import * as api from "@/lib/business-api";
import { GRANT_HEADER, setChosenGrant } from "@/lib/business-grant";
import { runQuietRetries } from "@/lib/failure-screen";
import { resetLeavingSession } from "@/lib/logout-flow";

// What ends an upload batch with several files in flight, and what does not. The session ending stops every
// lane: no retry and no waiting file is sent after it. A Business switch and the panel stop nothing in flight.
const A = "aaaaaaaa-0000-4000-8000-000000000001";
const B = "bbbbbbbb-0000-4000-8000-000000000002";
const limits = { max_bytes: 1024, media_types: ["text/plain"] };
const names = Array.from({ length: UPLOAD_LANES + 2 }, (_, index) => `recibo-${index + 1}.txt`);
const inFlight = names.slice(0, UPLOAD_LANES);
const original = { mockAuth: process.env.NEXT_PUBLIC_MOCK_AUTH, upload: globalThis.XMLHttpRequest };
const navigations: string[] = [];

type Sent = { name: string; grant: string | null; answered: boolean; answer: (status: number, retryAfter?: string) => void };
const sent: Sent[] = [];

/** The server: every upload stays in flight until the test answers it. */
class HeldUpload {
  upload: { onprogress?: unknown } = {};
  status = 0;
  responseText = "";
  onload?: () => void;
  withCredentials = false;
  private headers = new Map<string, string>();
  private retryAfter: string | null = null;
  open() {}
  setRequestHeader(name: string, value: string) { this.headers.set(name.toLowerCase(), value); }
  getResponseHeader(name: string) { return name === "Retry-After" ? this.retryAfter : null; }
  send() {
    const name = decodeURIComponent(this.headers.get("x-document-filename") ?? "");
    const request: Sent = {
      name,
      grant: this.headers.get(GRANT_HEADER.toLowerCase()) ?? null,
      answered: false,
      answer: (status, retryAfter) => {
        request.answered = true;
        this.status = status;
        this.retryAfter = retryAfter ?? null;
        this.responseText = JSON.stringify(status < 300 ? { id: name, deleted: false } : { code: "unknown" });
        this.onload?.();
      },
    };
    sent.push(request);
  }
}

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
});
beforeEach(() => {
  sent.length = 0;
  navigations.length = 0;
  resetLeavingSession();
  observeBrowserAuth("upload-owner");
  setChosenGrant(A);
  window.location.replace = (url: string | URL) => void navigations.push(String(url));
  globalThis.XMLHttpRequest = HeldUpload as unknown as typeof XMLHttpRequest;
});
afterEach(() => { globalThis.XMLHttpRequest = original.upload; });
afterAll(async () => {
  if (original.mockAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
  else process.env.NEXT_PUBLIC_MOCK_AUTH = original.mockAuth;
  setChosenGrant(null);
  resetLeavingSession();
  await GlobalRegistrator.unregister();
});

const until = async (ready: () => boolean, what: string) => {
  for (let i = 0; i < 200 && !ready(); i += 1) await new Promise((resolve) => setTimeout(resolve, 5));
  assert.ok(ready(), what);
};

/** The queue as the live workspace builds it: bound to the session it was mounted in, with the quiet retries. */
async function batchInFlight() {
  const source = withBusinessSession({ mode: "live", uploadReceipt: api.uploadBusinessReceipt } as unknown as BusinessDataSource, browserAuthGeneration());
  const queue = new ReceiptUploadQueue(
    (file, consent, key, documentType, onProgress, grant) => runQuietRetries(() => source.uploadReceipt(file, consent, key, documentType, onProgress, grant)),
    () => undefined,
  );
  queue.add(names.map((name) => new File([name], name, { type: "text/plain" })), limits, "inbox", null, null, A);
  const drained = queue.save("inbox", false);
  await until(() => sent.length === UPLOAD_LANES, "every lane is sending");
  const statusOf = (name: string) => queue.snapshot().find((item) => item.file.name === name)?.status;
  return { queue, drained, statusOf };
}

const sentNames = () => sent.map((request) => request.name);

test.each([
  ["the person signs out", () => invalidateBrowserAuth()],
  ["another account takes the tab", () => observeBrowserAuth("someone-else")],
  ["one lane's answer says the session ended", () => sent[0].answer(401)],
] as const)("when %s, no lane retries and no waiting file is sent", async (_name, end) => {
  const { queue, drained, statusOf } = await batchInFlight();
  end();
  // What the other lanes hear afterwards: a limit, an outage, and two saves the server did accept.
  const answers: [number, string?][] = [[429, "1"], [503], [201], [201]];
  for (const [index, request] of sent.entries()) if (!request.answered) request.answer(...answers[index]);
  // The drain ends only when nothing waits and nothing is in flight: a lane still waiting out its 429 would hold it open.
  await drained;
  assert.deepEqual(sentNames(), inFlight, "nothing was sent after the session ended");
  assert.equal(queue.uploading, false);
  assert.deepEqual(names.filter((name) => statusOf(name) === "saved"), [], "an answer for the ended session is not taken");
});

test("four lanes that all hear a 401 leave the session once", async () => {
  const { drained } = await batchInFlight();
  for (const request of [...sent]) request.answer(401);
  await drained;
  assert.equal(navigations.length, 1);
  assert.match(navigations[0], /notice=session_ended/);
  assert.deepEqual(sentNames(), inFlight);
});

test("a Business switch stops no lane: every file in flight and every file waiting still lands where it was added", async () => {
  const { queue, drained } = await batchInFlight();
  setChosenGrant(B);
  for (let answered = 0; answered < names.length; answered += 1) {
    await until(() => sent.length > answered, "the next file is sent");
    sent[answered].answer(201);
  }
  await drained;
  assert.deepEqual(sentNames(), names);
  assert.deepEqual(sent.map((request) => request.grant), names.map(() => A));
  assert.deepEqual(queue.snapshot().map((item) => item.status), names.map(() => "saved"));
});

test("the panel takes out only a waiting file: the lanes in flight finish and the removed file is never sent", async () => {
  const { queue, drained, statusOf } = await batchInFlight();
  const keyOf = (name: string) => queue.snapshot().find((item) => item.file.name === name)!.key;
  const [removed, kept] = names.slice(UPLOAD_LANES);
  queue.remove(keyOf(removed));
  for (const name of inFlight) queue.remove(keyOf(name));
  queue.clear("inbox", A);
  assert.deepEqual(queue.snapshot().map((item) => item.file.name), [...inFlight, kept]);
  for (let answered = 0; answered < names.length - 1; answered += 1) {
    await until(() => sent.length > answered, "the next file is sent");
    sent[answered].answer(201);
  }
  await drained;
  assert.deepEqual(sentNames(), [...inFlight, kept]);
  assert.deepEqual([...inFlight, kept].map(statusOf), [...inFlight, kept].map(() => "saved"));
});
