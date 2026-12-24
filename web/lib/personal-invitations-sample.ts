import { PERSONAL_INVITE_DUPLICATE, type PersonalInvitation, type PersonalInvitationPage, type PersonalInvitationSource } from "./personal-invitations";

/** A sample answer uses the same window and contract, without any mail or network. */
export function createSamplePersonalInvitationsSource(): PersonalInvitationSource {
  const link = `https://cuadrao.example/i/${crypto.randomUUID()}`;
  let history: PersonalInvitation[] = [];
  const keys = new Set<string>();
  const page = (offset = 0): PersonalInvitationPage => ({
    link, sent: history.length, joined: 0, history: history.slice(offset, offset + 20),
    next_cursor: history.length > offset + 20 ? String(offset + 20) : null,
  });
  return {
    read: async (cursor) => page(cursor ? Number(cursor) : 0),
    send: async ({ email, idempotency_key }) => {
      if (keys.has(idempotency_key)) return page();
      if (history.some(row => row.email === email)) {
        throw Object.assign(new Error(), { code: PERSONAL_INVITE_DUPLICATE, status: 409 });
      }
      keys.add(idempotency_key);
      history = [{ id: crypto.randomUUID(), email, created_at: new Date().toISOString(), status: "pending" }, ...history];
      return page();
    },
  };
}
