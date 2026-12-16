import { afterEach, expect, test } from "bun:test";
import { RealtimeClient } from "@supabase/supabase-js";
import topic from "@cuadrao/shared/notice-topic.json";
import { listenForNoticeNudges, noticesChanged, nudgeClient, onNoticesChanged, type NudgeClient } from "@/lib/notice-nudges";

const PERSON = "7d0c2f4e-5a1b-4c3d-9e8f-000000000001";
const TOPIC = `realtime:${topic.prefix}${PERSON}`;
const TOKEN = "the-person-token";
const OPEN = 1;
const CLOSED = 3;

type Frame = { data: string };
type Join = { topic: string; private: unknown; token: unknown };

/** The push server behind the real client: one socket that answers joins and leaves, and keeps each join it was sent. */
class Line {
  static all: Line[] = [];
  static joins: Join[] = [];
  static refuses = false;
  readyState = 0;
  binaryType = "arraybuffer";
  onopen: (() => void) | null = null;
  onmessage: ((frame: Frame) => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  onerror: (() => void) | null = null;

  constructor() {
    Line.all.push(this);
    queueMicrotask(() => { this.readyState = OPEN; this.onopen?.(); });
  }

  send(raw: string | ArrayBuffer) {
    if (typeof raw !== "string") return;
    const [joinRef, ref, sentTo, event, payload] = JSON.parse(raw) as [string | null, string, string, string, { config?: { private?: unknown }; access_token?: unknown }];
    if (event === "phx_join") Line.joins.push({ topic: sentTo, private: payload.config?.private, token: payload.access_token });
    if (event !== "phx_join" && event !== "phx_leave" && event !== "heartbeat") return;
    const refused = event === "phx_join" && Line.refuses;
    const reply = [joinRef, ref, sentTo, "phx_reply", { status: refused ? "error" : "ok", response: refused ? { reason: "Unauthorized" } : {} }];
    // An answer takes a moment, as it does over a network.
    setTimeout(() => { if (this.readyState === OPEN) this.onmessage?.({ data: JSON.stringify(reply) }); }, 3);
  }

  /** The empty message the database trigger sends. */
  nudge() {
    this.onmessage?.({ data: JSON.stringify([null, null, TOPIC, "broadcast", { event: "changed", payload: {}, type: "broadcast" }]) });
  }

  close() {
    if (this.readyState === CLOSED) return;
    this.readyState = CLOSED;
    queueMicrotask(() => this.onclose?.({ code: 1000 }));
  }

  /** The connection is lost with no goodbye. */
  drop() {
    this.readyState = CLOSED;
    this.onclose?.({ code: 1006 });
  }
}

const turn = () => new Promise((resolve) => setTimeout(resolve, 5));
async function until(ready: () => boolean, what: string) {
  for (let turns = 0; turns < 200 && !ready(); turns += 1) await turn();
  if (!ready()) throw new Error(`never happened: ${what}`);
}

const leaves: (() => void)[] = [];
afterEach(async () => {
  for (const leave of leaves.splice(0)) leave();
  await until(() => Line.all.every((line) => line.readyState === CLOSED), "every socket closed");
  Line.all = [];
  Line.joins = [];
  Line.refuses = false;
});

/** The real push client over the double, wired as the sign-in client wires its own. */
function page() {
  const realtime = new RealtimeClient("ws://push.test/socket", { params: { apikey: "anon" }, accessToken: async () => TOKEN, transport: Line as never, reconnectAfterMs: () => 5 });
  const client = { realtime, channel: (name: string, options: never) => realtime.channel(name, options), removeChannel: (channel: never) => realtime.removeChannel(channel) } as unknown as NudgeClient;
  let heard = 0;
  leaves.push(onNoticesChanged(() => { heard += 1; }));
  const listen = () => {
    const leave = listenForNoticeNudges(client, PERSON);
    leaves.push(leave);
    return leave;
  };
  return {
    listen,
    heard: () => heard,
    channels: () => realtime.getChannels().map((channel) => `${channel.topic} ${channel.state}`),
    line: () => Line.all.find((line) => line.readyState === OPEN)!,
    openLines: () => Line.all.filter((line) => line.readyState !== CLOSED).length,
  };
}

test("the join goes to the person's own private topic with their token, and a join, a nudge and a rejoin each say the notices changed", async () => {
  const push = page();
  const leave = push.listen();
  await until(() => push.heard() === 1, "the join");
  expect(Line.joins).toEqual([{ topic: TOPIC, private: true, token: TOKEN }]);

  push.line().nudge();
  expect(push.heard()).toBe(2);

  push.line().drop();
  await until(() => push.heard() === 3, "the rejoin after the connection came back");
  expect(Line.joins).toHaveLength(2);
  expect(push.channels()).toEqual([`${TOPIC} joined`]);

  leave();
  await until(() => push.channels().length === 0, "the channel gone");
  await until(() => push.openLines() === 0, "the socket closed");
  expect(push.heard()).toBe(3);
});

test("a mount, an unmount and a mount in one turn keep one live channel, and many joins and leaves keep none", async () => {
  const push = page();
  push.listen()();
  const second = push.listen();
  await until(() => push.heard() === 1, "the one join");
  await turn();
  expect(Line.joins).toHaveLength(1);
  expect(push.channels()).toEqual([`${TOPIC} joined`]);

  second();
  const third = push.listen();
  await until(() => push.heard() === 2, "the join after a leave in the same turn");
  expect(push.channels()).toEqual([`${TOPIC} joined`]);
  push.line().nudge();
  expect(push.heard()).toBe(3);

  third();
  for (let visit = 0; visit < 20; visit += 1) {
    const leave = push.listen();
    if (visit % 3 === 0) await turn();
    leave();
  }
  await until(() => push.channels().length === 0 && push.openLines() === 0, "no channel and no socket");
  await turn();
  expect(push.channels()).toEqual([]);
  expect(push.openLines()).toBe(0);
});

test("a join the server refuses leaves the topic, closes the socket and says nothing", async () => {
  Line.refuses = true;
  const push = page();
  push.listen();
  await until(() => Line.joins.length === 1 && push.channels().length === 0 && push.openLines() === 0, "the refused channel gone");
  await turn();
  expect(Line.joins).toHaveLength(1);
  expect(push.heard()).toBe(0);
});

test("every surface that listens hears a change, and one that stopped hears nothing", () => {
  const heard: string[] = [];
  const stopBell = onNoticesChanged(() => heard.push("bell"));
  const stopList = onNoticesChanged(() => heard.push("list"));
  noticesChanged();
  stopList();
  noticesChanged();
  stopBell();
  noticesChanged();
  expect(heard).toEqual(["bell", "list", "bell"]);
});

test("a mocked sign-in has no client to listen with, even in a build that names a sign-in service", () => {
  const names = ["NEXT_PUBLIC_MOCK_AUTH", "NEXT_PUBLIC_SUPABASE_URL", "NEXT_PUBLIC_SUPABASE_ANON_KEY"] as const;
  const before = names.map((name) => process.env[name]);
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  process.env.NEXT_PUBLIC_SUPABASE_URL = "http://127.0.0.1:9";
  process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = "a-local-test-key";
  try {
    expect(nudgeClient() === null).toBe(true);
  } finally {
    names.forEach((name, index) => {
      if (before[index] === undefined) delete process.env[name];
      else process.env[name] = before[index];
    });
  }
});
