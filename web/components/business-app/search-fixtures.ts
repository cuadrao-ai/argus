import type { BusinessAccount, BusinessExpense, ReceiptSummary } from "@/lib/business-api";
import { INDEXED_LIST_KINDS, type BusinessSearchKind, type BusinessSearchRecent, type BusinessSearchResult, type BusinessSearchRow } from "@/lib/business-search-api";
import type { BusinessDataSource } from "./business-data";

const PAGE = 5;
const RECENTS = 10;

const day = (days: number) => {
  const date = new Date();
  date.setDate(date.getDate() - days);
  return date.toISOString().slice(0, 10);
};

/** Sales: `merchant` holds the client, as the API lists it. All share the word "cliente" so one search pages. */
export const SAMPLE_VENTAS: BusinessExpense[] = [
  ["Colmado Peña", "18500.00", 1],
  ["Taller Rodríguez", "42000.00", 2],
  ["Estudio Mejía", "9800.00", 3],
  ["Hotel Costa Azul", "125000.00", 5],
  ["Distribuidora Ureña", "33250.00", 6],
  ["Panadería Santana", "4200.00", 8],
  ["Boutique Ariel", "7650.00", 9],
].map(([client, amount, ago], index) => ({
  id: `venta-${index + 1}`,
  merchant: `Cliente ${client}`,
  amount: String(amount),
  currency: "DOP",
  category_id: null,
  account_id: "acct-ops",
  occurred_on: day(Number(ago)),
  receipt_id: null,
  draft_id: null,
}));

export const SAMPLE_SENDERS = [
  { id: "sender-ferreteria", kind: "address", value: "ventas@ferreterialaesquina.example", status: "authorized" },
  { id: "sender-colmado", kind: "domain", value: "colmadoelprimo.example", status: "authorized" },
  { id: "sender-boletin", kind: "address", value: "noticias@proveedor.example", status: "blocked" },
];

type Env = Readonly<{
  expenses: () => readonly BusinessExpense[];
  receipts: () => readonly ReceiptSummary[];
  accounts: () => readonly BusinessAccount[];
  emails: () => readonly { id: string; subject: string | null; sender: string | null; received_at: string }[];
  matches: (query: string, text: string) => boolean;
  delay: () => Promise<unknown>;
  /** A write error a test asked for, if one is waiting. */
  injected: () => Error | null;
}>;

type Search = Pick<BusinessDataSource, "search" | "searchListMatches" | "searchRecents" | "addSearchRecent" | "removeSearchRecent" | "clearSearchRecents">;
const emptyRow = { title: null, label: null, media_type: null, amount: null, currency: null, date: null, received_at: null, dgii_606: null, note_snippet: null, receipt_id: null, draft_id: null, expense_id: null };

export function createFixtureSearch(env: Env): Search {
  let recents: BusinessSearchRecent[] = [];
  let counter = 0;
  async function matchingRows(query: string, signal?: AbortSignal): Promise<Record<BusinessSearchKind, BusinessSearchRow[]>> {
    await env.delay();
    signal?.throwIfAborted();
    const failure = env.injected();
    if (failure) throw failure;
    const row = (kind: BusinessSearchKind, fields: Partial<BusinessSearchRow> & { id: string }): BusinessSearchRow => ({ ...emptyRow, ...fields, kind });
    const matching = (text: readonly unknown[]) => env.matches(query.trim(), text.join(" "));
    const receiptsById = new Map(env.receipts().map((receipt) => [receipt.id, receipt]));
    const recordRows = (kind: "expenses" | "ventas", items: readonly BusinessExpense[]) => items
      .filter((item) => matching([item.merchant, item.category_id, item.amount]))
      .map((item) => row(kind, {
        id: item.id, title: item.merchant, amount: item.amount, currency: item.currency, date: item.occurred_on,
        receipt_id: item.receipt_id, draft_id: item.draft_id, media_type: item.receipt_id ? receiptsById.get(item.receipt_id)?.media_type ?? null : null,
      }));
    return {
      expenses: recordRows("expenses", env.expenses()),
      ventas: recordRows("ventas", SAMPLE_VENTAS),
      documents: env.receipts().filter((item) => matching([item.title, item.filename, item.amount])).map((item) => row("documents", {
        id: item.id, title: item.title, media_type: item.media_type, label: item.bandeja_group?.label, amount: item.amount, date: item.occurred_on,
        currency: item.currency, received_at: item.received_at, expense_id: item.expense_id ?? null,
      })),
      accounts: env.accounts().filter((item) => matching([item.nickname, item.currency])).map((item) => row("accounts", { id: item.id, title: item.nickname })),
      email_deliveries: env.emails().filter((item) => matching([item.subject, item.sender])).map((item) => row("email_deliveries", {
        id: item.id, title: item.subject, received_at: item.received_at,
      })),
      email_senders: SAMPLE_SENDERS.filter((item) => matching([item.value])).map((item) => row("email_senders", { id: item.id, title: item.value })),
    };
  }

  return {
    search: async (query, signal, scope): Promise<BusinessSearchResult> => {
      const matching = await matchingRows(query, signal);
      if (scope !== "bandeja") {
        const listed = new Set([...matching.expenses, ...matching.ventas].map(({ id }) => id));
        matching.documents = matching.documents.filter(({ expense_id }) => !listed.has(expense_id ?? ""));
      }
      const kinds = scope === "bandeja" ? [...INDEXED_LIST_KINDS.bandeja, "email_senders"] as const : Object.keys(matching) as BusinessSearchKind[];
      return { groups: kinds.flatMap((kind) => {
        const all = matching[kind];
        return all.length ? [{ kind, total: all.length, rows: all.slice(0, PAGE) }] : [];
      }) };
    },
    searchListMatches: async (list, query, signal) => {
      const matching = await matchingRows(query, signal);
      return Object.fromEntries(INDEXED_LIST_KINDS[list].map((kind) => [kind, matching[kind].map(({ id }) => id)]));
    },
    searchRecents: async () => {
      await env.delay();
      return recents.map((item) => ({ ...item }));
    },
    addSearchRecent: async (query) => {
      const text = query.trim();
      if (!text) return;
      recents = [{ id: `recent-${++counter}`, q: text, searched_at: new Date().toISOString() }, ...recents.filter((item) => item.q.toLowerCase() !== text.toLowerCase())].slice(0, RECENTS);
    },
    removeSearchRecent: async (id) => {
      recents = recents.filter((item) => item.id !== id);
    },
    clearSearchRecents: async () => {
      recents = [];
    },
  };
}
