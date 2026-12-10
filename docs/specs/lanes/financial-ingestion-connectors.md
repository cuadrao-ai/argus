# Saved import evidence and removal

The personal connector enrollment and sync surfaces are retired. These notes describe retained evidence, the shared ledger and deletion only.

## The import-candidate contract

Code: `src/argus/domain/ingestion/contract.py` (`ImportCandidate`). Every
connector emits only this, through `CandidateSink.submit`.

| Concern | Field(s) | Rule |
| --- | --- | --- |
| Source identity | `source.source`, `source.connection_id`, `source.external_id` | The triple names one observation; re-delivery of the triple is the same evidence |
| Provider change | `source.revision`, `source.replaces_external_id` | A newer observation of the same fact; Plaid posted rows name their pending row |
| Observation time | `source.observed_at` | When the source produced or Argus fetched it; excluded from the content fingerprint |
| Kind of evidence | `evidence` | `transaction`, `balance`, `statement_period`, `due_notice`, `payment_notice`, `unclassified` (something financial arrived; the person says what it is) |
| Lifecycle | `status` | `pending`, `posted`, `unknown`, `removed` |
| Account reference | `account.*` | External id, institution, name, last-four mask, currency, type hint. Never a Cuadrao account id |
| Dates | `occurred_on`, `occurred_at`, `posted_on`, `due_on`, `period_*` | Activity date, settlement date, due date and statement period stay separate (MVEE §5 Dates) |
| Money | `amount`, `currency`, `direction` | Positive decimal string plus direction; `currency=None` when the source does not say (no DOP/USD guess) |
| Meaning hint | `kind_hint` | `expense`, `income`, `transfer`, `card_payment`, `refund`, `fee`, `unknown`; a hint, not a decision |
| Display text | `merchant`, `description`, `excerpt`, `attachments[].filename` | Untrusted; normalized to inert, capped single-line text |
| Source files | `attachments[]` | Reference plus SHA-256 and size only; bytes are not in the candidate |
| Doubt | `uncertain` and `unresolved()` | Missing is `None`; doubtful is listed; both must be resolved by the person before acceptance |

Unknown fields are refused (`extra="forbid"`), so raw mail bodies or transport payloads cannot pass through the contract.

## Ownership

| Responsibility | Owner | Not owned by |
| --- | --- | --- |
| Saved observations and event state | Reconciliation | The ledger |
| Canonical writes, money rules, idempotency | `MoneyService` and existing recording owners | Source cleanup |
| Existing grants and unreviewed-source cleanup | `IngestionHub.disconnect` and its registered cleanup adapters | Reconciliation does not revoke credentials |

### Deduplication rules (reconciliation)

1. Same `(source, connection_id, external_id)`: the same observation. Unchanged
   fingerprint is a no-op; a changed fingerprint is a new revision of it.
2. `replaces_external_id`: the new observation supersedes the named one inside
   the same event (pending to posted), even when the amount changed.
3. Different sources join one event automatically only on a *strong* match:
   equal amount, known and equal currency, dates within five days, both sides
   on the same person-confirmed account, and no contradiction in direction or
   card mask. An event holds at most one live observation per source; two
   different observations from the same source are two different purchases
   unless rule 2 links them.
4. Equal amount and date alone never merge anything. When more than one event
   could match, nothing is linked automatically; the person decides.
5. Statements match against accepted events and open drafts the same way and
   never add a second copy of activity already recorded. Activity recorded by
   other means (manual, voice) is offered as `existing_activity_matches` for
   the person to link instead of recording again.
6. A reviewed batch records only items with no open question (nothing
   unresolved, no duplicate flag, no balance-coverage question, unchanged
   since review); every other item stays for individual review.

## Evidence is not a conclusion

- A due-date notice can inform a Plan reminder; it never marks anything paid.
- An alert's "available balance" is partial evidence (`balance_scope`), not a
  reconciled account balance; at most it proposes a balance check for review.
- A payment-received notice is evidence that may match a recorded payment; it
  does not create one by itself.
- A device notification or pending row is not proof of settlement.

## Disconnect, retention and credentials

- **Disconnect** (`POST /api/v1/financial-connections/{id}/disconnect`) tries
  revocation of any saved grant, then
  always deletes the stored credential, cursor and lease, then deletes
  unreviewed drafts from that connection. Confirmed activity is the person's
  record and stays, with minimal provenance (source kind, dates, external id).
  A failed provider revocation is reported so the person can revoke there too.
- **Retention:** candidates keep extracted fields, a capped excerpt and
  attachment references, never full email bodies or provider payloads.
- **Previously stored credentials** remain bound to `source:connection_id`. The account-erasure process keeps a pending grant if it cannot decrypt and revoke it.
- **Untrusted content:** email bodies, attachments and notification text are
  data. No model or rule executes them; extraction outputs only contract fields.
