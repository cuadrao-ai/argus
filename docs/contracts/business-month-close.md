# Cuadrar el mes

Reference for the Business month close. Sofia can build the screen from this document alone.

The month is a calendar month. Money is integer minor units. A display string is only the same integer rendered with the currency's digits.
Amounts read with extra precision round half up to the currency's minor unit
for these totals, without changing the saved read. Nothing in this contract is
a float.

## What a caller can do

`GET /api/v1/business/month-close?month=YYYY-MM`

Read the month for the Business in scope. Scope is the caller's own Business, or the client named by `X-Business-Grant`, the same rule as the other Business routes.

The month reads one list: the Registros rows of the Business, its accepted documents (`reporting_store.projected_records`). A document belongs to the month of its comprobante date; a record with no document belongs to the day it was recorded. The month's figures are the totals the Registros cards show for the same month and currency (`reporting_query.period_money`, over `document_money`), so Inicio and Registros always agree. One selection decides whether a record counts: accepted, and admitted by the Personal mark. A record that counts adds its amount before ITBIS, its ITBIS and its total together. A record mid-approval shows once the approval settles.

`PATCH /api/v1/business/month-close/documents/{activity_id}`

Set that document's settlement. The caller needs the prepare capability. A repeat of the same status, date, and payment method changes nothing and appends no history row.

`GET /api/v1/business/open-items`

Read every invoice and receipt that is still `pendiente`, from any month. Scope and grants are the same as the month read. The caller needs the read capability, so the owner and an accountant can both call it.

## While settlement is off

Por cobrar and Por pagar sit behind one server switch, `CUADRAO_BUSINESS_SETTLEMENT_ENABLED`, off by default (`argus.domain.business.config.business_settlement_enabled`). `GET /api/v1/business/workspace` says the same as `settlement_available`. While it is off:

- `GET /api/v1/business/open-items` and `PATCH /api/v1/business/month-close/documents/{activity_id}` are refused with `404` `business_settlement_unavailable` before authentication. The PATCH body is parsed first, so a malformed body can answer `422` before that refusal, the same `422` it answers while the switch is on.
- The month read omits `payment_methods`, `cuentas_por_cobrar` and `cuentas_por_pagar`; each currency block omits `cuentas_por_cobrar_minor`, `cuentas_por_cobrar`, `cuentas_por_pagar_minor`, `cuentas_por_pagar`, `itbis_cobrado_minor`, `itbis_cobrado` and `by_status`; and no list item carries `status`. The keys are absent, not null.
- `net_result_final` is true: the month's net (`net_result_minor`, income minus expenses of the approved records, the same figures as `income_before_itbis_minor` and `expense_before_itbis_minor`) is shown in its own currency, so no exchange rate holds it. The web labels it "Ingresos menos gastos aprobados" and shows a negative month with a plain minus sign. Where ITBIS cobrado stood, the web shows `itbis_charged_minor` as "ITBIS en ventas" (Lucas, 2026-11-08).
- The dossier's `bill_mark` is null. The draft keeps the mark the read gave it.

Stored settlements are kept and still read by the export and by bank matching. Every field below is the month read while the switch is on.

## Authorization and errors

A missing, revoked, or expired grant is `403` `business_grant_not_live`. A live grant without the capability is `403` `business_permission_denied`. An activity that is not in this Business is `404` `business_record_not_found`. The body does not say whether the activity exists in another Business.

| HTTP | code | When |
| --- | --- | --- |
| 422 | `month_invalid` | `month` is not a real `YYYY-MM` |
| 422 | `business_report_too_large` | The Business holds more records than the Registros projection covers, so the month is refused whole, as Registros refuses it |
| 422 | `validation_error` | The month read got a query parameter other than one `month`, or the open items read got any query parameter |
| 422 | `business_status_invalid` | Status is not allowed for that document |
| 422 | `business_payment_method_invalid` | Method is outside the allowed set |
| 422 | `business_settlement_incomplete` | A settled document lacks a date or method, or a pending document sends either |
| 422 | `activity_kind_unsupported` | The activity is not income or an expense |
| 404 | `business_record_not_found` | The activity is not in this Business |
| 404 | `business_settlement_unavailable` | Settlement is off: the open items read and the PATCH |
| 403 | `business_permission_denied` | The grant cannot prepare, or cannot read |
| 403 | `business_grant_not_live` | The grant header does not name a live grant |
| 409 | `business_document_settlement_conflict` | Two first settlements of the same document collided again after one fresh retry |
| 409 | `business_document_matched` | The document is igualada with a bank movement and the request changes its settlement. Desigualar it first (`docs/contracts/business-bank-matching.md`) |
| 503 | `business_month_close_unavailable` | The authorized snapshot could not be read or written. Open items use the same code. |

The error body is the usual problem document. `code` is the field above.

## GET response

```json
{
  "month": "2026-10",
  "today": "2026-10-21",
  "from": "2026-10-01",
  "to": "2026-10-31",
  "closed": false,
  "reasons": [
    {"code": "missing_rnc", "activity_id": "…", "document_kind": "receipt"},
    {"code": "missing_ncf", "activity_id": "…", "document_kind": "receipt"}
  ],
  "earliest_month": "2026-07",
  "more_than_one_currency": false,
  "payment_methods": ["efectivo", "transferencia", "tarjeta", "credito", "otro"],
  "dgii_forms": {"606": "needs_review", "607": "needs_review"},
  "currencies": [
    {
      "currency": "DOP",
      "income_before_itbis_minor": 15000,
      "income_before_itbis": "150.00",
      "expense_before_itbis_minor": 3000,
      "expense_before_itbis": "30.00",
      "net_result_minor": 12000,
      "net_result": "120.00",
      "itbis_charged_minor": 2700,
      "itbis_charged": "27.00",
      "itbis_paid_minor": 540,
      "itbis_paid": "5.40",
      "itbis_cobrado_minor": 1800,
      "itbis_cobrado": "18.00",
      "cuentas_por_cobrar_minor": 5900,
      "cuentas_por_cobrar": "59.00",
      "cuentas_por_pagar_minor": 1000,
      "cuentas_por_pagar": "10.00",
      "by_status": {
        "invoices": {
          "pendiente": {"count": 1, "before_itbis_minor": 5000},
          "cobrado": {"count": 1, "before_itbis_minor": 10000}
        },
        "receipts": {
          "pendiente": {"count": 1, "before_itbis_minor": 1000},
          "pagado": {"count": 1, "before_itbis_minor": 2000}
        }
      },
      "net_result_final": false,
      "documents_counted": 3,
      "documents_total": 5,
      "documents_in_bandeja": 1
    }
  ],
  "missing_rnc": [],
  "missing_ncf": [],
  "missing_payment_form": [],
  "missing_fiscal_data": [],
  "missing_fiscal_rows": [],
  "not_ready_rows": [],
  "unreviewed_movements_count": 1,
  "cuentas_por_cobrar": [],
  "cuentas_por_pagar": []
}
```

The sample minors are illustrative. Each currency the month actually contains is one block. Currencies are never added together.

| Field | Meaning |
| --- | --- |
| `today` | The server's day in the recording time zone (America/Santo_Domingo), from the one clock every Business "today" derives from. Clients compare `due_on` and default `settled_on` to this day, never to the browser's. |
| `earliest_month` | The first month (`YYYY-MM`) with a document this close would show, from the Business's whole history. `null` while it has none. A personal document the close leaves out does not count. |
| `payment_methods` | The methods the PATCH accepts, in this order. |
| `dgii_forms` | One status word per form, `606` and `607`, from the same summary the export packet writes for this calendar month, with today as the capture day. The words are the packet's own: `no_aplica` (the Business has no RNC), `needs_review` (an issue blocks the form, including a month that has not ended), `summary_only` (607 with only consumption sales under the detail threshold), `no_operations` (nothing to report), `prepared_candidate` (the packet writes the TXT file). Only `prepared_candidate` means the ZIP carries that form. A document in a currency other than DOP is a `needs_review` issue, never a line. |
| `closed` | True when every business document in the month has an RNC and a fiscal number that normalizes, or is sin comprobante. A blank number and a number that is not a B-series or E-series value both use `missing_ncf`. |
| `reasons` | Why `closed` is false. `missing_rnc` or `missing_ncf`, with the activity. |
| `missing_payment_form` | Purchases the 606 holds until a person sets Forma de Pago, marked paid or not, each with `payment_form` null. Forma de Pago is never defaulted. This list adds no `reasons` code, so it does not read into `closed`; `dgii_forms` carries the 606 status. |
| `missing_fiscal_data` | Every document the 606 or 607 holds this month, as a document line plus `missing`: what the export still needs from it, first fix first, in the export's own words (`expense_type_missing`, `missing_rnc`, `invalid_rnc`, `invalid_ncf`, `missing_date`, `missing_ncf`, `payment_method_missing`, else `detail_missing`), the same words Registros shows as `export_missing`. Empty when both forms carry every document, when nothing is reportable, and when the Business has no RNC. `closed` is month completion and never says the forms are ready. |
| `missing_fiscal_rows` | Legacy counts of `missing_fiscal_data`, grouped by family and currency with `{family, currency, count, by_currency}`. Retained for compatibility; Inicio reads `not_ready_rows`. |
| `not_ready_rows` | Inicio’s "Faltan datos" rows, from the same server projection and `ready: false` selection as Registros for the requested month. Each `{family, currency, count, by_currency}` opens that family’s tab, month and currency with `ready: false`, matching `overview.not_ready`. Purchases precede sales; families with several currencies have one row per currency and `by_currency: true`. `[]` means no missing data. Never null. |
| `income_before_itbis_minor` | Every accepted sale document in the month at its amount before ITBIS: the document's own net, the Registros Subtotal less any discount. A sale with an e-CF, or with a number that is missing or malformed, counts too, though the 607 leaves it out. Every document counts in its own currency's block. Only the 606 and 607 files and `dgii_forms` are DOP-only (`argus.domain.business.dgii_validation.declarable`, the one gate the export and month close share). A credit note subtracts once it is linked to the sale it returns; until then it counts nothing, as in Registros. A record typed with no file and no number counts too. |
| `expense_before_itbis_minor` | Every accepted purchase document in the month: the net after discount, or the whole total for a sin comprobante or consumer-final (B02 or E32) purchase. A purchase with a missing or malformed number counts too. A consumer-final purchase is not a 606 line (`fiscal_identity.kept_off_606`, the rule the export applies), so its ITBIS cannot be credited and is part of the cost. A credit note subtracts once linked. Each amount is `document_money.purchase_cost`, and the sum is `reporting_query.period_money`, the totals Registros counts. A purchase typed with no file and no number counts too. |
| `itbis_cobrado_minor` | The part of `itbis_charged_minor` that belongs to sales already marked `cobrado`. A linked credit note marked cobrado subtracts. |
| `net_result_final` | True when no document of this currency in the month is still `pendiente` (only while settlement is on). The net is in its own currency, so a rate never holds it; a rate matters only where the 606 and 607 convert to pesos (`dgii_foreign_currency`). A pending document in another currency does not hold it back. |
| `net_result_minor` | Income before ITBIS minus expenses before ITBIS. Negative when expenses are larger. |
| `more_than_one_currency` | The Business holds documents in more than one currency in some month: approved ones the close admits, in any month, or this month's Bandeja drafts. Inicio shows its currency choice whenever this is true, listing only this month's currencies. |
| `documents_counted` | How many of this currency's documents in the month the figures above count, from the same list: every approved one the close admits. |
| `documents_total` | How many documents of this currency the month holds: the approved ones the close admits (not those marked personal and left out) plus `documents_in_bandeja`. Inicio says "Incluye {documents_counted} de {documents_total} documentos". |
| `documents_in_bandeja` | The month's drafts in this currency the Bandeja still holds, dated as `unreviewed_movements_count` dates them. A draft counts in the currency its read or review named; one that names none yet (a note nobody reviewed, a read in flight) counts in the Business's own. A currency only the Bandeja holds gets its own block, with zero figures. The blocks' sum is `unreviewed_movements_count`. |
| `itbis_charged_minor` | ITBIS stated on the month's sales, the sin comprobante ones included. A linked credit note subtracts. |
| `itbis_paid_minor` | The ITBIS the month's purchases let the Business credit (`document_money.creditable_itbis`). A sin comprobante or consumer-final (B02 or E32) purchase adds none. A linked credit note subtracts. |
| `by_status` | Count and before-ITBIS total of every invoice and receipt line in the month, including one that is missing an RNC or a fiscal number. Invoice totals are the sale's net, signed, so a sale credit note subtracts. Receipt totals follow the same before-ITBIS rule as `expense_before_itbis_minor`. A purchase refund is no line. |
| `cuentas_por_cobrar` | Invoices still `pendiente`. The list amount is the document total, the amount still to collect. |
| `cuentas_por_pagar` | Receipts still `pendiente`. The list amount is the document total, the amount still to pay. |

A list item is `activity_id`, `document_kind` (`invoice` or `receipt`), `currency`, `occurred_on`, `total_minor`, `total`, `before_itbis_minor`, `before_itbis`, `itbis_minor`, `itbis`, `counterparty`, `rnc`, `ncf`, `ecf`, `status`, `sin_comprobante`, `due_on`, and `payment_form`. Each `_minor` field has a display string with the same name and no suffix, in the line's own currency. `before_itbis_minor` uses the document net when known, with the same whole-total exception for a sin comprobante or consumer-final (B02 or E32) receipt. `itbis_minor` and `itbis` are null when the document does not state ITBIS. `occurred_on` is the comprobante date the month places the line by. `counterparty`, `rnc`, `ncf`, and `ecf` come from the accepted record, as Registros shows them, and are null when it does not know them. `sin_comprobante` is true when the document is sin comprobante, and false otherwise. `due_on` is the due date a person set in review, as `YYYY-MM-DD`, and null while it is unknown. Nothing reads it from the document or defaults it. `payment_form` is a receipt's 606 Forma de Pago code (`01` to `07`) from its declaration: the one value the review shows, the approval fills from the account that paid, and the export prints. It is null for an invoice and while no one has chosen it. The settlement's `payment_method` stays what the PATCH recorded about how the document was settled; it is not the 606 code. The same item shape is used in every list in this contract.

An invoice is a recorded income activity. A receipt is a recorded expense activity. A purchase refund is neither: it counts in the figures and is no line. The printed total on the document already includes ITBIS when ITBIS is known. Document lists use the net after discount when available. When there is no net, the fallback subtracts the known ITBIS from the Total and treats unknown ITBIS as zero. A sin comprobante or consumer-final (B02 or E32) receipt uses the whole Total.

## Sin comprobante

A document is sin comprobante when a person states in review that it has no comprobante fiscal and the draft carries no NCF or e-CF. The statement is the draft fact `receipt_state` with the value `no_receipt` or `informal_receipt`. The owner sets it in chat or a prepare-holder sets it in review. It is editable while the draft is open, it is kept in the draft history, and it is locked when the draft is approved. A missing NCF alone never makes a document sin comprobante. A draft that carries an NCF or an e-CF has a comprobante, whatever `receipt_state` says.

A sin comprobante document counts in `income_before_itbis` or `expense_before_itbis`, a typed note stated `no_receipt` with no file included, as in Registros. Each one is in `by_status`. It is not a 606 or 607 line, and the DGII export lists it as excluded with the reason `no_fiscal_number`. It never adds a `missing_rnc` or `missing_ncf` reason, so it never keeps the month open. A personal sin comprobante purchase stays out of the month like any personal purchase.

A document that has a comprobante, or whose `receipt_state` is unknown, and has no RNC or fiscal number still keeps the month open.

Two ITBIS rules are decisions, recorded on 2026-10-20 by the coordinator. Lucas can overrule them.

- A sin comprobante purchase counts its whole total as expense, and none of its ITBIS is ITBIS paid. ITBIS paid without a valid comprobante cannot be credited, so it is part of the cost. Example: a 500.00 purchase that states 76.27 ITBIS adds 500.00 to `expense_before_itbis` and 0.00 to `itbis_paid`.
- A sin comprobante sale counts its total minus the ITBIS it states as income, and that ITBIS stays in `itbis_charged`, so the tax owed is never understated. Example: a 300.00 sale that states 45.76 ITBIS adds 254.24 to `income_before_itbis` and 45.76 to `itbis_charged`.

Receipt summaries and details, and expenses and their detail, carry the mark as `sin_comprobante` only when it is true. The draft dossier and every month-close and open-items line always carry it.

This mark is not a bank matching state. A bank line with no matched document is `falta_comprobante`, and a bank line that needs no comprobante is `no_lleva_comprobante`. This mark is a recorded document that a person stated has no comprobante fiscal.

## Venta

A Venta is an invoice the business has already issued. In the Bandeja the person uploads or captures it the same way as a receipt and may name the document type at that moment. The type is `venta`. A purchase is `recibo`. The same bytes keep a named type from the first save. A later upload of those bytes that names the other type is `409` `document_type_conflict`; over an upload that named no type it returns the stored document. Any other value is `422` `document_type_invalid`. When the upload names no type, the read sets it: a comprobante its buyer issues (B11, B13, B17, E41, E43 or E47) is a `recibo`; any other document whose issuer RNC is the Business's own tax id from the fiscal profile is a `venta`, anything else a `recibo`, and the draft says the read chose it when it compared the two numbers; with no Business RNC nothing tells a sale from a purchase, so the read chooses `recibo` and the person may switch it; with no issuer, `recibo` is a default and not the read's choice. The first RNC the Business saves types its open drafts once more by the same rule; a later change of RNC types none. A typed note (`POST /business/captures`) follows the same rule; it names no type and prints no issuer, so it is a default `recibo` with a Business RNC and the read's choice without one. While the draft is open the owner or a preparer may change the type in review. Once approved it cannot change.

The read is the same read a receipt gets. The reader prompt stays as it is. The capture type gives the printed fields their meaning on a Venta:

| Printed field | Meaning on a Venta |
| --- | --- |
| RNC | The client's RNC or cédula. The Business's own number on the invoice is the issuer, so a Venta read that way leaves the RNC unknown. |
| NCF or e-CF | The fiscal number the business already issued |
| ITBIS | ITBIS charged |

A Venta is prepared as an income activity, which this contract calls an invoice. It counts in income before ITBIS, in ITBIS charged, and in the 607 selection. While its status is `pendiente` it appears in Por cobrar. `cobrado` removes it from that list and leaves the amount in the month it was issued. A missing client RNC or a missing fiscal number keeps the month open.

Recording a Venta uses the income approval, into a business account. The Bandeja shows the type. Approval of a Venta sends `record_income`.

Creating an invoice, issuing an NCF, and running a numbering sequence are outside this contract.

The RNC field holds one number. It does not record whether that number is an RNC, a cédula, or a passport. A passport with no nonzero digit cannot be stored there. That identification type is an open question for a future 607 file. The printed name stays the counterparty the read found.

Personal expenses stay out of the month unless the accountant has answered yes to including them. Sales marked personal stay out. Transfers and other activity kinds stay out.

Pending documents are the receivables and payables. They do not flip `closed` to false. The month still closes when every document in it has an RNC and a fiscal number. Paying one later does not move its amount into another month.

## Open items

The month lists show only what was issued in that month. Inicio shows what is still owed, so a September invoice that is still `pendiente` stays in Por cobrar when the person views October.

```json
{
  "today": "2026-10-21",
  "cuentas_por_cobrar": {
    "count": 1,
    "totals": [{"currency": "DOP", "total_minor": 5900, "total": "59.00"}],
    "overdue": {
      "count": 1,
      "totals": [{"currency": "DOP", "total_minor": 5900, "total": "59.00"}]
    },
    "items": [
      {
        "activity_id": "…",
        "document_kind": "invoice",
        "currency": "DOP",
        "occurred_on": "2026-09-12",
        "total_minor": 5900,
        "total": "59.00",
        "before_itbis_minor": 5000,
        "before_itbis": "50.00",
        "itbis_minor": 900,
        "itbis": "9.00",
        "counterparty": "Cliente de práctica",
        "rnc": "131000001",
        "ncf": "B0100000001",
        "ecf": null,
        "status": "pendiente",
        "sin_comprobante": false,
        "due_on": "2026-10-12",
        "payment_form": null
      }
    ]
  },
  "cuentas_por_pagar": {"count": 0, "totals": [], "overdue": {"count": 0, "totals": []}, "items": []}
}
```

| Field | Meaning |
| --- | --- |
| `today` | The same server day the month read carries. Overdue is decided against it. |
| `cuentas_por_cobrar` | Every invoice still `pendiente`. The same documents the month read lists in its `cuentas_por_cobrar`, from every month together. |
| `cuentas_por_pagar` | Every receipt still `pendiente`, chosen the same way. |
| `count` | How many pending documents the list has, including the ones past the cap. |
| `totals` | The sum of `total_minor` for every pending document in the list, one entry per currency. Currencies are never added together or converted. A currency with no pending document has no entry. |
| `overdue` | The pending documents in the list whose `due_on` is before `today`, counted and summed the same way as `totals`, over every pending document and not only the page. A document with no due date is never overdue, and neither is one due today. |
| `items` | The first 100 pending documents. Documents with a `due_on` come first, soonest due date first. Documents without one follow, by `occurred_on`. Ties go by `occurred_on` and then `activity_id`. The item shape is the month-close list item. |

Marking a document `cobrado` or `pagado` with the PATCH above removes it from this read. Setting it back to `pendiente` returns it. The month summary and the close checklist stay month-scoped.

A person sets the due date in review (`PATCH /business/drafts/{draft_id}/review`) while the draft is open. It locks with the other facts once the document is approved. The month lists keep their `occurred_on` order.

## PATCH

```json
{"status": "cobrado", "settled_on": "2026-10-18", "payment_method": "transferencia"}
```

Invoice statuses are `pendiente` and `cobrado`. Receipt statuses are `pendiente` and `pagado`. Methods are `efectivo`, `transferencia`, `tarjeta`, `credito`, and `otro`.

`pendiente` must omit `settled_on` and `payment_method`. Either settled status requires both.

```json
{
  "activity_id": "…",
  "document_kind": "invoice",
  "status": "cobrado",
  "settled_on": "2026-10-18",
  "payment_method": "transferencia",
  "changed": false
}
```

`changed` is false when this request matches the stored settlement. The history row count stays the same.

## Data-model checklist

**Needs.** The summary has to answer the net result before ITBIS, the ITBIS still owed, counts and before-ITBIS totals by status, which documents lack an RNC or a fiscal number, the open receivables and payables, and whether the month is closed.

**Grain.** One settlement row is one recorded activity in one Business. The activity is the same row the export already reads. The month summary is not a stored row. It is computed when the caller asks.

**History.** `business_document_settlement_revisions` is append-only. Each change stores the actor, the time, and the previous status, date, and method. A repeat of the same request does not append. Updates and deletes of a revision are rejected.

**Table shape.** `business_document_settlements` holds space, owner, activity, document kind, status, settlement date, payment method, and updated time. It does not hold amounts, ITBIS, RNC, NCF, or the actor. The revision holds the actor and the previous status, date, and method.

**Parts, not ratios.** Amount, ITBIS, and the activity date stay on the recorded activity and its draft. The summary subtracts those parts. The ratio and the month totals are not stored.

**Constraints.** Status is checked against the document kind. A pending row has no date and no method. A settled row has both. The method is a checked set. The activity must belong to the owner. The space must belong to that owner. Revisions cannot be updated or deleted.

**Retention.** These rows follow the business record. The working assumption is ten years, and counsel has not signed that period. This migration adds no purge.

**Immutable raw input.** Applying a settlement does not write the activity amount, the ITBIS, the RNC, or the NCF.

**Idempotency.** The stored status, date, and method are compared with the request. Equality is a no-op.

**Venta.** The Bandeja type lives on the capture draft and is copied onto the business resolution when that draft is prepared. Both are existing JSON documents. This change adds no column, no table, and no migration. A later revision keeps the type. A Venta's kind is income. Changing that kind is refused. The month-close query below is unchanged: a recorded Venta is an income activity in that read.

**Query.** Activities come from the same scoped read the export uses (`current_activities` on the Business scope). Draft facts are this read.

```sql
select e.activity_id::text as activity_id,
       e.updated_at,
       e.resolution
from public.financial_import_events e
where e.user_id = $owner
  and e.owner_space_id = $space
  and e.activity_id is not null
  and e.resolution ? 'business'
order by e.updated_at desc, e.id desc
```

Status is a separate read of the settlement table, including a recorded activity that has no draft.

```sql
select activity_id::text as activity_id,
       status,
       settled_on,
       payment_method
from public.business_document_settlements
where space_id = $space
  and owner_id = $owner
```

The latest draft for an activity supplies RNC, NCF, e-CF, ITBIS, the 607 billed amount when the draft declares one, the personal mark, the inclusion answer, and the receipt state. That draft is the current `resolution` on the import event. The 607 reads a different row: the approved revision at or before the approval receipt version, and it requires that receipt. The two agree until a personal mark or a 606 inclusion answer is written after approval, or until an accepted draft has no approval receipt. Month close keeps reading the current draft. This note records the gap and does not change the read. The settlement row supplies status. Totals are then summed in `summarize` from those parts and the activity's minor-unit total. `EXPLAIN` for both reads needs a disposable database with the migrations applied. This change did not have one, so no plan is attached. Staging and production were not migrated from here.
