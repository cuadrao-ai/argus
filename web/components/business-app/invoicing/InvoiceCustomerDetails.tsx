"use client";

import { useState } from "react";
import CustomerFields, { CUSTOMER_FIELDS, useCustomerFields, type CustomerField, type PhoneCheck } from "./CustomerFields";
import type { InvoiceCustomer } from "./invoice-preview-model";
import styles from "./customers.module.css";

const DETAILS = CUSTOMER_FIELDS.filter(key => key !== "name");
/** The rest of an invoice's customer, under the field that holds the name: the customer form's own fields. One per customer, so give it the customer's id as its key. */
export default function InvoiceCustomerDetails({ customer, onChange, needsTaxId, reported, checkPhone }: { customer: InvoiceCustomer; onChange: (key: CustomerField, value: string) => void; needsTaxId: boolean; reported: (key: CustomerField) => string | null; checkPhone?: PhoneCheck }) {
  const [initial] = useState(customer);
  const form = useCustomerFields({ values: customer, initial, onChange, needsTaxId, reported, checkPhone });
  return <div className={styles.form}><CustomerFields form={form} idPrefix="invoice" fields={DETAILS} /></div>;
}
