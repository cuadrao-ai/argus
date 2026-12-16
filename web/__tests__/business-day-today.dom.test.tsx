import assert from "node:assert/strict";
import { afterAll, beforeAll, setSystemTime, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { ReactNode } from "react";
import type { BusinessDraftRevision, BusinessFacts } from "@/lib/business-dossier";

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1440, height: 1000 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => {
  await GlobalRegistrator.unregister();
});

async function render(node: ReactNode) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => {
    root.render(<I18nextProvider i18n={i18n}>{node}</I18nextProvider>);
  });
  return {
    host,
    act,
    close: () => act(async () => { root.unmount(); host.remove(); }),
  };
}

const known = <T,>(value: T) => ({ state: "known" as const, value, origin: "member_set" as const, verified: false, source_ids: [] });
const unknown = { state: "unknown" as const, value: null, origin: null, verified: false as const, source_ids: [] };

function revision(version: number, at: string): BusinessDraftRevision {
  const facts = {
    kind: known("expense"), amount: known("1200.00"), currency: known("DOP"), occurred_on: known("2026-10-09"),
    counterparty: known("Ferretería La Esquina"), funding: unknown, business_share: unknown, receipt_state: unknown, category_id: unknown, fiscal: null,
  } as unknown as BusinessFacts;
  return {
    draft_id: "d", version, created_at: at, before: null, after: facts, source_ids: [], turn_key: null,
    actor: { actor_id: "a", actor_kind: "extractor", display_name: "Cuadrao", shown_as: "name", grant_id: "g", issuer_id: "o", issuer_display_name: "Dueño", issuer_shown_as: "name" },
  };
}

async function markedDay(instant: string, open: (host: HTMLElement) => Promise<void>) {
  setSystemTime(new Date(instant));
  const { DatePicker } = await import("@/components/business-app/foundation/DatePicker");
  const page = await render(<DatePicker id="day" label="Fecha" value="" onChange={() => {}} />);
  try {
    await open(page.host);
    const cell = page.host.querySelector('[aria-current="date"]');
    return cell?.getAttribute("data-day") ?? null;
  } finally {
    await page.close();
  }
}

test("DatePicker and RangePicker mark the Business's day", async () => {
  const rows = [
    ["2026-12-01T03:30:00Z", "2026-11-30"],
    ["2026-12-01T04:30:00Z", "2026-12-01"],
  ] as const;
  for (const [instant, day] of rows) {
    const date = await markedDay(instant, async (host) => {
      const { act } = await import("react");
      const page = host;
      await act(async () => { page.querySelector<HTMLButtonElement>('button[aria-haspopup="dialog"]')!.click(); });
    });
    assert.equal(date, day);
    setSystemTime(new Date(instant));
    const { default: RangePicker, useRangePickerDraft } = await import("@/components/business-app/foundation/RangePicker");
    function RangeHarness() {
      const session = useRangePickerDraft({ from: "", to: "" }, () => {});
      return <RangePicker session={session} />;
    }
    const page = await render(<RangeHarness />);
    try {
      const cell = page.host.querySelector('[aria-current="date"]');
      assert.equal(cell?.getAttribute("data-day") ?? null, day);
    } finally {
      await page.close();
    }
  }
});

test("DatePicker and RangePicker keep the Business's day at midnight, a month start and a year start", async () => {
  const rows = [
    ["2026-12-01T03:59:00Z", "2026-11-30"],
    ["2026-12-01T04:00:00Z", "2026-12-01"],
    ["2026-12-01T04:01:00Z", "2026-12-01"],
    ["2026-11-01T03:59:00Z", "2026-10-31"],
    ["2026-11-01T04:00:00Z", "2026-11-01"],
    ["2027-01-01T03:59:00Z", "2026-12-31"],
    ["2027-01-01T04:00:00Z", "2027-01-01"],
    ["2027-01-01T04:01:00Z", "2027-01-01"],
  ] as const;
  for (const [instant, day] of rows) {
    const date = await markedDay(instant, async (host) => {
      const { act } = await import("react");
      await act(async () => { host.querySelector<HTMLButtonElement>('button[aria-haspopup="dialog"]')!.click(); });
    });
    assert.equal(date, day, instant);
    setSystemTime(new Date(instant));
    const { default: RangePicker, useRangePickerDraft } = await import("@/components/business-app/foundation/RangePicker");
    function RangeHarness() {
      const session = useRangePickerDraft({ from: "", to: "" }, () => {});
      return <RangePicker session={session} />;
    }
    const page = await render(<RangeHarness />);
    try {
      const cell = page.host.querySelector('[aria-current="date"]');
      assert.equal(cell?.getAttribute("data-day") ?? null, day, instant);
    } finally {
      await page.close();
    }
  }
});

async function historyTitles(instant: string, older: string, newer: string) {
  setSystemTime(new Date(instant));
  const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
  const page = await render(<ReceiptHistory history={[revision(1, older), revision(2, newer)]} accounts={[]} />);
  try {
    return [...page.host.querySelectorAll('[data-testid="history-day"] h3')].map((title) => title.textContent);
  } finally {
    await page.close();
  }
}

test("Historial names Hoy and Ayer from the Business's day", async () => {
  assert.deepEqual(await historyTitles("2026-12-01T03:30:00Z", "2026-11-29T20:00:00Z", "2026-11-30T20:00:00Z"), ["Hoy", "Ayer"]);
});

test("Historial names Hoy and Ayer across a month start, a year start and midnight", async () => {
  assert.deepEqual(await historyTitles("2026-11-01T04:30:00Z", "2026-11-01T03:00:00Z", "2026-11-01T05:00:00Z"), ["Hoy", "Ayer"]);
  assert.deepEqual(await historyTitles("2027-01-01T03:30:00Z", "2026-12-30T20:00:00Z", "2026-12-31T20:00:00Z"), ["Hoy", "Ayer"]);
  assert.deepEqual(await historyTitles("2027-01-01T03:59:00Z", "2026-12-31T03:59:00Z", "2027-01-01T03:59:00Z"), ["Hoy", "Ayer"]);
  assert.deepEqual(await historyTitles("2026-12-01T04:00:00Z", "2026-12-01T03:59:00Z", "2026-12-01T04:01:00Z"), ["Hoy", "Ayer"]);
});
