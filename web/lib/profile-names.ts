import limits from "@cuadrao/shared/person-name.json";

/** One rule for both name fields: trim, then measure in code points. */
export const PREFERRED_NAME_MAX_LENGTH = limits.preferred_name;
export const DISPLAY_NAME_MAX_LENGTH = limits.display_name;

/** What actually gets saved. */
export function normalizeProfileName(value: string): string {
  return value.trim();
}

/**
 * Code points, not UTF-16 code units, so this agrees with Python `len()` and
 * Postgres `char_length`.
 */
export function profileNameLength(value: string): number {
  return Array.from(value).length;
}

/** Measured after normalizing, never before. */
export function profileNameExceeds(value: string, maxLength: number): boolean {
  return profileNameLength(normalizeProfileName(value)) > maxLength;
}
