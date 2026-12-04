import { describe, expect, test } from "bun:test";
import { benchmarkClaim, figureText, signedPercentText } from "../lib/result-figures";
import { resultReadoutFacts } from "../lib/result-readout-facts";

/** A reader payload as the backend ships it: two-decimal metrics beside the
 * one-decimal figures the reader boundary rounded from them. */
function bank(figures: Record<string, unknown>) {
  return {
    symbols: ["AAPL"], benchmark_symbol: "SPY", asset_class: "equity",
    config_snapshot: { template: "buy_and_hold", start_date: "2023-01-03", end_date: "2024-12-31" },
    metrics: { aggregate: {
      performance: { total_return_pct: 53.44, benchmark_return_pct: 7.1, delta_vs_benchmark_pct: 46.35 },
      risk: { max_drawdown_pct: -18.35 },
    } },
    figures,
  };
}

describe("result figures are rounded once, by the backend (#533)", () => {
  test("the client prints a figure's digits and only adds locale separators", () => {
    expect(figureText(46.4, "en")).toBe("46.4");
    expect(figureText(46.4, "es-419")).toBe("46.4");
    expect(figureText(1234.6, "en")).toBe("1,234.6");
    expect(figureText(1234.6, "es")).toBe("1234,6");
    expect(signedPercentText(53.4, "en")).toBe("+53.4%");
    expect(signedPercentText(-18.4, "es-419")).toBe("-18.4%");
    expect(benchmarkClaim("lagged_benchmark")).toBe("lagged");
    expect(benchmarkClaim("unknown")).toBeUndefined();
  });

  test("engine metrics without backend figures are not printable, so the client never rounds them", async () => {
    const facts = resultReadoutFacts(bank({}))!;
    expect(facts.totalReturnPct).toBeUndefined();
    expect(facts.benchmarkDeltaPct).toBeUndefined();
    expect(facts.maxDrawdownPct).toBeUndefined();
  });
});
