import type { BusinessAccount, BusinessExpense, ReceiptSummary } from "@/lib/business-api";
import type { BusinessSearchKind, BusinessSearchRecent, BusinessSearchResult, BusinessSearchRow } from "@/lib/business-search-api";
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

type Search = Pick<BusinessDataSource, "search" | "searchRecents" | "addSearchRecent" | "removeSearchRecent" | "clearSearchRecents">;
const emptyRow = { title: null, label: null, media_type: null, amount: null, currency: null, date: null, received_at: null, dgii_606: null, note_snippet: null, receipt_id: null, draft_id: null, expense_id: null };

export function createFixtureSearch(env: Env): Search {
  let recents: BusinessSearchRecent[] = [];
  let counter = 0;
  return {
    search: async (query, signal): Promise<BusinessSearchResult> => {
      await env.delay();
      signal?.throwIfAborted();
      const failure = env.injected();
      if (failure) throw failure;
      const group = (kind: BusinessSearchKind, all: Array<Partial<BusinessSearchRow> & { id: string }>) => ({
        kind, total: all.length, rows: all.slice(0, PAGE).map((row) => ({ ...emptyRow, ...row, kind })),
      });
      const matching = (text: readonly unknown[]) => env.matches(query.trim(), text.join(" "));
      const receiptsById = new Map(env.receipts().map((receipt) => [receipt.id, receipt]));
      const expenseRows = (items: readonly BusinessExpense[]) => items.filter((row) => matching([row.merchant, row.category_id, row.amount])).map((row) => ({
        id: row.id, title: row.merchant, amount: row.amount, currency: row.currency, date: row.occurred_on, receipt_id: row.receipt_id, draft_id: row.draft_id, media_type: row.receipt_id ? receiptsById.get(row.receipt_id)?.media_type ?? null : null,
      }));
      const expenses = expenseRows(env.expenses());
      const listed = new Set(expenses.map((row) => row.id));
      return { groups: [
        group("expenses", expenses),
        group("ventas", expenseRows(SAMPLE_VENTAS)),
        group("documents", env.receipts().filter((row) => !listed.has(row.expense_id ?? "") && matching([row.title, row.filename, row.amount])).map((row) => ({
          id: row.id, title: row.title, media_type: row.media_type, label: row.bandeja_group?.label, amount: row.amount, date: row.occurred_on, currency: row.currency, received_at: row.received_at,
        }))),
        group("accounts", env.accounts().filter((row) => matching([row.nickname, row.currency])).map((row) => ({ id: row.id, title: row.nickname }))),
        group("email_deliveries", env.emails().filter((row) => matching([row.subject, row.sender])).map((row) => ({ id: row.id, title: row.subject, received_at: row.received_at }))),
        group("email_senders", SAMPLE_SENDERS.filter((row) => matching([row.value])).map((row) => ({ id: row.id, title: row.value }))),
      ].filter((group) => group.total > 0) };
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
