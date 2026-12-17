import { describe, expect, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";
import { Banknote } from "lucide-react";

import type { WorkspaceSearch, WorkspaceSearchGroup } from "../components/chat/ChatWorkspace";
import { WorkspaceSearchResults } from "../components/sidebar/command-palette/WorkspaceSearchResults";

const COPY: WorkspaceSearch["copy"] = {
  placeholder: "Search a merchant, amount or note",
  noResultsHint: "Search by merchant, amount, category, account or a note's text.",
  region: "Business records",
  loading: "Searching this business",
  failed: "We couldn't search this business.",
  retry: "Try searching again",
  recent: "Recent searches",

  loadMore: "Load more",
  loadMoreFailed: "We couldn't load more results.",
  retryLoad: "Retry",
  removeRecent: (query) => `Remove ${query}`,
  clearRecents: "Clear all",
  noMatch: (query) => `Nothing matched “${query}”.`,
  keepTyping: "Type at least 3 letters to search your records.",


  close: "Close",
};
const noop = () => undefined;
const search: WorkspaceSearch = { copy: COPY, find: async () => [], shortcuts: [], recents: { key: "cuadrao:business_recent_searches:v1", scope: "own" } };

function rendered(state: Parameters<typeof WorkspaceSearchResults>[0]["state"]) {
  return renderToStaticMarkup(
    <WorkspaceSearchResults search={search} state={state} retry={noop} onOpened={noop} />,
  );
}

describe("workspace results in the omnisearch", () => {
  test("idle and empty answers render nothing, so conversation states stay as they are", () => {
    expect(rendered({ status: "idle" })).toBe("");
    expect(rendered({ status: "ready", groups: [] })).toBe("");
  });

  test("hits render under their group with title, detail and amount", () => {
    const groups: WorkspaceSearchGroup[] = [
      {
        id: "expenses",
        label: "Expenses",
        hits: [
          { id: "e1", icon: Banknote, title: "Ferretería La Esquina", detail: "Oct 6, 2026 · Caja", amount: "RD$ 3,450.00", badge: "Expense", open: noop },
        ],
      },
    ];
    const html = rendered({ status: "ready", groups });
    expect(html).toContain('aria-label="Business records"');
    expect(html).toContain('aria-label="Expenses"');
    expect(html).toContain("data-workspace-hit");
    expect(html).toContain(">Ferretería La Esquina</span>");
    expect(html).toContain(">Oct 6, 2026 · Caja</span>");
    expect(html).toContain(">RD$ 3,450.00</span>");
    expect(html).toContain(">Expense</span>");
  });

  test("a group shows its server total and every loaded row with no reveal control", () => {
    const hits = ["a", "b", "c", "d", "e"].map((id) => ({ id, icon: Banknote, title: `Row ${id}`, detail: "", amount: null, badge: "Expense", open: noop }));
    const html = rendered({ status: "ready", groups: [{ id: "expenses", label: "Expenses", hits, total: 23 }] });
    expect(html).toContain(">Row e</span>");
    expect(html).toContain(">23</span>");
    expect(html).not.toContain("See more");
  });

  test("a hit with nowhere to open is shown, not offered as a button", () => {
    const html = rendered({ status: "ready", groups: [{ id: "accounts", label: "Accounts", hits: [{ id: "acct", icon: Banknote, title: "Caja chica", detail: "DOP", amount: null, badge: "Account" }] }] });
    expect(html).toContain(">Caja chica</span>");
    expect(html).toContain('data-testid="workspace-hit-static"');
    expect(html).not.toContain("<button");
  });
});

test("the stored media type draws the PDF and image icons, and a missing file keeps the quiet record icon", async () => {
  const { createInstance } = await import("i18next");
  const { searchKindGroups } = await import("@/components/business-app/business-search-groups");
  const { searchRow } = await import("./fixtures/grouped-business-search");
  const i18n = createInstance();
  await i18n.init({ lng: "en", resources: { en: { translation: (await import("@/public/locales/en/common.json")).default } } });
  const groups = searchKindGroups({ t: i18n.t, locale: "en", openPanel: noop }, "format", {
    groups: [
      { kind: "documents", total: 3, rows: [
        { ...searchRow("documents", "pdf", { title: "Format.png" }), media_type: "application/pdf" },
        { ...searchRow("documents", "image", { title: "Format.pdf" }), media_type: "image/png" },
        { ...searchRow("documents", "unavailable", { title: "Old.pdf" }), media_type: null },
      ] },
      { kind: "expenses", total: 1, rows: [
        { ...searchRow("expenses", "nofile", { title: "Format", receipt_id: "missing" }), media_type: null },
      ] },
    ],
  });
  const html = rendered({ status: "ready", groups });
  const icons = Array.from(html.matchAll(/class="lucide lucide-([\w-]+) h-4/g), (match) => match[1]);
  expect(icons).toEqual(["file-text", "image", "file-minus", "banknote"]);
  expect(groups[1].hits[0].preview === undefined).toBe(true);
});

test("the fixture lists uncapped IDs for the same sale matches shown in the palette", async () => {
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const source = createFixtureBusinessDataSource();
  const { groups } = await source.search("cliente");
  const sales = groups.find(({ kind }) => kind === "ventas");
  const matches = await source.searchListMatches?.("registros", "cliente");
  expect(sales?.rows.length).toBe(5);
  expect(matches?.ventas?.length).toBe(sales?.total);
  expect(matches?.ventas?.slice(0, 5)).toEqual(sales?.rows.map(({ id }) => id));
  expect(await source.searchListMatches?.("bandeja", "boletin")).toEqual({ documents: [], email_deliveries: ["email-boletin"] });
});

test("Search opens accepted and deleted children by draft; the parent still opens by upload", async () => {
  const { searchKindGroups } = await import("@/components/business-app/business-search-groups");
  const { searchRow } = await import("./fixtures/grouped-business-search");
  const { translate } = await import("./support/i18n-instance");
  const i18n = await translate("es-419");
  const opened: unknown[] = [];
  const [group] = searchKindGroups({ t: i18n.t, locale: "es-419", openPanel: target => opened.push(target) }, "lote", {
    groups: [{ kind: "documents", total: 3, rows: [
      searchRow("documents", "child-accepted", { draft_id: "child-accepted", receipt_id: null, label: "accepted" }),
      searchRow("documents", "child-deleted", { draft_id: "child-deleted", receipt_id: null }),
      searchRow("documents", "original-upload", { draft_id: "parent-draft", receipt_id: "original-upload" }),
    ] }],
  });
  group.hits.forEach(hit => hit.open?.());
  expect(opened).toEqual([
    { kind: "draft", draftId: "child-accepted", list: "inbox" },
    { kind: "draft", draftId: "child-deleted", list: "inbox" },
    { kind: "receipt", receiptId: "original-upload", list: "inbox" },
  ]);
});
