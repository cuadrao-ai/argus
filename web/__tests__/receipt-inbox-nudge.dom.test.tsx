import assert from "node:assert/strict";
import { afterAll, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { ReceiptPage } from "@/lib/business-api";
import type { BusinessDataSource } from "@/components/business-app/business-data";

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

const page = (version: string): ReceiptPage => ({ items: [], activity: { reading_count: 0, unread_count: 0, presentation: "none", pending_review_count: 0, ready_to_review_count: 0 }, version });

async function mount(mode: BusinessDataSource["mode"]) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { useReceiptInboxRefresh } = await import("@/components/business-app/useReceiptInboxRefresh");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const checks: { signal?: AbortSignal; answer: (value: ReceiptPage | null) => void }[] = [];
  const landed: (string | null | undefined)[] = [];
  const scheduled: number[] = [];
  const source: BusinessDataSource = {
    ...createFixtureBusinessDataSource(), mode,
    receiptChanges: (_known, signal) => new Promise((answer) => { checks.push({ signal, answer }); }),
  };
  const stableClock = (_fn: () => void, ms: number) => { scheduled.push(ms); return () => undefined; };
  type Props = { nudge: number; reading?: boolean; freshClock?: boolean };
  function Harness({ nudge, reading = false, freshClock = false }: Props) {
    // A minified build inlines the default clock, so the workspace hands the hook a new one on every render.
    const clock = freshClock ? (fn: () => void, ms: number) => stableClock(fn, ms) : stableClock;
    useReceiptInboxRefresh({ source, active: true, reading, businessKey: "A", nudge, clock, onRefresh: (next) => { landed.push(next?.version); } });
    return null;
  }
  const element = document.body.appendChild(document.createElement("div"));
  const root = createRoot(element);
  await act(async () => root.render(<Harness nudge={0} />));
  return {
    act, checks, landed, scheduled,
    save: (nudge: number) => act(async () => root.render(<Harness nudge={nudge} />)),
    render: (props: Props) => act(async () => root.render(<Harness {...props} />)),
    unmount: async () => { await act(async () => root.unmount()); element.remove(); },
  };
}

test("a save drops the check already out, which began before it, and checks again at once", async () => {
  const hook = await mount("live");
  try {
    await hook.act(async () => { window.dispatchEvent(new Event("focus")); });
    assert.equal(hook.checks.length, 1, "a background check is out");
    await hook.save(1);
    assert.equal(hook.checks.length, 2, "the save checks at once");
    assert.equal(hook.checks[0].signal?.aborted, true, "the older check is dropped");
    await hook.act(async () => { hook.checks[0].answer(page("before")); });
    await hook.act(async () => { hook.checks[1].answer(page("after")); });
    assert.deepEqual(hook.landed, ["after"], "only the check that began after the save lands");
  } finally {
    await hook.unmount();
  }
});

test("a sample workspace, which never checks on a timer, still reads its lists after a save", async () => {
  const hook = await mount("fixture");
  try {
    await hook.act(async () => { window.dispatchEvent(new Event("focus")); });
    assert.equal(hook.checks.length, 0, "nothing checks on its own");
    await hook.save(1);
    assert.equal(hook.checks.length, 1, "the save reads the lists");
    await hook.act(async () => { hook.checks[0].answer(page("after")); });
    assert.deepEqual(hook.landed, ["after"]);
    assert.deepEqual(hook.scheduled, [], "and nothing is put on a timer");
  } finally {
    await hook.unmount();
  }
});

test("a save's check lands though the workspace renders with a new clock before it answers", async () => {
  const hook = await mount("live");
  try {
    await hook.render({ nudge: 1, freshClock: true });
    assert.equal(hook.checks.length, 1, "the save checks at once");
    await hook.render({ nudge: 1, freshClock: true });
    await hook.act(async () => { hook.checks.at(-1)!.answer(page("after")); });
    assert.deepEqual(hook.landed, ["after"], "the render did not drop the save's check");
  } finally {
    await hook.unmount();
  }
});

test("a save's check is asked again when the schedule starts over before it answers", async () => {
  const hook = await mount("live");
  try {
    await hook.save(1);
    assert.equal(hook.checks.length, 1, "the save checks at once");
    await hook.render({ nudge: 1, reading: true });
    assert.equal(hook.checks[0].signal?.aborted, true, "the new schedule drops the check out");
    assert.equal(hook.checks.length, 2, "and asks the save's check again at once");
    await hook.act(async () => { hook.checks[1].answer(page("after")); });
    assert.deepEqual(hook.landed, ["after"]);
    await hook.render({ nudge: 1, reading: false });
    assert.equal(hook.checks.length, 2, "an answered save's check is not asked again");
  } finally {
    await hook.unmount();
  }
});
