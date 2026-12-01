import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, describe, setSystemTime, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { createHttpMonthCloseClient, createMockMonthCloseClient, currentMonthKey } from "../lib/business-month-close";
import { pinTestClock } from "./test-clock";

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => {
  await GlobalRegistrator.unregister();
});
afterEach(() => pinTestClock());

/**
 * Midnight in Santo Domingo is 04:00 UTC. Half an hour before it a device on UTC is already in December while the
 * Business is still in November; half an hour after it a device west of Santo Domingo is still in November while
 * the Business is in December. Only the Business's own calendar gives both answers.
 */
const CASES = [
  { name: "half an hour before the Business's midnight", instant: "2026-12-01T03:30:00Z", today: "2026-11-30", label: "Noviembre 2026" },
  { name: "half an hour after the Business's midnight", instant: "2026-12-01T04:30:00Z", today: "2026-12-01", label: "Diciembre 2026" },
] as const;

function wire(month: string, today: string) {
  const [year, index] = month.split("-").map(Number);
  const last = new Date(Date.UTC(year, index, 0)).getUTCDate();
  return {
    month, today, from: `${month}-01`, to: `${month}-${String(last).padStart(2, "0")}`, closed: false, reasons: [], earliest_month: "2026-09",
    payment_methods: ["efectivo"], dgii_forms: { "606": "needs_review", "607": "needs_review" }, currencies: [],
    missing_rnc: [], missing_ncf: [], missing_fiscal_rows: [], cuentas_por_cobrar: [], cuentas_por_pagar: [],
  };
}

describe("the month before the server answers is the Business's", () => {
  for (const { name, instant, today, label } of CASES) {
    const month = today.slice(0, 7);

    test(`${name}: the month key`, () => {
      assert.equal(currentMonthKey(new Date(instant)), month);
    });

    test(`${name}: Inicio's first frame already names the month the server answers with`, async () => {
      setSystemTime(new Date(instant));
      const { act } = await import("react");
      const { createRoot } = await import("react-dom/client");
      const i18next = (await import("i18next")).default;
      const { I18nextProvider } = await import("react-i18next");
      const spanish = (await import("../public/locales/es-419/common.json")).default;
      const { BusinessMonthCloseView } = await import("../components/business-app/BusinessMonthClosePanel");
      const i18n = i18next.createInstance();
      await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
      const asked: string[] = [];
      const answers: (() => void)[] = [];
      const client = createHttpMonthCloseClient((path) => new Promise((resolve) => {
        const askedMonth = new URLSearchParams(path.split("?")[1]).get("month")!;
        asked.push(askedMonth);
        answers.push(() => resolve(wire(askedMonth, today)));
      }));
      const host = document.createElement("div");
      document.body.appendChild(host);
      const root = createRoot(host);
      const shown = () => host.querySelector('[data-testid="month-close-month"]')?.textContent ?? null;
      try {
        await act(async () => { root.render(<I18nextProvider i18n={i18n}><BusinessMonthCloseView layout="finance" arrange={({ month: card }) => <>{card}</>} client={client} scopeKey="own" /></I18nextProvider>); });
        assert.equal(shown(), label, "before any answer");
        assert.deepEqual(asked, [month], "the first month asked for");
        await act(async () => { answers.shift()!(); });
        for (let turn = 0; turn < 20; turn += 1) await act(async () => { await Promise.resolve(); });
        assert.equal(shown(), label, "after the server's answer");
        assert.deepEqual(asked, [month], "one request: the server's month was the one asked for");
      } finally {
        await act(async () => root.unmount());
        host.remove();
      }
    });

    test(`${name}: the sample books keep the same day`, async () => {
      setSystemTime(new Date(instant));
      const snapshot = await createMockMonthCloseClient().load(currentMonthKey());
      assert.equal(snapshot.today, today);
    });
  }
});
