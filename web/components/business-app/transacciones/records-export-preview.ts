import { reportFailure, type ReportFailure, type ReportingTransport } from "@/lib/business-reporting-wire";
import type { ExportPreview, ReportScope } from "@/lib/business-reports-api";
import type { ExportPanelRequest } from "./records-export-job";

type ReadPreview = ReportingTransport["exportPreview"];
type Load = { kind: "loading" } | { kind: "ready"; preview: ExportPreview } | { kind: "failed"; problem: ReportFailure };
const loading: Load = { kind: "loading" };
type Entry = { load: Load; abort: AbortController };

export function exportPreviewGeneration({ userId, businessId, grantId }: ReportScope, locale: string, version: string | null) {
  return JSON.stringify([userId, businessId, grantId, locale, version]);
}

export function exportPreviewKey(panel: ExportPanelRequest, generation: string) {
  return { generation, report: JSON.stringify(panel.request) };
}
type Key = ReturnType<typeof exportPreviewKey>;

/** Keeps one generation of previews, without keeping the dialog mounted. */
export class RecordsExportPreviews {
  private generation: string | null = null;
  private entries = new Map<string, Entry>();
  private listeners = new Set<() => void>();
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };
  private notify() { this.listeners.forEach((listen) => listen()); }
  read(key: Key) {
    return this.generation === key.generation ? this.entries.get(key.report)?.load ?? loading : loading;
  }
  clear() {
    for (const entry of this.entries.values()) entry.abort.abort();
    this.entries.clear();
    this.generation = null;
    this.notify();
  }
  setGeneration(generation: string) {
    if (generation === this.generation) return;
    this.clear();
    this.generation = generation;
  }
  warm(key: Key, panel: ExportPanelRequest, readPreview: ReadPreview, retry = false) {
    this.setGeneration(key.generation);
    const previous = this.entries.get(key.report);
    if (previous && !(retry && previous.load.kind === "failed")) return;
    const entry: Entry = { load: loading, abort: new AbortController() };
    this.entries.set(key.report, entry);
    this.notify();
    const settle = (next: Load) => {
      if (entry.abort.signal.aborted) return;
      entry.load = next;
      this.notify();
    };
    void readPreview(panel.scope, panel.request, entry.abort.signal).then(
      (preview) => settle({ kind: "ready", preview }),
      (error) => settle({ kind: "failed", problem: reportFailure(error) }),
    );
  }
}
