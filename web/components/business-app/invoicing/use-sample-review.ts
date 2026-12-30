"use client";

import { useEffect, useState } from "react";
import type { InvoiceReviewer } from "./InvoiceEditor";
import { invoiceDraftErrors, sampleCopy, type InvoicePreview } from "./invoice-preview-model";
import { SHOWN_MS, type ReviewView } from "./use-invoice-review";

const nothing = () => undefined;

/**
 * Revisar of the example, as the connected review answers it: what is missing in `invoice`, or its copy with Emitir, which
 * shows first and counts a tap later. `invoice` is null while the example shows no review.
 */
export function useSampleReview(invoice: InvoicePreview | null, business: string, issue: () => void): InvoiceReviewer {
  const copy = invoice && sampleCopy(invoice, business), offered = copy !== null;
  const [tappable, setTappable] = useState(false);
  useEffect(() => {
    if (!offered) return;
    const timer = setTimeout(() => setTappable(true), SHOWN_MS);
    return () => { clearTimeout(timer); setTappable(false); };
  }, [offered]);
  const review: ReviewView = !invoice ? { kind: "idle" } : copy ? { kind: "ready", copy, notice: null, tappable } : { kind: "fields", errors: invoiceDraftErrors(invoice) };
  return { review, canManage: true, onIssue: () => { if (tappable) issue(); }, onPress: nothing, onCheck: nothing, onBusiness: nothing, onReview: nothing, onLeaveReview: nothing };
}
