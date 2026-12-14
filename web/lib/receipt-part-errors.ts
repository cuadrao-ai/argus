const STALE_PART_CODES = new Set([
  "business_parts_record_not_open",
  "business_parts_two_distinct_required",
  "business_parts_two_files_required",
  "business_parts_unavailable",
  "business_receipt_parts_unavailable",
  "stale_version",
]);

export const STALE_PART_WORD = "business.dossier.stale";
/** The Business already holds the file a person picked as another part. */
const ALREADY_SAVED_CODE = "business_parts_file_already_linked";
export const ALREADY_SAVED_WORD = "business.intake.replayed";

/** Capture errors keep the existing document reason; conflicting commands use the current-record line. */
export function receiptPartFailure(error: unknown): string | null {
  const code = error && typeof error === "object" && "code" in error ? error.code : null;
  if (typeof code !== "string") return null;
  if (code === ALREADY_SAVED_CODE) return ALREADY_SAVED_WORD;
  return STALE_PART_CODES.has(code) ? STALE_PART_WORD : `business.email.no_receipt_reason.${code}`;
}
