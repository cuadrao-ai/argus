export type Lanes = {
  /** Fills any free lane now, for a file asked for while others are in flight. */
  wake: () => void;
  /** Settles once nothing waits and nothing is in flight. */
  idle: Promise<void>;
};

/**
 * Runs up to `lanes` files at once, started in arrival order. `next` is read
 * again whenever a lane frees or `wake` is called, so a file that arrives
 * during a run takes the first free lane. `run` marks its file as taken before
 * its first await, or `next` would hand the same file to two lanes. A thrown
 * `run` frees its lane and does not drop the files behind it.
 */
export function runLanes<T>(lanes: number, next: () => T | undefined, run: (item: T) => Promise<void>): Lanes {
  let inFlight = 0;
  let settle!: () => void;
  const idle = new Promise<void>((resolve) => { settle = resolve; });
  let done = false;
  const wake = () => {
    // A file asked for after the run ended belongs to the next run.
    if (done) return;
    while (inFlight < lanes) {
      const item = next();
      if (item === undefined) break;
      inFlight += 1;
      // One file's failure is that file's. The files behind it still upload.
      void run(item).catch(() => undefined).then(() => {
        inFlight -= 1;
        wake();
      });
    }
    if (inFlight === 0) {
      done = true;
      settle();
    }
  };
  wake();
  return { wake, idle };
}
