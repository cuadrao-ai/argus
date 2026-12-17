import { AtSign, Banknote, FileMinus, FileText, HandCoins, ImageIcon, Landmark, Mail } from "lucide-react";
import type { TFunction } from "i18next";
import type { WorkspaceSearchGroup, WorkspaceSearchHit } from "@/components/chat/ChatWorkspace";
import { INDEXED_LIST_KINDS, type BusinessSearchKind, type BusinessSearchResult, type BusinessSearchRow, type IndexedList } from "@/lib/business-search-api";
import type { BusinessPanelState } from "./BusinessWorkspace";
import { expensePanel } from "./business-expense-target";
import { formatDay, formatMoney } from "./business-format";
import { receiptTarget } from "./dossier/held-rows";
import { BandejaLabelPill } from "./dossier/DossierHeader";
import { SEARCHABLE_LISTS, type RecordSearchKind, type SearchResultList } from "./foundation/list-search";
import { DgiiAnswer } from "./transacciones/RecordDgiiCell";

type Context = {
  t: TFunction;
  locale: string;
  openPanel: (panel: BusinessPanelState) => void;
  filterList?: (list: SearchResultList, query: string, kind?: RecordSearchKind) => void;
};

const icons = {
  expenses: Banknote, ventas: HandCoins, documents: FileMinus,
  accounts: Landmark, email_deliveries: Mail, email_senders: AtSign,
};
const labels: Record<BusinessSearchKind, readonly [string, string]> = {
  expenses: ["business.expenses.title", "business.expenses.no_merchant"],
  ventas: ["business.transactions.layout.overview.sales", "business.intake.type_venta"],
  documents: ["business.activity_feed.areas.documents", "business.document_delete.unnamed"],
  accounts: ["business.search.accounts", "settings.account.title"],
  email_deliveries: ["business.search.emails", "business.dossier.email"],
  email_senders: ["business.search.senders", "business.search.badge_sender"],
};
const destination: Record<IndexedList, SearchResultList> = { bandeja: "inbox", registros: "transactions" };
const indexedLists = Object.keys(destination) as IndexedList[];

function target(row: BusinessSearchRow): BusinessPanelState | null {
  switch (row.kind) {
    case "expenses":
    case "ventas": return expensePanel(row);
    case "documents": return { ...receiptTarget(row.id, row), list: "inbox" };
    case "email_deliveries": return { kind: "email", emailId: row.id };
    case "email_senders": return { kind: "business", tab: "correo" };
    case "accounts": return null;
  }
}

function hit({ t, locale, openPanel }: Context, row: BusinessSearchRow): WorkspaceSearchHit {
  const title = row.title ?? t("business.document_delete.unnamed");
  const amount = row.amount !== null ? formatMoney(row.amount, row.currency, locale) || null : null;
  const date = row.date || row.received_at;
  const formattedDate = date ? formatDay(date, locale) : "";
  const panel = target(row);
  const record = row.kind === "documents" || row.kind === "expenses" || row.kind === "ventas";
  return {
    id: row.id, title, titleIsFileName: row.title_is_file_name, amount, icon: row.media_type === "application/pdf" ? FileText : row.media_type?.startsWith("image/") ? ImageIcon : icons[row.kind], badge: t(labels[row.kind][1]),
    detail: [row.label ? t(`business.bandeja.label.${row.label}`) : "", formattedDate].filter(Boolean).join(" · "),
    snippet: row.note_snippet?.highlights.length ? row.note_snippet : undefined,
    open: panel ? () => openPanel(panel) : undefined,
    preview: record && row.media_type ? <section className="space-y-5">
      <h2 className="break-words font-display text-2xl font-medium">{title}</h2>
      {row.label ? <BandejaLabelPill label={row.label} /> : null}
      {amount ? <p className="cuadrao-amount text-3xl font-medium">{amount}</p> : null}
      <dl className="space-y-4">
        <div><dt className="text-sm text-[#56635e] dark:text-white/70">{t("business.review.date")}</dt><dd>{formattedDate || t("business.dossier.row.no_data")}</dd></div>
        {row.dgii_606 ? <div><dt className="text-sm text-[#56635e] dark:text-white/70">{t("business.dossier.placeholder.expense_type")}</dt><dd><DgiiAnswer purchase={row.dgii_606} field="expense_type" /></dd></div> : null}
      </dl>
    </section> : undefined,
  };
}

export function searchKindGroups(ctx: Context, query: string, found: BusinessSearchResult): WorkspaceSearchGroup[] {
  return found.groups.map((group) => {
    const indexedList = indexedLists.find((list) => INDEXED_LIST_KINDS[list].includes(group.kind));
    const list = indexedList ? destination[indexedList] : undefined;
    return {
      id: group.kind, label: ctx.t(labels[group.kind][0]), total: group.total,
      hits: group.rows.map((row) => hit(ctx, row)),
      filter: list && ctx.filterList ? {
        title: ctx.t("business.search.filter_list", { place: ctx.t(SEARCHABLE_LISTS[list].place), query }),
        open: () => ctx.filterList?.(list, query, group.kind === "ventas" ? "venta" : group.kind === "expenses" ? "gasto" : undefined),
      } : undefined,
    };
  });
}
