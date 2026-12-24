"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import AdaptivePanel from "@/components/ui/AdaptivePanel";
import { quietButtonClass, secondaryButtonClass } from "../business-ui";
import { useInvoiceWords } from "./InvoiceDocument";
import { CustomerMark } from "./CustomerPicker";
import CustomerForm, { CustomerSubmit, type CustomerConnection } from "./CustomerForm";
import type { BusinessCustomer } from "./customer-preview-model";
import { formatCustomerTaxId } from "./customer-validation";
import styles from "./invoicing-preview.module.css";

/** One customer beside the list: read, edit, archive and restore. `children` is what the screen knows about their invoices. */
export default function CustomerTray({ customer, editing, onEditing, onSave, onStatus, onDirty, onClose, connection, children }: { customer: BusinessCustomer; editing: boolean; onEditing: (editing: boolean) => void; onSave: (customer: BusinessCustomer) => void; onStatus: (status: BusinessCustomer["status"]) => void; onDirty: (dirty: boolean) => void; onClose: () => void; connection?: CustomerConnection; children?: ReactNode }) {
  const { word, t } = useInvoiceWords();
  const [archiving, setArchiving] = useState(false);
  const form = useId();
  const name = useRef<HTMLInputElement>(null), edit = useRef<HTMLButtonElement>(null);
  const wasEditing = useRef(editing);
  useEffect(() => {
    if (wasEditing.current !== editing) (editing ? name : edit).current?.focus();
    wasEditing.current = editing;
  }, [editing]);
  const fact = (key: string) => word(`customer_${key}`).split(" · ")[0];
  const waiting = connection?.busy || connection?.blocked;
  return <AdaptivePanel title={customer.name} width="record" modal={false} snaps={["full"]} initialSnap="full" dismissible={!connection?.busy} closeLabel={t("common.close")} onClose={onClose} footer={editing ? <div className="flex justify-end gap-2 max-desktop:[&>button]:flex-1"><button type="button" className={secondaryButtonClass} disabled={connection?.busy} onClick={() => onEditing(false)}>{t("common.cancel")}</button><CustomerSubmit form={form} connection={connection} paired /></div> : undefined}>
    <div className={`${styles.customerTray} desktop:px-5`} data-testid="customer-dossier">
      {editing ? <CustomerForm id={form} initial={customer} nameRef={name} onDirty={onDirty} onSave={onSave} connection={connection} /> : <>
        {connection?.status}
        <div className={styles.customerHeader}><CustomerMark name={customer.name} /><div><h3>{word("customers_details")}</h3><p className={styles.muted}>{word("customers_snapshot_help")}</p></div></div>
        <dl className={`${styles.facts} ${styles.customerFacts}`}>{(["email", "phone", "taxId", "address"] as const).map(key => <div key={key}><dt>{fact(key)}</dt><dd>{(key === "taxId" ? formatCustomerTaxId(customer.taxId) : customer[key]) || "-"}</dd></div>)}</dl>
        <div className={styles.actions}><button ref={edit} type="button" className={quietButtonClass} disabled={waiting} onClick={() => onEditing(true)}>{word("customers_edit")}</button>{customer.status === "archived" ? <button type="button" className={quietButtonClass} disabled={waiting} onClick={() => onStatus("active")}>{word("customers_restore")}</button> : <button type="button" className={quietButtonClass} disabled={waiting} aria-expanded={archiving} onClick={() => setArchiving(!archiving)}>{word("customers_archive")}</button>}</div>
        {archiving && customer.status === "active" ? <div className={styles.notice}><p>{word("customers_archive_help")}</p><button type="button" className={quietButtonClass} disabled={waiting} onClick={() => { setArchiving(false); onStatus("archived"); }}>{word("customers_archive_confirm")}</button></div> : null}
        {children}
      </>}
    </div>
  </AdaptivePanel>;
}
