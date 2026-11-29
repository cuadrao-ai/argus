// Statement match cards. Default off.
// CUADRAO wins when both names are set.
export const businessBankMatchingEnabled = (() => {
  const cuadrao = process.env.NEXT_PUBLIC_CUADRAO_BUSINESS_BANK_MATCHING_ENABLED;
  const legacy = process.env.NEXT_PUBLIC_BUSINESS_BANK_MATCHING_ENABLED;
  const value = (cuadrao ?? legacy ?? "").trim().toLowerCase();
  return ["1", "true", "yes", "on"].includes(value);
})();

// Transferir and Cerrar on Negocio. Default off for the pilot.
export function businessLifecycleControlsEnabled(
  value: string | undefined = process.env.NEXT_PUBLIC_CUADRAO_BUSINESS_LIFECYCLE_CONTROLS_ENABLED,
): boolean {
  return value === "true";
}
