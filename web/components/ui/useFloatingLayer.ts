"use client";

import { useLayoutEffect, useRef, type RefObject } from "react";

type Placement = {
  side?: "up" | "down";
  align?: "start" | "end";
  width?: "anchor" | "viewport";
  gap?: number;
  withinTab?: boolean;
  onHidden?: () => void;
};

const EDGE = 8;

/** Keep the DOM parent for focus, events and theme; paint in the browser's top layer. */
export function useFloatingLayer(
  open: boolean,
  anchor: RefObject<HTMLElement | null>,
  surface: RefObject<HTMLElement | null>,
  { side = "down", align = "start", width, gap = 8, withinTab = false, onHidden }: Placement = {},
) {
  const close = useRef(onHidden);
  useLayoutEffect(() => { close.current = onHidden; }, [onHidden]);
  useLayoutEffect(() => {
    const target = anchor.current, layer = surface.current;
    if (!open || !target || !layer || typeof layer.showPopover !== "function") return;
    layer.showPopover();
    const scrollport = target.closest('[role="tabpanel"]');
    let frame = 0;
    const measure = () => {
      const box = target.getBoundingClientRect();
      const tab = scrollport?.getBoundingClientRect();
      const vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight;
      const visibleTop = Math.max(EDGE, tab?.top ?? 0);
      const visibleBottom = Math.min(vh - EDGE, tab?.bottom ?? vh);
      const xCenter = Math.min(vw - EDGE, Math.max(EDGE, (box.left + box.right) / 2));
      const yCenter = (Math.max(visibleTop, box.top) + Math.min(visibleBottom, box.bottom)) / 2;
      const hit = document.elementsFromPoint(xCenter, yCenter).find(node => !layer.contains(node));
      if (box.bottom <= visibleTop || box.top >= visibleBottom || box.right <= EDGE || box.left >= vw - EDGE
        || !hit || !target.contains(hit)) {
        close.current?.();
        return;
      }
      const top = withinTab ? visibleTop : EDGE, bottom = withinTab ? visibleBottom : vh - EDGE;
      layer.style.setProperty("max-width", `${vw - EDGE * 2}px`);
      if (width) layer.style.setProperty("width", `${width === "anchor" ? box.width : vw - 32}px`);
      const w = layer.offsetWidth;
      const max = Number.parseFloat(getComputedStyle(layer).getPropertyValue("--floating-layer-max-height"));
      const want = Math.min(Number.isFinite(max) ? max : Infinity, layer.scrollHeight + layer.offsetHeight - layer.clientHeight);
      const up = Math.max(0, box.top - gap - top), down = Math.max(0, bottom - box.bottom - gap);
      const preferred = side === "up" ? up : down, other = side === "up" ? down : up;
      const placed = preferred >= want || other <= preferred ? side : side === "up" ? "down" : "up";
      layer.style.setProperty("max-height", `min(var(--floating-layer-max-height, 100dvh), ${placed === "up" ? up : down}px)`);
      const x = width === "viewport" ? 16 : align === "end" ? box.right - w : box.left;
      layer.style.setProperty("left", `${Math.max(EDGE, Math.min(x, vw - EDGE - w))}px`);
      layer.style.setProperty("top", `${placed === "up" ? Math.max(top, box.top - gap - layer.offsetHeight) : Math.min(bottom - layer.offsetHeight, box.bottom + gap)}px`);
      layer.setAttribute("data-side", placed);
    };
    measure();
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(measure);
    });
    observer.observe(target);
    observer.observe(layer);
    window.addEventListener("resize", measure);
    const onScroll = (event: Event) => { if (event.target !== layer && !(event.target instanceof Node && layer.contains(event.target))) measure(); };
    window.addEventListener("scroll", onScroll, true);
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
      window.removeEventListener("resize", measure);
      window.removeEventListener("scroll", onScroll, true);
      if (layer.matches(":popover-open")) layer.hidePopover();
    };
  }, [open, anchor, surface, side, align, width, gap, withinTab]);
}
