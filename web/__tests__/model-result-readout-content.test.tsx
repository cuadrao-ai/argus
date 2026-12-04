import { describe, expect, test } from "bun:test";
import { createInstance } from "i18next";
import { renderToStaticMarkup } from "react-dom/server";
import SafeMarkdown from "../components/chat/SafeMarkdown";
import linkEncodings from "../../tests/fixtures/result_readouts/link_encodings.json";
import { standaloneStreamStatusVisible } from "../components/chat/chat-message-projection";
import type { Message } from "../components/chat/types";
import { type ApiMessage, type BacktestRun } from "../lib/argus-api";
import { applyBacktestJobUpdate } from "../lib/chat-backtest-jobs";
import { resultBreakdownText, resultQuickTakeText } from "../lib/result-readout-display";
import { resultReadoutFacts } from "../lib/result-readout-facts";
import { chatMessageCopyText } from "../lib/chat-message-copy-text";
import { mergeFinalTextMessage } from "../lib/chat-final-message";
import { resultReadoutContentFromMetadata } from "../lib/result-readout-content";
import { localizeArtifactFinalPayload } from "../lib/artifact-response-transport";
import en from "../public/locales/en/common.json";
import es from "../public/locales/es-419/common.json";

const bank = {
  symbols: ["DOCN"], benchmark_symbol: "SPY", asset_class: "equity",
  config_snapshot: { template: "buy_and_hold", resolved_parameters: { starting_capital: 1000 } },
  figures: { total_return_pct: 12.5, benchmark_return_pct: 20, delta_vs_benchmark_pct: -7.5,
    benchmark_comparison_claim: "lagged_benchmark", max_drawdown_pct: -25 },
};
const privateText = "PRIVATE LEGACY PROSE";
const texts = {
  en: { quick_take: "The gain came with a rough ride and trailed the benchmark.", breakdown: "Volatility describes how uneven the journey was. The worst drop measures the fall from a prior peak." },
  "es-419": { quick_take: "La ganancia vino con altibajos y quedó por debajo del referente.", breakdown: "La volatilidad describe los altibajos del recorrido. La peor caída mide el descenso desde un máximo anterior." },
};
type Surface = "quick_take" | "breakdown";
type Language = keyof typeof texts;
const envelope = (surface: Surface, language: Language) => ({ schema_version: "result_readout/v1" as const, surface, language, text: texts[language][surface] });
async function translations(language: string) {
  const i18n = createInstance();
  await i18n.init({ lng: language, fallbackLng: "en", resources: { en: { translation: en }, "es-419": { translation: es } }, interpolation: { escapeValue: false } });
  return i18n;
}
function savedMessage(surface: Surface, value?: unknown): ApiMessage {
  return { id: crypto.randomUUID(), conversation_id: crypto.randomUUID(), role: "assistant",
    created_at: new Date().toISOString(), content: privateText, metadata: {
      artifact_presentation_kind: surface === "quick_take" ? "result" : "breakdown", result_fact_bank: bank,
      ...(surface === "breakdown" ? { chat_action: { type: "show_breakdown" }, response_intent: { kind: "result_breakdown", facts: { result_fact_bank: bank } } } : {}),
      ...(value === undefined ? {} : { result_readout_content: value }),
    } };
}
function run(value?: ReturnType<typeof envelope>): BacktestRun {
  return { id: crypto.randomUUID(), status: "completed", asset_class: "equity", symbols: bank.symbols,
    benchmark_symbol: bank.benchmark_symbol, allocation_method: "equal_weight", config_snapshot: bank.config_snapshot,
    metrics: { aggregate: {}, by_symbol: {} }, figures: bank.figures, created_at: new Date().toISOString(),
    conversation_result_card: { title: "DOCN", status_label: "Simulation Complete", rows: [], actions: [], assumptions: [],
      date_range: { start: "2023-09-01", end: "2026-09-09", display: "" }, result_readout_content: value } };
}


test.each(linkEncodings)("decoded links respect the readout publication boundary: $raw", (entry) => {
  const render = (text: string) => renderToStaticMarkup(<SafeMarkdown>{text}</SafeMarkdown>);
  expect(render(entry.raw)).toContain("href=");
  if ("returned" in entry && entry.returned) {
    expect(render(`[Report](<${entry.decoded}>)`)).toContain(`href="${entry.decoded.replaceAll("&", "&amp;")}"`);
  } else {
    const html = render(`\`${entry.decoded}\``);
    expect(html).not.toContain("href=");
    expect(html).toContain(`<code>${entry.decoded}</code>`);
  }
});

for (const surface of ["quick_take", "breakdown"] as const) {
  describe(`${surface} creation-language boundary`, () => {
    const template = surface === "quick_take" ? resultQuickTakeText : resultBreakdownText;
    test.each(["en", "en-US", "EN-us", "es", "es-419", "es-MX"])("matches workspace language alias %s", async (locale) => {
      const language = locale.toLowerCase().startsWith("es") ? "es-419" : "en";
      const i18n = await translations(language);
      expect(template(resultReadoutFacts(bank), i18n.t, locale, envelope(surface, language))).toBe(texts[language][surface]);
    });
    test.each([
      { schema_version: "result_readout/v0" }, { surface: "other" }, { language: "fr" }, { language: "en-US" },
      { text: null }, { text: " " }, { text: 42 }, { private_extra: privateText },
      { source_figures: [] }, { citations: [] }, { usage: {} },
    ])("rejects malformed or failed envelopes: %j", async (patch) => {
      const i18n = await translations("en");
      expect(template(resultReadoutFacts(bank), i18n.t, "en", { ...envelope(surface, "en"), ...patch })).toBe(template(resultReadoutFacts(bank), i18n.t, "en"));
    });
    test("requires every field, rejects the other frame and unsupported workspace language", async () => {
      const i18n = await translations("en");
      const expected = template(resultReadoutFacts(bank), i18n.t, "en");
      for (const key of Object.keys(envelope(surface, "en"))) {
        const value: Record<string, unknown> = { ...envelope(surface, "en") };
        delete value[key];
        expect(template(resultReadoutFacts(bank), i18n.t, "en", value)).toBe(expected);
      }
      expect(template(resultReadoutFacts(bank), i18n.t, "en", envelope(surface === "quick_take" ? "breakdown" : "quick_take", "en"))).toBe(expected);
      expect(template(resultReadoutFacts(bank), i18n.t, "fr", envelope(surface, "en"))).not.toBe(texts.en[surface]);
    });
  });
}

describe("model readout transport", () => {
  test("job completion transports the envelope without reviving the old readout field", async () => {
    const completed = run();
    const currentJob = { id: crypto.randomUUID(), conversation_id: crypto.randomUUID(), status: "queued" as const, retryable: false };
    const [message] = applyBacktestJobUpdate([{ id: crypto.randomUUID(), role: "ai", kind: "backtest_job", backtestJob: currentJob }], {
      job: { ...currentJob, status: "succeeded", result_run_id: completed.id }, run: completed,
      result_readout_content: envelope("quick_take", "en"), result_readout: privateText as never,
    });
    const i18n = await translations("en");
    expect(resultQuickTakeText(message.result?.readoutFacts, i18n.t, "en", message.result?.readoutContent)).toBe(texts.en.quick_take);
    expect(message.content).toBe("");
  });
  test.each(["en", "es-419"] as const)("a live %s breakdown keeps the envelope through terminal localization", async (language) => {
    const i18n = await translations(language);
    const result_readout_content = envelope("breakdown", language);
    const payload = localizeArtifactFinalPayload({ assistant_response: "", result_readout_content,
      response_intent: { kind: "result_breakdown", facts: { result_fact_bank: bank } } }, i18n.t, language);
    expect(payload.assistant_response).toBe(texts[language].breakdown);
    expect(payload.result_readout_content).toEqual(result_readout_content);
  });
});


describe("transport authority and live state", () => {
  test("standalone progress still belongs to ordinary messages and tool jobs", () => {
    const olderBreakdown: Message = { id: crypto.randomUUID(), role: "ai", kind: "text", contentPresentation: "result_breakdown" };
    const latest: Message = { id: crypto.randomUUID(), role: "ai", kind: "text", content: "" };
    const toolJob: Message = { ...latest, toolJobs: [{ call_id: crypto.randomUUID(), tool_name: "backtest", artifact_id: crypto.randomUUID(),
      job: { id: crypto.randomUUID(), conversation_id: crypto.randomUUID(), status: "running", retryable: false } }] };
    for (const message of [latest, toolJob]) {
      expect(standaloneStreamStatusVisible([olderBreakdown, message], true)).toBe(true);
      expect(standaloneStreamStatusVisible([olderBreakdown, message], false)).toBe(false);
      expect(standaloneStreamStatusVisible([{ ...message, content: "An answer has begun." }], true)).toBe(false);
    }
  });
  test("a live final preserves creation language through later workspace switches", async () => {
    const saved = savedMessage("breakdown", envelope("breakdown", "en"));
    const original: Message = { id: saved.id, role: "ai", kind: "text", content: "" };
    const final = mergeFinalTextMessage({ ...original, resultReadoutContent: undefined }, {
      assistantId: original.id, finalText: "", finalActions: [], contentPresentation: "result_breakdown",
      resultReadoutContent: resultReadoutContentFromMetadata(saved.metadata), recoveryDisplay: original.recoveryDisplay,
    });
    expect(chatMessageCopyText(final, (await translations("en")).t, "en")).toBe(texts.en.breakdown);
    expect(chatMessageCopyText(final, (await translations("es-419")).t, "es-419")).not.toContain(texts.en.breakdown);
    const failedFinal = mergeFinalTextMessage(final, {
      assistantId: final.id, finalText: "", finalActions: [], resultReadoutContent: null,
    });
    expect(chatMessageCopyText(failedFinal, (await translations("en")).t, "en")).not.toContain(texts.en.breakdown);
  });
  test("live result-only finals are visible and retain the new envelope", async () => {
    const i18n = await translations("en");
    const result_readout_content = envelope("quick_take", "en");
    const payload = localizeArtifactFinalPayload({ assistant_response: "", artifact_presentation_kind: "result",
      result_fact_bank: bank, result_readout_content }, i18n.t, "en");
    expect(payload.assistant_response).toBe(texts.en.quick_take);
    expect(payload.result_readout_content).toEqual(result_readout_content);
  });
});
