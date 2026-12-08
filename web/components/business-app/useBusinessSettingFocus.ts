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
      stop();
      (control ?? row).focus({ preventScroll: true });
    }
    function stop() {
      cancelAnimationFrame(frame);
      observer.disconnect();
      window.removeEventListener("pointerdown", interrupt, true);
      window.removeEventListener("keydown", interrupt, true);
    }
    function interrupt(event: Event) {
      if (event instanceof KeyboardEvent && event.repeat) return;
      stop();
    }

    // The palette restores its opener during teardown. Land on a frame after
    // that cleanup, or when the row's data arrives.
    observer.observe(section, { childList: true, subtree: true, attributes: true, attributeFilter: ["data-setting-pending"] });
    frame = requestAnimationFrame(land);
    // Enter is handled in document capture. React can mount this effect before
    // that key bubbles to window, but window capture has already passed.
    window.addEventListener("pointerdown", interrupt, true);
    window.addEventListener("keydown", interrupt, true);
    return stop;
  }, [root, request]);
}
