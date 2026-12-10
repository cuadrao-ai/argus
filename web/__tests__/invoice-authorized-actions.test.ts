import { afterEach, beforeEach, expect, test } from "bun:test";
import * as api from "@/lib/business-invoices-api";
import { getChosenGrant, setChosenGrant } from "@/lib/business-grant";
import { invoiceId, invoiceScope, savedInvoice } from "./fixtures/business-invoice-fixture";

const previousFetch = globalThis.fetch, previousMock = process.env.NEXT_PUBLIC_MOCK_AUTH, previousGrant = getChosenGrant();
beforeEach(() => { process.env.NEXT_PUBLIC_MOCK_AUTH = "true"; setChosenGrant(invoiceScope.grantId); });
afterEach(() => { globalThis.fetch = previousFetch; setChosenGrant(previousGrant); if (previousMock === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = previousMock; });
test("issuing addresses one reviewed revision, and reconcile never calls issue", async () => {
  const calls: string[] = [], bodies: unknown[] = [];
  globalThis.fetch = async (input, init) => {
    calls.push(new URL(String(input)).pathname); bodies.push(init?.body ? JSON.parse(String(init.body)) : null);
    return Response.json(savedInvoice());
  };
  const digest = "e".repeat(64);
  await api.issueReviewedInvoice(invoiceScope, invoiceId, 7, digest);
  await api.reconcileInvoice(invoiceScope, invoiceId);
  expect(calls.map(path => path.split("/").at(-1))).toEqual(["issue", "reconcile"]);
  expect(bodies[0]).toEqual({ expected_version: 7, digest });
});
test("a lost issuance response makes exactly one contact attempt", async () => {
  let requests = 0;
  globalThis.fetch = async () => { requests++; throw Error("Synthetic connection loss"); };
  await expect(api.issueReviewedInvoice(invoiceScope, invoiceId, 2, "e".repeat(64))).rejects.toThrow();
  expect(requests).toBe(1);
});
test("certificate uploads binary multipart only, scoped to the grant; no sensitive value enters the URL or headers", async () => {
  const sample = new File([new Uint8Array([0,1,2,3])], "synthetic.p12", { type: "application/x-pkcs12" });
  const marker = "synthetic-unit-test-only";
  let checked=false;
  globalThis.fetch = async (input,init) => {
    const path=new URL(String(input)), headers=new Headers(init?.headers), body=init?.body;
    expect(path.pathname.endsWith("/business/invoices/certificate")).toBe(true);
    expect(path.search).toBe(""); expect(headers.get("X-Business-Grant")).toBe(invoiceScope.grantId);
    expect(headers.get("Content-Type")).toBeNull(); expect([...headers.values()].includes(marker)).toBe(false);
    expect(body instanceof FormData).toBe(true);expect((body as FormData).get("password")).toBe(marker);expect(((body as FormData).get("file") as File).size).toBe(4);
    checked=true;return new Response(null,{status:204});
  };
  await api.installInvoiceCertificate(invoiceScope,sample,marker);
  expect(checked).toBe(true);
});
test("only the archive route returns original bytes, and a PDF cannot masquerade as XML",async()=>{
  const paths:string[]=[];
  globalThis.fetch=async (path,init)=>{
    paths.push(new URL(String(path)).pathname);
    expect(new Headers(init?.headers).get("X-Business-Grant")).toBe(invoiceScope.grantId);
    return new Response("synthetic",{headers:{"Content-Type":"application/pdf"}});
  };
  expect(await(await api.fetchArchivedInvoice(invoiceScope,invoiceId,"pdf")).text()).toBe("synthetic");
  await expect(api.fetchArchivedInvoice(invoiceScope,invoiceId,"xml")).rejects.toThrow("Invalid invoice artifact");
  expect(paths.every(path=>path.includes(`/invoices/${invoiceId}/artifacts/`))).toBe(true);
});
