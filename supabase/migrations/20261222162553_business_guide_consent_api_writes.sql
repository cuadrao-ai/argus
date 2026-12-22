revoke insert (user_id, space_id, copy_version)
  on public.business_consent_acceptances from authenticated;
revoke insert (user_id, card_id)
  on public.business_guide_dismissals from authenticated;

drop policy business_consent_acceptances_insert on public.business_consent_acceptances;
drop policy business_guide_dismissals_insert on public.business_guide_dismissals;
