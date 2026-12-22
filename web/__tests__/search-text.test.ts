import { describe, expect, test } from "bun:test";
import searchText from "@cuadrao/shared/search-text.json";

import {
  PYTHON_CASEFOLD_UNICODE_VERSION,
  normalizeSearchText,
  normalizedSearchTokenSpans,
  searchHasIndexableToken,
  searchQueryIsIndexable,
} from "../lib/search-text";

describe("frontend search normalization", () => {
  test("is pinned to the Python 3.12 Unicode casefold contract", () => {
    expect(PYTHON_CASEFOLD_UNICODE_VERSION).toBe("15.0.0");
    expect(
      [
        "Straße",
        "MICRO µ",
        "ſ",
        "ǰ",
        "ﬃ",
        "ᾷ",
        "ꭰ",
        "İ",
        "Straße—Threshold_case",
        "ὖ",
        "ẞ",
        "Σςσ",
        "A𐗀B",
      ].map(normalizeSearchText),
    ).toEqual([
      "strasse",
      "micro μ",
      "s",
      "j",
      "ffi",
      "α ι",
      "Ꭰ",
      "i",
      "strasse threshold case",
      "υ",
      "ss",
      "σσσ",
      "a b",
    ]);
  });

  test("maps scalar folds back to exact original UTF-16 spans", () => {
    expect(normalizedSearchTokenSpans("𐺀 Straße ᾷ")).toEqual([
      { normalized: "𐺀", start: 0, end: 2 },
      { normalized: "strasse", start: 3, end: 9 },
      { normalized: "α", start: 10, end: 11 },
      { normalized: "ι", start: 10, end: 11 },
    ]);
  });

  test("uses the shared token and symbol boundaries", () => {
    const token = "a".repeat(searchText.indexable_token_min_length);
    const symbol = "a" + ".".repeat(searchText.symbol_query_min_length - 1);
    expect(searchHasIndexableToken(token)).toBeTrue();
    expect(searchHasIndexableToken(token.slice(0, -1))).toBeFalse();
    expect(searchQueryIsIndexable(symbol)).toBeTrue();
    expect(searchQueryIsIndexable(symbol.slice(0, -1))).toBeFalse();
  });

  test("waits for one normalized token with at least three characters", () => {
    expect(searchHasIndexableToken("a")).toBeFalse();
    expect(searchHasIndexableToken("GL")).toBeFalse();
    expect(searchHasIndexableToken("x GLD")).toBeTrue();
    expect(searchHasIndexableToken("ßß")).toBeTrue();
  });

  test("allows two-character canonical symbols without broad short text", () => {
    expect(searchQueryIsIndexable("BF.B")).toBeTrue();
    expect(searchQueryIsIndexable("ss/e")).toBeTrue();
    expect(searchQueryIsIndexable("GL")).toBeTrue();
    expect(searchQueryIsIndexable("G")).toBeFalse();
    expect(searchQueryIsIndexable("BF B")).toBeFalse();
    expect(searchQueryIsIndexable("GL D")).toBeFalse();
    expect(searchQueryIsIndexable("B\u0085F")).toBeFalse();
    expect(searchQueryIsIndexable("B\u001cF")).toBeFalse();
    expect(searchQueryIsIndexable("\0BF.B")).toBeFalse();
  });
});
