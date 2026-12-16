/**
 * "This person's notices changed." The server says it with an empty message on
 * the person's own private topic, and a page says it after the person's own
 * action. It carries no notice: whoever shows notices reads the server again.
 */

import topic from "@cuadrao/shared/notice-topic.json";
import type { RealtimeChannel, SupabaseClient } from "@supabase/supabase-js";

import { getSupabaseClient } from "@/lib/supabase-client";

export type NudgeClient = Pick<SupabaseClient, "channel" | "removeChannel" | "realtime">;

const listeners = new Set<() => void>();

/** Runs `changed` each time the person's notices may differ from the last read. Returns the way to stop. */
export function onNoticesChanged(changed: () => void): () => void {
  listeners.add(changed);
  return () => { listeners.delete(changed); };
}

export function noticesChanged(): void {
  for (const changed of [...listeners]) changed();
}

/** The signed-in person's client. A mocked sign-in has no session to listen with, so it has none. */
export function nudgeClient(): NudgeClient | null {
  return process.env.NEXT_PUBLIC_MOCK_AUTH === "true" ? null : getSupabaseClient();
}

/**
 * Joins the person's topic. Every join, every rejoin and every nudge says the
 * notices changed. A join the server refuses leaves by itself. Returns the way to leave.
 */
export function listenForNoticeNudges(client: NudgeClient, userId: string): () => void {
  let channel: RealtimeChannel | null = null;
  let left = false;
  const leave = () => {
    left = true;
    if (channel) void client.removeChannel(channel);
    channel = null;
  };
  const join = async () => {
    // A private topic is joined with the person's token, so the client takes it from the session first.
    await client.realtime.setAuth();
    if (left) return;
    channel = client.channel(`${topic.prefix}${userId}`, { config: { private: true } });
    channel.on("broadcast", { event: "*" }, noticesChanged).subscribe((status, refusal) => {
      if (status === "SUBSCRIBED") noticesChanged();
      // Only the answer to a join carries an error. A dropped connection carries none, and the client rejoins by itself.
      else if (status === "CHANNEL_ERROR" && refusal instanceof Error) leave();
    });
  };
  // A client that cannot join leaves the page on its events alone.
  join().catch(() => undefined);
  return leave;
}
