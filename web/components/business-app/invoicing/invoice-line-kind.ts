import { readStored, writeStored } from "@/lib/browser-storage";
import { LINE_KINDS, type LineKind } from "./invoice-preview-model";

const KEY = "cuadrao:invoice_line_kind:v1";

function answers(): Record<string, unknown> {
  try {
    const kept: unknown = JSON.parse(readStored(KEY) ?? "{}");
    return kept && typeof kept === "object" ? kept as Record<string, unknown> : {};
  } catch { return {}; }
}

/** The last answer of a Business to «¿Es un producto o un servicio?» on this device. Null when there is none, so the form asks. */
export const lastLineKind = (businessId: string): LineKind | null => { const kept = answers()[businessId]; return LINE_KINDS.find(kind => kind === kept) ?? null; };
export const rememberLineKind = (businessId: string, kind: LineKind) => writeStored(KEY, JSON.stringify({ ...answers(), [businessId]: kind }));
