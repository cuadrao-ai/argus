-- A person's own deletion run may also give their alias to the names it finds in
-- an upload's binding or deleted marker, and in the key of a note they typed.
-- Every other change to those rows is refused as before.
-- A source whose change touches nothing the search index reads no longer refreshes it.

begin;

set local lock_timeout = '5s';

CREATE FUNCTION argus_private.business_source_author(p_source_key text) RETURNS text
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$
    select case when split_part(p_source_key,':',1)=any(array['web','capture'])
        then split_part(p_source_key,':',2) end;
$$;
REVOKE ALL ON FUNCTION argus_private.business_source_author(text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION argus_private.business_custody_identity_json(v jsonb, u text, p text, a text) RETURNS jsonb
    LANGUAGE plpgsql IMMUTABLE
    SET search_path TO ''
    AS $$
declare result jsonb; k text; item jsonb;
begin
    if strpos(v::text,u)=0 then return v; end if;
    if jsonb_typeof(v)='array' then
        select coalesce(jsonb_agg(argus_private.business_custody_identity_json(value,u,p,a) order by ordinality),'[]'::jsonb)
            into result from jsonb_array_elements(v) with ordinality;
        return result;
    elsif jsonb_typeof(v)<>'object' or v is null then return v;
    end if;
    result:='{}'::jsonb;
    for k,item in select * from jsonb_each(v) loop
        if item=to_jsonb(u) and k=any(array['actor_id','issuer_id','consenting_actor_id','revoked_by','recipient_id']) then item:=to_jsonb(a);
        elsif item=to_jsonb(u) and k=any(array['user_id','owner_id','record_owner_id','reversal_of_owner_id','activity_owner_id','account_owner_id','goal_owner_id','destination_owner_id']) then item:=to_jsonb(p);
        else item:=argus_private.business_custody_identity_json(item,u,p,a);
        end if;
        result:=result||jsonb_build_object(k,item);
    end loop;
    if v->>'actor_id'=u and v?'display_name' then result:=result||'{"display_name":"Exmiembro"}'::jsonb; end if;
    if v->>'issuer_id'=u and v?'issuer_display_name' then result:=result||'{"issuer_display_name":"Exmiembro"}'::jsonb; end if;
    return result;
end;
$$;

-- Every guard asks this function, which looks up a saved proof by the row it is for.
-- It never plans a scan: while a move runs, the table grows with each row it rewrites.
CREATE INDEX business_custody_changes_old_row_idx
    ON argus_private.business_custody_changes USING hash (old_row);
ALTER FUNCTION argus_private.business_custody_identity_change(text, jsonb, jsonb)
    SET enable_seqscan TO off;

CREATE OR REPLACE FUNCTION argus_private.business_custody_before_fiscal_identity_change(p_table text, p_old jsonb, p_new jsonb) RETURNS boolean
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
declare m record; expected jsonb; k text; v_actor uuid; v_issuer uuid;
begin
    if argus_private.business_custody_graph_identity_change(p_table,p_old,p_new) then return true; end if;
    if current_user<>'postgres' or coalesce(current_setting('argus.business_departure_actor',true),'')='' then
        return false;
    end if;
    v_actor:=current_setting('argus.business_departure_actor')::uuid;
    select a.*,s.created_by,s.current_owner_id into m
        from argus_private.business_departure_aliases a
        join public.spaces s on s.id=a.space_id
        join argus_private.account_deletion_runs d on d.id=a.deletion_run_id
        where a.actor_id=v_actor and a.departing_user_id=d.user_id and a.claim_id=d.claim_id
            and d.claimed_until>clock_timestamp() and d.status<>'done';
    if not found then return false; end if;
    -- An upload names its uploader in its binding or in its deleted marker. Its
    -- Business is the one its connection belongs to.
    if p_table='financial_document_extractions' then
        return exists(select 1 from public.financial_source_connections c
                where c.id=(p_old->>'connection_id')::uuid and c.owner_space_id=m.space_id)
            and p_new=argus_private.business_custody_identity_json(p_old,m.departing_user_id::text,m.departing_user_id::text,m.actor_id::text);
    end if;
    if p_old->>'space_id' is distinct from m.space_id::text
        or p_table<>all(array['business_sources','business_draft_revisions','business_draft_sources',
            'business_questions','business_turns','business_action_receipts','business_client_grants',
            'business_access_invites','business_receipt_reading_consents','business_receipt_consent_commands',
            'business_ai_consents','business_lifecycle_commands','business_ownership_transfers',
            'business_whatsapp_ai_consents']) then return false; end if;
    expected:=argus_private.business_custody_identity_json(p_old,m.departing_user_id::text,m.departing_user_id::text,m.actor_id::text);
    foreach k in array array['owner_id','target_id','historical_issuer_id'] loop
        if p_old->>k=m.departing_user_id::text then
            expected:=expected||jsonb_build_object(k,m.actor_id);
        end if;
    end loop;
    if p_table=any(array['business_client_grants','business_access_invites']) and p_old->>'issuer_id'=m.departing_user_id::text then
        v_issuer:=coalesce(m.current_owner_id,m.created_by);
        expected:=expected||jsonb_build_object('issuer_id',v_issuer,'historical_issuer_id',m.actor_id);
    elsif p_table='business_turns' and p_old->>'actor_id'=m.departing_user_id::text then
        expected:=expected||jsonb_build_object('sender_hash',encode(extensions.digest(m.actor_id::text,'sha256'),'hex'));
    elsif p_table='business_sources' and argus_private.business_source_author(p_old->>'source_key')=m.departing_user_id::text then
        expected:=expected||jsonb_build_object('source_key',overlay(p_old->>'source_key' placing m.actor_id::text from strpos(p_old->>'source_key',':')+1 for 36));
    end if;
    if p_table='business_action_receipts' and p_old->'command' is distinct from expected->'command' then
        expected:=expected||jsonb_build_object('input_hash',p_new->'input_hash');
    end if;
    return expected=p_new and exists(select 1 from argus_private.business_custody_changes
        where space_id=m.space_id and table_name=p_table and old_row=p_old and new_row=p_new);
end;
$$;

CREATE OR REPLACE FUNCTION argus_private.business_custody_graph_identity_change(p_table text, p_old jsonb, p_new jsonb) RETURNS boolean
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
declare v_space uuid; m record; expected jsonb; prefix text; destination text;
begin
    if current_user<>'postgres' or coalesce(current_setting('argus.business_custody_space',true),'')='' then
        return false;
    end if;
    v_space:=current_setting('argus.business_custody_space')::uuid;
    select moves.departing_user_id::text as u,r.custodian_id::text as p,r.deleted_actor_id::text as a,moves.started_at
        into m from argus_private.business_custody_moves moves
        join argus_private.business_custody_reservations r on r.space_id=moves.space_id
        where moves.space_id=v_space;
    if not found then return false; end if;
    expected:=argus_private.business_custody_identity_json(p_old,m.u,m.p,m.a);
    if p_table='financial_document_extractions' then
        foreach prefix in array array['source','rebuilt'] loop
            if p_old->>(prefix||'_path') is not null then
                select destination_path into destination from argus_private.business_custody_objects
                    where space_id=v_space and source_path=p_old->>(prefix||'_path')
                        and sha256=p_old->>(prefix||'_sha256')
                        and size_bytes=(p_old->>(prefix||'_size_bytes'))::bigint
                        and media_type=p_old->>(prefix||'_media_type') and verified_at is not null
                        and destination_path=(case when prefix='source' then 'sealed/' else 'rebuilt/' end)||m.p||'/'||(p_old->'draft'->>'sha256');
                if not found then return false; end if;
                expected:=expected||jsonb_build_object(prefix||'_path',destination);
            end if;
        end loop;
        expected:=expected||'{"preparation_job":null}'::jsonb;
    elsif p_table='financial_source_connections' then
        expected:=expected||jsonb_build_object('external_ref','retained:'||(p_old->>'id'),
            'secret_ciphertext',null,'secret_key_fingerprint',null,'sync_cursor',null,'lease_holder',null,'lease_until',null);
    elsif p_table=any(array['business_receipt_reading_consents','business_receipt_consent_commands','business_ai_consents','business_lifecycle_commands','business_ownership_transfers']) then
        if p_old->>'owner_id'=m.u then expected:=expected||jsonb_build_object('owner_id',m.a); end if;
        if p_old->>'target_id'=m.u then expected:=expected||jsonb_build_object('target_id',m.a); end if;
        if p_table=any(array['business_receipt_reading_consents','business_ai_consents'])
            and p_old->>'owner_id'=m.u and p_old->>'revoked_at' is null then
            expected:=expected||jsonb_build_object('revoked_at',m.started_at);
            if p_table='business_ai_consents' then expected:=expected||jsonb_build_object('revoked_by',m.a); end if;
        end if;
    elsif p_table='business_whatsapp_ai_consents' then
        expected:=expected||jsonb_build_object('sender_hash','\x'||encode(extensions.digest(m.a,'sha256'),'hex'));
        if p_old->>'revoked_at' is null then
            expected:=expected||jsonb_build_object('revoked_at',m.started_at,'revoked_by',m.a);
        end if;
    elsif p_table='business_sources' and argus_private.business_source_author(p_old->>'source_key')=m.u then
        expected:=expected||jsonb_build_object('source_key',overlay(p_old->>'source_key' placing m.a from strpos(p_old->>'source_key',':')+1 for 36));
    elsif p_table='financial_record_revisions' and p_old->>'recorded_by'=m.u then
        expected:=expected||'{"recorded_by":null}'::jsonb;
    elsif p_table='financial_asset_changes' and p_old->>'recorded_by'=m.u then
        expected:=expected||jsonb_build_object('recorded_by',m.a);
    elsif p_table='business_turns' and p_old->>'actor_id'=m.u then
        expected:=expected||jsonb_build_object('sender_hash',encode(extensions.digest(m.a,'sha256'),'hex'));
    end if;
    -- Hash uses the typed Python contract's canonical serialization. Only the
    -- identity-rewritten command may change; no amount, outcome or source edit.
    if p_table='business_action_receipts' and p_old->'command' is distinct from expected->'command' then
        expected:=expected||jsonb_build_object('input_hash',p_new->'input_hash');
    end if;
    if expected is distinct from p_new then return false; end if;
    return exists(
        select 1 from argus_private.business_custody_changes c
        join argus_private.business_custody_moves moves on moves.space_id=c.space_id
        join argus_private.account_deletion_runs d on d.id=moves.deletion_run_id
        join argus_private.business_custody_reservations r on r.space_id=moves.space_id
        join argus_private.account_placeholders p on p.id=r.custodian_id
        join auth.users u on u.id=p.id
        where c.space_id=v_space and c.table_name=p_table and c.old_row=p_old and c.new_row=p_new
            and d.user_id=moves.departing_user_id and d.claim_id=moves.claim_id
            and d.claimed_until>clock_timestamp() and d.status<>'done'
            and u.banned_until>clock_timestamp() and u.raw_app_meta_data->>'placeholder'='true'
    );
end;
$$;

CREATE OR REPLACE FUNCTION argus_private.business_search_on_source() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
    -- The projection reads a source's key only for these two comparisons.
    if tg_op = 'UPDATE'
        and row(old.space_id, old.connection_id, old.kind,
            old.source_key = 'supporting:' || old.connection_id::text,
            old.source_key = 'attachment:' || old.connection_id::text)
        is not distinct from row(new.space_id, new.connection_id, new.kind,
            new.source_key = 'supporting:' || new.connection_id::text,
            new.source_key = 'attachment:' || new.connection_id::text) then
        return null;
    end if;
    perform argus_private.business_search_refresh('documents', u.upload)
    from (
        select distinct upload
        from unnest(array[old.connection_id, new.connection_id]) upload
    ) u;
    -- A record's row carries its files. A source is linked after it is
    -- written and unlinked before it goes, so only a change reaches a record.
    if tg_op = 'UPDATE' then
        perform argus_private.business_search_refresh_activity(e.activity_id)
        from public.business_draft_sources l
        join public.financial_import_events e on e.id = l.draft_id
        where l.source_id = new.id and e.activity_id is not null;
    end if;
    return null;
end;
$$;

commit;
