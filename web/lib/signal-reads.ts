/**
 * How a screen reads the server when a signal can say that its answer changed.
 * a. No signal is lost. One that comes during a read or a write gets exactly one read after it.
 * b. An answer that left before the screen's newer state says nothing.
 * c. A failed read speaks only when the person asked or no answer is on screen.
 */

/**
 * The one order of everything that reads or changes what a screen shows. A read takes a turn when
 * it leaves, and its answer or failure reaches the screen only while no later turn has.
 */
export function readTurns() {
  let taken = 0;
  let landed = 0;
  let passed = false;
  return {
    /** Returns the check a read makes when it comes back. A read that was stopped never passes it. */
    leave(signal: AbortSignal) {
      const turn = ++taken;
      return () => {
        if (signal.aborted || turn < landed) return false;
        landed = turn;
        passed = false;
        return true;
      };
    },
    /** The person's own act is later than every read still out. */
    overtake() {
      passed ||= taken > landed;
      landed = ++taken;
    },
    /** The person's act passed a read that had not reached the screen, and none has since. */
    passed: () => passed,
  };
}

export type SignalReads = {
  /** The person asked. A read in flight answers, and its failure speaks. */
  ask: () => void;
  /** The page came back into view. A read in flight answers. */
  look: () => void;
  /** The answer changed on the server, so it takes a read that leaves after this moment. */
  changed: () => void;
  /** The person changed what the screen shows. A read in flight is older: it says nothing and one more leaves. */
  overtake: () => void;
  /**
   * A write starts: the read in flight stops and none leaves. Returns the way to end the write.
   * One read then leaves for all that was asked meanwhile, and the promise ends when it is back.
   */
  hold: () => () => Promise<void>;
  /** The screen went away. The read in flight stops and says nothing. */
  stop: () => void;
};

type Screen<T> = {
  /** An answer to show. It clears the line of a failed read, never the line of a failed act. */
  land: (answer: T) => void;
  /** With `speaks` the screen says the read failed. Without it the screen keeps what it shows. */
  fail: (error: unknown, speaks: boolean) => void;
};

/** One screen's reads of one answer, one at a time. */
export function signalReads<T>(read: (signal: AbortSignal) => Promise<T>, screen: Screen<T>): SignalReads {
  const turns = readTurns();
  let out: AbortController | null = null;
  // A read must leave after the one in flight.
  let wanted = false;
  let owed = false;
  let shown = false;
  let held = false;
  const leave = async (): Promise<void> => {
    const mine = new AbortController();
    out = mine;
    wanted = false;
    const lands = turns.leave(mine.signal);
    const answer = await read(mine.signal).then((value) => ({ value }), (error: unknown) => ({ error }));
    if (out !== mine) return;
    out = null;
    const first = lands();
    if ("error" in answer) screen.fail(answer.error, first && (owed || !shown));
    else if (first) {
      owed = false;
      shown = true;
      screen.land(answer.value);
    }
    if (wanted && !out && !held) void leave();
  };
  return {
    ask() {
      owed = true;
      if (!out && !held) void leave();
    },
    look() { if (!out && !held) void leave(); },
    changed() {
      if (out) wanted = true;
      else if (!held) void leave();
    },
    overtake() {
      turns.overtake();
      if (out) wanted = true;
    },
    hold() {
      held = true;
      out?.abort();
      out = null;
      return async () => {
        if (!held) return;
        held = false;
        owed = true;
        await leave();
      };
    },
    stop() {
      out?.abort();
      out = null;
      wanted = false;
      held = false;
    },
  };
}
