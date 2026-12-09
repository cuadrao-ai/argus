const STALE_PART_CODES = new Set([
  "business_parts_direction_required",
  "business_parts_file_already_linked",
  "business_parts_one_file_required",
  "business_parts_read_attention_required",
  "business_parts_record_not_open",
  "business_parts_two_distinct_required",
  "business_parts_two_files_required",
  "stale_version",
]);

export const STALE_PART_WORD = "business.dossier.stale";

/** Capture errors keep the existing document reason; conflicting commands use the current-record line. */
export function receiptPartFailure(error: unknown): string | null {
  const code = error && typeof error === "object" && "code" in error ? error.code : null;
  if (typeof code !== "string") return null;
  return STALE_PART_CODES.has(code) ? STALE_PART_WORD : `business.email.no_receipt_reason.${code}`;
}
