import type { SidebarMode } from "@/components/settings/SidebarPreferenceModal";

type SidebarNavigationState = {
  currentOpen: boolean;
  mode: SidebarMode;
};

export function sidebarOpenAfterTransientNavigation({
  currentOpen,
  mode,
}: SidebarNavigationState): boolean {
  if (mode === "expanded") {
    return currentOpen;
  }
  return false;
}
