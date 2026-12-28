import { describe, expect, test } from "bun:test";
import assert from "node:assert/strict";
import { readReturnPath, returnPathFor } from "../lib/auth-return-path";
import { authLoginPathFromSearch, pathWithSearch } from "../lib/landing-intent";

describe("sign-in return path", () => {
  test("a signed-out transfer email returns to the transfer screen without an acceptance token", () => {
    const id = "4100626b-f480-4249-97bd-04bdc03f1a15";
    const login = authLoginPathFromSearch(`?transfer=${id}&accept=1&token=discard`, "/biz");
    expect(readReturnPath(login.slice(login.indexOf("?")))).toBe(`/biz?transfer=${id}`);
    expect(login).not.toContain("accept");
    expect(login).not.toContain("token");
  });
  test("a signed-out Business receipt link returns to that receipt", () => {
    const login = authLoginPathFromSearch("?receipt=rcpt-123&utm_source=whatsapp", "/biz");
    const search = login.slice(login.indexOf("?"));
    expect(readReturnPath(search)).toBe("/biz?receipt=rcpt-123");
  });

  test("a signed-out canonical draft link returns to the same draft", () => {
    const id = "10000000-0000-4000-8000-000000000002";
    const login = authLoginPathFromSearch(`?draft=${id}&unexpected=drop&utm_source=whatsapp`, "/biz");
    assert.equal(readReturnPath(login.slice(login.indexOf("?"))), `/biz?draft=${id}`);
    assert.equal(login.includes("unexpected"), false);
    assert.equal(readReturnPath(`?return_to=${encodeURIComponent(`//evil.example/biz?draft=${id}`)}`), undefined);
    assert.equal(readReturnPath(`?return_to=${encodeURIComponent(`https://evil.example/biz?draft=${id}`)}`), undefined);
    assert.equal(readReturnPath(`?return_to=${encodeURIComponent("/biz?draft=<script>&unexpected=drop")}`), "/biz");
  });

  test("Business views and conversations survive; other query keys do not", () => {
    expect(readReturnPath("?return_to=%2Fbiz%3Fview%3Dinbox%26evil%3D1")).toBe("/biz?view=inbox");
    expect(readReturnPath("?return_to=%2Fbiz%3Fconversation%3Dabc-9")).toBe("/biz?conversation=abc-9");
  });

  test("unlisted paths and other origins are refused", () => {
    expect(readReturnPath("?return_to=%2F%2Fevil.example%2Fbiz")).toBeUndefined();
    expect(readReturnPath("?return_to=https%3A%2F%2Fevil.example%2Fbiz")).toBeUndefined();
    expect(readReturnPath("?return_to=%2Faccount%2Fsecurity")).toBeUndefined();
    expect(readReturnPath("?return_to=%2Fbiz%3Freceipt%3D%253Cscript%253E")).toBe("/biz");
  });

  test("chat sign-in keeps its existing shape", () => {
    expect(authLoginPathFromSearch("", "/chat")).toBe("/?from_path=%2Fchat&auth=login");
  });

  test("a refused return_to never rides into the chat URL", () => {
    expect(pathWithSearch("/chat", "?return_to=%2Faccount%2Fsecurity&utm_campaign=x&auth=login")).toBe(
      "/chat?utm_campaign=x",
    );
  });
});


test("lifecycle action preserves its Business through sign-in without a side effect", () => {
  const params = new URLSearchParams("lifecycle=close&business=39d12d09-bebe-4992-b6dc-cb1a84d52438");
  expect(returnPathFor("/biz", params)).toBe("/biz?lifecycle=close&business=39d12d09-bebe-4992-b6dc-cb1a84d52438");
});

test("the approval email returns a signed-out admin to the same read-only page", () => {
  const path = "/auth/access-requests/4100626b-f480-4249-97bd-04bdc03f1a15";
  const login = authLoginPathFromSearch("?approve=true&email=drop", path);
  expect(readReturnPath(login.slice(login.indexOf("?")))).toBe(path);
  expect(login).not.toContain("approve%3D");
  expect(login).not.toContain("email");
  expect(returnPathFor("/auth/access-requests/invalid", new URLSearchParams())).toBeUndefined();
});
