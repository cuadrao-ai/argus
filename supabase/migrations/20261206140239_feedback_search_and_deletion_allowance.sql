-- Search feedback (#2744) is its own feedback type, and the account-deletion
-- fallback counts against its own allowance, so feedback never blocks it.
alter table public.feedback
    drop constraint feedback_type_check,
    add constraint feedback_type_check check (
        type = any (array['bug', 'feature', 'general', 'account_deletion_request', 'search'])
    );

alter table public.usage_counters
    drop constraint usage_counters_resource_check,
    add constraint usage_counters_resource_check check (
        resource = any (
            array['chat_messages', 'backtest_runs', 'backtest_jobs', 'feedback', 'account_deletion_requests']
        )
    );
