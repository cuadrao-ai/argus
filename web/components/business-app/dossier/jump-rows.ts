import { useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ReceiptSummary } from "@/lib/business-api";
import { resolveLanguage } from "@/lib/language-features";
import { formatMoney, formatRelativeTime } from "../business-format";
import { useBusiness } from "../BusinessWorkspace";
import type { JumpRow } from "./DossierHeader";
import { useHeldRows } from "./held-rows";

/**
 * The jump card's rows: the documents of the run in the order the panel was
 * opened with, each as the server's list says it now: its label, whether it is
 * unopened, how long it has waited, who issued it and its total. When the card
 * opens it takes the rows the workspace already holds, so it shows at once; only
 * a run with a row no list holds asks the server for the whole list. Null until
 * it has rows. The rows are the same array until the list or the run changes,
 * so the card keeps the row the person moved to.
 */
export function useJumpRows(receiptIds: readonly string[]): { rows: JumpRow[] | null; load: () => void } {
  const { t, i18n } = useTranslation();
  const { source } = useBusiness();
  const heldRows = useHeldRows();
  const locale = i18n.resolvedLanguage ?? resolveLanguage({});
  const [listed, setListed] = useState<{ source: typeof source; items: readonly ReceiptSummary[] } | null>(null);
  const run = receiptIds.join("|");
  const load = useCallback(() => {
    const held = heldRows();
    if (run.split("|").every((id) => !id || held.has(id))) {
      setListed({ source, items: [...held.values()] });
      return;
    }
    const asked = source.receiptPage ? source.receiptPage("all").then((page) => page.items) : source.receipts("all");
    asked.then((items) => setListed({ source, items }), () => setListed({ source, items: [] }));
  }, [source, heldRows, run]);
  const rows = useMemo(() => {
    if (!listed || listed.source !== source) return null;
    const byId = new Map(listed.items.map((receipt) => [receipt.id, receipt]));
    return receiptIds.flatMap((id): JumpRow[] => {
      const receipt = byId.get(id);
      return receipt ? [{
        id,
        name: receipt.title ?? t("business.document_delete.unnamed"),
        fileName: receipt.title_is_file_name,
        label: receipt.bandeja_group?.label ?? null,
        unopened: receipt.activity?.unread === true,
        wait: formatRelativeTime(receipt.received_at, locale),
        total: formatMoney(receipt.amount, receipt.currency, locale) || "",
      }] : [];
    });
  }, [listed, source, receiptIds, t, locale]);
  return { rows, load };
}
