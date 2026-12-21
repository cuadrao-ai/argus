"use client";

import CutText from "@/components/ui/CutText";
import { lazy, Suspense, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Download, RotateCcw } from "lucide-react";
import { useTranslation } from "react-i18next";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import type { ReceiptFraming } from "./ReceiptSpotlight";
import type { BusinessSupportingFile, ReceiptDocumentOrigin, RecordOrigin } from "@/lib/business-dossier";
import type { ReceiptSummary } from "@/lib/business-api";
import { useBusiness } from "../BusinessWorkspace";
import { useReceivingChannels } from "../business-context";
import { DelayedSourceWell } from "../business-skeletons";
import { quietButtonClass, secondaryButtonClass, useChannelLabel } from "../business-ui";
import { CHANNEL_ICON } from "../foundation/channel-icons";
import motion from "../receipt-reading.module.css";
import { useReceiptSource, type ReceiptSourceState, type ReadReceiptFile } from "../useReceiptSource";
import compareStyles from "./compare.module.css";
import styles from "./dossier.module.css";

type Viewer = typeof import("../ReceiptImageZoom").default;
/** The viewer once its code is here: drawn directly, it never suspends, so the original shows the frame its bytes land. */
let loadedViewer: Viewer | null = null;
const loadViewer = () => import("../ReceiptImageZoom").then((module) => { loadedViewer = module.default; return module; });
const LazyViewer = lazy(loadViewer);
/** A record about to open loads the viewer's code beside its reads, so the original never waits for it after them. */
export function preloadImageViewer(): void {
  if (!loadedViewer) void loadViewer().catch(() => undefined);
}

export type DossierFile = Pick<ReceiptSummary, "id" | "preview_media_type" | "filename" | "email_delivery_ids"> & { channel?: RecordOrigin["channel"]; supporting?: boolean };

function ImageViewer(props: Parameters<Viewer>[0]) {
  // Chosen once, so a viewer that mounted lazily is never swapped for the loaded one under the person's zoom.
  const [Shown] = useState(() => loadedViewer ?? LazyViewer);
  return <Shown {...props} />;
}

function FilePreview({ file, current, reload, reading, openOriginal, framing }: {
  framing?: ReceiptFraming;
  file: DossierFile; current: ReceiptSourceState; openOriginal?: () => void; reload: () => void; reading: boolean;
}) {
  const { t } = useTranslation();
  return <>
    {reading ? <span className={motion.ripple} aria-hidden="true" data-testid="receipt-reading-ripple" /> : null}
    {current.kind === "failed" ? (
      <div className="p-5 text-center">
        <p role="alert" className={styles.note}>{t("business.review.source_error", "We couldn't open the original receipt with your current access.")}</p>
        <button type="button" className={`${secondaryButtonClass} mt-3`} onClick={reload}><RotateCcw className="h-4 w-4" aria-hidden="true" />{t("business.dossier.retry_source", "Try opening again")}</button>
      </div>
    ) : current.kind === "loading" ? <DelayedSourceWell />
      : current.kind === "ready" ? <Suspense fallback={<DelayedSourceWell />}><ImageViewer framing={framing} original={openOriginal} reading={reading} src={current.url} blob={current.blob} sourceId={current.sourceId} pdf={current.blob.type === "application/pdf"} alt={file.supporting ? file.filename ?? t("business.document_delete.unnamed") : t("business.review.source", "Original receipt")} /></Suspense>
      : <p className={styles.note}>{t("business.dossier.download_source", "Download the original to read this file.")}</p>}
  </>;
}

type StageProps = { file: DossierFile; reading: boolean; read?: ReadReceiptFile; addedPart?: boolean; framing?: ReceiptFraming };
function FileStage({ file, reading, read, addedPart, framing }: StageProps) {
  const { current, reload, takeCopy, retryCopy } = useReceiptSource(file, read, addedPart ? reading : undefined);
  return <>
    <div className={`${styles.docFill} ${motion.stage}`} data-separated-controls={framing?.separateControls || undefined} data-testid="receipt-original-source">
      <FilePreview framing={framing} openOriginal={takeCopy} file={file} current={current} reload={reload} reading={reading} />
    </div>
    <DocumentFoot file={file} download={takeCopy} retryCopy={retryCopy} />
  </>;
}

export type CompareSide = "document" | "other";
const COMPARE_SIDES: readonly CompareSide[] = ["document", "other"];
type ComparePreviewStatus = "painted" | "fallback" | undefined;

function CompareFile({ file, side, visible, selected, painted, onSettled }: {
  file: DossierFile;
  side: CompareSide;
  visible: boolean;
  selected: boolean;
  painted: boolean;
  onSettled: (side: CompareSide, status: ComparePreviewStatus) => void;
}) {
  const { current, reload, takeCopy, retryCopy } = useReceiptSource(file);
  const isPdf = current.kind === "ready" && current.blob.type === "application/pdf";
  const [imageFailed, setImageFailed] = useState(false);
  const layer = useRef<HTMLDivElement>(null);
  const imageLoaded = useCallback((image: HTMLImageElement) => {
    if (!image.naturalWidth || painted) return;
    const show = () => { if (layer.current?.contains(image)) onSettled(side, "painted"); };
    if (typeof image.decode === "function") void image.decode().then(show, show);
    else show();
  }, [onSettled, painted, side]);

  useEffect(() => {
    const node = layer.current;
    if (!node || painted || current.kind === "loading") return;
    if (current.kind === "failed" || current.kind === "download") {
      onSettled(side, "fallback");
      return;
    }
    const check = () => {
      if (!isPdf) {
        const image = node.querySelector("img");
        if (image?.complete) imageLoaded(image);
      } else if (node.querySelector('[role="alert"]')) {
        onSettled(side, "fallback");
      } else {
        // The PDF viewer publishes the page number after it draws the canvas.
        const drawn = node.querySelector('canvas[data-page]:not([data-page="0"])');
        onSettled(side, drawn ? "painted" : undefined);
      }
    };
    const observer = new MutationObserver(check);
    observer.observe(node, { childList: true, subtree: true, attributeFilter: ["data-page"] });
    check();
    return () => observer.disconnect();
  }, [current.kind, imageLoaded, isPdf, onSettled, painted, side]);

  return <>
    <div ref={layer} className={`${styles.docFill} ${compareStyles.layer}`} data-visible={visible}
      inert={!selected || !visible} aria-hidden={!selected || !visible ? true : undefined}
      onLoadCapture={event => { if (event.target instanceof HTMLImageElement) imageLoaded(event.target); }}
      onErrorCapture={event => {
        if (!(event.target instanceof HTMLImageElement)) return;
        setImageFailed(true);
        onSettled(side, "fallback");
      }}>
      <FilePreview openOriginal={takeCopy} file={file} current={imageFailed ? { kind: "failed" } : current}
        reload={() => { onSettled(side, undefined); setImageFailed(false); reload(); }} reading={false} />
    </div>
    {visible ? <DocumentFoot file={file} download={selected ? takeCopy : undefined} retryCopy={selected ? retryCopy : undefined} /> : null}
  </>;
}

type TwoDocuments = { files: Record<CompareSide, DossierFile | null>; side: CompareSide; noFile: ReactNode };
type OneDocument = StageProps & { origin: ReceiptDocumentOrigin; onSibling?: (draftId: string) => void };

export function DossierCompareDocument(props: TwoDocuments | OneDocument) {
  return "files" in props ? <CompareFiles {...props} /> : <CompareFrames {...props} />;
}

/** Two framings of a single preview. Keep the mounted viewer through a change of side. */
function CompareFrames({ origin, onSibling, ...stage }: OneDocument) {
  const { t } = useTranslation();
  const [side, setSide] = useState<CompareSide>("document");
  const [page, setPage] = useState(origin.page);
  return <div className={`${compareStyles.document} flex-1`}>
    <div className={`rounded-full ${compareStyles.frameSides}`}>
      <SegmentedControl label={t("business.dossier.document.region")} value={side} onChange={next => { setSide(next); setPage(origin.page); }} segments={[
        { key: "document" as const, label: t("business.receipt_documents.this") },
        { key: "other" as const, label: t("business.receipt_documents.original") },
      ]} />
    </div>
    <FileStage {...stage} framing={{
      page, onPage: setPage, onSibling, separateControls: true,
      original: side === "other" ? origin : undefined,
      crop: side === "document" && page === origin.page ? origin.area : undefined,
    }} />
  </div>;
}

function CompareFiles({ files, side, noFile }: TwoDocuments) {
  const { t } = useTranslation();
  const [status, setStatus] = useState<Partial<Record<CompareSide, ComparePreviewStatus>>>({});
  const onSettled = useCallback((key: CompareSide, outcome: ComparePreviewStatus) =>
    setStatus(previous => previous[key] === outcome ? previous : { ...previous, [key]: outcome }), []);
  const opposite = side === "document" ? "other" : "document";
  const waiting = files[side] && !status[side] && status[opposite] === "painted";
  const visible = waiting ? opposite : side;

  return <section className={`${styles.scope} ${styles.doc}`} aria-label={t("business.dossier.document.region")} data-testid="receipt-review-source">
    {waiting ? <span className="sr-only" role="status">{t("common.loading")}</span> : null}
    <div className={compareStyles.preview} data-testid="receipt-original-source">
      {COMPARE_SIDES.map(key => {
        const file = files[key];
        const selected = key === side;
        if (!file) return <div key={key} className={`${styles.docStage} ${compareStyles.layer}`} data-visible={key === visible}
          inert={!selected} aria-hidden={!selected ? true : undefined}>{noFile}</div>;
        if (!selected && !status[key]) return null;
        return <CompareFile key={key} side={key} file={file} selected={selected} visible={key === visible} painted={status[key] === "painted"}
          onSettled={onSettled} />;
      })}
    </div>
  </section>;
}

/**
 * Under the document: the channel's icon and word beside the file name, and the
 * download of the file on screen. A file that came by email offers its email,
 * and says so when it arrived more than once.
 */
function DocumentFoot({ file, download, retryCopy }: { file: DossierFile; download?: (name: string) => void; retryCopy?: () => void }) {
  const { t } = useTranslation();
  const { openPanel } = useBusiness();
  const receivingChannels = useReceivingChannels();
  const channelLabel = useChannelLabel();
  const Icon = file.channel ? CHANNEL_ICON[file.channel] : null;
  const name = file.filename ?? t("business.document_delete.unnamed");
  const deliveries = file.email_delivery_ids?.length ?? 0;
  // The API lists deliveries earliest first; the first one is where the file first arrived by email.
  const firstEmail = receivingChannels.email.available ? file.email_delivery_ids?.[0] : undefined;
  const seeEmail = (label: string, testId?: string) => firstEmail ? <button type="button" data-testid={testId} className={quietButtonClass} onClick={() => openPanel({ kind: "email", emailId: firstEmail })}>{label}</button> : null;
  return <>
    {deliveries > 1 ? <p className={`${styles.note} px-3.5 pb-2`} data-testid="receipt-email-times">{t("business.dossier.email_times", { count: deliveries, defaultValue: "This file arrived {{count}} times by email." })}{file.channel !== "email" ? <>{" "}{seeEmail(t("business.dossier.see_first_email", "See the first email"))}</> : null}</p> : null}
    <div className={styles.docFoot} data-testid="dossier-document-foot">
      <span className={styles.docName}>
        {file.supporting ? <><span>{t("business.dossier.supporting.document_label")}</span><span aria-hidden="true">·</span></> : null}
        {Icon && file.channel ? <><Icon size={15} aria-hidden="true" className="shrink-0" /><span className="whitespace-nowrap" data-testid="receipt-source-channel">{file.channel === "email" ? t("business.dossier.arrived_by_email", "Arrived by email") : channelLabel(file.channel)}{file.channel === "email" && firstEmail ? <>{" · "}{seeEmail(t("business.dossier.see_email", "See email"), "receipt-see-email")}</> : null}</span><span aria-hidden="true">·</span></> : null}
        <CutText wrapOnTouch fileName text={name} className={styles.docFile} />
      </span>
      {retryCopy ? <div role="alert" className={styles.note}>
        {t("business.review.source_error")} <button type="button" className={secondaryButtonClass} onClick={retryCopy}>{t("business.dossier.retry_source")}</button>
      </div> : null}
      {download ? <button type="button" data-receipt-download={name} onClick={() => download(name)} className={styles.docLink} aria-label={t("business.dossier.document.download", { name })}><Download size={16} aria-hidden="true" />{t("business.review.download", "Download")}</button> : null}
    </div>
  </>;
}

/**
 * The document side: the original on a dot grid, with the viewer's own controls
 * and its file line. `children` shows in its place when the record has no file
 * (a message, or the line that says there is none), and `extra` follows the file.
 */
export default function DossierDocument({ file, parts = [], children, extra, reading = false, supporting = [], selected, onPick, readSupport, framing, documentOrigin, onSibling }: {
  framing?: ReceiptFraming;
  documentOrigin?: ReceiptDocumentOrigin;
  onSibling?: (draftId: string) => void;
  parts?: readonly { file: DossierFile; reading: boolean }[];
  readSupport?: ReadReceiptFile;
  supporting?: BusinessSupportingFile[];
  selected?: BusinessSupportingFile;
  onPick?: (sourceId: string | null) => void; file?: DossierFile | null; children?: ReactNode; extra?: ReactNode; /** A read is running: the band sweeps the original. */ reading?: boolean }) {
  const { t } = useTranslation();
  const channelLabel = useChannelLabel();
  const { savedPart } = useBusiness();
  const stage = (props: StageProps) => documentOrigin && props.file.id === file?.id
    ? <DossierCompareDocument key={props.file.id} {...props} origin={documentOrigin} onSibling={onSibling} />
    : <FileStage key={props.file.id} {...props} framing={framing} />;
  const displayed: DossierFile | null | undefined = selected ? {
    id: selected.receipt_id, filename: selected.filename,
    preview_media_type: selected.preview_media_type, supporting: true,
  } : file;
  return (
    <section className={`${styles.scope} ${styles.doc}`} aria-label={t("business.dossier.document.region")} data-testid="receipt-review-source">
      {supporting.length > 0 && onPick ? <div role="group" aria-label={t("business.dossier.supporting.document_selector")} className={`${styles.docStrip} [&_button]:rounded-item`}>
        <button type="button" aria-pressed={!selected} onClick={() => onPick(null)}>{t("business.dossier.supporting.receipt_label")}</button>
        {supporting.map(item => <button type="button" key={item.source_id} aria-pressed={selected?.source_id === item.source_id}
          onClick={() => onPick(item.source_id)}><CutText wrapOnTouch inAction fileName text={item.filename ?? t("business.document_delete.unnamed")} className="block truncate" /></button>)}
      </div> : null}
      {!selected && parts.length > 1 ? <div className={styles.docParts} data-testid="dossier-document-parts">
        {parts.map(({ file: part, reading: isReading }, index) => <div className={styles.docPart} key={part.id}>
          <p className={`${styles.docPartLabel} rounded-full`}>{t("business.dossier.parts.label", { n: index + 1, channel: part.channel ? channelLabel(part.channel) : "" })}</p>
          {stage({ file: part, reading: isReading, addedPart: savedPart?.receipt_id === part.id })}
        </div>)}
      </div> : displayed ? stage({ file: displayed, reading, read: selected ? readSupport : undefined }) : null}
      <div className={styles.docStage} data-beside-file={file ? true : undefined}>{!selected && <>{children}{extra}</>}</div>
    </section>
  );
}
