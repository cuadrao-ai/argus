import { expect, test } from "bun:test";
import { readTurns, signalReads } from "@/lib/signal-reads";

/** One screen over a server whose answers wait until the test sends each one. */
function screen() {
  const sent: { answer: (value: string) => Promise<void>; fail: () => Promise<void>; stopped: () => boolean }[] = [];
  const shown: string[] = [];
  const spoke: boolean[] = [];
  const back = () => new Promise<void>((turn) => setTimeout(turn));
  const reads = signalReads<string>((signal) => new Promise((resolve, reject) => {
    sent.push({
      answer: (value) => { resolve(value); return back(); },
      fail: () => { reject(new Error("unavailable")); return back(); },
      stopped: () => signal.aborted,
    });
  }), { land: (value) => { shown.push(value); }, fail: (_error, speaks) => { spoke.push(speaks); } });
  return { reads, sent, shown, spoke };
}

test("a: any number of changes during a read get exactly one more read, after it", async () => {
  const { reads, sent, shown } = screen();
  reads.look();
  reads.changed();
  reads.changed();
  reads.changed();
  expect(sent.length).toBe(1);

  await sent[0].answer("first");
  expect(sent.length).toBe(2);
  await sent[1].answer("second");
  expect([sent.length, shown]).toEqual([2, ["first", "second"]]);
});

test("a: a read in flight answers a return to the page and a person who asks", async () => {
  const { reads, sent } = screen();
  reads.ask();
  reads.look();
  reads.ask();
  await sent[0].answer("only");
  expect(sent.length).toBe(1);

  reads.changed();
  expect(sent.length).toBe(2);
});

test("a: nothing reads during a write, and its end starts exactly one read for all that was asked", async () => {
  const { reads, sent, shown } = screen();
  reads.look();
  await sent[0].answer("before");
  const written = reads.hold();
  reads.changed();
  reads.ask();
  reads.look();
  reads.changed();
  expect(sent.length).toBe(1);

  let ended = false;
  const end = written().then(() => { ended = true; });
  expect([sent.length, ended]).toEqual([2, false]);
  await sent[1].answer("after");
  await end;
  expect([sent.length, ended, shown]).toEqual([2, true, ["before", "after"]]);
});

test("a: a change during the read after a write gets one more read", async () => {
  const { reads, sent, shown } = screen();
  const end = reads.hold()();
  reads.changed();
  reads.changed();
  expect(sent.length).toBe(1);

  await sent[0].answer("the write's own");
  await end;
  expect(sent.length).toBe(2);
  await sent[1].answer("the change's");
  expect([sent.length, shown]).toEqual([2, ["the write's own", "the change's"]]);
});

test("a: a write ends once, and not at all after the screen went away", async () => {
  const twice = screen();
  const written = twice.reads.hold();
  void written();
  void written();
  expect(twice.sent.length).toBe(1);

  const gone = screen();
  const late = gone.reads.hold();
  gone.reads.stop();
  await late();
  expect(gone.sent.length).toBe(0);
});

test("a: a screen that stops in its own failure gets no read after it, and reads again when asked", async () => {
  const sent: (() => void)[] = [];
  const reads = signalReads<string>(() => new Promise((_, reject) => { sent.push(() => reject(new Error("gone"))); }), {
    land: () => {},
    fail: () => reads.stop(),
  });
  reads.look();
  reads.changed();
  sent[0]();
  await new Promise<void>((turn) => setTimeout(turn));
  expect(sent.length).toBe(1);

  reads.look();
  expect(sent.length).toBe(2);
});

test("a: an act that passes a read leaves a read owed until one reaches the screen", () => {
  const turns = readTurns();
  const live = new AbortController().signal;
  turns.overtake();
  expect(turns.passed()).toBe(false);

  const older = turns.leave(live);
  turns.overtake();
  turns.overtake();
  expect([turns.passed(), older(), turns.passed()]).toEqual([true, false, true]);

  const stopped = new AbortController();
  const never = turns.leave(stopped.signal);
  stopped.abort();
  expect([never(), turns.passed()]).toEqual([false, true]);

  const newer = turns.leave(live);
  expect([newer(), turns.passed()]).toEqual([true, false]);
});

test.each([
  ["an answer", true],
  ["a failure", false],
] as const)("b: %s that left before the person's own change says nothing, and one more read leaves", async (_, answers) => {
  const { reads, sent, shown, spoke } = screen();
  reads.ask();
  reads.overtake();
  if (answers) await sent[0].answer("older");
  else await sent[0].fail();
  expect([shown, spoke, sent.length]).toEqual([[], answers ? [] : [false], 2]);

  await sent[1].answer("newer");
  expect([shown, sent.length]).toEqual([["newer"], 2]);
});

test("b: the read in flight when a write starts is stopped and says nothing", async () => {
  const { reads, sent, shown, spoke } = screen();
  reads.ask();
  const written = reads.hold();
  expect(sent[0].stopped()).toBe(true);
  await sent[0].answer("older than the write");
  expect([shown, spoke, sent.length]).toEqual([[], [], 1]);

  const end = written();
  await sent[1].answer("after the write");
  await end;
  expect(shown).toEqual(["after the write"]);
});

test("b: a read that comes back after the screen went away says nothing and starts none", async () => {
  const { reads, sent, shown, spoke } = screen();
  reads.ask();
  reads.changed();
  reads.stop();
  expect(sent[0].stopped()).toBe(true);
  await sent[0].fail();
  expect([shown, spoke, sent.length]).toEqual([[], [], 1]);
});

test("c: with no answer on screen a failed read speaks, whoever started it", async () => {
  const { reads, sent, spoke } = screen();
  reads.look();
  await sent[0].fail();
  reads.changed();
  await sent[1].fail();
  expect(spoke).toEqual([true, true]);
});

test("c: with an answer on screen, a failed read that nobody asked for says nothing", async () => {
  const { reads, sent, shown, spoke } = screen();
  reads.look();
  await sent[0].answer("the list");
  reads.changed();
  await sent[1].fail();
  reads.look();
  await sent[2].fail();
  expect([spoke, shown]).toEqual([[false, false], ["the list"]]);
});

test("c: an answer the person asked for stays owed until one lands", async () => {
  const { reads, sent, spoke } = screen();
  reads.look();
  await sent[0].answer("the list");
  reads.ask();
  reads.changed();
  await sent[1].fail();
  await sent[2].fail();
  reads.look();
  await sent[3].fail();
  expect(spoke).toEqual([true, true, true]);

  reads.changed();
  await sent[4].answer("the list again");
  reads.changed();
  await sent[5].fail();
  expect(spoke).toEqual([true, true, true, false]);
});

test("c: the read after a write speaks when it fails", async () => {
  const { reads, sent, spoke } = screen();
  reads.look();
  await sent[0].answer("the list");
  const end = reads.hold()();
  await sent[1].fail();
  await end;
  expect(spoke).toEqual([true]);
});
