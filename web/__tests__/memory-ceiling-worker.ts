import { writeSync } from "node:fs";

// Runs in a worker thread, because the print that eats the memory never
// returns to the test's own thread.
const CEILING_MB = 8192;

setInterval(() => {
  const heldMb = Math.round(process.memoryUsage.rss() / (1024 * 1024));
  if (heldMb < CEILING_MB) return;
  writeSync(
    2,
    `\nWeb tests stopped: the test process holds ${heldMb} MB, over the ${CEILING_MB} MB ceiling in __tests__/memory-ceiling-worker.ts.\n` +
      "The usual cause is a failed assertion that prints a large object without end. Run the last file alone to find it.\n",
  );
  process.kill(process.pid, "SIGKILL");
}, 100);
