DROP POLICY households_member_select ON public.households;
DROP POLICY household_members_peer_select ON public.household_members;
DROP POLICY household_account_grants_member_select ON public.household_account_grants;
DROP FUNCTION public.is_active_household_member(uuid, uuid);
