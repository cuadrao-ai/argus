import type { BusinessSearchKind, BusinessSearchRow } from "@/lib/business-search-api";

export const searchRow = (kind: BusinessSearchKind, id: string, fields: Partial<BusinessSearchRow> = {}): BusinessSearchRow => ({
  id, kind, title: null, label: null, media_type: null, amount: null, date: null, currency: null,
  received_at: null, dgii_606: null, note_snippet: null, receipt_id: null, draft_id: null, expense_id: null,
  ...fields,
});
