-- A person invoices under a cédula, so the tax ID of a certificate, of a company
-- create and of a send is an RNC of 9 digits or a cédula of 11.

begin;

set local lock_timeout = '5s';

alter table public.business_invoice_setup
    drop constraint business_invoice_setup_certificate_rnc_check,
    add constraint business_invoice_setup_certificate_rnc_check
        check (certificate_rnc ~ '^([0-9]{9}|[0-9]{11})$'),
    drop constraint business_invoice_setup_certificate_create_rnc_check,
    add constraint business_invoice_setup_certificate_create_rnc_check
        check (certificate_create_rnc ~ '^([0-9]{9}|[0-9]{11})$');

alter table public.business_invoice_issues
    drop constraint business_invoice_issues_issuer_check,
    add constraint business_invoice_issues_issuer_check
        check (issuer ~ '^([0-9]{9}|[0-9]{11})$');

commit;
