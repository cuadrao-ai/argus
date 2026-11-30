import assert from "node:assert/strict";
import { test } from "bun:test";
import { apiFetch } from "@/lib/argus-api-transport";
import { invalidateBrowserAuth } from "@/lib/browser-auth-generation";
import { getBusinessActivity } from "@/lib/business-activity-api";
import {
  fetchBusinessReceiptSource, getBusinessAccess, getBusinessDossier, getBusinessEmailDelivery,
  getBusinessExpense, getBusinessOverview, getBusinessReceipt, getBusinessReceiptChanges, getBusinessReceiptPage,
  getBusinessWorkspace, listBusinessCaptures, listBusinessEmailDeliveries, listBusinessExpenses,
} from "@/lib/business-api";
import { getChosenGrant, setChosenGrant } from "@/lib/business-grant";
import { getBusinessProfile } from "@/lib/business-profile-api";
import { createHttpMonthCloseClient } from "@/lib/business-month-close";
import { downloadRecordsExport, fetchBusinessReportAttachment, listBusinessReportViews, previewRecordsExport, queryBusinessReport, reportRequestSchema } from "@/lib/business-reports-api";
import { searchBusiness, searchBusinessMore } from "@/lib/business-search-api";
import { subscribeBusinessReadRefusal } from "@/lib/failure-screen";

const grant = "00000000-0000-4000-8000-000000000001";
const scope = { userId: "fixture", businessId: "business", grantId: grant };

async function refused(read: () => Promise<unknown>, status: number, code?: string, whilePending?: () => void, body: unknown = { code }) {
  const original = { fetch: globalThis.fetch, grant: getChosenGrant(), mock: process.env.NEXT_PUBLIC_MOCK_AUTH };
  const seen: unknown[] = [];
  const unsubscribe = subscribeBusinessReadRefusal((asked, kind) => seen.push([asked, kind]));
  try {
    process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
    setChosenGrant(grant);
    globalThis.fetch = (async () => {
      whilePending?.();
      return Response.json(body, { status });
    }) as typeof fetch;
    await assert.rejects(read());
    return seen;
  } finally {
    unsubscribe();
    setChosenGrant(original.grant);
    globalThis.fetch = original.fetch;
    if (original.mock === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
    else process.env.NEXT_PUBLIC_MOCK_AUTH = original.mock;
  }
}

const reads = {
  activity: () => getBusinessActivity(null),
  activityMore: () => getBusinessActivity("cursor"),
  changes: () => getBusinessReceiptChanges("previous"),
  allReceipts: () => getBusinessReceiptPage("all"),
  inbox: () => getBusinessReceiptPage("inbox"),
  notes: () => listBusinessCaptures("", 50, "inbox"),
  deletedNotes: () => listBusinessCaptures("", 50, "eliminados"),
  workspace: () => getBusinessWorkspace(),
  receipt: () => getBusinessReceipt("receipt"),
  expense: () => getBusinessExpense("expense"),
  expenses: () => listBusinessExpenses("2026-11-01", null),
  access: () => getBusinessAccess(),
  profile: () => getBusinessProfile(scope.businessId),
  exportFile: () => downloadRecordsExport(scope, reportRequestSchema.parse({}), { mode: "table", columns: [], currencies: "current", format: "csv" }),
  exportPreview: () => previewRecordsExport(scope, reportRequestSchema.parse({})),
  reportViews: () => listBusinessReportViews(scope),
  reportAttachment: () => fetchBusinessReportAttachment(scope, grant, "preview"),
  overview: () => getBusinessOverview("2026-11-01", null),
  month: () => createHttpMonthCloseClient().load("2026-11"),
  openItems: () => createHttpMonthCloseClient().openItems(),
  emailDeliveries: () => listBusinessEmailDeliveries(),
  emailRecord: () => getBusinessEmailDelivery("email"),
  dossier: () => getBusinessDossier("record"),
  search: () => searchBusiness("factura"),
  searchMore: () => searchBusinessMore("factura", "expenses", "cursor"),
  report: () => queryBusinessReport(scope, reportRequestSchema.parse({})),
  preview: () => fetchBusinessReceiptSource("receipt", { purpose: "preview" }),
};

for (const [name, read] of Object.entries(reads)) {
  test(name + " hands a refusal of this Business to its workspace", async () => {
    for (const [status, code] of [[403, "business_grant_not_live"], [403, "business_unavailable"], [404, "business_unavailable"]] as const) {
      assert.deepEqual(await refused(read, status, code), [[grant, "removed"]], code);
    }
    assert.deepEqual(await refused(read, 403, "business_closed"), [[grant, "business_closed"]]);
  });
}

for (const [name, read] of Object.entries({ activity: reads.activity, changes: reads.changes, report: reads.report, preview: reads.preview, access: reads.access })) {
  test(name + " distinguishes a feature refusal, outage and a refusal for an earlier selection or account", async () => {
    for (const [status, code] of [[403, "private_alpha_access_required"], [403, "business_permission_denied"], [404, "business_record_not_found"], [503, "business_unavailable"], [503, "email_capture_unavailable"]] as const) {
      assert.deepEqual(await refused(read, status, code), [], code);
    }
    assert.deepEqual(await refused(read, 403, "business_grant_not_live", () => { setChosenGrant("other"); setChosenGrant(grant); }), []);
    assert.deepEqual(await refused(read, 404, "business_unavailable", invalidateBrowserAuth), []);
  });
}

test("a refusal in an account read does not retire a chosen Business", async () => {
  for (const path of ["/account", "/business/spaces", "/business/ownership-transfers", "/business/consent", "/business/notifications"]) {
    assert.deepEqual(await refused(() => apiFetch(path), 404, "business_unavailable"), [], path);
  }
});

test("an unqualified 403 from a Business-wide read revokes access; a document can be refused separately", async () => {
  for (const code of [undefined, "forbidden", "http_error"]) {
    assert.deepEqual(await refused(reads.workspace, 403, code), [[grant, "removed"]]);
    assert.deepEqual(await refused(reads.preview, 403, code), []);
  }
});

test("reading another explicitly targeted profile cannot revoke the chosen Business", async () => {
  const other = () => getBusinessProfile("new-business", undefined, { selection: grant, grant: "new-grant" });
  assert.deepEqual(await refused(other, 404, "business_unavailable"), []);
});

test("an unqualified 403 can arrive without a problem body", async () => {
  assert.deepEqual(await refused(reads.workspace, 403, undefined, undefined, null), [[grant, "removed"]]);
});
