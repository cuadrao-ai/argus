"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useResponsiveLayout } from "@/components/layout/useResponsiveLayout";
import { countedSend, filesHere, type SavedInvoice } from "@/lib/business-invoices-api";
import { saveBlobDownload } from "@/lib/save-blob-download";

type Kind = "pdf" | "xml";
/** `share` is only for a phone that can. `busy`: the PDF of the green button is on its way. `failed`: a file that the person asked for did not come. */
export type InvoiceFiles = { share: (() => void) | null; download: (kind: Kind) => void; busy: boolean; failed: boolean };
/** The PDF that a phone reads before the tap. `here` is null until it comes. */
type Ahead = { id: string; closing: AbortController; coming: Promise<File>; here: File | null };

const PDF = { type: "application/pdf" };
const sharesPdf = () => navigator.canShare?.({ files: [new File([], "factura.pdf", PDF)] }) === true;
const endedAs = (error: unknown, name: string) => error instanceof DOMException && error.name === name;

/** The PDF and the XML of the open invoice, for a person who may download them. Null while there are none. */
export function useInvoiceFiles({ visit, record, may, read, onRefused }: {
  /** One opening of the invoice. */
  visit: object | null;
  record: SavedInvoice | null;
  may: boolean;
  read: (id: string, kind: Kind, signal: AbortSignal) => Promise<Blob>;
  onRefused: (error: unknown) => void;
}): InvoiceFiles | null {
  const { isBelowTablet: phone } = useResponsiveLayout();
  const id = record && may && filesHere(record) ? record.id : null, number = id === null ? "" : countedSend(record!)!.number;
  const shares = id !== null && phone && sharesPdf();
  // The files on their way that the person asked for, each as «id:kind».
  const [asked, setAsked] = useState<readonly string[]>([]);
  const [waiting, setWaiting] = useState(false), [failed, setFailed] = useState<object | null>(null);
  const live = useRef({ visit, id, read, onRefused }), leaving = useRef<AbortController | null>(null), ahead = useRef<Ahead | null>(null);
  useEffect(() => { live.current = { visit, id, read, onRefused }; });
  useEffect(() => { const abort = new AbortController(); leaving.current = abort; return () => abort.abort(); }, []);

  const readAhead = useCallback((invoice: string, name: string) => {
    const closing = new AbortController();
    const pdf: Ahead = { id: invoice, closing, here: null, coming: live.current.read(invoice, "pdf", closing.signal).then(blob => (pdf.here = new File([blob], name, PDF))) };
    ahead.current = pdf;
    pdf.coming.catch(() => { if (ahead.current === pdf) ahead.current = null; });
    return pdf;
  }, []);
  // A phone opens its share menu only during a tap, so the PDF is here before it.
  useEffect(() => {
    if (!shares || id === null) return;
    if (ahead.current?.id !== id) readAhead(id, `${number}.pdf`);
    return () => { if (ahead.current && !ahead.current.here) { ahead.current.closing.abort(); ahead.current = null; } };
  }, [shares, id, number, readAhead]);
  if (id === null) return null;

  /** A failure shows on its own invoice, and only while that one is open. */
  const fail = (error: unknown) => { if (live.current.id === id) setFailed(live.current.visit); live.current.onRefused(error); };
  const download = async (kind: Kind) => {
    const file = `${id}:${kind}`, { signal } = leaving.current!;
    if (asked.includes(file)) return;
    setFailed(null); setAsked(now => [...now, file]);
    try {
      const here = kind === "pdf" && ahead.current?.id === id ? ahead.current.here : null;
      saveBlobDownload(here ?? await live.current.read(id, kind, signal), `${number}.${kind}`);
    } catch (error) { fail(error); }
    finally { setAsked(now => now.filter(other => other !== file)); }
  };
  const share = async () => {
    const pdf = ahead.current?.id === id ? ahead.current : readAhead(id, `${number}.pdf`), early = pdf.here === null;
    setFailed(null); setWaiting(early);
    let file: File;
    try { file = pdf.here ?? await pdf.coming; }
    catch (error) { if (!pdf.closing.signal.aborted) fail(error); return; }
    finally { setWaiting(false); }
    try { await navigator.share({ files: [file] }); }
    catch (error) {
      // The person closed the menu, or the tap was too old when the PDF came: the next tap has it here.
      if (!endedAs(error, "AbortError") && !(early && endedAs(error, "NotAllowedError"))) saveBlobDownload(file, file.name);
    }
  };
  return {
    share: shares ? () => void share() : null, download: kind => void download(kind),
    busy: shares ? waiting : asked.includes(`${id}:pdf`), failed: failed !== null && failed === visit,
  };
}
