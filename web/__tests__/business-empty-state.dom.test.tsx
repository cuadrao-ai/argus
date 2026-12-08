import assert from "node:assert/strict";
import { afterAll, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

test.each(["filtered", "no_results"] as const)("%s brings the shared result art without a prop", async (kind) => {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { EmptyState } = await import("@/components/business-app/foundation/EmptyState");
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    await act(async () => root.render(<EmptyState kind={kind} title="Sin resultados" />));
    assert.equal(host.querySelector("img")?.getAttribute("src"), "/brand/records-search.webp");
  } finally {
    await act(async () => root.unmount());
  }
});
