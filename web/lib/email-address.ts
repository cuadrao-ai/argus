import emailAddress from "@cuadrao/shared/email-address.json";

const PATTERN = new RegExp(`^(?:${emailAddress.pattern})$`);

/** One address as the server checks it: both sides read the shared length and pattern. */
export function emailAddressValid(value: string): boolean {
  const address = value.trim();
  return address.length <= emailAddress.max_length && PATTERN.test(address);
}
