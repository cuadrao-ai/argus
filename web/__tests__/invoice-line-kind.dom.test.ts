import { afterEach, beforeEach, expect, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { STORAGE_REGISTRY } from "@/lib/browser-storage";
import { lastLineKind, rememberLineKind } from "@/components/business-app/invoicing/invoice-line-kind";

beforeEach(() => { GlobalRegistrator.register({ url: "http://localhost" }); });
afterEach(async () => { await GlobalRegistrator.unregister(); });
const stored = () => window.localStorage.getItem("cuadrao:invoice_line_kind:v1");

test("each Business keeps its own last answer on this device", () => {
  expect(lastLineKind("bakery")).toBeNull();
  rememberLineKind("bakery", "goods"); rememberLineKind("garage", "services");
  expect([lastLineKind("bakery"), lastLineKind("garage"), lastLineKind("florist")]).toEqual(["goods", "services", null]);
  rememberLineKind("bakery", "services");
  expect([lastLineKind("bakery"), lastLineKind("garage")]).toEqual(["services", "services"]);
  expect(STORAGE_REGISTRY["cuadrao:invoice_line_kind:v1"]).toBe("layout");
});
test("an answer that cannot be read is asked again, and the next one is kept", () => {
  for (const broken of ["{", "null", "[]", "7", JSON.stringify({ bakery: "other" }), JSON.stringify({ bakery: { goods: true } })]) {
    window.localStorage.setItem("cuadrao:invoice_line_kind:v1", broken);
    expect(lastLineKind("bakery")).toBeNull();
    expect(lastLineKind("toString")).toBeNull();
    rememberLineKind("bakery", "goods");
    expect(lastLineKind("bakery")).toBe("goods");
  }
});
test("a device that keeps nothing asks again and never breaks", () => {
  Object.defineProperty(window, "localStorage", { configurable: true, get() { throw new Error("blocked"); } });
  rememberLineKind("bakery", "goods");
  expect(lastLineKind("bakery")).toBeNull();
});
test("only the answer is kept, under the Business and nothing else", () => {
  rememberLineKind("bakery", "goods");
  expect(stored()).toBe(JSON.stringify({ bakery: "goods" }));
});
