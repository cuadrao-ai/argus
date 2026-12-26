"use client";

import { useEffect, useRef, useState } from "react";
import type { InvoiceIssuer } from "@/lib/business-invoices-api";

/** The Business as an invoice prints it: asked the first time that a paper needs it, and kept while the editor is open. Null while nobody knows it. */
export function useInvoiceIssuer(needed: boolean, ask?: (signal: AbortSignal) => Promise<InvoiceIssuer>): InvoiceIssuer | null {
  const [issuer, setIssuer] = useState<InvoiceIssuer | null>(null);
  const live = useRef(ask);
  useEffect(() => { live.current = ask; });
  const wanted = needed && issuer === null;
  useEffect(() => {
    if (!wanted || !live.current) return;
    const abort = new AbortController();
    void live.current(abort.signal).then(answer => { if (!abort.signal.aborted) setIssuer(answer); }).catch(() => undefined);
    return () => abort.abort();
  }, [wanted]);
  return issuer;
}
