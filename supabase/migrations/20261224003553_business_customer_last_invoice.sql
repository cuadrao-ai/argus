-- The customer list finds each customer's last issued invoice newest first, so one lookup stops at the first match.
create index business_invoice_revisions_customer_issued_idx
  on public.business_invoice_revisions (customer_id, (data->>'issued_on') desc);
