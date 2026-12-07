import { describe, expect, test } from "bun:test";
import { businessChatAvailable, type BusinessWorkspaceInfo } from "../lib/business-api";

const payload: BusinessWorkspaceInfo = {
  accounts: [],
  currencies: ["DOP"],
  assistant_available: true,
  chat_available: true,
  invoicing_available: false,
  receipt_limits: { max_bytes: 1, media_types: ["image/png"] },
};

describe("Business chat is offered only when the backend says so", () => {
  test("a missing payload, a payload without the field, and false all keep chat closed", () => {
    const older: Partial<BusinessWorkspaceInfo> = { ...payload };
    delete older.chat_available;
    expect(businessChatAvailable(null)).toBe(false);
    expect(businessChatAvailable(older as BusinessWorkspaceInfo)).toBe(false);
    expect(businessChatAvailable({ ...payload, chat_available: false })).toBe(false);
    expect(businessChatAvailable(payload)).toBe(true);
  });
});
