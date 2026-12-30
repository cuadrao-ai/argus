"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Archive } from "lucide-react";
import AdaptivePanel from "@/components/ui/AdaptivePanel";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { MenuItem, ReceiptMoreMenu } from "../ReceiptReviewFooter";
import { useInvoiceWords } from "./invoice-display";
import { CustomerMark } from "./CustomerPicker";
import CustomerForm, { CustomerSubmit, type CustomerConnection } from "./CustomerForm";
import type { BusinessCustomer } from "./business-customer";
import { domesticTaxIdKind, formatCustomerTaxId } from "./customer-validation";
import PanelFooter, { PanelButton } from "./PanelFooter";
import styles from "./customers.module.css";

type Props = {
  customer: BusinessCustomer;
  editing: boolean;
  onEditing: (editing: boolean) => void;
  onSave: (customer: BusinessCustomer) => void;
  /** Resolves with the server's answer; the full invoicing shell has none to wait for. */
  onStatus: (status: BusinessCustomer["status"]) => Promise<void> | void;
  onDirty: (dirty: boolean) => void;
  onClose: () => void;
  connection?: CustomerConnection;
  /** What the screen knows about the customer's invoices. */
  children?: ReactNode;
};
/** One customer beside the list: read, edit, archive and restore. */
export default function CustomerTray({ customer, editing, onEditing, onSave, onStatus, onDirty, onClose, connection, children }: Props) {
  const { word, t } = useInvoiceWords();
  const form = useId();
  const [asking, setAsking] = useState(false);
  const name = useRef<HTMLInputElement>(null), action = useRef<HTMLButtonElement>(null);
  // The button that opened the form, or that restored the customer, leaves with it: the focus goes to what took its place.
  const place = editing ? "form" : customer.status, was = useRef(place);
  useEffect(() => {
    if (was.current !== place) (place === "form" ? name : action).current?.focus();
    was.current = place;
  }, [place]);
  const { busy = false, blocked = false } = connection ?? {};
  const kind = domesticTaxIdKind(customer.taxId);
  const facts = [
    [kind ? t(`business.dgii.tax_id_${kind}`) : word("customer_taxId"), formatCustomerTaxId(customer.taxId)],
    [word("customer_phone"), customer.phone],
    [word("customer_email"), customer.email],
    [word("customer_address"), customer.address],
  ];
  const archive = async () => { await onStatus("archived"); setAsking(false); };
  const footer = connection?.readOnly ? undefined : editing ? <PanelFooter>
    <PanelButton tone="secondary" blocked={busy} onClick={() => onEditing(false)}>{t("common.cancel")}</PanelButton>
    <CustomerSubmit form={form} connection={connection} />
  </PanelFooter> : customer.status === "archived" ? <PanelFooter>
    <PanelButton ref={action} tone="secondary" busy={busy} blocked={blocked} onClick={() => void onStatus("active")}>{t("common.restore")}</PanelButton>
  </PanelFooter> : <PanelFooter more={<ReceiptMoreMenu id="customer-more" groups={[<MenuItem key="archive" icon={Archive} label={word("customers_archive")} disabled={busy || blocked} onSelect={() => setAsking(true)} />]} />}>
    <PanelButton ref={action} blocked={busy || blocked} onClick={() => onEditing(true)}>{word("edit")}</PanelButton>
  </PanelFooter>;
  return <>
    <AdaptivePanel title={customer.name} width="record" modal={false} snaps={["full"]} initialSnap="full" dismissible={!busy} closeLabel={t("common.close")} onClose={onClose} footer={footer}>
      <div className={styles.dossier} data-testid="customer-dossier">
        {editing ? <CustomerForm id={form} initial={customer} nameRef={name} onDirty={onDirty} onSave={onSave} connection={connection} /> : <>
          {connection?.problem}
          <div className={styles.heading}><CustomerMark name={customer.name} /><div><h3>{word("customers_details")}</h3><p>{word("customers_snapshot_help")}</p></div></div>
          <dl className={styles.facts}>{facts.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value || "-"}</dd></div>)}</dl>
          {children}
        </>}
      </div>
    </AdaptivePanel>
    <ConfirmDialog isOpen={asking} tone="primary" title={word("customers_archive_ask", { name: customer.name })} description={word("customers_archive_help")} confirmLabel={word("customers_archive")} cancelLabel={t("common.cancel")} isBusy={busy} onCancel={() => { if (!busy) setAsking(false); }} onConfirm={() => void archive()} />
  </>;
}
