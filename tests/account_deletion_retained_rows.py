"""Stored legacy rows needed to prove the surviving account-erasure path."""

import uuid


def seed_retired_memory_state(connection, owner_id: str) -> None:
    suffix = uuid.uuid4().hex
    candidate_id = f"candidate-{suffix}"
    receipt_id = f"receipt-{suffix}"
    record_id = f"record-{suffix}"
    provider_ref = f"provider-{suffix}"
    with connection.cursor() as cursor:
        cursor.execute(
            """
            insert into public.memory_settings (owner_id,category)
            values (%s,'workflow_preference')
            """,
            (owner_id,),
        )
        cursor.execute(
            """
            insert into public.memory_candidates (
              id,
              owner_id,
              category,
              source_label,
              source_value,
              future_benefit,
              trigger,
              proposed_context,
              opt_in_scope,
              sensitivity_status,
              sensitivity_flags,
              sensitivity_policy_version,
              sensitivity_content_digest
            )
            values (
              %s,
              %s,
              'workflow_preference',
              'Show assumptions first',
              'Show assumptions before every result explanation.',
              'Keeps future result reviews consistent.',
              'explicit_request',
              'ordinary',
              array['workflow_preference'],
              'clear',
              '{}'::text[],
              'argus.memory-sensitivity/v1',
              %s
            )
            """,
            (candidate_id, owner_id, f"sha256:{'4' * 64}"),
        )
        cursor.execute(
            """
            insert into public.memory_consent_actions (
              id,
              owner_id,
              action,
              candidate_id,
              requested_scope,
              granted_scope,
              effective_scope,
              idempotency_key
            )
            values (
              %s,
              %s,
              'candidate_confirmation',
              %s,
              array['workflow_preference'],
              array['workflow_preference'],
              array['workflow_preference'],
              %s
            )
            """,
            (receipt_id, owner_id, candidate_id, candidate_id),
        )
        cursor.execute(
            """
            insert into public.memory_records (
              id,
              owner_id,
              candidate_id,
              consent_action_id,
              category,
              label,
              value
            )
            values (
              %s,
              %s,
              %s,
              %s,
              'workflow_preference',
              'Show assumptions first',
              'Show assumptions before every result explanation.'
            )
            """,
            (record_id, owner_id, candidate_id, receipt_id),
        )
        cursor.execute(
            """
            insert into public.memory_provenance (
              owner_id,
              record_id,
              ordinal,
              source_kind,
              source_id,
              source_version
            )
            values (%s,%s,0,'decision_note',%s,'v1')
            """,
            (owner_id, record_id, f"decision-{suffix}"),
        )
        cursor.execute(
            """
            insert into public.memory_prompt_history (
              owner_id,
              category,
              last_proactive_prompt_at,
              updated_at
            )
            values (%s,'workflow_preference',now(),now())
            """,
            (owner_id,),
        )
        cursor.execute(
            """
            insert into public.memory_reconciliations (
              owner_id,
              record_id,
              generation,
              operation,
              status
            )
            values (%s,%s,1,'create','pending')
            """,
            (owner_id, record_id),
        )
        cursor.execute(
            """
            insert into public.memory_provider_projections (
              owner_id,
              record_id,
              provider_ref,
              generation
            )
            values (%s,%s,%s,1)
            """,
            (owner_id, record_id, provider_ref),
        )
        cursor.execute(
            """
            insert into public.memory_provider_cleanup (
              owner_id,
              record_id,
              provider_ref,
              generation
            )
            values (%s,%s,%s,1)
            """,
            (owner_id, record_id, f"{provider_ref}-cleanup"),
        )
