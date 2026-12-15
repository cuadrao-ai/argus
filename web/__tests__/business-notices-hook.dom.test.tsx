import { afterAll, afterEach, beforeAll, expect, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act, StrictMode } from "react";
import { createRoot } from "react-dom/client";
import topic from "@cuadrao/shared/notice-topic.json";
import type { BusinessNotice } from "@/lib/business-notifications";
import type { NudgeClient } from "@/lib/notice-nudges";
import type { BusinessNotices } from "@/components/business-app/foundation/useBusinessNotices";

const invitation = (index: number): BusinessNotice => ({ id: `invite-${index}`, kind: "invitation_received", business_id: `business-${index}`, business_name: `Negocio ${index}`, requested_role: "viewer", unread: false });

const originalFetch = globalThis.fetch;
const originalMockAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
const cleanups: (() => Promise<void>)[] = [];
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
});
afterEach(async () => {
  for (const cleanup of cleanups.splice(0)) await cleanup();
  globalThis.fetch = originalFetch;
});
afterAll(async () => {
  if (originalMockAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
  else process.env.NEXT_PUBLIC_MOCK_AUTH = originalMockAuth;
  await GlobalRegistrator.unregister();
});

const PERSON = "7d0c2f4e-5a1b-4c3d-9e8f-000000000001";

/** The sign-in client's channel calls: it keeps each topic joined and left, and the test answers each join. */
function signIn() {
  const joined: string[] = [];
  const left: string[] = [];
  const joins: ((status: string, refusal?: Error) => void)[] = [];
  const client = {
    realtime: { setAuth: async () => undefined },
    channel: (name: string, options: { config: { private: boolean } }) => {
      joined.push(`${name} ${options.config.private ? "private" : "public"}`);
      const channel = { name, on: () => channel, subscribe: (tell: (typeof joins)[number]) => { joins.push(tell); return channel; } };
      return channel;
    },
    removeChannel: async (channel: { name: string }) => { left.push(channel.name); },
  };
  return { client: client as unknown as NudgeClient, joined, left, joins };
}

const show = (state: "visible" | "hidden") => act(async () => {
  Object.defineProperty(document, "visibilityState", { value: state, configurable: true });
  document.dispatchEvent(new Event("visibilitychange"));
});

/** The hook over a server whose list answers wait until the test sends each one. */
async function mount({ person = null, client = null, strict = false }: { person?: string | null; client?: NudgeClient | null; strict?: boolean } = {}) {
  const { useBusinessNotices } = await import("@/components/business-app/foundation/useBusinessNotices");
  const asked: { answer: (items: unknown[]) => Promise<void>; fail: (status?: number) => Promise<void> }[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    if (!String(input).endsWith("/business/notifications")) return Response.json({ updated: 0 });
    return new Promise<Response>((resolve) => {
      const send = (response: Response) => act(async () => { resolve(response); await new Promise((turn) => setTimeout(turn, 5)); });
      asked.push({
        answer: (items) => send(Response.json({ items })),
        fail: (status = 503) => send(Response.json({ code: "unavailable" }, { status })),
      });
    });
  }) as typeof fetch;
  let notices: BusinessNotices | undefined;
  const signInClient = () => client;
  function Probe({ who }: { who: string | null }) { notices = useBusinessNotices(true, who, signInClient); return null; }
  const page = (who: string | null) => strict ? <StrictMode><Probe who={who} /></StrictMode> : <Probe who={who} />;
  const root = createRoot(document.createElement("div"));
  let mounted = true;
  const leave = async () => { if (mounted) await act(async () => root.unmount()); mounted = false; };
  cleanups.push(async () => { await leave(); await show("visible"); });
  await act(async () => root.render(page(person)));
  const settle = () => act(async () => new Promise((turn) => setTimeout(turn, 5)));
  await settle();
  return {
    asked, settle, leave,
    notices: () => notices!,
    ids: () => notices!.items.map((item) => item.id),
    as: (who: string | null) => act(async () => root.render(page(who))),
    changed: async () => { const { noticesChanged } = await import("@/lib/notice-nudges"); await act(async () => noticesChanged()); },
    back: (event: "focus" | "online") => act(async () => { window.dispatchEvent(new Event(event)); }),
  };
}

test("an answer that left before an invitation was removed does not bring it back, and the list is asked again", async () => {
  const page = await mount();
  await page.asked[0].answer([invitation(1), invitation(2)]);
  expect(page.ids()).toEqual(["invite-1", "invite-2"]);

  await act(async () => page.notices().refresh());
  await page.settle();
  expect(page.asked).toHaveLength(2);
  await act(async () => page.notices().remove("invite-1"));
  await page.asked[1].answer([invitation(1), invitation(2)]);
  expect(page.ids()).toEqual(["invite-2"]);

  await page.settle();
  expect(page.asked).toHaveLength(3);
  await page.asked[2].answer([invitation(2), invitation(3)]);
  expect(page.ids()).toEqual(["invite-2", "invite-3"]);
});

test("a failure that left before an invitation was removed does not replace the list", async () => {
  const page = await mount();
  await page.asked[0].answer([invitation(1), invitation(2)]);
  await act(async () => page.notices().refresh());
  await page.settle();
  await act(async () => page.notices().remove("invite-1"));
  await page.asked[1].fail();

  expect(page.notices().load).toBe("ready");
  expect(page.ids()).toEqual(["invite-2"]);
});

test("an answer that left after the removal replaces the list", async () => {
  const page = await mount();
  await page.asked[0].answer([invitation(1), invitation(2)]);
  await act(async () => page.notices().remove("invite-1"));
  await act(async () => page.notices().refresh());
  await page.settle();
  await page.asked[1].answer([invitation(2), invitation(3)]);

  expect(page.ids()).toEqual(["invite-2", "invite-3"]);
  expect(page.asked).toHaveLength(2);
});

test("an answer that left before a notice was read does not turn it unread again", async () => {
  const page = await mount();
  const unread = { ...invitation(1), unread: true };
  await page.asked[0].answer([unread]);
  await act(async () => page.notices().refresh());
  await page.settle();
  await act(async () => page.notices().markRead(["invite-1"]));
  await page.asked[1].answer([unread]);

  expect(page.notices().items.map((item) => item.unread)).toEqual([false]);
});

test("any number of changes during a read ask for exactly one more read", async () => {
  const page = await mount();
  await page.changed();
  await page.changed();
  await page.changed();
  expect(page.asked).toHaveLength(1);

  await page.asked[0].answer([invitation(1)]);
  expect(page.asked).toHaveLength(2);
  await page.asked[1].answer([invitation(1), invitation(2)]);
  await page.settle();
  expect(page.asked).toHaveLength(2);
  expect(page.ids()).toEqual(["invite-1", "invite-2"]);

  await page.changed();
  expect(page.asked).toHaveLength(3);
});

test("changes and a removal during one read get exactly one more read between them", async () => {
  const page = await mount();
  await page.asked[0].answer([invitation(1), invitation(2)]);
  await act(async () => page.notices().refresh());
  await page.changed();
  await act(async () => page.notices().remove("invite-1"));
  await page.changed();
  expect(page.asked).toHaveLength(2);

  await page.asked[1].answer([invitation(1), invitation(2)]);
  expect([page.asked.length, page.ids()]).toEqual([3, ["invite-2"]]);
  await page.asked[2].answer([invitation(2)]);
  await page.settle();
  expect([page.asked.length, page.ids()]).toEqual([3, ["invite-2"]]);
});

test("a read that comes back after the hook unmounted starts no other", async () => {
  const page = await mount();
  await page.changed();
  await page.leave();
  await page.asked[0].answer([invitation(1)]);
  await page.settle();
  expect(page.asked).toHaveLength(1);
});

test("a return to the tab, the window or the network reads once, and a read in flight answers it", async () => {
  const page = await mount();
  await page.back("focus");
  await page.back("online");
  await show("visible");
  await page.asked[0].answer([]);
  await page.settle();
  expect(page.asked).toHaveLength(1);

  await page.back("focus");
  expect(page.asked).toHaveLength(2);
  await page.asked[1].answer([]);
  await page.back("online");
  expect(page.asked).toHaveLength(3);
  await page.asked[2].answer([]);
  await show("visible");
  expect(page.asked).toHaveLength(4);
});

test("a failed read keeps the list and what is unread, and the next event reads again", async () => {
  const page = await mount();
  const unread = { ...invitation(1), unread: true };
  await page.asked[0].answer([unread, invitation(2)]);
  await act(async () => page.notices().refresh());
  await page.asked[1].fail();

  expect(page.notices().load).toBe("ready");
  expect(page.notices().items.map((item) => [item.id, item.unread])).toEqual([["invite-1", true], ["invite-2", false]]);
  expect(page.asked).toHaveLength(2);

  await page.back("focus");
  expect(page.asked).toHaveLength(3);
  await page.asked[2].answer([invitation(3)]);
  expect(page.ids()).toEqual(["invite-3"]);
});

test("a first read that fails says so, and a retry reads again", async () => {
  const page = await mount();
  await page.asked[0].fail();
  expect([page.notices().load, page.ids()]).toEqual(["failed", []]);

  await act(async () => page.notices().retry());
  expect(page.notices().load).toBe("loading");
  await page.asked[1].answer([invitation(1)]);
  expect([page.notices().load, page.ids()]).toEqual(["ready", ["invite-1"]]);
});

test("with no list yet, a read that a change started says so when it fails", async () => {
  const page = await mount();
  await page.changed();
  await page.asked[0].fail();
  await act(async () => page.notices().retry());
  expect([page.notices().load, page.asked.length]).toEqual(["loading", 2]);

  await page.asked[1].fail();
  expect([page.notices().load, page.asked.length]).toEqual(["failed", 2]);
});

test.each([
  ["before", true],
  ["after", false],
] as const)("with no list yet, a read that fails %s a change arrives gives way to the list the change's read brings", async (_, failsFirst) => {
  const page = await mount();
  if (failsFirst) {
    await page.asked[0].fail();
    expect(page.notices().load).toBe("failed");
  }
  await page.changed();
  if (!failsFirst) await page.asked[0].fail();
  expect(page.asked).toHaveLength(2);

  await page.asked[1].answer([invitation(1)]);
  expect([page.notices().load, page.ids()]).toEqual(["ready", ["invite-1"]]);
});

test("a kind this build does not know is left out, and a known kind with another shape fails the read", async () => {
  const page = await mount();
  await page.asked[0].answer([invitation(1), { id: "later-1", kind: "a_kind_from_later", unread: true }, invitation(2)]);
  expect([page.notices().load, page.ids()]).toEqual(["ready", ["invite-1", "invite-2"]]);

  await act(async () => page.notices().refresh());
  await page.asked[1].answer([{ id: "invite-3", kind: "invitation_received" }]);
  expect(page.ids()).toEqual(["invite-1", "invite-2"]);
});

test("the hook joins the person's own private topic, reads on each join and each nudge, and leaves when it unmounts", async () => {
  const push = signIn();
  const page = await mount({ person: PERSON, client: push.client });
  expect(push.joined).toEqual([`${topic.prefix}${PERSON} private`]);
  await page.asked[0].answer([]);

  await act(async () => push.joins[0]("SUBSCRIBED"));
  expect(page.asked).toHaveLength(2);
  await page.asked[1].answer([]);
  await act(async () => push.joins[0]("SUBSCRIBED"));
  expect(page.asked).toHaveLength(3);
  await page.asked[2].answer([]);
  await page.changed();
  expect(page.asked).toHaveLength(4);

  await page.leave();
  expect(push.left).toEqual([`${topic.prefix}${PERSON}`]);
  expect(push.joined).toHaveLength(1);
});

test("a hidden tab leaves the topic and asks nothing, and coming back joins again and reads", async () => {
  const push = signIn();
  const page = await mount({ person: PERSON, client: push.client });
  await page.asked[0].answer([]);

  await show("hidden");
  expect(push.left).toHaveLength(1);
  await page.back("focus");
  await page.back("online");
  await page.settle();
  expect([page.asked.length, push.joined.length]).toEqual([1, 1]);

  await show("visible");
  await page.settle();
  expect([page.asked.length, push.joined.length, push.left.length]).toEqual([2, 2, 1]);
});

test("a join the server refuses is left, and the events still read", async () => {
  const push = signIn();
  const page = await mount({ person: PERSON, client: push.client });
  await page.asked[0].answer([]);
  await act(async () => push.joins[0]("CHANNEL_ERROR", new Error("Unauthorized")));
  expect([push.joined.length, push.left.length]).toEqual([1, 1]);

  await page.back("focus");
  expect(page.asked).toHaveLength(2);
  await page.leave();
  expect(push.left).toHaveLength(1);
});

test("when the server has no bell, the hook leaves the topic and no event asks again", async () => {
  const push = signIn();
  const page = await mount({ person: PERSON, client: push.client });
  await page.asked[0].answer([invitation(1)]);
  await page.changed();
  await page.changed();
  await page.asked[1].fail(404);

  expect(push.left).toHaveLength(1);
  expect(page.ids()).toEqual(["invite-1"]);
  await page.changed();
  await page.back("focus");
  await show("visible");
  await page.settle();
  expect([page.asked.length, push.joined.length]).toEqual([2, 1]);
});

test("without a person or without a sign-in client nothing is joined, and the person leaving leaves the topic", async () => {
  const push = signIn();
  const page = await mount({ client: push.client });
  expect(push.joined).toEqual([]);
  await page.leave();
  await mount({ person: PERSON });

  const signedIn = await mount({ person: PERSON, client: push.client });
  expect(push.joined).toHaveLength(1);
  await signedIn.as(PERSON);
  await signedIn.settle();
  expect([push.joined.length, push.left.length]).toEqual([1, 0]);
  await signedIn.as(null);
  await signedIn.settle();
  expect([push.joined.length, push.left.length]).toEqual([1, 1]);
});

test("mounting twice as React does in development, many times over, leaves no channel", async () => {
  const push = signIn();
  for (let visit = 0; visit < 10; visit += 1) {
    const page = await mount({ person: PERSON, client: push.client, strict: true });
    expect(push.joined.length - push.left.length).toBe(1);
    await page.leave();
    expect(push.joined.length - push.left.length).toBe(0);
  }
  expect(push.joined).toHaveLength(10);
});
