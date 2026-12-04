import React from "react";
import { expect, test } from "bun:test";
import { createInstance } from "i18next";
import { renderToStaticMarkup } from "react-dom/server";
import { I18nextProvider } from "react-i18next";
import ChatMessage from "../components/chat/ChatMessage";
import { loadSavedConversationTranscript } from "../lib/conversation-transcript-freshness";
import type { ApiMessage } from "../lib/argus-api";

test("Business history omits investing rows without changing text or the paging anchor", async () => {
  const conversationId = crypto.randomUUID();
  const privateProse = "PRIVATE LEGACY PROSE";
  const investingMetadata: NonNullable<ApiMessage["metadata"]>[] = [
    { result_card: { title: "Synthetic simulation", status_label: "Simulation Complete", actions: [], assumptions: [], rows: [],
      date_range: { start: "2025-01-01", end: "2025-12-01", display: "2025" } } },
    { artifact_presentation_kind: "result" },
    { artifact_presentation_kind: "breakdown" },
    { artifact_presentation_kind: "assumptions" },
    { artifact_presentation_kind: "confirmation" },
    { confirmation_card: { kind: "backtest" } },
    { backtest_job: { id: crypto.randomUUID(), status: "completed" } },
    { result_breakdown_source: { run_id: crypto.randomUUID() } },
    { response_intent: { kind: "result_breakdown" } },
    { chat_action: { type: "show_breakdown" } },
    { chat_action: { type: "run_backtest" } },
    { chat_action: { type: "retest_run" } },
    { result_run_id: crypto.randomUUID(), conversation_mode: "result_review" },
  ];
  const row = (content: string, metadata?: ApiMessage["metadata"]): ApiMessage => ({
    id: crypto.randomUUID(), conversation_id: conversationId, role: "assistant", content,
    created_at: "2026-12-03T12:00:00Z", metadata,
  });
  const ordinary = row("This is the saved reply.");
  const items = [ordinary, ...investingMetadata.map((metadata) => row(privateProse, metadata))];
  const transcript = await loadSavedConversationTranscript(conversationId, undefined, undefined, async () => ({
    surface: "business", next_cursor: null, items,
  }));
  expect(transcript.messages.map(({ id, content }) => [id, content])).toEqual([[ordinary.id, ordinary.content]]);
  expect(transcript.latestMessageId).toBe(items.at(-1)?.id);
  expect(transcript.apiMessages).toEqual(items);
  const i18n = createInstance();
  await i18n.init({ lng: "en", resources: { en: { translation: {} } } });
  const html = renderToStaticMarkup(<I18nextProvider i18n={i18n}>
    {transcript.messages.map((message) => <ChatMessage key={message.id} message={message} />)}
  </I18nextProvider>);
  expect(html).toContain(ordinary.content);
  expect(html).not.toContain(privateProse);
  expect(html).not.toContain("Simulation Complete");
});
