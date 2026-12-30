import type { ColumnLayout, LayoutColumn } from "../transacciones/records-view-preferences";
import { invoicePieceShown } from "./invoice-hidden-pieces";

const LABELS = {
  customer: "customer",
  last_activity: "customers_last_activity",
  last_invoice: "customers_last_invoice",
  last_payment: "customers_last_payment",
  next_schedule: "schedules_next",
  created: "customers_created",
} as const;
export type CustomerColumnKey = keyof typeof LABELS;
type CustomerColumn = LayoutColumn & { key: CustomerColumnKey };
export type CustomerColumnLayout = ColumnLayout<CustomerColumn>;

/** The columns the server fills. It holds no payment, activity or schedule yet, so the connected list offers none of those. */
export const SERVER_CUSTOMER_COLUMNS: readonly CustomerColumnKey[] = ["customer", "last_invoice", "created"];
/** The columns of the example: the server's, and those of the pieces that show. */
export const sampleCustomerColumns = () => (Object.keys(LABELS) as CustomerColumnKey[]).filter(key => SERVER_CUSTOMER_COLUMNS.includes(key) || invoicePieceShown(key === "next_schedule" ? "schedules" : "payments"));

export function customerColumnLayout(keys: readonly CustomerColumnKey[]): CustomerColumnLayout {
  return {
    columns: keys.map(key => ({ key, label_key: `business.invoicing_preview.${LABELS[key]}`, families: ["customers"] })),
    order: [...keys],
    hidden: ["created"],
  };
}
