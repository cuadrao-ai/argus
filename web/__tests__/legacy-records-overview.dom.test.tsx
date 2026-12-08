import { test } from "bun:test";
import { transaccionesScreenFixture } from "./fixtures/transacciones-screen";

const { mount, recordsOf } = await transaccionesScreenFixture();

test("sample Registros shows the outside-period answer from its own adapter", async () => {
  const source = await recordsOf([], { outside_period_count: 47, outside_period_latest_on: "2026-10-04" });
  const page = await mount({ enabled: false, transacciones: source });
  try {
    await page.settle(() => Boolean(document.querySelector('[data-testid="business-outside-period"]')?.textContent?.includes("47")), "the adapter's outside-period count");
  } finally { await page.unmount(); }
});
