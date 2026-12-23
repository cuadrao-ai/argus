"use client";

import { useId, useRef } from "react";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import CenteredDialog from "@/components/ui/CenteredDialog";
import { useInvoiceWords } from "./InvoiceDocument";
import CustomerForm, { CustomerSubmit, type CustomerConnection } from "./CustomerForm";
import type { BusinessCustomer } from "./customer-preview-model";
import styles from "./invoicing-preview.module.css";

/** Agregar cliente: one short task, so a centered dialog, and a sheet as tall as its content on a phone. */
export default function CustomerDialog({ initial, onSave, onDirty, onClose, connection }: { initial: BusinessCustomer; onSave: (customer: BusinessCustomer) => void; onDirty: (dirty: boolean) => void; onClose: () => void; connection?: CustomerConnection }) {
  const { word, t } = useInvoiceWords();
  const { isBelowDesktop } = useResponsiveLayout();
  const form = useId();
  const name = useRef<HTMLInputElement>(null);
  // Any minimum, zero included, is what makes the phone sheet fit its content.
  return <CenteredDialog title={word("customers_add")} closeLabel={t("common.close")} onClose={onClose} dismissible={!connection?.busy} initialFocusRef={name} minHeight={0} testId="customer-dialog" footer={<CustomerSubmit form={form} connection={connection} />}>
    <div className={`${styles.customerDialog} ${isBelowDesktop ? "" : "px-6"}`}><CustomerForm id={form} initial={initial} nameRef={name} onDirty={onDirty} onSave={onSave} connection={connection} /></div>
  </CenteredDialog>;
}
