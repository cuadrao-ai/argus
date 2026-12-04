import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

import type { ApiMessage } from "../lib/argus-api";
import {
  RETEST_ACTION_LABEL_KEY,
  RETEST_CONTRACT_VERSION,
  RETEST_WINDOW_POLICY,
  applyRetestReceipt,
  retestActionOption,
  retestReceiptContextLine,
  retestReceiptFromFinalPayload,
  retestReceiptFromMetadata,
  settleRetestReceiptProjection,
} from "../lib/chat-retest";
import { hydrateMessagesFromApi } from "../components/chat/chat-message-projection";
import { omnisearchActionHandlers } from "../components/chat/omnisearch-actions";
import {
  normalizeDurableRetryActionHistory,
  retryLastTurnActionFromMetadata,
  retryLastTurnChatActionFromAction,
} from "../lib/chat-retry-actions";
import {
  recoveryDisplayFromMetadata,
  retryableAssistantRecoveryCode,
} from "../lib/chat-recovery-display";
import type { ChatActionOption, Message } from "../components/chat/types";

const root = join(import.meta.dir, "..");
const RECEIPT_METADATA = {
  contract_version: RETEST_CONTRACT_VERSION,
  window_policy: RETEST_WINDOW_POLICY,
  source_run_id: "run-42",
  symbols: ["GLD"],
  strategy_family: "buy_and_hold",
  timeframe: "1D",
  original_date_range: { start: "2024-01-01", end: "2024-12-31" },
  requested_date_range: { start: "2024-01-01", end: "2026-07-31" },
  effective_date_range: { start: "2024-01-01", end: "2026-06-30" },
  duration_days: 911,
  duration: { unit: "year", count: 2.5, approximate: true },
};
const PERSISTED_ACTION = {
  type: "retest_run",
  label: null,
  labelKey: RETEST_ACTION_LABEL_KEY,
  payload: {
    source_run_id: "run-42",
    window_policy: RETEST_WINDOW_POLICY,
    contract_version: RETEST_CONTRACT_VERSION,
  },
  presentation: null,
};

function localeStrings(language: "en" | "es-419"): Record<string, string> {
  const bundle = JSON.parse(
    readFileSync(join(root, `public/locales/${language}/common.json`), "utf-8"),
  );
  const flat: Record<string, string> = {};
  const walk = (value: unknown, prefix: string) => {
    if (typeof value === "string") {
      flat[prefix] = value;
      return;
    }
    if (typeof value === "object" && value !== null) {
      for (const [key, nested] of Object.entries(value)) {
        walk(nested, prefix ? `${prefix}.${key}` : key);
      }
    }
  };
  walk(bundle, "");
  return flat;
}

function translator(language: "en" | "es-419") {
  const strings = localeStrings(language);
  return (key: string, defaultValue: string, options?: Record<string, unknown>) => {
    const count = typeof options?.count === "number" ? options.count : null;
    const resolved =
      (count !== null
        ? strings[`${key}_${count === 1 ? "one" : "other"}`]
        : undefined) ??
      strings[key] ??
      defaultValue;
    return Object.entries(options ?? {}).reduce(
      (text, [name, value]) =>
        text.replace(new RegExp(`\\{\\{${name}\\}\\}`, "g"), String(value)),
      resolved,
    );
  };
}

function userActionMessage(overrides: Partial<ApiMessage> = {}): ApiMessage {
  return {
    id: "user-retest-1",
    conversation_id: "conversation-1",
    role: "user",
    content: "Retest with current data",
    created_at: "2026-07-31T00:00:00Z",
    metadata: {
      chat_action: PERSISTED_ACTION,
      retest_receipt: RECEIPT_METADATA,
    },
    ...overrides,
  } as ApiMessage;
}

describe("typed retest transport", () => {
  test("submitted action carries identity and policy only", () => {
    const action = retestActionOption("run-42");

    expect(RETEST_CONTRACT_VERSION).toBe("argus_retest_run/v2");
    expect(RETEST_WINDOW_POLICY).toBe(
      "preserve_start_ending_latest_available",
    );
    expect(action.type).toBe("retest_run");
    expect(action.labelKey).toBe(RETEST_ACTION_LABEL_KEY);
    expect(action.payload).toEqual({
      source_run_id: "run-42",
      window_policy: "preserve_start_ending_latest_available",
      contract_version: "argus_retest_run/v2",
    });
    expect(Object.keys(action.payload ?? {})).toHaveLength(3);
  });

  test("retest submits only after the source conversation is ready", async () => {
    const sent: Array<[string, ChatActionOption | undefined]> = [];
    let ready = true;
    const handlers = omnisearchActionHandlers(() => ({
      closeOverlay: () => {},
      loadConversation: async () => {},
      send: (text, action) => {
        sent.push([text, action]);
        return true;
      },
      isSourceConversationReady: () => ready,
    }));

    await handlers.retest("conversation-1", "run-42");
    ready = false;
    await handlers.retest("conversation-1", "run-99");

    expect(sent).toHaveLength(1);
    expect(sent[0][1]?.payload?.source_run_id).toBe("run-42");
  });
});

describe("retest receipt projection", () => {
  test("receipt hydrates from persisted structured metadata", () => {
    const receipt = retestReceiptFromMetadata({
      retest_receipt: RECEIPT_METADATA,
    });

    expect(receipt).toEqual({
      sourceRunId: "run-42",
      symbols: ["GLD"],
      strategyFamily: "buy_and_hold",
      durationDays: 911,
      duration: { unit: "year", count: 2.5, approximate: true },
      cadence: null,
      timeframe: "1D",
      period: {
        originalDateRange: { start: "2024-01-01", end: "2024-12-31" },
        requestedDateRange: { start: "2024-01-01", end: "2026-07-31" },
        effectiveDateRange: { start: "2024-01-01", end: "2026-06-30" },
        durationDays: 911,
        duration: { unit: "year", count: 2.5, approximate: true },
      },
    });
  });

  test("incomplete receipt metadata renders no second line", () => {
    expect(retestReceiptFromMetadata({})).toBeNull();
    expect(
      retestReceiptFromMetadata({
        retest_receipt: { source_run_id: "run-42" },
      }),
    ).toBeNull();
  });

  test("EN and es-419 context lines hydrate equivalently", () => {
    const receipt = retestReceiptFromMetadata({
      retest_receipt: RECEIPT_METADATA,
    })!;

    expect(retestReceiptContextLine(receipt, translator("en"), "en")).toBe(
      "GLD · Buy and hold · Jan 1, 2024 – Dec 31, 2024 → Jan 1, 2024 – Jun 30, 2026 · about 2.5 years",
    );
    expect(
      retestReceiptContextLine(receipt, translator("es-419"), "es-419"),
    ).toBe(
      "GLD · Comprar y mantener · 1 ene 2024 – 31 dic 2024 → 1 ene 2024 – 30 jun 2026 · aproximadamente 2.5 años",
    );
  });

  test("legacy persisted receipts keep their reload-safe duration context", () => {
    const receipt = retestReceiptFromMetadata({
      retest_receipt: {
        contract_version: "argus_retest_run/v1",
        window_policy: "same_duration_ending_today",
        source_run_id: "run-legacy",
        symbols: ["GLD"],
        strategy_family: "buy_and_hold",
        timeframe: "1D",
        duration_days: 365,
        duration: { unit: "year", count: 1 },
      },
    });

    expect(receipt?.period).toBeNull();
    expect(retestReceiptContextLine(receipt!, translator("en"), "en")).toBe(
      "GLD · Buy and hold · same 1-year duration",
    );
  });

  test("reload omits the retired Retest row and its generated prompt", () => {
    expect(hydrateMessagesFromApi([userActionMessage()]).messages).toEqual([]);
  });

  test("a terminal response settles optimistic presentation without inventing facts", () => {
    const optimistic = [
      {
        id: "user-retest-1",
        role: "user",
        kind: "action",
        content: "Retest with current data",
        selectedAction: retestActionOption("run-42"),
        retestReceiptPending: true,
      },
    ] as Array<Message & { retestReceiptPending?: boolean }>;

    const settled = applyRetestReceipt(optimistic, "user-retest-1", null);

    expect(settled[0].retestReceiptPending).toBeFalse();
    expect(settled[0].retestReceipt).toBeUndefined();
  });

  test("the turn's own response supplies the optimistic receipt", () => {
    const optimistic = [
      {
        id: "user-retest-1",
        role: "user",
        kind: "action",
        content: "Retest with current data",
        selectedAction: retestActionOption("run-42"),
        retestReceiptPending: true,
      },
    ] as Array<Message & { retestReceiptPending?: boolean }>;

    const patched = applyRetestReceipt(
      optimistic,
      "user-retest-1",
      retestReceiptFromFinalPayload({ retest_receipt: RECEIPT_METADATA }),
    );

    expect(patched[0].retestReceiptPending).toBeFalse();
    expect(patched[0].retestReceipt?.symbols).toEqual(["GLD"]);
  });

  test("receipt settlement leaves unrelated action turns byte-for-byte unchanged", () => {
    const unrelated: Message[] = [
      {
        id: "user-action-1",
        role: "user",
        kind: "action",
        content: "Explain result",
        selectedAction: { label: "Explain result", type: "show_breakdown" },
      },
    ];

    expect(applyRetestReceipt(unrelated, "user-action-1", null)).toBe(unrelated);
  });

  test("transport-ambiguity fallback settles the preserved optimistic Retest turn", () => {
    const optimistic: Message[] = [
      {
        id: "user-retest-1",
        role: "user",
        kind: "action",
        content: "Retest with current data",
        selectedAction: retestActionOption("run-42"),
        retestReceiptPending: true,
      },
      { id: "assistant-local", role: "ai", kind: "text", content: "" },
    ];
    const fallback: Message = {
      id: "load-failure",
      role: "ai",
      kind: "text",
      content: "Could not load.",
    };

    const settled = settleRetestReceiptProjection(
      (current) => [
        ...current.filter((message) => message.id !== "assistant-local"),
        fallback,
      ],
      optimistic,
      "user-retest-1",
    );

    expect(settled[0].retestReceiptPending).toBeFalse();
    expect(settled[1]).toEqual(fallback);
  });
});

describe("retest failure recovery", () => {
  test("durable retry replays the typed action, not display prose", () => {
    const retryAction: ChatActionOption = {
      label: "Retry",
      type: "retry_last_turn",
      payload: {
        message: "Retest with current data",
        request_message_id: "user-retest-1",
        chat_action: PERSISTED_ACTION,
      },
    };

    const replay = retryLastTurnChatActionFromAction(retryAction);

    expect(replay?.type).toBe("retest_run");
    expect(replay?.payload).toEqual(PERSISTED_ACTION.payload);
  });

  test("the live failure frame keeps the amber assistant recovery block", () => {
    // Mirrors ChatInterface's `final` branch for the retest failure payload.
    const finalPayload = {
      stage_outcome: "ready_to_respond",
      assistant_response:
        "Something went wrong. Your conversation is saved. Please try again.",
      message_id: "assistant-failed",
      recovery: { code: "runtime_failure", retryable: true },
      retry_last_turn: {
        message: "Retest with current data",
        action: PERSISTED_ACTION,
      },
    };
    const retry = retryLastTurnActionFromMetadata(finalPayload, {
      assistantMessageId: "assistant-failed",
    });
    const rendered = normalizeDurableRetryActionHistory([
      { id: "user-retest-1", role: "user", kind: "action", content: "Retest with current data" },
      {
        id: "assistant-failed",
        role: "ai",
        kind: "text",
        content: finalPayload.assistant_response,
        recoveryDisplay: recoveryDisplayFromMetadata(finalPayload),
        assistantRecoveryCode: retryableAssistantRecoveryCode(finalPayload.recovery),
        actions: retry ? [retry] : undefined,
      },
    ]);

    expect(rendered).toHaveLength(2);
    expect(rendered[1].assistantRecoveryCode).toBe("runtime_failure");
    expect(
      retryLastTurnChatActionFromAction(rendered[1].actions?.[0])?.type,
    ).toBe("retest_run");
  });
});
