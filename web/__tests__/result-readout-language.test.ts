import { describe, expect, test } from "bun:test";
import { createInstance } from "i18next";
import en from "../public/locales/en/common.json";
import es from "../public/locales/es-419/common.json";
import { resultReadoutFacts } from "../lib/result-readout-facts";
import { resultBreakdownText, resultQuickTakeText } from "../lib/result-readout-display";
import { hydrateMessagesFromApi } from "../components/chat/chat-message-projection";

const originalProse = "PRIVATE ENGLISH PROSE MUST NEVER RENDER";
const config = {
  template: "dca_accumulation", timeframe: "1D",
  side: "long", allocation_method: "equal_weight",
  start_date: "2025-01-02", end_date: "2025-12-31",
  resolved_parameters: { starting_capital: 500, recurring_contribution: 200, cadence: "monthly" },
};
const bank = {
  symbols: ["AAPL"], benchmark_symbol: "SPY", asset_class: "equity",
  config_snapshot: config,
  metrics: { aggregate: {
    performance: { total_return_pct: 12.5, benchmark_return_pct: 8, delta_vs_benchmark_pct: 3.2 },
    risk: { max_drawdown_pct: -7.6 },
  }, by_symbol: {} },
  // The reader boundary's one-decimal figures, as every public payload carries them.
  figures: { total_return_pct: 12.5, benchmark_return_pct: 8.0, delta_vs_benchmark_pct: 3.2, benchmark_comparison_claim: "beat_benchmark", max_drawdown_pct: -7.6 },
  result_card: { quick_take: originalProse, execution_costs: { fee_bps: 10, slippage_bps: 5 } },
};

async function translator(language: string) {
  const i18n = createInstance();
  await i18n.init({ lng: language, resources: { en: { translation: en }, "es-419": { translation: es } }, interpolation: { escapeValue: false } });
  return i18n.t;
}

describe("persisted result presentation (#531)", () => {
  test.each(["en", "es-419"])("voices the same typed DCA facts in %s", async (language) => {
    const t = await translator(language);
    const facts = resultReadoutFacts(bank);
    const text = resultQuickTakeText(facts, t, language);
    const breakdown = resultBreakdownText(facts, t, language);
    expect(text).toContain("AAPL");
    expect(text).toContain("SPY");
    // The comparison belongs to the engine. Do not recompute 12.5 - 8 here.
    expect(text).toContain("3.2");
    expect(text).not.toContain("4.5");
    expect(text).not.toContain(originalProse);
    expect(breakdown).toContain("500");
    expect(breakdown).toContain("200");
    expect(breakdown).toContain("10");
    expect(breakdown).toContain("5");
    expect(text).toContain(t("chat.strategy_type.dca_accumulation"));
    expect(breakdown).toContain(t("chat.confirmation.contribution_periods.monthly"));
  });

  test("missing metrics stay unavailable instead of reviving private prose", async () => {
    const t = await translator("es-419");
    const text = resultQuickTakeText(resultReadoutFacts({ quick_take: originalProse }), t, "es-419");
    expect(text).toBe(t("chat.result_readout.unavailable"));
    expect(text).not.toContain(originalProse);
  });

  test("typed indicator periods and thresholds remain visible in Spanish", async () => {
    const facts = resultReadoutFacts({ ...bank, config_snapshot: {
      ...config, template: "rsi_mean_reversion",
      resolved_parameters: { indicator: "rsi", indicator_period: 14, entry_threshold: 30, exit_threshold: 70 },
    } });
    const text = resultBreakdownText(facts, await translator("es-419"), "es-419");
    expect(text).toContain("RSI(14) igual o inferior a 30");
    expect(text).toContain("RSI(14) igual o superior a 70");
  });

  test("voices the full typed signal rule group in Spanish", async () => {
    const facts = resultReadoutFacts({ ...bank, config_snapshot: {
      ...config, template: "signal_strategy", resolved_strategy: {
        strategy_type: "signal_strategy", rule_spec: {
          entry: { combinator: "all", conditions: [
            { left: { kind: "indicator", key: "sma", period: 20 }, operator: "cross_above", right: { kind: "indicator", key: "ema", period: 50 } },
            { left: { kind: "price", field: "close" }, operator: "gt", right: 100 },
          ] },
        },
      },
    } });
    const text = resultBreakdownText(facts, await translator("es-419"), "es-419");
    expect(text).toContain("SMA(20) cruza por encima de EMA(50) y Cierre es superior a 100");
    expect(text).not.toContain(originalProse);
  });

  test.each([
    ["en", `The modeled fees were ${bank.result_card.execution_costs.fee_bps} bps.`],
    ["es-419", `Las comisiones modeladas fueron de ${bank.result_card.execution_costs.fee_bps} bps.`],
  ])("preserves the voiced %s factual answer when its fact bank is context", (language, answer) => {
    const message = hydrateMessagesFromApi([{
      id: crypto.randomUUID(), conversation_id: crypto.randomUUID(), role: "assistant",
      content: answer, created_at: new Date().toISOString(),
      metadata: {
        artifact_presentation_kind: null,
        conversation_mode: "guide", result_run_id: crypto.randomUUID(), result_fact_bank: bank,
        response_intent: {
          kind: "beginner_guidance",
          facts: { fact_key: "fee_bps", fee_bps: `${bank.result_card.execution_costs.fee_bps} bps`, language },
        },
      },
    }]).messages[0];
    expect(message.content).toBe(answer);
    expect(message.contentPresentation).not.toBe("result_readout");
    expect(message.resultReadoutFacts).toBeUndefined();
  });
});
