"use client";

import { useEffect, type RefObject } from "react";
import type { BusinessSetting } from "./business-settings-navigation";

const CONTROLS = "a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled)";

/** Focus after the tab mounts or its data arrives. Never open the editor or follow a form's action. */
export function useBusinessSettingFocus(root: RefObject<HTMLElement | null>, request: { setting?: BusinessSetting } | null) {
  useEffect(() => {
    const setting = request?.setting;
    const section = root.current;
    if (!setting || !section) return;
    let frame = 0;
    const observer = new MutationObserver(() => { if (!frame) frame = requestAnimationFrame(land); });
    function land() {
      frame = 0;
      const row = section?.querySelector<HTMLElement>(`[data-setting-row="${setting}"], [data-fact="${setting}"]`);
      if (!row || row.getAttribute("data-setting-pending") === "true") return;
      const control = row.matches(CONTROLS) ? row : row.querySelector<HTMLElement>(CONTROLS);
      if (!control) row.tabIndex = -1;
      row.scrollIntoView?.({ block: "center" });
      (control ?? row).focus({ preventScroll: true });
      observer.disconnect();
    }
    // Palette close can return focus to its opener in the same turn.
    observer.observe(section, { childList: true, subtree: true, attributes: true, attributeFilter: ["data-setting-pending"] });
    frame = requestAnimationFrame(land);
    const cancel = () => { cancelAnimationFrame(frame); observer.disconnect(); };
    window.addEventListener("pointerdown", cancel, { once: true });
    window.addEventListener("keydown", cancel, { once: true });
    return () => {
      cancel();
      window.removeEventListener("pointerdown", cancel);
      window.removeEventListener("keydown", cancel);
    };
  }, [root, request]);
}
